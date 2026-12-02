"""Checking GitHub for a newer release, and replacing this copy with it.

Every release publishes each edition (see edition.py) as an AppImage and as a
Python tarball, plus one list of checksums, and this module relies on their
names:

    KSysSupervisor-<version><suffix>-x86_64.AppImage
    KSysSupervisor-<version><suffix>.tar.gz   (the Python version, with install.sh)
    SHA256SUMS

The suffix is empty for the standard edition, "-markdown" or
"-markdown-engine" for the others. The standard names are the ones every
release had before editions existed: copies already installed look for exactly
those, so they must never change. Each copy fetches its own edition again.

An update replaces the copy in the way it was installed (see installation.py):
an AppImage is swapped for the new file, an install.sh installation is
re-installed by the new release's own install.sh - under pkexec when it is
system-wide, which is the one password prompt. Settings are not touched by
either: they live in ~/.config/KSysSupervisor, which no installer writes. A
source checkout is only told about the release; replacing a working tree is
git's job.

Nothing is installed that does not match the release's SHA256SUMS. That
guards against a damaged or substituted download; the checksums come from the
same release as the files, so it is not proof of who published them. For a
system-wide installation root checks the archive again itself, from its own
copy, before running anything in it. Qt-free and standard library only, like
fanctl.py, so it is testable without a display or a network.
"""

import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Dict

from . import APP_NAME, APP_VERSION, GITHUB_REPO, edition, installation, log

API_URL = "https://api.github.com/repos/%s/releases/latest"
SUMS_ASSET = "SHA256SUMS"

#: The only hosts anything is fetched from. Release downloads redirect from
#: github.com to a *.githubusercontent.com storage host; every hop is checked.
ALLOWED_HOSTS = ("github.com", "api.github.com")
ALLOWED_SUFFIXES = (".githubusercontent.com",)

#: Where a release's files are served from: nothing else is downloaded, even
#: from an allowed host - github.com hosts everybody's files.
DOWNLOAD_PREFIX = "https://github.com/%s/releases/download/"

TIMEOUT = 15
#: The longest a whole download may take, however slowly it trickles in.
DOWNLOAD_DEADLINE = 45 * 60
#: SHA256SUMS is a few lines.
MAX_SUMS = 64 * 1024
#: A release is a few tens of MB; anything far past that is not ours.
MAX_DOWNLOAD = 512 * 1024 * 1024
CHUNK = 256 * 1024

_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)(?:\.(\d+))?$")


class UpdateError(Exception):
    """The check or the update failed; the message is for the user."""


def parse_version(text):
    """(major, minor, patch) from "1.2.3" or "v1.2", or None if not a version."""
    match = _VERSION_RE.match((text or "").strip())
    if not match:
        return None
    return tuple(int(part or 0) for part in match.groups())


def is_newer(remote, local=APP_VERSION):
    remote, local = parse_version(remote), parse_version(local)
    return remote is not None and local is not None and remote > local


def appimage_asset(version, which=None):
    return "%s-%s%s-x86_64.AppImage" % (APP_NAME, version,
                                        edition.asset_suffix(which))


def tarball_asset(version, which=None):
    return "%s-%s%s.tar.gz" % (APP_NAME, version, edition.asset_suffix(which))


@dataclass
class Release:
    version: str
    tag: str
    notes: str = ""
    page_url: str = ""
    assets: Dict[str, str] = field(default_factory=dict)

    def asset_for(self, install_kind, which=None):
        """The asset that updates an installation of this kind, or None.

        `which` is the edition, by default this copy's own.
        """
        if install_kind == installation.APPIMAGE:
            name = appimage_asset(self.version, which)
        elif install_kind in (installation.USER, installation.SYSTEM):
            name = tarball_asset(self.version, which)
        else:
            return None
        return name if name in self.assets else None


# ---- network ----------------------------------------------------------------

def url_allowed(url):
    # Characters two URL parsers can disagree about are refused outright:
    # the host checked here must be the host that gets connected to.
    if not isinstance(url, str) or re.search(r"[\\@\s\x00-\x1f\x7f]", url):
        return False
    try:
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return False
    return parts.scheme == "https" and (
        host in ALLOWED_HOSTS or host.endswith(ALLOWED_SUFFIXES))


def asset_allowed(url, repo=None):
    """Whether `url` is a release file of this application's repository."""
    return url_allowed(url) and url.startswith(
        DOWNLOAD_PREFIX % (repo or GITHUB_REPO))


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to a host the first request could have gone to."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not url_allowed(newurl):
            raise UpdateError("The download was redirected to an unexpected "
                              "address (%s)." % urllib.parse.urlsplit(newurl).hostname)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url, opener=None, timeout=TIMEOUT, accept=None):
    if not url_allowed(url):
        raise UpdateError("Refusing to download from %s." % url)
    opener = opener or urllib.request.build_opener(_CheckedRedirects())
    headers = {"User-Agent": "%s/%s" % (APP_NAME, APP_VERSION)}
    if accept:
        headers["Accept"] = accept
    try:
        return opener.open(urllib.request.Request(url, headers=headers),
                           timeout=timeout)
    except UpdateError:
        raise
    except urllib.error.HTTPError as exc:
        exc.close()                  # it holds the answer's connection open
        if exc.code == 404:
            raise UpdateError("No release has been published yet.")
        if exc.code == 403:
            raise UpdateError("GitHub refused the request (rate limit?). "
                              "Try again later.")
        raise UpdateError("GitHub answered with an error (%s)." % exc.code)
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise UpdateError("Could not reach GitHub: %s" % reason)


def parse_release(data):
    """A Release from the GitHub API's JSON, or UpdateError if it is not one."""
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        raise UpdateError("No published release was found.")
    tag = str(data.get("tag_name") or "")
    if parse_version(tag) is None:
        raise UpdateError("The latest release has no version number (%r)." % tag)
    assets = {}
    for asset in data.get("assets") or ():
        if not isinstance(asset, dict):
            continue
        name, url = asset.get("name"), asset.get("browser_download_url")
        if name and url and asset_allowed(str(url)):
            assets[str(name)] = str(url)
    page = str(data.get("html_url") or "")
    return Release(version=tag.lstrip("v"), tag=tag,
                   notes=str(data.get("body") or ""),
                   page_url=page if url_allowed(page) else "", assets=assets)


def fetch_latest(opener=None, repo=GITHUB_REPO):
    """The latest published release. Raises UpdateError."""
    with _open(API_URL % repo, opener,
               accept="application/vnd.github+json") as response:
        try:
            data = json.loads(response.read(2 * 1024 * 1024).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise UpdateError("GitHub's answer could not be read.")
    return parse_release(data)


def check(opener=None):
    """The latest release if it is newer than this copy, else None."""
    release = fetch_latest(opener)
    return release if is_newer(release.version) else None


def download(url, dest, progress=None, opener=None, limit=MAX_DOWNLOAD,
             deadline=DOWNLOAD_DEADLINE, clock=time.monotonic):
    """Stream `url` into `dest`. progress(done, total) where total may be 0.

    Bounded three ways: by size, by the time the whole of it may take (the
    socket timeout only bounds each read, and a server sending a byte now
    and then would hold the window for ever), and by the length the server
    announced - less than that is a cut connection, not a file.
    """
    started = clock()
    with _open(url, opener) as response, open(dest, "wb") as out:
        try:
            total = int(response.headers.get("Content-Length") or 0)
        except (TypeError, ValueError, AttributeError):
            total = 0
        if total > limit:
            raise UpdateError("The download is far larger than it should be.")
        done = 0
        while True:
            chunk = response.read(CHUNK)
            if not chunk:
                break
            done += len(chunk)
            if done > limit:
                raise UpdateError("The download is far larger than it should be.")
            if clock() - started > deadline:
                raise UpdateError("The download is taking too long; it was "
                                  "given up. Try again later.")
            out.write(chunk)
            if progress:
                progress(done, total)
        if total and done != total:
            raise UpdateError("The download was cut short (%d of %d bytes)."
                              % (done, total))
    return dest


# ---- verification -------------------------------------------------------------

def parse_sums(text):
    """{filename: sha256} from `sha256sum` output."""
    sums = {}
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) == 2 and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            sums[parts[1].lstrip("*")] = parts[0].lower()
    return sums


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify(path, sums, name):
    expected = sums.get(name)
    if expected is None:
        raise UpdateError("%s is not listed in the release's checksums, so it "
                          "was not installed." % name)
    if sha256(path) != expected:
        raise UpdateError("%s does not match its published checksum - the "
                          "download is damaged or not the real release. "
                          "Nothing was changed." % name)


def safe_extract(archive, dest):
    """Unpack a release tarball, refusing anything that could land outside
    `dest`. Returns the single top-level directory it contains."""
    dest = os.path.realpath(dest)
    with tarfile.open(archive, "r:gz") as tar:
        members = tar.getmembers()
        tops = set()
        for member in members:
            name = member.name
            if name.startswith("/") or ".." in name.split("/"):
                raise UpdateError("The archive contains an unsafe path: %s" % name)
            if not (member.isfile() or member.isdir()):
                raise UpdateError("The archive contains an unexpected entry: %s" % name)
            target = os.path.realpath(os.path.join(dest, name))
            if not (target == dest or target.startswith(dest + os.sep)):
                raise UpdateError("The archive contains an unsafe path: %s" % name)
            tops.add(name.split("/")[0])
        if len(tops) != 1:
            raise UpdateError("The archive is not laid out like a release.")
        if hasattr(tarfile, "data_filter"):
            tar.extractall(dest, members, filter="data")
        else:                                           # Python < 3.12
            # What the "data" filter does for the modes: nothing set-user-id,
            # nothing writable by others.
            for member in members:
                member.mode &= 0o755
            tar.extractall(dest, members)
    root = os.path.join(dest, tops.pop())
    if not os.path.isfile(os.path.join(root, "install.sh")):
        raise UpdateError("The archive has no install.sh.")
    return root


# ---- installing -------------------------------------------------------------

def _run(command):
    # No time limit. The installer may wait at a password prompt and then
    # download its dependencies, and a limit could not stop it anyway: under
    # pkexec it is root's process, which this one may not kill - it would
    # only be declared failed while it carried on.
    try:
        done = subprocess.run(command, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT)
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)
    return done.returncode, done.stdout.decode("utf-8", "replace")


def _fsync_folder(folder):
    try:
        handle = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return
    try:
        os.fsync(handle)
    except OSError:
        pass
    finally:
        os.close(handle)


def apply_appimage(new_file, current, version):
    """Put the new AppImage where the old one was. Returns its path.

    The file keeps its name with the version in it swapped, so a directory of
    downloads does not end up with a 1.2 file that is really 1.3. Written beside
    the old one and renamed over, so a failure at any point leaves the old
    AppImage exactly as it was; the old file goes only once the new one is in
    place. The running copy is unaffected - it is already mounted.
    """
    folder, name = os.path.split(os.path.abspath(current))
    new_name = name.replace(APP_VERSION, version) if APP_VERSION in name else name
    target = os.path.join(folder, new_name)
    partial = None
    try:
        # A new file under a name nobody can have prepared, and on the disk
        # for certain before the old AppImage goes: after a power cut there
        # must be one that starts, not an empty new one and no old one.
        handle, partial = tempfile.mkstemp(dir=folder, prefix=".", suffix=".part")
        with os.fdopen(handle, "wb") as out, open(new_file, "rb") as source:
            shutil.copyfileobj(source, out, CHUNK)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(partial, 0o755)
        os.replace(partial, target)
        _fsync_folder(folder)
    except OSError as exc:
        if partial:
            try:
                os.remove(partial)
            except OSError:
                pass
        raise UpdateError("Could not write the new AppImage next to the old "
                          "one: %s" % exc)
    if os.path.abspath(target) != os.path.abspath(current):
        try:
            os.remove(current)
        except OSError as exc:
            log.warning("Could not remove the old AppImage %s: %s", current, exc)
    return target


#: What root runs for a system-wide update, whole on pkexec's command line;
#: its arguments are the archive and the checksum it was verified against.
#:
#: The archive was downloaded and checked by the user's own process, and the
#: password prompt can stay open for minutes: whatever else runs as that
#: user could replace the archive, or the files unpacked from it, in the
#: meantime - and root would run them. So root takes its own copy into a
#: folder only root can write, checks that copy, unpacks it there and runs
#: the install.sh it finds; nothing the user can still reach is executed.
ROOT_UPDATE = """\
set -eu
umask 022
work=$(mktemp -d @WORK@/ksyssupervisor-update.XXXXXX)
trap 'rm -rf "$work"' EXIT
cp -- "$1" "$work/release.tar.gz"
echo "$2  $work/release.tar.gz" | sha256sum -c --status - || {
    echo "The downloaded release changed before it could be installed. Nothing was changed." >&2
    exit 3
}
mkdir "$work/release"
tar -xzf "$work/release.tar.gz" -C "$work/release" --no-same-owner --no-same-permissions
set -- "$work"/release/*/install.sh
[ "$#" -eq 1 ] && [ -f "$1" ] || {
    echo "The release has no install.sh." >&2
    exit 4
}
/bin/bash "$1" --system --yes
"""

ROOT_WORK = "/run"


def root_update_command(archive, digest, work=ROOT_WORK):
    return ["pkexec", "/bin/sh", "-c", ROOT_UPDATE.replace("@WORK@", work),
            "ksyssupervisor-update", archive, digest]


def apply_python(archive, install_kind, runner=None, digest=None):
    """Run the new release's install.sh the way this copy was installed.

    `digest` is the checksum the archive was verified against; a
    system-wide update hands it to root, who checks its own copy again.
    """
    runner = runner or _run
    stage = tempfile.mkdtemp(prefix="ksyssupervisor-update-")
    try:
        # Unpacked here first in every case: this is what refuses an archive
        # that is not laid out like a release, before any password is asked.
        root = safe_extract(archive, stage)
        script = os.path.join(root, "install.sh")
        if install_kind == installation.SYSTEM:
            digest = digest or sha256(archive)
            # Readable by root, who copies it from here.
            os.chmod(os.path.dirname(os.path.abspath(archive)), 0o755)
            os.chmod(archive, 0o644)
            command = root_update_command(os.path.abspath(archive), digest)
        elif install_kind == installation.USER:
            command = ["bash", script, "--user", "--yes"]
        else:
            raise UpdateError("This copy was not installed by install.sh.")
        code, output = runner(command)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    if code in (126, 127) and install_kind == installation.SYSTEM:
        raise UpdateError("The update was not authorised, so nothing was changed.")
    if code != 0:
        tail = "\n".join(output.strip().splitlines()[-12:])
        raise UpdateError("The installer failed (exit %s).\n\n%s" % (code, tail))


def perform_update(release, install_kind=None, progress=None, opener=None,
                   runner=None, env=None):
    """Download, verify and install `release`. Returns the command to restart.

    progress(text, done, total) is called from whatever thread runs this.
    """
    install_kind = install_kind or installation.kind(env)
    env = os.environ if env is None else env
    with _update_lock(env):
        return _perform_update(release, install_kind, progress, opener,
                               runner, env)


class _update_lock:
    """One update at a time for this user: two copies started together
    would otherwise both write the same files."""

    def __init__(self, env):
        folder = env.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
        self.path = os.path.join(folder, "ksyssupervisor-update-%d.lock" % os.getuid())
        self.handle = None

    def __enter__(self):
        try:
            self.handle = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
                                  0o600)
        except OSError:
            return self                 # no place for a lock: carry on without
        try:
            fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(self.handle)
            self.handle = None
            raise UpdateError("Another copy of %s is installing an update "
                              "right now." % APP_NAME)
        return self

    def __exit__(self, *exc):
        if self.handle is not None:
            try:
                fcntl.flock(self.handle, fcntl.LOCK_UN)
            finally:
                os.close(self.handle)
        return False


def _perform_update(release, install_kind, progress, opener, runner, env):
    name = release.asset_for(install_kind)
    if name is None:
        if install_kind == installation.SOURCE:
            raise UpdateError("This copy runs from a source folder, which is "
                              "updated with git or by downloading the release.")
        raise UpdateError("Release %s has no download for this kind of "
                          "installation." % release.version)
    if SUMS_ASSET not in release.assets:
        raise UpdateError("Release %s publishes no checksums, so it cannot be "
                          "installed safely." % release.version)

    def report(text, done=0, total=0):
        if progress:
            progress(text, done, total)

    with tempfile.TemporaryDirectory(prefix="ksyssupervisor-download-") as tmp:
        report("Downloading checksums...")
        sums_path = download(release.assets[SUMS_ASSET],
                             os.path.join(tmp, SUMS_ASSET), opener=opener,
                             limit=MAX_SUMS)
        with open(sums_path, encoding="utf-8", errors="replace") as handle:
            sums = parse_sums(handle.read())

        path = os.path.join(tmp, name)
        download(release.assets[name], path, opener=opener,
                 progress=lambda done, total: report(
                     "Downloading %s..." % name, done, total))
        report("Verifying the download...")
        verify(path, sums, name)

        report("Installing %s %s..." % (APP_NAME, release.version))
        if install_kind == installation.APPIMAGE:
            return apply_appimage(path, env.get("APPIMAGE"), release.version)
        apply_python(path, install_kind, runner, digest=sums.get(name))
        return installation.launcher(install_kind, env)


# ---- the helpers after an update --------------------------------------------

def helper_outdated():
    """Whether an installed helper differs from the one this copy ships.

    Asked by the new version on its first start after an update: an AppImage
    carries its helpers inside, where the old version could not look before
    replacing itself. Covers the fan helper and the disk utility's; False
    when neither is installed - nothing to update.
    """
    from . import diskctl, fanctl, helperbase
    return any(helperbase.differs(module.helper_path(),
                                  module.bundled_helper()[0])
               for module in (fanctl, diskctl))

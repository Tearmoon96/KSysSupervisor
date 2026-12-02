"""The privileged helpers this application ships, and how they get installed.

Two features need root: fan control and the disk utility. Each has a small
standalone helper script and a polkit action that authorises exactly that
script. What the two share is here - where a helper is looked for, which
version an installed one is, and installing them system-wide with one password
prompt - while each feature's own module keeps its protocol and its client.

Standard library only, and no Qt.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass

from . import log

#: Where a helper may live. Both are root-owned and not writable by the user,
#: which is the point: the polkit action authorises a path, and a file the
#: user could replace would authorise whatever they put there. /usr/local
#: first, because that is where software outside the package manager belongs.
INSTALL_DIRS = ("/usr/local/lib/ksyssupervisor", "/usr/lib/ksyssupervisor")
POLICY_DIR = "/usr/share/polkit-1/actions"

#: The directory holding the ksyssupervisor package, helpers/ and packaging/.
APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_VERSION_RE = re.compile(r"^PROTOCOL_VERSION\s*=\s*([0-9]+)\s*$", re.MULTILINE)


@dataclass(frozen=True)
class HelperSpec:
    key: str                 # "fan", "disk"
    helper_name: str         # file name under helpers/
    policy_name: str         # file name under packaging/

    @property
    def paths(self):
        """Where an installed copy is looked for, in order."""
        return tuple(os.path.join(d, self.helper_name) for d in INSTALL_DIRS)

    @property
    def install_path(self):
        return self.paths[0]

    @property
    def policy_install_path(self):
        return os.path.join(POLICY_DIR, self.policy_name)

    def bundled(self, root=None):
        """(helper, policy) shipped with this copy, or (None, None).

        An AppImage carries both, because there is nowhere else for its user
        to get them from; a source checkout and an installation have them too.
        """
        root = APP_ROOT if root is None else root
        helper = os.path.join(root, "helpers", self.helper_name)
        policy = os.path.join(root, "packaging", self.policy_name)
        if os.path.isfile(helper) and os.path.isfile(policy):
            return helper, policy
        return None, None

    def installed_path(self):
        """The installed helper, or None."""
        for path in self.paths:
            if os.path.isfile(path) and os.access(path, os.X_OK):
                return path
        return None


FAN = HelperSpec("fan", "ksyssupervisor-fanhelper",
                 "org.ksyssupervisor.fancontrol.policy")
DISK = HelperSpec("disk", "ksyssupervisor-diskhelper",
                  "org.ksyssupervisor.diskmanager.policy")
ALL = (FAN, DISK)


def protocol_version(path):
    """The PROTOCOL_VERSION a helper script declares, or None if unknown.

    A helper is a world-readable script whose version is a plain constant, so
    a mismatch can be seen for free, before a password prompt has been spent
    on starting it. None means the file could not be read or states no
    version; the handshake stays the authority then.
    """
    if not path:
        return None
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            text = handle.read(65536)
    except OSError:
        return None
    match = _VERSION_RE.search(text)
    return int(match.group(1)) if match else None


#: Where root keeps its own copies while it checks them. /run is root's.
ROOT_WORK = "/run"

#: What root runs to install files prepared by the user: the whole script is
#: on pkexec's command line, so there is no script file to tamper with, and
#: its arguments are (source, sha256, destination, mode) for each file.
#:
#: The files were staged by the user, in a folder the user owns, and the
#: password prompt can stay open for minutes. So root first takes its own
#: copy of every file into a folder only root can write, checks each copy
#: against the checksum made before the prompt, and installs from the
#: copies - all of them or none. A file swapped meanwhile is refused.
ROOT_INSTALL = """\
set -eu
umask 022
work=$(mktemp -d @WORK@/ksyssupervisor-install.XXXXXX)
trap 'rm -rf "$work"' EXIT
i=0
for arg in "$@"; do
    i=$((i + 1))
    case $((i % 4)) in
        1) src=$arg ;;
        2) n=$(((i + 2) / 4))
           cp -- "$src" "$work/$n"
           echo "$arg  $work/$n" | sha256sum -c --status - || {
               echo "A file changed after it was prepared. Nothing was installed." >&2
               exit 3
           } ;;
    esac
done
i=0
for arg in "$@"; do
    i=$((i + 1))
    case $((i % 4)) in
        3) dst=$arg ;;
        0) install -D -o root -g root -m "$arg" -- "$work/$((i / 4))" "$dst" ;;
    esac
done
"""


def root_install_command(files, work=ROOT_WORK):
    """The pkexec command that installs `files`, each a (source,
    destination, mode) triple; the checksums are taken here, now."""
    command = ["pkexec", "/bin/sh", "-c", ROOT_INSTALL.replace("@WORK@", work),
               "ksyssupervisor-install"]
    for source, destination, mode in files:
        with open(source, "rb") as handle:
            digest = hashlib.sha256(handle.read()).hexdigest()
        command += [source, digest, destination, mode]
    return command


def run_pkexec(command):
    try:
        done = subprocess.run(command, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=300)
    except Exception as exc:                 # pragma: no cover - environmental
        log.exception("Could not run pkexec")
        return 1, str(exc)
    return done.returncode, done.stdout.decode("utf-8", "replace")


def install(specs=ALL, runner=None):
    """Install every helper in `specs` that this copy ships. (code, output).

    All of them under one pkexec, so the user is asked once however many
    there are. The files are staged into a temporary directory first and
    installed from there, never straight out of the directory they ship in:
    inside an AppImage that is a FUSE mount owned by the user, which root
    cannot read, so copying as root from it would fail with a permission
    error that has nothing to do with the password.

    The exit code is pkexec's: 0 done, 126 not authorised, 127 dismissed.
    """
    with tempfile.TemporaryDirectory(prefix="ksyssupervisor-helper-") as stage:
        # World-readable: root reads these back out of the staging directory.
        os.chmod(stage, 0o755)
        files = []
        for spec in specs:
            helper, policy = spec.bundled()
            if helper is None:
                continue
            suffix = "" if not files else "-%s" % spec.key
            staged_helper = os.path.join(stage, "helper" + suffix)
            staged_policy = os.path.join(stage, "policy" + suffix)
            shutil.copyfile(helper, staged_helper)
            # The policy names the helper it authorises; written in here, so
            # that what root installs is exactly what was checksummed.
            with open(policy, encoding="utf-8") as handle:
                text = handle.read().replace("@HELPER_PATH@", spec.install_path)
            with open(staged_policy, "w", encoding="utf-8") as handle:
                handle.write(text)
            os.chmod(staged_helper, 0o755)
            os.chmod(staged_policy, 0o644)
            files.append((staged_helper, spec.install_path, "755"))
            files.append((staged_policy, spec.policy_install_path, "644"))
        if not files:
            return 1, "This copy ships no helper to install."

        run = runner or run_pkexec
        return run(root_install_command(files))


def differs(installed, bundled):
    """Whether an installed helper is not the one this copy ships.

    Compared byte for byte: a helper changed without its protocol version
    moving still has to follow the application. False when either is missing -
    there is nothing to update, or nothing to update it from.
    """
    if installed is None or bundled is None:
        return False
    try:
        with open(installed, "rb") as a, open(bundled, "rb") as b:
            return a.read() != b.read()
    except OSError:
        return False

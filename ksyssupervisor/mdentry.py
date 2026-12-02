"""The Markdown viewer's place in "Open With".

A desktop entry with MimeType=text/markdown puts the viewer in the file
manager's "Open With" list for .md files. install.sh writes it for an
installed copy; an AppImage has no installer, so the viewer offers to write it
for the current user, and - because the entry names the AppImage's path,
which an update renames - it is checked at every start and rewritten when
stale, exactly like the disk utility's right-click entry (diskentry.py).

Making it the *default* for Markdown files is a separate, explicit step
(`make_default`): opening a note should never change which program opens the
next one unless the user said so.

Standard library only.
"""

from __future__ import annotations

import os
import shutil
import subprocess

from . import diskentry, helperbase, installation, log

ENTRY_NAME = "ksyssupervisor-markdown.desktop"
SYSTEM_ENTRY = os.path.join("/usr/share/applications", ENTRY_NAME)
MIME_TYPES = ("text/markdown", "text/x-markdown")


def template_path(root=None):
    return os.path.join(helperbase.APP_ROOT if root is None else root,
                        "packaging", ENTRY_NAME)


def user_entry(env=None):
    env = os.environ if env is None else env
    data = env.get("XDG_DATA_HOME") or os.path.join(
        env.get("HOME") or os.path.expanduser("~"), ".local", "share")
    return os.path.join(data, "applications", ENTRY_NAME)


def render(words=None, root=None):
    """The entry's text for a copy started by `words`, or None if this copy
    ships no template."""
    try:
        with open(template_path(root), encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return None
    words = diskentry.command() if words is None else words
    return text.replace(diskentry.PLACEHOLDER,
                        " ".join(diskentry.quote(w) for w in words))


def installed(env=None):
    """"user", "system" or None: where the entry is, if anywhere."""
    if os.path.isfile(user_entry(env)):
        return diskentry.USER
    if os.path.isfile(SYSTEM_ENTRY):
        return diskentry.SYSTEM
    return None


def _update_database(folder):
    tool = shutil.which("update-desktop-database")
    if tool:
        try:
            subprocess.run([tool, folder], timeout=30, check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            pass


def install(words=None, env=None):
    """Write the entry for the current user. Returns its path, or raises
    OSError with the reason."""
    text = render(words)
    if text is None:
        raise OSError("this copy does not ship the entry's template")
    path = user_entry(env)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = path + ".new"
    with open(temporary, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.replace(temporary, path)
    _update_database(os.path.dirname(path))
    return path


def remove(env=None):
    """Remove the current user's entry; a missing one is not an error."""
    try:
        os.remove(user_entry(env))
    except FileNotFoundError:
        return
    _update_database(os.path.dirname(user_entry(env)))


def refresh(env=None):
    """Rewrite the user's entry if it no longer starts this copy.

    Only an existing entry, and only from an AppImage - see diskentry.refresh
    for why. True when it was rewritten.
    """
    if installation.kind(env) != installation.APPIMAGE:
        return False
    path = user_entry(env)
    try:
        with open(path, encoding="utf-8") as handle:
            current = handle.read()
    except OSError:
        return False
    wanted = render()
    if wanted is None or wanted == current:
        return False
    try:
        install(env=env)
    except OSError as exc:
        log.warning("Could not update %s: %s", path, exc)
        return False
    log.info("Updated the Markdown viewer's Open With entry at %s", path)
    return True


def is_default(runner=None):
    """Whether the desktop opens Markdown files with this viewer; None when
    it cannot be told."""
    runner = runner or _run
    code, out = runner(["xdg-mime", "query", "default", MIME_TYPES[0]])
    if code != 0:
        return None
    return out.strip() == ENTRY_NAME


def make_default(runner=None):
    """Make this viewer the program Markdown files open with. Returns
    (ok, message)."""
    runner = runner or _run
    for mime in MIME_TYPES:
        code, out = runner(["xdg-mime", "default", ENTRY_NAME, mime])
        if code != 0:
            return False, out.strip() or "xdg-mime failed (exit %s)" % code
    return True, ""


def _run(command):
    if not shutil.which(command[0]):
        return 127, "%s is not installed" % command[0]
    try:
        done = subprocess.run(command, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)
    return done.returncode, done.stdout.decode("utf-8", "replace")

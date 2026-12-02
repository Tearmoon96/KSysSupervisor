"""Which edition of KSysSupervisor this copy is.

Every release is published in three editions, each as an AppImage and as a
Python tarball:

    standard          everything but the Markdown viewer
    markdown          with the Markdown viewer; it draws diagrams and math
                      only when the system already has Qt WebEngine
    markdown-engine   with the Markdown viewer and Qt WebEngine bundled

The release script rewrites EDITION below in each edition's copy. A source
checkout says "source": it has everything the folder holds and is never
replaced by the updater, so which edition it is matters to nothing else.

The updater reads this to fetch the same edition again: the edition is part of
each download's name (see updater.py). Standard library only.
"""

import importlib.util

STANDARD = "standard"
MARKDOWN = "markdown"
MARKDOWN_ENGINE = "markdown-engine"
SOURCE = "source"

EDITIONS = (STANDARD, MARKDOWN, MARKDOWN_ENGINE)

#: Rewritten by packaging/make-release.sh. Keep it on one line of its own.
EDITION = "source"

_LABELS = {
    STANDARD: "Standard",
    MARKDOWN: "Markdown",
    MARKDOWN_ENGINE: "Markdown + engine",
    SOURCE: "Source",
}


def current():
    return EDITION if EDITION in EDITIONS else SOURCE


def label(edition=None):
    return _LABELS.get(edition or current(), str(edition))


def asset_suffix(edition=None):
    """What the edition adds to a download's name: "" for the standard one.

    The standard edition keeps the names every release had before editions
    existed, because copies already installed look for exactly those.
    """
    edition = edition or current()
    if edition in (MARKDOWN, MARKDOWN_ENGINE):
        return "-" + edition
    return ""


def has_markdown(edition=None):
    """Whether this copy has the Markdown viewer.

    The standard edition's package has the viewer's modules removed, so the
    file test is the real answer; the name is checked as well so a stray
    module left in a standard copy cannot switch it on.
    """
    if (edition or current()) == STANDARD:
        return False
    try:
        return importlib.util.find_spec(__package__ + ".mdwindow") is not None
    except (ImportError, ValueError):
        return False


def engine_found():
    """Whether Qt WebEngine for PyQt6 is installed where this copy looks.

    Found is not the same as working - the viewer finds that out when it
    opens - but it answers without loading the engine.
    """
    try:
        return importlib.util.find_spec("PyQt6.QtWebEngineWidgets") is not None
    except (ImportError, ValueError):
        return False

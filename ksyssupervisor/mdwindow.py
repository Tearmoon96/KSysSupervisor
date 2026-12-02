"""The Markdown viewer: read a note as it is meant to look, and edit it.

Two ways to look at a note - View (the rendered note alone) and Edit (the
text on the left, and on the right a preview that follows it as you type).
The rendering is mdparse's; the page around it mdpage's.

The preview is Qt WebEngine when this copy can import it, which is what
draws math and Mermaid diagrams. Without it a QTextBrowser shows everything
else - callouts, tables, tasks, code in colour - and says what is missing.
Which edition of the application brings the engine is in edition.py.

A ticked checkbox in the preview ticks it in the text, as Obsidian does; in
View mode a note that had no unsaved edits is saved straight away, since
there is no editor on screen to remind anyone it changed.
"""

from __future__ import annotations

import html
import json
import os
import re
import secrets
import stat
import tempfile
import time
from urllib.parse import unquote

from PyQt6.QtCore import (QFileSystemWatcher, QRectF, QSettings, QSize, Qt,
                          QTimer, QUrl, pyqtSignal)
from PyQt6.QtGui import (QAction, QActionGroup, QColor, QDesktopServices,
                         QFont, QGuiApplication, QIcon, QImage, QKeySequence,
                         QPainter, QPalette, QSyntaxHighlighter,
                         QTextCharFormat, QTextCursor, QTextDocument)
from PyQt6.QtWidgets import (QApplication, QCheckBox, QDialog,
                             QDialogButtonBox, QFileDialog, QFrame, QHBoxLayout,
                             QPushButton,
                             QLabel, QLineEdit, QMainWindow, QMenu,
                             QMessageBox, QPlainTextEdit, QSizePolicy,
                             QSplitter,
                             QTextBrowser, QToolBar, QToolButton, QVBoxLayout,
                             QWidget)

from . import APP_NAME, edition, installation, log, mdentry, mdpage, mdparse
from .geometry import fit_on_screen
from .widgets import THEME_EVENTS, Menu, WrappedLabel, fixed_font, tool_tip

TITLE = "Markdown Viewer"

VIEW, EDIT = "view", "edit"
MODES = (VIEW, EDIT)
#: What editing used to be called when there was a text-only mode as well;
#: still accepted, from saved settings and callers.
SPLIT = EDIT
_OLD_MODES = {"split": EDIT}

#: A note bigger than this is not opened: it is not a note.
MAX_BYTES = 20 * 1024 * 1024
#: Embedded notes (![[note]]) are read up to this size.
MAX_EMBED_BYTES = 1024 * 1024

#: How long after a keystroke the preview is drawn again: a few times what
#: the last rendering took, within these bounds. An ordinary note follows
#: the typing at once; a very long one does not make the typing stutter.
RENDER_DELAY_MIN_MS = 30
RENDER_DELAY_MAX_MS = 500
SYNC_DELAY_MS = 40
RECENT_LIMIT = 10

MARKDOWN_SUFFIXES = (".md", ".markdown", ".mdown", ".mkd", ".mkdn", ".mdx",
                     ".txt")

FILE_FILTER = ("Markdown files (*.md *.markdown *.mdown *.mkd *.mkdn *.mdx);;"
               "Text files (*.txt);;All files (*)")

#: Pictures bigger than this are not loaded by the rich text preview.
MAX_IMAGE_BYTES = 64 * 1024 * 1024

#: Files a link in a note is never allowed to start: programs, scripts,
#: installers, and the desktop's own launchers. A note is something to read;
#: "click here" must not be able to run anything.
PROGRAM_SUFFIXES = frozenset((
    ".desktop", ".directory", ".sh", ".bash", ".zsh", ".fish", ".csh", ".ksh",
    ".py", ".pyw", ".pyc", ".pl", ".rb", ".php", ".lua", ".tcl", ".js", ".mjs",
    ".jar", ".class", ".appimage", ".run", ".bin", ".out", ".elf", ".so",
    ".ko", ".exe", ".msi", ".bat", ".cmd", ".com", ".scr", ".ps1", ".vbs",
    ".wsf", ".lnk", ".deb", ".rpm", ".flatpakref", ".flatpakrepo", ".snap",
    ".service", ".timer", ".command", ".action", ".kwinscript", ".plasmoid",
    ".vsix", ".xpi", ".crx", ".apk", ".dmg", ".pkg", ".iso", ".img"))

#: The longest name a "create this note?" offer accepts.
MAX_NEW_NOTE_NAME = 120


def is_program(path):
    """Whether opening `path` could run it: by its name, its executable bit,
    or its first bytes (a script's "#!" line, a compiled program)."""
    if os.path.splitext(path)[1].lower() in PROGRAM_SUFFIXES:
        return True
    try:
        mode = os.stat(path).st_mode
        if stat.S_ISREG(mode) and mode & 0o111:
            return True
        with open(path, "rb") as handle:
            head = handle.read(4)
    except OSError:
        return True                      # cannot tell: treat as one
    return head.startswith(b"#!") or head == b"\x7fELF"


def plain_tip(text):
    """`text` as a tooltip that Qt will not read as rich text."""
    return "<span>%s</span>" % html.escape(text)


#: The distribution packages that bring Qt WebEngine for PyQt6.
ENGINE_PACKAGES = (
    ("Fedora", "sudo dnf install python3-pyqt6-webengine"),
    ("Debian/Ubuntu", "sudo apt install python3-pyqt6.qtwebengine"),
    ("Arch", "sudo pacman -S python-pyqt6-webengine"),
)

WELCOME = """# Markdown Viewer

Open a note with **File › Open** (Ctrl+O), drop one on this window, or
choose *Open With › KSysSupervisor Markdown Viewer* in the file manager.

| Mode | Shortcut | Shows                                                    |
|------|----------|----------------------------------------------------------|
| View | Ctrl+1   | the note as it is meant to look                          |
| Edit | Ctrl+2   | the text on the left, a live preview of it on the right  |

Ctrl+E switches between the two.

> [!tip] Obsidian notes
> Callouts, `[[links]]`, `![[embeds]]`, #tags, ==highlights==, tasks,
> footnotes, math and diagrams are all shown.
"""


def _umask():
    current = os.umask(0)
    os.umask(current)
    return current


def _tip(title, text=""):
    return tool_tip("markdown", title, text)


# ---- the web engine, when there is one -----------------------------------------

#: None: use the web engine whenever it can be imported. The tests set False.
USE_ENGINE = None
_ENGINE = None
_ENGINE_ERROR = ""


#: Files that say whether a program may make the private namespace
#: Chromium's sandbox is built from. Ubuntu 24.04 and later forbid it to
#: programs without an AppArmor profile of their own.
SANDBOX_SWITCHES = (
    ("/proc/sys/kernel/apparmor_restrict_unprivileged_userns", "1"),
    ("/proc/sys/kernel/unprivileged_userns_clone", "0"),
    ("/proc/sys/user/max_user_namespaces", "0"),
)
NO_SANDBOX = "this system does not allow the sandbox the web engine needs"


def sandbox_restricted():
    """Whether this system forbids the namespace Chromium's sandbox needs."""
    for path, forbidding in SANDBOX_SWITCHES:
        try:
            with open(path, encoding="ascii") as handle:
                if handle.read().strip() == forbidding:
                    return True
        except (OSError, ValueError):
            continue
    return False


def sandbox_unavailable():
    """Whether the web engine could not have its sandbox here.

    Without one Chromium refuses to start - and takes the application down
    with it. So unless the user has accepted running it without (see
    SandboxDialog), the preview falls back to rich text, which runs no
    engine at all. The sandbox is what contains a flaw in the engine; it is
    not a protection to drop without asking.
    """
    if os.environ.get("QTWEBENGINE_DISABLE_SANDBOX"):
        return False
    return sandbox_restricted()


#: Whether this process started the engine without its sandbox.
WITHOUT_SANDBOX = False


def prepare_sandbox(without_ok):
    """Whether the engine may be started here, and how.

    True when it can have its sandbox, or when it cannot and the user said
    it may run without one (`without_ok`) - which is then arranged here:
    the engine reads it from the environment when it starts. False when it
    cannot have one and the user did not say so.
    """
    global WITHOUT_SANDBOX
    if not sandbox_unavailable():
        return True
    if not without_ok:
        return False
    os.environ["QTWEBENGINE_DISABLE_SANDBOX"] = "1"
    WITHOUT_SANDBOX = True
    log.warning("The Markdown preview's web engine runs without its sandbox, "
                "as the user chose")
    return True


def forget_engine():
    """Let the next engine_modules() try again, after the user's answer
    about the sandbox changed."""
    global _ENGINE, _ENGINE_ERROR
    if _ENGINE is False and _ENGINE_ERROR == NO_SANDBOX:
        _ENGINE, _ENGINE_ERROR = None, ""


def engine_modules(without_sandbox_ok=False):
    """(QWebEngineView, QWebEnginePage, QWebEngineSettings), or None.

    Imported on first use, and only then: it is a large library, and the
    rest of the application must not pay for it. PyQt6 allows the late import
    because app.py sets AA_ShareOpenGLContexts before the QApplication.
    """
    global _ENGINE, _ENGINE_ERROR
    if USE_ENGINE is False:
        return None
    if _ENGINE is None and not prepare_sandbox(without_sandbox_ok):
        _ENGINE_ERROR = NO_SANDBOX
        log.info("Markdown viewer without Qt WebEngine: %s", _ENGINE_ERROR)
        _ENGINE = False
    if _ENGINE is None:
        try:
            from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
            from PyQt6.QtWebEngineWidgets import QWebEngineView
            _ENGINE = (QWebEngineView, QWebEnginePage, QWebEngineSettings)
        except Exception as exc:          # ImportError, or RuntimeError from Qt
            _ENGINE_ERROR = str(exc) or exc.__class__.__name__
            log.info("Markdown viewer without Qt WebEngine: %s", _ENGINE_ERROR)
            _ENGINE = False
    return _ENGINE or None


def engine_status():
    """One line for About and Diagnostics."""
    if engine_modules():
        note = " (without its sandbox)" if WITHOUT_SANDBOX else ""
        try:
            from PyQt6.QtWebEngineCore import PYQT_WEBENGINE_VERSION_STR
            return "Qt WebEngine %s%s" % (PYQT_WEBENGINE_VERSION_STR, note)
        except ImportError:
            return "Qt WebEngine" + note
    if USE_ENGINE is False:
        return "Qt rich text (web engine switched off)"
    return "Qt rich text (no web engine: %s)" % (_ENGINE_ERROR or "not installed")


_PROFILE = None
_GATE = None


def _engine_profile():
    """(profile, gate) every preview shares.

    The profile is off the record: no cookies, cache, history or local
    storage reach the disk, and none survive the application. The gate sees
    every request the engine is about to make and refuses all but local
    files - and, when the user allowed them, pictures from the web.
    """
    global _PROFILE, _GATE
    if _PROFILE is None:
        from PyQt6.QtWebEngineCore import (QWebEngineProfile,
                                           QWebEngineUrlRequestInfo,
                                           QWebEngineUrlRequestInterceptor)

        class Gate(QWebEngineUrlRequestInterceptor):
            remote_images = False
            blocked = 0

            def interceptRequest(self, info):
                scheme = info.requestUrl().scheme().lower()
                if scheme in ("file", "data", "blob", "qrc"):
                    return
                if (self.remote_images and scheme in ("http", "https")
                        and info.resourceType() ==
                        QWebEngineUrlRequestInfo.ResourceType.ResourceTypeImage
                        and bytes(info.requestMethod()) == b"GET"):
                    return
                Gate.blocked += 1
                info.block(True)

        app = QApplication.instance()
        _PROFILE = QWebEngineProfile(app)          # no name: off the record
        _PROFILE.setHttpCacheType(QWebEngineProfile.HttpCacheType.NoCache)
        _PROFILE.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
        _PROFILE.setSpellCheckEnabled(False)
        # Nothing is ever downloaded: a request to save a file is dropped.
        _PROFILE.downloadRequested.connect(lambda item: item.cancel())
        _GATE = Gate(app)
        _PROFILE.setUrlRequestInterceptor(_GATE)
    return _PROFILE, _GATE


def _web_preview_class():
    QWebEngineView, QWebEnginePage, QWebEngineSettings = engine_modules()

    class Page(QWebEnginePage):
        message = pyqtSignal(dict)

        def javaScriptConsoleMessage(self, level, text, line, source):
            if text.startswith("kss:"):
                try:
                    data = json.loads(text[4:])
                except ValueError:
                    return
                if isinstance(data, dict):
                    self.message.emit(data)
            else:
                log.debug("Markdown preview: %s (%s:%s)", text, source, line)

        def acceptNavigationRequest(self, url, kind, main_frame):
            # Links are handled by kss.js before they navigate; one that
            # still does (a form, a meta refresh) goes to the window as a
            # link and the page stays where it is.
            if kind == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
                self.message.emit({"type": "link", "href": url.toString(),
                                   "raw": url.toString(), "newWindow": False})
                return False
            # The page is only ever the shell the window puts there (which
            # arrives as a data: URL). Nothing may take it anywhere else -
            # no redirect, no form, no frame, no dropped file.
            return main_frame and url.scheme() == "data"

        def createWindow(self, kind):
            return None

    class WebPreview(QWebEngineView):
        """The preview as Chromium draws it."""

        link_clicked = pyqtSignal(str, bool)
        copy_requested = pyqtSignal(str)
        rendered = pyqtSignal(int)
        uses_engine = True

        def __init__(self, parent=None):
            super().__init__(parent)
            profile, self._gate = _engine_profile()
            page = Page(profile, self)
            self.setPage(page)
            settings = page.settings()
            # By name, so an attribute an older Qt lacks is skipped.
            for name, value in (("LocalContentCanAccessFileUrls", True),
                                ("LocalContentCanAccessRemoteUrls", False),
                                ("JavascriptCanOpenWindows", False),
                                ("JavascriptCanAccessClipboard", False),
                                ("JavascriptCanPaste", False),
                                ("LocalStorageEnabled", False),
                                ("PluginsEnabled", False),
                                ("PdfViewerEnabled", False),
                                ("WebGLEnabled", False),
                                ("AllowRunningInsecureContent", False),
                                ("AllowGeolocationOnInsecureOrigins", False),
                                ("AllowWindowActivationFromJavaScript", False),
                                ("HyperlinkAuditingEnabled", False),
                                ("DnsPrefetchEnabled", False),
                                ("NavigateOnDropEnabled", False),
                                ("ScreenCaptureEnabled", False),
                                ("FullScreenSupportEnabled", False),
                                ("AutoLoadIconsForPage", False),
                                ("WebRTCPublicInterfacesOnly", True),
                                ("FocusOnNavigationEnabled", False),
                                ("ErrorPageEnabled", False),
                                ("ScrollAnimatorEnabled", False)):
                attribute = getattr(QWebEngineSettings.WebAttribute, name, None)
                if attribute is not None:
                    settings.setAttribute(attribute, value)
            self._remote_images = False
            page.message.connect(self._message)
            page.loadFinished.connect(self._loaded)
            self.setAcceptDrops(False)
            self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            self.customContextMenuRequested.connect(self._menu)
            self._ready = False
            self._pending = None
            self._pending_anchor = None
            self._base = None
            self._theme = None
            self._generation = 0

        def set_theme(self, theme):
            self._theme = theme
            self.page().setBackgroundColor(QColor(theme["bg"]))
            if self._base:
                self._load_shell()

        def set_base(self, path):
            if path == self._base and self._ready:
                return
            self._base = path
            self._load_shell()

        def _load_shell(self):
            self._ready = False
            nonce = secrets.token_hex(16)
            self.setHtml(mdpage.web_shell(self._theme, nonce,
                                          remote_images=self._remote_images),
                         QUrl.fromLocalFile(self._base))

        def set_remote_images(self, allowed):
            """Let pictures come from the web, or not. Three switches, all of
            which have to agree: the page's policy, the engine's own setting
            for local pages, and the gate on its requests."""
            self._remote_images = bool(allowed)
            type(self._gate).remote_images = self._remote_images
            attribute = QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls
            self.page().settings().setAttribute(attribute, self._remote_images)
            if self._base:
                self._load_shell()

        def _loaded(self, ok):
            self._ready = True
            if self._pending is not None:
                body, self._pending = self._pending, None
                self.show_html(body, self._pending_anchor)
                self._pending_anchor = None

        def show_html(self, body, anchor=None):
            if not self._ready:
                self._pending = body
                self._pending_anchor = anchor or self._pending_anchor
                return
            script = "kssUpdate(%s);" % json.dumps(body)
            if anchor:
                script += "kssScrollToAnchor(%s);" % json.dumps(anchor)
            self.page().runJavaScript(script)

        def scroll_to_line(self, line):
            if self._ready:
                self.page().runJavaScript("kssScrollToLine(%d)" % line)

        def scroll_to_anchor(self, anchor):
            if self._ready:
                self.page().runJavaScript("kssScrollToAnchor(%s)" % json.dumps(anchor))

        def find(self, text, backward=False, done=None):
            flags = QWebEnginePage.FindFlag(0)
            if backward:
                flags |= QWebEnginePage.FindFlag.FindBackward

            def report(result):
                if done:
                    done(result.numberOfMatches() > 0)
            self.page().findText(text, flags, report)

        def clear_find(self):
            self.page().findText("")

        def set_zoom(self, factor):
            self.setZoomFactor(factor)

        def export_pdf(self, path, done):
            self.page().pdfPrintingFinished.connect(
                lambda file, ok: done(ok), Qt.ConnectionType.SingleShotConnection)
            self.page().printToPdf(path)

        def _message(self, data):
            kind = data.get("type")
            if kind == "link":
                self.link_clicked.emit(str(data.get("href") or ""),
                                       bool(data.get("newWindow")))
            elif kind == "copy":
                self.copy_requested.emit(str(data.get("text") or ""))
            elif kind == "rendered":
                self._generation = int(data.get("generation") or 0)
                self.rendered.emit(self._generation)

        def _menu(self, pos):
            menu = QMenu(self)
            request = self.lastContextMenuRequest()
            page = self.page()
            if request is not None and request.linkUrl().isValid():
                menu.addAction(page.action(QWebEnginePage.WebAction.CopyLinkToClipboard))
            if self.hasSelection():
                menu.addAction(page.action(QWebEnginePage.WebAction.Copy))
            menu.addAction(page.action(QWebEnginePage.WebAction.SelectAll))
            menu.exec(self.mapToGlobal(pos))

    return WebPreview


# ---- the preview without the web engine -----------------------------------------

def _tinted_icon(path, colour, size):
    """An SVG icon (drawn in currentColor) as an image in `colour`."""
    try:
        from PyQt6.QtSvg import QSvgRenderer
    except ImportError:
        return QImage()
    try:
        with open(path, encoding="utf-8") as handle:
            svg = handle.read()
    except OSError:
        return QImage()
    svg = svg.replace("currentColor", colour)
    renderer = QSvgRenderer(svg.encode("utf-8"))
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    return image


class RichPreview(QTextBrowser):
    """The preview in Qt's own rich text: everything but math and diagrams."""

    link_clicked = pyqtSignal(str, bool)
    copy_requested = pyqtSignal(str)
    rendered = pyqtSignal(int)
    uses_engine = False

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.setAcceptDrops(False)
        self.anchorClicked.connect(self._clicked)
        self.document().setDocumentMargin(24)
        self._theme = None
        self._images = {}
        self._base_font = QFont(self.font())
        self._generation = 0

    def set_theme(self, theme):
        self._theme = theme
        self._images.clear()
        self.document().setDefaultStyleSheet(mdpage.rich_stylesheet(theme))
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.Base, QColor(theme["bg"]))
        palette.setColor(QPalette.ColorRole.Text, QColor(theme["fg"]))
        self.setPalette(palette)

    def set_base(self, path):
        self.document().setBaseUrl(QUrl.fromLocalFile(path))
        self._images.clear()

    def set_remote_images(self, allowed):
        pass                             # rich text never fetches anything

    def show_html(self, body, anchor=None):
        bar = self.verticalScrollBar()
        position = bar.value()
        base = self.document().baseUrl()
        self.setHtml(mdpage.rich_page(body, self._theme))
        self.document().setBaseUrl(base)
        bar.setValue(position)
        if anchor:
            self.scroll_to_anchor(anchor)
        self._generation += 1
        self.rendered.emit(self._generation)

    def scroll_to_line(self, line, total=None):
        # Rich text keeps no record of which source line made which block,
        # so the preview follows the editor by proportion.
        total = total or max(1, self.property("source_lines") or 1)
        bar = self.verticalScrollBar()
        bar.setValue(int(bar.maximum() * min(1.0, line / max(1, total))))

    def scroll_to_anchor(self, anchor):
        self.scrollToAnchor(anchor)

    def find(self, text, backward=False, done=None):
        flags = QTextDocument.FindFlag(0)
        if backward:
            flags |= QTextDocument.FindFlag.FindBackward
        found = super().find(text, flags)
        if not found:
            cursor = self.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End if backward
                                else QTextCursor.MoveOperation.Start)
            self.setTextCursor(cursor)
            found = super().find(text, flags)
        if done:
            done(found)

    def clear_find(self):
        cursor = self.textCursor()
        cursor.clearSelection()
        self.setTextCursor(cursor)

    def set_zoom(self, factor):
        font = QFont(self._base_font)
        size = self._base_font.pointSizeF()
        if size > 0:
            font.setPointSizeF(size * factor * 1.2)
        self.setFont(font)
        self.document().setDefaultFont(font)

    def export_pdf(self, path, done):
        try:
            from PyQt6.QtPrintSupport import QPrinter
        except ImportError:
            done(False)
            return
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(path)
        self.document().print(printer)
        done(os.path.isfile(path))

    def _clicked(self, url):
        if not url.scheme() and url.hasFragment() and not url.path():
            self.scroll_to_anchor(url.fragment())
            return
        if url.isRelative():
            url = self.document().baseUrl().resolved(url)
        self.link_clicked.emit(url.toString(), False)

    def _max_image_width(self):
        return max(64, self.viewport().width() - 2 * 24 - 24)

    def loadResource(self, kind, url):
        if kind == QTextDocument.ResourceType.ImageResource.value:
            if url.scheme() == "kss-icon":
                callout = url.path()
                rgb = mdparse.CALLOUTS.get(callout, mdparse.CALLOUTS["note"])
                colour = "rgb(%s)" % rgb[0]
                path = os.path.join(mdpage.ASSETS_DIR, "icons", rgb[1] + ".svg")
                return _tinted_icon(path, colour, 32)
            if url.isRelative():
                url = self.document().baseUrl().resolved(url)
            if url.isLocalFile():
                key = url.toLocalFile()
                if key not in self._images:
                    # A regular file of a sane size: a note must not make
                    # the window read a device or wait on a pipe.
                    try:
                        info = os.stat(key)
                        usable = stat.S_ISREG(info.st_mode) and \
                            info.st_size <= MAX_IMAGE_BYTES
                    except OSError:
                        usable = False
                    image = QImage(key) if usable else QImage()
                    width = self._max_image_width()
                    if not image.isNull() and image.width() > width:
                        image = image.scaledToWidth(
                            width, Qt.TransformationMode.SmoothTransformation)
                    self._images[key] = image
                return self._images[key]
            return None
        # Nothing else is ever loaded on a note's say-so: no stylesheet, no
        # document, nothing from the network.
        return None


# ---- the editor -----------------------------------------------------------------

class MarkdownHighlighter(QSyntaxHighlighter):
    """Colour for the text being edited: headings, emphasis, code, links,
    tags, quotes, and fenced code blocks as a whole."""

    IN_FENCE = 1
    IN_FRONT = 2
    IN_MATH = 3

    def __init__(self, document, theme):
        super().__init__(document)
        self.set_theme(theme)

    def set_theme(self, t):
        def fmt(colour=None, bold=False, italic=False, background=None,
                mono=False, strike=False):
            f = QTextCharFormat()
            if colour:
                f.setForeground(QColor(colour))
            if bold:
                f.setFontWeight(QFont.Weight.Bold)
            if italic:
                f.setFontItalic(True)
            if background:
                f.setBackground(QColor(background))
            if strike:
                f.setFontStrikeOut(True)
            return f
        s = t["syntax"]
        self.formats = {
            "heading": fmt(t["accent"], bold=True),
            "marker": fmt(t["faint"]),
            "bold": fmt(bold=True),
            "italic": fmt(italic=True),
            "strike": fmt(t["dim"], strike=True),
            "mark": fmt(background=t["mark"]),
            "code": fmt(s["str"], background=t["code_bg"]),
            "fence": fmt(s["com"], background=t["code_bg"]),
            "block": fmt(None, background=t["code_bg"]),
            "link": fmt(t["link"]),
            "url": fmt(t["faint"]),
            "tag": fmt(t["accent"]),
            "quote": fmt(t["dim"]),
            "callout": fmt(s["kw"], bold=True),
            "list": fmt(t["accent"], bold=True),
            "comment": fmt(t["faint"], italic=True),
            "math": fmt(s["num"]),
            "front": fmt(s["key"]),
            "html": fmt(s["tag"]),
        }
        self.rehighlight()

    RULES = [
        ("html", re.compile(r"</?[A-Za-z][^>\n]*>")),
        ("math", re.compile(r"\$[^\s$](?:[^$\n]*[^\s$])?\$")),
        ("bold", re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1")),
        ("italic", re.compile(r"(?<![*\w])(\*|_)(?=[^\s*_])(.+?)(?<=[^\s*_])\1(?![*\w])")),
        ("strike", re.compile(r"~~(?=\S)(.+?)(?<=\S)~~")),
        ("mark", re.compile(r"==(?=\S)(.+?)(?<=\S)==")),
        ("link", re.compile(r"!?\[\[[^\]\n]+\]\]")),
        ("link", re.compile(r"!?\[[^\]\n]*\]\([^)\n]*\)")),
        ("url", re.compile(r"https?://[^\s<>)\]]+")),
        ("tag", re.compile(r"(?:(?<=\s)|^)#[^\s#!\"$%&'()*+,.:;<=>?@\[\\\]^`{|}~]*[^\s#\d!\"$%&'()*+,.:;<=>?@\[\\\]^`{|}~][^\s#!\"$%&'()*+,.:;<=>?@\[\\\]^`{|}~]*")),
        ("code", re.compile(r"(`+)(?!`).+?(?<!`)\1(?!`)")),
        ("comment", re.compile(r"%%.*?%%|<!--.*?-->")),
    ]
    HEADING = re.compile(r"^ {0,3}#{1,6}(?:[ \t]|$)")
    LIST = re.compile(r"^\s*(?:[-+*]|\d{1,9}[.)])(?:[ \t]+\[.\])?(?=[ \t]|$)")
    QUOTE = re.compile(r"^(\s*>)+")
    CALLOUT = re.compile(r"^(\s*>)+\s*\[![^\]]+\][+-]?")
    FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")

    def highlightBlock(self, text):
        previous = self.previousBlockState()
        number = self.currentBlock().blockNumber()
        if number == 0 and text.rstrip() == "---":
            self.setFormat(0, len(text), self.formats["marker"])
            self.setCurrentBlockState(self.IN_FRONT)
            return
        if previous == self.IN_FRONT:
            if text.rstrip() in ("---", "..."):
                self.setFormat(0, len(text), self.formats["marker"])
                self.setCurrentBlockState(0)
            else:
                key = re.match(r"^\s*-?\s*[^:]+:", text)
                if key:
                    self.setFormat(0, key.end(), self.formats["front"])
                self.setCurrentBlockState(self.IN_FRONT)
            return
        if previous == self.IN_FENCE:
            self.setFormat(0, len(text), self.formats["block"])
            if self.FENCE.match(text):
                self.setFormat(0, len(text), self.formats["fence"])
                self.setCurrentBlockState(0)
            else:
                self.setCurrentBlockState(self.IN_FENCE)
            return
        if previous == self.IN_MATH:
            self.setFormat(0, len(text), self.formats["math"])
            self.setCurrentBlockState(0 if "$$" in text else self.IN_MATH)
            return
        self.setCurrentBlockState(0)
        if self.FENCE.match(text):
            self.setFormat(0, len(text), self.formats["fence"])
            self.setCurrentBlockState(self.IN_FENCE)
            return
        stripped = text.strip()
        if stripped.startswith("$$"):
            self.setFormat(0, len(text), self.formats["math"])
            if stripped == "$$" or stripped.count("$$") == 1:
                self.setCurrentBlockState(self.IN_MATH)
            return
        if self.HEADING.match(text):
            self.setFormat(0, len(text), self.formats["heading"])
            return
        match = self.CALLOUT.match(text)
        if match:
            self.setFormat(0, len(text), self.formats["quote"])
            self.setFormat(0, match.end(), self.formats["callout"])
        else:
            match = self.QUOTE.match(text)
            if match:
                self.setFormat(0, len(text), self.formats["quote"])
                self.setFormat(0, match.end(), self.formats["marker"])
        match = self.LIST.match(text)
        if match:
            self.setFormat(0, match.end(), self.formats["list"])
        for name, pattern in self.RULES:
            for found in pattern.finditer(text):
                self.setFormat(found.start(), found.end() - found.start(),
                               self.formats[name])


class MarkdownEditor(QPlainTextEdit):
    """Plain text, with the few keys that make writing Markdown easier:
    Enter continues a list (and ends it on an empty item), Ctrl+B and Ctrl+I
    wrap the selection."""

    files_dropped = pyqtSignal(list)

    LIST_ITEM = re.compile(r"^(\s*(?:>\s*)*)([-+*]|(\d{1,9})([.)]))([ \t]+)"
                           r"(\[[^\]]\][ \t]+)?(.*)$")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFont(fixed_font())
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 4)
        self.document().setDocumentMargin(12)
        # Changing the margin counts as an edit to QTextDocument.
        self.document().setModified(False)

    def keyPressEvent(self, event):
        key, mods = event.key(), event.modifiers()
        ctrl = mods & Qt.KeyboardModifier.ControlModifier
        if ctrl and key == Qt.Key.Key_B:
            self.wrap_selection("**")
            return
        if ctrl and key == Qt.Key.Key_I:
            self.wrap_selection("*")
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not mods & (
                Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier):
            if self.continue_list():
                return
        super().keyPressEvent(event)

    def wrap_selection(self, marker):
        cursor = self.textCursor()
        text = cursor.selectedText()
        cursor.beginEditBlock()
        cursor.insertText(marker + text + marker)
        if not text:
            cursor.movePosition(QTextCursor.MoveOperation.Left,
                                QTextCursor.MoveMode.MoveAnchor, len(marker))
        cursor.endEditBlock()
        self.setTextCursor(cursor)

    def continue_list(self):
        cursor = self.textCursor()
        if cursor.hasSelection():
            return False
        block = cursor.block()
        text = block.text()
        if cursor.positionInBlock() != len(text):
            return False
        match = self.LIST_ITEM.match(text)
        if not match:
            return False
        lead, marker, number, delim, gap, task, rest = match.groups()
        cursor.beginEditBlock()
        if not rest.strip():
            # An empty item ends the list, as in every editor that does this.
            cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock,
                                QTextCursor.MoveMode.KeepAnchor)
            cursor.insertText(lead.rstrip() if lead.strip() else "")
        else:
            if number is not None:
                marker = "%d%s" % (int(number) + 1, delim)
            cursor.insertText("\n" + lead + marker + gap + ("[ ] " if task else ""))
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self.ensureCursorVisible()
        return True

    def first_visible_line(self):
        block = self.firstVisibleBlock()
        return block.blockNumber() if block.isValid() else 0

    def canInsertFromMimeData(self, source):
        if source.hasUrls() and any(u.isLocalFile() for u in source.urls()):
            return True
        return super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source):
        if source.hasUrls():
            paths = [u.toLocalFile() for u in source.urls() if u.isLocalFile()]
            if paths:
                self.files_dropped.emit(paths)
                return
        super().insertFromMimeData(source)


class FindBar(QFrame):
    """Find in the note: Enter for the next match, Shift+Enter the last."""

    search = pyqtSignal(str, bool)
    closed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.addWidget(QLabel("Find:"))
        self.field = QLineEdit()
        self.field.setClearButtonEnabled(True)
        self.field.setPlaceholderText("Text in the note")
        self.field.returnPressed.connect(lambda: self._go(False))
        self.field.textChanged.connect(lambda: self._go(False))
        layout.addWidget(self.field, 1)
        for icon, tip, backward in (("go-up", "Previous match (Shift+F3)", True),
                                    ("go-down", "Next match (F3)", False)):
            button = QToolButton()
            button.setIcon(QIcon.fromTheme(icon))
            button.setToolTip(tip)
            button.setAutoRaise(True)
            button.clicked.connect(lambda _=False, b=backward: self._go(b))
            layout.addWidget(button)
        self.status = QLabel("")
        self.status.setForegroundRole(QPalette.ColorRole.PlaceholderText)
        layout.addWidget(self.status)
        close = QToolButton()
        close.setIcon(QIcon.fromTheme("window-close", QIcon.fromTheme("dialog-close")))
        close.setToolTip("Close (Esc)")
        close.setAutoRaise(True)
        close.clicked.connect(self.close_bar)
        layout.addWidget(close)
        self.hide()

    def _go(self, backward):
        self.search.emit(self.field.text(), backward)

    def open_bar(self, text=None):
        if text is not None:
            self.field.setText(text)
        self.show()
        self.field.setFocus()
        self.field.selectAll()

    def close_bar(self):
        self.hide()
        self.closed.emit()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close_bar()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and \
                event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self._go(True)
            return
        super().keyPressEvent(event)


class InfoBar(QFrame):
    """A line across the top of the window that can be dismissed."""

    dismissed = pyqtSignal()
    action = pyqtSignal()

    def __init__(self, text, parent=None, button=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setAutoFillBackground(True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 6, 6, 6)
        icon = QLabel()
        icon.setPixmap(QIcon.fromTheme("dialog-information").pixmap(QSize(22, 22)))
        layout.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        self.label = WrappedLabel(text)
        self.label.setTextFormat(Qt.TextFormat.RichText)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.label, 1)
        self.button = None
        if button:
            self.button = QPushButton(button)
            self.button.clicked.connect(self.action)
            layout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignTop)
        close = QToolButton()
        close.setIcon(QIcon.fromTheme("window-close", QIcon.fromTheme("dialog-close")))
        close.setToolTip("Don't show this again")
        close.setAutoRaise(True)
        close.clicked.connect(self._dismiss)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)

    def _dismiss(self):
        self.hide()
        self.dismissed.emit()


class SandboxDialog(QDialog):
    """Asks whether the web engine may run without its sandbox, and makes
    sure the answer is an informed one: the button that says yes stays
    greyed until the risk has been ticked as understood."""

    WIDTH = 520

    TEXT = (
        "<p>This system (Ubuntu 24.04 and later, among others) does not let "
        "programs build the sandbox the web engine runs in. That is why "
        "diagrams and math are shown as their source here.</p>"
        "<p>The web engine can run without it. What that means:</p>"
        "<ul>"
        "<li>The sandbox is the wall around the engine. If a note were made "
        "to exploit a flaw in the engine itself, the sandbox is what stops "
        "it there. <b>Without it, such a note could do anything you can: "
        "read, change or delete your files, and start programs.</b></li>"
        "<li>The viewer's own defences stay on: scripts in a note are "
        "refused, nothing is fetched from the internet unless you allow "
        "pictures, and links never start programs. A note would have to get "
        "past those and also exploit a flaw in the engine. That is unlikely "
        "- but not impossible, and more likely the older the engine is.</li>"
        "<li><b>Your own notes are no risk.</b> Notes from other people - "
        "downloaded, cloned from the web, received - are where the risk "
        "is.</li>"
        "</ul>"
        "<p>You can turn this off again at any time in <b>View</b>.</p>")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Draw Diagrams and Math Without the Sandbox?")
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        head = QHBoxLayout()
        icon = QLabel()
        icon.setPixmap(QIcon.fromTheme("dialog-warning").pixmap(QSize(32, 32)))
        head.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        self.text = WrappedLabel(self.TEXT)
        self.text.setTextFormat(Qt.TextFormat.RichText)
        head.addWidget(self.text, 1)
        layout.addLayout(head)
        self.understood = QCheckBox(
            "I understand the risk: run the web engine without its sandbox")
        layout.addWidget(self.understood)
        buttons = QDialogButtonBox()
        self.accept_button = buttons.addButton(
            "Turn On", QDialogButtonBox.ButtonRole.AcceptRole)
        self.accept_button.setEnabled(False)
        cancel = buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        cancel.setDefault(True)
        self.understood.toggled.connect(self.accept_button.setEnabled)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.setFixedWidth(self.WIDTH)
        margins = layout.contentsMargins()
        self.setFixedHeight(layout.totalHeightForWidth(
            self.WIDTH - margins.left() - margins.right())
            + margins.top() + margins.bottom())

    def _accept(self):
        if self.understood.isChecked():
            self.accept()


# ---- the window -----------------------------------------------------------------

_WINDOWS = []


def open_window(path=None, settings=None, mode=None):
    """Open a viewer window, or raise the one already showing `path`."""
    if path:
        wanted = os.path.abspath(path)
        for window in list(_WINDOWS):
            if window.path == wanted:
                window.show()
                window.raise_()
                window.activateWindow()
                return window
    window = MarkdownWindow(path, settings=settings, mode=mode)
    window.show()
    return window


class MarkdownWindow(QMainWindow):

    def __init__(self, path=None, settings=None, mode=None):
        # Parentless: its own taskbar entry, open beside the sensors or alone.
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        _WINDOWS.append(self)
        self.destroyed.connect(lambda *_: _WINDOWS.remove(self)
                               if self in _WINDOWS else None)
        self.settings = settings or QSettings("KSysSupervisor", "Settings")
        self.path = None
        self.vault = None
        self._loaded_text = ""
        self._history = []
        self._future = []
        self._doc = None
        self._closing = False
        self.mode = mode if mode is not None else self._setting("mode", VIEW)
        self.mode = _OLD_MODES.get(self.mode, self.mode)
        if self.mode not in MODES:
            self.mode = VIEW
        self.breaks = self._setting("breaks", True, bool)
        self.zoom = self._setting("zoom", 1.0, float)
        self.theme = self._make_theme()

        self.editor = MarkdownEditor()
        self.editor.files_dropped.connect(self._dropped)
        self.highlighter = MarkdownHighlighter(self.editor.document(), self.theme)
        self.without_sandbox = self._setting("engine_without_sandbox", False, bool)
        self.remote_images = self._setting("remote_images", False, bool)
        self.preview = self._make_preview()
        self._wire_preview(self.preview)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self.editor)
        self.splitter.addWidget(self.preview)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)

        self.find_bar = FindBar()
        self.find_bar.search.connect(self._find)
        self.find_bar.closed.connect(self._find_closed)

        central = QWidget()
        column = QVBoxLayout(central)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.info_bar = None
        if not self.preview.uses_engine and not self._setting(
                "engine_note_dismissed", False, bool):
            no_sandbox = _ENGINE_ERROR == NO_SANDBOX
            self.info_bar = InfoBar(
                self._engine_note(),
                button="Draw Them Anyway..." if no_sandbox else None)
            self.info_bar.dismissed.connect(
                lambda: self.settings.setValue("markdown/engine_note_dismissed", True))
            self.info_bar.action.connect(self.ask_without_sandbox)
            column.addWidget(self.info_bar)
        column.addWidget(self.splitter, 1)
        column.addWidget(self.find_bar)
        self.setCentralWidget(central)

        self.path_label = QLabel()
        # A file name is text, whatever it looks like.
        self.path_label.setTextFormat(Qt.TextFormat.PlainText)
        self.path_label.setForegroundRole(QPalette.ColorRole.PlaceholderText)
        self.path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.words_label = QLabel()
        self.words_label.setForegroundRole(QPalette.ColorRole.PlaceholderText)
        # Always in sight while it is so: the engine runs without its wall.
        self.sandbox_label = QLabel("No sandbox")
        self.sandbox_label.setToolTip(_tip(
            "No Sandbox",
            "The preview's web engine runs without its sandbox, as chosen "
            "in View. Turn that off there to have it back."))
        self.sandbox_label.setVisible(self.preview.uses_engine and WITHOUT_SANDBOX)
        self.statusBar().addWidget(self.path_label, 1)
        self.statusBar().addPermanentWidget(self.sandbox_label)
        self.statusBar().addPermanentWidget(self.words_label)
        self.statusBar().setSizeGripEnabled(True)

        self.watcher = QFileSystemWatcher(self)
        self.watcher.fileChanged.connect(lambda _: self._disk_timer.start())
        self._disk_timer = QTimer(self, singleShot=True, interval=300)
        self._disk_timer.timeout.connect(self._check_disk)
        self._render_timer = QTimer(self, singleShot=True, interval=RENDER_DELAY_MIN_MS)
        self._render_timer.timeout.connect(self.render)
        self._sync_timer = QTimer(self, singleShot=True, interval=SYNC_DELAY_MS)
        self._sync_timer.timeout.connect(self._sync_preview)
        self.editor.textChanged.connect(self._render_timer.start)
        self.editor.verticalScrollBar().valueChanged.connect(
            lambda _: self._sync_timer.start() if self.mode == EDIT else None)
        self.editor.document().modificationChanged.connect(self.setWindowModified)

        self._build_actions()
        self._build_menus()
        self._build_toolbar()
        self.setAcceptDrops(True)
        self._restore_geometry()
        self.set_mode(self.mode, save=False)
        self.preview.set_zoom(self.zoom)
        self._set_title()

        if path:
            if not self.open_path(path, record=False):
                self._show_welcome()
        else:
            self._show_welcome()

    # ---- settings ---------------------------------------------------------------

    def _setting(self, name, default, kind=None):
        value = self.settings.value("markdown/" + name, default)
        if kind is bool:
            if isinstance(value, str):
                return value.lower() in ("1", "true", "yes")
            return bool(value)
        if kind is float:
            try:
                return float(value)
            except (TypeError, ValueError):
                return default
        return value

    def _restore_geometry(self):
        saved = self.settings.value("markdown_window_geometry")
        if saved is not None and hasattr(saved, "isEmpty") and not saved.isEmpty():
            self.restoreGeometry(saved)
        else:
            self.resize(*fit_on_screen(self, 1100, 800))
        state = self.settings.value("markdown_splitter")
        if state is not None and hasattr(state, "isEmpty") and not state.isEmpty():
            self.splitter.restoreState(state)

    def _save_geometry(self):
        try:
            self.settings.setValue("markdown_window_geometry", self.saveGeometry())
            if self.mode == EDIT:
                self.settings.setValue("markdown_splitter", self.splitter.saveState())
        except Exception:
            log.exception("Could not save the Markdown window geometry")

    # ---- building -----------------------------------------------------------------

    def _wire_preview(self, preview):
        preview.set_remote_images(self.remote_images)
        preview.set_theme(self.theme)
        preview.link_clicked.connect(self._link)
        preview.copy_requested.connect(
            lambda text: QGuiApplication.clipboard().setText(text))

    def _make_preview(self):
        if engine_modules(self.without_sandbox):
            try:
                return _web_preview_class()(self)
            except Exception:
                log.exception("The web preview could not be built; using rich text")
        return RichPreview(self)

    def _make_theme(self):
        palette = self.palette()
        font = QApplication.font()
        points = font.pointSizeF()
        pixels = round(points * 96 / 72 * 1.2) if points > 0 else 16
        return mdpage.theme(
            base=palette.color(QPalette.ColorRole.Base).name(),
            text=palette.color(QPalette.ColorRole.Text).name(),
            accent=palette.color(QPalette.ColorRole.Highlight).name(),
            link=palette.color(QPalette.ColorRole.Link).name(),
            font_family=font.family() or "sans-serif",
            font_px=max(12, pixels),
            mono_family=fixed_font().family() or "monospace")

    def _action(self, text, icon=None, shortcut=None, slot=None, tip=None):
        action = QAction(text, self)
        if icon:
            action.setIcon(QIcon.fromTheme(icon))
        if shortcut:
            if isinstance(shortcut, (list, tuple)):
                action.setShortcuts([QKeySequence(s) for s in shortcut])
            else:
                action.setShortcut(QKeySequence(shortcut))
        if slot:
            action.triggered.connect(slot)
        if tip:
            action.setToolTip(tip)
        self.addAction(action)
        return action

    def _build_actions(self):
        S = QKeySequence.StandardKey
        self.open_action = self._action("&Open...", "document-open", S.Open,
                                        self.choose_file, "Open a note (Ctrl+O)")
        self.save_action = self._action("&Save", "document-save", S.Save,
                                        self.save, "Save (Ctrl+S)")
        self.save_as_action = self._action("Save &As...", "document-save-as",
                                           S.SaveAs, self.save_as)
        self.reload_action = self._action("&Reload", "view-refresh", "F5",
                                          self.reload, "Read the file again (F5)")
        self.pdf_action = self._action("&Export as PDF...", "document-export",
                                       None, self.export_pdf)
        self.close_action = self._action("&Close", "window-close", S.Close,
                                         self.close)
        self.back_action = self._action("Back", "go-previous", "Alt+Left",
                                        self.back, "Back to the last note (Alt+Left)")
        self.forward_action = self._action("Forward", "go-next", "Alt+Right",
                                           self.forward, "Forward (Alt+Right)")
        self.find_action = self._action("&Find...", "edit-find", S.Find,
                                        self.open_find, "Find in the note (Ctrl+F)")
        self.find_next_action = self._action(
            "Find &Next", None, "F3", lambda: self._find(self.find_bar.field.text(), False))
        self.find_prev_action = self._action(
            "Find Pre&vious", None, "Shift+F3",
            lambda: self._find(self.find_bar.field.text(), True))
        self.zoom_in_action = self._action("Zoom &In", "zoom-in", [S.ZoomIn, "Ctrl+="],
                                           lambda: self.set_zoom(self.zoom * 1.1))
        self.zoom_out_action = self._action("Zoom &Out", "zoom-out", S.ZoomOut,
                                            lambda: self.set_zoom(self.zoom / 1.1))
        self.zoom_reset_action = self._action("&Actual Size", "zoom-original",
                                              "Ctrl+0", lambda: self.set_zoom(1.0))
        self.breaks_action = self._action("Keep &Line Breaks", None, None, None)
        self.breaks_action.setCheckable(True)
        self.breaks_action.setChecked(self.breaks)
        self.breaks_action.setToolTip(_tip(
            "Keep Line Breaks",
            "Show a new line wherever the text has one, as Obsidian does. "
            "Off, lines run together into paragraphs as in plain Markdown."))
        self.breaks_action.toggled.connect(self._set_breaks)
        self.remote_action = self._action("Load Pictures from the &Internet",
                                          None, None, None)
        self.remote_action.setCheckable(True)
        self.remote_action.setChecked(self.remote_images)
        self.remote_action.setEnabled(self.preview.uses_engine)
        self.remote_action.setToolTip(_tip(
            "Load Pictures from the Internet",
            "Off, a note shows only pictures that are on this computer, and "
            "opening it contacts nobody. On, pictures a note links from the "
            "web are fetched - which tells their servers that the note was "
            "opened, when, and from which address. Nothing but pictures is "
            "ever fetched." if self.preview.uses_engine else
            "The preview without the web engine never uses the network."))
        self.remote_action.toggled.connect(self._set_remote_images)
        self.sandbox_action = self._action(
            "Draw Diagrams Without the &Sandbox...", None, None, None)
        self.sandbox_action.setCheckable(True)
        self.sandbox_action.setChecked(self.without_sandbox)
        self.sandbox_action.setVisible(sandbox_restricted())
        self.sandbox_action.setToolTip(_tip(
            "Draw Diagrams Without the Sandbox",
            "This system does not allow the sandbox the web engine runs in. "
            "On, the engine runs without it, to draw diagrams and math - "
            "a risk with notes from other people. Asks first."))
        self.sandbox_action.triggered.connect(self._sandbox_toggled)

        self.mode_group = QActionGroup(self)
        self.mode_actions = {}
        for mode, text, icon, key, tip in (
                (VIEW, "&View", "view-preview", "Ctrl+1",
                 "The note as it is meant to look (Ctrl+1)"),
                (EDIT, "&Edit", "document-edit", "Ctrl+2",
                 "The text on the left, and on the right a preview that "
                 "follows it as you type (Ctrl+2)")):
            action = self._action(text, icon, key, None, tip)
            action.setCheckable(True)
            action.setData(mode)
            action.triggered.connect(lambda _=False, m=mode: self.set_mode(m))
            self.mode_group.addAction(action)
            self.mode_actions[mode] = action
        self.toggle_action = self._action("Toggle Reading and Editing", None, "Ctrl+E",
                                          self.toggle_mode)

        self.entry_action = self._action("Show in \"Open With\"", None, None,
                                         self.add_open_with)
        self.default_action = self._action("Open Markdown Files with This Viewer",
                                           None, None, self.make_default)
        self.about_action = self._action("&About the Markdown Viewer", "help-about",
                                         None, self.about)
        self._update_history_actions()

    def _build_menus(self):
        bar = self.menuBar()
        file_menu = Menu("&File", self)
        bar.addMenu(file_menu)
        file_menu.addAction(self.open_action)
        self.recent_menu = Menu("Open &Recent", file_menu)
        self.recent_menu.aboutToShow.connect(self._fill_recent)
        file_menu.addMenu(self.recent_menu)
        file_menu.addSeparator()
        file_menu.addAction(self.save_action)
        file_menu.addAction(self.save_as_action)
        file_menu.addAction(self.reload_action)
        file_menu.addAction(self.pdf_action)
        file_menu.addSeparator()
        file_menu.addAction(self.close_action)

        edit_menu = Menu("&Edit", self)
        bar.addMenu(edit_menu)
        undo = edit_menu.addAction(QIcon.fromTheme("edit-undo"), "&Undo")
        undo.setShortcut(QKeySequence.StandardKey.Undo)
        undo.triggered.connect(self.editor.undo)
        redo = edit_menu.addAction(QIcon.fromTheme("edit-redo"), "&Redo")
        redo.setShortcut(QKeySequence.StandardKey.Redo)
        redo.triggered.connect(self.editor.redo)
        self.editor.undoAvailable.connect(undo.setEnabled)
        self.editor.redoAvailable.connect(redo.setEnabled)
        undo.setEnabled(False)
        redo.setEnabled(False)
        edit_menu.addSeparator()
        edit_menu.addAction(self.find_action)
        edit_menu.addAction(self.find_next_action)
        edit_menu.addAction(self.find_prev_action)

        view_menu = Menu("&View", self)
        bar.addMenu(view_menu)
        for mode in MODES:
            view_menu.addAction(self.mode_actions[mode])
        view_menu.addAction(self.toggle_action)
        view_menu.addSeparator()
        view_menu.addAction(self.back_action)
        view_menu.addAction(self.forward_action)
        view_menu.addSeparator()
        view_menu.addAction(self.zoom_in_action)
        view_menu.addAction(self.zoom_out_action)
        view_menu.addAction(self.zoom_reset_action)
        view_menu.addSeparator()
        view_menu.addAction(self.breaks_action)
        view_menu.addAction(self.remote_action)
        view_menu.addAction(self.sandbox_action)
        view_menu.setToolTipsVisible(True)

        help_menu = Menu("&Help", self)
        bar.addMenu(help_menu)
        help_menu.addAction(self.entry_action)
        help_menu.addAction(self.default_action)
        help_menu.addSeparator()
        help_menu.addAction(self.about_action)
        help_menu.aboutToShow.connect(self._update_help_actions)
        help_menu.setToolTipsVisible(True)

    def _build_toolbar(self):
        bar = QToolBar("Main", self)
        bar.setObjectName("markdown-toolbar")
        bar.setMovable(False)
        bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        bar.setIconSize(QSize(18, 18))
        bar.addAction(self.open_action)
        bar.addAction(self.save_action)
        bar.addAction(self.reload_action)
        bar.addSeparator()
        bar.addAction(self.back_action)
        bar.addAction(self.forward_action)
        bar.addSeparator()
        for mode in MODES:
            bar.addAction(self.mode_actions[mode])
            button = bar.widgetForAction(self.mode_actions[mode])
            if button is not None:
                button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding,
                             QSizePolicy.Policy.Preferred)
        bar.addWidget(spacer)
        bar.addAction(self.find_action)
        bar.addAction(self.zoom_out_action)
        bar.addAction(self.zoom_in_action)
        # An icon theme without one of these icons would leave a button with
        # nothing on it, or - as text - a toolbar of words too wide for the
        # window. Every action is in the menus too, so it stays there alone.
        modes = set(self.mode_actions.values())
        for action in bar.actions():
            if action.icon().isNull() and action not in modes and \
                    not action.isSeparator() and bar.widgetForAction(action) is not None \
                    and isinstance(bar.widgetForAction(action), QToolButton):
                bar.removeAction(action)
        self.addToolBar(bar)
        self.toolbar = bar

    def _engine_note(self):
        lines = ["<b>Diagrams and math are shown as their source.</b> "
                 "Drawing them needs Qt WebEngine, which this copy cannot use."]
        if _ENGINE_ERROR == NO_SANDBOX:
            lines[-1] = ("Drawing them needs Qt WebEngine, and this system "
                         "does not allow the sandbox it runs in (Ubuntu 24.04 "
                         "and later restrict it). Everything else is shown.")
        elif installation.kind() == installation.APPIMAGE:
            lines.append("The <i>-markdown-engine</i> AppImage of each release "
                         "includes it.")
        else:
            lines.append("Install it, then open the viewer again: " + "; ".join(
                "%s: <code>%s</code>" % pair for pair in ENGINE_PACKAGES) + ".")
        return " ".join(lines)

    # ---- modes and display ----------------------------------------------------

    def set_mode(self, mode, save=True):
        mode = _OLD_MODES.get(mode, mode)
        if mode not in MODES:
            return
        if self.mode == EDIT and mode != EDIT:
            self.settings.setValue("markdown_splitter", self.splitter.saveState())
        self.mode = mode
        self.editor.setVisible(mode != VIEW)
        self.preview.setVisible(True)
        self.mode_actions[mode].setChecked(True)
        if mode == EDIT and self.splitter.sizes()[0] == 0:
            half = max(1, self.splitter.width() // 2)
            self.splitter.setSizes([half, half])
        if mode != VIEW:
            self.editor.setFocus()
        else:
            self.preview.setFocus()
        if self._render_timer.isActive():
            self._render_timer.stop()
            self.render()
        if mode == EDIT:
            self._sync_preview()
        if save:
            self.settings.setValue("markdown/mode", mode)

    def toggle_mode(self):
        if self.mode == VIEW:
            self.set_mode(EDIT)
        else:
            self.set_mode(VIEW)

    def set_zoom(self, factor):
        self.zoom = max(0.5, min(3.0, round(factor, 3)))
        self.preview.set_zoom(self.zoom)
        self.settings.setValue("markdown/zoom", self.zoom)

    def _sandbox_toggled(self, checked):
        if checked:
            self.sandbox_action.setChecked(False)
            self.ask_without_sandbox()
            return
        self.without_sandbox = False
        self.settings.setValue("markdown/engine_without_sandbox", False)
        if WITHOUT_SANDBOX:
            self.tell("The web engine keeps running as it is until the "
                      "application is closed. From the next start, diagrams "
                      "and math are shown as their source again.")

    def ask_without_sandbox(self):
        """The dialog that explains the risk; on yes, the engine is started
        without its sandbox and the preview replaced, here and now."""
        dialog = SandboxDialog(self)
        if self.ask(dialog) != QDialog.DialogCode.Accepted:
            return False
        self.without_sandbox = True
        self.settings.setValue("markdown/engine_without_sandbox", True)
        self.sandbox_action.setChecked(True)
        forget_engine()
        self._swap_preview()
        return True

    def _swap_preview(self):
        """Put a web preview where the rich text one is, if one can be made."""
        if self.preview.uses_engine:
            return
        fresh = self._make_preview()
        if not fresh.uses_engine:
            fresh.deleteLater()
            self.tell("The web engine could not be started; diagrams and "
                      "math stay as their source.", QMessageBox.Icon.Warning)
            return
        self._wire_preview(fresh)
        fresh.set_zoom(self.zoom)
        old = self.preview
        self.splitter.replaceWidget(self.splitter.indexOf(old), fresh)
        old.hide()
        old.deleteLater()
        self.preview = fresh
        self.remote_action.setEnabled(True)
        self.sandbox_label.setVisible(WITHOUT_SANDBOX)
        if self.info_bar is not None:
            self.info_bar.hide()
        self.preview.set_base(self.path or os.path.join(
            os.path.expanduser("~"), "untitled.md"))
        self.render()

    def _set_remote_images(self, on):
        self.remote_images = bool(on)
        self.settings.setValue("markdown/remote_images", self.remote_images)
        self.preview.set_remote_images(self.remote_images)
        self.render()

    def _set_breaks(self, on):
        self.breaks = bool(on)
        self.settings.setValue("markdown/breaks", self.breaks)
        self.render()

    def changeEvent(self, event):
        if event.type() in THEME_EVENTS and getattr(self, "preview", None) is not None:
            theme = self._make_theme()
            if theme != self.theme:
                self.theme = theme
                self.highlighter.set_theme(theme)
                self.preview.set_theme(theme)
                self.render()
        super().changeEvent(event)

    def _output(self):
        if self.preview.uses_engine:
            return mdparse.WebOutput()
        return mdpage.RichOutput(self.theme)

    def render(self, anchor=None):
        """Show the editor's text in the preview."""
        self._render_timer.stop()
        started = time.monotonic()
        text = self.editor.toPlainText()
        if not text.strip() and self.path is None:
            text = WELCOME
        try:
            doc = mdparse.render(text, self._output(), breaks=self.breaks,
                                 resolve=self._resolve, embed=self._embed)
        except Exception:
            log.exception("Could not render the note")
            doc = mdparse.Document("<pre>%s</pre>" % mdparse.esc(text), [],
                                   False, False)
        self._doc = doc
        self.preview.setProperty("source_lines", text.count("\n") + 1)
        self.preview.show_html(doc.html, anchor)
        took = int((time.monotonic() - started) * 1000)
        self._render_timer.setInterval(
            max(RENDER_DELAY_MIN_MS, min(RENDER_DELAY_MAX_MS, took * 3)))
        words = len(re.findall(r"\w+", text)) if self.path or self.editor.toPlainText() else 0
        self.words_label.setText("%d word%s" % (words, "" if words == 1 else "s")
                                 if words else "")

    def _sync_preview(self):
        if self.mode == EDIT:
            self.preview.scroll_to_line(self.editor.first_visible_line())

    def _show_welcome(self):
        self.path = None
        self.vault = None
        self.preview.set_base(os.path.join(os.path.expanduser("~"), "untitled.md"))
        self._set_title()
        self.render()

    def _set_title(self):
        name = os.path.basename(self.path) if self.path else "Untitled"
        self.setWindowTitle("%s[*] - %s" % (name, TITLE))
        self.path_label.setText(self.path or "")
        self.reload_action.setEnabled(self.path is not None)

    # ---- links --------------------------------------------------------------------

    def _resolve(self, target):
        if self.vault is None:
            return None
        found = self.vault.find(target)
        return mdpage.file_url(found) if found else None

    def _embed(self, target):
        if self.vault is None:
            return None
        found = self.vault.find(target)
        if not found or not found.lower().endswith((".md", ".markdown")):
            return None
        try:
            if os.path.getsize(found) > MAX_EMBED_BYTES:
                return None
            with open(found, encoding="utf-8-sig", errors="replace") as handle:
                text = handle.read()
        except OSError:
            return None
        title = os.path.splitext(os.path.basename(found))[0]
        return title, text, mdpage.file_url(found)

    def _link(self, href, new_window=False):
        url = QUrl(href)
        scheme = url.scheme().lower()
        if scheme == "kss-task":
            try:
                self.toggle_task(int(url.path()))
            except ValueError:
                pass
            return
        if scheme == "kss-tag":
            self.open_find("#" + unquote(url.path()))
            return
        if scheme == "kss-wikilink":
            self._missing_note(unquote(url.path()))
            return
        if scheme in ("http", "https", "mailto"):
            QDesktopServices.openUrl(url)
            return
        if scheme == "file" or not scheme:
            if url.host():
                self.statusBar().showMessage(
                    "Links to files on other computers are not opened.", 6000)
                return
            path = url.toLocalFile() if scheme else unquote(url.path())
            self._open_local(os.path.abspath(path), url.fragment() or None,
                             new_window)
            return
        # Whatever else a note names - a network share, another program's
        # own scheme - is not handed to the desktop.
        self.statusBar().showMessage(
            "Links of this kind (%s:) are not opened from a note." % scheme, 6000)

    def _open_local(self, path, anchor=None, new_window=False):
        """Follow a link to a file on this computer.

        A note opens here. A folder opens in the file manager. A program is
        never started. Anything else is a document: inside the vault it
        opens with its usual application, outside it only after a yes.
        """
        if self.path and path == self.path and anchor:
            self.preview.scroll_to_anchor(anchor)
            return
        if not os.path.exists(path):
            self.tell("There is no file at\n%s" % path)
            return
        if os.path.isdir(path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
            return
        if not os.path.isfile(path):
            self.tell("This is not an ordinary file, so it is not opened:\n%s" % path)
            return
        if path.lower().endswith(MARKDOWN_SUFFIXES):
            if new_window:
                window = open_window(path, self.settings)
                if anchor:
                    window.preview.scroll_to_anchor(anchor)
            else:
                self.open_path(path, anchor=anchor)
            return
        if is_program(path):
            self.tell("This link points at a program or a script:\n%s\n\n"
                      "Programs are never started from a note. If you trust "
                      "it, run it yourself from the file manager." % path,
                      QMessageBox.Icon.Warning)
            return
        inside = self.vault is not None and self.vault.contains(path)
        if not inside and not self.confirm(
                "This link opens a file outside the note's folder:\n%s\n\n"
                "Open it with its usual application?" % path):
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def tell(self, text, icon=QMessageBox.Icon.Information):
        """A message with an OK button. Always plain text: what it shows
        often comes from a note or a file name."""
        box = QMessageBox(icon, TITLE, text, QMessageBox.StandardButton.Ok, self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        self.ask(box)

    def confirm(self, text, yes=QMessageBox.StandardButton.Yes,
                no=QMessageBox.StandardButton.No, icon=QMessageBox.Icon.Question):
        """A question; True for `yes`. Plain text, and "no" by default."""
        box = QMessageBox(icon, TITLE, text, yes | no, self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setDefaultButton(no)
        return self.ask(box) == yes

    def _missing_note(self, name):
        if not self.path:
            return
        # The name comes from the note. It may only ever name a new note in
        # this note's own folder: no folders in it, nothing hidden, nothing
        # that is not printable.
        name = name.strip()
        if (not name or len(name) > MAX_NEW_NOTE_NAME or name.startswith(".")
                or any(c in name for c in "/\\\0") or not name.isprintable()):
            self.statusBar().showMessage(
                "There is no such note, and its name cannot be used for a "
                "new one.", 6000)
            return
        folder = os.path.dirname(self.path)
        target = os.path.join(folder, name if name.lower().endswith(".md")
                              else name + ".md")
        if not self.confirm(
                "There is no note called “%s” in this folder or the "
                "vault around it.\n\nCreate it next to this note?\n%s"
                % (name, target)):
            return
        try:
            with open(target, "x", encoding="utf-8") as handle:
                handle.write("")
        except FileExistsError:
            pass
        except OSError as exc:
            self.tell("Could not create the note:\n%s" % exc,
                      QMessageBox.Icon.Warning)
            return
        if self.vault is not None:
            self.vault.forget()
        if self.open_path(target):
            self.set_mode(EDIT)

    def toggle_task(self, line):
        """Tick or untick the task on `line` of the text."""
        block = self.editor.document().findBlockByNumber(line)
        if not block.isValid():
            return
        match = re.match(r"^(\s*(?:>\s*)*(?:[-+*]|\d{1,9}[.)])[ \t]+\[)([^\]])\]",
                         block.text())
        if not match:
            return
        was_clean = not self.editor.document().isModified()
        new = " " if match.group(2) != " " else "x"
        cursor = QTextCursor(block)
        cursor.setPosition(block.position() + match.start(2))
        cursor.setPosition(block.position() + match.end(2),
                           QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(new)
        if was_clean and self.path and self.mode == VIEW:
            self.save()
        self.render()

    # ---- history ------------------------------------------------------------------

    def back(self):
        if not self._history:
            return
        target = self._history[-1]
        current = self.path
        if self.open_path(target, record=False):
            self._history.pop()
            if current:
                self._future.append(current)
        self._update_history_actions()

    def forward(self):
        if not self._future:
            return
        target = self._future[-1]
        current = self.path
        if self.open_path(target, record=False):
            self._future.pop()
            if current:
                self._history.append(current)
        self._update_history_actions()

    def _update_history_actions(self):
        self.back_action.setEnabled(bool(self._history))
        self.forward_action.setEnabled(bool(self._future))

    # ---- files --------------------------------------------------------------------

    def choose_file(self):
        folder = os.path.dirname(self.path) if self.path else \
            self._setting("last_folder", os.path.expanduser("~"))
        path, _ = QFileDialog.getOpenFileName(self, "Open a note", folder, FILE_FILTER)
        if path:
            self.open_path(path)

    def _dropped(self, paths):
        for index, path in enumerate(paths):
            if not os.path.isfile(path):
                continue
            if index == 0:
                self.open_path(path)
            else:
                open_window(path, self.settings)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self._dropped(paths)
            event.acceptProposedAction()

    def _read(self, path):
        """The text of `path`, or raises OSError with something to show."""
        if not stat.S_ISREG(os.stat(path).st_mode):
            raise OSError("This is not an ordinary file.")
        size = os.path.getsize(path)
        if size > MAX_BYTES:
            raise OSError("The file is %d MB: too big to be a note." % (size >> 20))
        with open(path, "rb") as handle:
            data = handle.read()
        if b"\0" in data[:8192]:
            raise OSError("This is not a text file.")
        return data.decode("utf-8-sig", errors="replace")

    def open_path(self, path, record=True, anchor=None):
        """Show the note at `path`. False if it could not be opened, or the
        user kept the unsaved edits of the current one."""
        path = os.path.abspath(path)
        if path == self.path:
            if anchor:
                self.preview.scroll_to_anchor(anchor)
            return True
        if not self.may_discard():
            return False
        try:
            text = self._read(path)
        except (OSError, UnicodeError) as exc:
            self.tell("Could not open %s\n\n%s"
                      % (path, getattr(exc, "strerror", None) or exc),
                      QMessageBox.Icon.Warning)
            return False
        if record and self.path:
            self._history.append(self.path)
            self._future.clear()
        self._update_history_actions()
        if self.path:
            self.watcher.removePath(self.path)
        self.path = path
        self.vault = mdparse.Vault(path)
        self._loaded_text = text
        self.preview.set_base(path)
        self.editor.blockSignals(True)
        self.editor.setPlainText(text)
        self.editor.blockSignals(False)
        self.editor.document().setModified(False)
        self.setWindowModified(False)
        self.watcher.addPath(path)
        self._set_title()
        self._remember(path)
        self.render(anchor)
        return True

    def reload(self):
        if not self.path:
            return
        if self.editor.document().isModified():
            if not self.confirm(
                    "Read the file again and lose the changes made here?",
                    yes=QMessageBox.StandardButton.Discard,
                    no=QMessageBox.StandardButton.Cancel):
                return
        if self.vault is not None:
            self.vault.forget()
        self._load_from_disk(force=True)

    def _load_from_disk(self, force=False):
        try:
            text = self._read(self.path)
        except (OSError, UnicodeError) as exc:
            self.statusBar().showMessage("Could not read the file: %s" % exc, 8000)
            return
        if text == self.editor.toPlainText() and not force:
            self._loaded_text = text
            return
        scroll = self.editor.verticalScrollBar().value()
        position = self.editor.textCursor().position()
        self.editor.blockSignals(True)
        self.editor.setPlainText(text)
        self.editor.blockSignals(False)
        cursor = self.editor.textCursor()
        cursor.setPosition(min(position, len(text)))
        self.editor.setTextCursor(cursor)
        self.editor.verticalScrollBar().setValue(scroll)
        self.editor.document().setModified(False)
        self._loaded_text = text
        self.render()

    def _check_disk(self):
        """The file changed outside: follow it, unless that would lose edits."""
        if not self.path:
            return
        if not os.path.exists(self.path):
            self.statusBar().showMessage(
                "The file was moved or deleted; Save writes it again.", 0)
            return
        if self.path not in self.watcher.files():
            self.watcher.addPath(self.path)
        try:
            text = self._read(self.path)
        except (OSError, UnicodeError):
            return
        if text == self._loaded_text:
            return
        if not self.editor.document().isModified():
            self._load_from_disk()
            self.statusBar().showMessage("Reloaded: the file was changed elsewhere.", 4000)
            return
        self._loaded_text = text
        if self.confirm(
                "%s was changed by another program, and has unsaved changes "
                "here.\n\nRead it again and lose the changes made here?"
                % os.path.basename(self.path),
                yes=QMessageBox.StandardButton.Discard,
                no=QMessageBox.StandardButton.Ignore):
            self._load_from_disk(force=True)

    def save(self):
        if not self.path:
            return self.save_as()
        return self._write(self.path)

    def save_as(self):
        folder = self.path or os.path.join(
            self._setting("last_folder", os.path.expanduser("~")), "Untitled.md")
        path, _ = QFileDialog.getSaveFileName(self, "Save the note", folder, FILE_FILTER)
        if not path:
            return False
        if not os.path.splitext(path)[1]:
            path += ".md"
        if not self._write(path):
            return False
        if path != self.path:
            if self.path:
                self.watcher.removePath(self.path)
            self.path = os.path.abspath(path)
            self.vault = mdparse.Vault(self.path)
            self.preview.set_base(self.path)
            self.watcher.addPath(self.path)
            self._set_title()
            self._remember(self.path)
            self.render()
        return True

    def _write(self, path):
        """Write the text to `path` through a temporary file beside it, so a
        failure halfway leaves the old file whole."""
        text = self.editor.toPlainText()
        folder = os.path.dirname(os.path.abspath(path))
        temporary = None
        try:
            mode = os.stat(path).st_mode & 0o777 if os.path.exists(path) else None
            # A name nobody can guess, created new and private: in a shared
            # folder a fixed name could have been put there as a link to
            # some other file, and the text written through it.
            handle, temporary = tempfile.mkstemp(
                dir=folder, prefix=".", suffix=".kss-save")
            with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, mode if mode is not None
                     else 0o666 & ~_umask())
            os.replace(temporary, path)
        except OSError as exc:
            if temporary:
                try:
                    os.remove(temporary)
                except OSError:
                    pass
            self.tell("Could not save %s\n\n%s" % (path, exc.strerror or exc),
                      QMessageBox.Icon.Warning)
            return False
        self._loaded_text = text
        self.editor.document().setModified(False)
        # A rename puts a new file at the path; the watcher was on the old one.
        if path == self.path:
            self.watcher.removePath(path)
            self.watcher.addPath(path)
        self.statusBar().showMessage("Saved", 2000)
        return True

    def may_discard(self):
        """True when there are no unsaved edits, or the user dealt with them."""
        if not self.editor.document().isModified():
            return True
        name = os.path.basename(self.path) if self.path else "This note"
        box = QMessageBox(QMessageBox.Icon.Warning, TITLE,
                          "%s has unsaved changes." % name,
                          QMessageBox.StandardButton.Save |
                          QMessageBox.StandardButton.Discard |
                          QMessageBox.StandardButton.Cancel, self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setDefaultButton(QMessageBox.StandardButton.Save)
        answer = self.ask(box)
        if answer == QMessageBox.StandardButton.Save:
            return self.save()
        return answer == QMessageBox.StandardButton.Discard

    def ask(self, box):
        """Run a message box. Its own method so the tests can answer it."""
        return box.exec()

    def _remember(self, path):
        recent = self.settings.value("markdown/recent", []) or []
        if isinstance(recent, str):
            recent = [recent]
        recent = [p for p in recent if p != path]
        recent.insert(0, path)
        self.settings.setValue("markdown/recent", recent[:RECENT_LIMIT])
        self.settings.setValue("markdown/last_folder", os.path.dirname(path))

    def _fill_recent(self):
        self.recent_menu.clear()
        recent = self.settings.value("markdown/recent", []) or []
        if isinstance(recent, str):
            recent = [recent]
        shown = 0
        for path in recent:
            if not os.path.isfile(path):
                continue
            action = self.recent_menu.addAction(os.path.basename(path))
            action.setToolTip(plain_tip(path))
            action.triggered.connect(lambda _=False, p=path: self.open_path(p))
            shown += 1
        if not shown:
            none = self.recent_menu.addAction("No recent notes")
            none.setEnabled(False)

    def export_pdf(self):
        base = os.path.splitext(self.path)[0] + ".pdf" if self.path else \
            os.path.join(os.path.expanduser("~"), "Note.pdf")
        path, _ = QFileDialog.getSaveFileName(self, "Export as PDF", base,
                                              "PDF documents (*.pdf)")
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"

        def done(ok):
            if ok:
                self.statusBar().showMessage("Exported to %s" % path, 5000)
            else:
                self.tell("Could not export the PDF.", QMessageBox.Icon.Warning)
        self.preview.export_pdf(path, done)

    # ---- find ---------------------------------------------------------------------

    def open_find(self, text=None):
        self.find_bar.open_bar(text)
        if text:
            self._find(text, False)

    def _find_target(self):
        if self.mode == EDIT and self.editor.hasFocus():
            return self.editor
        return self.preview

    def _find(self, text, backward):
        if not text:
            self.preview.clear_find()
            self.find_bar.status.setText("")
            return
        target = self._find_target()

        def report(found):
            self.find_bar.status.setText("" if found else "Not found")
        if target is self.editor:
            flags = QTextDocument.FindFlag(0)
            if backward:
                flags |= QTextDocument.FindFlag.FindBackward
            found = self.editor.find(text, flags)
            if not found:
                cursor = self.editor.textCursor()
                cursor.movePosition(QTextCursor.MoveOperation.End if backward
                                    else QTextCursor.MoveOperation.Start)
                self.editor.setTextCursor(cursor)
                found = self.editor.find(text, flags)
            report(found)
        else:
            self.preview.find(text, backward, report)

    def _find_closed(self):
        self.preview.clear_find()
        (self.editor if self.mode != VIEW else self.preview).setFocus()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.find_bar.isVisible():
            self.find_bar.close_bar()
            return
        super().keyPressEvent(event)

    # ---- help ---------------------------------------------------------------------

    def _update_help_actions(self):
        where = mdentry.installed()
        self.entry_action.setEnabled(where is None and mdentry.render() is not None)
        self.entry_action.setToolTip(_tip(
            "Show in “Open With”",
            "Already listed." if where else
            "Add this viewer to the file manager's “Open With” list "
            "for Markdown files."))
        default = mdentry.is_default()
        self.default_action.setEnabled(default is not True and
                                       (where is not None or mdentry.render() is not None))
        self.default_action.setToolTip(_tip(
            "Open Markdown Files with This Viewer",
            "It already is the default." if default else
            "Double-clicking a .md file in the file manager opens it here."))

    def add_open_with(self):
        try:
            path = mdentry.install()
        except OSError as exc:
            self.tell("Could not add the entry:\n%s" % exc, QMessageBox.Icon.Warning)
            return
        self.statusBar().showMessage("Added to “Open With” (%s)" % path, 5000)

    def make_default(self):
        if mdentry.installed() is None:
            try:
                mdentry.install()
            except OSError as exc:
                self.tell("Could not add the entry:\n%s" % exc, QMessageBox.Icon.Warning)
                return
        ok, message = mdentry.make_default()
        if ok:
            self.statusBar().showMessage(
                "Markdown files now open in this viewer.", 5000)
        else:
            self.tell("Could not make this the default:\n%s" % message,
                      QMessageBox.Icon.Warning)

    def about(self):
        from . import APP_VERSION
        QMessageBox.about(
            self, "About the %s" % TITLE,
            "<b>%s %s</b> - %s<br>Edition: %s<br>Preview: %s<br><br>"
            "Diagrams by Mermaid, math by KaTeX and callout icons by Lucide, "
            "each under its own licence (see mdassets/SOURCES.txt)."
            % (APP_NAME, APP_VERSION, TITLE, edition.label(), engine_status()))

    # ---- closing ------------------------------------------------------------------

    def closeEvent(self, event):
        if not self.may_discard():
            event.ignore()
            return
        self._save_geometry()
        self.watcher.removePaths(self.watcher.files())
        super().closeEvent(event)

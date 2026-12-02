"""Markdown to HTML for the Markdown viewer.

CommonMark's blocks and inlines, GitHub's tables, task lists, strikethrough,
footnotes and bare links, and what Obsidian adds on top: callouts
("> [!note] Title", foldable with + or -), [[wikilinks]] and ![[embeds]],
#tags, ==highlights==, %%comments%%, $math$, ```mermaid diagrams, block ids
and the properties block at the top of a note. Single line breaks are kept,
as Obsidian keeps them, unless `breaks=False`.

Written by hand rather than taken from a package: the application installs
with PyQt6 and psutil alone. It follows CommonMark where notes depend on it
(nesting, loose and tight lists, emphasis by delimiter runs) and is lenient
where Obsidian is (spaces in link targets, tables without a leading pipe).

The parser builds blocks first and renders inlines second, so a link or
footnote may be defined after it is used. What differs between the two
displays - the web engine and Qt's own rich text - goes through an `Output`
object; WebOutput here is the web engine's, mdpage.RichOutput the other.

A note may come from anywhere, so nothing in it is trusted. Raw HTML is
parsed and rebuilt from an allowlist of elements and attributes (see
sanitize_html): whatever is not on the list - scripts, frames, forms, event
handlers, inline SVG - does not reach the page, and what cannot be parsed is
shown as text. Links may only use the few schemes in SAFE_SCHEMES. Nesting
is limited, so a note cannot exhaust the stack. The web display forbids
script by a content security policy and blocks the network as well: this is
the first wall, not the only one.

Qt-free and standard library only.
"""

from __future__ import annotations

import html
import os
import re
import unicodedata
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Callable, List, Optional
from urllib.parse import quote

from . import mdhighlight

# ---- callouts ------------------------------------------------------------------

#: Obsidian's callout types: colour (as "r, g, b") and the icon drawn beside
#: the title. The icon names are files in mdassets/icons.
CALLOUTS = {
    "note": ("8, 109, 221", "pencil"),
    "abstract": ("0, 191, 188", "clipboard-list"),
    "info": ("8, 109, 221", "info"),
    "todo": ("8, 109, 221", "circle-check"),
    "tip": ("0, 191, 188", "flame"),
    "success": ("8, 185, 78", "check"),
    "question": ("236, 117, 0", "circle-help"),
    "warning": ("236, 117, 0", "triangle-alert"),
    "failure": ("233, 49, 71", "x"),
    "danger": ("233, 49, 71", "zap"),
    "bug": ("233, 49, 71", "bug"),
    "example": ("120, 82, 238", "list"),
    "quote": ("158, 158, 158", "quote"),
}

CALLOUT_ALIASES = {
    "summary": "abstract", "tldr": "abstract",
    "hint": "tip", "important": "tip",
    "check": "success", "done": "success",
    "help": "question", "faq": "question",
    "caution": "warning", "attention": "warning",
    "fail": "failure", "missing": "failure",
    "error": "danger",
    "cite": "quote",
}


def callout_kind(name):
    """The canonical callout type for what a note wrote; unknown ones look
    like a note, as in Obsidian."""
    name = name.strip().lower()
    name = CALLOUT_ALIASES.get(name, name)
    return name if name in CALLOUTS else "note"


# ---- small helpers -------------------------------------------------------------

def esc(text):
    return html.escape(text, quote=False)


def attr(text):
    return html.escape(text, quote=True)


_ASCII_PUNCT = set("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")


def _is_punct(char):
    if not char:
        return False
    return char in _ASCII_PUNCT or unicodedata.category(char)[0] in "PS"


def _is_space(char):
    return not char or char.isspace()


_TAG_STRIP = re.compile(r"<[^>]*>")


def plain_text(fragment):
    """The visible text of an HTML fragment."""
    return html.unescape(_TAG_STRIP.sub("", fragment))


def slug(text):
    """A heading's anchor, the way GitHub makes them: lower case, spaces to
    hyphens, punctuation dropped."""
    text = text.strip().lower()
    text = "".join(c for c in text
                   if c.isalnum() or c in " -_")
    return text.replace(" ", "-")


#: The only schemes a note's links and images may use. The viewer's own
#: (kss-task and the like) are not among them: those are written by the
#: renderer itself, and a note must not be able to forge one.
SAFE_SCHEMES = ("http", "https", "mailto", "file")


def safe_url(url, image=False):
    """`url` if it cannot run code, else "#"."""
    stripped = re.sub(r"[\x00-\x20]", "", html.unescape(url)).lower()
    match = re.match(r"^([a-z][a-z0-9+.-]*):", stripped)
    if not match:
        return url
    scheme = match.group(1)
    if scheme in SAFE_SCHEMES:
        return url
    if image and stripped.startswith("data:image/") and \
            not stripped.startswith("data:image/svg"):
        return url
    return "#"


def encode_url(url):
    """Percent-encode what may not stand in an href as written (spaces,
    non-ASCII), leaving what is already encoded alone."""
    return quote(url, safe="/:?#[]@!$&'()*+,;=%~-._")


# ---- raw HTML ------------------------------------------------------------------

#: Elements a note's HTML may use. Anything else is dropped, its text kept.
ALLOWED_TAGS = frozenset(
    "a abbr b bdi bdo blockquote br caption center cite code col colgroup dd "
    "del details dfn div dl dt em figcaption figure font h1 h2 h3 h4 h5 h6 hr "
    "i img ins kbd li mark ol p pre q rp rt ruby s samp small span strike "
    "strong sub summary sup table tbody td tfoot th thead tr tt u ul var "
    "wbr".split())

#: Elements dropped together with everything inside them.
DROPPED_WITH_CONTENT = frozenset(
    "script style iframe object embed noscript template textarea select "
    "frameset frame applet noembed xmp svg math title head audio video "
    "canvas form button option".split())

_VOID_TAGS = frozenset("br hr img wbr col".split())

_GLOBAL_ATTRS = frozenset("class id title lang dir align style".split())
_TAG_ATTRS = {
    "a": frozenset(("href",)),
    "img": frozenset(("src", "alt", "width", "height")),
    "td": frozenset(("colspan", "rowspan", "valign", "width", "bgcolor")),
    "th": frozenset(("colspan", "rowspan", "valign", "width", "bgcolor")),
    "tr": frozenset(("valign", "bgcolor")),
    "table": frozenset(("border", "cellpadding", "cellspacing", "width",
                        "bgcolor")),
    "col": frozenset(("span", "width")),
    "colgroup": frozenset(("span",)),
    "ol": frozenset(("start", "type", "reversed")),
    "ul": frozenset(("type",)),
    "li": frozenset(("value",)),
    "font": frozenset(("color", "face", "size")),
    "details": frozenset(("open",)),
    "div": frozenset(("width",)),
    "hr": frozenset(("width", "size")),
    "q": frozenset(("cite",)),
    "blockquote": frozenset(("cite",)),
    "del": frozenset(("cite", "datetime")),
    "ins": frozenset(("cite", "datetime")),
}
_URL_ATTRS = frozenset(("href", "src", "cite"))

#: Ids the page itself uses; a note may not take them.
_RESERVED_IDS = frozenset(("content",))

#: What a style attribute may not contain: anything that fetches (url, image
#: sets, imports), runs (expression, behaviours, bindings), or lifts the
#: element out of the note's flow to cover the page.
_BAD_STYLE = re.compile(
    r"url\s*\(|image-set|image\s*\(|@import|expression|behavior|-moz-binding|"
    r"javascript:|position\s*:|\\|/\*|&", re.IGNORECASE)

MAX_ATTR_LENGTH = 2000


class _Cleaner(HTMLParser):
    """Rebuilds HTML from what the allowlists permit.

    A parser rather than patterns: a browser reads "<img/src=x/onerror=...>"
    as an image with a handler, and a pattern that expects tidy attributes
    lets it through untouched. Here whatever the parser makes of the text
    is written out again from scratch - names from the lists, values
    escaped - and what it cannot make a tag of is escaped as text.
    """

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.out = []
        self.skipping = None            # the dropped element being skipped
        self.skip_depth = 0

    # -- elements --

    def handle_starttag(self, tag, attrs):
        self._start(tag, attrs, False)

    def handle_startendtag(self, tag, attrs):
        self._start(tag, attrs, True)

    def _start(self, tag, attrs, closed):
        if self.skipping:
            if tag == self.skipping and not closed:
                self.skip_depth += 1
            return
        if tag in DROPPED_WITH_CONTENT:
            if not closed and tag not in _VOID_TAGS:
                self.skipping, self.skip_depth = tag, 1
            return
        if tag not in ALLOWED_TAGS:
            return
        allowed = _TAG_ATTRS.get(tag, ())
        kept = []
        seen = set()
        for name, value in attrs:
            name = name.lower()
            if name in seen or (name not in _GLOBAL_ATTRS and name not in allowed):
                continue
            seen.add(name)
            if value is None:
                kept.append(name)
                continue
            value = html.unescape(value)
            if len(value) > MAX_ATTR_LENGTH:
                continue
            if name in _URL_ATTRS:
                value = safe_url(value, image=(tag == "img" and name == "src"))
            elif name == "style":
                if _BAD_STYLE.search(value):
                    continue
            elif name == "id":
                if value.lower() in _RESERVED_IDS:
                    continue
            kept.append('%s="%s"' % (name, attr(value)))
        self.out.append("<%s%s>" % (tag, "".join(" " + a for a in kept)))

    def handle_endtag(self, tag):
        if self.skipping:
            if tag == self.skipping:
                self.skip_depth -= 1
                if self.skip_depth <= 0:
                    self.skipping = None
            return
        if tag in ALLOWED_TAGS and tag not in _VOID_TAGS:
            self.out.append("</%s>" % tag)

    # -- text --

    def handle_data(self, data):
        if not self.skipping:
            self.out.append(esc(data))

    def handle_entityref(self, name):
        if not self.skipping:
            self.out.append("&%s;" % name if re.fullmatch(r"[A-Za-z0-9]{1,32}", name)
                            else esc("&%s;" % name))

    def handle_charref(self, name):
        if not self.skipping:
            self.out.append("&#%s;" % name if re.fullmatch(r"[xX]?[0-9A-Fa-f]{1,7}", name)
                            else esc("&#%s;" % name))

    # Comments, declarations and processing instructions show nothing.
    def handle_comment(self, data):
        pass

    def handle_decl(self, decl):
        pass

    def handle_pi(self, data):
        pass

    def unknown_decl(self, data):
        pass


def sanitize_html(raw):
    """Raw HTML from a note, rebuilt from the allowlists. What comes out
    holds no script, no handler, no frame or form, and no URL outside
    SAFE_SCHEMES - whatever went in."""
    cleaner = _Cleaner()
    try:
        cleaner.feed(raw)
        cleaner.close()
    except Exception:                    # a parser bug must not become a hole
        return esc(raw)
    return "".join(cleaner.out)


# ---- output (what differs between the displays) --------------------------------

class WebOutput:
    """HTML for the web engine: classes, styled by mdpage's stylesheet and
    brought to life (math, diagrams, copy buttons) by mdassets/kss.js."""

    rich = False

    def inline_open(self, kind):
        return {"em": "<em>", "strong": "<strong>", "del": "<del>",
                "mark": "<mark>"}[kind]

    def inline_close(self, kind):
        return {"em": "</em>", "strong": "</strong>", "del": "</del>",
                "mark": "</mark>"}[kind]

    def code_block(self, info, code, line):
        lang = info.split()[0] if info else ""
        body = mdhighlight.highlight(code, lang)
        label = ('<span class="code-lang">%s</span>' % esc(lang)) if lang else ""
        return ('<div class="code-block"%s>%s<pre><code>%s</code></pre></div>'
                % (line, label, body))

    def code_inline(self, code):
        return "<code>%s</code>" % esc(code)

    def mermaid(self, code, line):
        return ('<div class="mermaid-block"%s><pre class="mermaid">%s</pre></div>'
                % (line, esc(code)))

    def math_block(self, tex, line):
        return '<div class="math math-display"%s>%s</div>' % (line, esc(tex))

    def math_inline(self, tex):
        return '<span class="math math-inline">%s</span>' % esc(tex)

    def quote(self, body, line):
        return "<blockquote%s>%s</blockquote>" % (line, body)

    def rule(self, line):
        return "<hr%s>" % line

    def callout(self, kind, fold, title, body, line):
        icon = '<span class="callout-icon"></span>'
        title_html = ('%s<span class="callout-title-inner">%s</span>'
                      % (icon, title))
        if fold:
            return ('<details class="callout" data-callout="%s"%s%s>'
                    '<summary class="callout-title">%s'
                    '<span class="callout-fold"></span></summary>'
                    '<div class="callout-content">%s</div></details>'
                    % (kind, " open" if fold == "+" else "", line,
                       title_html, body))
        return ('<div class="callout" data-callout="%s"%s>'
                '<div class="callout-title">%s</div>'
                '<div class="callout-content">%s</div></div>'
                % (kind, line, title_html, body))

    def task_box(self, state, line_no):
        done = state not in (" ", "")
        return ('<a class="task-box%s" data-task="%s" href="kss-task:%d" '
                'title="Tick or untick"></a>'
                % (" done" if done else "", attr(state), line_no))

    def task_item_attrs(self, state):
        done = state not in (" ", "")
        return ' class="task%s" data-task="%s"' % (" done" if done else "",
                                                   attr(state))

    def image(self, src, alt, title, width, height):
        size = ""
        if width:
            size += ' width="%s"' % width
        if height:
            size += ' height="%s"' % height
        return '<img src="%s" alt="%s"%s%s loading="lazy">' % (
            attr(src), attr(alt), size,
            (' title="%s"' % attr(title)) if title else "")

    def table(self, header, rows, line):
        return ('<div class="table-wrap"%s><table><thead>%s</thead><tbody>%s'
                '</tbody></table></div>' % (line, header, rows))

    def properties(self, rows, line):
        return ('<div class="properties"%s><table>%s</table></div>'
                % (line, rows))

    def property_row(self, key, value):
        return ('<tr><th>%s</th><td>%s</td></tr>' % (esc(key), value))

    def pill(self, inner, tag=False):
        return '<span class="pill%s">%s</span>' % (" tag-pill" if tag else "",
                                                   inner)

    def tag(self, name):
        return '<a class="tag" href="kss-tag:%s">#%s</a>' % (
            attr(quote(name)), esc(name))

    def embed_note(self, title, body, href):
        return ('<div class="embed"><div class="embed-title"><a class="internal"'
                ' href="%s">%s</a></div><div class="embed-content">%s</div></div>'
                % (attr(href), esc(title), body))

    def footnotes(self, items):
        return '<section class="footnotes"><hr><ol>%s</ol></section>' % items


# ---- blocks --------------------------------------------------------------------

@dataclass
class Block:
    line: int


@dataclass
class Heading(Block):
    level: int = 1
    text: str = ""


@dataclass
class Paragraph(Block):
    text: str = ""


@dataclass
class Code(Block):
    info: str = ""
    code: str = ""


@dataclass
class MathBlock(Block):
    tex: str = ""


@dataclass
class Rule(Block):
    pass


@dataclass
class Quote(Block):
    children: list = field(default_factory=list)


@dataclass
class CalloutBlock(Block):
    kind: str = "note"
    label: str = ""
    fold: str = ""
    title: str = ""
    children: list = field(default_factory=list)


@dataclass
class Item(Block):
    children: list = field(default_factory=list)
    task: Optional[str] = None


@dataclass
class ListBlock(Block):
    ordered: bool = False
    start: int = 1
    tight: bool = True
    items: List[Item] = field(default_factory=list)


@dataclass
class Table(Block):
    aligns: list = field(default_factory=list)
    header: list = field(default_factory=list)
    rows: list = field(default_factory=list)


@dataclass
class HtmlBlock(Block):
    raw: str = ""


@dataclass
class FrontMatter(Block):
    entries: list = field(default_factory=list)


#: How deep blocks may nest, and inline links inside link text.
MAX_NESTING = 24
MAX_INLINE_NESTING = 8
#: The longest link text looked for; a "[" with no "]" this near is a "[".
MAX_LABEL = 4000
#: Searching for the other end of a link, a formula or an emphasis costs time
#: in proportion to the text searched. A note written to make every search
#: fail - ten thousand "[" in a row - would otherwise take minutes; past this
#: many steps in one note the remaining marks are simply text.
WORK_LIMIT = 2_000_000
#: A line longer than this is not a heading (its pattern is slow on one).
MAX_HEADING = 2000
#: The most notes one note may embed (![[note]]), embeds of embeds included.
MAX_EMBEDS = 40

_FENCE = re.compile(r"^( {0,3})(`{3,}|~{3,})[ \t]*(.*?)[ \t]*$")
_ATX = re.compile(r"^ {0,3}(#{1,6})(?=[ \t]|$)[ \t]*(.*?)(?:[ \t]+#+)?[ \t]*$")
_SETEXT = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_RULE = re.compile(r"^ {0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$")
_BULLET = re.compile(r"^( {0,3})([-+*])([ \t]+|$)(.*)$")
_ORDERED = re.compile(r"^( {0,3})(\d{1,9})([.)])([ \t]+|$)(.*)$")
_QUOTE = re.compile(r"^ {0,3}>[ ]?(.*)$")
_CALLOUT = re.compile(r"^\[!([^\]\s]+)\]([+-]?)[ \t]*(.*)$")
_TABLE_DELIM = re.compile(
    r"^ {0,3}\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$")
_FOOTDEF = re.compile(r"^ {0,3}\[\^([^\]\s]+)\]:[ \t]?(.*)$")
_LINKREF = re.compile(
    r"^ {0,3}\[((?:[^\]\\\[]|\\.)+)\]:[ \t]*(<[^>\n]*>|\S+)"
    r"(?:[ \t]+(\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'|\((?:[^)\\]|\\.)*\)))?"
    r"[ \t]*$")
_HTML_BLOCK_TAGS = (
    "address|article|aside|base|basefont|blockquote|body|caption|center|col|"
    "colgroup|dd|details|dialog|dir|div|dl|dt|fieldset|figcaption|figure|"
    "footer|form|frame|frameset|h1|h2|h3|h4|h5|h6|head|header|hr|html|iframe|"
    "legend|li|link|main|menu|menuitem|nav|noframes|ol|optgroup|option|p|"
    "param|search|section|summary|table|tbody|td|tfoot|th|thead|title|tr|"
    "track|ul|pre|script|style|textarea|center|img|picture|video|audio|"
    "svg|span|font|br|sup|sub|kbd|mark|a|b|i|u|s")
_HTML_BLOCK = re.compile(
    r"^ {0,3}(?:<!--|<\?|<![A-Za-z]|</?(?:%s)(?=[\s/>]|$))" % _HTML_BLOCK_TAGS,
    re.IGNORECASE)
_HTML_INTERRUPT = re.compile(
    r"^ {0,3}(?:<!--|</?(?:%s)(?=[\s/>]|$))"
    % _HTML_BLOCK_TAGS.replace("|span|font|br|sup|sub|kbd|mark|a|b|i|u|s", ""),
    re.IGNORECASE)
_TASK = re.compile(r"^\[([^\]\n])\](?:[ \t]+|$)")
_BLOCK_ID = re.compile(r"[ \t]+\^([A-Za-z0-9-]+)[ \t]*$")
_MATH_OPEN = re.compile(r"^ {0,3}\$\$")


def _indent(text):
    return len(text) - len(text.lstrip(" "))


def _expand(text):
    """Leading tabs as spaces (to a stop of 4); the rest of the line as is."""
    match = re.match(r"[ \t]*", text)
    lead = match.group(0)
    if "\t" not in lead:
        return text
    return lead.expandtabs(4) + text[match.end():]


def _blank(text):
    return not text.strip()


def _split_row(line):
    """A table row's cells, split on pipes that are not escaped and not inside
    a [[wikilink]]."""
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|") and not text.endswith("\\|"):
        text = text[:-1]
    cells, cur, i, depth = [], [], 0, 0
    while i < len(text):
        char = text[i]
        if char == "\\" and text[i + 1:i + 2] == "|":
            cur.append("|")
            i += 2
            continue
        if text.startswith("[[", i):
            depth += 1
            cur.append("[[")
            i += 2
            continue
        if text.startswith("]]", i) and depth:
            depth -= 1
            cur.append("]]")
            i += 2
            continue
        if char == "|" and not depth:
            cells.append("".join(cur).strip())
            cur = []
        else:
            cur.append(char)
        i += 1
    cells.append("".join(cur).strip())
    return cells


def _unquote(value):
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def parse_front_matter(lines):
    """[(key, value)] from a properties block: value a string or a list of
    strings. Plain YAML as Obsidian writes it; anything deeper is kept as
    its text."""
    entries = []
    current = None
    for raw in lines:
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        top = re.match(r"^([^\s:#\-][^:]*?):(?:[ \t]+(.*)|[ \t]*)$", raw)
        if top and not raw[0].isspace():
            key, value = top.group(1).strip(), (top.group(2) or "").strip()
            if value in ("", "|", ">", "|-", ">-"):
                current = [key, [] if value == "" else ""]
            elif value.startswith("[") and value.endswith("]"):
                items = [_unquote(v) for v in value[1:-1].split(",")]
                current = [key, [v for v in items if v]]
            else:
                current = [key, _unquote(value)]
            entries.append(current)
            continue
        if current is None:
            continue
        item = re.match(r"^\s*-\s+(.*)$", raw)
        if item and isinstance(current[1], list):
            current[1].append(_unquote(item.group(1)))
        elif isinstance(current[1], list) and not current[1]:
            current[1] = raw.strip()
        else:
            text = current[1] if isinstance(current[1], str) else \
                ", ".join(current[1])
            current[1] = (text + " " + raw.strip()).strip()
    return [(k, v) for k, v in entries]


class BlockParser:
    """Lines to blocks. Collects link definitions and footnotes on the way."""

    def __init__(self):
        self.refs = {}
        self.footnotes = {}
        self.depth = 0

    # -- entry --

    def parse_document(self, text):
        text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\0", "\ufffd")
        raw_lines = text.split("\n")
        lines = [(no, _expand(t)) for no, t in enumerate(raw_lines)]
        blocks = []
        start = 0
        if raw_lines and raw_lines[0].rstrip() == "---":
            for end in range(1, len(raw_lines)):
                if raw_lines[end].rstrip() in ("---", "..."):
                    entries = parse_front_matter(raw_lines[1:end])
                    blocks.append(FrontMatter(0, entries))
                    start = end + 1
                    break
        blocks.extend(self.parse(lines[start:]))
        return blocks

    # -- block starts --

    def _list_marker(self, text):
        match = _BULLET.match(text)
        if match:
            return ("bullet", match.group(2), match)
        match = _ORDERED.match(text)
        if match:
            return ("ordered", match.group(3), match)
        return None

    def _interrupts(self, text, lines, i):
        """Whether `text` (a line inside a paragraph) starts a new block."""
        if _indent(text) >= 4:
            return False
        if (_FENCE.match(text) or _ATX.match(text) or _RULE.match(text)
                or _QUOTE.match(text) or _MATH_OPEN.match(text)
                or _HTML_INTERRUPT.match(text)
                or text.lstrip().startswith("%%")):
            return True
        marker = self._list_marker(text)
        if marker:
            kind, _, match = marker
            content = match.group(4 if kind == "bullet" else 5)
            if content.strip() and (kind == "bullet" or match.group(2) == "1"):
                return True
        if "|" in text and i + 1 < len(lines) and \
                "|" in lines[i + 1][1] and _TABLE_DELIM.match(lines[i + 1][1]):
            return True
        return False

    def starts_block(self, text, lines=(), i=0):
        return self._interrupts(text, lines, i) or bool(self._list_marker(text))

    # -- the loop --

    def parse(self, lines):
        # Quotes in quotes in lists in quotes: each level is a call deep.
        # Past MAX_NESTING the rest is plain text, so a note of ten thousand
        # ">" cannot run the interpreter out of stack.
        if self.depth >= MAX_NESTING:
            text = "\n".join(t for _, t in lines).strip()
            return [Paragraph(lines[0][0], text)] if text else []
        self.depth += 1
        try:
            return self._parse(lines)
        finally:
            self.depth -= 1

    def _parse(self, lines):
        blocks = []
        i = 0
        n = len(lines)
        while i < n:
            no, text = lines[i]
            if _blank(text):
                i += 1
                continue
            if _indent(text) >= 4:
                i = self._indented_code(lines, i, blocks)
                continue
            for handler in (self._fence, self._math, self._comment, self._atx,
                            self._rule, self._quote, self._list, self._footdef,
                            self._linkref, self._html, self._table):
                result = handler(lines, i, blocks)
                if result is not None:
                    i = result
                    break
            else:
                i = self._paragraph(lines, i, blocks)
        return blocks

    # -- handlers: each returns the next index, or None if not its block --

    def _indented_code(self, lines, i, blocks):
        start = lines[i][0]
        body = []
        while i < len(lines) and (_blank(lines[i][1]) or
                                  _indent(lines[i][1]) >= 4):
            body.append(lines[i][1][4:])
            i += 1
        while body and not body[-1].strip():
            body.pop()
        blocks.append(Code(start, "", "\n".join(body)))
        return i

    def _fence(self, lines, i, blocks):
        match = _FENCE.match(lines[i][1])
        if not match:
            return None
        indent, fence, info = match.groups()
        if fence[0] == "`" and "`" in info:
            return None
        start = lines[i][0]
        body = []
        i += 1
        closer = re.compile(r"^ {0,3}%s%s*[ \t]*$" % (re.escape(fence[0]),
                                                     re.escape(fence)))
        while i < len(lines):
            text = lines[i][1]
            if closer.match(text):
                i += 1
                break
            strip = min(len(indent), _indent(text))
            body.append(text[strip:])
            i += 1
        lang = info.split()[0].lower() if info else ""
        code = "\n".join(body)
        if lang == "math":
            blocks.append(MathBlock(start, code))
        else:
            blocks.append(Code(start, info, code))
        return i

    def _math(self, lines, i, blocks):
        text = lines[i][1]
        if not _MATH_OPEN.match(text):
            return None
        start = lines[i][0]
        rest = text.strip()[2:]
        end = rest.find("$$")
        if end >= 0:
            if rest[end + 2:].strip():
                return None            # $$a$$ and more: a paragraph's inline
            blocks.append(MathBlock(start, rest[:end].strip()))
            return i + 1
        body = [rest] if rest.strip() else []
        i += 1
        while i < len(lines):
            text = lines[i][1]
            pos = text.find("$$")
            if pos >= 0:
                if text[:pos].strip():
                    body.append(text[:pos])
                i += 1
                break
            body.append(text)
            i += 1
        blocks.append(MathBlock(start, "\n".join(body).strip()))
        return i

    def _comment(self, lines, i, blocks):
        text = lines[i][1].strip()
        if not text.startswith("%%"):
            return None
        if text.find("%%", 2) >= 0:
            if not text.endswith("%%"):
                return None            # %%c%% followed by text: inline
            return i + 1
        i += 1
        while i < len(lines):
            if "%%" in lines[i][1]:
                return i + 1
            i += 1
        return i

    def _atx(self, lines, i, blocks):
        if len(lines[i][1]) > MAX_HEADING:
            return None
        match = _ATX.match(lines[i][1])
        if not match:
            return None
        blocks.append(Heading(lines[i][0], len(match.group(1)), match.group(2)))
        return i + 1

    def _rule(self, lines, i, blocks):
        if not _RULE.match(lines[i][1]):
            return None
        blocks.append(Rule(lines[i][0]))
        return i + 1

    def _quote(self, lines, i, blocks):
        if not _QUOTE.match(lines[i][1]):
            return None
        start = lines[i][0]
        body = []
        while i < len(lines):
            no, text = lines[i]
            match = _QUOTE.match(text)
            if match:
                body.append((no, _expand(match.group(1))))
                i += 1
                continue
            if _blank(text):
                break
            if body and body[-1][1].strip() and not self.starts_block(text):
                body.append((no, text))
                i += 1
                continue
            break
        first = body[0][1].strip() if body else ""
        callout = _CALLOUT.match(first)
        if callout:
            label, fold, title = callout.groups()
            kind = callout_kind(label)
            if not title:
                title = label[:1].upper() + label[1:].lower()
            blocks.append(CalloutBlock(start, kind, label.lower(), fold, title,
                                       self.parse(body[1:])))
        else:
            blocks.append(Quote(start, self.parse(body)))
        return i

    def _list(self, lines, i, blocks):
        marker = self._list_marker(lines[i][1])
        if not marker:
            return None
        kind, char, match = marker
        start_line = lines[i][0]
        ordered = kind == "ordered"
        start_number = int(match.group(2)) if ordered else 1
        items = []
        loose = False
        while i < len(lines):
            no, text = lines[i]
            marker = self._list_marker(text)
            if not marker or marker[0] != kind or marker[1] != char:
                break
            match = marker[2]
            lead = len(match.group(1))
            width = len(match.group(2)) + (1 if ordered else 0)
            spacing = match.group(4 if ordered else 3).replace("\t", "    ")
            content = match.group(5 if ordered else 4)
            if not content.strip():
                content_indent = lead + width + 1
                content = ""
            elif len(spacing) > 4:
                content_indent = lead + width + 1
                content = " " * (len(spacing) - 1) + content
            else:
                content_indent = lead + width + len(spacing)
            task = None
            task_match = _TASK.match(content)
            if task_match:
                task = task_match.group(1)
                content = content[task_match.end():]
            body = [(no, content)]
            i += 1
            saw_blank = False
            while i < len(lines):
                no2, text2 = lines[i]
                if _blank(text2):
                    body.append((no2, ""))
                    saw_blank = True
                    i += 1
                    continue
                if _indent(text2) >= content_indent:
                    body.append((no2, text2[content_indent:]))
                    saw_blank = False
                    i += 1
                    continue
                if saw_blank:
                    break
                last = next((t for _, t in reversed(body) if t.strip()), "")
                if self.starts_block(text2, lines, i) or \
                        _FENCE.match(last) or not last.strip():
                    break
                body.append((no2, text2.strip()))
                i += 1
            trailing = False
            while len(body) > 1 and not body[-1][1].strip():
                body.pop()
                trailing = True
            children = self.parse(body)
            if not content.strip() and len(body) == 1 and task is None:
                children = []
            texts = dict(body)
            for child in children[1:]:
                if not texts.get(child.line - 1, "x").strip():
                    loose = True
            items.append((Item(start_line if not items else no, children, task),
                          trailing))
            if i < len(lines):
                nxt = self._list_marker(lines[i][1])
                if trailing and nxt and nxt[0] == kind and nxt[1] == char:
                    loose = True
        blocks.append(ListBlock(start_line, ordered, start_number, not loose,
                                [item for item, _ in items]))
        return i

    def _footdef(self, lines, i, blocks):
        match = _FOOTDEF.match(lines[i][1])
        if not match:
            return None
        label = match.group(1).lower()
        body = [(lines[i][0], match.group(2))]
        i += 1
        while i < len(lines):
            no, text = lines[i]
            if _blank(text):
                if i + 1 < len(lines) and _indent(lines[i + 1][1]) >= 4 and \
                        not _blank(lines[i + 1][1]):
                    body.append((no, ""))
                    i += 1
                    continue
                break
            if _indent(text) >= 4:
                body.append((no, text[4:]))
            elif _FOOTDEF.match(text) or self.starts_block(text, lines, i):
                break
            else:
                body.append((no, text.strip()))
            i += 1
        self.footnotes.setdefault(label, self.parse(body))
        return i

    def _linkref(self, lines, i, blocks):
        match = _LINKREF.match(lines[i][1])
        if not match or match.group(1).startswith("^"):
            return None
        label, dest, title = match.groups()
        if dest.startswith("<"):
            dest = dest[1:-1]
        if title:
            title = title[1:-1]
        self.refs.setdefault(_normal_label(label), (dest, title or ""))
        return i + 1

    def _html(self, lines, i, blocks):
        text = lines[i][1]
        if not _HTML_BLOCK.match(text):
            return None
        # Inline elements open a block only when the line is nothing else.
        tag = re.match(r"^ {0,3}</?([A-Za-z][\w-]*)", text)
        if tag and tag.group(1).lower() in ("span", "font", "br", "sup", "sub",
                                            "kbd", "mark", "a", "b", "i", "u",
                                            "s", "img") and \
                not re.match(r"^ {0,3}<[^>]*>\s*$", text):
            return None
        start = lines[i][0]
        body = []
        comment = text.lstrip().startswith("<!--")
        while i < len(lines):
            line = lines[i][1]
            if not comment and _blank(line):
                break
            body.append(line)
            i += 1
            if comment and "-->" in line:
                break
        raw = "\n".join(body)
        if comment and raw.strip().startswith("<!--") and \
                raw.strip().endswith("-->"):
            return i            # a comment shows nothing
        blocks.append(HtmlBlock(start, raw))
        return i

    def _table(self, lines, i, blocks):
        text = lines[i][1]
        if "|" not in text or i + 1 >= len(lines):
            return None
        delim = lines[i + 1][1]
        if "|" not in delim or not _TABLE_DELIM.match(delim):
            return None
        header = _split_row(text)
        aligns = []
        for cell in _split_row(delim):
            cell = cell.strip()
            if cell.startswith(":") and cell.endswith(":"):
                aligns.append("center")
            elif cell.endswith(":"):
                aligns.append("right")
            elif cell.startswith(":"):
                aligns.append("left")
            else:
                aligns.append("")
        if len(aligns) != len(header):
            return None
        start = lines[i][0]
        i += 2
        rows = []
        while i < len(lines):
            row = lines[i][1]
            if _blank(row) or "|" not in row or (
                    self._interrupts(row, lines, i) and not row.lstrip().startswith("|")):
                break
            cells = _split_row(row)
            cells = (cells + [""] * len(header))[:len(header)]
            rows.append(cells)
            i += 1
        blocks.append(Table(start, aligns, header, rows))
        return i

    def _paragraph(self, lines, i, blocks):
        start = lines[i][0]
        body = [lines[i][1].lstrip()]
        i += 1
        while i < len(lines):
            text = lines[i][1]
            if _blank(text):
                break
            if _indent(text) < 4:
                setext = _SETEXT.match(text)
                if setext:
                    level = 1 if setext.group(1)[0] == "=" else 2
                    blocks.append(Heading(start, level, "\n".join(body).strip()))
                    return i + 1
                if self._interrupts(text, lines, i):
                    break
            body.append(text.lstrip())
            i += 1
        blocks.append(Paragraph(start, "\n".join(body).rstrip()))
        return i


def _normal_label(label):
    return " ".join(label.split()).lower()


# ---- inlines -------------------------------------------------------------------

class _Delim:
    __slots__ = ("char", "count", "original", "can_open", "can_close")

    def __init__(self, char, count, can_open, can_close):
        self.char = char
        self.count = count
        self.original = count
        self.can_open = can_open
        self.can_close = can_close


_ORDINARY = re.compile(r"[^\\`$<!\[^*_~=#&\n%hHwW]+")
_ENTITY = re.compile(r"&(?:[A-Za-z][A-Za-z0-9]{1,31}|#[0-9]{1,7}|#[xX][0-9a-fA-F]{1,6});")
_INLINE_TAG = re.compile(
    r"</?[A-Za-z][A-Za-z0-9-]*(?:\s+[A-Za-z_:][\w:.-]*(?:\s*=\s*(?:\"[^\"]*\"|"
    r"'[^']*'|[^\s\"'=<>`]+))?)*\s*/?>|<!--[\s\S]*?-->")
_AUTOLINK = re.compile(r"<([A-Za-z][A-Za-z0-9+.-]{1,31}:[^\s<>]*)>")
_EMAIL = re.compile(r"<([A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+"
                    r"(?:\.[A-Za-z0-9-]+)+)>")
_BARE_URL = re.compile(r"(?:https?://|www\.)[^\s<>]*[^\s<>?!.,:;*_~'\"\)\]]")
_TAG = re.compile(r"#([^\s#!\"$%&'()*+,.:;<=>?@\[\\\]^`{|}~]+)")
_SIZE = re.compile(r"^(\d+)(?:x(\d+))?$")


class Renderer:
    """Blocks to HTML."""

    def __init__(self, output=None, breaks=True, resolve=None, embed=None,
                 depth=0, shared=None):
        #: Counted across a note and the notes it embeds.
        self.shared = shared if shared is not None else {"work": 0, "embeds": 0}
        self.out = output or WebOutput()
        self.breaks = breaks
        #: resolve(target) -> URL string or None, for [[links]] and embeds.
        self.resolve = resolve
        #: embed(target) -> (title, markdown text, href) or None, for ![[note]].
        self.embed = embed
        self.depth = depth
        self.refs = {}
        self.footnotes = {}
        self.footnote_order = []
        self.inline_notes = {}
        self.headings = []
        self.slugs = {}
        self.has_math = False
        self.has_mermaid = False
        self.inline_depth = 0

    # -- blocks --

    def render_document(self, blocks, parser):
        self.refs = parser.refs
        self.footnotes = parser.footnotes
        body = self.blocks(blocks)
        notes = self._footnote_section()
        return body + notes

    def blocks(self, blocks, tight=False):
        return "".join(self.block(b, tight) for b in blocks)

    def _line(self, block):
        return ' data-line="%d"' % block.line

    def block(self, b, tight=False):
        line = self._line(b)
        if isinstance(b, Paragraph):
            text, block_id = b.text, ""
            # Looked for in the paragraph's last characters only: over a
            # long run of spaces the pattern is quadratic.
            tail = max(0, len(text) - 80)
            match = _BLOCK_ID.search(text, tail)
            if match:
                text = text[:match.start()]
                block_id = ' id="^%s"' % attr(match.group(1))
            inner = self.inline(text)
            if tight and not block_id:
                return inner
            return "<p%s%s>%s</p>" % (block_id, line, inner)
        if isinstance(b, Heading):
            inner = self.inline(b.text)
            anchor = self._slug(plain_text(inner))
            self.headings.append((b.level, plain_text(inner), anchor, b.line))
            return '<h%d id="%s"%s>%s</h%d>' % (b.level, attr(anchor), line,
                                                inner, b.level)
        if isinstance(b, Code):
            lang = b.info.split()[0].lower() if b.info else ""
            if lang == "mermaid":
                self.has_mermaid = True
                return self.out.mermaid(b.code, line)
            return self.out.code_block(b.info, b.code, line)
        if isinstance(b, MathBlock):
            self.has_math = True
            return self.out.math_block(b.tex, line)
        if isinstance(b, Rule):
            return self.out.rule(line)
        if isinstance(b, Quote):
            return self.out.quote(self.blocks(b.children), line)
        if isinstance(b, CalloutBlock):
            return self.out.callout(b.kind, b.fold, self.inline(b.title),
                                    self.blocks(b.children), line)
        if isinstance(b, ListBlock):
            return self._list(b, line)
        if isinstance(b, Table):
            return self._table(b, line)
        if isinstance(b, HtmlBlock):
            # As written, not wrapped: an element opened in one HTML block
            # (<details>) is often closed in a later one, with Markdown in
            # between, and a wrapper would close it early.
            return sanitize_html(b.raw) + "\n"
        if isinstance(b, FrontMatter):
            return self._properties(b, line)
        return ""

    def _slug(self, text):
        base = slug(text) or "section"
        count = self.slugs.get(base, 0)
        self.slugs[base] = count + 1
        return base if count == 0 else "%s-%d" % (base, count)

    def _list(self, b, line):
        items = []
        for item in b.items:
            attrs = ' data-line="%d"' % item.line
            box = ""
            if item.task is not None:
                attrs += self.out.task_item_attrs(item.task)
                box = self.out.task_box(item.task, item.line)
            inner = self.blocks(item.children, tight=b.tight)
            if box:
                if inner.startswith("<p"):
                    close = inner.index(">") + 1
                    inner = inner[:close] + box + inner[close:]
                else:
                    inner = box + inner
            items.append("<li%s>%s</li>" % (attrs, inner))
        if b.ordered:
            start = (' start="%d"' % b.start) if b.start != 1 else ""
            return "<ol%s%s>%s</ol>" % (start, line, "".join(items))
        has_tasks = any(i.task is not None for i in b.items)
        return "<ul%s%s>%s</ul>" % (' class="contains-tasks"' if has_tasks else "",
                                    line, "".join(items))

    def _table(self, b, line):
        def cells(row, tag):
            out = []
            for idx, cell in enumerate(row):
                align = b.aligns[idx] if idx < len(b.aligns) else ""
                style = (' align="%s"' % align) if align else ""
                out.append("<%s%s>%s</%s>" % (tag, style, self.inline(cell), tag))
            return "<tr>%s</tr>" % "".join(out)
        header = cells(b.header, "th")
        rows = "".join(cells(r, "td") for r in b.rows)
        return self.out.table(header, rows, line)

    def _properties(self, b, line):
        if not b.entries:
            return ""
        rows = []
        for key, value in b.entries:
            is_tags = key.lower() in ("tags", "tag")
            if isinstance(value, list):
                parts = []
                for v in value:
                    v = str(v)
                    if is_tags:
                        parts.append(self.out.pill(self.out.tag(v.lstrip("#")),
                                                   tag=True))
                    else:
                        parts.append(self.out.pill(self.inline(v)))
                shown = " ".join(parts)
            elif is_tags and value:
                shown = " ".join(self.out.pill(self.out.tag(v.lstrip("#")), tag=True)
                                 for v in re.split(r"[,\s]+", value) if v)
            else:
                shown = self.inline(str(value))
            rows.append(self.out.property_row(key, shown))
        return self.out.properties("".join(rows), line)

    def _footnote_section(self):
        if not self.footnote_order:
            return ""
        items = []
        done = 0
        # Footnotes may refer to further footnotes; render until none is new.
        while done < len(self.footnote_order):
            label = self.footnote_order[done]
            number = done + 1
            done += 1
            if label in self.inline_notes:
                body = "<p>%s</p>" % self.inline(self.inline_notes[label])
            else:
                body = self.blocks(self.footnotes.get(label, []))
            back = ' <a class="footnote-back" href="#fnref-%s">↩</a>' % attr(label)
            if body.endswith("</p>"):
                body = body[:-4] + back + "</p>"
            else:
                body += back
            items.append('<li id="fn-%s" value="%d">%s</li>' % (attr(label),
                                                               number, body))
        return self.out.footnotes("".join(items))

    # -- inlines --

    def inline(self, text):
        if self.inline_depth >= MAX_INLINE_NESTING:
            return esc(text)
        self.inline_depth += 1
        try:
            return self._inline(text)
        finally:
            self.inline_depth -= 1

    def _inline(self, text):
        nodes = self._tokenize(text)
        self._emphasis(nodes)
        out = []
        for node in nodes:
            if isinstance(node, _Delim):
                out.append(esc(node.char * node.count))
            else:
                out.append(node)
        return "".join(out)

    def _tokenize(self, text):
        nodes = []
        buf = []
        i = 0
        n = len(text)

        def flush():
            if buf:
                nodes.append(esc("".join(buf)))
                buf.clear()

        while i < n:
            match = _ORDINARY.match(text, i)
            if match:
                buf.append(match.group(0))
                i = match.end()
                continue
            char = text[i]
            result = None
            if char == "\\":
                result = self._escape(text, i)
            elif char == "`":
                result = self._code_span(text, i)
            elif char == "$":
                result = self._math_inline(text, i)
            elif char == "<":
                result = self._angle(text, i)
            elif char == "!":
                if text.startswith("![[", i):
                    result = self._wikilink(text, i + 1, embed=True)
                elif text.startswith("![", i):
                    result = self._link(text, i + 1, image=True)
            elif char == "[":
                if text.startswith("[[", i):
                    result = self._wikilink(text, i, embed=False)
                elif text.startswith("[^", i):
                    result = self._footnote_ref(text, i)
                if result is None:
                    result = self._link(text, i, image=False)
            elif char == "^":
                if text.startswith("^[", i):
                    result = self._inline_footnote(text, i)
            elif char in "*_~=":
                result = self._delimiter(text, i)
            elif char == "#":
                result = self._tag(text, i)
            elif char == "&":
                match = _ENTITY.match(text, i)
                if match:
                    result = (match.group(0), match.end())
            elif char == "\n":
                result = self._newline(buf, text, i)
            elif char == "%":
                if text.startswith("%%", i):
                    end = text.find("%%", i + 2)
                    if end >= 0:
                        result = ("", end + 2)
            elif char in "hHwW":
                result = self._bare_url(text, i)
            if result is None:
                buf.append(char)
                i += 1
                continue
            value, i = result
            flush()
            if isinstance(value, list):
                nodes.extend(value)
            else:
                nodes.append(value)
        flush()
        return nodes

    # each returns (node or html, next index) or None

    def _escape(self, text, i):
        nxt = text[i + 1:i + 2]
        if nxt == "\n":
            return ("<br>\n", i + 2)
        if nxt and nxt in _ASCII_PUNCT:
            return (esc(nxt), i + 2)
        return None

    def _code_span(self, text, i):
        j = i
        while j < len(text) and text[j] == "`":
            j += 1
        run = j - i
        k = j
        while True:
            k = text.find("`" * run, k)
            if k < 0:
                return (esc("`" * run), j)
            end = k + run
            if (k == 0 or text[k - 1] != "`") and (end >= len(text) or text[end] != "`"):
                break
            while k < len(text) and text[k] == "`":
                k += 1
        code = text[j:k].replace("\n", " ")
        if len(code) >= 2 and code[0] == " " and code[-1] == " " and code.strip():
            code = code[1:-1]
        return (self.out.code_inline(code), k + run)

    def _math_inline(self, text, i):
        if text.startswith("$$", i):
            end = text.find("$$", i + 2)
            if end > i + 2:
                self.has_math = True
                return (self.out.math_block(text[i + 2:end].strip(), ""), end + 2)
            return None
        nxt = text[i + 1:i + 2]
        if not nxt or nxt.isspace() or nxt == "$":
            return None
        j = i + 1
        while True:
            j = text.find("$", j)
            if j < 0:
                return None
            self.shared["work"] += 200
            if self.shared["work"] > WORK_LIMIT:
                return None
            if text[j - 1] == "\\":
                j += 1
                continue
            if text[j - 1].isspace():
                j += 1
                continue
            if text[j + 1:j + 2].isdigit():
                j += 1
                continue
            break
        tex = text[i + 1:j]
        if "\n\n" in tex:
            return None
        self.has_math = True
        return (self.out.math_inline(tex), j + 1)

    def _angle(self, text, i):
        match = _AUTOLINK.match(text, i)
        if match:
            url = match.group(1)
            return ('<a href="%s">%s</a>' % (attr(safe_url(encode_url(url))),
                                             esc(url)), match.end())
        match = _EMAIL.match(text, i)
        if match:
            mail = match.group(1)
            return ('<a href="mailto:%s">%s</a>' % (attr(mail), esc(mail)),
                    match.end())
        match = _INLINE_TAG.match(text, i)
        if match:
            raw = match.group(0)
            if raw.startswith("<!--"):
                return ("", match.end())
            return (sanitize_html(raw), match.end())
        return None

    def _delimiter(self, text, i):
        char = text[i]
        j = i
        while j < len(text) and text[j] == char:
            j += 1
        count = j - i
        if char in "~=" and count != 2:
            return (esc(char * count), j)
        before = text[i - 1] if i > 0 else ""
        after = text[j] if j < len(text) else ""
        left = not _is_space(after) and (
            not _is_punct(after) or _is_space(before) or _is_punct(before))
        right = not _is_space(before) and (
            not _is_punct(before) or _is_space(after) or _is_punct(after))
        if char == "_":
            can_open = left and (not right or _is_punct(before))
            can_close = right and (not left or _is_punct(after))
        else:
            can_open, can_close = left, right
        return (_Delim(char, count, can_open, can_close), j)

    def _emphasis(self, nodes):
        i = 0
        while i < len(nodes):
            closer = nodes[i]
            if not isinstance(closer, _Delim) or not closer.can_close or \
                    closer.count == 0:
                i += 1
                continue
            found = None
            self.shared["work"] += i
            if self.shared["work"] > WORK_LIMIT:
                return
            for j in range(i - 1, -1, -1):
                opener = nodes[j]
                if not isinstance(opener, _Delim) or opener.char != closer.char \
                        or not opener.can_open or opener.count == 0:
                    continue
                if closer.char in "*_" and (opener.can_close or closer.can_open) \
                        and (opener.original + closer.original) % 3 == 0 \
                        and not (opener.original % 3 == 0 and closer.original % 3 == 0):
                    continue
                found = j
                break
            if found is None:
                i += 1
                continue
            opener = nodes[found]
            if closer.char == "~":
                use, kind = 2, "del"
            elif closer.char == "=":
                use, kind = 2, "mark"
            elif opener.count >= 2 and closer.count >= 2:
                use, kind = 2, "strong"
            else:
                use, kind = 1, "em"
            opener.count -= use
            closer.count -= use
            for k in range(found + 1, i):
                if isinstance(nodes[k], _Delim):
                    nodes[k].can_open = nodes[k].can_close = False
            nodes.insert(found + 1, self.out.inline_open(kind))
            i += 1
            nodes.insert(i, self.out.inline_close(kind))
            i += 1
            if closer.count == 0:
                i += 1

    def _tag(self, text, i):
        if i > 0 and not text[i - 1].isspace() and text[i - 1] not in "([{,;":
            return None
        match = _TAG.match(text, i)
        if not match:
            return None
        name = match.group(1).rstrip("/")
        if not name or name.isdigit() or name.startswith("/"):
            return None
        return (self.out.tag(name), i + 1 + len(name))

    def _newline(self, buf, text, i):
        hard = False
        if buf:
            tail = "".join(buf)
            stripped = tail.rstrip(" ")
            if len(tail) - len(stripped) >= 2:
                hard = True
            buf[:] = [stripped] if stripped else []
        if hard or self.breaks:
            return ("<br>\n", i + 1)
        return ("\n", i + 1)

    def _bare_url(self, text, i):
        if i > 0 and (text[i - 1].isalnum() or text[i - 1] in "/:@"):
            return None
        match = _BARE_URL.match(text, i)
        if not match:
            return None
        url = match.group(0)
        end = match.end()
        while end < len(text) and text[end] == ")" and url.count("(") > url.count(")"):
            url += ")"
            end += 1
        href = url if not url.lower().startswith("www.") else "https://" + url
        return ('<a href="%s">%s</a>' % (attr(encode_url(href)), esc(url)), end)

    # -- links --

    def _close_bracket(self, text, i):
        if self.shared["work"] > WORK_LIMIT or text.find("]", i) < 0:
            return -1
        depth = 0
        j = i
        limit = min(len(text), i + MAX_LABEL)
        self.shared["work"] += limit - i
        while j < limit:
            char = text[j]
            if char == "\\":
                j += 2
                continue
            if char == "`":
                k = j
                while k < len(text) and text[k] == "`":
                    k += 1
                end = text.find("`" * (k - j), k)
                j = (end + (k - j)) if end >= 0 else k
                continue
            if char == "[":
                depth += 1
            elif char == "]":
                depth -= 1
                if depth == 0:
                    return j
            j += 1
        return -1

    def _destination(self, text, i):
        """(url, title, end) for an inline link's "(...)" starting at i."""
        n = len(text)
        j = i + 1
        while j < n and text[j] in " \t\n":
            j += 1
        if j < n and text[j] == "<":
            end = text.find(">", j)
            if end < 0 or "\n" in text[j:end]:
                return None
            url = text[j + 1:end]
            j = end + 1
        else:
            depth = 0
            start = j
            while j < n:
                char = text[j]
                if char == "\\" and j + 1 < n:
                    j += 2
                    continue
                if char.isspace():
                    break
                if char == "(":
                    depth += 1
                elif char == ")":
                    if depth == 0:
                        break
                    depth -= 1
                j += 1
            url = text[start:j]
        while j < n and text[j] in " \t\n":
            j += 1
        title = ""
        if j < n and text[j] in "\"'(":
            close = {"\"": "\"", "'": "'", "(": ")"}[text[j]]
            end = j + 1
            while end < n and text[end] != close:
                if text[end] == "\\":
                    end += 1
                end += 1
            if end >= n:
                return None
            title = text[j + 1:end]
            j = end + 1
            while j < n and text[j] in " \t\n":
                j += 1
        if j < n and text[j] == ")":
            return (re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", url), title, j + 1)
        # Obsidian accepts spaces in a target: [a](my note.md).
        end = text.find(")", i)
        if end > i and "\n" not in text[i:end] and "(" not in text[i + 1:end]:
            return (text[i + 1:end].strip(), "", end + 1)
        return None

    def _link(self, text, i, image):
        close = self._close_bracket(text, i)
        if close < 0:
            return None
        label = text[i + 1:close]
        start = i - 1 if image else i
        nxt = text[close + 1:close + 2]
        dest = None
        if nxt == "(":
            parsed = self._destination(text, close + 1)
            if parsed:
                url, title, end = parsed
                dest = (url, title)
        if dest is None and nxt == "[":
            ref_end = text.find("]", close + 2)
            if ref_end >= 0:
                ref = text[close + 2:ref_end] or label
                found = self.refs.get(_normal_label(ref))
                if found:
                    dest, end = found, ref_end + 1
        if dest is None:
            found = self.refs.get(_normal_label(label))
            if found and not label.startswith("^"):
                dest, end = found, close + 1
        if dest is None:
            return None
        url, title = dest
        if image:
            return (self._image(url, label, title), end)
        href = self._href(url)
        inner = self.inline(label)
        classes = ""
        if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", url) and not url.startswith("#"):
            classes = ' class="internal"'
        return ('<a href="%s"%s%s>%s</a>' % (
            attr(href), classes,
            (' title="%s"' % attr(title)) if title else "", inner), end)

    def _href(self, url):
        return safe_url(encode_url(url))

    def _image(self, url, alt, title):
        width = height = ""
        if "|" in alt:
            alt, size = alt.rsplit("|", 1)
            match = _SIZE.match(size.strip())
            if match:
                width, height = match.group(1), match.group(2) or ""
            else:
                alt = alt + "|" + size
        src = safe_url(encode_url(url), image=True)
        return self.out.image(src, plain_text(self.inline(alt)), title, width, height)

    def _wikilink(self, text, i, embed):
        end = text.find("]]", i + 2)
        if end < 0 or "\n" in text[i:end]:
            return None
        inner = text[i + 2:end].replace("\\|", "|")
        target, _, alias = inner.partition("|")
        target = target.strip()
        page, _, section = target.partition("#")
        page = page.strip()
        start_end = end + 2
        url = self.resolve(page) if (self.resolve and page) else None
        if embed:
            return (self._embed(page, section, alias, url), start_end)
        if not page:
            href = "#" + (self._section_anchor(section))
        elif url:
            href = url + (("#" + self._section_anchor(section)) if section else "")
        else:
            href = "kss-wikilink:" + quote(page)
        shown = alias.strip() if alias.strip() else (
            (page + (" › " + section if section else "")) if page else section)
        cls = "internal" if (url or not page) else "internal unresolved"
        return ('<a class="%s" href="%s">%s</a>' % (cls, attr(href),
                                                    self.inline(shown)), start_end)

    def _section_anchor(self, section):
        section = section.strip()
        if section.startswith("^"):
            return section
        return slug(section)

    def _embed(self, page, section, alias, url):
        ext = os.path.splitext(page)[1].lower()
        if ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp",
                   ".avif", ".ico"):
            width = height = ""
            match = _SIZE.match(alias.strip())
            if match:
                width, height = match.group(1), match.group(2) or ""
            src = url or encode_url(page)
            return self.out.image(src, os.path.basename(page), "", width, height)
        if ext and ext != ".md":
            href = url or encode_url(page)
            return '<a class="internal" href="%s">%s</a>' % (attr(href),
                                                             esc(alias or page))
        if self.embed and self.depth < 2 and page and \
                self.shared["embeds"] < MAX_EMBEDS:
            self.shared["embeds"] += 1
            found = self.embed(page)
            if found:
                title, body, href = found
                if section:
                    body = extract_section(body, section)
                    title = "%s › %s" % (title, section)
                sub = Renderer(self.out, self.breaks, self.resolve, self.embed,
                               self.depth + 1, self.shared)
                rendered = render_with(sub, body)
                self.has_math |= sub.has_math
                self.has_mermaid |= sub.has_mermaid
                return self.out.embed_note(title, rendered, href)
        href = "kss-wikilink:" + quote(page)
        return '<a class="internal unresolved" href="%s">%s</a>' % (
            attr(href), esc(alias or page))

    def _footnote_ref(self, text, i):
        end = text.find("]", i)
        if end < 0:
            return None
        label = text[i + 2:end].lower()
        if label not in self.footnotes or text[end + 1:end + 2] == ":":
            return None
        return (self._note_ref(label), end + 1)

    def _inline_footnote(self, text, i):
        close = self._close_bracket(text, i + 1)
        if close < 0:
            return None
        label = "inline-%d" % (len(self.inline_notes) + 1)
        self.inline_notes[label] = text[i + 2:close]
        return (self._note_ref(label), close + 1)

    def _note_ref(self, label):
        if label not in self.footnote_order:
            self.footnote_order.append(label)
        number = self.footnote_order.index(label) + 1
        return ('<sup class="footnote-ref" id="fnref-%s"><a href="#fn-%s">%d</a>'
                '</sup>' % (attr(label), attr(label), number))


def extract_section(text, heading):
    """The part of a note under `heading`, down to the next heading of the same
    or a higher level; the whole note if there is no such heading."""
    lines = text.split("\n")
    wanted = slug(heading)
    if heading.startswith("^"):
        block = heading[1:]
        for line in lines:
            if line.rstrip().endswith("^" + block):
                return line.rstrip()[:-len(block) - 1].rstrip()
        return text
    for idx, line in enumerate(lines):
        match = _ATX.match(line)
        if match and slug(match.group(2)) == wanted:
            level = len(match.group(1))
            out = [line]
            for rest in lines[idx + 1:]:
                other = _ATX.match(rest)
                if other and len(other.group(1)) <= level:
                    break
                out.append(rest)
            return "\n".join(out)
    return text


@dataclass
class Document:
    html: str
    headings: list
    has_math: bool
    has_mermaid: bool


def render_with(renderer, text):
    parser = BlockParser()
    blocks = parser.parse_document(text)
    return renderer.render_document(blocks, parser)


def render(text, output=None, breaks=True, resolve=None, embed=None):
    """Markdown `text` as a Document: the HTML of its body plus what the
    viewer needs to know about it."""
    renderer = Renderer(output, breaks, resolve, embed)
    body = render_with(renderer, text)
    return Document(body, renderer.headings, renderer.has_math,
                    renderer.has_mermaid)


# ---- finding notes -------------------------------------------------------------

#: How many files a folder may have before a [[link]] stops looking through it.
#: A note opened from the home folder must not make the viewer walk the disk.
VAULT_FILE_LIMIT = 20000
_SKIP_DIRS = frozenset((".git", ".trash", "node_modules", "__pycache__",
                        ".venv", "venv", ".cache"))


class Vault:
    """Finds what a [[link]] names, the way Obsidian does: by file name,
    anywhere in the vault - the nearest folder above the note that has an
    .obsidian folder, else the note's own folder."""

    def __init__(self, note_path):
        self.note_dir = os.path.dirname(os.path.abspath(note_path))
        self.root = self.find_root(self.note_dir)
        self._index = None

    @staticmethod
    def find_root(folder):
        home = os.path.expanduser("~")
        current = folder
        while True:
            if os.path.isdir(os.path.join(current, ".obsidian")):
                return current
            parent = os.path.dirname(current)
            if parent == current or current == home:
                return folder
            current = parent

    def _build(self):
        index = {}
        count = 0
        for top, dirs, files in os.walk(self.root):
            dirs[:] = sorted(d for d in dirs
                             if not d.startswith(".") and d not in _SKIP_DIRS)
            for name in files:
                count += 1
                if count > VAULT_FILE_LIMIT:
                    self._index = index
                    return
                index.setdefault(name.lower(), []).append(os.path.join(top, name))
        self._index = index

    def find(self, target):
        """The file a link names, or None."""
        target = target.strip().replace("\\", "/")
        if not target:
            return None
        has_ext = bool(os.path.splitext(target)[1])
        candidates = [target] if has_ext else [target + ".md", target]
        for name in candidates:
            for base in (self.note_dir, self.root):
                path = os.path.normpath(os.path.join(base, name))
                if os.path.isfile(path) and self.contains(path):
                    return path
        if self._index is None:
            self._build()
        for name in candidates:
            base_name = os.path.basename(name).lower()
            found = self._index.get(base_name, [])
            if "/" in name:
                tail = "/" + name.lower()
                found = [p for p in found if p.lower().endswith(tail)]
            found = [p for p in found if self.contains(p)]
            if found:
                return min(found, key=lambda p: (
                    not p.startswith(self.note_dir), p.count(os.sep), p))
        return None

    def contains(self, path):
        """Whether `path` is inside the vault (or the note's folder), with
        links followed: "[[../../somewhere/else]]" finds nothing."""
        real = os.path.realpath(path)
        for base in (self.root, self.note_dir):
            base = os.path.realpath(base)
            if real == base or real.startswith(base.rstrip(os.sep) + os.sep):
                return True
        return False

    def forget(self):
        self._index = None

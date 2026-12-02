"""The Markdown viewer's pages: what the parser's HTML is shown inside.

Two displays, two kinds of page:

* the web engine gets a *shell* - stylesheet, a content security policy and
  mdassets/kss.js - loaded once per note. The body is put in afterwards by
  kss.js (kssUpdate), so typing in the editor updates the preview without
  reloading it, and the page stays where it was scrolled to.
* Qt's own rich text (QTextBrowser) understands a small part of HTML and CSS:
  no rounded boxes, no left-only borders, no masks. RichOutput draws the same
  things from what it does have - tables with a coloured first cell for a bar,
  colours written on each span - and leaves math and diagrams as their source.

Colours come from the window's palette (a dict of "#rrggbb" by role, see
`theme()`), so the page follows the desktop's light or dark scheme.

Qt-free and standard library only.
"""

from __future__ import annotations

import html
import json
import os
from urllib.parse import quote

from . import mdhighlight, mdparse

ASSETS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mdassets")

#: Code colours: One Light and One Dark, readable on either background.
SYNTAX_LIGHT = {
    "kw": "#a626a4", "type": "#c18401", "lit": "#986801", "num": "#986801",
    "str": "#50a14f", "com": "#a0a1a7", "fn": "#4078f2", "meta": "#e45649",
    "key": "#e45649", "tag": "#e45649", "attr": "#986801", "add": "#50a14f",
    "del": "#e45649", "hunk": "#4078f2", "var": "#e45649",
}
SYNTAX_DARK = {
    "kw": "#c678dd", "type": "#e5c07b", "lit": "#d19a66", "num": "#d19a66",
    "str": "#98c379", "com": "#7f848e", "fn": "#61afef", "meta": "#e06c75",
    "key": "#e06c75", "tag": "#e06c75", "attr": "#d19a66", "add": "#98c379",
    "del": "#e06c75", "hunk": "#61afef", "var": "#e06c75",
}

#: A highlight's background: Obsidian's yellow, kept see-through so the text
#: stays readable on either scheme.
MARK_LIGHT = "#fff3a3"
MARK_DARK = "#6b5d1a"


# ---- colours -------------------------------------------------------------------

def _rgb(colour):
    colour = colour.lstrip("#")
    return tuple(int(colour[i:i + 2], 16) for i in (0, 2, 4))


def _hex(rgb):
    return "#%02x%02x%02x" % tuple(max(0, min(255, round(c))) for c in rgb)


def mix(a, b, amount):
    """`a` moved `amount` (0..1) of the way towards `b`."""
    ra, rb = _rgb(a), _rgb(b)
    return _hex(tuple(x + (y - x) * amount for x, y in zip(ra, rb)))


def luminance(colour):
    r, g, b = _rgb(colour)
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255


def theme(base="#ffffff", text="#1f1f1f", accent="#3daee9", link=None,
          font_family="sans-serif", font_px=16, mono_family="monospace"):
    """Everything the stylesheets need, from a few palette colours."""
    dark = luminance(base) < 0.5
    return {
        "dark": dark,
        "bg": base,
        "fg": text,
        "dim": mix(text, base, 0.38),
        "faint": mix(text, base, 0.6),
        "border": mix(text, base, 0.82),
        "code_bg": mix(text, base, 0.94 if not dark else 0.9),
        "tint": mix(accent, base, 0.88),
        "accent": accent,
        "link": link or accent,
        "mark": MARK_DARK if dark else MARK_LIGHT,
        "syntax": SYNTAX_DARK if dark else SYNTAX_LIGHT,
        "font": font_family,
        "font_px": font_px,
        "mono": mono_family,
    }


def _font_stack(family, fallback):
    return "%s, %s" % (json.dumps(family), fallback)


def file_url(path):
    """A file:// URL for a local path, percent-encoded."""
    return "file://" + quote(os.path.abspath(path))


# ---- the web engine's page -----------------------------------------------------

def web_css(t, assets_url):
    syntax = "\n".join(
        ".tok-%s { color: %s; }" % (kind, colour)
        for kind, colour in t["syntax"].items())
    callouts = "\n".join(
        '.callout[data-callout="%s"] { --callout-color: %s; '
        '--callout-icon: url("%s/icons/%s.svg"); }' % (kind, rgb, assets_url, icon)
        for kind, (rgb, icon) in mdparse.CALLOUTS.items())
    return """
:root {
  color-scheme: %(scheme)s;
  --bg: %(bg)s; --fg: %(fg)s; --dim: %(dim)s; --faint: %(faint)s;
  --border: %(border)s; --code-bg: %(code_bg)s; --accent: %(accent)s;
  --link: %(link)s; --tint: %(tint)s; --mark: %(mark)s;
}
html { background: var(--bg); }
body {
  margin: 0; background: var(--bg); color: var(--fg);
  font-family: %(font)s; font-size: %(font_px)dpx; line-height: 1.6;
  -webkit-font-smoothing: antialiased; overflow-wrap: break-word;
}
main { max-width: 46em; margin: 0 auto; padding: 24px 32px 64px; }
main > :first-child { margin-top: 0; }
::selection { background: color-mix(in srgb, var(--accent) 35%%, transparent); }
a { color: var(--link); text-decoration: none; }
a:hover { text-decoration: underline; }
a.internal.unresolved { opacity: 0.65; text-decoration: underline dotted; }
p, ul, ol, blockquote, .table-wrap, .code-block, .callout, .properties,
.math-display, .mermaid-block, .html-block, .embed { margin: 0 0 1em; }
h1, h2, h3, h4, h5, h6 { line-height: 1.25; margin: 1.4em 0 0.6em; font-weight: 700; }
h1 { font-size: 1.8em; } h2 { font-size: 1.5em; } h3 { font-size: 1.3em; }
h4 { font-size: 1.15em; } h5 { font-size: 1.05em; } h6 { font-size: 1em; color: var(--dim); }
hr { border: none; border-top: 1px solid var(--border); margin: 2em 0; }
img { max-width: 100%%; height: auto; border-radius: 4px; }
ul, ol { padding-left: 1.6em; }
li { margin: 0.15em 0; }
li > ul, li > ol, li > p { margin-bottom: 0.2em; }
ul.contains-tasks { list-style: none; padding-left: 0.4em; }
ul.contains-tasks ul.contains-tasks { padding-left: 1.4em; }
ul.contains-tasks > li:not(.task) { list-style: disc; margin-left: 1.2em; }
.task-box {
  display: inline-block; width: 0.95em; height: 0.95em; margin: 0 0.5em 0 0;
  vertical-align: -0.12em; border: 1.5px solid var(--dim); border-radius: 3px;
  box-sizing: border-box; cursor: pointer; position: relative;
}
.task-box:hover { border-color: var(--accent); text-decoration: none; }
.task-box.done { background: var(--accent); border-color: var(--accent); }
.task-box.done::after {
  content: ""; position: absolute; inset: 1px; background: var(--bg);
  -webkit-mask: url("%(assets)s/icons/check.svg") center / contain no-repeat;
}
li.task.done[data-task="x"], li.task.done[data-task="X"],
li.task.done[data-task="-"] { color: var(--dim); text-decoration: line-through; }
li.task.done > ul, li.task.done > ol { text-decoration: none; }
blockquote {
  margin-left: 0; padding: 0.1em 0 0.1em 1em; color: var(--dim);
  border-left: 3px solid var(--accent);
}
blockquote > :last-child, .callout-content > :last-child,
li > :last-child, .embed-content > :last-child { margin-bottom: 0; }
code, pre, kbd {
  font-family: %(mono)s; font-size: 0.875em;
}
:not(pre) > code {
  background: var(--code-bg); border-radius: 4px; padding: 0.1em 0.35em;
}
kbd {
  border: 1px solid var(--border); border-bottom-width: 2px;
  border-radius: 4px; padding: 0 0.35em;
}
.code-block { position: relative; background: var(--code-bg); border-radius: 6px; }
.code-block pre { margin: 0; padding: 12px 16px; overflow-x: auto; line-height: 1.5; }
.code-block pre code { font-size: 1em; }
.code-lang {
  position: absolute; top: 4px; right: 10px; font-size: 0.72em;
  color: var(--faint); user-select: none;
}
.code-copy {
  position: absolute; top: 6px; right: 6px; width: 26px; height: 26px;
  border: 1px solid var(--border); border-radius: 5px; background: var(--bg);
  cursor: pointer; opacity: 0; transition: opacity 0.12s;
}
.code-copy::before {
  content: ""; position: absolute; inset: 5px; background: var(--dim);
  -webkit-mask: url("%(assets)s/icons/copy.svg") center / contain no-repeat;
}
.code-copy.copied::before {
  background: var(--accent);
  -webkit-mask-image: url("%(assets)s/icons/check.svg");
}
.code-block:hover .code-copy { opacity: 1; }
.code-block:hover .code-lang { opacity: 0; }
.tok-com { font-style: italic; }
.tok-add { background: color-mix(in srgb, currentColor 12%%, transparent); }
.tok-del { background: color-mix(in srgb, currentColor 12%%, transparent); }
%(syntax)s
mark { background: var(--mark); color: inherit; border-radius: 2px; padding: 0 1px; }
del { color: var(--dim); }
.tag {
  display: inline-block; background: var(--tint); color: var(--accent);
  border-radius: 1em; padding: 0 0.55em; font-size: 0.875em; line-height: 1.5;
}
.tag:hover { text-decoration: none; filter: brightness(1.1); }
.table-wrap { overflow-x: auto; }
table { border-collapse: collapse; }
th, td { border: 1px solid var(--border); padding: 6px 12px; vertical-align: top; }
th { background: var(--code-bg); font-weight: 600; }
.callout {
  --callout-color: 8, 109, 221;
  background: rgba(var(--callout-color), 0.1);
  border-radius: 6px; padding: 12px 14px 12px 16px;
}
.callout-title {
  display: flex; align-items: center; gap: 8px; font-weight: 600;
  color: rgb(var(--callout-color)); list-style: none; cursor: default;
}
details.callout > summary { cursor: pointer; }
.callout-title::-webkit-details-marker { display: none; }
.callout-icon {
  flex: none; width: 18px; height: 18px; background: rgb(var(--callout-color));
  -webkit-mask: var(--callout-icon) center / contain no-repeat;
}
.callout-fold {
  flex: none; width: 0.55em; height: 0.55em; margin-left: 2px;
  border-right: 2px solid currentColor; border-bottom: 2px solid currentColor;
  transform: rotate(-45deg); transition: transform 0.12s;
}
details.callout[open] > summary .callout-fold { transform: rotate(45deg); }
.callout-content { margin-top: 8px; }
.callout-title + .callout-content:empty { display: none; }
%(callouts)s
.properties {
  border: 1px solid var(--border); border-radius: 6px; padding: 6px 10px;
  font-size: 0.92em;
}
.properties table { width: 100%%; }
.properties th, .properties td { border: none; background: none; padding: 3px 6px; }
.properties th { color: var(--dim); font-weight: 400; text-align: left; width: 28%%; }
.pill {
  display: inline-block; background: var(--code-bg); border-radius: 1em;
  padding: 0 0.6em; margin: 1px 2px 1px 0;
}
.pill.tag-pill { background: none; padding: 0; }
.math-display { overflow-x: auto; overflow-y: hidden; text-align: center; }
.math-error, .mermaid-error {
  color: #e45649; font-family: %(mono)s; font-size: 0.85em; white-space: pre-wrap;
}
.mermaid-block { text-align: center; overflow-x: auto; }
.mermaid-block svg { max-width: 100%%; height: auto; }
pre.mermaid { color: var(--faint); font-size: 0.8em; text-align: left; }
.embed { border-left: 2px solid var(--accent); padding: 0.2em 0 0.2em 1em; }
.embed-title { font-size: 0.85em; margin-bottom: 0.4em; }
.footnotes { font-size: 0.88em; color: var(--dim); }
.footnotes hr { margin: 2.5em 0 1em; }
.footnote-ref { font-size: 0.75em; line-height: 0; }
.footnote-back { margin-left: 0.25em; }
@media print { .code-copy { display: none; } }
""" % {
        "scheme": "dark" if t["dark"] else "light",
        "bg": t["bg"], "fg": t["fg"], "dim": t["dim"], "faint": t["faint"],
        "border": t["border"], "code_bg": t["code_bg"], "accent": t["accent"],
        "link": t["link"], "tint": t["tint"], "mark": t["mark"],
        "font": _font_stack(t["font"], "sans-serif"),
        "font_px": t["font_px"],
        "mono": _font_stack(t["mono"], "monospace"),
        "syntax": syntax, "callouts": callouts, "assets": assets_url,
    }


def web_shell(t, nonce, assets_dir=ASSETS_DIR, remote_images=False):
    """The page the web engine loads once per note; kss.js fills it."""
    assets_url = file_url(assets_dir)
    # Scripts only from this application's own files, and only those carrying
    # the nonce: a <script> or an onclick= in a note never runs. Images come
    # from the disk; from the internet only when the user switched that on -
    # a remote image tells its server that, when and from where the note was
    # opened. Nothing else may be fetched at all.
    images = "file: data:" + (" http: https:" if remote_images else "")
    policy = ("default-src 'none'; script-src 'nonce-%s'; "
              "style-src 'unsafe-inline' file:; font-src file: data:; "
              "img-src %s; media-src 'none'; "
              "connect-src 'none'; frame-src 'none'; object-src 'none'; "
              "worker-src 'none'; manifest-src 'none'; "
              "base-uri 'none'; form-action 'none'" % (nonce, images))
    return """<!DOCTYPE html>
<html><head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="%s">
<style>%s</style>
<script nonce="%s" src="%s/kss.js" data-assets="%s" data-dark="%s"></script>
</head><body><main id="content"></main></body></html>
""" % (html.escape(policy), web_css(t, assets_url), nonce, assets_url,
       html.escape(assets_url), "1" if t["dark"] else "0")


# ---- Qt's rich text ------------------------------------------------------------

class RichOutput(mdparse.WebOutput):
    """The parser's output in the HTML subset QTextBrowser can draw."""

    rich = True

    def __init__(self, t):
        self.t = t
        self.styles = {kind: "color: %s;%s" % (colour,
                                               " font-style: italic;" if kind == "com" else "")
                       for kind, colour in t["syntax"].items()}

    def inline_open(self, kind):
        return {"em": "<i>", "strong": "<b>", "del": "<s>",
                "mark": '<span style="background-color: %s;">' % self.t["mark"]}[kind]

    def inline_close(self, kind):
        return {"em": "</i>", "strong": "</b>", "del": "</s>",
                "mark": "</span>"}[kind]

    def _box(self, inner, background, bar=None, line=""):
        """A full-width panel; with `bar`, a coloured stripe down its left."""
        stripe = ('<td width="3" bgcolor="%s"></td>' % bar) if bar else ""
        return ('<table width="100%%" cellspacing="0" cellpadding="8" '
                'border="0"%s style="margin-top: 4px; margin-bottom: 12px;">'
                '<tr>%s<td bgcolor="%s">%s</td></tr></table>'
                % (line, stripe, background, inner))

    def _label(self, text):
        return ('<p align="right" style="margin: 0; font-size: small; color: %s;">'
                '%s</p>' % (self.t["faint"], mdparse.esc(text)))

    def code_block(self, info, code, line):
        lang = info.split()[0] if info else ""
        body = mdhighlight.highlight(code, lang, self.styles)
        label = self._label(lang) if lang else ""
        return self._box('%s<pre style="margin: 0;">%s</pre>' % (label, body),
                         self.t["code_bg"], line=line)

    def code_inline(self, code):
        return ('<code style="background-color: %s;">&nbsp;%s&nbsp;</code>'
                % (self.t["code_bg"], mdparse.esc(code)))

    def mermaid(self, code, line):
        return self._box(self._label("Diagram - drawn with the web engine only")
                         + '<pre style="margin: 0; color: %s;">%s</pre>'
                         % (self.t["dim"], mdparse.esc(code)),
                         self.t["code_bg"], line=line)

    def math_block(self, tex, line):
        return ('<p align="center"%s><code style="color: %s;">%s</code></p>'
                % (line, self.t["accent"], mdparse.esc(tex)))

    def math_inline(self, tex):
        return '<code style="color: %s;">%s</code>' % (self.t["accent"],
                                                       mdparse.esc(tex))

    def quote(self, body, line):
        return self._box('<div style="color: %s;">%s</div>' % (self.t["dim"], body),
                         self.t["bg"], bar=self.t["accent"], line=line)

    def callout(self, kind, fold, title, body, line):
        rgb = "rgb(%s)" % mdparse.CALLOUTS[kind][0]
        colour = _hex(tuple(int(c) for c in mdparse.CALLOUTS[kind][0].split(",")))
        tint = mix(colour, self.t["bg"], 0.88)
        head = ('<p style="margin: 0 0 6px 0;"><img src="kss-icon:%s" width="16" '
                'height="16"> <b style="color: %s;">%s</b></p>'
                % (kind, rgb, title))
        return self._box(head + body, tint, bar=colour, line=line)

    def task_box(self, state, line_no):
        done = state not in (" ", "")
        return ('<a href="kss-task:%d" style="text-decoration: none; color: %s;">'
                '%s</a>&nbsp;' % (line_no, self.t["accent"] if done else self.t["dim"],
                                  "☑" if done else "☐"))

    def task_item_attrs(self, state):
        return ""

    def image(self, src, alt, title, width, height):
        size = ""
        if width:
            size += ' width="%s"' % width
        if height:
            size += ' height="%s"' % height
        return '<img src="%s" alt="%s"%s>' % (mdparse.attr(src), mdparse.attr(alt),
                                              size)

    def table(self, header, rows, line):
        return ('<table border="1" cellspacing="0" cellpadding="6"%s '
                'style="border-color: %s; border-style: solid; margin-bottom: 12px;">'
                '<thead>%s</thead><tbody>%s</tbody></table>'
                % (line, self.t["border"], header, rows))

    def properties(self, rows, line):
        return self._box('<table cellspacing="0" cellpadding="2" width="100%%">%s'
                         '</table>' % rows, self.t["code_bg"], line=line)

    def property_row(self, key, value):
        return ('<tr><td width="28%%" style="color: %s;">%s</td><td>%s</td></tr>'
                % (self.t["dim"], mdparse.esc(key), value))

    def pill(self, inner, tag=False):
        if tag:
            return inner
        return '<span style="background-color: %s;">&nbsp;%s&nbsp;</span>' % (
            self.t["code_bg"], inner)

    def tag(self, name):
        return ('<a href="kss-tag:%s" style="text-decoration: none; color: %s; '
                'background-color: %s;">&nbsp;#%s&nbsp;</a>'
                % (mdparse.attr(quote(name)), self.t["accent"], self.t["tint"],
                   mdparse.esc(name)))

    def embed_note(self, title, body, href):
        head = ('<p style="margin: 0 0 6px 0; font-size: small;"><a href="%s">%s</a>'
                '</p>' % (mdparse.attr(href), mdparse.esc(title)))
        return self._box(head + body, self.t["bg"], bar=self.t["accent"])

    def footnotes(self, items):
        return ('<hr><ol style="font-size: small; color: %s;">%s</ol>'
                % (self.t["dim"], items))


def rich_stylesheet(t):
    """The default stylesheet of the QTextDocument the fallback display shows."""
    return """
body { color: %(fg)s; }
a { color: %(link)s; text-decoration: none; }
h1 { font-size: xx-large; font-weight: 700; }
h2 { font-size: x-large; font-weight: 700; }
h3 { font-size: large; font-weight: 700; }
h4, h5 { font-size: medium; font-weight: 700; }
h6 { font-size: medium; font-weight: 700; color: %(dim)s; }
code, pre { font-family: %(mono)s; }
th { background-color: %(code_bg)s; font-weight: 600; }
hr { color: %(border)s; }
""" % {"fg": t["fg"], "link": t["link"], "dim": t["dim"],
       "mono": json.dumps(t["mono"]), "code_bg": t["code_bg"],
       "border": t["border"]}


def rich_page(body, t):
    # Qt's rich text cannot style by class; the two classes that matter get
    # their look written in.
    body = body.replace('<a class="internal unresolved"',
                        '<a style="color: %s;"' % t["dim"])
    body = body.replace('<ul class="contains-tasks"',
                        '<ul style="list-style-type: none;"')
    return ('<html><body style="font-family: %s;">%s</body></html>'
            % (html.escape(json.dumps(t["font"])), body))

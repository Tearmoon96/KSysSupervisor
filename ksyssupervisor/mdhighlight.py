"""Colour for code blocks in the Markdown viewer.

A small tokenizer per language: comments, strings, numbers, keywords, types
and the names of called functions - the things that make code readable at a
glance. It is not a parser and does not try to be; a construct it does not know
is simply left uncoloured. Both of the viewer's displays use it, so a code
block looks the same with or without the web engine.

Output is HTML: each token a <span class="tok-KIND">, or, for Qt's rich text
(which is unreliable with classes inside <pre>), a span carrying the colour
itself when `styles` maps the kinds to CSS.

Qt-free and standard library only.
"""

from __future__ import annotations

import html
import re

#: Token kinds, in the order a theme lists them.
KINDS = ("kw", "type", "lit", "num", "str", "com", "fn", "meta", "key",
         "tag", "attr", "add", "del", "hunk", "var")

_IDENT = r"[^\W\d]\w*"


def _words(text):
    return frozenset(text.split())


class Language:
    """Patterns tried in order at each position, and the word lists that
    classify a plain identifier."""

    def __init__(self, patterns, keywords="", types="", literals="",
                 ignore_case=False, calls=True):
        self.keywords = _words(keywords.lower() if ignore_case else keywords)
        self.types = _words(types)
        self.literals = _words(literals.lower() if ignore_case else literals)
        self.ignore_case = ignore_case
        self.calls = calls
        parts = []
        self.kinds = []
        for kind, pattern in patterns:
            parts.append("(%s)" % pattern)
            self.kinds.append(kind)
        parts.append("(%s)" % _IDENT)
        self.kinds.append("ident")
        flags = re.MULTILINE | (re.IGNORECASE if ignore_case else 0)
        self.regex = re.compile("|".join(parts), flags)


# Shared pieces.
_DQ = r'"(?:[^"\\\n]|\\.)*"'
_SQ = r"'(?:[^'\\\n]|\\.)*'"
_BT = r"`(?:[^`\\]|\\.)*`"
_C_COMMENT = r"//[^\n]*|/\*[\s\S]*?(?:\*/|$(?![\s\S]))"
_HASH_COMMENT = r"#[^\n]*"
_NUMBER = (r"\b(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+|"
           r"\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?)[a-zA-Z]*\b")


def _c_like(keywords, types="", literals="true false null",
            extra=(), strings=(_DQ, _SQ)):
    patterns = [("com", _C_COMMENT)]
    patterns += list(extra)
    patterns += [("str", s) for s in strings]
    patterns.append(("num", _NUMBER))
    return Language(patterns, keywords, types, literals)


PYTHON = Language(
    [("com", _HASH_COMMENT),
     ("str", r"(?i:[rbuf]{0,2})(?:\"\"\"[\s\S]*?(?:\"\"\"|$(?![\s\S]))|"
             r"'''[\s\S]*?(?:'''|$(?![\s\S])))"),
     ("str", r"(?i:[rbuf]{0,2})(?:" + _DQ + "|" + _SQ + ")"),
     ("meta", r"^[ \t]*@[\w.]+"),
     ("num", _NUMBER)],
    keywords="and as assert async await break class continue def del elif "
             "else except finally for from global if import in is lambda "
             "nonlocal not or pass raise return try while with yield match "
             "case",
    types="int float str bytes bool list dict set tuple object type "
          "Exception self cls",
    literals="True False None")

SHELL = Language(
    [("com", r"(?:(?<=\s)|^)#[^\n]*"),
     ("str", _DQ), ("str", r"'[^']*'"),
     ("var", r"\$\{[^}\n]*\}|\$[A-Za-z_]\w*|\$[0-9@#?$!*-]"),
     ("num", r"\b\d+\b")],
    keywords="if then else elif fi for while until do done case esac in "
             "function return export local readonly declare unset set "
             "shift exit break continue source trap exec eval",
    types="sudo echo printf cd ls rm cp mv mkdir cat grep sed awk find "
          "test read dnf apt pacman pip python3 git chmod chown",
    calls=False)

JAVASCRIPT = _c_like(
    "break case catch class const continue debugger default delete do else "
    "export extends finally for function if import in instanceof let new "
    "of return super switch this throw try typeof var void while with "
    "yield async await static get set from as interface type enum "
    "implements private public protected readonly declare namespace",
    types="Array Object String Number Boolean Promise Map Set Date RegExp "
          "Error JSON Math console window document any string number "
          "boolean void never unknown",
    literals="true false null undefined NaN Infinity",
    strings=(_DQ, _SQ, _BT))

C = _c_like(
    "auto break case const continue default do else enum extern for goto "
    "if inline register restrict return sizeof static struct switch "
    "typedef union volatile while class namespace template typename public "
    "private protected virtual override new delete this using operator "
    "friend try catch throw constexpr nullptr noexcept explicit",
    types="int char short long float double void signed unsigned bool "
          "size_t ssize_t uint8_t uint16_t uint32_t uint64_t int8_t int16_t "
          "int32_t int64_t std string vector",
    literals="true false NULL nullptr",
    extra=[("meta", r"^[ \t]*#[ \t]*\w+[^\n]*")])

RUST = _c_like(
    "as async await break const continue crate dyn else enum extern fn for "
    "if impl in let loop match mod move mut pub ref return self Self static "
    "struct super trait type unsafe use where while",
    types="i8 i16 i32 i64 i128 isize u8 u16 u32 u64 u128 usize f32 f64 "
          "bool char str String Vec Option Result Box Some None Ok Err",
    literals="true false",
    extra=[("meta", r"#!?\[[^\]\n]*\]"), ("meta", _IDENT + "!")])

GO = _c_like(
    "break case chan const continue default defer else fallthrough for func "
    "go goto if import interface map package range return select struct "
    "switch type var",
    types="bool byte complex64 complex128 error float32 float64 int int8 "
          "int16 int32 int64 rune string uint uint8 uint16 uint32 uint64 "
          "uintptr any",
    literals="true false nil iota",
    strings=(_DQ, _BT, _SQ))

JAVA = _c_like(
    "abstract assert break case catch class const continue default do else "
    "enum extends final finally for goto if implements import instanceof "
    "interface native new package private protected public return static "
    "strictfp super switch synchronized this throw throws transient try "
    "volatile while var record val fun when object companion override "
    "is in out data sealed",
    types="boolean byte char double float int long short void String "
          "Integer Long Object List Map Unit Any",
    literals="true false null",
    extra=[("meta", r"@\w+")])

CSHARP = _c_like(
    "abstract as base break case catch checked class const continue default "
    "delegate do else enum event explicit extern finally fixed for foreach "
    "goto if implicit in interface internal is lock namespace new operator "
    "out override params private protected public readonly ref return "
    "sealed sizeof static struct switch this throw try typeof unchecked "
    "unsafe using virtual volatile while var async await",
    types="bool byte char decimal double float int long object sbyte short "
          "string uint ulong ushort void",
    literals="true false null")

JSON = Language(
    [("com", _C_COMMENT),
     ("key", _DQ + r"(?=\s*:)"),
     ("str", _DQ),
     ("num", r"-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b")],
    literals="true false null", calls=False)

YAML = Language(
    [("com", r"(?:(?<=\s)|^)#[^\n]*"),
     ("meta", r"^---$|^\.\.\.$"),
     ("key", r"(?<![^\s{,\[])\w[\w.\-/ ]*?(?=:(?:\s|$))"),
     ("str", _DQ), ("str", _SQ),
     ("var", r"[&*][\w-]+"),
     ("num", r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w.])")],
    literals="true false null yes no on off True False Null ~",
    calls=False)

INI = Language(
    [("com", r"(?:^[ \t]*[#;]|(?<=\s)#)[^\n]*"),
     ("meta", r"^[ \t]*\[[^\]\n]*\]"),
     ("key", r"^[ \t]*[\w.\-\"]+(?=[ \t]*=)"),
     ("str", r'"""[\s\S]*?"""'), ("str", _DQ), ("str", _SQ),
     ("num", r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w.])")],
    literals="true false", calls=False)

CSS = Language(
    [("com", r"/\*[\s\S]*?(?:\*/|$(?![\s\S]))"),
     ("str", _DQ), ("str", _SQ),
     ("meta", r"@[\w-]+"),
     ("key", r"[\w-]+(?=\s*:[^:{};]*[;}])"),
     ("num", r"#[0-9a-fA-F]{3,8}\b|-?\b\d+(?:\.\d+)?(?:%|[a-z]+)?")],
    literals="inherit initial unset none auto important", calls=True)

XML = Language(
    [("com", r"<!--[\s\S]*?(?:-->|$(?![\s\S]))"),
     ("meta", r"<!\w[^>]*>|<\?[\s\S]*?\?>"),
     ("tag", r"</?[\w:.-]+|/?>"),
     ("attr", r"(?<=\s)[\w:.-]+(?==)"),
     ("str", _DQ), ("str", _SQ),
     ("lit", r"&[#\w]+;")],
    calls=False)

SQL = Language(
    [("com", r"--[^\n]*|/\*[\s\S]*?(?:\*/|$(?![\s\S]))"),
     ("str", r"'(?:[^']|'')*'"), ("str", _DQ),
     ("num", r"\b\d+(?:\.\d+)?\b")],
    keywords="select from where and or not insert into values update set "
             "delete create table drop alter add column index view join "
             "inner left right outer full on as group by order having limit "
             "offset distinct union all exists in is like between case when "
             "then else end primary key foreign references default unique "
             "begin commit rollback transaction with returning",
    types="int integer bigint smallint text varchar char boolean date "
          "timestamp real float double numeric blob serial",
    literals="null true false", ignore_case=True)


class _Diff:
    """Line based: a diff is coloured by what each line is, not by tokens."""

    @staticmethod
    def kind(line):
        if line.startswith(("+++", "---", "diff ", "index ")):
            return "meta"
        if line.startswith("@@"):
            return "hunk"
        if line.startswith("+"):
            return "add"
        if line.startswith("-"):
            return "del"
        return None


DIFF = _Diff()

LANGUAGES = {
    "python": PYTHON, "py": PYTHON, "python3": PYTHON, "pyi": PYTHON,
    "sh": SHELL, "bash": SHELL, "shell": SHELL, "zsh": SHELL,
    "console": SHELL, "shellsession": SHELL, "fish": SHELL,
    "js": JAVASCRIPT, "javascript": JAVASCRIPT, "jsx": JAVASCRIPT,
    "mjs": JAVASCRIPT, "cjs": JAVASCRIPT, "ts": JAVASCRIPT,
    "typescript": JAVASCRIPT, "tsx": JAVASCRIPT,
    "json": JSON, "jsonc": JSON, "json5": JSON,
    "yaml": YAML, "yml": YAML,
    "toml": INI, "ini": INI, "conf": INI, "cfg": INI, "desktop": INI,
    "properties": INI, "systemd": INI,
    "c": C, "h": C, "cpp": C, "c++": C, "cc": C, "hpp": C, "cxx": C,
    "objc": C, "glsl": C,
    "rust": RUST, "rs": RUST,
    "go": GO, "golang": GO,
    "java": JAVA, "kotlin": JAVA, "kt": JAVA, "scala": JAVA,
    "cs": CSHARP, "csharp": CSHARP, "c#": CSHARP,
    "css": CSS, "scss": CSS, "less": CSS, "qss": CSS,
    "html": XML, "xml": XML, "svg": XML, "xhtml": XML, "vue": XML,
    "sql": SQL, "mysql": SQL, "postgresql": SQL, "sqlite": SQL,
    "diff": DIFF, "patch": DIFF,
}


def language(name):
    """The highlighter for a code block's info string, or None."""
    if not name:
        return None
    return LANGUAGES.get(name.strip().split()[0].lower())


def _span(kind, text, styles):
    text = html.escape(text, quote=False)
    if styles is not None:
        style = styles.get(kind)
        return '<span style="%s">%s</span>' % (style, text) if style else text
    return '<span class="tok-%s">%s</span>' % (kind, text)


def _diff(code, styles):
    out = []
    for line in code.split("\n"):
        kind = DIFF.kind(line)
        out.append(_span(kind, line, styles) if kind
                   else html.escape(line, quote=False))
    return "\n".join(out)


def highlight(code, lang, styles=None):
    """`code` as HTML with its tokens wrapped; escaped plain if the language
    is unknown."""
    grammar = language(lang)
    if grammar is None:
        return html.escape(code, quote=False)
    if grammar is DIFF:
        return _diff(code, styles)
    out = []
    pos = 0
    for match in grammar.regex.finditer(code):
        start, end = match.span()
        if start == end:
            continue
        if start > pos:
            out.append(html.escape(code[pos:start], quote=False))
        text = match.group(0)
        kind = grammar.kinds[match.lastindex - 1]
        if kind == "ident":
            word = text.lower() if grammar.ignore_case else text
            if word in grammar.keywords:
                kind = "kw"
            elif word in grammar.literals:
                kind = "lit"
            elif text in grammar.types:
                kind = "type"
            elif grammar.calls and code[end:end + 1] == "(":
                kind = "fn"
            else:
                kind = None
        elif kind == "str" and grammar is YAML and text.lower() in grammar.literals:
            kind = "lit"
        out.append(_span(kind, text, styles) if kind
                   else html.escape(text, quote=False))
        pos = end
    out.append(html.escape(code[pos:], quote=False))
    return "".join(out)

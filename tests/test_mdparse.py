"""The Markdown viewer's parser: CommonMark's blocks and inlines, GitHub's
additions, Obsidian's, and that nothing in a note can run script."""

import os
import tempfile
import unittest

from ksyssupervisor import mdpage, mdparse


def html(text, **kwargs):
    return mdparse.render(text, **kwargs).html


class BlockTest(unittest.TestCase):

    def test_headings_get_anchors_and_lines(self):
        out = html("# One\n\n## Two *x*\n\n## Two *x*")
        self.assertIn('<h1 id="one" data-line="0">One</h1>', out)
        self.assertIn('<h2 id="two-x" data-line="2">Two <em>x</em></h2>', out)
        self.assertIn('id="two-x-1"', out)

    def test_hash_without_space_is_not_a_heading(self):
        out = html("#tag at the start")
        self.assertNotIn("<h1", out)
        self.assertIn('class="tag"', out)

    def test_setext_heading(self):
        self.assertIn("<h1", html("Title\n====="))
        self.assertIn("<h2", html("Title\n-----"))

    def test_rule(self):
        self.assertIn("<hr", html("a\n\n***\n\nb"))

    def test_fenced_code_is_highlighted_and_escaped(self):
        out = html("```python\nif a < b: pass\n```")
        self.assertIn('<span class="code-lang">python</span>', out)
        self.assertIn('<span class="tok-kw">if</span>', out)
        self.assertIn("&lt;", out)

    def test_unclosed_fence_runs_to_the_end(self):
        out = html("```\ncode\nmore")
        self.assertIn("code\nmore", out)

    def test_indented_code(self):
        out = html("para\n\n    code here\n")
        self.assertIn("<pre><code>code here</code></pre>", out)

    def test_tight_and_loose_lists(self):
        tight = html("- a\n- b")
        self.assertIn("<li data-line=\"0\">a</li>", tight)
        loose = html("- a\n\n- b")
        self.assertIn("<p data-line=\"0\">a</p>", loose)

    def test_nested_and_ordered_lists(self):
        out = html("3. three\n4. four\n   - inner")
        self.assertIn('<ol start="3"', out)
        self.assertIn("<ul", out)
        self.assertLess(out.index("<ol"), out.index("<ul"))

    def test_different_bullet_starts_a_new_list(self):
        self.assertEqual(html("- a\n* b").count("<ul"), 2)

    def test_lazy_continuation(self):
        out = html("- item\ncontinued")
        self.assertIn("item<br>\ncontinued", out)
        self.assertEqual(out.count("<li"), 1)

    def test_task_items(self):
        out = html("- [ ] open\n- [x] done\n- [-] dropped")
        self.assertIn('class="contains-tasks"', out)
        self.assertIn('href="kss-task:0"', out)
        self.assertIn('class="task done" data-task="x"', out)
        self.assertIn('data-task="-"', out)

    def test_blockquote_and_lazy_line(self):
        out = html("> quoted\nlazy")
        self.assertIn("<blockquote", out)
        self.assertIn("quoted<br>\nlazy", out)

    def test_table_alignment_and_escaped_pipe(self):
        out = html("| a | b |\n|:--|--:|\n| 1 | x \\| y |")
        self.assertIn('<th align="left">a</th>', out)
        self.assertIn('<td align="right">x | y</td>', out)

    def test_table_needs_matching_delimiter(self):
        self.assertNotIn("<table", html("| a | b |\n|---|\n| 1 | 2 |"))

    def test_table_cell_keeps_wikilink_alias(self):
        out = html("| a |\n|---|\n| [[note\\|shown]] |")
        self.assertIn(">shown</a>", out)

    def test_math_block(self):
        doc = mdparse.render("$$\nx^2\n$$")
        self.assertTrue(doc.has_math)
        self.assertIn('<div class="math math-display" data-line="0">x^2</div>',
                      doc.html)

    def test_mermaid_block(self):
        doc = mdparse.render("```mermaid\ngraph TD; A-->B\n```")
        self.assertTrue(doc.has_mermaid)
        self.assertIn('<pre class="mermaid">graph TD; A--&gt;B</pre>', doc.html)

    def test_comment_block_is_hidden(self):
        out = html("a\n\n%%\nsecret\n%%\n\nb")
        self.assertNotIn("secret", out)
        self.assertIn(">b</p>", out)

    def test_html_element_spans_markdown_between(self):
        out = html("<details>\n<summary>S</summary>\n\n**x**\n\n</details>\n\nafter")
        self.assertLess(out.index("<strong>x</strong>"), out.index("</details>"))
        self.assertLess(out.index("</details>"), out.index("after"))

    def test_html_comment_is_hidden(self):
        self.assertNotIn("secret", html("<!-- secret -->\n\ntext"))

    def test_front_matter(self):
        out = html("---\ntitle: \"X\"\ntags: [a, b]\nlist:\n  - one\n  - two\n---\n# T")
        self.assertIn('<div class="properties"', out)
        self.assertIn("<th>title</th><td>X</td>", out)
        self.assertIn('href="kss-tag:a"', out)
        self.assertIn('<span class="pill">one</span>', out)
        self.assertIn('data-line="7"', out)

    def test_front_matter_needs_its_closing_line(self):
        out = html("---\ntitle: x")
        self.assertNotIn("properties", out)

    def test_block_id(self):
        self.assertIn('<p id="^abc-1"', html("Text ^abc-1"))

    def test_link_reference_definitions(self):
        out = html("[x][r] and [r]\n\n[r]: https://e.com \"T\"")
        self.assertEqual(out.count('href="https://e.com"'), 2)
        self.assertIn('title="T"', out)
        self.assertNotIn("[r]:", out)


class CalloutTest(unittest.TestCase):

    def test_callout_with_title(self):
        out = html("> [!warning] Mind this\n> body")
        self.assertIn('data-callout="warning"', out)
        self.assertIn('<span class="callout-title-inner">Mind this</span>', out)
        self.assertIn("body", out)

    def test_default_title_and_alias(self):
        out = html("> [!faq]\n> q")
        self.assertIn('data-callout="question"', out)
        self.assertIn(">Faq</span>", out)

    def test_unknown_type_looks_like_a_note(self):
        self.assertIn('data-callout="note"', html("> [!whatever] t"))

    def test_folding(self):
        closed = html("> [!tip]- Hidden\n> x")
        self.assertIn('<details class="callout" data-callout="tip" data-line', closed)
        self.assertNotIn(" open", closed)
        self.assertIn(" open", html("> [!tip]+ Shown\n> x"))

    def test_nested_callout(self):
        out = html("> [!note] outer\n> > [!bug] inner\n> > x")
        self.assertIn('data-callout="note"', out)
        self.assertIn('data-callout="bug"', out)

    def test_every_type_has_an_icon_file(self):
        for kind, (rgb, icon) in mdparse.CALLOUTS.items():
            path = os.path.join(mdpage.ASSETS_DIR, "icons", icon + ".svg")
            self.assertTrue(os.path.isfile(path), kind)


class InlineTest(unittest.TestCase):

    def inline(self, text, **kwargs):
        out = html(text, **kwargs)
        self.assertTrue(out.startswith("<p"), out)
        return out[out.index(">") + 1:-4]

    def test_emphasis(self):
        self.assertEqual(self.inline("*a* **b** ***c***"),
                         "<em>a</em> <strong>b</strong> <em><strong>c</strong></em>")

    def test_underscore_inside_words(self):
        self.assertEqual(self.inline("snake_case_name"), "snake_case_name")

    def test_unmatched_delimiters_stay(self):
        self.assertEqual(self.inline("2 * 3 = 6"), "2 * 3 = 6")
        self.assertEqual(self.inline("a == b"), "a == b")

    def test_strike_and_highlight(self):
        self.assertEqual(self.inline("~~x~~ ==y=="), "<del>x</del> <mark>y</mark>")

    def test_code_span(self):
        self.assertEqual(self.inline("``a ` b`` and `<x>`"),
                         "<code>a ` b</code> and <code>&lt;x&gt;</code>")

    def test_code_span_protects_markup(self):
        self.assertEqual(self.inline("`*not em*`"), "<code>*not em*</code>")

    def test_escapes(self):
        self.assertEqual(self.inline("\\*not\\* \\#tag"), "*not* #tag")

    def test_line_breaks(self):
        self.assertEqual(self.inline("a\nb"), "a<br>\nb")
        self.assertEqual(self.inline("a\nb", breaks=False), "a\nb")
        self.assertEqual(self.inline("a  \nb", breaks=False), "a<br>\nb")

    def test_links(self):
        self.assertEqual(self.inline("[t](http://x.com/a_b \"T\")"),
                         '<a href="http://x.com/a_b" title="T">t</a>')

    def test_link_with_spaces_in_target(self):
        self.assertIn('href="my%20note.md"', self.inline("[a](my note.md)"))

    def test_link_with_angle_target(self):
        self.assertIn('href="my%20note.md"', self.inline("[a](<my note.md>)"))

    def test_bare_url_and_autolink(self):
        out = self.inline("see https://e.com/x_(y). and <https://a.b>")
        self.assertIn('<a href="https://e.com/x_(y)">https://e.com/x_(y)</a>.', out)
        self.assertIn('<a href="https://a.b">', out)

    def test_www_link(self):
        self.assertIn('href="https://www.e.com"', self.inline("www.e.com"))

    def test_images_with_size(self):
        out = self.inline("![alt|120x80](pic.png)")
        self.assertIn('src="pic.png"', out)
        self.assertIn('alt="alt"', out)
        self.assertIn('width="120" height="80"', out)

    def test_tags(self):
        out = self.inline("#one #two/three a#not #123 (#ok)")
        self.assertIn('href="kss-tag:one"', out)
        self.assertIn('href="kss-tag:two/three"', out)
        self.assertNotIn("kss-tag:not", out)
        self.assertNotIn("kss-tag:123", out)
        self.assertIn("kss-tag:ok", out)

    def test_inline_math(self):
        self.assertIn('<span class="math math-inline">a+b</span>',
                      self.inline("is $a+b$ here"))

    def test_dollars_that_are_money(self):
        self.assertEqual(self.inline("costs $5 and $10"), "costs $5 and $10")

    def test_inline_comment(self):
        self.assertEqual(self.inline("a %%hidden%%b"), "a b")

    def test_entities_pass_through(self):
        self.assertEqual(self.inline("&copy; & &#169;"), "&copy; &amp; &#169;")

    def test_footnotes(self):
        out = html("A[^n] and B^[inline].\n\n[^n]: Note *text*.")
        self.assertIn('<a href="#fn-n">1</a>', out)
        self.assertIn('<a href="#fn-inline-1">2</a>', out)
        self.assertIn('<li id="fn-n" value="1"><p data-line="2">Note <em>text</em>.', out)
        self.assertIn("inline", out[out.index("footnotes"):])

    def test_undefined_footnote_is_text(self):
        self.assertIn("[^x]", html("A[^x]."))


class WikilinkTest(unittest.TestCase):

    def test_resolved_link(self):
        out = html("[[Note#My Head|shown]]",
                   resolve=lambda page: "file:///v/Note.md" if page == "Note" else None)
        self.assertIn('<a class="internal" href="file:///v/Note.md#my-head">shown</a>',
                      out)

    def test_unresolved_link(self):
        out = html("[[Nope]]", resolve=lambda page: None)
        self.assertIn('class="internal unresolved" href="kss-wikilink:Nope"', out)

    def test_heading_in_this_note(self):
        self.assertIn('href="#a-b"', html("[[#A B]]"))

    def test_image_embed(self):
        out = html("![[pic.png|300]]", resolve=lambda p: "file:///v/pic.png")
        self.assertIn('<img src="file:///v/pic.png" alt="pic.png" width="300"', out)

    def test_note_embed_and_section(self):
        def embed(target):
            return ("Other", "# Other\n\n## A\nshown $x$\n\n## B\nhidden", "file:///o.md")
        doc = mdparse.render("![[Other#A]]", embed=embed, resolve=lambda p: None)
        self.assertIn('class="embed"', doc.html)
        self.assertIn("shown", doc.html)
        self.assertNotIn("hidden", doc.html)
        self.assertTrue(doc.has_math)

    def test_embed_does_not_recurse_forever(self):
        def embed(target):
            return ("Self", "x ![[Self]]", "file:///s.md")
        out = html("![[Self]]", embed=embed)
        self.assertEqual(out.count('class="embed"'), 2)


class SafetyTest(unittest.TestCase):

    def test_script_is_removed(self):
        out = html("<script>alert(1)</script>\n\ntext <script>x</script>")
        self.assertNotIn("script", out.lower())
        self.assertNotIn("alert", out)

    def test_event_handlers_are_removed(self):
        out = html('<div onclick="x()" class="k">a</div>\n\n<img src=x onerror=alert(1)>')
        self.assertNotIn("onclick", out)
        self.assertNotIn("onerror", out)
        self.assertIn('class="k"', out)

    def test_javascript_urls(self):
        for text in ("[a](javascript:alert(1))", "<a href=\"javascript:x\">a</a>",
                     "[a](JaVaScRiPt:x)", "<a href=\"java\tscript:x\">a</a>",
                     "![a](data:text/html;base64,xx)"):
            out = html(text)
            self.assertNotIn("javascript", out.lower().replace("\t", ""), text)
            self.assertNotIn("data:text", out, text)

    def test_data_images_are_allowed(self):
        self.assertIn("data:image/png", html("![a](data:image/png;base64,AA==)"))

    def test_frames_and_forms_are_removed(self):
        out = html('<iframe src="x"></iframe><form action="x"><input></form>')
        for word in ("iframe", "form", "input"):
            self.assertNotIn(word, out)

    def test_text_is_escaped(self):
        self.assertIn("&lt;notatag", html("<notatag"))
        self.assertIn("a &lt; b &gt; c", html("a < b > c"))

    def test_attribute_values_are_escaped(self):
        out = html('[x](http://e.com/"onmouseover="y)')
        self.assertNotIn('"onmouseover', out)


HOSTILE = [
    "<script>X</script>", '<img src=x onerror="X">', "<img/src=x/onerror=X>",
    "<svg onload=X></svg>", "<svg><script>X</script></svg>",
    '<a href="javascript:X">a</a>', '<iframe srcdoc="<script>X</script>"></iframe>',
    "<details open ontoggle=X><summary>d</summary>x</details>",
    '<div style="color:red" onmouseover=X>h</div>', '<img src=x onerror=X a="',
    "<math><mtext><script>X</script></mtext></math>",
    '<object data="javascript:X"></object>', '<embed src="javascript:X">',
    '<meta http-equiv="refresh" content="0;url=javascript:X">',
    '<form><button formaction="javascript:X">b</button></form>',
    '<img src="x" onerror\t=\t"X">', "<IMG SRC=x OnErRoR=X>",
    "<img src=x on<b>error=X>", "<video><source onerror=X></video>",
    "<body onload=X>", "<input autofocus onfocus=X>", "<marquee onstart=X>m</marquee>",
    '<a href="java&#115;cript:X">e</a>', '<a href="&#x6A;avascript:X">e</a>',
    "[a](javascript:X)", "[a](JaVaScRiPt:X)", "![a](javascript:X)", "<javascript:X>",
    '<base href="http://e/">', '<link rel="stylesheet" href="http://e/c">',
    "<style>@import url(http://e/i);</style>", "<img src=x onerror=X\n>",
    "<scr<script>x</script>ipt>X</scr<script>x</script>ipt>",
    '<a href="kss-task:60">f</a> [f](kss-wikilink:..%2F..%2Fp)',
    '<div style="background:url(javascript:X)">c</div>',
    '<div style="background-image:url(http://e/t.png)">c</div>',
    '<div style="position:fixed;top:0;left:0;width:100%;height:100%">cover</div>',
    '<svg><a xlink:href="javascript:X"><text>s</text></a></svg>',
    "<svg><animate onbegin=X attributeName=x dur=1s></svg>",
    "text <img src=x onerror=X> and <img/src=x/onerror=X> end",
    '<img src="x"onerror="X">', '<p title="</p><img src=x onerror=X>">a</p>',
    "<!-- --!><img src=x onerror=X>-->", "<textarea></textarea><img src=x onerror=X>",
    '<video src="http://e/v.mp4" autoplay></video>', '<a href="x" ping="http://e/p">p</a>',
    '<img srcset="http://e/s.png 1x">', '<a href="smb://h/s">s</a> [s](ssh://h)',
    '<div id="content">clobber</div>', "<a href='vbscript:X'>v</a>",
    '<img src="data:text/html,<script>X</script>">', '<a href=" javascript:X">sp</a>',
]


class HostileNoteTest(unittest.TestCase):
    """Whatever a note contains, what reaches the page is made only of the
    allowed elements, attributes and link schemes."""

    def audit(self, out):
        from html.parser import HTMLParser
        problems = []
        own = {"data-line", "data-task", "data-callout", "loading", "open",
               "value", "start"}

        class Check(HTMLParser):
            def handle_starttag(self, tag, attrs):
                if tag not in mdparse.ALLOWED_TAGS and tag not in (
                        "section", "main"):
                    problems.append("element <%s>" % tag)
                for name, value in attrs:
                    value = value or ""
                    if name.startswith("on"):
                        problems.append("handler %s" % name)
                    if name in ("href", "src", "cite"):
                        scheme = value.strip().split(":", 1)[0].lower() \
                            if ":" in value.split("/")[0] else ""
                        allowed = mdparse.SAFE_SCHEMES + (
                            "kss-task", "kss-tag", "kss-wikilink", "data")
                        if scheme and scheme not in allowed:
                            problems.append("scheme %s" % scheme)
                        if scheme == "data" and not value.startswith("data:image/"):
                            problems.append("data url")
                    if name == "style" and ("url(" in value or "position" in value):
                        problems.append("style %s" % value)
                    if name == "id" and value == "content":
                        problems.append("reserved id")
                    if name in ("ping", "srcset", "srcdoc", "formaction", "action"):
                        problems.append("attribute %s" % name)
        Check().feed(out)
        return problems

    def test_nothing_hostile_reaches_the_page(self):
        for output in (None, mdpage.RichOutput(mdpage.theme())):
            for text in HOSTILE:
                out = html(text, output=output)
                self.assertEqual(self.audit(out), [], text)

    def test_all_at_once(self):
        out = html("\n\n".join(HOSTILE))
        self.assertEqual(self.audit(out), [])
        self.assertNotIn("kss-wikilink:..", out)
        self.assertEqual(out.count("kss-task"), 0)

    def test_ordinary_html_survives(self):
        out = html('H<sub>2</sub>O <kbd>Ctrl</kbd> <span style="color: #e45649">red'
                   '</span> <u>u</u>\n\n<details>\n<summary>S</summary>\n\nx\n\n'
                   '</details>\n\n<div style="border: 2px dashed #3daee9; padding: 8px;'
                   ' border-radius: 8px;">box</div>\n\n<img src="a b.png" width="40">')
        for piece in ("<sub>2</sub>", "<kbd>Ctrl</kbd>", 'style="color: #e45649"',
                      "<u>u</u>", "<details>", "<summary>S</summary>",
                      "border-radius: 8px;", 'width="40"'):
            self.assertIn(piece, out)

    def test_what_cannot_be_parsed_is_shown_as_text(self):
        out = html('<img src=x onerror=X a="')
        self.assertIn("&lt;img", out)

    def test_deep_nesting_does_not_overflow(self):
        self.assertIn("x", html(">" * 5000 + " x"))
        self.assertIn("x", html("\n".join(" " * i + "- x" for i in range(400))))
        self.assertTrue(html("[" * 300 + "x" + "](y)" * 300))

    def test_hard_cases_stay_quick(self):
        import time
        started = time.time()
        for text in ("[" * 20000, "$a " * 15000, "[[" * 10000, "_" * 9000 + "a",
                     "# a" + " " * 60000 + "b", "a" + " " * 60000 + "^x y",
                     "*a **b " * 8000, "<a " + "x=y " * 9000):
            html(text)
        self.assertLess(time.time() - started, 15)

    def test_embeds_are_limited(self):
        calls = []

        def embed(target):
            calls.append(target)
            return ("N", "text", "file:///n.md")
        html("![[n]]\n\n" * 500, embed=embed)
        self.assertLessEqual(len(calls), mdparse.MAX_EMBEDS)


class ExtractSectionTest(unittest.TestCase):

    def test_section_stops_at_same_level(self):
        text = "# A\n## B\nb\n### C\nc\n## D\nd"
        self.assertEqual(mdparse.extract_section(text, "B"), "## B\nb\n### C\nc")

    def test_block_reference(self):
        self.assertEqual(mdparse.extract_section("x\nline ^id1\ny", "^id1"), "line")


class VaultTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = self.tmp.name
        for path in (".obsidian/app.json", "Inbox/today.md", "Notes/Deep/Target.md",
                     "Notes/Target.md", "img/pic.png", ".trash/Gone.md"):
            full = os.path.join(root, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            open(full, "w").close()
        self.vault = mdparse.Vault(os.path.join(root, "Inbox", "today.md"))

    def test_root_is_the_obsidian_folder(self):
        self.assertEqual(self.vault.root, self.tmp.name)

    def test_found_by_name_anywhere(self):
        self.assertEqual(self.vault.find("pic.png"),
                         os.path.join(self.tmp.name, "img", "pic.png"))

    def test_shallowest_match_wins(self):
        self.assertEqual(self.vault.find("Target"),
                         os.path.join(self.tmp.name, "Notes", "Target.md"))

    def test_path_narrows_the_match(self):
        self.assertEqual(self.vault.find("Deep/Target"),
                         os.path.join(self.tmp.name, "Notes", "Deep", "Target.md"))

    def test_hidden_folders_are_skipped(self):
        self.assertIsNone(self.vault.find("Gone"))

    def test_case_does_not_matter(self):
        self.assertIsNotNone(self.vault.find("target"))

    def test_without_obsidian_the_folder_is_the_root(self):
        os.remove(os.path.join(self.tmp.name, ".obsidian", "app.json"))
        os.rmdir(os.path.join(self.tmp.name, ".obsidian"))
        vault = mdparse.Vault(os.path.join(self.tmp.name, "Inbox", "today.md"))
        self.assertEqual(vault.root, os.path.join(self.tmp.name, "Inbox"))
        self.assertIsNone(vault.find("Target"))


class RichOutputTest(unittest.TestCase):

    def setUp(self):
        self.theme = mdpage.theme()
        self.out = mdpage.RichOutput(self.theme)

    def test_callout_is_a_table_with_icon(self):
        out = html("> [!bug] B\n> x", output=self.out)
        self.assertIn('<img src="kss-icon:bug"', out)
        self.assertIn("<table", out)
        self.assertNotIn("<details", html("> [!bug]- B\n> x", output=self.out))

    def test_code_colours_are_written_in(self):
        out = html("```python\nreturn 1\n```", output=self.out)
        self.assertIn('style="color: %s;"' % self.theme["syntax"]["kw"], out)

    def test_task_box_glyphs(self):
        out = html("- [x] a\n- [ ] b", output=self.out)
        self.assertIn("☑", out)
        self.assertIn("☐", out)

    def test_page_styles_classes_qt_cannot(self):
        page = mdpage.rich_page(html("- [ ] a\n\n[[x]]", output=self.out), self.theme)
        self.assertIn('list-style-type: none', page)
        self.assertNotIn('class="internal unresolved"', page)


class PageTest(unittest.TestCase):

    def test_dark_theme_is_detected(self):
        self.assertTrue(mdpage.theme(base="#141618", text="#fcfcfc")["dark"])
        self.assertFalse(mdpage.theme()["dark"])

    def test_shell_forbids_inline_script(self):
        shell = mdpage.web_shell(mdpage.theme(), "abc123")
        self.assertIn("script-src &#x27;nonce-abc123&#x27;", shell)
        self.assertNotIn("unsafe-eval", shell)
        self.assertIn('<script nonce="abc123"', shell)

    def test_shell_points_at_the_assets(self):
        shell = mdpage.web_shell(mdpage.theme(), "n")
        self.assertIn(mdpage.file_url(mdpage.ASSETS_DIR) + "/kss.js", shell)
        for name in ("kss.js", "katex/katex.min.js", "katex/katex.min.css",
                     "mermaid/mermaid.min.js"):
            self.assertTrue(os.path.isfile(os.path.join(mdpage.ASSETS_DIR, name)),
                            name)


if __name__ == "__main__":
    unittest.main()

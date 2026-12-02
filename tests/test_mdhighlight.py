"""Code colouring in the Markdown viewer."""

import unittest

from ksyssupervisor.mdhighlight import highlight, language


class HighlightTest(unittest.TestCase):

    def test_unknown_language_is_only_escaped(self):
        self.assertEqual(highlight("<a> & b", "brainfuck"), "&lt;a&gt; &amp; b")
        self.assertEqual(highlight("x", ""), "x")

    def test_text_is_kept_whole(self):
        import html
        import re
        samples = {
            "python": 'def f(a="x"):\n    """doc"""\n    return a # c\n@dec\n',
            "bash": 'for f in *; do echo "$f" ${x}; done # c',
            "js": "const a = `t${x}`; // c\n/* b */ f(1.5e3)",
            "json": '{"a": [1, true, null], "b": "s"}',
            "yaml": "key: value\nlist:\n  - a: 1 # c\n",
            "toml": "[s]\nk = 'v' # c",
            "c": '#include <x>\nint main() { return 0; } /* c */',
            "rust": "fn main() { println!(\"x\"); } // c",
            "html": '<a href="x">t &amp; u</a><!-- c -->',
            "sql": "SELECT * FROM t WHERE a = 'x' -- c",
            "diff": "--- a\n+++ b\n@@ -1 +1 @@\n-old\n+new",
            "css": "a { color: #fff; margin: 0 2px; } /* c */",
            "go": "func main() { fmt.Println(`x`) }",
        }
        for lang, code in samples.items():
            out = highlight(code, lang)
            self.assertEqual(html.unescape(re.sub(r"<[^>]+>", "", out)), code, lang)

    def test_python(self):
        out = highlight("def f(): return None # x", "py")
        self.assertIn('<span class="tok-kw">def</span>', out)
        self.assertIn('<span class="tok-fn">f</span>', out)
        self.assertIn('<span class="tok-lit">None</span>', out)
        self.assertIn('<span class="tok-com"># x</span>', out)

    def test_strings_hide_keywords(self):
        self.assertEqual(highlight('"if else"', "python"),
                         '<span class="tok-str">"if else"</span>')

    def test_accented_names(self):
        self.assertIn('<span class="tok-fn">è_caldo</span>',
                      highlight("x.è_caldo()", "python"))

    def test_shell_hash_inside_a_word_is_not_a_comment(self):
        self.assertNotIn("tok-com", highlight("echo a#b", "bash"))

    def test_sql_ignores_case(self):
        self.assertIn('<span class="tok-kw">select</span>', highlight("select 1", "SQL"))

    def test_diff_lines(self):
        out = highlight("+a\n-b", "diff")
        self.assertIn('<span class="tok-add">+a</span>', out)
        self.assertIn('<span class="tok-del">-b</span>', out)

    def test_inline_styles(self):
        out = highlight("return", "python", {"kw": "color: red;"})
        self.assertEqual(out, '<span style="color: red;">return</span>')

    def test_aliases(self):
        for name in ("py", "sh", "ts", "yml", "c++", "rs", "golang", "kt"):
            self.assertIsNotNone(language(name), name)
        self.assertIsNotNone(language("python {.class}"))


if __name__ == "__main__":
    unittest.main()

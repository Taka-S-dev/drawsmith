import unittest

from helpers import TempDirCase

from drawsmith import render
from drawsmith.adapters.graphviz import GraphvizAdapter, _first_brace, _parse_stderr, _with_default_font, unknown_attributes


class ParseStderrTest(unittest.TestCase):
    def test_syntax_error(self):
        [(kind, d)] = _parse_stderr("Error: <stdin>: syntax error in line 3 near '}'\n", "図.dot")
        self.assertEqual(kind, "error")
        self.assertEqual(d.line, 3)
        self.assertEqual(d.message, "syntax error near '}'")

    def test_warning(self):
        [(kind, d)] = _parse_stderr("Warning: something odd\n", "図.dot")
        self.assertEqual(kind, "warning")
        self.assertIsNone(d.line)
        self.assertEqual(d.message, "something odd")


class FirstBraceTest(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(_first_brace("digraph G {"), 10)

    def test_skips_strings_and_comments(self):
        text = '// {\n/* { */\n# {\ndigraph "a{b" {'
        self.assertEqual(text[_first_brace(text):], "{")
        self.assertEqual(_first_brace(text), len(text) - 1)

    def test_none(self):
        self.assertIsNone(_first_brace("digraph"))

    def test_defaults_keep_line_numbers(self):
        text = "digraph {\n  a\n}\n"
        self.assertEqual(_with_default_font(text, "X").count("\n"), text.count("\n"))


@unittest.skipIf(GraphvizAdapter().missing(), "Graphviz がない")
class UnknownAttributesTest(unittest.TestCase):
    """dot ignores an attribute it does not know without a word: a typo did nothing."""

    def names(self, text):
        from pathlib import Path

        return [d.message for d in unknown_attributes(text, Path("図.dot"))]

    def test_a_typo_is_named_with_the_attribute_meant(self):
        [labl, rankdr] = self.names("""digraph {
  a [labl="x"];
  rankdr=LR;
}""")
        self.assertIn("「labl」", labl)
        self.assertIn("「label」のこと", labl)
        self.assertIn("「rankdir」のこと", rankdr)

    def test_strings_comments_and_html_labels_are_not_read(self):
        text = """digraph {
  // colr=red in a comment
  /* shpe=box */
  a [label="labl=x, foo=1", shape=box, fontsize=14];
  b [label=<<TABLE BORDER="0"><TR><TD ALIGN="LEFT">x</TD></TR></TABLE>>];
  a:e -> b:w [dir=both, arrowhead=vee, penwidth=2];
  rankdir=LR; nodesep=0.5;
}"""
        self.assertEqual(self.names(text), [])


class GraphvizRenderTest(TempDirCase):
    def test_svg_and_png(self):
        src = self.write("呼び出し.dot", 'digraph { "読み込み" -> "解析" }')
        result = render(src)
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(result.engine, "graphviz")
        self.assertTrue((self.dir / "呼び出し.svg").is_file())
        png = (self.dir / "呼び出し.png").read_bytes()
        self.assertTrue(png.startswith(b"\x89PNG"))

    def test_font_candidates_in_svg(self):
        src = self.write("図.dot", 'digraph { a [label="日本語"] }')
        render(src, formats=["svg"])
        svg = (self.dir / "図.svg").read_text(encoding="utf-8")
        self.assertIn("Yu Gothic,Meiryo", svg)

    def test_source_font_wins(self):
        src = self.write("図.dot", 'digraph { node [fontname="Courier"]; a }')
        render(src, formats=["svg"])
        svg = (self.dir / "図.svg").read_text(encoding="utf-8")
        self.assertIn('font-family="Courier', svg)

    def test_graph_label_gets_font(self):
        src = self.write("図.dot", 'digraph { label="全体"; a }')
        render(src, formats=["svg"])
        svg = (self.dir / "図.svg").read_text(encoding="utf-8")
        self.assertNotIn("Times", svg)

    def test_dotted_stem_kept(self):
        src = self.write("v1.2.gv", "digraph { a }")
        result = render(src, formats=["svg"])
        self.assertTrue(result.ok, result.errors)
        self.assertTrue((self.dir / "v1.2.svg").is_file())

    def test_syntax_error_line(self):
        src = self.write("図.dot", "digraph {\n  a -> b\n  b -> \n}\n")
        result = render(src)
        self.assertFalse(result.ok)
        self.assertEqual(result.errors[0].line, 4)
        self.assertEqual(result.errors[0].file, str(src))
        self.assertFalse((self.dir / "図.svg").exists())

    def test_unsafe_attributes_stopped(self):
        src = self.write("図.dot", 'digraph {\n  a\n  b [image="C:/x.png"]\n  c [shapefile = "x"]\n}\n')
        result = render(src)
        self.assertFalse(result.ok)
        self.assertEqual([d.line for d in result.errors], [3, 4])
        self.assertIn("image", result.errors[0].message)

    def test_attribute_name_inside_label_allowed(self):
        src = self.write("図.dot", 'digraph { a [label="image=ok"] }')
        result = render(src, formats=["svg"])
        self.assertTrue(result.ok, result.errors)


if __name__ == "__main__":
    unittest.main()

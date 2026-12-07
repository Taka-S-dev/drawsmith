import unittest

from helpers import TempDirCase

from drawsmith import render, render_many
from drawsmith.adapters.mermaid import MermaidAdapter, _browser_fonts

FLOW = "flowchart TD\n  A([開始]) --> B{入力は空？}\n  B -->|はい| C[エラー]\n  B -->|いいえ| D[処理]\n"
BAD = "sequenceDiagram\n  A->>B: こんにちは\n  B-->>\n"


class BrowserFontsTest(unittest.TestCase):
    def test_medium_face_first(self):
        self.assertEqual(_browser_fonts(("Yu Gothic", "Meiryo")), ["Yu Gothic Medium", "Yu Gothic", "Meiryo"])


@unittest.skipIf(MermaidAdapter().missing(), "mermaid-cli がない（drawsmith setup mermaid）")
class MermaidRenderTest(TempDirCase):
    def test_svg_and_png(self):
        src = self.write("流れ.mmd", FLOW)
        result = render(src)
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(result.engine, "mermaid")
        svg = (self.dir / "流れ.svg").read_text(encoding="utf-8")
        self.assertIn("入力は空", svg)
        self.assertTrue((self.dir / "流れ.png").read_bytes().startswith(b"\x89PNG"))

    def test_a_lines_label_hides_the_line_under_it(self):
        # Mermaid's own background for a line's label is half transparent: the line showed through the text.
        src = self.write("ラベル.mmd", "flowchart TD\n  A[受付] -->|いいえ| B[終了]\n")
        render(src, formats=["svg"])
        svg = (self.dir / "ラベル.svg").read_text(encoding="utf-8")
        self.assertRegex(svg, r"\.edgeLabel rect\s*\{\s*opacity:\s*1\s*!important")

    def test_a_wide_figure_is_not_squeezed_into_the_page(self):
        # Mermaid fits its SVG to the page width: an 800 px page drew a 2800 px wide
        # chain 784 px wide in the PNG, its text unreadable.
        import re
        import struct

        chain = "flowchart LR\n  " + " --> ".join(f"N{i}[状態その {i}]" for i in range(14)) + "\n"
        src = self.write("長い.mmd", chain)
        self.assertTrue(render(src).ok)
        svg = (self.dir / "長い.svg").read_text(encoding="utf-8")
        natural = float(re.search(r'viewBox="[\d.\-]+ [\d.\-]+ ([\d.]+)', svg).group(1))
        width = struct.unpack(">I", (self.dir / "長い.png").read_bytes()[16:20])[0]
        self.assertGreater(natural, 1600)
        self.assertGreaterEqual(width, natural * 0.98)

    def test_plain_svg_text(self):
        # Labels as SVG text, not HTML in <foreignObject>, so other tools keep them.
        src = self.write("流れ.mmd", FLOW)
        render(src, formats=["svg"])
        svg = (self.dir / "流れ.svg").read_text(encoding="utf-8")
        self.assertNotIn("foreignObject", svg)
        self.assertIn("Yu Gothic", svg)

    def test_syntax_error_line(self):
        src = self.write("やりとり.mmd", BAD)
        result = render(src)
        self.assertFalse(result.ok)
        self.assertEqual(result.errors[0].line, 3)
        self.assertIn("行が途中で終わっている", result.errors[0].message)
        self.assertNotIn("https://", result.errors[0].message)
        self.assertFalse((self.dir / "やりとり.svg").exists())

    def test_unknown_diagram(self):
        src = self.write("図.mmd", "nonsense\n  a\n")
        result = render(src)
        self.assertFalse(result.ok)
        self.assertIn("No diagram type", result.errors[0].message)

    def test_batch_keeps_order(self):
        good1 = self.write("一.mmd", FLOW)
        bad = self.write("二.mmd", BAD)
        good2 = self.write("三.mmd", "sequenceDiagram\n  A->>B: hi\n")
        results = render_many([good1, bad, good2], formats=["svg"])
        self.assertEqual([r.ok for r in results], [True, False, True])
        self.assertTrue((self.dir / "三.svg").is_file())


if __name__ == "__main__":
    unittest.main()

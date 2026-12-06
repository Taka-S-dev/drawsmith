"""What is handed over can be trusted: a success shows this source, every file
of a set comes from the same drawing, and a figure that reads badly says so.

Each test reproduces a case found in a review of the tool.
"""

import json
import os
import subprocess
import sys
import unittest
import zipfile
from unittest import mock

from helpers import SRC, TempDirCase

from drawsmith import render, render_many
from drawsmith.adapters.chart import ChartAdapter
from drawsmith.adapters.graphviz import GraphvizAdapter
from drawsmith.fit import DESTINATIONS, measure
from drawsmith.guard import malformed, problems
from drawsmith.shapes import ShapesError, build
from drawsmith.show import image_for

try:
    import pptx  # noqa: F401

    HAVE_PPTX = True
except ImportError:
    HAVE_PPTX = False


def box(text: str, **extra) -> str:
    return json.dumps({"items": [{"type": "rect", "x": 0, "y": 0, "text": text, **extra}]})


class MarkdownBatchTest(TempDirCase):
    def test_same_name_to_one_folder_is_refused_before_writing(self):
        (self.dir / "a").mkdir()
        (self.dir / "b").mkdir()
        first =self.write("a/report.md", "```shapes\n" + box("FIRST") + "\n```\n")
        second = self.write("b/report.md", "```shapes\n" + box("SECOND") + "\n```\n")
        shared = self.dir / "shared"
        a, b = render_many([first, second], formats=["svg"], out_dir=shared, use_cache=False)
        self.assertTrue(a.ok, a.errors)
        self.assertIn("FIRST", (shared / "report.figures" / "report-1.svg").read_text(encoding="utf-8"))
        self.assertIn("FIRST", (shared / "report.figures" / "report-1.shapes.json").read_text(encoding="utf-8"))
        self.assertFalse(b.ok)
        self.assertEqual(b.errors[0].code, "OUTPUT_COLLISION")

    def test_unreadable_markdown_does_not_stop_the_rest(self):
        bad = self.dir / "bad.md"
        bad.write_bytes(b"\xff\xfeBAD")
        good = self.write("good.shapes.json", box("Good"))
        results = render_many([bad, good], formats=["svg"])
        self.assertFalse(results[0].ok)
        self.assertIn("UTF-8", results[0].errors[0].message)
        self.assertTrue(results[1].ok, results[1].errors)

    def test_a_deck_is_linked_not_shown_as_a_picture(self):
        if not HAVE_PPTX:
            self.skipTest("python-pptx がない")
        doc = self.write("only.md", "```shapes\n" + box("Box") + "\n```\n")
        result = render(doc, formats=["pptx"])
        self.assertTrue(result.ok, result.errors)
        rendered = (self.dir / "only.rendered.md").read_text(encoding="utf-8")
        self.assertIn("[図 1（pptx）](only.figures/only-1.pptx)", rendered)
        self.assertNotIn("![図 1]", rendered)


class WholeSetsTest(TempDirCase):
    def test_failure_half_way_keeps_the_last_good_set(self):
        from drawsmith.snapshot import SnapshotError

        def fake_png(svg, png, *args, **kwargs):
            png.write_bytes(b"PNG OF " + svg.read_bytes()[-40:])

        src = self.write("図.shapes.json", box("OLD"))
        with mock.patch("drawsmith.adapters.shapes.svg_to_png", side_effect=fake_png):
            first = render(src, formats=["svg", "png"])
        self.assertTrue(first.ok, first.errors)
        old_png = (self.dir / "図.png").read_bytes()
        self.write("図.shapes.json", box("NEW"))
        with mock.patch("drawsmith.adapters.shapes.svg_to_png", side_effect=SnapshotError("ブラウザが動かない")):
            result = render(src, formats=["svg", "png"])
        self.assertFalse(result.ok)
        self.assertIn("OLD", (self.dir / "図.svg").read_text(encoding="utf-8"))  # not a new SVG beside an old PNG
        self.assertEqual((self.dir / "図.png").read_bytes(), old_png)
        self.assertIn("STALE_OUTPUT", [w.code for w in result.warnings])
        self.assertEqual([p.name for p in self.dir.iterdir() if p.name.startswith(".drawsmith-")], [])

    def test_a_broken_source_says_the_old_picture_is_not_it(self):
        src = self.write("図.shapes.json", box("OLD"))
        render(src, formats=["svg"])
        self.write("図.shapes.json", "{broken")
        result = render(src, formats=["svg"])
        self.assertFalse(result.ok)
        self.assertEqual([w.code for w in result.warnings], ["STALE_OUTPUT"])

    def test_control_character_makes_no_svg(self):
        src = self.write("図.shapes.json", box("A\u0000B"))
        result = render(src, formats=["svg"])
        self.assertFalse(result.ok)
        self.assertEqual(result.errors[0].code, "SVG_MALFORMED")
        self.assertFalse((self.dir / "図.svg").exists())


@unittest.skipIf(GraphvizAdapter().missing(), "Graphviz がない")
class CacheTest(TempDirCase):
    def test_png_only_is_not_drawn_again(self):
        src = self.write("図.dot", "digraph { a -> b }")
        render(src, formats=["png"])
        again = render(src, formats=["png"])
        self.assertTrue(again.cached)
        self.assertFalse((self.dir / "図.svg").exists())

    def test_an_edited_output_is_not_overwritten(self):
        # Someone changed the file after it was drawn: it is not taken as
        # unchanged, and not overwritten either, without --force.
        src = self.write("図.dot", 'digraph { a [label="ORIGINAL"] }')
        render(src, formats=["svg"])
        svg = self.dir / "図.svg"
        svg.write_text(svg.read_text(encoding="utf-8").replace("ORIGINAL", "CHANGED!"), encoding="utf-8")
        again = render(src, formats=["svg"])
        self.assertFalse(again.ok)
        self.assertEqual(again.errors[0].code, "OUTPUT_EDITED")
        self.assertIn("CHANGED!", svg.read_text(encoding="utf-8"))
        forced = render(src, formats=["svg"], force=True)
        self.assertTrue(forced.ok, forced.errors)
        self.assertIn("ORIGINAL", svg.read_text(encoding="utf-8"))

    def test_an_edited_png_is_not_taken_as_unchanged(self):
        src = self.write("図.dot", "digraph { a -> b }")
        render(src, formats=["svg", "png"])
        (self.dir / "図.png").write_bytes(b"\x89PNG\r\n\x1a\nnot the picture")
        again = render(src, formats=["svg", "png"])
        self.assertFalse(again.cached)
        self.assertEqual(again.errors[0].code, "OUTPUT_EDITED")


@unittest.skipIf(not HAVE_PPTX, "python-pptx がない")
class DeckTest(TempDirCase):
    def deck(self, name: str, width: float, height: float):
        from pptx import Presentation
        from pptx.util import Inches

        prs = Presentation()
        prs.slide_width, prs.slide_height = Inches(width), Inches(height)
        path = self.dir / name
        prs.save(str(path))
        return path

    def test_another_template_is_drawn_again(self):
        from pptx import Presentation

        src = self.write("図.shapes.json", box("Cache"))
        wide = self.deck("wide.pptx", 13.333, 7.5)
        portrait = self.deck("portrait.pptx", 7.5, 13.333)
        render(src, formats=["svg", "pptx"], theme=str(wide))
        again = render(src, formats=["svg", "pptx"], theme=str(portrait))
        self.assertFalse(again.cached)
        prs = Presentation(str(self.dir / "図.pptx"))
        self.assertLess(prs.slide_width, prs.slide_height)

    def test_fit_reports_the_deck_as_written(self):
        from pptx import Presentation

        src = self.write("図.shapes.json", box("Small box", style="primary"))
        result = render(src, formats=["svg", "pptx"], fit="slide", use_cache=False)
        deck = next(size for size in result.fit if size["file"] == "図.pptx")
        shape = Presentation(str(self.dir / "図.pptx")).slides[0].shapes[0].shapes[0]
        written = shape.text_frame.paragraphs[0].runs[0].font.size.pt
        self.assertAlmostEqual(deck["body_pt"], written, places=1)
        self.assertGreaterEqual(written, 12)  # a small figure is enlarged to read on a slide

    def test_mono_greys_in_the_deck(self):
        from pptx import Presentation
        from pptx.enum.dml import MSO_COLOR_TYPE

        src = self.write("図.shapes.json", box("Box", style="primary"))
        render(src, formats=["svg", "pptx"], theme="mono")
        shape = Presentation(str(self.dir / "図.pptx")).slides[0].shapes[0].shapes[0]
        self.assertEqual(shape.fill.fore_color.type, MSO_COLOR_TYPE.RGB)
        self.assertEqual(str(shape.fill.fore_color.rgb), "EDEDED")


class ReadabilityTest(TempDirCase):
    def test_two_free_texts_on_one_spot(self):
        drawing = build(
            json.dumps({"items": [{"type": "text", "x": 0, "y": 0, "text": "FIRST TEXT"}, {"type": "text", "x": 0, "y": 0, "text": "SECOND TEXT"}]}),
            "図",
        )
        self.assertIn("TEXT_OVERLAP", [w.code for w in drawing.warnings])

    @unittest.skipIf(ChartAdapter().missing(), "matplotlib がない")
    def test_crowded_category_names(self):
        data = {
            "type": "bar",
            "categories": [f"Department {i:02d} long category name" for i in range(1, 21)],
            "series": [{"name": "Sales", "values": list(range(1, 21))}],
        }
        result = render(self.write("混雑.chart.json", json.dumps(data)), formats=["svg"], fit="slide")
        self.assertTrue(result.ok, result.errors)
        self.assertIn("TEXT_OVERLAP", [w.code for w in result.warnings])

    def test_fit_follows_transforms(self):
        svg = b'<svg width="1000" height="500" viewBox="0 0 1000 500"><g transform="scale(0.1)"><text font-size="20">Small</text></g></svg>'
        self.assertFalse(measure(svg, DESTINATIONS["slide"]).ok)

    def test_misspelt_key_is_named(self):
        with self.assertRaises(ShapesError) as caught:
            build(box("Typo", font_szie=50), "図")
        [problem] = caught.exception.diagnostics
        self.assertEqual(problem.code, "UNKNOWN_KEY")
        self.assertIn("font_size", problem.message)


class GuardTest(unittest.TestCase):
    def test_references_inside_the_drawing_pass(self):
        for value in ('"url(#x)"', "'url(\"#x\")'", '"url( #x)"', '"url( \'#x\' )"'):
            self.assertEqual(problems(("<svg><rect fill=" + value + "/></svg>").encode()), [], value)

    def test_references_outside_still_refused(self):
        for value in ('"url(http://x/y.svg#a)"', "'url(\" http://x\")'", '"url(file:///c:/a)"'):
            self.assertTrue(problems(("<svg><rect fill=" + value + "/></svg>").encode()), value)

    def test_a_second_href_on_one_element(self):
        for svg in (
            b'<svg xmlns:xlink="http://www.w3.org/1999/xlink"><image href="#a" xlink:href="http://x/y.png"/></svg>',
            b'<svg xmlns:xlink="http://www.w3.org/1999/xlink"><use xlink:href="#a" href="file:///c:/a.svg"/></svg>',
            b'<svg><image href="#a" xlink:href="http://x/y.png">',  # malformed: still looked at
        ):
            self.assertIn("外の画像やファイルを読む参照", problems(svg), svg)

    def test_a_url_left_open(self):
        for svg in (
            b'<svg><rect fill="url(http://x/y.svg#a"/></svg>',
            b"<svg><style>rect { fill: url(http://x/y.svg#a }</style></svg>",
            b'<svg><rect style="fill:url(#ok) ; stroke:url(http://x"/></svg>',
        ):
            self.assertIn("外のものを読む url(...)", problems(svg), svg)

    def test_a_reference_decoded_twice(self):
        # The parser turns "&amp;#35;" into "&#35;", which a viewer reads as an
        # address; it must not be decoded once more into "#".
        for svg in (
            b'<svg><rect fill="url(&amp;#35;http://x/y)"/></svg>',
            b'<svg xmlns:xlink="http://www.w3.org/1999/xlink"><use xlink:href="&amp;#35;http://x/y.svg"/></svg>',
            b'<svg><rect fill="url(# http://x/y)"/></svg>',
        ):
            self.assertTrue(problems(svg), svg)

    def test_entities_refused(self):
        self.assertTrue(problems(b'<!DOCTYPE svg [<!ENTITY a "aaa">]><svg>&a;</svg>'))

    def test_malformed(self):
        self.assertIsNotNone(malformed(b"<svg><text>A\x00B</text></svg>"))
        self.assertIsNone(malformed(b"<svg><text>AB</text></svg>"))


class ShowTest(TempDirCase):
    def test_two_part_extension(self):
        src = self.write("native.shapes.json", box("Box"))
        render(src, formats=["svg"])
        self.assertEqual(image_for(src), self.dir / "native.svg")


@unittest.skipIf(ChartAdapter().missing(), "matplotlib がない")
class TimeLimitTest(TempDirCase):
    def test_chart_is_stopped_at_the_limit(self):
        src = self.write("時間.chart.json", json.dumps({"categories": ["A", "B"], "series": [{"values": [1, 2]}]}))
        result = render(src, formats=["svg"], timeout=0.01, use_cache=False)
        self.assertFalse(result.ok)
        self.assertIn("時間の上限", result.errors[0].message)


class StrictTest(TempDirCase):
    def test_warnings_fail_with_strict(self):
        src = self.write("図.shapes.json", json.dumps({"items": [{"type": "rect", "x": 0, "y": 0, "w": 20, "text": "長い長い文字"}]}))
        command = [sys.executable, "-m", "drawsmith", "render", str(src), "--format", "svg", "--json"]
        # The whole environment: without SystemDrive, Windows writes its font
        # cache into a folder literally named %SystemDrive% under the current one.
        env = dict(os.environ, PYTHONPATH=str(SRC))
        loose = subprocess.run(command, capture_output=True, env=env)
        strict = subprocess.run(command + ["--strict"], capture_output=True, env=env)
        self.assertEqual(loose.returncode, 0, loose.stderr)
        self.assertEqual(strict.returncode, 1)
        self.assertFalse(json.loads(strict.stdout)["ok"])


if __name__ == "__main__":
    unittest.main()

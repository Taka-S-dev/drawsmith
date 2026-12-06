"""The promises of a run, tested as properties rather than as single examples:

- inputs are never changed (sources, the deck used as a theme);
- every output has one owner, in one run and across runs;
- a figure's files change together, even when putting them in place fails;
- taken as unchanged, a figure reports what it reported when drawn;
- numbers mean the same in every format, and nothing is shown as zero that is not;
- what a format cannot show is said, never dropped.
"""

import hashlib
import json
import subprocess
import sys
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from helpers import SRC, TempDirCase

from drawsmith import render, render_many
from drawsmith.adapters.chart import ChartAdapter
from drawsmith.adapters.graphviz import GraphvizAdapter
from drawsmith.adapters.mpl import MatplotlibAdapter
from drawsmith.show import image_for

try:
    import pptx  # noqa: F401

    HAVE_PPTX = True
except ImportError:
    HAVE_PPTX = False
try:
    import openpyxl  # noqa: F401

    HAVE_OPENPYXL = True
except ImportError:
    HAVE_OPENPYXL = False


def box(text: str, **extra) -> str:
    return json.dumps({"items": [{"type": "rect", "x": 0, "y": 0, "text": text, **extra}]})


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fake_png(svg, png, *args, **kwargs):
    png.write_bytes(b"PNG OF " + svg.read_bytes()[-60:])


class InputsUnchangedTest(TempDirCase):
    """Whatever the mix, every input is byte for byte as it was."""

    def run_and_check(self, inputs: list[Path], **options) -> list:
        before = {p: digest(p) for p in inputs}
        results = render_many([p for p in inputs if not p.suffix == ".pptx" or p.name.endswith(".shapes.json")], **options)
        for path, value in before.items():
            self.assertEqual(digest(path), value, f"{path.name} が書き換えられた")
        return results

    @unittest.skipIf(not HAVE_PPTX, "python-pptx がない")
    def test_the_deck_used_as_theme(self):
        from pptx import Presentation

        deck = self.dir / "figure.pptx"
        prs = Presentation()
        for _ in range(2):
            prs.slides.add_slide(prs.slide_layouts[6])
        prs.save(str(deck))
        src = self.write("figure.shapes.json", box("A"))
        for force in (False, True):
            [result] = self.run_and_check([src, deck], formats=["pptx"], theme=str(deck), force=force)
            self.assertFalse(result.ok)
            self.assertEqual(result.errors[0].code, "INPUT_OVERWRITE")
        self.assertEqual(len(Presentation(str(deck)).slides), 2)

    def test_an_extracted_block_given_as_a_source(self):
        (self.dir / "report.figures").mkdir()
        edited = self.write("report.figures/report-1.shapes.json", box("EDITED BY HAND"))
        doc = self.write("report.md", "```shapes\n" + box("FROM THE DOCUMENT") + "\n```\n")
        before = digest(edited)
        results = render_many([edited, doc], formats=["svg"])
        self.assertEqual(digest(edited), before)
        self.assertEqual(results[1].errors[0].code, "INPUT_OVERWRITE")
        self.assertTrue(results[0].ok, results[0].errors)

    def test_an_edited_block_is_not_overwritten(self):
        doc = self.write("report.md", "```shapes\n" + box("ONE") + "\n```\n")
        render(doc, formats=["svg"])
        block = self.dir / "report.figures" / "report-1.shapes.json"
        block.write_text(box("EDITED BY HAND"), encoding="utf-8")
        self.write("report.md", "```shapes\n" + box("TWO") + "\n```\n")
        result = render(doc, formats=["svg"])
        self.assertEqual(result.errors[0].code, "OUTPUT_EDITED")
        self.assertIn("EDITED BY HAND", block.read_text(encoding="utf-8"))

    def test_a_file_the_tool_did_not_write(self):
        mine = self.write("図.svg", "<svg>the user's own</svg>")
        src = self.write("図.shapes.json", box("A"))
        result = render(src, formats=["svg"])
        self.assertEqual(result.errors[0].code, "OUTPUT_NOT_OURS")
        self.assertEqual(mine.read_text(encoding="utf-8"), "<svg>the user's own</svg>")


class OneOwnerTest(TempDirCase):
    @unittest.skipIf(MatplotlibAdapter().missing(), "matplotlib がない")
    def test_numbered_figures_and_another_source(self):
        script = self.write("batch.py", "import matplotlib.pyplot as plt\nplt.figure(); plt.plot([1, 2])\nplt.figure(); plt.plot([2, 1])\n")
        shapes = self.write("batch-1.shapes.json", box("SHAPES"))
        results = render_many([script, shapes], formats=["svg"], allow_scripts=True, isolated=False)
        self.assertTrue(results[0].ok, results[0].errors)
        self.assertEqual(results[1].errors[0].code, "OUTPUT_COLLISION")
        self.assertNotIn("SHAPES", (self.dir / "batch-1.svg").read_text(encoding="utf-8"))

    def test_another_source_of_the_same_name_in_a_later_run(self):
        (self.dir / "a").mkdir()
        (self.dir / "b").mkdir()
        out = self.dir / "out"
        first = self.write("a/図.shapes.json", box("FIRST"))
        second = self.write("b/図.shapes.json", box("SECOND"))
        self.assertTrue(render(first, formats=["svg"], out_dir=out).ok)
        later = render(second, formats=["svg"], out_dir=out, force=True)  # not even with --force
        self.assertEqual(later.errors[0].code, "OUTPUT_COLLISION")
        self.assertIn("FIRST", (out / "図.svg").read_text(encoding="utf-8"))

    def test_a_removed_source_frees_its_names(self):
        out = self.dir / "out"
        (self.dir / "a").mkdir()
        (self.dir / "b").mkdir()
        first = self.write("a/図.shapes.json", box("FIRST"))
        render(first, formats=["svg"], out_dir=out)
        first.unlink()
        second = self.write("b/図.shapes.json", box("SECOND"))
        self.assertTrue(render(second, formats=["svg"], out_dir=out).ok)

    def test_markdown_out_folder_and_blocked_path(self):
        (self.dir / "report.figures").write_text("a file where the folder goes", encoding="utf-8")
        doc = self.write("report.md", "```shapes\n" + box("A") + "\n```\n")
        good = self.write("good.shapes.json", box("Good"))
        results = render_many([doc, good], formats=["svg"])
        self.assertFalse(results[0].ok)
        self.assertTrue(results[1].ok, results[1].errors)


class WholeSetTest(TempDirCase):
    def test_failure_while_putting_in_place(self):
        from drawsmith import publish

        src = self.write("図.shapes.json", box("OLD"))
        with mock.patch("drawsmith.adapters.shapes.svg_to_png", side_effect=fake_png):
            self.assertTrue(render(src, formats=["svg", "png", "drawio"]).ok)
        before = {name: digest(self.dir / name) for name in ("図.svg", "図.png", "図.drawio")}
        self.write("図.shapes.json", box("NEW"))
        real = publish._move
        moves = []

        def flaky(source, target):
            moves.append(target)
            if len(moves) == 5:  # after the old set is moved aside, during the new set
                raise PermissionError("locked by another program")
            real(source, target)

        with mock.patch("drawsmith.adapters.shapes.svg_to_png", side_effect=fake_png), mock.patch.object(publish, "_move", flaky):
            result = render(src, formats=["svg", "png", "drawio"])
        self.assertFalse(result.ok)
        self.assertEqual(result.errors[0].code, "PUBLISH_FAILED")
        self.assertEqual({name: digest(self.dir / name) for name in before}, before)


@unittest.skipIf(GraphvizAdapter().missing(), "Graphviz がない")
class SameAnswerTest(TempDirCase):
    WIDE = "digraph { rankdir=LR; " + " -> ".join(f"n{i}" for i in range(14)) + " }"

    def comparable(self, result) -> dict:
        data = result.to_dict()
        data.pop("cached")
        return data

    def test_cached_and_fresh_agree(self):
        sources = [
            self.write("横長.dot", self.WIDE),
            self.write("重なり.shapes.json", json.dumps({"items": [{"type": "text", "x": 0, "y": 0, "text": "A"}, {"type": "text", "x": 0, "y": 0, "text": "B"}]})),
        ]
        for formats in (["png"], ["svg"], ["svg", "png"]):
            for fit in (None, "page", "slide"):
                with mock.patch("drawsmith.adapters.shapes.svg_to_png", side_effect=fake_png):
                    fresh = render_many(sources, formats=formats, fit=fit, use_cache=False, force=True)
                    cached = render_many(sources, formats=formats, fit=fit)
                for a, b in zip(fresh, cached):
                    self.assertTrue(b.cached, (formats, fit, b.errors))
                    self.assertEqual(self.comparable(a), self.comparable(b), (formats, fit))

    def test_strict_fails_every_time(self):
        src = self.write("横長.dot", self.WIDE)
        command = [sys.executable, "-m", "drawsmith", "render", str(src), "--format", "png", "--fit", "page", "--strict"]
        env = dict(__import__("os").environ, PYTHONPATH=str(SRC))
        codes = [subprocess.run(command, capture_output=True, env=env).returncode for _ in range(2)]
        self.assertEqual(codes, [1, 1])


@unittest.skipIf(ChartAdapter().missing(), "matplotlib がない")
class NumbersTest(TempDirCase):
    def chart(self, name: str, **data) -> Path:
        base = {"categories": ["A", "B"], "series": [{"values": [1, 2]}]}
        return self.write(f"{name}.chart.json", json.dumps({**base, **data}))

    def test_small_values_are_not_zero(self):
        src = self.chart("tiny", series=[{"values": [0.00012, 0.00024]}], labels=True)
        result = render(src, formats=["svg"])
        svg = (self.dir / "tiny.svg").read_text(encoding="utf-8")
        self.assertIn("0.00012", svg)
        self.assertNotIn(">0.000<", svg)
        self.assertNotIn("VALUES_SHOWN_AS_ZERO", [w.code for w in result.warnings])

    def test_values_needing_many_places_use_scientific_notation(self):
        src = self.chart("tinier", series=[{"values": [1.23456789e-9, 2.5e-9]}], labels=True)
        result = render(src, formats=["svg"])
        self.assertIn("e-09", (self.dir / "tinier.svg").read_text(encoding="utf-8"))
        self.assertIn("VALUES_ROUNDED", [n.code for n in result.notes])

    def test_asked_decimals_that_hide_a_value(self):
        src = self.chart("hidden", series=[{"values": [0.001, 2]}], number={"decimals": 1})
        self.assertIn("VALUES_SHOWN_AS_ZERO", [w.code for w in render(src, formats=["svg"]).warnings])

    def test_percent(self):
        src = self.chart("rate", series=[{"values": [0.125, 0.5]}], labels=True, number={"percent": True})
        self.assertIn("12.5%", (self.dir / "rate.svg").read_text(encoding="utf-8") if render(src, formats=["svg"]).ok else "")

    def test_log_axis_with_a_negative_top(self):
        src = self.chart("log", log=True, y_max=-1)
        self.assertFalse(render(src, formats=["svg"]).ok)

    def test_values_outside_the_range(self):
        src = self.chart("range", y_max=1.5)
        self.assertIn("DATA_OUTSIDE_RANGE", [w.code for w in render(src, formats=["svg"]).warnings])

    def test_no_values(self):
        src = self.chart("empty", series=[{"values": [None, None]}])
        result = render(src, formats=["svg"])
        self.assertEqual(result.errors[0].code, "EMPTY_DATA")

    def test_a_title_cut_off(self):
        src = self.chart("title", title="とても長いタイトル" * 6)
        self.assertIn("TEXT_CLIPPED", [w.code for w in render(src, formats=["svg"]).warnings])

    def test_a_title_too_long_to_lay_out_is_not_silent(self):
        src = self.chart("title2", title="とても長いタイトル" * 12)
        self.assertTrue(render(src, formats=["svg"]).warnings)

    def test_formatting_is_decided_once(self):
        from drawsmith.chart import _value_text, parse

        values = list(range(1, 4001))
        chart = parse(json.dumps({"categories": [str(v) for v in values], "series": [{"values": [v + 0.25 for v in values]}]}), "x")
        start = time.perf_counter()
        texts = [_value_text(chart, v + 0.25) for v in values]
        self.assertLess(time.perf_counter() - start, 0.5)
        self.assertEqual(texts[0], "1.25")


@unittest.skipIf(not HAVE_PPTX, "python-pptx がない")
class SameMeaningTest(TempDirCase):
    def deck_xml(self, path: Path, part: str) -> str:
        with zipfile.ZipFile(path) as z:
            name = next(n for n in z.namelist() if n.startswith(part) and n.endswith(".xml"))
            return z.read(name).decode("utf-8")

    def test_named_colours_reach_the_deck(self):
        src = self.write("色.shapes.json", box("A", fill="red", stroke="#0f0"))
        self.assertTrue(render(src, formats=["svg", "pptx"]).ok)
        xml = self.deck_xml(self.dir / "色.pptx", "ppt/slides/slide")
        self.assertIn('srgbClr val="FF0000"', xml)
        self.assertIn('srgbClr val="00FF00"', xml)

    @unittest.skipIf(ChartAdapter().missing(), "matplotlib がない")
    def test_colour_file_reaches_the_chart_deck(self):
        colours = self.write("色.json", json.dumps({"colors": {"accent1": "#00FF00"}}))
        src = self.write("グラフ.chart.json", json.dumps({"categories": ["A"], "series": [{"values": [1]}]}))
        self.assertTrue(render(src, formats=["svg", "pptx"], theme=str(colours)).ok)
        self.assertIn('srgbClr val="00FF00"', self.deck_xml(self.dir / "グラフ.pptx", "ppt/charts/chart"))

    @unittest.skipIf(ChartAdapter().missing() or not HAVE_OPENPYXL, "matplotlib か openpyxl がない")
    def test_scatter_labels_in_every_format(self):
        src = self.write("散布.chart.json", json.dumps({"type": "scatter", "labels": True, "series": [{"name": "m", "points": [[1, 2.5], [3, 4]]}]}))
        result = render(src, formats=["svg", "pptx", "xlsx"])
        self.assertTrue(result.ok, result.errors)
        self.assertIn("2.5", (self.dir / "散布.svg").read_text(encoding="utf-8"))
        self.assertIn('<c:showVal val="1"/>', self.deck_xml(self.dir / "散布.pptx", "ppt/charts/chart"))

    @unittest.skipIf(ChartAdapter().missing() or not HAVE_OPENPYXL, "matplotlib か openpyxl がない")
    def test_what_excel_shows_otherwise_is_said(self):
        src = self.write("印.chart.json", json.dumps({"categories": ["A", "B"], "series": [{"values": [1, 2]}], "marks": [{"at": "B", "label": "x"}]}))
        result = render(src, formats=["svg", "xlsx"])
        self.assertIn("SHOWN_OTHERWISE", [n.code for n in result.notes])
        self.assertEqual(result.warnings, [])


class CurrentPictureTest(TempDirCase):
    def test_show_picks_what_the_source_draws_now(self):
        src = self.write("図.shapes.json", box("OLD"))
        render(src, formats=["svg"])
        self.write("図.shapes.json", box("NEW"))
        with mock.patch("drawsmith.adapters.shapes.svg_to_png", side_effect=fake_png):
            render(src, formats=["png"])
        self.assertEqual(image_for(src), self.dir / "図.png")

    def test_nothing_current_shows_nothing(self):
        src = self.write("図.shapes.json", box("OLD"))
        render(src, formats=["svg"])
        self.write("図.shapes.json", box("NEW"))
        self.assertIsNone(image_for(src))

    def test_markdown_links_follow_the_copy(self):
        (self.dir / "docs").mkdir()
        doc = self.write("docs/guide.md", "[手順](other.md) ![絵](pic.png) [外](https://example.com) [節](#a)\n\n```shapes\n" + box("A") + "\n```\n")
        render(doc, formats=["svg"], out_dir=self.dir / "out")
        rendered = (self.dir / "out" / "guide.rendered.md").read_text(encoding="utf-8")
        self.assertIn("](../docs/other.md)", rendered)
        self.assertIn("](../docs/pic.png)", rendered)
        self.assertIn("](https://example.com)", rendered)
        self.assertIn("](#a)", rendered)


if __name__ == "__main__":
    unittest.main()

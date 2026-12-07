"""--png-scale: a PNG drawn N times its usual size, for a page that is read
zoomed in where an SVG cannot be pasted. Only the PNG grows; the SVG, the
measured text size and the drawings already made at the usual size stay."""

import json
import re
import struct
import unittest
from pathlib import Path

from helpers import TempDirCase

from drawsmith import render
from drawsmith.adapters.chart import ChartAdapter
from drawsmith.adapters.graphviz import GraphvizAdapter
from drawsmith.core import png_dpi
from drawsmith.environment import find_browser

DOT = "digraph { rankdir=LR; 受付 -> 確認 -> 発送; }"
CHART = json.dumps({"type": "bar", "categories": ["A", "B"], "series": [{"name": "売上", "values": [1, 2]}]}, ensure_ascii=False)
SHAPES = json.dumps({"items": [{"id": "a", "type": "rect", "x": 0, "y": 0, "text": "受付"}]}, ensure_ascii=False)


def png_size(path) -> tuple[int, int]:
    return struct.unpack(">II", Path(path).read_bytes()[16:24])


def _steady(svg: bytes) -> bytes:
    """An SVG without what matplotlib changes on every drawing: the time and its random ids."""
    return re.sub(rb"\b[mp][0-9a-f]{10}\b", b"", re.sub(rb"<dc:date>[^<]*</dc:date>", b"", svg))


def output(result, suffix: str) -> Path:
    return next(Path(p) for p in result.outputs if Path(p).suffix == suffix)


class ValueTest(TempDirCase):
    def test_out_of_range_is_refused(self):
        src = self.write("図.dot", DOT)
        for bad in (0.5, 5, True, "2"):
            with self.subTest(bad=bad):
                self.assertEqual(render(src, png_scale=bad).errors[0].code, "BAD_VALUE")

    def test_the_dpi_and_its_ceiling_grow_alike(self):
        self.assertEqual(png_dpi(8.0, 2), 2 * png_dpi(8.0))
        self.assertEqual(png_dpi(1.0, 2), 2 * png_dpi(1.0))  # a small figure, held at the ceiling, still doubles


class EngineTest(TempDirCase):
    def assert_doubles(self, name: str, text: str):
        src = self.write(name, text)
        usual = render(src, formats=["svg", "png"], out_dir=self.dir / "1")
        larger = render(src, formats=["svg", "png"], out_dir=self.dir / "2", png_scale=2)
        self.assertFalse(usual.errors or larger.errors, (usual.errors, larger.errors))
        (w1, h1), (w2, h2) = (png_size(output(r, ".png")) for r in (usual, larger))
        self.assertAlmostEqual(w2 / w1, 2, delta=0.02)
        self.assertAlmostEqual(h2 / h1, 2, delta=0.02)
        svg1, svg2 = (_steady(output(r, ".svg").read_bytes()) for r in (usual, larger))
        self.assertEqual(svg1, svg2)  # only the PNG grows

    @unittest.skipIf(GraphvizAdapter().missing(), "Graphviz がない")
    def test_graphviz(self):
        self.assert_doubles("図.dot", DOT)

    @unittest.skipIf(ChartAdapter().missing(), "matplotlib がない")
    def test_chart(self):
        self.assert_doubles("売上.chart.json", CHART)

    @unittest.skipIf(find_browser() is None, "Chrome・Edge がない")
    def test_shapes(self):
        self.assert_doubles("箱.shapes.json", SHAPES)


@unittest.skipIf(GraphvizAdapter().missing(), "Graphviz がない")
class CacheTest(TempDirCase):
    def test_another_scale_is_another_drawing(self):
        src = self.write("図.dot", DOT)
        self.assertFalse(render(src, formats=["svg", "png"]).cached)
        self.assertTrue(render(src, formats=["svg", "png"]).cached)
        self.assertFalse(render(src, formats=["svg", "png"], png_scale=2).cached)
        self.assertTrue(render(src, formats=["svg", "png"], png_scale=2).cached)

    def test_without_a_png_the_scale_changes_nothing(self):
        src = self.write("図.dot", DOT)
        self.assertFalse(render(src, formats=["svg"]).cached)
        self.assertTrue(render(src, formats=["svg"], png_scale=2).cached)

    def test_the_measured_text_size_does_not_change(self):
        src = self.write("図.dot", DOT)
        usual = render(src, formats=["svg", "png"], fit="slide")
        larger = render(src, formats=["svg", "png"], fit="slide", png_scale=3)
        self.assertEqual(usual.fit[0]["body_pt"], larger.fit[0]["body_pt"])


if __name__ == "__main__":
    unittest.main()

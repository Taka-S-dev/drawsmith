"""Alt text: every figure says what it shows in words, for a screen reader and for
Office's accessibility checker (which reports a picture or chart without it as an
error). Written as "alt", or described from the figure itself; it goes into the
SVG's <title>, the slide group's and the chart's alt text, and the Excel chart's."""

import json
import re
import unittest
import zipfile

from helpers import TempDirCase

from drawsmith import render
from drawsmith.adapters.chart import ChartAdapter
from drawsmith.chart import describe, parse
from drawsmith.shapes import ShapesError, build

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

FLOW = json.dumps({"pattern": "flow", "steps": [
    {"text": "受け付ける"}, {"id": "q", "text": "在庫がある？", "no": "e"}, {"text": "発送する"},
    {"id": "e", "text": "取り寄せる", "end": True}]}, ensure_ascii=False)
BOXES = json.dumps({"items": [
    {"id": "a", "type": "rect", "x": 0, "y": 0, "text": "画面"},
    {"id": "b", "type": "rect", "at": {"right_of": "a"}, "text": "API"},
    {"type": "arrow", "from": "a", "to": "b", "label": "注文を送る"}]}, ensure_ascii=False)
BAR = json.dumps({"type": "bar", "title": "地域別の売上", "categories": ["東京", "大阪", "名古屋"],
                  "series": [{"name": "2023 年度", "values": [1200, 860, 540]}, {"name": "2024 年度", "values": [1350, 910, 620]}],
                  "y_label": "売上（百万円）"}, ensure_ascii=False)


def title_of(svg: str) -> str:
    return re.search(r'<title id="drawsmith-alt">([^<]*)</title>', svg).group(1)


class ShapesAltTest(unittest.TestCase):
    def test_a_pattern_is_described_by_its_kind_and_steps_in_order(self):
        d = build(FLOW, "流れ.shapes.json")
        self.assertEqual(d.alt, "図（手順と分岐・繰り返し）：受け付ける、在庫がある？、発送する、取り寄せる")
        self.assertEqual(title_of(d.svg), d.alt)
        self.assertRegex(d.svg, r'<svg [^>]*role="img" aria-labelledby="drawsmith-alt"')
        self.assertRegex(d.svg, r'<svg [^>]*xml:lang="ja"')

    def test_line_labels_count_but_yes_and_no_do_not(self):
        d = build(BOXES, "構成.shapes.json")
        self.assertEqual(d.alt, "図：画面、API、注文を送る")
        self.assertNotIn("はい", build(FLOW, "流れ.shapes.json").alt)

    def test_written_alt_wins_and_must_be_words(self):
        data = json.loads(BOXES)
        data["alt"] = "画面から API へ注文を送る構成"
        self.assertEqual(build(json.dumps(data, ensure_ascii=False), "構成.shapes.json").alt, data["alt"])
        data["alt"] = " "
        with self.assertRaises(ShapesError):
            build(json.dumps(data, ensure_ascii=False), "構成.shapes.json")

    def test_a_pattern_takes_alt_too(self):
        data = json.loads(FLOW)
        data["alt"] = "在庫を見て、あれば発送する流れ"
        self.assertEqual(build(json.dumps(data, ensure_ascii=False), "流れ.shapes.json").alt, data["alt"])

    def test_a_long_figure_says_how_many_more(self):
        alt = build(json.dumps({"items": [{"id": f"b{i}", "type": "rect", "x": 0, "y": i * 80, "text": f"とても長い名前の箱その {i} です"} for i in range(30)]},
                               ensure_ascii=False), "多い.shapes.json").alt
        self.assertRegex(alt, r"、ほか \d+ 個$")
        self.assertLessEqual(len(alt), 280)

    def test_english_text_gets_no_japanese_language(self):
        d = build(json.dumps({"items": [{"type": "rect", "x": 0, "y": 0, "text": "Client"}]}), "c.shapes.json")
        self.assertNotIn("xml:lang", d.svg)


class ChartAltTest(unittest.TestCase):
    def test_a_bar_chart_names_each_series_high_and_low(self):
        self.assertEqual(
            describe(parse(BAR, "売上.chart.json")),
            "地域別の売上。棒グラフ：東京、大阪、名古屋の売上（百万円）。2023 年度は最大が東京の 1,200、最小が名古屋の 540。"
            "2024 年度は最大が東京の 1,350、最小が名古屋の 620",
        )

    def test_a_pie_gives_each_share(self):
        pie = json.dumps({"type": "pie", "categories": ["料金", "使い方", "不具合"], "series": [{"name": "件数", "values": [50, 30, 20]}]}, ensure_ascii=False)
        self.assertEqual(describe(parse(pie, "内訳.chart.json")), "円グラフ：料金 50%、使い方 30%、不具合 20%")

    def test_a_scatter_counts_its_points(self):
        scatter = json.dumps({"type": "scatter", "x_label": "広告費", "y_label": "売上",
                              "series": [{"name": "店舗", "points": [[1, 2], [2, 3], [3, 5]]}]}, ensure_ascii=False)
        self.assertEqual(describe(parse(scatter, "関係.chart.json")), "散布図：広告費と売上の関係、店舗の3 点")

    def test_written_alt_wins(self):
        data = json.loads(BAR)
        data["alt"] = "東京が 2 年とも最大"
        self.assertEqual(describe(parse(json.dumps(data, ensure_ascii=False), "売上.chart.json")), "東京が 2 年とも最大")


@unittest.skipIf(ChartAdapter().missing() or not HAVE_PPTX or not HAVE_OPENPYXL, "matplotlib・python-pptx・openpyxl のどれかがない")
class OfficeAltTest(TempDirCase):
    def test_every_output_of_a_chart_carries_it(self):
        from pptx import Presentation

        src = self.write("売上.chart.json", BAR)
        result = render(src, formats=["svg", "pptx", "xlsx"])
        self.assertFalse(result.errors, result.errors)
        alt = describe(parse(BAR, "売上.chart.json"))
        self.assertEqual(title_of((self.dir / "売上.svg").read_text(encoding="utf-8")), alt)
        frame = Presentation(str(self.dir / "売上.pptx")).slides[0].shapes[0]
        self.assertEqual(frame._element.nvGraphicFramePr.cNvPr.get("descr"), alt)
        with zipfile.ZipFile(self.dir / "売上.xlsx") as z:
            drawing = z.read("xl/drawings/drawing1.xml").decode("utf-8")
        self.assertIn(f'descr="{alt}"', drawing)
        openpyxl.load_workbook(self.dir / "売上.xlsx")  # still a workbook Excel's reader accepts

    def test_a_shapes_slide_group_carries_it(self):
        from pptx import Presentation

        src = self.write("流れ.shapes.json", FLOW)
        self.assertFalse(render(src, formats=["svg", "pptx"]).errors)
        group = Presentation(str(self.dir / "流れ.pptx")).slides[0].shapes[0]
        self.assertEqual(group._element.nvGrpSpPr.cNvPr.get("descr"), build(FLOW, "流れ.shapes.json").alt)


if __name__ == "__main__":
    unittest.main()

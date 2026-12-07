"""Charts from data: checks with lines, the picture, and editable PowerPoint and Excel charts."""

import io
import json
import re
import unittest
import zipfile

from helpers import TempDirCase

from drawsmith import render, render_many
from drawsmith.adapters.chart import ChartAdapter
from drawsmith.adapters.graphviz import GraphvizAdapter
from drawsmith.chart import ChartError, parse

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

SALES = {
    "type": "bar",
    "title": "地域別の売上",
    "categories": ["東京", "大阪", "名古屋"],
    "series": [
        {"name": "2023 年度", "values": [1200, 860, 540]},
        {"name": "2024 年度", "values": [1350, 910, 620]},
    ],
    "x_label": "地域",
    "y_label": "売上（百万円）",
}


def source(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def problems(text: str) -> list:
    with self_raises() as caught:
        parse(text, "図.chart.json")
    return caught.diagnostics


class self_raises:
    def __enter__(self):
        return self

    def __exit__(self, kind, value, tb):
        if kind is None:
            raise AssertionError("ChartError が出なかった")
        if not issubclass(kind, ChartError):
            return False
        self.diagnostics = value.diagnostics
        return True


class ParseTest(unittest.TestCase):
    def test_good(self):
        chart = parse(source(SALES), "図.chart.json")
        self.assertEqual(chart.kind, "bar")
        self.assertEqual(chart.categories, ["東京", "大阪", "名古屋"])
        self.assertEqual(chart.series[1].values, [1350.0, 910.0, 620.0])
        self.assertEqual(chart.warnings, [])

    def test_json_error_line(self):
        found = problems('{\n  "type": "bar",\n  "series": [\n}')
        self.assertEqual(found[0].line, 4)

    def test_values_count_points_at_the_series(self):
        data = dict(SALES, series=[SALES["series"][0], {"name": "2024 年度", "values": [1, 2]}])
        text = source(data)
        found = problems(text)
        self.assertIn("categories の 3 個と合わない", found[0].message)
        series_starts = [i + 1 for i, line in enumerate(text.splitlines()) if line == "    {"]
        self.assertEqual(found[0].line, series_starts[1])

    def test_unknown_kind_and_key(self):
        self.assertIn("type は", problems(source(dict(SALES, type="radar")))[0].message)
        found = problems(source(dict(SALES, colour="red")))
        self.assertIn("知らない項目「colour」", found[0].message)
        self.assertEqual(found[0].line, source(dict(SALES, colour="red")).splitlines().index('  "colour": "red"') + 1)

    def test_values_must_be_numbers(self):
        data = dict(SALES, series=[{"name": "a", "values": [1, "二", 3]}])
        self.assertIn("values は数を並べる", problems(source(data))[0].message)

    def test_missing_values_are_null(self):
        data = dict(SALES, type="line", series=[{"name": "a", "values": [1, None, 3]}])
        self.assertEqual(parse(source(data), "x").series[0].values, [1.0, None, 3.0])

    def test_pie_rules(self):
        pie = {"type": "pie", "categories": ["a", "b"], "series": [{"values": [1, 2]}, {"values": [3, 4]}]}
        self.assertIn("系列は 1 つ", problems(source(pie))[0].message)
        pie["series"] = [{"values": [1, -2]}]
        self.assertIn("0 以上", problems(source(pie))[0].message)

    def test_log_needs_positive_values(self):
        data = dict(SALES, log=True, series=[{"name": "a", "values": [0, 10, 100]}])
        self.assertIn("0 以下の値", problems(source(data))[0].message)

    def test_horizontal_only_for_bars(self):
        self.assertIn("棒グラフ", problems(source(dict(SALES, type="line", horizontal=True)))[0].message)

    def test_scatter_points(self):
        ok = {"type": "scatter", "series": [{"name": "m", "points": [[1, 2], [3, 4]]}]}
        self.assertEqual(parse(source(ok), "x").series[0].points, [(1.0, 2.0), (3.0, 4.0)])
        bad = {"type": "scatter", "series": [{"name": "m", "points": [[1, 2, 3]]}]}
        self.assertIn("[x, y]", problems(source(bad))[0].message)

    def test_axis_range_and_marks(self):
        data = dict(SALES, type="line", y_min=0, y_max=2000, marks=[{"at": "大阪", "label": "新店"}])
        chart = parse(source(data), "x")
        self.assertEqual((chart.y_min, chart.y_max), (0.0, 2000.0))
        self.assertEqual(chart.marks, [(1, "新店")])

    def test_axis_range_and_marks_mistakes(self):
        self.assertIn("y_max は y_min より大きく", problems(source(dict(SALES, y_min=5, y_max=5)))[0].message)
        self.assertIn("y_min は数", problems(source(dict(SALES, y_min="0")))[0].message)
        self.assertIn("categories にない", problems(source(dict(SALES, marks=[{"at": "札幌", "label": "x"}])))[0].message)
        self.assertIn("0 より大きく", problems(source(dict(SALES, log=True, y_min=0)))[0].message)
        pie = {"type": "pie", "categories": ["a"], "series": [{"values": [1]}], "marks": [{"at": "a", "label": "x"}]}
        self.assertIn("bar、line、stacked", problems(source(pie))[0].message)

    def test_warnings(self):
        pie = {"type": "pie", "categories": list("abcdefg"), "series": [{"values": [1] * 7}]}
        self.assertIn("円グラフの切れが 7 個", parse(source(pie), "x").warnings[0].message)
        many = dict(SALES, series=[{"name": str(i), "values": [1, 2, 3]} for i in range(7)])
        self.assertIn("系列が 7 個", parse(source(many), "x").warnings[0].message)
        spread = dict(SALES, series=[{"name": "a", "values": [1, 50, 5000]}])
        self.assertIn('"log": true', parse(source(spread), "x").warnings[0].message)
        self.assertEqual(parse(source(dict(spread, log=True)), "x").warnings, [])


@unittest.skipIf(ChartAdapter().missing(), "matplotlib がない")
class PictureTest(TempDirCase):
    def test_svg_and_png(self):
        src = self.write("売上.chart.json", source(dict(SALES, labels=True)))
        result = render(src)
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(result.engine, "chart")
        svg = (self.dir / "売上.svg").read_text(encoding="utf-8")
        self.assertIn("地域別の売上", svg)  # text stays text
        self.assertIn("1,350", svg)  # data labels with separators
        self.assertTrue((self.dir / "売上.png").read_bytes().startswith(b"\x89PNG"))

    def test_every_kind_draws(self):
        sources = {
            "line": dict(SALES, type="line"),
            "stacked": dict(SALES, type="stacked", horizontal=True),
            "pie": {"type": "pie", "categories": ["a", "b"], "series": [{"values": [1, 2]}], "labels": True},
            "scatter": {"type": "scatter", "series": [{"name": "m", "points": [[1, 2], [3, 4]]}], "log": True},
        }
        files = [self.write(f"{name}.chart.json", source(data)) for name, data in sources.items()]
        for result in render_many(files, formats=["svg"]):
            self.assertTrue(result.ok, result.errors)
            self.assertEqual(result.warnings, [])

    def test_unchanged_is_not_drawn_again(self):
        src = self.write("売上.chart.json", source(SALES))
        render(src, formats=["svg"])
        self.assertTrue(render(src, formats=["svg"]).cached)

    def test_fits_a_slide_and_a_page(self):
        src = self.write("売上.chart.json", source(SALES))
        for destination in ("slide", "page"):
            result = render(src, formats=["svg"], fit=destination)
            self.assertTrue(result.fit[0]["ok"], result.fit)

    def test_mark_label_avoids_the_values(self):
        # The 8 月 peak and its label sit just right of the 7 月 mark, at the top.
        data = {
            "type": "line", "labels": True, "y_min": 0,
            "categories": [f"{m} 月" for m in range(1, 13)],
            "series": [{"name": "件数", "values": [320, 305, 410, 390, 360, 340, 520, 610, 480, 430, 400, 380]}],
            "marks": [{"at": "7 月", "label": "新料金プラン開始"}],
        }
        result = render(self.write("推移.chart.json", source(data)), formats=["svg"])
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(result.warnings, [])
        self.assertIn("新料金プラン開始", (self.dir / "推移.svg").read_text(encoding="utf-8"))

    def test_chart_block_in_markdown(self):
        doc = self.write("報告.md", "# 売上\n\n```chart\n" + source(SALES) + "\n```\n")
        result = render(doc, formats=["svg"])
        self.assertTrue(result.ok, result.errors)
        self.assertTrue((self.dir / "報告.figures" / "報告-1.svg").is_file())

    def test_error_has_the_line(self):
        src = self.write("壊れ.chart.json", '{\n  "type": "bar",\n  "categories": ["a"],\n  "series": [{"name": "x", "values": [1, 2]}]\n}')
        result = render(src)
        self.assertFalse(result.ok)
        self.assertEqual(result.errors[0].line, 4)
        self.assertEqual(result.outputs, [])


def chart_xml(path, folder: str) -> str:
    with zipfile.ZipFile(path) as z:
        name = next(n for n in z.namelist() if re.match(rf"{folder}/charts/chart\d+\.xml$", n))
        # python-pptx writes "c:" prefixes, openpyxl a default namespace: compare without them.
        return z.read(name).decode("utf-8").replace("<c:", "<").replace("</c:", "</")


@unittest.skipIf(ChartAdapter().missing() or not HAVE_PPTX, "matplotlib か python-pptx がない")
class PowerPointChartTest(TempDirCase):
    def native(self, path):
        from pptx import Presentation

        shape = Presentation(str(path)).slides[0].shapes[0]
        self.assertTrue(shape.has_chart)
        return shape

    def test_a_real_chart_with_the_data(self):
        src = self.write("売上.chart.json", source(SALES))
        result = render(src, formats=["svg", "png", "pptx"])
        self.assertTrue(result.ok, result.errors)
        shape = self.native(self.dir / "売上.pptx")
        self.assertEqual(shape.name, "グラフ: 売上")
        chart = shape.chart
        self.assertEqual(chart.chart_title.text_frame.text, "地域別の売上")
        self.assertEqual(list(chart.plots[0].categories), ["東京", "大阪", "名古屋"])
        self.assertEqual([s.name for s in chart.series], ["2023 年度", "2024 年度"])
        self.assertEqual(list(chart.series[1].values), [1350.0, 910.0, 620.0])
        xml = chart_xml(self.dir / "売上.pptx", "ppt")
        # Theme colours only: pasted into a deck, the chart takes its colours.
        self.assertNotIn("srgbClr", xml)
        self.assertIn('<a:schemeClr val="bg1">', xml)  # the light gridlines

    def test_text_that_looks_like_a_formula_stays_text(self):
        # The workbook inside the chart is what Excel opens to edit the data:
        # a category named "=1+1" must not become a calculation there, nor a
        # URL a link. The chart shows the same text either way.
        data = dict(SALES, categories=["=1+1", "@SUM(A1)", "http://example.com/x"],
                    series=[{"name": "=HYPERLINK(\"http://example.com\")", "values": [1, 2, 3]}])
        src = self.write("式.chart.json", source(data))
        result = render(src, formats=["pptx"])
        self.assertTrue(result.ok, result.errors)
        chart = self.native(self.dir / "式.pptx").chart
        self.assertEqual(list(chart.plots[0].categories), ["=1+1", "@SUM(A1)", "http://example.com/x"])
        with zipfile.ZipFile(self.dir / "式.pptx") as z:
            embedded = next(n for n in z.namelist() if n.endswith(".xlsx"))
            with zipfile.ZipFile(io.BytesIO(z.read(embedded))) as book:
                sheet = book.read("xl/worksheets/sheet1.xml").decode("utf-8")
                self.assertNotIn("<f>", sheet)
                self.assertFalse([n for n in book.namelist() if "hyperlink" in n.lower() or n.endswith(".rels") and "sheet1" in n])

    def test_horizontal_reads_from_the_top(self):
        src = self.write("費用.chart.json", source(dict(SALES, type="stacked", horizontal=True)))
        render(src, formats=["pptx"])
        xml = chart_xml(self.dir / "費用.pptx", "ppt")
        self.assertIn('<orientation val="maxMin"/>', xml)
        value_axis = re.search(r"<valAx>.*?</valAx>", xml, re.S).group(0)
        self.assertIn('<crosses val="max"/>', value_axis)

    def test_log_axis(self):
        src = self.write("時間.chart.json", source(dict(SALES, type="line", log=True)))
        render(src, formats=["pptx"])
        self.assertRegex(chart_xml(self.dir / "時間.pptx", "ppt"), r'<scaling><logBase val="10"/>')

    def test_axis_range_and_mark(self):
        data = dict(SALES, type="line", labels=True, y_min=0, marks=[{"at": "大阪", "label": "新店"}])
        render(self.write("売上.chart.json", source(data)), formats=["pptx"])
        chart = self.native(self.dir / "売上.pptx").chart
        self.assertEqual(chart.value_axis.minimum_scale, 0.0)
        series = chart.plots[0].series[0]
        self.assertEqual(series.points[1].data_label.text_frame.text, "新店（860）")
        self.assertTrue(series.data_labels.show_value)  # the other points keep their values

    def test_mono_names_grey_colours(self):
        src = self.write("売上.chart.json", source(SALES))
        render(src, formats=["pptx"], theme="mono")
        self.assertIn('srgbClr val="404040"', chart_xml(self.dir / "売上.pptx", "ppt"))

    def test_deck_as_template(self):
        from test_theme_pptx import NAVY, make_deck

        deck = make_deck(self.dir / "資料.pptx")
        src = self.write("売上.chart.json", source(SALES))
        result = render(src, formats=["pptx"], theme=str(deck))
        self.assertTrue(result.ok, result.errors)
        with zipfile.ZipFile(self.dir / "売上.pptx") as z:
            theme = next(z.read(n).decode() for n in z.namelist() if re.match(r"ppt/theme/theme\d+\.xml$", n))
        self.assertIn(NAVY, theme)

    def test_mixed_with_another_engine(self):
        if GraphvizAdapter().missing():
            self.skipTest("Graphviz がない")
        chart = self.write("売上.chart.json", source(SALES))
        dot = self.write("流れ.dot", "digraph { a -> b }")
        results = render_many([chart, dot], formats=["svg", "pptx", "xlsx"])
        self.assertTrue(all(r.ok for r in results), [r.errors for r in results])
        self.assertTrue((self.dir / "売上.pptx").is_file())
        self.assertTrue((self.dir / "流れ.svg").is_file())
        self.assertIn("xlsx を出せない", results[1].notes[0].message)  # pptx: a slide holding its picture
        self.assertTrue((self.dir / "流れ.pptx").is_file())


@unittest.skipIf(ChartAdapter().missing() or not HAVE_OPENPYXL, "matplotlib か openpyxl がない")
class ExcelChartTest(TempDirCase):
    def test_data_on_a_sheet_and_a_chart_that_reads_it(self):
        from openpyxl import load_workbook

        src = self.write("売上.chart.json", source(dict(SALES, labels=True)))
        result = render(src, formats=["xlsx"])
        self.assertTrue(result.ok, result.errors)
        sheet = load_workbook(self.dir / "売上.xlsx")["データ"]
        self.assertEqual([c.value for c in sheet[1]], ["地域", "2023 年度", "2024 年度"])
        self.assertEqual([c.value for c in sheet[2]], ["東京", 1200, 1350])
        self.assertEqual(sheet["B2"].number_format, "#,##0")
        xml = chart_xml(self.dir / "売上.xlsx", "xl")
        self.assertIn("<f>'データ'!$B$2:$B$4</f>", xml)  # changing a cell changes the chart

    def test_nothing_drawn_over_and_labels_show_only_the_value(self):
        src = self.write("売上.chart.json", source(dict(SALES, labels=True)))
        render(src, formats=["xlsx"])
        xml = chart_xml(self.dir / "売上.xlsx", "xl")
        self.assertNotIn('<overlay val="1"/>', xml)
        self.assertEqual(xml.count('<overlay val="0"/>'), 4)  # title, two axis titles, legend
        for flag in ("showSerName", "showCatName", "showLegendKey"):
            self.assertIn(f'<{flag} val="0"/>', xml)
        self.assertIn('<delete val="0"/>', xml)  # axes shown

    def test_horizontal_and_log(self):
        src = self.write("費用.chart.json", source(dict(SALES, horizontal=True, log=True)))
        render(src, formats=["xlsx"])
        xml = chart_xml(self.dir / "費用.xlsx", "xl")
        self.assertIn('<orientation val="maxMin"/>', xml)
        self.assertIn('<crosses val="max"/>', xml)
        self.assertIn('<logBase val="10"/>', xml)

    def test_axis_range_and_marks_column(self):
        from openpyxl import load_workbook

        data = dict(SALES, y_min=0, y_max=2000, marks=[{"at": "大阪", "label": "新店"}])
        render(self.write("売上.chart.json", source(data)), formats=["xlsx"])
        sheet = load_workbook(self.dir / "売上.xlsx")["データ"]
        self.assertEqual(sheet["D1"].value, "印")
        self.assertEqual(sheet["D3"].value, "新店")
        xml = chart_xml(self.dir / "売上.xlsx", "xl")
        self.assertIn('<max val="2000"/>', xml)
        self.assertIn('<min val="0"/>', xml)

    def test_decimals_get_no_trailing_point(self):
        from openpyxl import load_workbook

        data = dict(SALES, series=[{"name": "a", "values": [1.5, 1200, 3]}])
        render(self.write("小数.chart.json", source(data)), formats=["xlsx"])
        sheet = load_workbook(self.dir / "小数.xlsx")["データ"]
        # One decimal place for every value: 1.5, 1,200.0, 3.0 (never 1,200. or a rounded 2).
        self.assertEqual(sheet["B2"].number_format, "#,##0.0")

    def test_scatter_columns(self):
        from openpyxl import load_workbook

        data = {"type": "scatter", "x_label": "行数", "series": [{"name": "不具合", "points": [[120, 1], [450, 3]]}]}
        render(self.write("相関.chart.json", source(data)), formats=["xlsx"])
        sheet = load_workbook(self.dir / "相関.xlsx")["データ"]
        self.assertEqual([c.value for c in sheet[1]], ["行数", "不具合"])
        self.assertEqual([c.value for c in sheet[3]], [450, 3])
        self.assertIn('<varyColors val="0"/>', chart_xml(self.dir / "相関.xlsx", "xl"))


if __name__ == "__main__":
    unittest.main()

"""Chart options for showing one point clearly: highlight some series (the
others grey), a colour on a series, value labels on chosen series only (and
none on a stacked piece too thin to hold one), and where the legend goes. The
picture, PowerPoint and Excel show the same choices."""

import json
import re
import unittest
import zipfile

from helpers import TempDirCase

from drawsmith import render
from drawsmith.adapters.chart import ChartAdapter
from drawsmith.chart import ChartError, parse

try:
    import pptx  # noqa: F401
    import openpyxl  # noqa: F401

    HAVE_OFFICE = True
except ImportError:
    HAVE_OFFICE = False

CATEGORIES = ["1月", "2月", "3月", "4月"]
THREE = [
    {"name": "東京", "values": [10, 12, 15, 14]},
    {"name": "大阪", "values": [8, 9, 9, 10]},
    {"name": "名古屋", "values": [5, 6, 7, 6]},
]


def chart_xml(path, folder):
    with zipfile.ZipFile(path) as z:
        name = next(n for n in z.namelist() if n.startswith(folder) and n.endswith(".xml") and "/charts/chart" in "/" + n)
        return z.read(name).decode("utf-8")


class ParseTest(unittest.TestCase):
    def source(self, **extra):
        return json.dumps({"type": "line", "categories": CATEGORIES, "series": THREE, **extra}, ensure_ascii=False)

    def test_names_must_be_series(self):
        with self.assertRaises(ChartError) as caught:
            parse(self.source(highlight=["京都"]), "x.chart.json")
        [error] = caught.exception.diagnostics
        self.assertEqual(error.code, "BAD_VALUE")
        self.assertIn("「東京」", error.message)  # the names there are, to choose from

    def test_labels_take_true_or_names(self):
        chart = parse(self.source(labels=["大阪"]), "x.chart.json")
        self.assertEqual(chart.labeled, {1})
        self.assertTrue(chart.labels)
        self.assertEqual(parse(self.source(labels=True), "x.chart.json").labeled, {0, 1, 2})
        with self.assertRaises(ChartError):
            parse(self.source(labels="東京"), "x.chart.json")

    def test_legend_and_colour_are_checked(self):
        with self.assertRaises(ChartError) as caught:
            parse(self.source(legend="left"), "x.chart.json")
        self.assertEqual(caught.exception.diagnostics[0].code, "BAD_VALUE")
        series = [dict(THREE[0], color="not a colour"), *THREE[1:]]
        with self.assertRaises(ChartError) as caught:
            parse(json.dumps({"type": "bar", "categories": CATEGORIES, "series": series}), "x.chart.json")
        self.assertEqual(caught.exception.diagnostics[0].code, "BAD_VALUE")

    def test_a_pie_has_no_highlight_or_legend(self):
        pie = {"type": "pie", "categories": ["A", "B"], "series": [{"name": "s", "values": [1, 2]}]}
        for extra in ({"highlight": ["s"]}, {"legend": "top"}, {"labels": ["s"]}):
            with self.subTest(extra), self.assertRaises(ChartError):
                parse(json.dumps({**pie, **extra}), "x.chart.json")

    def test_thin_stacked_pieces_lose_their_labels_only(self):
        data = {
            "type": "stacked", "categories": CATEGORIES, "labels": True,
            "series": [{"name": "大", "values": [50, 52, 55, 60]}, {"name": "小", "values": [1, 30, 1, 2]}],
        }
        chart = parse(json.dumps(data, ensure_ascii=False), "x.chart.json")
        self.assertEqual(chart.skipped, {(1, 0), (1, 2), (1, 3)})
        self.assertEqual([n.code for n in chart.notes], ["LABELS_SKIPPED"])
        self.assertTrue(chart.shows_label(1, 1))


@unittest.skipIf(ChartAdapter().missing(), "matplotlib がない")
class PictureTest(TempDirCase):
    def test_highlight_colours_one_series_and_greys_the_rest(self):
        src = self.write("強調.chart.json", json.dumps({"type": "line", "categories": CATEGORIES, "series": THREE, "highlight": ["東京"]}, ensure_ascii=False))
        self.assertTrue(render(src, formats=["svg"]).ok)
        svg = (self.dir / "強調.svg").read_text(encoding="utf-8").lower()
        self.assertIn("#4472c4", svg)  # the first colour, for the highlighted series
        self.assertIn("#bfbfbf", svg)
        self.assertNotIn("#ed7d31", svg)  # no second colour: the others are grey

    def test_labels_on_one_series(self):
        src = self.write("値.chart.json", json.dumps({"type": "line", "categories": CATEGORIES, "series": THREE, "labels": ["名古屋"]}, ensure_ascii=False))
        self.assertTrue(render(src, formats=["svg"]).ok)
        svg = (self.dir / "値.svg").read_text(encoding="utf-8")
        self.assertIn(">7<", svg)  # 名古屋's 7
        self.assertNotIn(">15<", svg)  # 東京's 15 is not written

    def test_every_legend_place_draws_without_overlap(self):
        for place in ("top", "bottom", "right", "none"):
            with self.subTest(place):
                data = {"type": "bar", "title": "売上", "x_label": "月", "categories": CATEGORIES, "series": THREE, "legend": place}
                src = self.write(f"{place}.chart.json", json.dumps(data, ensure_ascii=False))
                result = render(src, formats=["svg"])
                self.assertTrue(result.ok, result.errors)
                self.assertEqual([w.code for w in result.warnings], [])
                svg = (self.dir / f"{place}.svg").read_text(encoding="utf-8")
                drawn = re.sub(r"<title id=\"drawsmith-alt\">[^<]*</title>", "", svg)  # the words for a screen reader name every series
                self.assertEqual("名古屋" in drawn, place != "none")


@unittest.skipIf(ChartAdapter().missing() or not HAVE_OFFICE, "matplotlib か python-pptx・openpyxl がない")
class OfficeTest(TempDirCase):
    def test_highlight_in_the_deck_theme_and_in_excel(self):
        src = self.write("強調.chart.json", json.dumps({"type": "bar", "categories": CATEGORIES, "series": THREE, "highlight": ["大阪"]}, ensure_ascii=False))
        self.assertTrue(render(src, formats=["pptx", "xlsx"]).ok)
        deck = chart_xml(self.dir / "強調.pptx", "ppt/charts/")
        # Theme colours, so the deck it is pasted into decides: an accent, and greys from the background.
        self.assertEqual(deck.count('<a:schemeClr val="accent1"/>'), 1)
        series = "".join(re.findall(r"<c:ser>.*?</c:ser>", deck, re.S))  # not the gridlines, also bg1
        self.assertEqual(series.count('<a:schemeClr val="bg1">'), 2)
        book = chart_xml(self.dir / "強調.xlsx", "xl/charts/")
        self.assertIn("4472C4", book)
        self.assertEqual(book.count("BFBFBF"), 2)

    def test_labels_and_skipped_pieces(self):
        data = {
            "type": "stacked", "categories": CATEGORIES, "labels": ["小"],
            "series": [{"name": "大", "values": [50, 52, 55, 60]}, {"name": "小", "values": [1, 30, 1, 2]}],
        }
        src = self.write("積.chart.json", json.dumps(data, ensure_ascii=False))
        result = render(src, formats=["pptx", "xlsx"])
        self.assertTrue(result.ok, result.errors)
        self.assertIn("LABELS_SKIPPED", [n.code for n in result.notes])
        deck = chart_xml(self.dir / "積.pptx", "ppt/charts/")
        series = re.findall(r"<c:ser>.*?</c:ser>", deck, re.S)
        self.assertNotIn("<c:dLbls>", series[0])  # "大" has no labels
        self.assertEqual(series[1].count('<c:delete val="1"/>'), 3)  # three thin pieces of "小"
        book = chart_xml(self.dir / "積.xlsx", "xl/charts/")
        self.assertEqual(len(re.findall(r"<(?:c:)?dLbl>", book)), 3)  # openpyxl writes no prefix

    def test_legend_place(self):
        for place, code in (("top", "t"), ("bottom", "b"), ("right", "r")):
            with self.subTest(place):
                data = {"type": "line", "categories": CATEGORIES, "series": THREE, "legend": place}
                src = self.write(f"{place}.chart.json", json.dumps(data, ensure_ascii=False))
                self.assertTrue(render(src, formats=["pptx", "xlsx"]).ok)
                # Right is the default, written with no value.
                deck_pos = "<c:legendPos/>" if code == "r" else f'<c:legendPos val="{code}"/>'
                self.assertIn(deck_pos, chart_xml(self.dir / f"{place}.pptx", "ppt/charts/"))
                self.assertRegex(chart_xml(self.dir / f"{place}.xlsx", "xl/charts/"), f'<(c:)?legendPos val="{code}"')
        src = self.write("none.chart.json", json.dumps({"type": "line", "categories": CATEGORIES, "series": THREE, "legend": "none"}, ensure_ascii=False))
        self.assertTrue(render(src, formats=["pptx", "xlsx"]).ok)
        self.assertNotIn("<c:legend>", chart_xml(self.dir / "none.pptx", "ppt/charts/"))
        self.assertNotRegex(chart_xml(self.dir / "none.xlsx", "xl/charts/"), "<(c:)?legend>")


REPORTED = {  # as reported: the plot shrank to a third, the fourth legend entry was cut, and --strict passed
    "type": "stacked", "horizontal": True, "legend": "top", "font_size": 18, "labels": True,
    "title": "部門別の工数の内訳", "categories": ["開発部", "品質保証部", "運用部"],
    "series": [
        {"name": "新規開発", "values": [88, 20, 10]},
        {"name": "保守", "values": [30, 15, 40], "color": "#1D4ED8"},
        {"name": "テスト", "values": [12, 60, 8]},
        {"name": "問い合わせ対応", "values": [5, 6, 30]},
    ],
}


def grey_second_accent_deck(path):
    """A deck whose theme's accent2 is grey, from python-pptx's default."""
    from pptx import Presentation

    base = path.with_name("base-" + path.name)
    Presentation().save(base)
    with zipfile.ZipFile(base) as zin, zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if re.match(r"ppt/theme/theme\d+\.xml$", item.filename):
                text = re.sub(r"(<a:accent2>).*?(</a:accent2>)", r'\g<1><a:srgbClr val="A6A6A6"/>\g<2>', data.decode("utf-8"), count=1, flags=re.S)
                data = text.encode("utf-8")
            zout.writestr(item, data)
    base.unlink()
    return path


class ColourRulesTest(unittest.TestCase):
    def test_text_on_a_fill(self):
        from drawsmith.chart import INK_DARK, INK_LIGHT, _ink

        self.assertEqual(_ink("#1D4ED8"), INK_LIGHT)  # the reported dark blue
        self.assertEqual(_ink("#4472C4"), INK_LIGHT)
        self.assertEqual(_ink("#FFC000"), INK_DARK)
        self.assertEqual(_ink("#A5A5A5"), INK_DARK)

    def test_grey_accents_are_not_used_for_highlight(self):
        from drawsmith.chart import DEFAULT_COLORS, _vivid

        self.assertEqual(_vivid(DEFAULT_COLORS), [0, 1, 3, 4, 5])  # Office's accent3 is grey
        self.assertEqual(_vivid(("#1F3864", "#A6A6A6", "#ED7D31")), [0, 2])


@unittest.skipIf(ChartAdapter().missing(), "matplotlib がない")
class LayoutTest(TempDirCase):
    def test_a_wide_legend_wraps_and_the_plot_keeps_its_size(self):
        src = self.write("横.chart.json", json.dumps(REPORTED, ensure_ascii=False))
        result = render(src, formats=["svg"])
        self.assertTrue(result.ok, result.errors)
        svg = (self.dir / "横.svg").read_text(encoding="utf-8")
        self.assertIn("問い合わせ対応", svg)
        self.assertEqual(result.warnings, [])  # nothing for --strict to fail on: nothing is wrong

    def test_a_collapsed_plot_is_a_warning(self):
        data = {
            "type": "bar", "horizontal": True, "font_size": 30,
            "categories": ["とても長い部門の名前がここに入っていて縮めないと入らない" * 2, "短い"],
            "series": [{"name": "工数", "values": [1, 2]}],
        }
        src = self.write("潰れ.chart.json", json.dumps(data, ensure_ascii=False))
        result = render(src, formats=["svg"])  # --strict fails on any of these
        self.assertTrue({"LAYOUT_COLLAPSED", "TEXT_CLIPPED"} & {w.code for w in result.warnings}, result.warnings)

    def test_labels_on_dark_pieces_are_white(self):
        src = self.write("横.chart.json", json.dumps(REPORTED, ensure_ascii=False))
        self.assertTrue(render(src, formats=["svg"]).ok)
        svg = (self.dir / "横.svg").read_text(encoding="utf-8")
        # The "88" on the first (blue) piece is drawn in white.
        self.assertRegex(svg, r"fill:\s*#ffffff[^>]*>\s*88<|<!-- 88 -->[\s\S]{0,400}?fill:\s*#ffffff")


@unittest.skipIf(ChartAdapter().missing() or not HAVE_OFFICE, "matplotlib か python-pptx・openpyxl がない")
class OfficeColourTest(TempDirCase):
    def test_label_ink_in_powerpoint_and_excel(self):
        src = self.write("横.chart.json", json.dumps(REPORTED, ensure_ascii=False))
        self.assertTrue(render(src, formats=["pptx", "xlsx"]).ok)
        deck = re.findall(r"<c:ser>.*?</c:ser>", chart_xml(self.dir / "横.pptx", "ppt/charts/"), re.S)
        self.assertIn('<a:srgbClr val="FFFFFF"/>', deck[1])  # its own colour #1D4ED8: written white
        self.assertIn('<a:schemeClr val="bg1"/>', deck[0])  # a theme accent: the theme's light text
        self.assertIn('<a:schemeClr val="tx1"/>', deck[2])  # the light green accent3: dark text
        book = re.findall(r"<(?:c:)?ser>.*?</(?:c:)?ser>", chart_xml(self.dir / "横.xlsx", "xl/charts/"), re.S)
        self.assertIn('val="FFFFFF"', book[1])

    def test_pie_labels_are_percentages_on_their_slices(self):
        pie = {"type": "pie", "categories": ["A", "B"], "series": [{"name": "s", "values": [3, 1]}], "labels": True}
        src = self.write("円.chart.json", json.dumps(pie))
        self.assertTrue(render(src, formats=["pptx", "xlsx"]).ok)
        deck = chart_xml(self.dir / "円.pptx", "ppt/charts/")
        self.assertEqual(deck.count('<c:showPercent val="1"/>'), 4)  # each slice, the series and the plot
        self.assertNotIn('<c:showVal val="1"/>', deck)

    def test_highlight_skips_a_grey_accent_of_the_deck(self):
        deck = grey_second_accent_deck(self.dir / "資料.pptx")
        data = {"type": "bar", "categories": CATEGORIES, "series": THREE, "highlight": ["東京", "大阪"]}
        src = self.write("強調.chart.json", json.dumps(data, ensure_ascii=False))
        result = render(src, formats=["pptx"], theme=str(deck))
        self.assertTrue(result.ok, result.errors)
        series = re.findall(r"<c:ser>.*?</c:ser>", chart_xml(self.dir / "強調.pptx", "ppt/charts/"), re.S)
        self.assertIn('val="accent1"', series[0])
        self.assertIn('val="accent3"', series[1])  # not the grey accent2

    def test_too_few_colours_for_the_highlight_is_a_warning(self):
        theme = self.write("色.json", json.dumps({"colors": {f"accent{i}": "#A6A6A6" for i in range(2, 7)} | {"accent1": "#1F3864"}}))
        data = {"type": "bar", "categories": CATEGORIES, "series": THREE, "highlight": ["東京", "大阪"]}
        src = self.write("強調.chart.json", json.dumps(data, ensure_ascii=False))
        result = render(src, formats=["svg"], theme=str(theme))
        self.assertIn("HIGHLIGHT_INDISTINCT", [w.code for w in result.warnings])


class AxisFromZeroTest(unittest.TestCase):
    def test_a_bar_cut_above_zero_is_warned_and_a_line_is_not(self):
        from drawsmith.chart import parse

        bar = {"type": "bar", "categories": ["A", "B", "C"], "series": [{"name": "x", "values": [95, 98, 100]}], "y_min": 90}
        codes = [w.code for w in parse(json.dumps(bar), "棒.chart.json").warnings]
        self.assertIn("AXIS_NOT_FROM_ZERO", codes)
        line = dict(bar, type="line")
        self.assertNotIn("AXIS_NOT_FROM_ZERO", [w.code for w in parse(json.dumps(line), "線.chart.json").warnings])
        self.assertNotIn("AXIS_NOT_FROM_ZERO", [w.code for w in parse(json.dumps(dict(bar, y_min=0)), "棒.chart.json").warnings])


if __name__ == "__main__":
    unittest.main()

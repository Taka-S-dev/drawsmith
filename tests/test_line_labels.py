"""A line chart's value labels sit off the line: above, below, right or left of the
point, the first that neither line to a neighbour runs through. Office draws its
value axis from 0 when the values are spread out, so its lines are flatter and its
labels are placed for that axis; each point's label keeps the series' number format."""

import json
import re
import unittest
import zipfile

from helpers import TempDirCase

from drawsmith import render
from drawsmith.adapters.chart import ChartAdapter
from drawsmith.chart import line_label_sides, parse

try:
    import openpyxl  # noqa: F401
    import pptx  # noqa: F401

    HAVE_OFFICE = True
except ImportError:
    HAVE_OFFICE = False

MONTHS = ["4月", "5月", "6月", "7月", "8月", "9月", "10月", "11月", "12月", "1月", "2月", "3月"]
RATE = {"type": "line", "categories": MONTHS, "number": {"percent": True}, "labels": True,
        "series": [{"name": "粗利率", "values": [0.312, 0.305, 0.318, 0.327, 0.301, 0.322, 0.335, 0.341, 0.356, 0.298, 0.290, 0.349]}]}


def chart(data: dict):
    return parse(json.dumps(data, ensure_ascii=False), "線.chart.json")


class SidesTest(unittest.TestCase):
    def test_a_valley_is_labelled_below_and_a_peak_above(self):
        sides = line_label_sides(chart(RATE), 0)
        self.assertEqual(sides[1], "b")  # 5月 30.5%: lower than both neighbours
        self.assertEqual(sides[4], "b")  # 8月 30.1%
        self.assertEqual(sides[3], "t")  # 7月 32.7%: a peak
        self.assertEqual(sides[8], "t")  # 12月 35.6%

    def test_a_steep_point_between_its_neighbours_goes_beside(self):
        # On the picture's axis (29% to 36%) the climb to 11月 is steep: above and below are crossed.
        self.assertIn(line_label_sides(chart(RATE), 0)[7], ("r", "l"))

    def test_the_lowest_point_is_not_labelled_under_the_plot(self):
        self.assertNotEqual(line_label_sides(chart(RATE), 0)[10], "b")  # 2月 29.0%: the axis is below it

    def test_office_draws_from_0_so_its_lines_are_flat_and_labels_go_above_or_below(self):
        self.assertEqual(set(line_label_sides(chart(RATE), 0, office=True)), {"t", "b"})

    def test_a_label_keeps_off_the_other_series_line(self):
        # 店舗 12月 1,900 then 1月 1,100; 通販 12月 1,700: above 1,700 is 店舗's peak and its
        # lines, so the label goes where 店舗 is not.
        two = {"type": "line", "categories": MONTHS, "labels": True, "y_min": 0, "series": [
            {"name": "店舗", "values": [1200, 1150, 1300, 1420, 1600, 1380, 1250, 1310, 1900, 1100, 1050, 1400]},
            {"name": "通販", "values": [800, 820, 900, 950, 1100, 1020, 980, 1150, 1700, 900, 880, 1250]}]}
        alone = dict(two, series=two["series"][1:])
        self.assertEqual(line_label_sides(chart(alone), 0)[8], "t")
        self.assertNotEqual(line_label_sides(chart(two), 1)[8], "t")

    def test_values_close_together_keep_the_zoomed_axis_in_office_too(self):
        close = dict(RATE, series=[{"name": "x", "values": [100, 101, 99, 103, 98, 102]}], categories=MONTHS[:6])
        self.assertEqual(line_label_sides(chart(close), 0, office=True), line_label_sides(chart(close), 0))


@unittest.skipIf(ChartAdapter().missing() or not HAVE_OFFICE, "matplotlib か python-pptx・openpyxl がない")
class OfficeTest(TempDirCase):
    def test_each_moved_label_keeps_the_number_format(self):
        from pptx import Presentation

        src = self.write("粗利率.chart.json", json.dumps(RATE, ensure_ascii=False))
        self.assertFalse(render(src, formats=["svg", "pptx", "xlsx"]).errors)
        office = line_label_sides(chart(RATE), 0, office=True)
        moved = [i for i, side in enumerate(office) if side != "t"]
        self.assertTrue(moved)

        from lxml import etree

        xml = etree.tostring(Presentation(str(self.dir / "粗利率.pptx")).slides[0].shapes[0].chart._chartSpace).decode()
        points = re.findall(r"<c:dLbl>.*?</c:dLbl>", xml)
        self.assertEqual(len(points), len(moved))
        for found in points:
            self.assertIn('formatCode="#,##0.0%"', found)
            self.assertNotIn("<c:txPr>", found)  # the chart's font, not a reset one
            self.assertRegex(found, r'<c:dLblPos val="[blr]"/>')
        with zipfile.ZipFile(self.dir / "粗利率.xlsx") as z:
            name = next(n for n in z.namelist() if re.fullmatch(r"xl/charts/chart\d+\.xml", n))
            sheet = z.read(name).decode("utf-8")
        self.assertEqual(len(re.findall(r'<dLbl><idx val="\d+"/><numFmt formatCode="#,##0.0%"/><dLblPos val="[blr]"/>', sheet)), len(moved))


@unittest.skipIf(ChartAdapter().missing(), "matplotlib がない")
class CrowdedLinesTest(TempDirCase):
    def test_a_label_no_side_of_which_is_clear_is_warned(self):
        # Where two lines run close and steep, every side of some points is crossed.
        two = {"type": "line", "categories": MONTHS, "labels": True, "y_min": 0, "series": [
            {"name": "店舗", "values": [1200, 1150, 1300, 1420, 1600, 1380, 1250, 1310, 1900, 1100, 1050, 1400]},
            {"name": "通販", "values": [800, 820, 900, 950, 1100, 1020, 980, 1150, 1700, 900, 880, 1250]}]}
        src = self.write("推移.chart.json", json.dumps(two, ensure_ascii=False))
        [warning] = [w for w in render(src, formats=["svg"]).warnings if w.code == "LINE_OVER_TEXT"]
        self.assertIn('"labels": ["系列の名前"]', warning.message)
        self.assertRegex(warning.message, r"(店舗|通販)・\d+月の「[\d,]+」")  # which series and month, not a bare value
        one = dict(two, series=two["series"][:1])
        src = self.write("店舗.chart.json", json.dumps(one, ensure_ascii=False))
        self.assertNotIn("LINE_OVER_TEXT", [w.code for w in render(src, formats=["svg"]).warnings])


if __name__ == "__main__":
    unittest.main()

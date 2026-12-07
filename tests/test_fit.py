import unittest

from helpers import TempDirCase

from drawsmith import render
from drawsmith.adapters.graphviz import GraphvizAdapter
from drawsmith.fit import DESTINATIONS, judge, measure

SLIDE = DESTINATIONS["slide"]
PAGE = DESTINATIONS["page"]


def svg(head: str, body: str = "") -> bytes:
    return f'<svg xmlns="http://www.w3.org/2000/svg" {head}>{body}</svg>'.encode()


class MeasureTest(unittest.TestCase):
    def test_px_drawing_fitted_to_page_width(self):
        # 15 cm is 566.9 px; a 1134 px wide drawing is halved, 16 px text becomes 8 px = 6 pt.
        found = measure(svg('width="1133.86" height="100"', '<text font-size="16">a</text>'), PAGE)
        self.assertAlmostEqual(found.body_pt, 6.0, places=1)
        self.assertEqual(found.limited_by, "width")
        self.assertFalse(found.ok)
        self.assertIn("横に広すぎる", found.message())

    def test_tall_drawing_limited_by_height(self):
        found = measure(svg('width="100" height="2000"', '<text font-size="16">a</text>'), SLIDE)
        self.assertEqual(found.limited_by, "height")
        self.assertIn("縦に長すぎる", found.message())

    def test_small_drawing_is_scaled_up(self):
        # The question is whether the text reads when the figure fills the space.
        found = measure(svg('width="100" height="50"', '<text font-size="12">a</text>'), SLIDE)
        self.assertTrue(found.ok)
        self.assertGreater(found.body_pt, 12)

    def test_pt_size_with_viewbox_in_points(self):
        # Graphviz and matplotlib: width in pt, viewBox and font sizes in pt.
        wide = measure(svg('width="425.2pt" height="10pt" viewBox="0 0 425.2 10"', '<text font-size="14.00">a</text>'), PAGE)
        self.assertAlmostEqual(wide.body_pt, 14.0, places=1)

    def test_percent_width_uses_viewbox(self):
        # Mermaid: width="100%", sizes in CSS.
        drawing = svg(
            'width="100%" viewBox="0 0 566.93 100"',
            "<style>#a{font-size:16px;}#a .label{font-size:16px;}#a .title{font-size:18px;}</style>"
            '<g id="a"><text class="label">x</text><text class="label">y</text><text class="title">t</text></g>',
        )
        self.assertAlmostEqual(measure(drawing, PAGE).body_pt, 12.0, places=1)

    def test_body_is_the_most_common_size_not_the_smallest(self):
        texts = '<text style="font-size: 10px">a</text>' * 5 + '<text style="font-size: 7px">x</text>' * 2
        found = measure(svg('width="566.93" height="100"', texts), PAGE)
        self.assertAlmostEqual(found.body_pt, 7.5, places=1)

    def test_font_size_in_pt(self):
        found = measure(svg('width="566.93" height="100"', '<text font-size="12pt">a</text>'), PAGE)
        self.assertAlmostEqual(found.body_pt, 12.0, places=1)

    def test_unreadable_svgs(self):
        # Not measured is not passed: the answer is "unknown", with the reason.
        self.assertEqual(measure(b"not svg", PAGE).status, "unknown")
        self.assertEqual(measure(svg('width="100%"', '<text font-size="12">a</text>'), PAGE).status, "unknown")  # no size
        self.assertEqual(measure(svg('width="100" height="100"', "<text>a</text>"), PAGE).status, "unknown")  # no font size
        em = measure(svg('width="100" height="100"', '<text font-size="1.2em">a</text>'), PAGE)
        self.assertEqual(em.status, "unknown")
        self.assertIn("測れなかった", em.message())

    def test_small_tspan_counts(self):
        runs = '<text font-size="16">a<tspan font-size="4">b</tspan><tspan font-size="4">c</tspan></text>'
        self.assertAlmostEqual(measure(svg('width="566.93" height="100"', runs), PAGE).body_pt, 3.0, places=1)

    def test_class_rules_apply(self):
        drawing = svg(
            'width="566.93" height="100"',
            "<style>.small{font-size:6px}</style>" + '<text font-size="16" class="small">a</text>' * 3,
        )
        self.assertAlmostEqual(measure(drawing, PAGE).body_pt, 4.5, places=1)

    def test_uneven_scale_takes_the_smaller(self):
        drawing = svg('width="566.93" height="100"', '<g transform="scale(1 0.25)"><text font-size="16">a</text></g>')
        self.assertAlmostEqual(measure(drawing, PAGE).body_pt, 3.0, places=1)


class VerdictTest(unittest.TestCase):
    """The verdict compares the size as the message shows it: a drawing shown as
    18.0 pt does not fail an 18 pt floor, and an SVG and a deck of the same size agree."""

    def test_a_size_shown_as_the_floor_passes(self):
        entry = {"kind": "svg", "body_pt": 17.96, "limited_by": "height", "reason": ""}
        judged = judge(entry, "slide", 18, None)
        self.assertEqual((judged["status"], judged["body_pt"]), ("pass", 18.0))
        self.assertNotIn("小さく", judged["message"])

    def test_a_size_shown_below_the_floor_fails(self):
        entry = {"kind": "svg", "body_pt": 17.94, "limited_by": "height", "reason": ""}
        judged = judge(entry, "slide", 18, None)
        self.assertEqual((judged["status"], judged["body_pt"]), ("fail", 17.9))

    def test_an_svg_and_a_deck_of_the_same_size_agree(self):
        svg_entry = {"kind": "svg", "body_pt": 17.96, "limited_by": "height", "reason": ""}
        deck_entry = {"kind": "pptx", "body_pt": 18.0, "reason": ""}
        self.assertEqual(judge(svg_entry, "slide", 18, None)["status"], judge(deck_entry, "slide", 18, None)["status"])


@unittest.skipIf(GraphvizAdapter().missing(), "Graphviz がない")
class RenderWithFitTest(TempDirCase):
    WIDE = "digraph { rankdir=LR; " + " -> ".join(f"n{i}" for i in range(14)) + " }"

    def test_too_small_warns_and_reports_size(self):
        src = self.write("横長.dot", self.WIDE)
        result = render(src, formats=["svg"], fit="page")
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(len(result.fit), 1)
        self.assertFalse(result.fit[0]["ok"])
        self.assertTrue(any("pt より小さく" in w.message for w in result.warnings))

    def test_warning_given_again_when_unchanged(self):
        src = self.write("横長.dot", self.WIDE)
        render(src, formats=["svg"], fit="page")
        again = render(src, formats=["svg"], fit="page")
        self.assertTrue(again.cached)  # the size warning does not stop the stamp
        self.assertTrue(any("pt より小さく" in w.message for w in again.warnings))

    def test_fits(self):
        src = self.write("小さい.dot", "digraph { a -> b }")
        result = render(src, formats=["png"], fit="slide")  # measured on the internal SVG
        self.assertTrue(result.fit[0]["ok"])
        self.assertEqual(result.warnings, [])
        self.assertFalse((self.dir / "小さい.svg").exists())

    def test_no_fit_no_sizes(self):
        result = render(self.write("a.dot", "digraph { a }"), formats=["svg"])
        self.assertEqual(result.fit, [])

    def test_unknown_destination(self):
        result = render(self.write("a.dot", "digraph { a }"), fit="poster")
        self.assertFalse(result.ok)
        self.assertIn("貼り先", result.errors[0].message)


if __name__ == "__main__":
    unittest.main()

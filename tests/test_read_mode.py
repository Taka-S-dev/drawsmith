"""--mode read: a figure read on a screen, zoomed in as needed. The floor is
lower (slide 10 pt, page 7 pt) and a pattern's text is 12 pt unless it says
otherwise; --mode present (the default) keeps the sizes it always had."""

import json
import unittest

from helpers import TempDirCase

from drawsmith import render
from drawsmith.adapters.graphviz import GraphvizAdapter
from drawsmith.fit import floor_pt, judge
from drawsmith.shapes import build

SEQUENCE = json.dumps({
    "pattern": "sequence",
    "participants": [{"id": "a", "label": "アプリ"}, {"id": "s", "label": "サーバー"}],
    "steps": [{"from": "a", "to": "s", "text": f"要求 {i}"} for i in range(4)],
}, ensure_ascii=False)


def _largest_text(drawing) -> float:
    sizes = [float(v) for v in __import__("re").findall(r'font-size="([\d.]+)', drawing.svg)]
    return max(sizes)


class FloorTest(unittest.TestCase):
    def test_read_lowers_the_floor(self):
        self.assertEqual(floor_pt("slide"), 12)
        self.assertEqual(floor_pt("page"), 8)
        self.assertEqual(floor_pt("slide", "read"), 10)
        self.assertEqual(floor_pt("page", "read"), 7)

    def test_a_size_between_the_floors_passes_only_to_read(self):
        entry = {"kind": "svg", "body_pt": 11.0, "limited_by": "width", "reason": ""}
        self.assertEqual(judge(entry, "slide", None, None)["status"], "fail")
        self.assertEqual(judge(entry, "slide", None, None, "read")["status"], "pass")
        self.assertEqual(judge(entry, "slide", 18, None, "read")["status"], "fail")  # --min-pt still wins

    def test_a_deck_is_judged_as_a_slide(self):
        entry = {"kind": "pptx", "body_pt": 10.5, "reason": ""}
        self.assertEqual(judge(entry, "page", None, None, "read")["status"], "pass")


class PatternTextTest(unittest.TestCase):
    def test_read_makes_a_pattern_smaller_by_default(self):
        present = build(SEQUENCE, "順番.shapes.json")
        read = build(SEQUENCE, "順番.shapes.json", mode="read")
        self.assertLess(read.width, present.width)
        self.assertLess(_largest_text(read), _largest_text(present))

    def test_font_size_in_the_source_wins(self):
        data = json.loads(SEQUENCE)
        data["font_size"] = 18
        text = json.dumps(data, ensure_ascii=False)
        self.assertEqual(build(text, "順番.shapes.json").width, build(text, "順番.shapes.json", mode="read").width)


class ModeRenderTest(TempDirCase):
    def test_unknown_mode_is_refused(self):
        src = self.write("順番.shapes.json", SEQUENCE)
        self.assertEqual(render(src, mode="dense").errors[0].code, "BAD_VALUE")

    def test_the_mode_is_part_of_the_drawing(self):
        src = self.write("順番.shapes.json", SEQUENCE)
        first = render(src, formats=["svg"])
        read = render(src, formats=["svg"], mode="read")
        self.assertFalse(read.cached)  # another drawing: the pattern's text is smaller
        self.assertTrue(render(src, formats=["svg"], mode="read").cached)
        self.assertFalse(first.errors or read.errors)


@unittest.skipIf(GraphvizAdapter().missing(), "Graphviz がない")
class ReadFitTest(TempDirCase):
    WIDE = "digraph { rankdir=LR; " + " -> ".join(f"n{i}" for i in range(9)) + " }"

    def test_read_judges_the_same_drawing_against_the_lower_floor(self):
        src = self.write("図.dot", self.WIDE)
        present = render(src, formats=["svg"], fit="slide")
        body = present.fit[0]["body_pt"]
        read = render(src, formats=["svg"], fit="slide", mode="read")
        self.assertTrue(read.cached)  # a .dot draws the same in either mode
        self.assertEqual(read.fit[0]["min_pt"], 10)
        self.assertEqual(read.fit[0]["body_pt"], body)

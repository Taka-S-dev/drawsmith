"""Rules of the shapes language that every figure relies on: colours that mean
something keep their meaning in any deck, a frame can cover an area of its own."""

import json
import unittest

from drawsmith.shapes import build


class EngineRulesTest(unittest.TestCase):
    """Rules the patterns rely on, in the shapes language itself."""

    def test_success_stays_green_whatever_the_deck(self):
        from drawsmith.shapes import PALETTES, SEMANTIC, _deck_palette
        from drawsmith.theme import Palette

        orange_sixth = Palette({"dk1": "#111111", "lt1": "#FFFFFF", "dk2": "#222222", "lt2": "#EEEEEE",
                                **{f"accent{i}": c for i, c in enumerate(["#1F77B4", "#A6A6A6", "#2CA02C", "#9467BD", "#8C564B", "#FF7F0E"], 1)}})
        palette = _deck_palette(orange_sixth)
        self.assertEqual(palette["success"], SEMANTIC["success"])
        self.assertEqual(PALETTES["default"]["success"], SEMANTIC["success"])
        # The grey accent2 is passed over, and so is the green accent3: green means success.
        self.assertEqual(palette["accent"][1], "#FF7F0E")

    def test_a_frame_can_cover_an_area(self):
        d = build(json.dumps({"items": [
            {"type": "frame", "x": 0, "y": 0, "w": 200, "h": 80, "style": "muted", "stroke": "none"},
            {"type": "rect", "id": "a", "x": 20, "y": 20, "text": "中"},
        ]}), "x.shapes.json")
        self.assertEqual(d.layout["frames"][0]["rect"], (0.0, 0.0, 200.0, 80.0))
        self.assertEqual(d.warnings, [])  # a box on an area is not "a box in the wrong frame"


class LabelGroundTest(unittest.TestCase):
    def test_a_label_takes_the_colour_of_the_frame_it_sits_in(self):
        d = build(json.dumps({"items": [
            {"type": "rect", "id": "a", "x": 0, "y": 0, "text": "A"},
            {"type": "rect", "id": "b", "x": 300, "y": 0, "text": "B"},
            {"type": "arrow", "from": "a", "to": "b", "label": "渡す"},
            {"type": "frame", "contains": ["a", "b"], "fill": "#EEF2F7"},
        ]}), "x.shapes.json")
        self.assertIn('fill="#EEF2F7" fill-opacity="0.92"', d.svg)
        self.assertEqual(d.layout["edges"][0]["label"]["frame"], 3)

    def test_outside_any_frame_it_takes_the_background(self):
        d = build(json.dumps({"canvas": {"background": "#FAFAFA"}, "items": [
            {"type": "rect", "id": "a", "x": 0, "y": 0, "text": "A"},
            {"type": "rect", "id": "b", "x": 300, "y": 0, "text": "B"},
            {"type": "arrow", "from": "a", "to": "b", "label": "渡す"},
        ]}), "x.shapes.json")
        self.assertIn('fill="#FAFAFA" fill-opacity="0.92"', d.svg)


try:
    import pptx  # noqa: F401

    HAVE_PPTX = True
except ImportError:
    HAVE_PPTX = False


@unittest.skipIf(not HAVE_PPTX, "python-pptx がない")
class DeckPlacementTest(unittest.TestCase):
    def test_a_figure_made_from_a_deck_sits_in_its_content_area(self):
        import tempfile
        from pathlib import Path

        from pptx import Presentation

        from drawsmith.pptx_out import write

        with tempfile.TemporaryDirectory() as tmp:
            deck = Path(tmp) / "資料.pptx"
            Presentation().save(str(deck))
            d = build(json.dumps({"items": [{"type": "rect", "id": "a", "x": 0, "y": 0, "text": "A"}]}), "x.shapes.json")
            out = Path(tmp) / "図.pptx"
            write(d, out, "図", template=str(deck))
            prs = Presentation(str(out))
            group = next(iter(prs.slides[0].shapes))
            content = next(layout for layout in prs.slide_layouts if layout.name == "Title and Content")
            body = next(p for p in content.placeholders if p.placeholder_format.idx == 1)
            self.assertGreaterEqual(group.top, body.top)
            self.assertLessEqual(group.top + group.height, body.top + body.height)


if __name__ == "__main__":
    unittest.main()

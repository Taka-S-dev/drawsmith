"""A line takes a style, as a box does: its outline colour. A sequence draws its
lifelines and frames muted, so the messages stand out from the structure."""

import json
import unittest

from drawsmith.shapes import ShapesError, build


def _drawing(items):
    return build(json.dumps({"items": items}, ensure_ascii=False), "線.shapes.json")


class LineStyleTest(unittest.TestCase):
    def test_a_muted_line_is_grey_and_a_plain_line_is_not(self):
        svg = _drawing([
            {"type": "line", "from": [0, 0], "to": [100, 0], "style": "muted"},
            {"type": "arrow", "from": [0, 40], "to": [100, 40]},
        ]).svg
        self.assertIn('stroke="#BDC1C6"', svg)
        self.assertIn('stroke="#3B4252"', svg)

    def test_stroke_wins_over_style(self):
        svg = _drawing([{"type": "line", "from": [0, 0], "to": [100, 0], "style": "muted", "stroke": "#FF0000"}]).svg
        self.assertIn('stroke="#FF0000"', svg)
        self.assertNotIn('stroke="#BDC1C6"', svg)

    def test_an_unknown_style_is_an_error(self):
        with self.assertRaises(ShapesError):
            _drawing([{"type": "line", "from": [0, 0], "to": [100, 0], "style": "grey"}])

    def test_a_sequence_mutes_its_lifelines_not_its_messages(self):
        from drawsmith.patterns import expand

        source = json.dumps({
            "pattern": "sequence",
            "participants": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
            "steps": [{"loop": "くり返す", "steps": [{"from": "a", "to": "b", "text": "送る"}]}],
        }, ensure_ascii=False)
        data, _, _ = expand(json.loads(source), source, "順番.shapes.json")
        lines = [i for i in data["items"] if i["type"] == "line"]
        arrows = [i for i in data["items"] if i["type"] == "arrow"]
        frames = [i for i in data["items"] if i["type"] == "frame" and i.get("dashed")]
        self.assertTrue(lines and all(i.get("style") == "muted" for i in lines))
        self.assertTrue(arrows and all(i.get("style") in (None, "default") for i in arrows))
        self.assertTrue(frames and all(i["style"] == "muted" for i in frames))

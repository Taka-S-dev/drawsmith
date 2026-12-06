import json
import unittest
import xml.etree.ElementTree as ET

from helpers import TempDirCase

from drawsmith import render
from drawsmith.adapters.graphviz import GraphvizAdapter
from drawsmith.shapes import build


def doc(*items) -> str:
    return json.dumps({"items": list(items)}, ensure_ascii=False, indent=2)


def cells_of(text: str) -> list[ET.Element]:
    drawio = build(text, "f").drawio
    root = ET.fromstring(drawio.split("\n", 1)[1])  # skip the XML declaration
    assert root.tag == "mxfile"
    return root.findall(".//mxCell")


def stencil_of(cell: ET.Element) -> str:
    """The shape definition inside style="shape=stencil(...)", decoded the way draw.io does."""
    import base64
    import re
    import zlib
    from urllib.parse import unquote

    encoded = re.search(r"shape=stencil\(([^)]*)\)", cell.get("style")).group(1)
    return unquote(zlib.decompress(base64.b64decode(encoded), -15).decode("ascii"))


BOXES = (
    {"id": "a", "type": "rect", "x": 0, "y": 0, "text": "画面"},
    {"id": "b", "type": "cylinder", "at": {"right_of": "a", "gap": 100}, "text": "DB"},
)


class DrawioTest(unittest.TestCase):
    def test_document_shape(self):
        cells = cells_of(doc(*BOXES))
        # The two root cells every draw.io page has, then the content.
        self.assertEqual(cells[0].get("id"), "0")
        self.assertEqual((cells[1].get("id"), cells[1].get("parent")), ("1", "0"))
        vertices = [c for c in cells if c.get("vertex") == "1"]
        self.assertEqual([v.get("value") for v in vertices], ["画面", "DB"])
        self.assertIn("shape=cylinder3", vertices[1].get("style"))
        geometry = vertices[1].find("mxGeometry")
        self.assertEqual(float(geometry.get("x")), 72 + 100)

    def test_edges_are_joined_to_boxes(self):
        cells = cells_of(doc(*BOXES, {"type": "arrow", "from": "a", "to": "b", "label": "SQL"}))
        [edge] = [c for c in cells if c.get("edge") == "1"]
        ids = {c.get("value"): c.get("id") for c in cells if c.get("vertex") == "1"}
        self.assertEqual((edge.get("source"), edge.get("target")), (ids["画面"], ids["DB"]))
        self.assertEqual(edge.get("value"), "SQL")
        self.assertIn("endArrow=block", edge.get("style"))
        # Leaves the right side of a and meets the left side of b, as drawn in the SVG.
        self.assertIn("exitX=1.0000;exitY=0.5000", edge.get("style"))
        self.assertIn("entryX=0.0000;entryY=0.5000", edge.get("style"))

    def test_bends_are_kept(self):
        cells = cells_of(
            doc(
                {"id": "a", "type": "rect", "x": 0, "y": 0},
                {"id": "b", "type": "rect", "x": 200, "y": 150},
                {"type": "arrow", "from": "a", "to": "b", "route": "elbow"},
            )
        )
        [edge] = [c for c in cells if c.get("edge") == "1"]
        self.assertIn("edgeStyle=orthogonalEdgeStyle", edge.get("style"))
        self.assertEqual(len(edge.findall(".//Array/mxPoint")), 2)

    def test_free_ends_and_freehand(self):
        cells = cells_of(
            doc(
                {"type": "line", "from": [0, 0], "to": [100, 0], "head": "none"},
                {"type": "path", "points": [[0, 50], [50, 30], [100, 50]], "smooth": True},
            )
        )
        [line] = [c for c in cells if c.get("edge") == "1"]
        self.assertIsNone(line.get("source"))
        self.assertEqual(line.find(".//mxPoint[@as='sourcePoint']").get("x"), "0.0")
        self.assertIn("endArrow=none", line.get("style"))
        [path] = [c for c in cells if c.get("vertex") == "1"]
        stencil = stencil_of(path)
        self.assertEqual(stencil.count("<curve "), 2)  # the same two Bézier segments as the SVG
        self.assertNotIn("<close/>", stencil)
        self.assertIn("<stroke/>", stencil)

    def test_closed_filled_shape(self):
        cells = cells_of(doc({"type": "path", "closed": True, "smooth": True, "fill": "#EEEEEE",
                              "points": [[0, 0], [100, 0], [100, 60], [0, 60]]}))
        [shape] = [c for c in cells if c.get("vertex") == "1"]
        self.assertIn("fillColor=#EEEEEE", shape.get("style"))
        stencil = stencil_of(shape)
        self.assertIn("<close/>", stencil)
        self.assertIn("<fillstroke/>", stencil)

    def test_text_is_shown_not_run(self):
        cells = cells_of(doc({"type": "rect", "x": 0, "y": 0, "text": "<img src=x onerror=alert(1)>\n2 行目"}))
        [box] = [c for c in cells if c.get("vertex") == "1"]
        # draw.io renders html=1 labels as HTML: the markup must arrive escaped,
        # with only our own <br> for the line break.
        self.assertEqual(box.get("value"), "&lt;img src=x onerror=alert(1)&gt;<br>2 行目")

    def test_frames_first_then_boxes(self):
        cells = cells_of(doc(*BOXES, {"type": "frame", "contains": ["a", "b"], "label": "社内"}))
        values = [c.get("value") for c in cells if c.get("vertex") == "1"]
        self.assertEqual(values[0], "社内")  # behind the boxes

    def test_svg_path_data_is_exported(self):
        d = build(doc({"type": "path", "d": "M 0 0 L 10 10 A 5 5 0 0 1 20 10"}), "f")
        self.assertEqual(d.drawio_warnings, [])
        root = ET.fromstring(d.drawio.split("\n", 1)[1])
        [shape] = [c for c in root.findall(".//mxCell") if c.get("vertex") == "1"]
        self.assertIn("<line ", stencil_of(shape))


class DrawioRenderTest(TempDirCase):
    def test_writes_file(self):
        src = self.write("構成.shapes.json", doc(*BOXES))
        result = render(src, formats=["svg", "drawio"])
        self.assertTrue(result.ok, result.errors)
        self.assertTrue((self.dir / "構成.drawio").is_file())


    def test_unchanged_is_skipped_with_drawio(self):
        src = self.write("図.shapes.json", doc(*BOXES))
        render(src, formats=["svg", "drawio"])
        self.assertTrue(render(src, formats=["svg", "drawio"]).cached)
        (self.dir / "図.drawio").unlink()
        self.assertFalse(render(src, formats=["svg", "drawio"]).cached)

    @unittest.skipIf(GraphvizAdapter().missing(), "Graphviz がない")
    def test_other_engines_make_what_they_can(self):
        # Drawing several figures at once with drawio asked for: the engines that
        # cannot make it still make their SVG, and say what they left out.
        src = self.write("図.dot", "digraph { a }")
        result = render(src, formats=["svg", "drawio"])
        self.assertTrue(result.ok, result.errors)
        self.assertTrue((self.dir / "図.svg").is_file())
        self.assertFalse((self.dir / "図.drawio").exists())
        self.assertIn("drawio を出せないので、出さなかった", result.notes[0].message)  # a fact, not a problem
        self.assertEqual(result.warnings, [])

    @unittest.skipIf(GraphvizAdapter().missing(), "Graphviz がない")
    def test_nothing_it_can_make_is_an_error(self):
        src = self.write("図.dot", "digraph { a }")
        result = render(src, formats=["drawio"])
        self.assertFalse(result.ok)
        self.assertIn("drawio を出せない", result.errors[0].message)

    @unittest.skipIf(GraphvizAdapter().missing(), "Graphviz がない")
    def test_note_kept_when_unchanged(self):
        src = self.write("図.dot", "digraph { a }")
        render(src, formats=["svg", "drawio"])
        again = render(src, formats=["svg", "drawio"])
        self.assertTrue(again.cached)
        self.assertIn("出さなかった", again.notes[0].message)


if __name__ == "__main__":
    unittest.main()

"""A Graphviz figure on a slide as boxes and arrows that can be edited: dot lays it
out, the shapes language draws it, and what boxes cannot stand for is placed as a
picture instead, with a note saying so."""

import json
import unittest
import zipfile

from helpers import TempDirCase

from drawsmith import render
from drawsmith.adapters.graphviz import GraphvizAdapter
from drawsmith.graphviz_shapes import Unsupported, to_shapes
from drawsmith.shapes import build

try:
    import pptx  # noqa: F401

    HAVE_PPTX = True
except ImportError:
    HAVE_PPTX = False

# What `dot -Tjson` gives for: a [label="画面"] -> b [shape=cylinder, label="DB"], in a cluster
# with c, and c -> a [label="戻る", style=dashed] curving under the way back.
LAYOUT = {
    "bb": "0,0,300,150", "directed": True,
    "objects": [
        {"_gvid": 0, "name": "cluster_web", "label": "Web", "nodes": [1, 3]},
        {"_gvid": 1, "name": "a", "label": "画面", "pos": "50,100", "width": "1", "height": "0.5", "shape": "box"},
        {"_gvid": 2, "name": "b", "label": "DB", "pos": "250,100", "width": "1", "height": "0.6", "shape": "cylinder"},
        {"_gvid": 3, "name": "c", "label": "\\N", "pos": "150,30", "width": "0.8", "height": "0.5", "shape": "ellipse"},
    ],
    "edges": [
        {"tail": 1, "head": 2, "label": "読む", "pos": "e,214,100 86,100 120,100 180,100 204,100"},
        {"tail": 3, "head": 1, "label": "戻る", "style": "dashed", "pos": "e,60,82 130,25 100,30 80,50 65,75"},
    ],
}


class ToShapesTest(unittest.TestCase):
    def test_nodes_clusters_and_edges_become_boxes_frames_and_arrows(self):
        document = to_shapes(LAYOUT)
        kinds = [i["type"] for i in document["items"]]
        self.assertEqual(kinds.count("frame"), 1)
        self.assertEqual(sorted(i["type"] for i in document["items"] if "x" in i), ["cylinder", "ellipse", "rect"])
        by_text = {i.get("text"): i for i in document["items"] if "x" in i}
        self.assertIn("c", by_text)  # \N is the node's name
        # y runs down on a slide: a (y 100 of 150, up) is above c (y 30).
        self.assertLess(by_text["画面"]["y"], by_text["c"]["y"])
        arrows = [i for i in document["items"] if i["type"] == "arrow"]
        self.assertEqual([a.get("label") for a in arrows], ["読む", "戻る"])
        self.assertTrue(arrows[1]["dashed"])
        build(json.dumps(document, ensure_ascii=False), "図.shapes.json")  # the shapes language takes it

    def test_what_boxes_cannot_stand_for_is_refused(self):
        record = dict(LAYOUT, objects=LAYOUT["objects"][:1] + [dict(LAYOUT["objects"][1], shape="record")])
        with self.assertRaises(Unsupported):
            to_shapes(record)
        with self.assertRaises(Unsupported):
            to_shapes(LAYOUT, 'digraph { a [label=<<b>x</b>>] }')

    def test_what_dot_does_not_draw_is_not_drawn(self):
        # rank=same groups and invisible nodes and edges hold a layout together; dot draws none of them.
        layout = dict(LAYOUT, objects=LAYOUT["objects"] + [
            {"_gvid": 9, "name": "%3", "nodes": [1, 2]},
            {"_gvid": 4, "name": "hidden", "label": "x", "pos": "150,140", "width": "0.5", "height": "0.5", "style": "invis"}],
            edges=LAYOUT["edges"] + [{"tail": 1, "head": 3, "style": "invis", "pos": "e,150,40 60,90"}])
        items = to_shapes(layout)["items"]
        self.assertEqual(sum(i["type"] == "frame" for i in items), 1)  # the cluster only
        self.assertNotIn("_n4", [i.get("id") for i in items])
        self.assertEqual(sum(i["type"] == "arrow" for i in items), 2)

    def test_two_arrows_between_the_same_boxes_take_different_ways(self):
        from drawsmith.shapes import _box, _route

        pair = {"bb": "0,0,300,80", "directed": True, "objects": [
            {"_gvid": 0, "name": "a", "label": "送信", "pos": "40,40", "width": "1", "height": "0.5", "shape": "box"},
            {"_gvid": 1, "name": "b", "label": "受信", "pos": "260,40", "width": "1", "height": "0.5", "shape": "box"}],
            "edges": [{"tail": 0, "head": 1, "label": "要求", "pos": "e,224,45 76,45"},
                      {"tail": 1, "head": 0, "label": "応答", "pos": "e,76,35 224,35"}]}
        items = to_shapes(pair)["items"]
        boxes = {i["id"]: _box(i, i["x"], i["y"], i["w"], i["h"], None) for i in items if "w" in i}
        paths = [sorted(map(tuple, _route(a, boxes[a["from"]], boxes[a["to"]]))) for a in items if a["type"] == "arrow"]
        self.assertNotEqual(paths[0], paths[1])

    def test_a_loop_and_extra_labels_are_said(self):
        from drawsmith.graphviz_shapes import convert

        loop = dict(LAYOUT, edges=[{"tail": 1, "head": 1, "pos": "e,60,110 70,110"}])
        with self.assertRaises(Unsupported):
            to_shapes(loop)
        tails = dict(LAYOUT, edges=[dict(LAYOUT["edges"][0], taillabel="出")], label="全体", labelloc="t")
        document, notes = convert(tails)
        self.assertTrue(any("taillabel" in n for n in notes))
        self.assertIn("全体", [i.get("text") for i in document["items"] if i["type"] == "text"])

    def test_an_arrow_does_not_cross_a_box_between_its_ends(self):
        from drawsmith.shapes import _box, _rect, _route, _segment_hits_rect, _shrink

        # Three in a row: a straight line from the first to the last would cross the middle one.
        row = {"bb": "0,0,400,60", "directed": True, "objects": [
            {"_gvid": n, "name": name, "label": name, "pos": f"{50 + 150 * n},30", "width": "1", "height": "0.5", "shape": "box"}
            for n, name in enumerate(("a", "b", "c"))],
            "edges": [{"tail": 0, "head": 2, "pos": "e,364,30 86,30 200,60 300,60 354,35"}]}
        items = to_shapes(row)["items"]
        boxes = {i["id"]: _box(i, i["x"], i["y"], i["w"], i["h"], None) for i in items if "x" in i}
        arrow = next(i for i in items if i["type"] == "arrow")
        points = _route(arrow, boxes[arrow["from"]], boxes[arrow["to"]])
        middle = _shrink(_rect(boxes["_n1"]), 2)
        self.assertFalse(any(_segment_hits_rect(p, q, middle) for p, q in zip(points, points[1:])), arrow)


@unittest.skipIf(GraphvizAdapter().missing() or not HAVE_PPTX, "Graphviz か python-pptx がない")
class SlideTest(TempDirCase):
    def test_the_slide_holds_connectors_glued_to_boxes(self):
        src = self.write("構成.dot", 'digraph { rankdir=LR; a [label="画面"]; b [label="API"]; a -> b [label="HTTPS"]; }')
        result = render(src, formats=["pptx"])
        self.assertTrue(result.ok, result.errors)
        with zipfile.ZipFile(self.dir / "構成.pptx") as z:
            slide = z.read("ppt/slides/slide1.xml").decode("utf-8")
            media = [n for n in z.namelist() if n.startswith("ppt/media/")]
        self.assertIn("<p:cxnSp>", slide)
        self.assertIn("stCxn", slide)  # moving a box takes its arrow along
        self.assertIn("画面", slide)
        self.assertEqual(media, [])  # no picture
        self.assertNotIn("PPTX_AS_PICTURE", [n.code for n in result.notes])

    def test_fit_measures_the_slide_of_boxes(self):
        src = self.write("構成.dot", 'digraph { a [label="画面"]; b [label="API"]; a -> b; }')
        result = render(src, formats=["pptx"], fit="slide")
        self.assertEqual([f["file"] for f in result.fit], ["構成.pptx"])  # the SVG was not asked for
        self.assertIsNotNone(result.fit[0]["body_pt"])

    def test_an_html_label_is_placed_as_a_picture_with_a_note(self):
        src = self.write("表.dot", "digraph { a [label=<<b>太字</b>>]; a -> b; }")
        result = render(src, formats=["pptx"])
        self.assertTrue(result.ok, result.errors)
        self.assertIn("PPTX_AS_PICTURE", [n.code for n in result.notes])
        self.assertNotIn("PPTX_AS_PICTURE", [w.code for w in result.warnings])  # nothing to fix: --strict passes
        with zipfile.ZipFile(self.dir / "表.pptx") as z:
            self.assertTrue(any(n.endswith(".svg") for n in z.namelist()))


if __name__ == "__main__":
    unittest.main()

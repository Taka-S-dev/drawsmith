"""--format pptx for the engines that draw pictures (Mermaid, PlantUML, Graphviz,
matplotlib): one slide holding the figure as a picture in the form PowerPoint writes
for an inserted SVG (the PNG as the blip, the SVG named by Office's extension), with
alt text, sized to the slide or to a deck's content area."""

import re
import unittest
import zipfile

from helpers import TempDirCase

from drawsmith import render
from drawsmith.adapters.graphviz import GraphvizAdapter
from drawsmith.verify import verify

try:
    import pptx  # noqa: F401

    HAVE_PPTX = True
except ImportError:
    HAVE_PPTX = False

# An HTML-like label has no box to stand for it, so this Graphviz figure is placed as a
# picture (one without becomes boxes and arrows: test_graphviz_shapes.py).
DOT = 'digraph { rankdir=LR; node [shape=box]; 受付 [label=<受付>]; 受付 -> 審査 [label="書類"]; 審査 -> 承認; }'


@unittest.skipIf(GraphvizAdapter().missing() or not HAVE_PPTX, "Graphviz か python-pptx がない")
class PictureSlideTest(TempDirCase):
    def slide_xml(self, name: str) -> tuple[str, list[str], str]:
        with zipfile.ZipFile(self.dir / name) as z:
            slide = next(n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n))
            return z.read(slide).decode("utf-8"), z.namelist(), z.read("[Content_Types].xml").decode("utf-8")

    def test_the_svg_with_its_png_and_alt_text(self):
        src = self.write("流れ.dot", DOT)
        result = render(src, formats=["pptx"])
        self.assertTrue(result.ok, result.errors)
        # Only what was asked is left: the SVG and the PNG went into the slide.
        self.assertEqual(sorted(p.name for p in self.dir.iterdir() if p.suffix in (".svg", ".png", ".pptx")), ["流れ.pptx"])
        xml, names, types = self.slide_xml("流れ.pptx")
        self.assertIn("{96DAC541-7B7A-43D3-8B79-37D633B846F1}", xml)
        self.assertRegex(xml, r"<asvg:svgBlip [^>]*r:embed=")
        self.assertTrue(any(n.endswith(".svg") for n in names) and any(n.endswith(".png") for n in names))
        self.assertIn("image/svg+xml", types)
        self.assertRegex(xml, r'descr="図：[^"]*受付[^"]*審査')
        self.assertTrue(verify(src)["ok"])

    def test_it_fills_the_slide_and_keeps_its_proportions(self):
        from pptx import Presentation

        src = self.write("流れ.dot", DOT)
        render(src, formats=["svg", "png", "pptx"])
        deck = Presentation(str(self.dir / "流れ.pptx"))
        picture = deck.slides[0].shapes[0]
        from PIL import Image

        with Image.open(self.dir / "流れ.png") as image:
            ratio = image.size[0] / image.size[1]
        self.assertAlmostEqual(picture.width / picture.height, ratio, places=2)
        margin = 457200
        self.assertTrue(picture.width >= deck.slide_width - 2 * margin - 2 or picture.height >= deck.slide_height - 2 * margin - 2)

    def test_a_deck_places_it_in_the_deck_body(self):
        from pptx import Presentation

        deck = Presentation()  # 4:3, with a title-and-content layout
        deck.save(str(self.dir / "資料.pptx"))
        body = next(p for p in deck.slide_layouts[1].placeholders if p.placeholder_format.idx == 1)
        src = self.write("流れ.dot", DOT)
        self.assertTrue(render(src, formats=["pptx"], theme=str(self.dir / "資料.pptx")).ok)
        picture = Presentation(str(self.dir / "流れ.pptx")).slides[0].shapes[0]
        self.assertGreaterEqual(picture.left, body.left - 1)
        self.assertGreaterEqual(picture.top, body.top - 1)
        self.assertLessEqual(picture.left + picture.width, body.left + body.width + 1)


if __name__ == "__main__":
    unittest.main()

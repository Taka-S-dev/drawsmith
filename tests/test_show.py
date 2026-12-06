import unittest
from unittest import mock

from helpers import TempDirCase

from drawsmith import environment
from drawsmith.show import build_gallery, image_for, source_for, svg_natural_width


class NaturalWidthTest(unittest.TestCase):
    def test_px(self):
        self.assertEqual(svg_natural_width(b'<svg width="152px" height="10px">'), 152)

    def test_pt(self):
        self.assertEqual(svg_natural_width(b'<svg width="72pt" height="10pt">'), 96)

    def test_percent_uses_viewbox(self):
        self.assertEqual(svg_natural_width(b'<svg width="100%" viewBox="4.5 4 184 410">'), 184)

    def test_xml_prolog_and_newlines(self):
        data = b'<?xml version="1.0"?>\n<!DOCTYPE svg>\n<svg\n width="30pt"\n height="1pt">'
        self.assertEqual(svg_natural_width(data), 40)

    def test_none(self):
        self.assertIsNone(svg_natural_width(b"not svg"))


class GalleryTest(TempDirCase):
    def test_finds_pictures_and_sources(self):
        self.write("図.dot", "digraph { a }")
        self.write("図.svg", '<svg width="10px" height="10px"></svg>')
        self.write("計測.py", "...")
        self.write("計測-2.svg", '<svg width="10px" height="10px"></svg>')
        self.assertEqual(image_for(self.dir / "図.dot"), self.dir / "図.svg")
        self.assertEqual(source_for(self.dir / "図.svg"), self.dir / "図.dot")
        self.assertEqual(source_for(self.dir / "計測-2.svg"), self.dir / "計測.py")
        self.assertIsNone(image_for(self.dir / "計測.py"))

    def test_page(self):
        self.write("図.dot", 'digraph { a [label="<b>"] }')
        svg = self.write("図.svg", '<svg width="120px" height="10px"></svg>')
        out = build_gallery([svg], self.dir / "figures.html", title="見出し")
        page = out.read_text(encoding="utf-8")
        self.assertIn("<title>見出し</title>", page)
        self.assertIn('style="width: 120px"', page)
        self.assertIn("data:image/svg+xml;base64,", page)
        self.assertIn("&lt;b&gt;", page)  # source text is escaped
        self.assertNotIn('src="file:', page)


class FontsTest(unittest.TestCase):
    def test_first_installed(self):
        names = frozenset({"meiryo", "yu gothic regular", "arial"})
        with mock.patch.object(environment, "installed_font_families", return_value=names):
            self.assertEqual(environment.first_installed_font(("Yu Gothic", "Meiryo")), "Yu Gothic")
            self.assertEqual(environment.first_installed_font(("Hiragino Sans", "Meiryo")), "Meiryo")
            self.assertIsNone(environment.first_installed_font(("Hiragino Sans",)))

    def test_unknown_when_not_listed(self):
        with mock.patch.object(environment, "installed_font_families", return_value=None):
            self.assertIsNone(environment.first_installed_font(("Yu Gothic",)))


if __name__ == "__main__":
    unittest.main()

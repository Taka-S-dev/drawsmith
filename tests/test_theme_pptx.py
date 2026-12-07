"""Deck themes, .pptx output, and the clearer messages asked for after real use."""

import json
import re
import unittest
import zipfile
from pathlib import Path

from helpers import TempDirCase

from drawsmith import render, render_many
from drawsmith.adapters.graphviz import GraphvizAdapter
from drawsmith.adapters.mermaid import MermaidAdapter
from drawsmith.adapters.mpl import MatplotlibAdapter
from drawsmith.adapters.plantuml import PlantUmlAdapter
from drawsmith.shapes import build
from drawsmith.theme import ThemeError, load

try:
    import pptx  # noqa: F401

    HAVE_PPTX = True
except ImportError:
    HAVE_PPTX = False

NAVY, BLUE, ORANGE = "1F3864", "2E75B6", "ED7D31"


def make_deck(path: Path, ea_font: str = "Meiryo") -> Path:
    """A deck whose theme is navy / blue / orange, built from python-pptx's default."""
    from pptx import Presentation

    base = path.with_name("base-" + path.name)
    Presentation().save(base)
    colors = {"dk1": "1A1A1A", "lt1": "FFFFFF", "dk2": "1F2A44", "lt2": "E8ECF2",
              "accent1": NAVY, "accent2": BLUE, "accent3": ORANGE}
    with zipfile.ZipFile(base) as zin, zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if re.match(r"ppt/theme/theme\d+\.xml$", item.filename):
                text = data.decode("utf-8")
                for slot, value in colors.items():
                    text = re.sub(rf"(<a:{slot}>).*?(</a:{slot}>)", rf'\g<1><a:srgbClr val="{value}"/>\g<2>', text, count=1, flags=re.S)
                text = re.sub(r'(<a:minorFont>.*?<a:ea typeface=")[^"]*(")', rf"\g<1>{ea_font}\g<2>", text, count=1, flags=re.S)
                data = text.encode("utf-8")
            zout.writestr(item, data)
    base.unlink()
    return path


@unittest.skipIf(not HAVE_PPTX, "python-pptx がない")
class ThemeLoadTest(TempDirCase):
    def test_from_deck(self):
        palette = load(str(make_deck(self.dir / "資料.pptx")))
        self.assertEqual(palette.colors["accent1"], "#" + NAVY)
        self.assertEqual(palette.colors["accent3"], "#" + ORANGE)
        self.assertEqual(palette.font, "Meiryo")

    def test_from_template(self):
        deck = make_deck(self.dir / "資料.pptx")
        potx = self.dir / "ひな形.potx"
        potx.write_bytes(deck.read_bytes())
        self.assertEqual(load(str(potx)).colors["accent2"], "#" + BLUE)

    def test_from_json_fills_missing_slots(self):
        path = self.write("色.json", json.dumps({"colors": {"accent1": "#123456"}, "font": "Meiryo"}))
        palette = load(str(path))
        self.assertEqual(palette.colors["accent1"], "#123456")
        self.assertIn("accent6", palette.colors)

    def test_bad_json(self):
        path = self.write("色.json", json.dumps({"colors": {"accent9": "#123456"}}))
        with self.assertRaises(ThemeError):
            load(str(path))

    def test_dtd_refused(self):
        # Office parts never carry a DTD; one in a deck is refused unparsed.
        deck = make_deck(self.dir / "資料.pptx")
        evil = self.dir / "evil.pptx"
        with zipfile.ZipFile(deck) as zin, zipfile.ZipFile(evil, "w") as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == "ppt/theme/theme1.xml":
                    data = data.replace(b"?>", b'?><!DOCTYPE x [<!ENTITY a "aaaa">]>', 1)
                zout.writestr(item, data)
        with self.assertRaises(ThemeError) as ctx:
            load(str(evil))
        self.assertIn("DTD", str(ctx.exception))

    def test_unknown_theme_is_an_error(self):
        src = self.write("図.shapes.json", '{"items": [{"type": "rect", "x": 0, "y": 0}]}')
        result = render(src, formats=["svg"], theme=str(self.dir / "ない.pptx"))
        self.assertFalse(result.ok)
        self.assertIn("ない", result.errors[0].message)


@unittest.skipIf(not HAVE_PPTX, "python-pptx がない")
class ThemeAppliedTest(TempDirCase):
    def setUp(self):
        super().setUp()
        self.deck = str(make_deck(self.dir / "資料.pptx"))

    def test_shapes(self):
        src = self.write("図.shapes.json", '{"items": [{"type": "rect", "x": 0, "y": 0, "style": "primary", "text": "箱"}]}')
        render(src, formats=["svg"], theme=self.deck)
        svg = (self.dir / "図.svg").read_text(encoding="utf-8")
        self.assertIn("#" + NAVY, svg)
        self.assertIn("Meiryo", svg)

    def test_theme_change_redraws(self):
        src = self.write("図.shapes.json", '{"items": [{"type": "rect", "x": 0, "y": 0}]}')
        render(src, formats=["svg"])
        self.assertFalse(render(src, formats=["svg"], theme=self.deck).cached)
        self.assertTrue(render(src, formats=["svg"], theme=self.deck).cached)

    @unittest.skipIf(MermaidAdapter().missing(), "mermaid-cli がない")
    def test_mermaid(self):
        src = self.write("図.mmd", "flowchart TD\n  A[開始] --> B[終了]\n")
        render(src, formats=["svg"], theme=self.deck)
        svg = (self.dir / "図.svg").read_text(encoding="utf-8")
        self.assertIn("#" + NAVY, svg.upper())
        self.assertNotIn("#ECECFF", svg.upper())  # Mermaid's default lilac
        # No accent1-to-accent2 gradient on the outlines (an orange edge on navy
        # boxes with a navy-orange deck), and no drop shadow.
        self.assertNotIn("url(#my-svg-gradient)", svg)
        self.assertNotIn("drop-shadow( 1px 2px", svg)

    @unittest.skipIf(GraphvizAdapter().missing(), "Graphviz がない")
    def test_graphviz(self):
        src = self.write("図.dot", "digraph { a -> b }")
        render(src, formats=["svg"], theme=self.deck)
        self.assertIn("#" + NAVY.lower(), (self.dir / "図.svg").read_text(encoding="utf-8").lower())

    @unittest.skipIf(PlantUmlAdapter().missing(), "PlantUML がない")
    def test_plantuml(self):
        src = self.write("図.puml", "@startuml\nclass 注文\n@enduml\n")
        render(src, formats=["svg"], theme=self.deck)
        self.assertIn("#" + NAVY, (self.dir / "図.svg").read_text(encoding="utf-8").upper())

    @unittest.skipIf(MatplotlibAdapter().missing(), "matplotlib がない")
    def test_matplotlib(self):
        src = self.write("図.py", "import matplotlib.pyplot as plt\nplt.plot([1, 2, 3])\n")
        render(src, formats=["svg"], theme=self.deck, allow_scripts=True, isolated=False)
        self.assertIn("#" + NAVY.lower(), (self.dir / "図.svg").read_text(encoding="utf-8").lower())

    @unittest.skipIf(MatplotlibAdapter().missing(), "matplotlib がない")
    def test_matplotlib_seventh_line_differs(self):
        # Six accents: the seventh line takes accent 1 again, so it gets a dashed line.
        script = (
            "import json\n"
            "import matplotlib.pyplot as plt\n"
            "lines = [plt.plot([0, 1], [k, k])[0] for k in range(8)]\n"
            "with open('styles.json', 'w') as f:\n"
            "    json.dump([[l.get_color(), l.get_linestyle()] for l in lines], f)\n"
        )
        src = self.write("図.py", script)
        result = render(src, formats=["svg"], theme=self.deck, allow_scripts=True, isolated=False)
        self.assertTrue(result.ok, result.errors)
        styles = json.loads((self.dir / "styles.json").read_text())
        self.assertEqual(styles[0][0].upper(), styles[6][0].upper())
        self.assertNotEqual(styles[0][1], styles[6][1])
        self.assertEqual(len({tuple(s) for s in styles}), 8)


FIGURE = {
    "items": [
        {"id": "a", "type": "rect", "x": 0, "y": 0, "text": "画面"},
        {"id": "b", "type": "ellipse", "at": {"right_of": "a", "gap": 120}, "text": "API", "style": "primary"},
        {"id": "c", "type": "cylinder", "at": {"below": "b", "gap": 80, "dx": 160}, "text": "DB", "style": "danger"},
        {"type": "arrow", "from": "a", "to": "b", "label": "HTTPS"},
        {"type": "arrow", "from": "b", "to": "c", "route": "elbow"},
        {"type": "frame", "contains": ["b", "c"], "label": "社内"},
        {"type": "path", "closed": True, "smooth": True, "fill": "#EEEEEE",
         "points": [[-40, 160], [40, 140], [80, 200], [0, 230]]},
        {"type": "text", "x": -20, "y": 260, "text": "メモ"},
    ]
}


@unittest.skipIf(not HAVE_PPTX, "python-pptx がない")
class PptxTest(TempDirCase):
    def slide_xml(self, path: Path) -> str:
        with zipfile.ZipFile(path) as z:
            slides = [n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)]
            self.assertEqual(len(slides), 1)
            return z.read(slides[0]).decode("utf-8")

    def test_shapes_group_and_glue(self):
        src = self.write("構成.shapes.json", json.dumps(FIGURE, ensure_ascii=False))
        result = render(src, formats=["svg", "pptx"])
        self.assertTrue(result.ok, result.errors)
        xml = self.slide_xml(self.dir / "構成.pptx")
        self.assertIn('name="図: 構成"', xml)
        ids = dict(re.findall(r'<p:cNvPr id="(\d+)" name="([^"]+)"', xml))
        glued = re.findall(r'<a:(?:stCxn|endCxn) id="(\d+)" idx="(\d+)"', xml)
        self.assertEqual(len(glued), 4)  # both ends of both arrows
        for shape_id, _ in glued:
            self.assertTrue(ids[shape_id].startswith("箱: "))
        # The ellipse has eight sites: in from its left (2), out from its right (6).
        # On a rectangle those sides would be 1 and 3.
        ellipse = next(i for i, name in ids.items() if name == "箱: b")
        self.assertEqual(sorted(site for shape_id, site in glued if shape_id == ellipse), ["2", "6"])
        self.assertIn('prst="bentConnector3"', xml)
        self.assertIn('<a:tailEnd type="triangle"', xml)

    def test_theme_colours_and_fonts(self):
        src = self.write("構成.shapes.json", json.dumps(FIGURE, ensure_ascii=False))
        render(src, formats=["pptx"])
        xml = self.slide_xml(self.dir / "構成.pptx")
        self.assertIn('<a:schemeClr val="accent1">', xml)  # primary
        self.assertIn('<a:srgbClr val="D93025"', xml)  # danger keeps its red
        self.assertNotIn("<a:latin typeface", xml)  # no font named: the deck's theme fonts apply
        self.assertIn("<a:effectLst/>", xml)  # no theme shadow

    def test_made_from_the_theme_deck(self):
        deck = make_deck(self.dir / "資料.pptx")
        src = self.write("構成.shapes.json", json.dumps(FIGURE, ensure_ascii=False))
        render(src, formats=["pptx"], theme=str(deck))
        self.slide_xml(self.dir / "構成.pptx")  # exactly one slide
        with zipfile.ZipFile(self.dir / "構成.pptx") as z:
            theme = z.read("ppt/theme/theme1.xml").decode("utf-8")
        self.assertIn(NAVY, theme)

    @unittest.skipIf(GraphvizAdapter().missing(), "Graphviz がない")
    def test_mixed_batch_with_pptx(self):
        # An engine that draws pictures gives a slide holding its picture; shapes give shapes.
        dot = self.write("図.dot", "digraph { a }")
        shapes = self.write("構成.shapes.json", json.dumps(FIGURE, ensure_ascii=False))
        dot_result, shapes_result = render_many([dot, shapes], formats=["svg", "png", "pptx"])
        self.assertTrue(dot_result.ok, dot_result.errors)
        self.assertTrue(all((self.dir / f"図.{kind}").is_file() for kind in ("svg", "png", "pptx")))
        self.assertEqual([n.code for n in dot_result.notes], [])
        self.assertTrue(shapes_result.ok, shapes_result.errors)
        self.assertTrue((self.dir / "構成.pptx").is_file())


class LabelCrossedByLineTest(unittest.TestCase):
    def test_other_line_through_label(self):
        items = [
            {"id": "a", "type": "rect", "x": 0, "y": 0},
            {"id": "b", "type": "rect", "x": 300, "y": 0},
            {"id": "c", "type": "rect", "x": 150, "y": -150},
            {"id": "d", "type": "rect", "x": 150, "y": 150},
            {"type": "arrow", "from": "a", "to": "b", "label": "候補"},
            {"type": "arrow", "from": "c", "to": "d"},
        ]
        warnings = [d.message for d in build(json.dumps({"items": items}, ensure_ascii=False), "f").warnings]
        self.assertTrue(any("別の線（c → d" in w for w in warnings), warnings)

    def test_own_label_is_fine(self):
        items = [
            {"id": "a", "type": "rect", "x": 0, "y": 0},
            {"id": "b", "type": "rect", "x": 300, "y": 0},
            {"type": "arrow", "from": "a", "to": "b", "label": "候補"},
        ]
        self.assertEqual(build(json.dumps({"items": items}, ensure_ascii=False), "f").warnings, [])


@unittest.skipIf(MermaidAdapter().missing(), "mermaid-cli がない")
class MermaidHintTest(TempDirCase):
    def test_unclosed_brackets_point_at_the_line(self):
        cases = {
            "brace.mmd": ("flowchart TD\n  A{在庫あり？ --> B[出荷]\n  B --> C[完了]\n", 2, "「{」が閉じていない"),
            "paren.mmd": ("flowchart TD\n  A(開始 --> B\n", 2, "「(」が閉じていない"),
            "pipe.mmd": ("flowchart TD\n  A -->|はい B\n", 2, "「|」が閉じていない"),
            "quoted.mmd": ('flowchart TD\n  A["比較 (a[i] > b)"] --> B\n  B --> C{判定\n  C --> D\n', 3, "「{」が閉じていない"),
            "seq.mmd": ("sequenceDiagram\n  A->>B: hi\n  B-->>\n", 3, "行が途中で終わっている"),
        }
        files = [self.write(name, text) for name, (text, _, _) in cases.items()]
        for (name, (_, line, fragment)), result in zip(cases.items(), render_many(files, formats=["svg"])):
            with self.subTest(name=name):
                self.assertEqual(result.errors[0].line, line)
                self.assertIn(fragment, result.errors[0].message)


@unittest.skipIf(MatplotlibAdapter().missing(), "matplotlib がない")
class ScriptNotesTest(TempDirCase):
    def test_script_warnings_marked(self):
        self.write("d.csv", "1,2\n2,4\n")
        src = self.write(
            "図.py",
            "import warnings\nimport matplotlib.pyplot as plt\nwarnings.warn('script side')\nplt.plot([1, 2])\nplt.title('\\U0001F600')\n",
        )
        result = render(src, formats=["svg"], allow_scripts=True, isolated=False)
        messages = [d.message for d in result.warnings]
        self.assertTrue(any(m.startswith("スクリプトの注意") and "script side" in m for m in messages), messages)
        self.assertTrue(any(m.startswith("Glyph") for m in messages), messages)


if __name__ == "__main__":
    unittest.main()

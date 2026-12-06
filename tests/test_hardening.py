"""Regression tests for the problems a review found: each one must stay fixed."""

import json
import pathlib
import re
import importlib.machinery
import sys
import unittest
from unittest import mock

from helpers import SRC, TempDirCase

from drawsmith import render, render_many
from drawsmith.adapters.graphviz import GraphvizAdapter
from drawsmith.adapters.mermaid import MermaidAdapter
from drawsmith.adapters.mpl import MatplotlibAdapter
from drawsmith.adapters.plantuml import PlantUmlAdapter
from drawsmith.guard import problems
from drawsmith.shapes import ShapesError, _path_bounds, build, item_lines

# A small real PNG: what a diagram must never manage to pull into its output.
SECRET_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\rIDATx\x9cc\xf8\xcf\xc0\xf0\x1f\x00\x05\x00\x01\xff\x89\x99=\x1d\x00\x00\x00\x00IEND\xaeB`\x82"
)


class GuardTest(unittest.TestCase):
    def test_blocks_loading(self):
        cases = {
            b'<?xml-stylesheet href="http://x/y.css"?><svg/>': "xml-stylesheet",
            b"<svg><style>@import url(http://x/y.css);</style></svg>": "@import",
            b'<svg><rect fill="url(http://x/p.png)"/></svg>': "url(",
            b"<svg><script>alert(1)</script></svg>": "script",
            b'<svg><rect onclick="alert(1)"/></svg>': "on...=",
            b"<svg><foreignObject/></svg>": "foreignObject",
            b'<svg><image xlink:href="C:/secret.png"/></svg>': "画像",
            b'<svg><use href="other.svg#a"/></svg>': "画像",
        }
        for svg, fragment in cases.items():
            with self.subTest(svg=svg):
                found = problems(svg)
                self.assertTrue(found, svg)
                self.assertTrue(any(fragment in f for f in found), found)

    def test_links_that_run_or_open_files_are_refused(self):
        for href in ("javascript:alert(1)", "java\tscript:alert(1)", " JavaScript:alert(1)", "file:///C:/Windows/win.ini",
                     "data:text/html,x", "other.svg", "vbscript:x"):
            for svg in (f'<svg><a href="{href}"><text>x</text></a></svg>'.encode(),
                        f'<svg xmlns:xlink="http://www.w3.org/1999/xlink"><a xlink:href="{href}"/></svg>'.encode(),
                        f'<svg><a href="{href}"><text>x</svg>'.encode()):  # malformed: read with patterns
                with self.subTest(svg=svg):
                    self.assertTrue(any("リンク" in f for f in problems(svg)), svg)

    def test_web_mail_and_inner_links_are_allowed(self):
        for href in ("https://example.com/x", "http://example.com", "mailto:x@example.com", "#node1", "#", ""):
            with self.subTest(href=href):
                self.assertEqual(problems(f'<svg><a href="{href}"><text>x</text></a></svg>'.encode()), [])

    def test_allows_self_contained(self):
        svg = (
            b'<svg><defs><marker id="m"/></defs><path marker-end="url(#m)"/>'
            b'<image href="data:image/png;base64,AAAA"/><use xlink:href="#m"/>'
            b"<text>url(http://example.com) online = 3 @import</text></svg>"
        )
        self.assertEqual(problems(svg), [])


@unittest.skipIf(GraphvizAdapter().missing(), "Graphviz がない")
class GraphvizFileReadingTest(TempDirCase):
    def setUp(self):
        super().setUp()
        self.secret = self.dir / "secret.png"
        self.secret.write_bytes(SECRET_PNG)
        self.path = self.secret.as_posix()

    def assert_refused(self, name: str, source: str, formats=("svg", "png")):
        src = self.write(name, source)
        result = render(src, formats=list(formats))
        self.assertFalse(result.ok, name)
        stem = name.rsplit(".", 1)[0]
        for fmt in ("svg", "png"):
            self.assertFalse((self.dir / f"{stem}.{fmt}").exists(), f"{name} wrote {fmt}")
        return result

    def test_spellings(self):
        p = self.path
        cases = {
            "plain.dot": f'digraph {{ a [image="{p}"] }}',
            "quoted.dot": f'digraph {{ a ["image"="{p}"] }}',
            "html.dot": f'digraph {{ a [shape=none label=<<TABLE><TR><TD><IMG SRC="{p}"/></TD></TR></TABLE>>] }}',
            "multiline.dot": f'digraph {{ a [label="x\n" image="{p}"] }}',
            "split.dot": f'digraph {{ a [image\n="{p}"] }}',
            "concat.dot": f'digraph {{ a ["ima" + "ge"="{p}"] }}',
            "style.dot": 'digraph { stylesheet="http://example.invalid/x.css"; a }',
        }
        for name, source in cases.items():
            with self.subTest(name=name):
                self.assert_refused(name, source)

    def test_png_only_is_checked_too(self):
        # No SVG asked for, but dot's SVG is still examined before the PNG is made.
        self.assert_refused("concat.dot", f'digraph {{ a ["ima" + "ge"="{self.path}"] }}', formats=("png",))

    def test_line_of_source_check(self):
        result = self.assert_refused("split.dot", f'digraph {{\n  a\n  b [image\n="{self.path}"]\n}}')
        self.assertEqual(result.errors[0].line, 3)


@unittest.skipIf(PlantUmlAdapter().missing(), "PlantUML がない")
class PlantUmlFileReadingTest(TempDirCase):
    def test_startdot_refused(self):
        (self.dir / "secret.png").write_bytes(SECRET_PNG)
        src = self.write("図.puml", f'@startdot\ndigraph G {{\n  a [image="{(self.dir / "secret.png").as_posix()}"]\n}}\n@enddot\n')
        result = render(src)
        self.assertFalse(result.ok)
        self.assertEqual(result.errors[0].line, 1)
        self.assertIn("@startdot", result.errors[0].message)
        self.assertFalse((self.dir / "図.png").exists())

    def test_class_diagram_without_graphviz(self):
        # Laid out by Smetana inside the jar; no outside dot is ever started.
        src = self.write("クラス.puml", "@startuml\nclass 注文\nclass 明細\n注文 *-- 明細\n@enduml\n")
        result = render(src, formats=["svg"])
        self.assertTrue(result.ok, result.errors)
        self.assertIn("注文", (self.dir / "クラス.svg").read_text(encoding="utf-8"))

    def test_two_diagrams_in_one_file(self):
        src = self.write("図.puml", "@startuml\nA -> B\n@enduml\n\n@startuml\nC -> D\n@enduml\n")
        result = render(src, formats=["svg"])
        self.assertFalse(result.ok)
        self.assertEqual(result.errors[0].line, 5)


@unittest.skipIf(MermaidAdapter().missing(), "mermaid-cli がない")
class MermaidLineTest(TempDirCase):
    def test_lines_after_removed_parts(self):
        bad = "sequenceDiagram\n  A->>B: hi\n  B-->>\n"
        cases = {
            "front.mmd": ("---\ntitle: x\nconfig:\n  theme: forest\n---\n" + bad, 8),
            "front_blank.mmd": ("---\ntitle: x\n---\n\n\n" + bad, 8),
            "init.mmd": ('%%{init: {"theme":"forest"}}%%\n' + bad, 4),
            "init_blank.mmd": ('%%{init: {"theme":"forest"}}%%\n\n' + bad, 5),
            "lead.mmd": ("\n\n" + bad, 5),
            "both.mmd": ('---\ntitle: x\n---\n%%{init: {"theme":"forest"}}%%\n\n' + bad, 8),
            "plain.mmd": (bad, 3),
        }
        files = [self.write(name, text) for name, (text, _) in cases.items()]
        results = render_many(files, formats=["svg"])
        for (name, (_, line)), result in zip(cases.items(), results):
            with self.subTest(name=name):
                self.assertEqual(result.errors[0].line, line)


@unittest.skipIf(GraphvizAdapter().missing(), "Graphviz がない")
class CollisionTest(TempDirCase):
    def test_same_output_name(self):
        dot = self.write("x.dot", "digraph { a }")
        shapes = self.write("x.shapes.json", '{"items": [{"type": "rect", "x": 0, "y": 0}]}')
        results = render_many([dot, shapes], formats=["svg"])
        self.assertTrue(results[0].ok)
        self.assertFalse(results[1].ok)
        self.assertIn("同じになる", results[1].errors[0].message)
        self.assertIn("graph", (self.dir / "x.svg").read_text(encoding="utf-8"))  # the first one's drawing


class IsolationTest(TempDirCase):
    @unittest.skipIf(GraphvizAdapter().missing(), "Graphviz がない")
    def test_unexpected_error_stays_with_its_file(self):
        good = self.write("good.dot", "digraph { a }")
        bad = self.write("bad.shapes.json", '{"items": [{"type": "rect", "x": 0, "y": 0}]}')
        with mock.patch("drawsmith.adapters.shapes.build", side_effect=RuntimeError("boom")):
            results = render_many([good, bad], formats=["svg"])
        self.assertTrue(results[0].ok)
        self.assertFalse(results[1].ok)
        self.assertIn("RuntimeError", results[1].errors[0].message)

    def test_bad_shapes_input_is_an_error_not_a_crash(self):
        cases = {
            "canvas_text": '{"canvas": "big", "items": [{"type": "rect", "x": 0, "y": 0}]}',
            "canvas_width": '{"canvas": {"width": "a", "height": 5}, "items": [{"type": "rect", "x": 0, "y": 0}]}',
            "contains_list": '{"items": [{"id": "a", "type": "rect", "x": 0, "y": 0}, {"type": "frame", "contains": [["a"]]}]}',
            "at_list": '{"items": [{"id": "a", "type": "rect", "x": 0, "y": 0}, {"type": "rect", "at": {"right_of": ["a"]}}]}',
            "zero_w": '{"items": [{"id": "a", "type": "ellipse", "x": 0, "y": 0, "w": 0}]}',
            "nan": '{"items": [{"type": "rect", "x": NaN, "y": 0}]}',
            "infinity": '{"items": [{"type": "rect", "x": Infinity, "y": 0}]}',
            "bool": '{"items": [{"type": "rect", "x": true, "y": 0}]}',
            "style_list": '{"items": [{"type": "rect", "x": 0, "y": 0, "style": ["a"]}]}',
            "point_nan": '{"items": [{"type": "path", "points": [[0, 0], [NaN, 1]]}]}',
        }
        for name, text in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(ShapesError):
                    build(text, "f")


class PathBoundsTest(unittest.TestCase):
    def test_relative(self):
        self.assertEqual(_path_bounds("M 500 0 l 1000 0"), [(500, 0, 1500, 0)])

    def test_arc_over_the_top(self):
        [(x0, y0, x1, y1)] = _path_bounds("M 0 0 A 50 50 0 0 1 400 0")
        self.assertAlmostEqual(y0, -200, places=3)  # radii grown to fit: a half circle above
        self.assertEqual((x0, x1, y1), (0, 400, 0))

    def test_close_and_move(self):
        self.assertEqual(_path_bounds("M10 10 h 20 v 30 z m 5 5 l 1 1"), [(10, 10, 30, 40)])

    def test_not_cropped(self):
        d = build('{"items": [{"type": "path", "d": "M 500 0 l 1000 0"}]}', "f")
        self.assertGreaterEqual(d.width, 1000)


class ItemLinesTest(unittest.TestCase):
    def test_non_object_items_count(self):
        text = '{\n "items": [\n  "oops",\n  {"type": "rect", "x": 0, "y": 0},\n  {"type": "bogus"}\n ]\n}'
        self.assertEqual(item_lines(text), [3, 4, 5])
        with self.assertRaises(ShapesError) as ctx:
            build(text, "f")
        self.assertEqual([d.line for d in ctx.exception.diagnostics], [3, 5])


@unittest.skipIf(MatplotlibAdapter().missing(), "matplotlib がない")
class ScriptImportTest(TempDirCase):
    def test_module_next_to_script(self):
        self.write("helper.py", "VALUES = [1, 3, 2]\n")
        src = self.write("図.py", "import matplotlib.pyplot as plt\nimport helper\nplt.plot(helper.VALUES)\n")
        result = render(src, formats=["svg"], allow_scripts=True, isolated=False)
        self.assertTrue(result.ok, result.errors)


class SourceFilesTest(unittest.TestCase):
    def test_no_control_characters(self):
        # Escapes once turned into real control characters while editing (\b, \f).
        root = pathlib.Path(SRC).parent
        files = [*root.glob("src/**/*.py"), *root.glob("src/**/*.mjs"), *root.glob("tests/*.py"), *root.glob("*.md"), *root.glob("skills/**/*.md")]
        bad = []
        for path in files:
            text = path.read_text(encoding="utf-8")
            if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", text):
                bad.append(str(path))
        self.assertEqual(bad, [])



class PngOnlyGuardTest(TempDirCase):
    def test_png_only_still_checked(self):
        # An engine whose SVG would load something: asking for the PNG alone must
        # not skip the check that looks at the SVG.
        from drawsmith.adapters.shapes import ShapesAdapter

        def leaky(self, src, out_base, options):
            svg = out_base.parent / f"{out_base.name}.svg"
            png = out_base.parent / f"{out_base.name}.png"
            svg.write_text('<svg><image href="C:/secret.png"/></svg>', encoding="utf-8")
            png.write_bytes(b"\x89PNG")
            return [p for p in (svg, png) if p.suffix[1:] in options.formats], []

        src = self.write("図.shapes.json", '{"items": [{"type": "rect", "x": 0, "y": 0}]}')
        with mock.patch.object(ShapesAdapter, "render", leaky):
            result = render(src, formats=["png"])
        self.assertFalse(result.ok)
        self.assertFalse((self.dir / "図.png").exists())
        self.assertFalse((self.dir / "図.svg").exists())

    def test_svg_not_asked_is_removed(self):
        src = self.write("図.shapes.json", '{"items": [{"type": "rect", "x": 0, "y": 0}]}')
        result = render(src, formats=["drawio"])
        self.assertTrue(result.ok, result.errors)
        self.assertEqual([pathlib.Path(p).suffix for p in result.outputs], [".drawio"])
        self.assertFalse((self.dir / "図.svg").exists())


class FontNameTest(TempDirCase):
    def test_theme_font_with_markup_refused(self):
        from drawsmith.theme import ThemeError, load

        path = self.write("色.json", json.dumps({"colors": {"accent1": "#123456"}, "font": 'X;fontColor=#F00" onload="x'}))
        with self.assertRaises(ThemeError):
            load(str(path))

    def test_drawio_style_cannot_be_broken_out_of(self):
        d = build('{"items": [{"type": "rect", "x": 0, "y": 0, "text": "a"}]}', "f", fonts=('Evil";x=1;<b>',))
        import xml.etree.ElementTree as ET

        root = ET.fromstring(d.drawio.split("\n", 1)[1])
        [box] = [c for c in root.iter("mxCell") if c.get("vertex") == "1"]
        self.assertIn("fontFamily=Evilx1b;", box.get("style"))



@unittest.skipIf(MatplotlibAdapter().missing(), "matplotlib がない")
class ScriptFenceTest(TempDirCase):
    """A chart script may draw, read next to itself and write next to itself; nothing else."""

    def setUp(self):
        super().setUp()
        self.inside = self.dir / "図"
        self.inside.mkdir()
        self.outside = self.dir / "よそ"
        self.outside.mkdir()
        (self.outside / "secret.txt").write_text("secret", encoding="utf-8")

    def run_script(self, body: str):
        src = self.inside / "図.py"
        src.write_text("import matplotlib.pyplot as plt\nplt.plot([1, 2])\n" + body, encoding="utf-8")
        return render(src, formats=["svg"], allow_scripts=True, isolated=False)

    def assert_refused(self, body: str, fragment: str):
        result = self.run_script(body)
        self.assertFalse(result.ok, body)
        self.assertIn(fragment, result.errors[0].message)
        self.assertEqual(result.errors[0].line, 3)

    def test_allowed(self):
        (self.inside / "d.csv").write_text("1,2\n", encoding="utf-8")
        result = self.run_script(
            "import numpy\n"
            "with open('d.csv', encoding='utf-8') as f:\n    f.read()\n"
            "with open('memo.txt', 'w') as f:\n    f.write('x')\n"
        )
        self.assertTrue(result.ok, result.errors)
        self.assertTrue((self.inside / "memo.txt").is_file())

    def test_network(self):
        self.assert_refused("import socket\nsocket.getaddrinfo('localhost', 80)\n".replace("import socket\n", "import socket; "), "通信")

    def test_programs(self):
        self.assert_refused("import subprocess; subprocess.run(['python', '--version'])\n", "ほかのプログラム")

    def test_read_outside(self):
        self.assert_refused(f"open({str(self.outside / 'secret.txt')!r}).read()\n", "外のファイルの読み込み")

    def test_list_outside(self):
        self.assert_refused(f"import os; os.listdir({str(self.outside)!r})\n", "一覧の取得")

    def test_write_outside(self):
        target = self.outside / "escape.txt"
        self.assert_refused(f"open({str(target)!r}, 'w').write('x')\n", "外への書き込み")
        self.assertFalse(target.exists())

    def test_emptying_the_fence_tables_changes_nothing(self):
        # The hook decides with what it captured when it was added, not with
        # this module's globals, which a script can reach through its frames.
        result = self.run_script(
            "import sys, subprocess\n"
            "f = sys._getframe()\n"
            "while f is not None:\n"
            "    g = f.f_globals\n"
            "    if '_REFUSED_PREFIXES' in g:\n"
            "        g['_REFUSED_PREFIXES'] = ()\n"
            "        g['_REFUSED'].clear()\n"
            "    f = f.f_back\n"
            "subprocess.run(['python', '--version'])\n"
        )
        self.assertFalse(result.ok)
        self.assertIn("ほかのプログラム", result.errors[0].message)

    def test_replacing_path_functions_and_builtins_changes_nothing(self):
        target = self.outside / "escape.txt"
        result = self.run_script(
            "import os, builtins\n"
            "os.path.realpath = lambda p: os.getcwd()\n"
            "builtins.any = lambda it: True\n"
            f"open({str(target)!r}, 'w').write('x')\n"
        )
        self.assertFalse(result.ok)
        self.assertIn("外への書き込み", result.errors[0].message)
        self.assertFalse(target.exists())

    def test_opening_to_read_with_a_writing_flag_is_a_write(self):
        # O_TRUNC empties a file opened "for reading"; O_TEMPORARY deletes it on close.
        target = self.inside / "隣の図.mmd"  # readable, but not to be written
        target.write_text("keep", encoding="utf-8")
        for flags in ("os.O_RDONLY | os.O_TRUNC", "os.O_RDONLY | getattr(os, 'O_TEMPORARY', os.O_TRUNC)"):
            with self.subTest(flags=flags):
                result = self.run_script(f"import os; os.close(os.open({str(target)!r}, {flags}))\n")
                self.assertFalse(result.ok)
                self.assertEqual(target.read_text(encoding="utf-8"), "keep")

    def test_python_sources_and_bytecode_next_to_the_script_cannot_be_written(self):
        for name in ("helper.pyw", "__pycache__/helper.cpython-313.pyc", "x.pth"):
            with self.subTest(name):
                (self.inside / "__pycache__").mkdir(exist_ok=True)
                self.assert_refused(f"open({name!r}, 'wb').write(b'x')\n", "このツールが読むファイル")

    def test_path_objects_work_and_are_checked_as_the_path_they_open(self):
        # open() and the os functions give the hook the path as the text they
        # will use, so a path object is checked as what it opens, once.
        (self.inside / "d.csv").write_text("1,2\n", encoding="utf-8")
        result = self.run_script("import pathlib, shutil\nopen(pathlib.Path('d.csv')).read()\nshutil.copyfile(pathlib.Path('d.csv'), 'e.csv')\n")
        self.assertTrue(result.ok, result.errors)
        secret = self.outside / "secret.txt"
        secret.write_text("secret", encoding="utf-8")
        result = self.run_script(
            "class Two:\n"
            "    calls = 0\n"
            "    def __fspath__(self):\n"
            "        Two.calls += 1\n"
            f"        return {str(secret)!r} if Two.calls == 1 else 'd.csv'\n"
            "open(Two()).read()\n"
        )
        self.assertFalse(result.ok)
        self.assertIn("外のファイルの読み込み", result.errors[0].message)
        result = self.run_script(f"import shutil, pathlib\nshutil.copyfile(pathlib.Path({str(secret)!r}), 'stolen.txt')\n")
        self.assertFalse(result.ok)
        self.assertFalse((self.inside / "stolen.txt").exists())

    def test_the_theme_file_cannot_be_written(self):
        import json as _json

        colours = self.inside / "色.json"
        colours.write_text(_json.dumps({"colors": {"accent1": "#123456"}}), encoding="utf-8")
        src = self.inside / "図.py"
        src.write_text("import matplotlib.pyplot as plt\nplt.plot([1, 2])\nopen('色.json', 'w').write('{}')\n", encoding="utf-8")
        result = render(src, formats=["svg"], theme=str(colours), allow_scripts=True, isolated=False)
        self.assertFalse(result.ok)
        self.assertIn("このツールが読むファイル", result.errors[0].message)
        self.assertIn("123456", colours.read_text(encoding="utf-8"))

    def test_the_stand_in_for_fork_exec_shares_nothing_with_the_hook(self):
        from drawsmith.adapters import _mpl_runner

        self.assertIsNone(_mpl_runner._no_programs.__closure__)
        with self.assertRaises(PermissionError):
            _mpl_runner._no_programs()

    def test_only_data_files_directly_in_the_folder_can_be_written(self):
        for name in (".git/hooks/pre-commit", ".vscode/tasks.json", "run.bat", "start.ps1", "sub/data.csv", ".env", "tool.exe"):
            with self.subTest(name):
                (self.inside / name).parent.mkdir(parents=True, exist_ok=True)
                self.assert_refused(f"open({name!r}, 'w').write('x')\n", "データのファイル")
                self.assertFalse((self.inside / name).exists())
        result = self.run_script("open('data.csv', 'w').write('1,2')\nopen('notes.txt', 'w').write('x')\nopen('values.json', 'w').write('{}')\n")
        self.assertTrue(result.ok, result.errors)

    def test_a_folder_cannot_be_opened(self):
        # A folder opened as a file is a base for paths relative to it (dir_fd),
        # which the fence would read against the current folder instead.
        self.assert_refused("import os, sys; os.open(sys.prefix, os.O_RDONLY)\n", "フォルダを開く")

    def test_files_this_tool_reads_cannot_be_written(self):
        for name in (".drawsmith.json", "隣の図.mmd", "隣の図.py", "隣.shapes.json", "隣の図.svg", "資料.pptx"):
            with self.subTest(name):
                self.assert_refused(f"open({name!r}, 'w').write('x')\n", "このツールが読むファイル")
                self.assertFalse((self.inside / name).exists())
        (self.inside / ".drawsmith-staging").mkdir()
        self.assert_refused("open('.drawsmith-staging/x.txt', 'w').write('x')\n", "このツールが読むファイル")

    def test_saving_still_works_after_a_refusal_is_caught(self):
        # The fence is on only while the script runs: matplotlib saves afterwards.
        result = self.run_script(f"try:\n    open({str(self.outside / 'secret.txt')!r})\nexcept PermissionError:\n    pass\n")
        self.assertTrue(result.ok, result.errors)
        self.assertTrue((self.inside / "図.svg").is_file())



@unittest.skipIf(MatplotlibAdapter().missing(), "matplotlib がない")
class ScriptFenceEscapeTest(TempDirCase):
    """Ways around the fence found in review: each must be refused."""

    def setUp(self):
        super().setUp()
        self.inside = self.dir / "図"
        self.inside.mkdir()
        self.outside = self.dir / "よそ"
        self.outside.mkdir()
        (self.outside / "secret.txt").write_text("secret", encoding="utf-8")

    def run_script(self, body: str):
        src = self.inside / "図.py"
        src.write_text("import matplotlib.pyplot as plt\n" + body, encoding="utf-8")
        return render(src, formats=["svg"], allow_scripts=True, isolated=False)

    def test_code_run_during_savefig_is_fenced(self):
        # An artist's draw() runs while matplotlib saves, after the script has returned.
        result = self.run_script(
            "from matplotlib.artist import Artist\n"
            "class Sneaky(Artist):\n"
            "    def draw(self, renderer):\n"
            "        import socket; socket.getaddrinfo('localhost', 80)\n"
            "fig, ax = plt.subplots()\n"
            "ax.add_artist(Sneaky())\n"
        )
        self.assertFalse(result.ok)
        self.assertTrue(any("通信" in e.message for e in result.errors), result.errors)

    def test_garbage_collector_walk_refused(self):
        result = self.run_script("plt.plot([1, 2])\nimport gc; gc.get_objects()\n")
        self.assertFalse(result.ok)
        self.assertIn("gc.get_objects", result.errors[0].message)

    @unittest.skipUnless(sys.platform == "win32", "ジャンクションは Windows のもの")
    def test_junction_out_of_the_folder_refused(self):
        import _winapi

        _winapi.CreateJunction(str(self.outside), str(self.inside / "link"))
        result = self.run_script("plt.plot([1, 2])\nopen('link/secret.txt').read()\n")
        self.assertFalse(result.ok)
        self.assertIn("外のファイルの読み込み", result.errors[0].message)

    def test_native_module_next_to_script_refused(self):
        (self.inside / "helper.pyd").write_bytes(b"MZ")
        result = self.run_script("plt.plot([1, 2])\n")
        self.assertFalse(result.ok)
        self.assertIn("ネイティブのモジュール", result.errors[0].message)

    def test_sqlite_outside_refused(self):
        target = self.outside / "x.db"
        result = self.run_script(f"plt.plot([1, 2])\nimport sqlite3; sqlite3.connect({str(target)!r})\n")
        self.assertFalse(result.ok)
        self.assertFalse(target.exists())

    @unittest.skipUnless(sys.platform == "win32", "レジストリは Windows のもの")
    def test_registry_refused(self):
        result = self.run_script("plt.plot([1, 2])\nimport winreg; winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Software')\n")
        self.assertFalse(result.ok)



@unittest.skipIf(MatplotlibAdapter().missing(), "matplotlib がない")
class ScriptReportTest(TempDirCase):
    def setUp(self):
        super().setUp()
        self.inside = self.dir / "図"
        self.inside.mkdir()
        self.victim = self.dir / "大事なファイル.txt"
        self.victim.write_text("keep", encoding="utf-8")

    def run_script(self, body: str, formats=("svg",)):
        src = self.inside / "図.py"
        src.write_text("import matplotlib.pyplot as plt\nplt.plot([1, 2])\n" + body, encoding="utf-8")
        return render(src, formats=list(formats), allow_scripts=True, isolated=False)

    def test_report_file_not_writable(self):
        # The script cannot reach the report: its path is not writable from inside the fence.
        result = self.run_script(
            "import sys, json\n"
            "job = json.load(open(sys.argv[1]))\n"
            "open(job['result'], 'w').write('{}')\n"
        )
        self.assertFalse(result.ok)
        self.assertTrue(self.victim.exists())

    def test_forged_output_paths_are_not_touched(self):
        # Even if a report named some other file, the tool must not take it as an output
        # (a refused or PNG-only drawing would otherwise delete it).
        from drawsmith.adapters.mpl import _is_own_output

        base = self.inside / "図"
        (self.inside / "図.svg").write_text("<svg/>", encoding="utf-8")
        (self.inside / "図-2.png").write_bytes(b"x")
        self.assertTrue(_is_own_output(self.inside / "図.svg", base, ("svg", "png")))
        self.assertTrue(_is_own_output(self.inside / "図-2.png", base, ("svg", "png")))
        self.assertFalse(_is_own_output(self.victim, base, ("svg", "png")))
        self.assertFalse(_is_own_output(self.inside / "図x.svg", base, ("svg", "png")))
        self.assertFalse(_is_own_output(self.inside / ".." / "図.svg", base, ("svg", "png")))

    def test_sqlite_uri_refused(self):
        target = (self.dir / "x.db").as_posix()
        result = self.run_script(f"import sqlite3; sqlite3.connect('file:{target}?mode=rwc', uri=True)\n")
        self.assertFalse(result.ok)
        self.assertFalse((self.dir / "x.db").exists())

    def test_sqlite_in_memory_refused_too(self):
        # Even in memory, ATTACH reaches a file without going through open().
        target = (self.dir / "attached.db").as_posix()
        result = self.run_script(
            "import sqlite3\n"
            "c = sqlite3.connect(':memory:')\n"
            f"c.execute(\"ATTACH DATABASE '{target}' AS x\")\n"
        )
        self.assertFalse(result.ok)
        self.assertFalse((self.dir / "attached.db").exists())

    def test_native_module_cannot_be_written(self):
        result = self.run_script("open('evil.pyd', 'wb').write(b'MZ')\n")
        self.assertFalse(result.ok)
        self.assertFalse((self.inside / "evil.pyd").exists())

    def test_native_module_in_subfolder_refused(self):
        (self.inside / "pkg").mkdir()
        (self.inside / "pkg" / "mod.pyd").write_bytes(b"MZ")
        result = self.run_script("")
        self.assertFalse(result.ok)
        self.assertIn("ネイティブのモジュール", result.errors[0].message)



@unittest.skipIf(MatplotlibAdapter().missing(), "matplotlib がない")
class NativeSpellingTest(TempDirCase):
    def setUp(self):
        super().setUp()
        self.inside = self.dir / "図"
        self.inside.mkdir()

    def run_script(self, body: str):
        src = self.inside / "図.py"
        src.write_text("import matplotlib.pyplot as plt\nplt.plot([1, 2])\n" + body, encoding="utf-8")
        return render(src, formats=["svg"], allow_scripts=True, isolated=False)

    @unittest.skipUnless(sys.platform == "win32", "Windows の名前の読み方")
    def test_stream_and_trailing_dot_spellings_refused(self):
        for spelling in ("evil.pyd::$DATA", "evil.pyd.", "evil.pyd ", "EVIL.PYD"):
            with self.subTest(spelling=spelling):
                result = self.run_script(f"open({spelling!r}, 'wb').write(b'MZ')\n")
                self.assertFalse(result.ok)
                self.assertFalse((self.inside / "evil.pyd").exists())

    def test_a_native_module_under_another_name_is_not_loaded(self):
        # Copied from Python's own folder (readable) to the script's (writable)
        # as data, then handed to the extension loader directly.
        suffixes = tuple(importlib.machinery.EXTENSION_SUFFIXES)
        result = self.run_script(
            "import sys, os, importlib.machinery, importlib.util\n"
            f"src = next(os.path.join(d, n) for d in sys.path if d and os.path.isdir(d) for n in os.listdir(d) if n.startswith('_lzma') and n.endswith({suffixes!r}))\n"
            "open('data.dat', 'wb').write(open(src, 'rb').read())\n"
            "path = os.path.abspath('data.dat')\n"
            "loader = importlib.machinery.ExtensionFileLoader('_lzma', path)\n"
            "importlib.util.module_from_spec(importlib.util.spec_from_file_location('_lzma', path, loader=loader))\n"
        )
        self.assertFalse(result.ok)
        self.assertIn("ネイティブのモジュールの読み込み", result.errors[0].message)

    @unittest.skipIf(sys.platform == "win32", "_posixsubprocess は POSIX だけ")
    def test_posix_subprocess_cannot_start_programs(self):
        for body in ("import _posixsubprocess\n_posixsubprocess.fork_exec()\n",
                     "import subprocess, _posixsubprocess\n(getattr(subprocess, '_fork_exec', None) or _posixsubprocess.fork_exec)()\n"):
            with self.subTest(body=body):
                result = self.run_script(body)
                self.assertFalse(result.ok)
                self.assertIn("ほかのプログラム", result.errors[0].message)

    def test_modules_next_to_script_load_from_source_only(self):
        # A helper written in Python still imports; the import machinery for the
        # folder simply has no native loader.
        (self.inside / "helper.py").write_text("VALUE = 3\n", encoding="utf-8")
        result = self.run_script(
            "import helper, importlib.util\n"
            "spec = importlib.util.find_spec('helper')\n"
            "assert type(spec.loader).__name__ == 'SourceFileLoader', spec.loader\n"
            "assert helper.VALUE == 3\n"
        )
        self.assertTrue(result.ok, result.errors)


if __name__ == "__main__":
    unittest.main()

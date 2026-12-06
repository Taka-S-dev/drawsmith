import os
import unittest
from unittest import mock

from helpers import TempDirCase

from drawsmith import render
from drawsmith.adapters.graphviz import GraphvizAdapter
from drawsmith.adapters.mpl import MatplotlibAdapter
from drawsmith.core import default_theme

DOT = "digraph { a -> b }"


@unittest.skipIf(GraphvizAdapter().missing(), "Graphviz がない")
class CacheTest(TempDirCase):
    def test_unchanged_is_skipped(self):
        src = self.write("図.dot", DOT)
        self.assertFalse(render(src).cached)
        again = render(src)
        self.assertTrue(again.cached)
        self.assertEqual(len(again.outputs), 2)

    def test_record_of_what_was_written(self):
        import json

        src = self.write("図.dot", DOT)
        render(src, formats=["svg"])
        svg = (self.dir / "図.svg").read_text(encoding="utf-8")
        self.assertTrue(svg.startswith("<?xml"))  # nothing is added to the drawing itself
        record = json.loads((self.dir / ".drawsmith.json").read_text(encoding="utf-8"))["figures"]["図"]
        self.assertEqual(record["source"], "図.dot")  # relative: the folder can be copied or moved
        self.assertIn("図.svg", record["outputs"])

    def test_changed_source_redrawn(self):
        src = self.write("図.dot", DOT)
        render(src)
        src.write_text("digraph { a -> c }", encoding="utf-8")
        self.assertFalse(render(src).cached)

    def test_changed_theme_redrawn(self):
        src = self.write("図.dot", DOT)
        render(src)
        self.assertFalse(render(src, theme="mono").cached)

    def test_missing_png_redrawn(self):
        src = self.write("図.dot", DOT)
        render(src)
        (self.dir / "図.png").unlink()
        self.assertFalse(render(src).cached)

    def test_no_cache(self):
        src = self.write("図.dot", DOT)
        render(src)
        self.assertFalse(render(src, use_cache=False).cached)

    def test_warnings_not_hidden(self):
        src = self.write("図.shapes.json", '{"items": [{"type": "rect", "x": 0, "y": 0, "w": 20, "text": "長い長い文字"}]}')
        first = render(src, formats=["svg"])
        again = render(src, formats=["svg"])
        self.assertTrue(again.cached)
        # Taken as unchanged, it says what it said when drawn: --strict fails both times.
        self.assertEqual([w.message for w in again.warnings], [w.message for w in first.warnings])
        self.assertTrue(again.warnings)


@unittest.skipIf(MatplotlibAdapter().missing(), "matplotlib がない")
class ScriptNotCachedTest(TempDirCase):
    def test_script_always_runs(self):
        # The script may read data files that changed, so it is never skipped.
        src = self.write("図.py", "import matplotlib.pyplot as plt\nplt.plot([1, 2])\n")
        render(src, formats=["svg"])
        self.assertFalse(render(src, formats=["svg"]).cached)


class ThemeTest(TempDirCase):
    def test_env_default(self):
        with mock.patch.dict(os.environ, {"DRAWSMITH_THEME": "mono"}):
            self.assertEqual(default_theme(), "mono")
        with mock.patch.dict(os.environ, {"DRAWSMITH_THEME": "rainbow"}):
            self.assertEqual(default_theme(), "default")

    def test_unknown_theme(self):
        src = self.write("図.shapes.json", '{"items": [{"type": "rect", "x": 0, "y": 0}]}')
        result = render(src, formats=["svg"], theme="rainbow")
        self.assertFalse(result.ok)
        self.assertIn("テーマ", result.errors[0].message)


if __name__ == "__main__":
    unittest.main()

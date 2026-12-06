import json
import os
import subprocess
import sys
import unittest

from helpers import SRC, TempDirCase

from drawsmith import Diagnostic, render
from drawsmith.adapters.graphviz import GraphvizAdapter
from drawsmith.core import png_dpi


class DiagnosticTest(unittest.TestCase):
    def test_format_with_line(self):
        self.assertEqual(str(Diagnostic("図.dot", 12, "違う")), "図.dot:12: 違う")

    def test_format_without_line(self):
        self.assertEqual(str(Diagnostic("図.dot", None, "違う")), "図.dot: 違う")


class PngDpiTest(unittest.TestCase):
    def test_aims_at_target_width(self):
        self.assertEqual(png_dpi(10), 160)

    def test_clamped(self):
        self.assertEqual(png_dpi(1), 200)
        self.assertEqual(png_dpi(100), 96)
        self.assertEqual(png_dpi(0), 96)


class RenderInputTest(TempDirCase):
    def test_missing_file(self):
        result = render(self.dir / "ない.dot")
        self.assertFalse(result.ok)
        self.assertIn("ファイルがない", result.errors[0].message)

    def test_unknown_extension(self):
        result = render(self.write("図.txt", "x"))
        self.assertFalse(result.ok)
        self.assertIn(".txt", result.errors[0].message)
        self.assertIn(".dot", result.errors[0].message)

    def test_unknown_format(self):
        result = render(self.write("図.dot", "digraph{a}"), formats=["svg", "gif"])
        self.assertFalse(result.ok)
        self.assertIn("gif", result.errors[0].message)

    def test_not_utf8(self):
        path = self.dir / "図.dot"
        path.write_bytes("digraph{ a [label=\"日本\"] }".encode("cp932"))
        result = render(path)
        if GraphvizAdapter().missing():
            self.skipTest("Graphviz がない")
        self.assertFalse(result.ok)
        self.assertIn("UTF-8", result.errors[0].message)


@unittest.skipIf(GraphvizAdapter().missing(), "Graphviz がない")
class CliTest(TempDirCase):
    def run_cli(self, *args):
        env = dict(os.environ, PYTHONPATH=str(SRC))
        return subprocess.run(
            [sys.executable, "-m", "drawsmith", *args],
            capture_output=True,
            env=env,
            encoding="utf-8",
        )

    def test_json_success(self):
        src = self.write("図.dot", "digraph { a -> b }")
        proc = self.run_cli("render", str(src), "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(len(data["results"][0]["outputs"]), 2)

    def test_json_error_exit_code(self):
        src = self.write("図.dot", "digraph {\n a -> \n}")
        proc = self.run_cli("render", str(src), "--json")
        self.assertEqual(proc.returncode, 1)
        data = json.loads(proc.stdout)
        self.assertFalse(data["ok"])
        self.assertEqual(data["results"][0]["errors"][0]["line"], 3)

    def test_text_error_shape(self):
        src = self.write("図.dot", "digraph {\n a -> \n}")
        proc = self.run_cli("render", str(src))
        self.assertIn(f"{src}:3:", proc.stdout)

    def test_out_dir(self):
        src = self.write("図.dot", "digraph { a -> b }")
        out = self.dir / "出力"
        proc = self.run_cli("render", str(src), "--out", str(out), "--format", "svg")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertTrue((out / "図.svg").is_file())
        self.assertFalse((out / "図.png").exists())


if __name__ == "__main__":
    unittest.main()

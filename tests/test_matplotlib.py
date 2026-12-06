import unittest

from helpers import SRC, TempDirCase

from drawsmith import render
from drawsmith.adapters.mpl import MatplotlibAdapter

GOOD = """\
import matplotlib.pyplot as plt
fig, ax = plt.subplots()
ax.plot([1, 2, 3], [3, 1, 2])
ax.set_title("処理時間")
plt.show()
"""


@unittest.skipIf(MatplotlibAdapter().missing(), "matplotlib がない")
class MatplotlibRenderTest(TempDirCase):
    def test_svg_and_png(self):
        src = self.write("計測.py", GOOD)
        result = render(src, allow_scripts=True, isolated=False)
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(result.engine, "matplotlib")
        self.assertTrue((self.dir / "計測.svg").is_file())
        self.assertTrue((self.dir / "計測.png").read_bytes().startswith(b"\x89PNG"))

    def test_a_script_is_not_run_unless_allowed(self):
        # A .py is Python code: without the person's say-so, not one line of it runs.
        marker = self.dir / "ran.txt"
        src = self.write("図.py", f"open({str(marker)!r}, 'w').write('x')\n" + GOOD)
        result = render(src)
        self.assertFalse(result.ok)
        self.assertEqual(result.errors[0].code, "SCRIPT_NOT_ALLOWED")
        self.assertIn("--allow-script", result.errors[0].message)
        self.assertIn(".chart.json", result.errors[0].message)
        self.assertFalse(marker.exists())
        self.assertFalse((self.dir / "図.svg").exists())

    def test_the_command_line_allows_it_by_flag(self):
        import os
        import subprocess
        import sys

        src = self.write("図.py", GOOD)
        env = dict(os.environ, PYTHONPATH=str(SRC))
        command = [sys.executable, "-m", "drawsmith", "render", str(src), "--format", "svg", "--json"]
        refused = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", env=env)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("SCRIPT_NOT_ALLOWED", refused.stdout)
        allowed = subprocess.run(command + ["--allow-script", "--no-isolation"], capture_output=True, text=True, encoding="utf-8", env=env)
        self.assertEqual(allowed.returncode, 0, allowed.stdout + allowed.stderr)
        self.assertTrue((self.dir / "図.svg").is_file())

    def test_svg_keeps_text_as_text(self):
        # Pasted into a document, the title can be searched and corrected.
        src = self.write("計測.py", GOOD)
        render(src, formats=["svg"], allow_scripts=True, isolated=False)
        svg = (self.dir / "計測.svg").read_text(encoding="utf-8")
        self.assertIn("処理時間", svg)
        self.assertIn("<text", svg)

    def test_png_width_near_target(self):
        import struct

        src = self.write("図.py", GOOD)
        render(src, formats=["png"], allow_scripts=True, isolated=False)
        header = (self.dir / "図.png").read_bytes()[16:24]
        width, _ = struct.unpack(">II", header)
        # 6.4 inch default figure at 200 dpi, then trimmed by bbox_inches="tight".
        self.assertGreater(width, 1000)
        self.assertLess(width, 1700)

    def test_several_figures_numbered(self):
        src = self.write(
            "図.py",
            "import matplotlib.pyplot as plt\nplt.figure(); plt.plot([1, 2])\nplt.figure(); plt.plot([2, 1])\n",
        )
        result = render(src, formats=["svg"], allow_scripts=True, isolated=False)
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(sorted(p.rsplit("\\", 1)[-1].rsplit("/", 1)[-1] for p in result.outputs), ["図-1.svg", "図-2.svg"])

    def test_runtime_error_line(self):
        src = self.write("図.py", "import matplotlib.pyplot as plt\nfig, ax = plt.subplots()\nx = [1]\nax.plot(x, y)\n")
        result = render(src, allow_scripts=True, isolated=False)
        self.assertFalse(result.ok)
        self.assertEqual(result.errors[0].line, 4)
        self.assertIn("NameError", result.errors[0].message)
        self.assertFalse((self.dir / "図.svg").exists())

    def test_syntax_error_line(self):
        src = self.write("図.py", "import matplotlib.pyplot as plt\n\nplt.plot([1, 2)\n")
        result = render(src, allow_scripts=True, isolated=False)
        self.assertFalse(result.ok)
        self.assertEqual(result.errors[0].line, 3)
        self.assertIn("SyntaxError", result.errors[0].message)

    def test_no_figure(self):
        src = self.write("図.py", "x = 1\n")
        result = render(src, allow_scripts=True, isolated=False)
        self.assertFalse(result.ok)
        self.assertIn("図が描かれていない", result.errors[0].message)

    def test_exit_with_error_code(self):
        src = self.write("図.py", "import sys\nsys.exit(3)\n")
        result = render(src, allow_scripts=True, isolated=False)
        self.assertFalse(result.ok)
        self.assertEqual(result.errors[0].line, 2)

    def test_timeout(self):
        src = self.write("図.py", "while True:\n    pass\n")
        result = render(src, timeout=3, allow_scripts=True, isolated=False)
        self.assertFalse(result.ok)
        self.assertIn("時間の上限", result.errors[0].message)

    def test_reads_data_next_to_script(self):
        self.write("data.csv", "1,2\n2,4\n")
        src = self.write(
            "図.py",
            "import matplotlib.pyplot as plt\n"
            "rows = [l.split(',') for l in open('data.csv')]\n"
            "plt.plot([float(r[0]) for r in rows], [float(r[1]) for r in rows])\n",
        )
        result = render(src, formats=["svg"], allow_scripts=True, isolated=False)
        self.assertTrue(result.ok, result.errors)

    def test_cannot_import_adapter_modules(self):
        src = self.write("図.py", "import base\n")
        result = render(src, allow_scripts=True, isolated=False)
        self.assertFalse(result.ok)
        self.assertIn("ModuleNotFoundError", result.errors[0].message)


if __name__ == "__main__":
    unittest.main()

"""Programs are found on PATH by absolute path, never in the folder being worked in.

Windows runs a program started by name from the current folder before PATH, so
a dot.exe left next to the figure would run in place of Graphviz.
"""

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from drawsmith.environment import find_program

EXE = ".exe" if sys.platform == "win32" else ""


def make_program(folder: Path, name: str) -> Path:
    path = folder / (name + EXE)
    path.write_bytes(b"")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


class FindProgramTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.here = self.root / "figures"
        self.bin = self.root / "bin"
        self.here.mkdir()
        self.bin.mkdir()
        self.old = os.getcwd()
        os.chdir(self.here)

    def tearDown(self):
        os.chdir(self.old)
        self.tmp.cleanup()

    def path(self, *entries: str):
        return mock.patch.dict(os.environ, {"PATH": os.pathsep.join(entries), "PATHEXT": ".COM;.EXE;.BAT;.CMD"})

    def test_a_program_in_the_current_folder_is_not_used(self):
        make_program(self.here, "dot")
        with self.path("", ".", "figures", str(self.here)):
            self.assertIsNone(find_program("dot"))

    def test_a_program_on_path_is_found_by_its_full_path(self):
        make_program(self.here, "dot")
        real = make_program(self.bin, "dot")
        with self.path(".", str(self.bin)):
            found = find_program("dot")
        self.assertIsNotNone(found)
        self.assertTrue(os.path.isabs(found))
        self.assertEqual(os.path.normcase(found), os.path.normcase(str(real)))

    def test_nothing_found_is_none(self):
        with self.path(str(self.bin)):
            self.assertIsNone(find_program("no-such-program"))


if __name__ == "__main__":
    unittest.main()

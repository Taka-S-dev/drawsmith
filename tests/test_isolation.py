"""The box a matplotlib script runs in: what the operating system refuses.

The programs run here are plain Python, without the audit-hook fence the
drawing runner adds: what is refused is refused by the operating system.
Each refusal is checked next to a control (the same program outside the box
succeeds), so a refusal cannot come from a broken test. These need Windows
and `drawsmith setup python`; the refusal to run without a box is checked
everywhere.
"""

import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import TempDirCase

from drawsmith import isolation, render

BOX = isolation.unavailable()


class Boxed:
    """One run of a plain program in the box, laid out as the drawing's runs are."""

    def __init__(self, code: str, timeout: float = 30, memory_mb: int = 2048):
        self.work, self.box = isolation.new_run()
        self.rw = self.work / "rw"
        (self.work / "in").mkdir()
        isolation.make_scratch(self.rw, self.box)
        program = self.work / "in" / "probe.py"
        program.write_text(code, encoding="utf-8")
        self.report = isolation.launch(
            {
                "exe": str(isolation.runtime_python()),
                "args": ["-I", "-B", "-X", "utf8", str(program)],
                "cwd": str(self.work / "in"),
                "env": isolation.box_environment(isolation.runtime_dir(), self.rw),
                "profile": self.box,
                "readable": [str(self.work / "in")],
                "work_root": str(isolation.work_root()),
                "writable": [str(self.rw)],
                "timeout": timeout,
                "memory_mb": memory_mb,
                "output": str(self.work / "console.txt"),
            },
            self.work,
            timeout,
        )
        self.output = (self.work / "console.txt").read_text(encoding="utf-8", errors="replace").strip()

    def close(self):
        import shutil

        shutil.rmtree(self.work, ignore_errors=True)


def outside(code: str) -> str:
    """The same program as a plain process: the control."""
    done = subprocess.run([sys.executable, "-I", "-S", "-c", code], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    return (done.stdout + done.stderr).strip()


@unittest.skipIf(BOX is not None, f"箱が使えない: {BOX}")
class OperatingSystemRefusesTest(TempDirCase):
    def boxed(self, code: str, **kwargs) -> Boxed:
        run = Boxed(code, **kwargs)
        self.addCleanup(run.close)
        self.assertNotIn("error", run.report, run.report)
        return run

    def test_a_file_outside_is_neither_read_nor_written(self):
        secret = self.write("secret.txt", "dummy-secret")
        escape = self.dir / "escape.txt"
        read = f"print(open(r'{secret}').read())"
        write = f"open(r'{escape}', 'w').write('x'); print('written')"
        self.assertIn("PermissionError", self.boxed(read).output)
        self.assertEqual(outside(read), "dummy-secret")
        self.assertIn("PermissionError", self.boxed(write).output)
        self.assertFalse(escape.exists())
        self.assertEqual(outside(write), "written")

    def test_no_network_even_on_loopback(self):
        seen = []
        tcp = socket.socket()
        tcp.bind(("127.0.0.1", 0))
        tcp.listen(5)
        tcp.settimeout(0.5)
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp.bind(("127.0.0.1", 0))
        udp.settimeout(0.5)
        stop = threading.Event()

        def listen():
            while not stop.is_set():
                try:
                    conn, _ = tcp.accept()
                    seen.append("tcp")
                    conn.close()
                except OSError:
                    pass
                try:
                    udp.recvfrom(64)
                    seen.append("udp")
                except OSError:
                    pass

        thread = threading.Thread(target=listen, daemon=True)
        thread.start()
        self.addCleanup(lambda: (stop.set(), thread.join(2), tcp.close(), udp.close()))
        tcp_port, udp_port = tcp.getsockname()[1], udp.getsockname()[1]
        code = (
            "import socket\n"
            "for name, act in (('tcp', lambda: socket.create_connection(('127.0.0.1', %d), timeout=2)),\n"
            "                  ('udp', lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b'x', ('127.0.0.1', %d))),\n"
            "                  ('ipv6', lambda: socket.create_connection(('::1', %d), timeout=2))):\n"
            "    try:\n"
            "        act(); print(name, 'went through')\n"
            "    except OSError as e:\n"
            "        print(name, 'refused', type(e).__name__)\n"
        ) % (tcp_port, udp_port, tcp_port)
        run = self.boxed(code)
        time.sleep(1)
        self.assertNotIn("went through", run.output.replace("udp went through", ""), run.output)  # UDP sends are fire-and-forget
        self.assertEqual(seen, [], f"the listener heard from the box: {seen}")
        outside(code)
        time.sleep(1)
        self.assertIn("tcp", seen)  # the control reaches it: the listener works
        self.assertIn("udp", seen)

    def test_no_other_program_can_be_started(self):
        code = "import subprocess\ntry:\n    subprocess.run(['cmd', '/c', 'echo ran'])\n    print('started')\nexcept OSError as e:\n    print('refused', e.winerror)"
        self.assertIn("refused", self.boxed(code).output)
        self.assertNotIn("refused", outside(code))

    def test_a_program_out_of_time_is_ended_and_leaves_nothing(self):
        beat = "import time, os\npath = os.path.join(os.environ['TEMP'], 'beat')\nwhile True:\n    open(path, 'w').write(str(time.time()))\n    time.sleep(0.2)\n"
        run = Boxed(beat, timeout=2)
        self.addCleanup(run.close)
        self.assertTrue(run.report.get("timed_out"), run.report)
        heartbeat = run.rw / "tmp" / "Packages" / run.box / "AC" / "Temp" / "beat"
        self.assertTrue(heartbeat.is_file())  # it did run
        last = heartbeat.stat().st_mtime
        time.sleep(1.5)
        self.assertEqual(heartbeat.stat().st_mtime, last)  # and it no longer does

    def test_only_the_output_handle_is_inherited(self):
        # No pipe of the launcher's (the one drawsmith reads its report from) reaches the box.
        # On Windows 11 none did even before the launcher listed the one handle to pass
        # (PROC_THREAD_ATTRIBUTE_HANDLE_LIST); this holds the property, whatever the
        # version's inheritance does.
        code = (
            "import ctypes\n"
            "k = ctypes.WinDLL('kernel32')\n"
            "k.GetFileType.argtypes = [ctypes.c_void_p]\n"
            "def kind(h):\n"
            "    try:\n"
            "        return k.GetFileType(h)\n"
            "    except OSError:  # not a handle: the box checks handles strictly\n"
            "        return 0\n"
            "pipes = [h for h in range(4, 4096, 4) if kind(h) == 3]\n"
            "print('pipes', len(pipes))\n"
        )
        self.assertIn("pipes 0", self.boxed(code).output)

    def test_memory_is_capped(self):
        run = self.boxed("b = bytearray(1500 * 1024 * 1024); print('allocated')", memory_mb=512)
        self.assertIn("MemoryError", run.output)

    def test_a_junction_does_not_lead_out(self):
        target = self.dir / "elsewhere"
        target.mkdir()
        run = self.boxed("print('ready')")
        link = run.rw / "out" / "link"
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
        self.assertEqual(made.returncode, 0)
        through = Boxed(f"open(r'{link / 'planted.txt'}', 'w').write('x'); print('written')")
        self.addCleanup(through.close)
        self.assertIn("PermissionError", through.output)
        self.assertFalse((target / "planted.txt").exists())

    def test_another_run_is_out_of_reach(self):
        # Every run has a box of its own, granted its own folders only: a
        # script cannot read another run's inputs or write its figures.
        other = isolation.work_root() / f"run-{secrets.token_hex(8)}"
        (other / "in").mkdir(parents=True)
        (other / "rw").mkdir()
        self.addCleanup(lambda: __import__("shutil").rmtree(other, ignore_errors=True))
        (other / "in" / "data.csv").write_text("someone else's", encoding="utf-8")
        read = self.boxed(f"print(open(r'{other / 'in' / 'data.csv'}').read())")
        self.assertIn("PermissionError", read.output)
        write = self.boxed(f"open(r'{other / 'rw' / 'fig.svg'}', 'w').write('x'); print('written')")
        self.assertIn("PermissionError", write.output)
        self.assertFalse((other / "rw" / "fig.svg").exists())

    def test_the_box_is_gone_after_the_run(self):
        import ctypes

        run = self.boxed("print('ok')")
        sid = ctypes.c_void_p()
        derive = ctypes.WinDLL("userenv").DeriveAppContainerSidFromAppContainerName
        derive.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p)]
        # Deriving works for any name; the profile's folder is what shows it was deleted.
        self.assertEqual(derive(run.box, ctypes.byref(sid)), 0)
        packages = Path(os.environ["LOCALAPPDATA"]) / "Packages" / run.box
        self.assertFalse(packages.exists())

    def test_the_environment_carries_nothing_of_the_user(self):
        with mock.patch.dict(os.environ, {"DRAWSMITH_TEST_SECRET": "should-not-pass"}):
            code = "import os; print(sorted(os.environ))"
            names = json.loads(self.boxed(code).output.replace("'", '"'))
        self.assertNotIn("DRAWSMITH_TEST_SECRET", names)
        self.assertNotIn("USERNAME", names)


@unittest.skipIf(BOX is not None, f"箱が使えない: {BOX}")
class DrawingInTheBoxTest(TempDirCase):
    SCRIPT = (
        "import os\n"
        "import matplotlib.pyplot as plt\n"
        "rows = [line.split(',') for line in open('data.csv', encoding='utf-8').read().split()[1:]]\n"
        "plt.plot([float(r[0]) for r in rows], [float(r[1]) for r in rows])\n"
        "plt.title('seen ' + str(os.path.exists('notes.txt')))\n"
    )

    def test_a_script_draws_from_its_named_inputs_only(self):
        data = self.write("data.csv", "x,y\n1,3\n2,1\n")
        self.write("notes.txt", "not named, so not copied")
        src = self.write("図.py", self.SCRIPT)
        before = set(isolation.work_root().iterdir())
        result = render(src, formats=["svg"], allow_scripts=True, script_inputs=[data])
        self.assertTrue(result.ok, result.errors)
        svg = (self.dir / "図.svg").read_text(encoding="utf-8")
        self.assertIn("seen False", svg)
        self.assertEqual(set(isolation.work_root().iterdir()), before)  # its work folder is gone

    def test_an_input_not_named_is_not_there(self):
        self.write("data.csv", "x,y\n1,3\n")
        src = self.write("図.py", self.SCRIPT)
        result = render(src, formats=["svg"], allow_scripts=True)
        self.assertFalse(result.ok)
        self.assertIn("data.csv", result.errors[0].message)  # FileNotFoundError, on its line
        self.assertEqual(result.errors[0].line, 3)


@unittest.skipIf(BOX is not None, f"箱が使えない: {BOX}")
class LeftBehindTest(TempDirCase):
    def test_a_killed_run_is_swept_and_a_running_one_is_not(self):
        old_folder, old_box = isolation.new_run()
        new_folder, new_box = isolation.new_run()
        self.addCleanup(lambda: [__import__("shutil").rmtree(p, ignore_errors=True) for p in (old_folder, new_folder)])
        day_ago = time.time() - 2 * 24 * 3600
        os.utime(old_folder, (day_ago, day_ago))
        run = Boxed("print('ok')")  # any run sweeps first
        self.addCleanup(run.close)
        self.assertFalse(old_folder.exists())
        self.assertTrue(new_folder.exists())


class FailsClosedTest(TempDirCase):
    def test_a_box_that_cannot_be_made_draws_nothing(self):
        # Whatever goes wrong while making the box, the script is not run without it.
        src = self.write("図.py", "import matplotlib.pyplot as plt\nplt.plot([1, 2])\n")
        marker = self.dir / "ran.txt"
        src.write_text(f"open({str(marker)!r}, 'w').write('x')\n" + src.read_text(encoding="utf-8"), encoding="utf-8")
        with mock.patch.object(isolation, "unavailable", return_value=None), \
                mock.patch.object(isolation, "launch", return_value={"error": "試しの失敗"}):
            result = render(src, formats=["svg"], allow_scripts=True)
        self.assertFalse(result.ok)
        self.assertEqual(result.errors[0].code, "ISOLATION_FAILED")
        self.assertFalse(marker.exists())
        self.assertFalse((self.dir / "図.svg").exists())

    def test_an_old_windows_has_no_box(self):
        if sys.platform != "win32":
            self.skipTest("Windows だけ")
        with mock.patch.object(sys, "getwindowsversion", return_value=type("V", (), {"build": 10586})()):
            self.assertIn("1607", isolation.unavailable())


@unittest.skipUnless(sys.platform == "win32", "ジャンクションは Windows")
class TakingTheFiguresBackTest(TempDirCase):
    """What the box leaves behind is checked before anything is copied back."""

    def setUp(self):
        super().setUp()
        from drawsmith.adapters.mpl import _collect_outputs

        self.collect = _collect_outputs
        self.work = self.dir / "run"
        self.out = self.work / "rw" / "out"
        self.out.mkdir(parents=True)
        self.base = self.out / "図"

    def test_the_figures_of_this_drawing_are_taken(self):
        (self.out / "図.svg").write_text("<svg/>", encoding="utf-8")
        (self.out / "図-2.png").write_bytes(b"png")
        (self.out / "other.txt").write_text("not a figure", encoding="utf-8")
        self.assertEqual([p.name for p in self.collect(self.work, self.base, ("svg", "png"))], ["図-2.png", "図.svg"])

    def test_an_output_folder_swapped_for_a_junction_is_refused(self):
        import _winapi

        elsewhere = self.dir / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "図.svg").write_text("<svg>someone's own file</svg>", encoding="utf-8")
        self.out.rmdir()
        _winapi.CreateJunction(str(elsewhere), str(self.out))
        with self.assertRaises(ValueError):
            self.collect(self.work, self.base, ("svg",))


class PinsTest(unittest.TestCase):
    def test_line_endings_do_not_change_what_the_runtime_was_built_from(self):
        # git with core.autocrlf rewrites the pinned file with CRLF on checkout.
        text = isolation.REQUIREMENTS.read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(isolation.requirements_digest(text), isolation.requirements_digest(text.replace(b"\n", b"\r\n")))
        self.assertEqual(isolation.requirements_digest(), isolation.requirements_digest(text))


class WithoutABoxTest(TempDirCase):
    def test_no_box_means_no_run_unless_said(self):
        src = self.write("図.py", "import matplotlib.pyplot as plt\nplt.plot([1, 2])\n")
        with mock.patch.dict(os.environ, {"DRAWSMITH_HOME": str(self.dir / "empty-home")}):
            refused = render(src, formats=["svg"], allow_scripts=True)
            self.assertFalse(refused.ok)
            self.assertEqual(refused.errors[0].code, "ISOLATION_UNAVAILABLE")
            self.assertIn("--no-isolation", refused.errors[0].message)
            self.assertFalse((self.dir / "図.svg").exists())

    def test_inputs_must_be_files_with_distinct_names(self):
        src = self.write("図.py", "import matplotlib.pyplot as plt\nplt.plot([1, 2])\n")
        (self.dir / "a").mkdir()
        (self.dir / "b").mkdir()
        one = self.write("a/data.csv", "1")
        two = self.write("b/data.csv", "2")
        for given, fragment in (([self.dir / "ない.csv"], "がない"), ([one, two], "2 つある"), ([self.write("a/図.py", "")], "スクリプトの名前")):
            with self.subTest(fragment):
                result = render(src, formats=["svg"], allow_scripts=True, script_inputs=given, isolated=False)
                self.assertFalse(result.ok)
                self.assertEqual(result.errors[0].code, "INPUT_UNUSABLE")
                self.assertIn(fragment, result.errors[0].message)


if __name__ == "__main__":
    unittest.main()

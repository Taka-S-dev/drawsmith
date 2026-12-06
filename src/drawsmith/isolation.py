"""Running a matplotlib script in a box the operating system keeps closed.

drawsmith's own Python starts the Python that `drawsmith setup python`
installed, which makes the box (_box_launcher.py) and starts the drawing in
it. The box can read only that Python, the fonts and a work folder holding a
copy of the script and of the inputs named for it; it can write only one
folder there; it cannot reach the network or start another program. What it
wrote is checked here before anything is copied back.

Windows only for now. Elsewhere, or before `drawsmith setup python`, a script
is not run unless the person says so (--no-isolation), which runs it as before:
in a process of its own, fenced from inside by an audit hook only.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

from .environment import home, kill_tree, new_group

LAUNCHER = Path(__file__).with_name("_box_launcher.py")
REQUIREMENTS = Path(__file__).parent / "engines" / "python" / "requirements.txt"
MARKER = "drawsmith-runtime.json"
RUNTIME_VERSION = "3.13.17"
# PROC_THREAD_ATTRIBUTE_CHILD_PROCESS_POLICY arrived with Windows 10 1607 (build 14393).
MIN_WINDOWS_BUILD = 14393


def runtime_dir() -> Path:
    return home() / "python"


def work_root() -> Path:
    return home() / "work"


def runtime_python() -> Path:
    return runtime_dir() / "python.exe"


def requirements_digest(data: bytes | None = None) -> str:
    """What the installed runtime was built from, for telling whether it is still the pinned one.

    Line endings are made one first: git (core.autocrlf) or an installer may
    write the file with CRLF on one machine and LF on another, and the same
    pins must not read as different ones.
    """
    data = REQUIREMENTS.read_bytes() if data is None else data
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def unavailable() -> str | None:
    """Why scripts cannot run in the box here, or None when they can."""
    if sys.platform != "win32":
        return "この OS では、まだスクリプトを箱で動かせない（いまは Windows だけ）"
    if platform.machine().lower() not in ("amd64", "x86_64"):
        return f"この CPU（{platform.machine()}）では、まだスクリプトを箱で動かせない（64 ビットの x86 だけ）"
    build = sys.getwindowsversion().build
    if build < MIN_WINDOWS_BUILD:
        return f"この Windows（ビルド {build}）では、子のプロセスを止める仕組みがないので、スクリプトを箱で動かせない（Windows 10 1607 以降）"
    marker = runtime_dir() / MARKER
    if not runtime_python().is_file() or not marker.is_file():
        return "箱で使う Python が入っていない。drawsmith setup python で入れる"
    try:
        recorded = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "箱で使う Python の記録が読めない。drawsmith setup python で入れ直す"
    if (recorded.get("python") != RUNTIME_VERSION or recorded.get("requirements") != requirements_digest()
            or recorded.get("boxes") != "per run"):
        return "箱で使う Python が、この版の drawsmith が固定したものと違う。drawsmith setup python で入れ直す"
    return None


def launch(job: dict, folder: Path, timeout: float) -> dict:
    """Run one program in the box through the launcher; returns what the launcher reported.

    The launcher runs as this user (it only makes the box); the program it
    starts runs in the box. The launcher is given more time than the program,
    so that it can end the program itself and say so.
    """
    job_path = folder / "launch.json"
    job_path.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
    command = [str(runtime_python()), "-I", "-B", str(LAUNCHER), "run", str(job_path)]
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, **new_group())
    try:
        stdout, stderr = proc.communicate(timeout=timeout + 30)
    except subprocess.TimeoutExpired:
        kill_tree(proc)  # the job's handle goes with the launcher, and the program with it
        return {"error": "箱を作る処理が時間内に終わらなかった"}
    try:
        report = json.loads(stdout.decode("utf-8", "replace").strip().splitlines()[-1])
    except (ValueError, IndexError):
        report = None
    if not isinstance(report, dict) or (proc.returncode != 0 and "error" not in report):
        tail = stderr.decode("utf-8", "replace").strip().splitlines()[-3:]
        return {"error": f"箱を作る処理が途中で止まった（終了コード {proc.returncode}" + (f"、{' / '.join(tail)}" if tail else "") + "）"}
    if proc.returncode == 0 and "error" in report:
        return {"error": "箱を作る処理の報告が食い違っている"}
    return report


def prepare(log=print) -> dict:
    """Create the box's profile and let it read the runtime and the work folder."""
    command = [str(runtime_python()), "-I", "-B", str(LAUNCHER), "prepare", str(runtime_dir()), str(work_root())]
    done = subprocess.run(command, capture_output=True, timeout=600)
    try:
        report = json.loads(done.stdout.decode("utf-8", "replace").strip().splitlines()[-1])
    except (ValueError, IndexError):
        report = {"error": done.stderr.decode("utf-8", "replace").strip()[-300:] or f"終了コード {done.returncode}"}
    return report


def new_run() -> tuple[Path, str]:
    """A new run: its work folder and the name of its box, sharing one random token.

    The shared token is what lets a later sweep (_box_launcher.py) pair a box
    left behind by a run that was killed with its folder, and remove both.
    Not tempfile.mkdtemp: on Windows it gives the folder a DACL for this user
    alone, which cuts off what the run's box is granted.
    """
    import secrets

    root = work_root()
    root.mkdir(parents=True, exist_ok=True)
    token = secrets.token_hex(8)
    folder = root / f"run-{token}"
    folder.mkdir()
    return folder, f"drawsmith.render.{token}"


def make_scratch(rw: Path, box: str) -> None:
    """The writable folders of one run.

    In the box, Windows does not keep TEMP as given: it points it at
    LOCALAPPDATA/Packages/<box>/AC/Temp. LOCALAPPDATA is this run's own
    scratch folder (see box_environment), so that folder is made there, and
    temporary files stay inside the run and go with it.
    """
    for folder in (rw / "out", rw / "mpl", rw / "tmp" / "Packages" / box / "AC" / "Temp"):
        folder.mkdir(parents=True, exist_ok=True)


def box_environment(runtime: Path, rw: Path) -> dict:
    """The only environment the script sees: nothing of this user's (no keys, no paths of theirs)."""
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    scratch = str(rw / "tmp")
    return {
        "SystemRoot": system_root,
        "windir": system_root,
        "PATH": os.pathsep.join([str(runtime), os.path.join(system_root, "System32")]),
        "TEMP": scratch,
        "TMP": scratch,
        "USERPROFILE": scratch,
        "HOME": scratch,
        "APPDATA": scratch,
        "LOCALAPPDATA": scratch,
        "MPLBACKEND": "Agg",
        "MPLCONFIGDIR": str(rw / "mpl"),
    }

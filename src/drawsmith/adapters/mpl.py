"""matplotlib: the source is a Python script that draws figures; this adapter saves them."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

from ..core import PNG_DPI_RANGE, PNG_TARGET_WIDTH, Diagnostic, Options, RenderError
from .base import Adapter, run

_RUNNER = Path(__file__).with_name("_mpl_runner.py")


class MatplotlibAdapter(Adapter):
    name = "matplotlib"
    extensions = (".py",)
    cacheable = False  # the script may read data files next to it
    numbered = True  # a script that draws several figures writes 図-1, 図-2, ...

    def missing(self) -> str | None:
        from .. import isolation

        # In the box the script uses the Python setup installed, with its own matplotlib.
        if isolation.unavailable() is None or importlib.util.find_spec("matplotlib") is not None:
            return None
        return f"matplotlib が入っていない。drawsmith setup python で箱ごと入れる（または {Path(sys.executable).name} -m pip install matplotlib）"

    def details(self) -> str | None:
        from .. import isolation

        why = isolation.unavailable()
        if why is None:
            return f"スクリプトは箱で動かす（Python {isolation.RUNTIME_VERSION}、置き場所 {isolation.runtime_dir()}）。描くには --allow-script"
        return f"箱は使えない: {why}。--no-isolation を付けたときだけ、この Python の matplotlib で描く"

    def render(self, src: Path, out_base: Path, options: Options) -> tuple[list[Path], list[Diagnostic]]:
        job = {
            "source": str(src.resolve()),
            "out_base": str(out_base.resolve()),
            "formats": list(options.formats),
            "fonts": list(options.fonts),
            "theme": options.theme,
            "palette": dict(options.palette.colors) if options.palette is not None else None,
            "inputs": list(options.inputs),
            "png_target_width": PNG_TARGET_WIDTH * options.png_scale,
            "png_dpi_range": [PNG_DPI_RANGE[0], PNG_DPI_RANGE[1] * options.png_scale],
        }
        if options.isolated:
            data, depends = self._render_boxed(src, out_base, job, options)
        else:
            data, depends = self._render_here(src, job, options), None
        outputs = [Path(p) for p in data["outputs"]]
        # The report comes from the process that ran the script. Everything done
        # with these paths afterwards (checking, stamping, deleting a refused
        # drawing) must only ever touch this drawing's own files, so a path that
        # is not one of them means the report cannot be trusted at all.
        stray = [p for p in outputs if not _is_own_output(p, out_base, options.formats)]
        if stray:
            raise RenderError([Diagnostic(str(src), None, f"描いた結果の報告に、この図のものでない出力がある（{stray[0]}）ので受け取らない")])
        # What the script read: the figure is current only while those files are unchanged.
        return outputs, _diags(src, data["warnings"]), {"depends": depends if depends is not None else data.get("reads", [])}

    def _render_here(self, src: Path, job: dict, options: Options) -> dict:
        """Run the script as before: a process of its own, fenced from inside only (--no-isolation)."""
        with tempfile.TemporaryDirectory(prefix="drawsmith-", ignore_cleanup_errors=True) as tmp:
            job_path = Path(tmp) / "job.json"
            report = Path(tmp) / "result.json"
            job_path.write_text(json.dumps({**job, "result": str(report)}, ensure_ascii=False), encoding="utf-8")
            # A separate process: the script is arbitrary Python, and a hang or crash
            # must not take this process with it. It runs in its own folder so it can
            # read data files next to it.
            env = dict(os.environ, PYTHONIOENCODING="utf-8")  # so a crash report reads back intact
            proc = run([sys.executable, str(_RUNNER), str(job_path)], src, options.timeout, cwd=src.resolve().parent, env=env)
            if not report.is_file():
                raise RenderError([_crash(src, proc)])
            data = json.loads(report.read_text(encoding="utf-8"))
        if data["errors"]:
            raise RenderError(_diags(src, data["errors"]))
        return data

    def _render_boxed(self, src: Path, out_base: Path, job: dict, options: Options) -> tuple[dict, list[str]]:
        """Run the script in the box (see isolation.py) on copies, and take back only its figures.

        The box sees a copy of the script and of the inputs named for it, and
        nothing else of the person's; it writes into a folder of its own, and
        only files there that are this drawing's figures, checked one by one,
        are moved to where the figures go.
        """
        from .. import isolation

        work, box = isolation.new_run()
        try:
            tool, inputs, rw = work / "tool", work / "in", work / "rw"
            out, mpl = rw / "out", rw / "mpl"
            for folder in (tool, inputs):
                folder.mkdir(parents=True)
            isolation.make_scratch(rw, box)
            shutil.copyfile(_RUNNER, tool / _RUNNER.name)
            script = inputs / src.name
            shutil.copyfile(src, script)
            for given in options.script_inputs:
                shutil.copyfile(given, inputs / Path(given).name)
            cache = isolation.runtime_dir() / "mplcache"
            if cache.is_dir():
                for name in os.listdir(cache):
                    if name.endswith(".json"):
                        shutil.copyfile(cache / name, mpl / name)
            boxed_base = out / out_base.name
            runner_job = {**job, "source": str(script), "out_base": str(boxed_base), "inputs": [], "result": str(rw / "result.json")}
            (tool / "job.json").write_text(json.dumps(runner_job, ensure_ascii=False), encoding="utf-8")
            runtime = isolation.runtime_dir()
            launched = isolation.launch(
                {
                    "exe": str(isolation.runtime_python()),
                    "args": ["-I", "-B", "-X", "utf8", str(tool / _RUNNER.name), str(tool / "job.json")],
                    "cwd": str(inputs),
                    "env": isolation.box_environment(runtime, rw),
                    "profile": box,
                    "readable": [str(tool), str(inputs)],
                    "work_root": str(isolation.work_root()),
                    "writable": [str(rw)],
                    "timeout": options.timeout,
                    "memory_mb": 2048,
                    "output": str(work / "console.txt"),
                },
                work,
                options.timeout,
            )
            if "error" in launched:
                raise RenderError([Diagnostic(str(src), None, f"スクリプトを箱で動かせなかった（{launched['error']}）", "ISOLATION_FAILED")])
            if launched.get("timed_out"):
                raise RenderError([Diagnostic(str(src), None, f"時間の上限（{options.timeout:g} 秒）を超えたので止めた")])
            report = rw / "result.json"
            if not _plain_file(report) or not _stays_in(report, rw):
                console = (work / "console.txt").read_text(encoding="utf-8", errors="replace") if (work / "console.txt").is_file() else ""
                tail = " / ".join(console.strip().splitlines()[-5:]) or f"終了コード {launched.get('exit')}"
                raise RenderError([Diagnostic(str(src), None, f"描く処理が途中で止まった（{tail}）")])
            data = json.loads(report.read_text(encoding="utf-8"))
            if data["errors"]:
                raise RenderError(_diags(src, data["errors"]))
            try:
                found = _collect_outputs(work, boxed_base, options.formats)
            except ValueError as e:
                raise RenderError([Diagnostic(str(src), None, f"箱の中の出力を受け取らない（{e}）")]) from None
            if sorted(p.name for p in found) != sorted(Path(r).name for r in data["outputs"]):
                raise RenderError([Diagnostic(str(src), None, "箱の中の出力が、描いた処理の報告と合わないので受け取らない")])
            moved = []
            for path in found:
                target = out_base.parent / path.name
                shutil.copyfile(path, target)
                moved.append(str(target))
            data["outputs"] = moved
            return data, [str(src.resolve()), *(str(Path(p).resolve()) for p in options.script_inputs)]
        finally:
            shutil.rmtree(work, ignore_errors=True)


def _diags(src: Path, items: list[dict]) -> list[Diagnostic]:
    return [Diagnostic(str(src), d.get("line"), d["message"]) for d in items]


_MAX_OUTPUT = 200 * 1024 * 1024


def _collect_outputs(work: Path, boxed_base: Path, formats: tuple[str, ...]) -> list[Path]:
    """This drawing's figures in the box's output folder, found here rather than taken from the report.

    The box could write anything into its folder, the report included, so
    nothing it says is followed: the output folder and the folder holding it
    must be plain folders (not junctions or links), each file in it must be a
    plain file of this drawing's name, and its real path must stay inside the
    run's folder. Anything else there means the figures are not taken at all.
    """
    out = boxed_base.parent
    for folder in (out.parent, out):
        if not _plain_folder(folder) or not _stays_in(folder, work):
            raise ValueError(f"{folder.name} がふつうのフォルダでない")
    found = []
    with os.scandir(out) as entries:
        for entry in entries:
            path = Path(entry.path)
            if not _is_own_output(path, boxed_base, formats):
                continue
            if not _plain_file(path) or not _stays_in(path, out) or os.lstat(path).st_size > _MAX_OUTPUT:
                raise ValueError(f"{entry.name} がふつうのファイルでないか、大きすぎる")
            found.append(path)
    return sorted(found)


def _stays_in(path: Path, folder: Path) -> bool:
    """Whether the real path (links and junctions resolved) is inside the folder."""
    real, root = os.path.normcase(os.path.realpath(path)), os.path.normcase(os.path.realpath(folder))
    return real == root or real.startswith(root.rstrip("\\/") + os.sep)


def _plain_folder(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    reparse = getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return stat.S_ISDIR(info.st_mode) and not reparse


def _plain_file(path: Path) -> bool:
    """A regular file, not a link or a junction (the box could have made one pointing elsewhere)."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    reparse = getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return stat.S_ISREG(info.st_mode) and not reparse


def _crash(src: Path, proc: subprocess.CompletedProcess[bytes]) -> Diagnostic:
    tail = proc.stderr.decode("utf-8", errors="replace").strip().splitlines()[-5:]
    detail = " / ".join(tail) if tail else f"終了コード {proc.returncode}"
    return Diagnostic(str(src), None, f"描く処理が途中で止まった（{detail}）")


def _is_own_output(path: Path, out_base: Path, formats: tuple[str, ...]) -> bool:
    """<stem>.<fmt> or <stem>-<n>.<fmt> in the output folder, and an existing file."""
    if os.path.normcase(str(path.resolve().parent)) != os.path.normcase(str(out_base.resolve().parent)):
        return False
    name, stem = path.name, out_base.name
    if not name.startswith(stem) or path.suffix[1:] not in formats:
        return False
    middle = name[len(stem) : -len(path.suffix)]
    return (middle == "" or (middle.startswith("-") and middle[1:].isdigit())) and path.is_file()

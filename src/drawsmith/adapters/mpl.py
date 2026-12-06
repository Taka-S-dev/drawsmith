"""matplotlib: the source is a Python script that draws figures; this adapter saves them."""

from __future__ import annotations

import importlib.util
import json
import os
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
        if importlib.util.find_spec("matplotlib") is not None:
            return None
        return f"matplotlib が入っていない。{Path(sys.executable).name} -m pip install matplotlib で入れる"

    def render(self, src: Path, out_base: Path, options: Options) -> tuple[list[Path], list[Diagnostic]]:
        with tempfile.TemporaryDirectory(prefix="drawsmith-", ignore_cleanup_errors=True) as tmp:
            job = Path(tmp) / "job.json"
            report = Path(tmp) / "result.json"
            job.write_text(
                json.dumps(
                    {
                        "source": str(src.resolve()),
                        "out_base": str(out_base.resolve()),
                        "formats": list(options.formats),
                        "fonts": list(options.fonts),
                        "theme": options.theme,
                        "palette": dict(options.palette.colors) if options.palette is not None else None,
                        "inputs": list(options.inputs),
                        "png_target_width": PNG_TARGET_WIDTH,
                        "png_dpi_range": list(PNG_DPI_RANGE),
                        "result": str(report),
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            # A separate process: the script is arbitrary Python, and a hang or crash
            # must not take this process with it. It runs in its own folder so it can
            # read data files next to it.
            env = dict(os.environ, PYTHONIOENCODING="utf-8")  # so a crash report reads back intact
            proc = run([sys.executable, str(_RUNNER), str(job)], src, options.timeout, cwd=src.resolve().parent, env=env)
            if not report.is_file():
                raise RenderError([_crash(src, proc)])
            data = json.loads(report.read_text(encoding="utf-8"))

        def diags(items: list[dict]) -> list[Diagnostic]:
            return [Diagnostic(str(src), d.get("line"), d["message"]) for d in items]

        if data["errors"]:
            raise RenderError(diags(data["errors"]))
        outputs = [Path(p) for p in data["outputs"]]
        # The report comes from the process that ran the script. Everything done
        # with these paths afterwards (checking, stamping, deleting a refused
        # drawing) must only ever touch this drawing's own files, so a path that
        # is not one of them means the report cannot be trusted at all.
        stray = [p for p in outputs if not _is_own_output(p, out_base, options.formats)]
        if stray:
            raise RenderError([Diagnostic(str(src), None, f"描いた結果の報告に、この図のものでない出力がある（{stray[0]}）ので受け取らない")])
        # What the script read in its folder: the figure is current only while those files are unchanged.
        return outputs, diags(data["warnings"]), {"depends": data.get("reads", [])}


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

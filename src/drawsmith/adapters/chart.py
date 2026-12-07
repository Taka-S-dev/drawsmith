"""Charts from data (.chart.json): SVG and PNG, and editable PowerPoint and Excel charts."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

from ..core import Diagnostic, Options, RenderError
from .base import Adapter, run

_LIBRARIES = {"pptx": ("pptx", "python-pptx"), "xlsx": ("openpyxl", "openpyxl")}
_RUNNER = Path(__file__).with_name("_chart_runner.py")


class ChartAdapter(Adapter):
    name = "chart"
    extensions = (".chart.json",)
    formats = ("svg", "png", "pptx", "xlsx")

    def missing(self) -> str | None:
        if importlib.util.find_spec("matplotlib") is None:
            return f"matplotlib が入っていない。{Path(sys.executable).name} -m pip install matplotlib で入れる"
        return None

    def version_token(self) -> str:
        from importlib.metadata import PackageNotFoundError, version

        found = []
        for package in ("matplotlib", "python-pptx", "openpyxl"):
            try:
                found.append(f"{package}={version(package)}")
            except PackageNotFoundError:
                found.append(f"{package}=none")
        return ",".join(found)

    def details(self) -> str | None:
        have = [fmt for fmt, (module, _) in _LIBRARIES.items() if importlib.util.find_spec(module) is not None]
        lacking = [f"{fmt}（{package} が要る）" for fmt, (module, package) in _LIBRARIES.items() if fmt not in have]
        text = "SVG・PNG" + "".join(f"・{fmt}" for fmt in have) + " を出せる"
        return text + (f"。出せない: {', '.join(lacking)}" if lacking else "")

    def render(self, src: Path, out_base: Path, options: Options) -> tuple[list[Path], list[Diagnostic]]:
        for fmt in options.formats:
            if fmt in _LIBRARIES and importlib.util.find_spec(_LIBRARIES[fmt][0]) is None:
                package = _LIBRARIES[fmt][1]
                raise RenderError([Diagnostic(str(src), None, f"{fmt} を出すには {package} が要る。pip install {package} で入れる")])
        template = None
        if options.palette is not None and options.palette.source.lower().endswith((".pptx", ".potx", ".pptm")):
            template = options.palette.source

        # Drawn in a process of its own, like a matplotlib script: a chart too
        # large to finish in time is stopped at the time limit.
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
                        "template": template,
                        "png_scale": options.png_scale,
                        "result": str(report),
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            env = dict(os.environ, PYTHONIOENCODING="utf-8")
            proc = run([sys.executable, str(_RUNNER), str(job)], src, options.timeout, env=env)
            if not report.is_file():
                tail = proc.stderr.decode("utf-8", errors="replace").strip().splitlines()[-3:]
                detail = " / ".join(tail) if tail else f"終了コード {proc.returncode}"
                raise RenderError([Diagnostic(str(src), None, f"グラフを描く処理が途中で止まった（{detail}）")])
            data = json.loads(report.read_text(encoding="utf-8"))

        def diags(items: list[dict]) -> list[Diagnostic]:
            return [Diagnostic(str(src), d.get("line"), d["message"], d.get("code")) for d in items]

        if data["errors"]:
            raise RenderError(diags(data["errors"]))
        own = {os.path.normcase(str(out_base.resolve().parent / f"{out_base.name}.{fmt}")) for fmt in options.formats}
        outputs = [Path(p) for p in data["outputs"]]
        if any(os.path.normcase(str(p.resolve())) not in own for p in outputs):
            raise RenderError([Diagnostic(str(src), None, "描いた結果の報告に、この図のものでない出力がある")])
        return outputs, diags(data["warnings"]) + diags(data.get("notes", []))

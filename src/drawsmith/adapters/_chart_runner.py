"""Draws one chart in a process of its own, so a time limit can stop it.

    python _chart_runner.py job.json

The job names the source, where to write, and the options; the result (files
written, warnings, errors with their lines) goes to the report file the job names.
The source is data only: no code from it is run.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# Run as a script, this folder would come first on the path, and its modules
# (chart.py, base.py, ...) would shadow others of the same name.
if sys.path and Path(sys.path[0]).resolve() == Path(__file__).resolve().parent:
    sys.path.pop(0)
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def main() -> None:
    job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    from drawsmith.chart import ChartError, draw, parse, write_pptx, write_xlsx

    result: dict = {"outputs": [], "warnings": [], "notes": [], "errors": []}
    src = job["source"]
    out_base = Path(job["out_base"])
    formats = tuple(job["formats"])

    def diag(d) -> dict:
        return {"line": d.line, "message": d.message, "code": d.code}

    try:
        chart = parse(Path(src).read_text(encoding="utf-8"), src)
    except ChartError as e:
        result["errors"] = [diag(d) for d in e.diagnostics]
    except UnicodeDecodeError as e:
        result["errors"] = [{"line": None, "message": f"UTF-8 として読めない（{e.reason}）"}]
    else:
        outputs, notes = draw(chart, out_base, formats, tuple(job["fonts"]), job["theme"], job["palette"], job.get("png_scale", 1.0))
        result["outputs"] = [str(p) for p in outputs]
        result["warnings"] = [diag(d) for d in chart.warnings] + [{"line": None, "message": message, "code": code} for code, message in notes]
        result["notes"] = [diag(d) for d in chart.notes]
        if chart.marks and "pptx" in formats:
            result["notes"].append(
                {"line": None, "message": "PowerPoint のグラフでは、印をその点のラベル（値つき）で示した（絵では破線と見出し）", "code": "SHOWN_OTHERWISE"}
            )
        if chart.font_pt != 12 and "xlsx" in formats:
            result["notes"].append(
                {"line": None, "message": "Excel のグラフの文字の大きさは変えない（font_size は絵と PowerPoint だけ）", "code": "SHOWN_OTHERWISE"}
            )
        if chart.marks and "xlsx" in formats:
            result["notes"].append(
                {
                    "line": None,
                    "message": "Excel のグラフには印を描けないので、表の「印」の列に書いた（絵と PowerPoint では線と見出し）",
                    "code": "SHOWN_OTHERWISE",
                }
            )
        try:
            if "pptx" in formats:
                path = out_base.parent / f"{out_base.name}.pptx"
                write_pptx(chart, path, out_base.name, job["template"], job["theme"], job["palette"])
                result["outputs"].append(str(path))
            if "xlsx" in formats:
                path = out_base.parent / f"{out_base.name}.xlsx"
                write_xlsx(chart, path, out_base.name, job["theme"], job["palette"])
                result["outputs"].append(str(path))
        except Exception as e:  # noqa: BLE001 - a deck that cannot be used is reported, not raised
            result["errors"] = [{"line": None, "message": f"Office のグラフを作れない（{type(e).__name__}: {e}）"}]
    Path(job["result"]).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()

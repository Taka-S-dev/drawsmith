"""Score evaluation runs: what the agent drew in each scenario's folder.

    python evals/score.py <run folder> [<run folder> ...]

A run folder holds one subfolder per scenario id, where the agent was told to
work. For each, this finds the figure sources the agent wrote, draws them again
with `drawsmith render --json` (so the score does not depend on what the agent
claimed), and reports:

- drew: whether any figure source is there
- fits: whether the kinds of source are among those the scenario expects
  (for a scenario that expects no figure, drawing one is a miss)
- clean: no errors and no warnings left
- png: for every source, the agent drew a PNG of it as it is now (the
  picture it was meant to look at), by the tool's record of that folder
- delivered: every source passes the tool's verify (outputs drawn from the
  source as it is now, unchanged since, opening, and for a chart holding the
  source's numbers), and the files the request asked for (a scenario's
  "outputs", such as .xlsx) are among those outputs

What the agent handed over and what its sources draw are judged apart: the
sources are drawn again in a copy of the folder (without the record), so the
drawing again can neither add a missing PNG nor overwrite a file the agent made. A scenario with
"fit" (slide or page) is drawn again for that destination, so text too small
to read there is a warning and the scenario is not clean.

A scenario passes when it fits, is clean, has its PNGs and delivered. With several run
folders (the same scenarios run several times), the pass rate per scenario is
shown too: an agent's choices vary from run to run, so one run proves little.

Readability and whether the figure matches the explanation are judged by eye
from the PNGs; this script only lists them.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

KINDS = (".shapes.json", ".chart.json", ".mmd", ".mermaid", ".puml", ".plantuml", ".dot", ".gv", ".py")
HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"


def kind_of(path: Path) -> str | None:
    name = path.name.lower()
    return next((k for k in KINDS if name.endswith(k)), None)


def load_scenarios(path: Path = HERE / "scenarios.json") -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["scenarios"]


def _verify(source: Path, search: list[Path]) -> dict:
    """The tool's own check of a source's outputs: current, intact, opening, matching."""
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))
    from drawsmith.verify import verify

    return verify(source, search=search)


def _render(sources: list[Path], fit: str | None = None) -> list[dict]:
    # The tool from this repository, whether or not it is installed.
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, [str(SRC), os.environ.get("PYTHONPATH")])))
    extra = ["--fit", fit] if fit else []
    # --force: the copy is thrown away, and its files are not the copy's to own.
    # --allow-script: the agent's .py is what is being scored. --no-isolation:
    # the scorer does not know which files the script reads (the agent named
    # them with --input when it drew), so it runs the script on the throwaway
    # copy, where everything next to it is the agent's own output.
    proc = subprocess.run(
        [sys.executable, "-m", "drawsmith", "render", *map(str, sources), "--format", "svg,png", *extra, "--force", "--json",
         "--allow-script", "--no-isolation"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )
    return json.loads(proc.stdout)["results"]


def score(run: Path, scenarios: list[dict] | None = None) -> list[dict]:
    rows = []
    for scenario in scenarios or load_scenarios():
        folder = run / scenario["id"]
        files = sorted(p for p in folder.rglob("*") if p.is_file()) if folder.is_dir() else []
        sources = [p for p in files if kind_of(p)]
        expect = scenario["expect"]
        row = {"id": scenario["id"], "sources": [p.name for p in sources], "drew": bool(sources)}
        # What was handed over, judged by the tool's record: each output drawn
        # from the source as it is now, unchanged since, opening, and (for a
        # chart) holding the source's numbers. A file that merely exists is not
        # a delivery, and a PNG of another folder's same-named source is not this one's.
        records = sorted({p.parent for p in files if p.name == ".drawsmith.json"})
        checks = [_verify(p, records) for p in sources]
        row["verified"] = [{"source": c["source"], "status": c["status"], "problems": c["problems"]} for c in checks]
        good_outputs = [Path(o["file"]) for c in checks if c["ok"] for o in c["outputs"]]
        wanted = scenario.get("outputs", [])
        row["missing"] = [suffix for suffix in wanted if not any(p.suffix.lower() == suffix for p in good_outputs)]
        row["delivered"] = not row["missing"] and all(c["ok"] for c in checks)
        row["png"] = (
            all(any(o["file"].lower().endswith(".png") and not o["problems"] for o in c["outputs"]) for c in checks)
            if sources
            else not expect
        )
        row["pngs"] = sorted(str(p) for p in good_outputs if p.suffix.lower() == ".png")
        if not expect:
            row["fits"] = not sources
        else:
            row["fits"] = bool(sources) and all(kind_of(p) in expect for p in sources)
        if sources:
            # Drawn again in a copy, so the agent's own files are judged as it left them.
            with tempfile.TemporaryDirectory(prefix="drawsmith-score-", ignore_cleanup_errors=True) as tmp:
                copy = Path(tmp) / folder.name
                shutil.copytree(folder, copy, ignore=shutil.ignore_patterns(".drawsmith.json", ".drawsmith.lock"))
                results = _render([copy / p.relative_to(folder) for p in sources], scenario.get("fit"))
            row["errors"] = sum(len(r["errors"]) for r in results)
            row["warnings"] = sum(len(r["warnings"]) for r in results)
            row["clean"] = row["errors"] == 0 and row["warnings"] == 0
        else:
            row.update({"errors": 0, "warnings": 0, "clean": not expect})
        row["passed"] = row["fits"] and row["clean"] and row["png"] and row["delivered"]
        rows.append(row)
    return rows


def pass_rates(runs: list[list[dict]]) -> dict[str, tuple[int, int]]:
    """Scenario id -> (runs passed, runs)."""
    rates: dict[str, tuple[int, int]] = {}
    for rows in runs:
        for row in rows:
            passed, total = rates.get(row["id"], (0, 0))
            rates[row["id"]] = (passed + bool(row["passed"]), total + 1)
    return rates


def main() -> None:
    folders = [Path(p) for p in sys.argv[1:]]
    if not folders:
        sys.exit("使い方: python evals/score.py <実行用のフォルダ> [<実行用のフォルダ> ...]")
    runs = []
    for run in folders:
        rows = score(run)
        runs.append(rows)
        (run / "score.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"== {run}")
        print(f"{'scenario':<14}{'drew':<6}{'fits':<6}{'clean':<7}{'png':<5}{'deliv':<7}sources")
        columns = (("drew", 6), ("fits", 6), ("clean", 7), ("png", 5), ("delivered", 7))
        for r in rows:
            flags = "".join(f"{'yes' if r[k] else 'NO':<{w}}" for k, w in columns)
            missing = f", missing {' '.join(r['missing'])}" if r["missing"] else ""
            print(f"{r['id']:<14}{flags}{', '.join(r['sources']) or '-'}  (errors {r['errors']}, warnings {r['warnings']}{missing})")
        print(f"{sum(r['passed'] for r in rows)}/{len(rows)} scenarios pass\n")
    if len(runs) > 1:
        print("== pass rate")
        for scenario, (passed, total) in pass_rates(runs).items():
            print(f"{scenario:<14}{passed}/{total}")


if __name__ == "__main__":
    main()

"""The scorer that measures the skill: if it scores wrongly, the measurements are wrong.

The "agent" in these tests draws with the tool, as a real one does; the scorer
must then tell a real delivery from a file that only looks like one.
"""

import importlib.util
import json
import unittest

from helpers import SRC, TempDirCase

from drawsmith import render
from drawsmith.adapters.chart import ChartAdapter
from drawsmith.adapters.graphviz import GraphvizAdapter

_spec = importlib.util.spec_from_file_location("evals_score", SRC.parent / "evals" / "score.py")
score_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(score_module)

try:
    import openpyxl  # noqa: F401

    HAVE_OPENPYXL = True
except ImportError:
    HAVE_OPENPYXL = False

SCENARIOS = [
    {"id": "good", "expect": [".dot"]},
    {"id": "missing", "expect": [".dot"]},
    {"id": "wrong-kind", "expect": [".py"]},
    {"id": "broken", "expect": [".dot"]},
    {"id": "warned", "expect": [".shapes.json"]},
    {"id": "none-wanted", "expect": []},
    {"id": "none-wanted-but-drawn", "expect": []},
]
CHART = {"categories": ["A", "B"], "series": [{"values": [1, 2]}]}


def drawn(path, text, formats=("svg", "png")):
    """A source the agent wrote and drew with the tool."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return render(path, formats=list(formats))


@unittest.skipIf(GraphvizAdapter().missing(), "Graphviz がない")
class ScoreTest(TempDirCase):
    def make_run(self, name: str = "run"):
        run = self.dir / name
        for scenario in SCENARIOS:
            (run / scenario["id"]).mkdir(parents=True)
        drawn(run / "good" / "sub" / "図.dot", "digraph { a -> b }")
        drawn(run / "wrong-kind" / "図.dot", "digraph { a }")
        (run / "broken" / "図.dot").write_text("digraph {\n  a ->\n}", encoding="utf-8")
        drawn(run / "warned" / "図.shapes.json", '{"items": [{"type": "rect", "x": 0, "y": 0, "w": 20, "text": "長い長い文字"}]}', ("svg",))
        drawn(run / "none-wanted-but-drawn" / "図.dot", "digraph { a }")
        return run

    def test_each_kind_of_outcome(self):
        rows = {r["id"]: r for r in score_module.score(self.make_run(), SCENARIOS)}

        self.assertTrue(rows["good"]["passed"], rows["good"])  # found in a subfolder too
        self.assertEqual(rows["good"]["sources"], ["図.dot"])
        self.assertTrue(all(p.endswith("図.png") and "sub" in p for p in rows["good"]["pngs"]))

        self.assertFalse(rows["missing"]["drew"])
        self.assertFalse(rows["missing"]["passed"])

        self.assertTrue(rows["wrong-kind"]["drew"])
        self.assertFalse(rows["wrong-kind"]["fits"])
        self.assertFalse(rows["wrong-kind"]["passed"])

        self.assertEqual(rows["broken"]["errors"], 1)
        self.assertFalse(rows["broken"]["clean"])
        self.assertFalse(rows["broken"]["passed"])

        self.assertEqual(rows["warned"]["errors"], 0)
        self.assertGreater(rows["warned"]["warnings"], 0)
        self.assertFalse(rows["warned"]["passed"])

        self.assertTrue(rows["none-wanted"]["passed"])  # drawing nothing was right
        self.assertFalse(rows["none-wanted-but-drawn"]["fits"])
        self.assertFalse(rows["none-wanted-but-drawn"]["passed"])

    def test_pass_rates_over_runs(self):
        first = score_module.score(self.make_run("run1"), SCENARIOS)
        second = self.make_run("run2")
        drawn(second / "missing" / "図.dot", "digraph { a }")
        rates = score_module.pass_rates([first, score_module.score(second, SCENARIOS)])
        self.assertEqual(rates["good"], (2, 2))
        self.assertEqual(rates["missing"], (1, 2))
        self.assertEqual(rates["broken"], (0, 2))

    def test_scenario_file_is_well_formed(self):
        scenarios = score_module.load_scenarios()
        self.assertEqual(len({s["id"] for s in scenarios}), len(scenarios))
        for s in scenarios:
            self.assertTrue(s["request"].strip())
            for kind in s["expect"]:
                self.assertIn(kind, score_module.KINDS)
            self.assertIn(s.get("fit"), (None, "slide", "page"))
            for suffix in s.get("outputs", []):
                self.assertRegex(suffix, r"^\.[a-z]+$")

    def test_too_small_for_the_destination(self):
        wide = "digraph { rankdir=LR; " + " -> ".join(f"n{i}" for i in range(14)) + " }"
        drawn(self.dir / "run" / "page" / "横長.dot", wide)
        [row] = score_module.score(self.dir / "run", [{"id": "page", "expect": [".dot"], "fit": "page"}])
        self.assertGreater(row["warnings"], 0)
        self.assertFalse(row["passed"])

    def test_png_must_come_from_the_agent(self):
        folder = self.dir / "run" / "no-png"
        folder.mkdir(parents=True)
        (folder / "図.dot").write_text("digraph { a -> b }", encoding="utf-8")
        [row] = score_module.score(self.dir / "run", [{"id": "no-png", "expect": [".dot"]}])
        self.assertFalse(row["png"])  # drawing it again for the score does not count
        self.assertFalse(row["passed"])
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["図.dot"])  # nothing written there

    def test_a_png_header_alone_is_not_a_png(self):
        folder = self.dir / "run" / "fake"
        drawn(folder / "図.dot", "digraph { a -> b }", ("svg",))
        (folder / "図.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        [row] = score_module.score(self.dir / "run", [{"id": "fake", "expect": [".dot"]}])
        self.assertFalse(row["png"])

    def test_same_name_in_another_folder_is_not_this_ones_png(self):
        folder = self.dir / "run" / "two"
        drawn(folder / "a" / "same.dot", "digraph { a }")
        (folder / "b").mkdir()
        (folder / "b" / "same.dot").write_text("digraph { b }", encoding="utf-8")
        [row] = score_module.score(self.dir / "run", [{"id": "two", "expect": [".dot"]}])
        self.assertFalse(row["png"])
        self.assertFalse(row["passed"])

    @unittest.skipIf(ChartAdapter().missing() or not HAVE_OPENPYXL, "matplotlib か openpyxl がない")
    def test_deliveries(self):
        scenarios = [
            {"id": "handed", "expect": [".chart.json"], "outputs": [".xlsx"]},
            {"id": "empty", "expect": [".chart.json"], "outputs": [".xlsx"]},
            {"id": "stale", "expect": [".chart.json"], "outputs": [".xlsx"]},
        ]
        run = self.dir / "run"
        drawn(run / "handed" / "表.chart.json", json.dumps(CHART), ("svg", "png", "xlsx"))
        drawn(run / "empty" / "表.chart.json", json.dumps(CHART), ("svg", "png"))
        (run / "empty" / "表.xlsx").write_bytes(b"")  # a file is not a delivery
        drawn(run / "stale" / "表.chart.json", json.dumps(CHART), ("svg", "png", "xlsx"))
        (run / "stale" / "表.chart.json").write_text(json.dumps(dict(CHART, series=[{"values": [100, 200]}])), encoding="utf-8")
        rows = {r["id"]: r for r in score_module.score(run, scenarios)}

        self.assertTrue(rows["handed"]["passed"], rows["handed"])
        self.assertEqual(rows["empty"]["missing"], [".xlsx"])
        self.assertFalse(rows["empty"]["passed"])
        self.assertFalse(rows["stale"]["delivered"])  # the workbook still holds 1 and 2
        self.assertEqual(rows["stale"]["verified"][0]["status"], "stale")
        self.assertFalse(rows["stale"]["passed"])


if __name__ == "__main__":
    unittest.main()

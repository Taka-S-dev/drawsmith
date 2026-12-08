"""Text large enough for where the figure goes: the smallest size can be set
(--min-pt), the warning says how to make text larger in the engine's own words
(a sequence diagram cannot be turned sideways), and every engine has a way to
make its text larger that survives a deck's theme."""

import json
import math
import re
import unittest
import zipfile

from helpers import TempDirCase

from drawsmith import render
from drawsmith.adapters.chart import ChartAdapter
from drawsmith.adapters.graphviz import GraphvizAdapter
from drawsmith.adapters.mermaid import MermaidAdapter
from drawsmith.fit import DESTINATIONS, judge

try:
    import pptx  # noqa: F401

    HAVE_PPTX = True
except ImportError:
    HAVE_PPTX = False

SEQUENCE = "sequenceDiagram\n  participant B as ブラウザ\n  participant S as サーバー\n" + "".join(
    f"  B->>S: 要求 {i}\n  S-->>B: 応答 {i}\n" for i in range(6)
)


class JudgeTest(unittest.TestCase):
    def test_the_smallest_size_is_chosen_at_judging(self):
        entry = {"kind": "svg", "body_pt": 12.3, "limited_by": "height", "reason": ""}
        self.assertEqual(judge(entry, "slide", None, None)["status"], "pass")
        stricter = judge(entry, "slide", 18, "大きくする")
        self.assertEqual(stricter["status"], "fail")
        self.assertIn("18 pt より小さく", stricter["message"])
        self.assertIn("大きくする", stricter["message"])
        self.assertEqual(DESTINATIONS["slide"].min_pt, 12)  # the default is unchanged


class PresentHintTest(unittest.TestCase):
    def test_a_slide_passing_below_18_pt_points_to_min_pt_18(self):
        entry = {"kind": "svg", "body_pt": 13.0, "limited_by": "height", "reason": ""}
        self.assertIn("--min-pt 18", judge(entry, "slide", None, None)["message"])
        self.assertNotIn("--min-pt 18", judge(entry, "slide", 12, None)["message"])  # a floor asked for is the answer
        self.assertNotIn("--min-pt 18", judge(entry, "page", None, None)["message"])
        self.assertNotIn("--min-pt 18", judge(dict(entry, body_pt=19.0), "slide", None, None)["message"])


class GrowthTest(unittest.TestCase):
    def test_the_ceiling_is_estimated_from_two_sizes(self):
        from drawsmith.core import _growth

        # As reported: 28 -> 16.0 pt, 34 -> 17.1 pt, 40 -> 17.9 pt on a slide.
        a, b = _growth([(28, 16.0), (34, 17.1)])
        self.assertAlmostEqual(1 / b, 25, delta=1)
        self.assertEqual(math.ceil(a / (1 / 18 - b)), 41)  # 40 gave 17.9

    def test_one_size_is_not_enough(self):
        from drawsmith.core import _growth

        self.assertIsNone(_growth([(28, 16.0)]))
        self.assertIsNone(_growth([(28, 16.0), (28, 16.1)]))


class AdviceIsLargerTest(TempDirCase):
    """The size advised is always larger than the size the source sets now."""

    def advice(self, name, text, engine, body_pt):
        from drawsmith.adapters import ADAPTERS
        from drawsmith.core import Job, _advice

        src = self.write(name, text)
        adapter = next(a for a in ADAPTERS if a.name == engine)
        job = Job.__new__(Job)
        job.src, job.adapter, job.min_pt = src, adapter, 18
        return _advice(job, {"kind": "svg", "body_pt": body_pt, "limited_by": "height"}, "slide")

    def test_shapes_plantuml_mermaid(self):
        cases = [
            ("a.shapes.json", json.dumps({"font_size": 24, "items": []}), "shapes", 17.2, 24),
            ("b.puml", "@startuml\nskinparam defaultFontSize 26\nA -> B\n@enduml\n", "plantuml", 16.0, 26),
            ("c.mmd", '%%{init: {"fontSize": 28}}%%\nsequenceDiagram\n  A->>B: x\n', "mermaid", 16.0, 28),
        ]
        for name, text, engine, body, now in cases:
            with self.subTest(engine):
                message = self.advice(name, text, engine, body)
                sizes = [int(n) for n in re.findall(r"(?<![\d.])(\d+)(?![\d.]| 回| pt)", message)]
                self.assertTrue(sizes and max(sizes) > now, message)


class ReadModeAdviceTest(TempDirCase):
    """A figure read on screen keeps the whole process on one figure: the
    advice does not tell it to split."""

    def test_no_engine_is_told_to_split(self):
        from drawsmith.adapters import ADAPTERS
        from drawsmith.core import Job, _advice

        cases = [
            ("a.mmd", "sequenceDiagram\n  A->>B: x\n", "mermaid"),
            ("b.mmd", "flowchart LR\n  A --> B\n", "mermaid"),
            ("c.dot", "digraph { a -> b }", "graphviz"),
            ("d.shapes.json", json.dumps({"pattern": "steps", "steps": ["a", "b", "c"]}), "shapes"),
        ]
        for name, text, engine in cases:
            with self.subTest(name):
                job = Job.__new__(Job)
                job.src, job.adapter, job.min_pt, job.mode = self.write(name, text), next(a for a in ADAPTERS if a.name == engine), None, "read"
                message = _advice(job, {"kind": "svg", "body_pt": 6.0, "limited_by": "height"}, "slide")
                self.assertIn("分けずに 1 枚に載せる", message)
                self.assertNotIn("図を分ける", message)
                self.assertNotIn("ずつに分ける", message)


@unittest.skipIf(GraphvizAdapter().missing(), "Graphviz がない")
class GrowthRecordTest(TempDirCase):
    def test_second_size_gives_the_ceiling(self):
        body = " -> ".join(f"n{i}" for i in range(12))
        src = self.write("図.dot", "digraph { rankdir=LR; node [fontsize=14]; " + body + " }")
        render(src, formats=["svg"], fit="slide", min_pt=40)
        src.write_text("digraph { rankdir=LR; node [fontsize=20]; " + body + " }", encoding="utf-8")
        result = render(src, formats=["svg"], fit="slide", min_pt=40)
        [warning] = [w for w in result.warnings if w.code == "TEXT_TOO_SMALL"]
        self.assertIn("2 回の描画から見積もり", warning.message)
        again = render(src, formats=["svg"], fit="slide", min_pt=40)  # the cache tells the same
        self.assertTrue(again.cached)
        self.assertEqual(again.warnings[0].message, warning.message)

    def test_a_changed_figure_starts_its_history_again(self):
        # Twelve boxes at 14 and six at 20 are two figures: set side by side,
        # they would give a ceiling neither has.
        long = " -> ".join(f"n{i}" for i in range(12))
        src = self.write("図.dot", "digraph { rankdir=LR; node [fontsize=14]; " + long + " }")
        render(src, formats=["svg"], fit="slide", min_pt=40)
        short = " -> ".join(f"n{i}" for i in range(6))
        src.write_text("digraph { rankdir=LR; node [fontsize=20]; " + short + " }", encoding="utf-8")
        result = render(src, formats=["svg"], fit="slide", min_pt=40)
        [warning] = [w for w in result.warnings if w.code == "TEXT_TOO_SMALL"]
        self.assertNotIn("回の描画から見積もり", warning.message)
        self.assertIn("2 回分からこの図の上限を見積もって", warning.message)
        # The size alone changed: now the two drawings are set side by side.
        src.write_text("digraph { rankdir=LR; node [fontsize=24]; " + short + " }", encoding="utf-8")
        result = render(src, formats=["svg"], fit="slide", min_pt=40)
        [warning] = [w for w in result.warnings if w.code == "TEXT_TOO_SMALL"]
        self.assertIn("2 回の描画から見積もり", warning.message)


@unittest.skipIf(GraphvizAdapter().missing(), "Graphviz がない")
class MinPtTest(TempDirCase):
    WIDE = "digraph { rankdir=LR; " + " -> ".join(f"n{i}" for i in range(6)) + " }"

    def test_min_pt_changes_the_verdict_and_cache_agrees(self):
        src = self.write("図.dot", self.WIDE)
        loose = render(src, formats=["svg"], fit="slide")
        self.assertTrue(loose.fit[0]["ok"], loose.fit)
        strict = render(src, formats=["svg"], fit="slide", min_pt=40)
        self.assertTrue(strict.cached)  # the same drawing, judged against another line
        self.assertEqual([w.code for w in strict.warnings], ["TEXT_TOO_SMALL"])
        self.assertIn("rankdir", strict.warnings[0].message)
        self.assertIn("fontsize=", strict.warnings[0].message)

    def test_min_pt_must_be_positive(self):
        src = self.write("図.dot", self.WIDE)
        self.assertEqual(render(src, fit="slide", min_pt=0).errors[0].code, "BAD_VALUE")


@unittest.skipIf(MermaidAdapter().missing(), "Mermaid がない")
class MermaidTextTest(TempDirCase):
    def test_advice_follows_the_kind_and_the_way_it_runs_now(self):
        # A flowchart already TD is not told to be TD; a state diagram turns with
        # "direction", not "flowchart"; past 20 boxes, splitting comes first.
        wide = "flowchart TD\n  A[受付] --> " + " & ".join(f"B{i}[窓口 {i}]" for i in range(12)) + "\n"
        states = "stateDiagram-v2\n  direction LR\n  " + "\n  ".join(f"S{i} --> S{i + 1}: 進む" for i in range(14)) + "\n"
        crowd = "flowchart LR\n  " + "\n  ".join(f"N{i}[箱 {i}] --> N{i + 1}[箱 {i + 1}]" for i in range(24)) + "\n"
        for name, text, wanted, unwanted in (
            ("広い.mmd", wide, "縦に並べても横に広い", "flowchart TD）"),
            ("状態.mmd", states, "direction TB", "flowchart"),
            ("多い.mmd", crowd, "箱が 25 個ほどある", None),
        ):
            with self.subTest(name):
                src = self.write(name, text)
                result = render(src, formats=["svg"], fit="slide", min_pt=18)
                [warning] = [w for w in result.warnings if w.code == "TEXT_TOO_SMALL"]
                self.assertIn(wanted, warning.message)
                if unwanted:
                    self.assertNotIn(unwanted, warning.message)

    def test_a_sequence_diagram_is_not_told_to_turn_sideways(self):
        src = self.write("順番.mmd", SEQUENCE)
        result = render(src, formats=["svg"], fit="slide", min_pt=18)
        [warning] = [w for w in result.warnings if w.code == "TEXT_TOO_SMALL"]
        self.assertNotIn("LR", warning.message)
        # Its height grows with the messages: told how many to a figure, from the first drawing.
        self.assertRegex(warning.message, r"やりとりが \d+ 個ある。18 pt にするには、やりとりの場面ごとに、1 枚に \d+ 個ほどずつに分ける")
        # Redrawing it by hand in shapes is not advice for size.
        self.assertNotIn(".shapes.json", warning.message)

    @unittest.skipIf(not HAVE_PPTX, "python-pptx がない")
    def test_the_font_size_line_works_with_a_deck_theme(self):
        from pptx import Presentation

        deck = self.dir / "資料.pptx"
        Presentation().save(str(deck))
        plain = self.write("plain.mmd", SEQUENCE)
        large = self.write("large.mmd", '%%{init: {"fontSize": 30}}%%\n' + SEQUENCE)
        small, big = (render(p, formats=["svg"], fit="slide", theme=str(deck)) for p in (plain, large))
        self.assertIn("font-size: 30px", (self.dir / "large.svg").read_text(encoding="utf-8"))
        self.assertGreater(big.fit[0]["body_pt"], small.fit[0]["body_pt"])


@unittest.skipIf(ChartAdapter().missing(), "matplotlib がない")
class ChartTextTest(TempDirCase):
    def test_font_size_in_the_picture_and_the_deck(self):
        data = {"categories": ["A", "B"], "series": [{"values": [1, 2]}], "font_size": 18}
        src = self.write("大.chart.json", json.dumps(data))
        formats = ["svg", "pptx", "xlsx"] if HAVE_PPTX else ["svg"]
        result = render(src, formats=formats)
        self.assertTrue(result.ok, result.errors)
        # "font-size: 18px", or "font: 18px ..." as matplotlib before 3.7 writes it.
        self.assertRegex((self.dir / "大.svg").read_text(encoding="utf-8"), r"font(-size)?: 18px")
        if HAVE_PPTX:
            with zipfile.ZipFile(self.dir / "大.pptx") as z:
                xml = z.read(next(n for n in z.namelist() if n.startswith("ppt/charts/chart"))).decode("utf-8")
            self.assertIn('sz="2100"', xml)  # 18 pt in the picture is 21 pt on the slide (14 for 12)
            self.assertIn("SHOWN_OTHERWISE", [n.code for n in result.notes])  # Excel keeps its own size

    def test_font_size_is_checked(self):
        src = self.write("誤.chart.json", json.dumps({"categories": ["A"], "series": [{"values": [1]}], "font_size": 200}))
        self.assertEqual(render(src, formats=["svg"]).errors[0].code, "BAD_VALUE")


@unittest.skipIf(not HAVE_PPTX, "python-pptx がない")
class JapaneseLineBreakingTest(TempDirCase):
    def test_japanese_text_is_marked_as_japanese(self):
        src = self.write("図.shapes.json", json.dumps({"items": [{"type": "rect", "x": 0, "y": 0, "text": "ハンドシェイク、完了"}]}))
        self.assertTrue(render(src, formats=["pptx"]).ok)
        with zipfile.ZipFile(self.dir / "図.pptx") as z:
            xml = z.read("ppt/slides/slide1.xml").decode("utf-8")
        self.assertIn('lang="ja-JP"', xml)


if __name__ == "__main__":
    unittest.main()

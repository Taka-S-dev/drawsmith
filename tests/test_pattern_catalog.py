"""The whole catalogue of patterns, held to the same design rules: every
example draws without a warning, uses colour roles only (so a deck's theme
colours it), keeps to one scale of text sizes, and is one group of 18 pt text
in PowerPoint; and each pattern's own rule (equal sizes, one row, the
highlighted thing in the accent)."""

import json
import re
import unittest
import zipfile
from pathlib import Path

from helpers import TempDirCase

from drawsmith import render
from drawsmith.patterns import expand
from drawsmith.patterns.catalog import PATTERNS, PURPOSE
from drawsmith.shapes import ShapesError, build

try:
    import pptx  # noqa: F401

    HAVE_PPTX = True
except ImportError:
    HAVE_PPTX = False

from drawsmith.patterns.catalog import EXAMPLES
PX_PER_PT = 4 / 3


def example(name: str) -> dict:
    return json.loads((EXAMPLES / f"{name}.shapes.json").read_text(encoding="utf-8"))


def drawn(source: dict):
    return build(json.dumps(source, ensure_ascii=False, indent=1), "図.shapes.json")


class CatalogueTest(unittest.TestCase):
    def test_every_pattern_has_an_example_and_a_purpose(self):
        self.assertEqual(set(PATTERNS), set(PURPOSE))
        self.assertEqual({p.name.split(".")[0] for p in EXAMPLES.glob("*.shapes.json")}, set(PATTERNS))

    def test_every_example_draws_without_a_warning(self):
        for name in PATTERNS:
            with self.subTest(name):
                self.assertEqual([str(w) for w in drawn(example(name)).warnings], [])

    def test_colour_comes_from_roles_only(self):
        # No colour written into the parts: a deck's theme colours every pattern.
        for name in PATTERNS:
            with self.subTest(name):
                data, _, _ = expand(example(name), json.dumps(example(name)), "x")
                for item in data["items"]:
                    for key in ("fill", "stroke", "color"):
                        self.assertIn(item.get(key, "none"), ("none",), f"{key} in {item}")

    def test_text_keeps_to_one_scale(self):
        body = 18 * PX_PER_PT
        allowed = {round(body, 1), round(16 * PX_PER_PT, 1), round(body - 1, 1)}  # body, small, labels on lines
        for name in PATTERNS:
            with self.subTest(name):
                data, _, _ = expand(example(name), json.dumps(example(name)), "x")
                sizes = {round(item.get("font_size", data["font_size"]), 1) for item in data["items"] if item.get("text") or item.get("label")}
                extra = sizes - allowed
                if name == "numbers":
                    extra -= {round(body * 2.4, 1)}  # the numbers themselves
                if name == "cycle":
                    extra -= {round(body * 1.2, 1)}  # the name in the middle
                self.assertEqual(extra, set())

    def test_unknown_keys_are_reported_for_every_pattern(self):
        for name in PATTERNS:
            with self.subTest(name):
                source = dict(example(name), colour="red")
                with self.assertRaises(ShapesError) as caught:
                    drawn(source)
                self.assertEqual(caught.exception.diagnostics[0].code, "UNKNOWN_KEY")

    def test_a_given_size_is_filled_and_kept(self):
        for name in ("steps", "compare", "layers", "numbers", "timeline"):
            with self.subTest(name):
                d = drawn(dict(example(name), size=[30, 12]))
                self.assertIn('width="30cm"', d.svg)
                self.assertFalse([w for w in d.warnings if w.code == "PATTERN_OVERFLOW"])
                xs = [b["box"].x + b["box"].w for b in d.layout["boxes"]] + [f["rect"][2] for f in d.layout["frames"]]
                self.assertGreater(max(xs), 30 * 96 / 2.54 * 0.75)  # spread over the width, not huddled in the middle


class PatternRulesTest(unittest.TestCase):
    def test_states_cells_line_up_in_columns(self):
        d = drawn(example("states"))
        cells = [b["box"] for b in d.layout["boxes"] if len(b["box"].text) == 1]
        self.assertEqual({round(c.w, 1) for c in cells}.__len__(), 1)
        columns = {round(c.x, 1) for c in cells}
        self.assertEqual(len(columns), 5)
        focus = [c for c in cells if c.style == "strong2"]
        self.assertEqual(len(focus), 3)

    def test_compare_points_share_rows(self):
        d = drawn(example("compare"))
        before = sorted((b["box"] for b in d.layout["boxes"] if b["box"].text in ("集計に 2 時間", "転記ミスが月 3 件")), key=lambda b: b.y)
        after = sorted((b["box"] for b in d.layout["boxes"] if b["box"].text in ("集計は 5 分", "転記ミスは 0 件")), key=lambda b: b.y)
        self.assertEqual([round(b.y, 1) for b in before], [round(b.y, 1) for b in after])
        self.assertEqual(next(b["box"] for b in d.layout["boxes"] if b["box"].text == "導入後").style, "strong")

    def test_timeline_texts_start_on_one_line(self):
        d = drawn(example("timeline"))
        tops = {round(t["rect"][1], 1) for t in d.layout["texts"] if t["text"] in ("要件定義", "設計と試作", "本番開始")}
        self.assertEqual(len(tops), 1)

    def test_tree_parents_sit_over_their_children(self):
        d = drawn(example("tree"))
        box = {b["box"].text: b["box"] for b in d.layout["boxes"]}
        self.assertAlmostEqual(box["受付"].cx, (box["画面"].cx + box["API"].cx) / 2, places=1)
        self.assertEqual(box["注文システム"].style, "emphasis")  # marked, not the highlight
        self.assertEqual(box["在庫"].style, "strong")

    def test_steps_are_one_size_in_one_row(self):
        d = drawn(example("steps"))
        boxes = [b["box"] for b in d.layout["boxes"]]
        self.assertEqual({(round(b.w, 1), round(b.h, 1), round(b.y, 1)) for b in boxes}.__len__(), 1)
        self.assertTrue(boxes[0].text.startswith("①"))

    def test_matrix_puts_the_first_row_at_the_bottom(self):
        d = drawn(example("matrix"))
        box = {b["box"].text: b["box"] for b in d.layout["boxes"]}
        self.assertGreater(box["すぐやる"].y, box["計画してやる"].y)
        self.assertEqual(box["すぐやる"].style, "strong")

    def test_wrapping_keeps_lines_even(self):
        d = drawn(example("steps"))
        for t in d.layout["texts"]:
            lines = t["text"].split("\n")
            if len(lines) > 1:
                self.assertGreater(len(lines[-1]), 1, t["text"])  # never one character alone

    def test_a_bad_value_names_what_is_allowed(self):
        source = example("states")
        source["rows"][1]["cells"][1]["as"] = "focused"
        with self.assertRaises(ShapesError) as caught:
            drawn(source)
        self.assertIn("focus", caught.exception.diagnostics[0].message)
        self.assertEqual(caught.exception.diagnostics[0].code, "BAD_VALUE")


@unittest.skipIf(not HAVE_PPTX, "python-pptx がない")
class PowerPointTest(TempDirCase):
    def test_each_pattern_is_one_group_of_readable_text(self):
        for name in PATTERNS:
            with self.subTest(name):
                src = self.write(f"{name}.shapes.json", json.dumps(example(name), ensure_ascii=False))
                result = render(src, formats=["pptx"], fit="slide", min_pt=18)
                self.assertTrue(result.ok, result.errors)
                with zipfile.ZipFile(self.dir / f"{name}.pptx") as z:
                    xml = z.read("ppt/slides/slide1.xml").decode("utf-8")
                self.assertEqual(xml.count("<p:grpSp>"), 1)
                sizes = [int(s) for s in re.findall(r'<a:rPr[^>]*\bsz="(\d+)"', xml)]
                self.assertGreaterEqual(min(sizes), 1200, name)  # nothing below 12 pt on the slide
                if name != "flow":  # the flowchart is taller than a slide's body at 18 pt, and says so
                    self.assertEqual([w.code for w in result.warnings], [])

    def test_a_deck_template_puts_the_figure_in_its_content_area(self):
        from pptx import Presentation

        deck = self.dir / "資料.pptx"
        Presentation().save(str(deck))
        src = self.write("層.shapes.json", json.dumps(example("layers"), ensure_ascii=False))
        self.assertTrue(render(src, formats=["pptx"], theme=str(deck)).ok)
        prs = Presentation(str(self.dir / "層.pptx"))
        group = next(iter(prs.slides[0].shapes))
        content = next(layout for layout in prs.slide_layouts if layout.name == "Title and Content")
        body = next(p for p in content.placeholders if p.placeholder_format.idx == 1)
        self.assertGreaterEqual(group.top, body.top - 1)  # below the deck's title, as its own slides


FLOW_BOTH = {"pattern": "flow", "numbered": True, "steps": [
    {"text": "受け付ける"},
    {"text": "在庫がある？", "yes": "ship", "no": "order"},
    {"id": "ship", "text": "出荷する", "next": "done"},
    {"id": "order", "text": "取り寄せる"},
    {"id": "done", "text": "終わり", "end": True}]}

FLOW_ENDS = {"pattern": "flow", "steps": [
    {"id": "a", "text": "申請を受ける"},
    {"text": "書類はそろっている？", "no": "rej"},
    {"text": "金額は上限以内？", "no": "rej"},
    {"text": "審査する", "next": "a"},
    {"id": "skip", "text": "後で見る", "next": "fin"},
    {"id": "rej", "text": "差し戻す", "end": True},
    {"id": "fin", "text": "完了", "end": True}]}


def side_lines(d):
    """The vertical lines that run beside the column, as (x, top, bottom)."""
    column = [b["box"] for b in d.layout["boxes"]]
    left, right = min(b.x for b in column), max(b.x + b.w for b in column)
    out = []
    for e in d.layout["edges"]:
        if e["start"] is None and e["end"] is None:
            (x0, y0), (x1, y1) = e["points"][0], e["points"][-1]
            if abs(x0 - x1) < 0.5 and (x0 < left or x0 > right):
                out.append((round(x0, 1), min(y0, y1), max(y0, y1)))
    return out


class ReviewFindingsTest(unittest.TestCase):
    """What an independent review found, held so it does not come back."""

    def test_a_decision_with_both_answers_draws_both(self):
        d = drawn(FLOW_BOTH)
        box = {b["box"].text.split(" ", 1)[-1]: b["box"] for b in d.layout["boxes"]}
        reached = {e["end"].text for e in d.layout["edges"] if e["end"] is not None}
        self.assertIn(box["出荷する"].text, reached)  # "yes" goes down to it
        self.assertIn(box["取り寄せる"].text, reached)  # "no" goes round to it
        labels = sorted(e["label"]["text"] for e in d.layout["edges"] if e["label"])
        self.assertEqual(labels, ["いいえ", "はい"])

    def test_lines_beside_the_column_never_cross_or_merge(self):
        for source in (FLOW_BOTH, FLOW_ENDS, example("flow")):
            with self.subTest(source["steps"][0]["text"]):
                d = drawn(source)
                self.assertEqual([str(w) for w in d.warnings], [])
                lines = side_lines(d)
                for n, (x, top, bottom) in enumerate(lines):
                    for x2, top2, bottom2 in lines[n + 1:]:
                        if x == x2:  # two lines on one x must not overlap: they would read as one
                            self.assertTrue(bottom <= top2 + 0.5 or bottom2 <= top + 0.5)

    def test_a_jump_to_the_next_step_is_drawn(self):
        d = drawn(FLOW_ENDS)
        later = next(b["box"] for b in d.layout["boxes"] if b["box"].text == "後で見る")
        self.assertTrue(any(e["start"] is later or (e["points"][0][1] == later.cy) for e in d.layout["edges"]))

    def test_an_end_shared_by_two_decisions_stays_in_the_column(self):
        d = drawn(FLOW_ENDS)
        box = {b["box"].text: b["box"] for b in d.layout["boxes"]}
        self.assertAlmostEqual(box["差し戻す"].cx, box["審査する"].cx, places=1)

    def test_lanes_refuse_what_they_cannot_draw_cleanly(self):
        three = example("lanes")
        three["lanes"][1]["steps"][0]["results"].append({"if": "期限切れ", "text": "Expired", "kind": "warning"})
        with self.assertRaises(ShapesError) as caught:
            drawn(three)
        self.assertIn("2 つまで", caught.exception.diagnostics[0].message)
        handing = example("lanes")
        handing["lanes"] = [handing["lanes"][1], handing["lanes"][0]]
        handing["lanes"][0]["passes"] = "結果"
        handing["lanes"][1].pop("passes")
        with self.assertRaises(ShapesError):
            drawn(handing)

    def test_number_cards_share_their_rows(self):
        d = drawn(example("numbers"))
        values = [t for t in d.layout["texts"] if "時間" in t["text"] or "倍" in t["text"]]
        self.assertEqual({round(t["rect"][1], 1) for t in values}.__len__(), 1)
        self.assertEqual({t["anchor"] for t in d.layout["texts"]}, {"middle"})

    def test_states_count_only_rows_with_text_and_dim_differs_from_plain(self):
        source = example("states")
        source["numbered"] = True
        source["rows"].insert(1, {"cells": [5, 2, {"text": 4, "as": "dim"}, 1, 3]})
        d = drawn(source)
        self.assertTrue(any(t["text"].startswith("② 1 件目") for t in d.layout["texts"]))
        from drawsmith.shapes import PALETTES

        self.assertNotEqual(PALETTES["default"]["muted"][0], PALETTES["default"]["subtle"][0])

    def test_compare_arrow_is_for_two_only(self):
        source = example("compare")
        source["columns"].append({"label": "案 C", "items": ["x"]})
        with self.assertRaises(ShapesError):
            drawn(source)

    def test_words_stay_whole_when_wrapped(self):
        from drawsmith.metrics import measurer_for
        from drawsmith.core import FONT_FAMILIES
        from drawsmith.shapes import _MEASURE
        from drawsmith.patterns.base import wrap

        token = _MEASURE.set(measurer_for(FONT_FAMILIES))
        try:
            self.assertEqual(wrap("リリースする", 100, 24), "リリース\nする")
            self.assertEqual(wrap("ユーザーを管理する共通基盤", 200, 24), "ユーザーを\n管理する共通基盤")
            # Evening the lines out does not move a break into the middle of a word.
            self.assertEqual(wrap("4 月の締めから新システム", 150, 18), "4 月の締めから\n新システム")
            self.assertEqual(wrap("過去 3 年分の仕訳を移す", 140, 18), "過去 3 年分の\n仕訳を移す")
            for text, width in (("④ レビューする", 110), ("Accepted 〜 Paid", 200), ("電話かメールで受ける", 140)):
                for line in wrap(text, width, 24).split("\n")[1:]:
                    self.assertNotIn(line[0], "ーァィゥェォッャュョ、。）」")
        finally:
            _MEASURE.reset(token)

    def test_second_accent_is_never_red_or_green(self):
        from drawsmith.shapes import NEW_FILE_ACCENTS, accents_of

        self.assertEqual(accents_of(list(NEW_FILE_ACCENTS)), ("accent1", "accent6"))  # orange, not the red accent2
        office = ["#4472C4", "#ED7D31", "#A5A5A5", "#FFC000", "#5B9BD5", "#70AD47"]
        self.assertEqual(accents_of(office), ("accent1", "accent2"))

    def test_first_accent_is_not_red_while_another_will_do(self):
        # A deck whose accent1 is red: a flow's first step drawn in it read as the error end.
        from drawsmith.shapes import accents_of

        red_first = ["#C00000", "#4472C4", "#A5A5A5", "#FFC000", "#5B9BD5", "#70AD47"]
        self.assertEqual(accents_of(red_first)[0], "accent2")
        only_red = ["#C00000", "#A5A5A5", "#A5A5A5", "#A5A5A5", "#A5A5A5", "#A5A5A5"]
        self.assertEqual(accents_of(only_red)[0], "accent1")


@unittest.skipIf(not HAVE_PPTX, "python-pptx がない")
class PowerPointFidelityTest(TempDirCase):
    def test_straight_lines_keep_their_drawn_ends(self):
        from pptx import Presentation

        src = self.write("hub.shapes.json", json.dumps(example("hub"), ensure_ascii=False))
        self.assertTrue(render(src, formats=["pptx"]).ok)
        group = next(iter(Presentation(str(self.dir / "hub.pptx")).slides[0].shapes))
        connectors = [s for s in group.shapes if s.shape_type == 9 or "線" in s.name]
        starts = {(round(c.begin_x / 1000), round(c.begin_y / 1000)) for c in connectors if hasattr(c, "begin_x")}
        self.assertEqual(len(starts), len(example("hub")["around"]))  # one per spoke, not four midpoints

    def test_notes_are_yellow_in_every_deck(self):
        src = self.write("lanes.shapes.json", json.dumps(example("lanes"), ensure_ascii=False))
        self.assertTrue(render(src, formats=["pptx"]).ok)
        with zipfile.ZipFile(self.dir / "lanes.pptx") as z:
            xml = z.read("ppt/slides/slide1.xml").decode("utf-8")
        self.assertIn('<a:srgbClr val="FFF8C5"/>', xml)

    def test_a_pattern_shrunk_to_fit_says_so(self):
        source = {"pattern": "timeline", "events": [{"when": f"{m} 月", "text": f"工程 {m} の作業"} for m in range(1, 11)]}
        src = self.write("長い.shapes.json", json.dumps(source, ensure_ascii=False))
        result = render(src, formats=["pptx"])
        self.assertIn("TEXT_SHRUNK", [w.code for w in result.warnings])

    def test_one_warning_for_text_too_small_in_every_output(self):
        # The SVG and the slide measure the same figure: one warning naming both
        # sizes, and no shrink warning beside it once the slide's size is judged.
        source = {"pattern": "timeline", "events": [{"when": f"{m} 月", "text": f"工程 {m} の作業"} for m in range(1, 11)]}
        src = self.write("長い.shapes.json", json.dumps(source, ensure_ascii=False))
        result = render(src, formats=["svg", "pptx"], fit="slide", min_pt=18)
        codes = [w.code for w in result.warnings]
        self.assertEqual(codes.count("TEXT_TOO_SMALL"), 1, codes)
        self.assertNotIn("TEXT_SHRUNK", codes)
        [warning] = [w for w in result.warnings if w.code == "TEXT_TOO_SMALL"]
        self.assertIn("長い.svg:", warning.message)
        self.assertRegex(warning.message, r"長い\.pptx は \d+\.\d pt")
        passing = render(src, formats=["svg", "pptx"], fit="slide", min_pt=8)
        self.assertEqual([w.code for w in passing.warnings], [])


class CommandTest(TempDirCase):
    def run_cli(self, *args) -> tuple[int, str]:
        import contextlib
        import io

        from drawsmith.cli import main

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(list(args))
        return code, out.getvalue()

    def test_the_list_names_every_pattern_with_what_it_is_for(self):
        code, out = self.run_cli("patterns")
        self.assertEqual(code, 0)
        for name, purpose in PURPOSE.items():
            self.assertIn(name, out)
            self.assertIn(purpose, out)

    def test_an_example_is_printed_as_a_source_to_copy(self):
        code, out = self.run_cli("patterns", "lanes")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["pattern"], "lanes")
        code, out = self.run_cli("patterns", "lane")
        self.assertEqual(code, 1)
        self.assertIn("lanes", out)

    def test_the_gallery_draws_every_example_on_one_page(self):
        folder = self.dir / "見本"
        code, out = self.run_cli("patterns", "--gallery", str(folder), "--no-open")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(list(folder.glob("*.svg"))), len(PATTERNS))
        self.assertTrue((folder / "figures.html").is_file() or any(folder.glob("*.html")))

    def test_the_gallery_does_not_overwrite_a_different_file(self):
        folder = self.dir / "見本"
        folder.mkdir()
        (folder / "flow.shapes.json").write_text("{}", encoding="utf-8")
        code, out = self.run_cli("patterns", "--gallery", str(folder), "--no-open")
        self.assertEqual(code, 1)
        self.assertEqual((folder / "flow.shapes.json").read_text(encoding="utf-8"), "{}")


class AdviceTest(TempDirCase):
    def test_a_pattern_is_told_where_to_split_not_a_larger_font_size(self):
        # A pattern's text grows with the whole figure: a larger font_size is the same
        # size once fitted. The split it names is right: its first part reaches 18 pt.
        from drawsmith.patterns import flow

        source = example("flow")
        source["steps"] = source["steps"] + [{"text": f"後の手順 {i}"} for i in range(1, 7)]
        src = self.write("流れ.shapes.json", json.dumps(source, ensure_ascii=False))
        result = render(src, formats=["svg"], fit="slide", min_pt=18)
        [warning] = [w for w in result.warnings if w.code == "TEXT_TOO_SMALL"]
        self.assertNotIn('"font_size" を', warning.message)
        first = int(re.search(r"steps の最初の (\d+) 個まで", warning.message).group(1))
        part = self.write("前半.shapes.json", json.dumps(flow.first_part(source, first), ensure_ascii=False))
        fitted = render(part, formats=["svg"], fit="slide", min_pt=18)
        self.assertEqual([w.code for w in fitted.warnings if w.code == "TEXT_TOO_SMALL"], [], fitted.fit)


if __name__ == "__main__":
    unittest.main()

"""Patterns: figures written as what is to be said ("these participants send
these messages") and laid out by the tool, with one set of design rules.

The tests check the rules a reader relies on, on the laid-out figure: every
label between its own lifelines and above its arrow, lifelines broken where
text sits on them, bands of one width, text at the size asked for on the
slide, theme colours and one group in PowerPoint, and mistakes reported on
their own line."""

import json
import re
import unittest
import zipfile

from helpers import TempDirCase

from drawsmith import render
from drawsmith.shapes import ShapesError, build

try:
    import pptx  # noqa: F401

    HAVE_PPTX = True
except ImportError:
    HAVE_PPTX = False

PX_PER_PT = 4 / 3

BANDS = {
    "pattern": "sequence",
    "participants": [{"id": "c", "label": "画面"}, {"id": "s", "label": "注文 API"}],
    "steps": [
        {"band": "1. 注文を受ける", "highlight": True, "steps": [
            {"from": "c", "to": "s", "text": "注文を送る"},
            {"from": "s", "to": "c", "text": "受付番号を返す"}]},
        {"band": "2. 支払いを受ける", "steps": [
            {"from": "c", "to": "s", "text": "OrderId + Payment"},
            {"from": "s", "to": "c", "text": "Accepted 〜 Paid"}]},
    ],
}

ORDERING = {
    "pattern": "sequence",
    "participants": [
        {"id": "caller", "label": "呼び出す側"}, {"id": "api", "label": "注文 API", "highlight": True},
        {"id": "stock", "label": "在庫"}, {"id": "mail", "label": "メール送信"}],
    "steps": [
        {"from": "caller", "to": "api", "text": "order(…, 急ぎ=はい)", "activate": True},
        {"loop": "商品ごと（n 回）", "steps": [
            {"from": "api", "to": "stock", "text": "数を問い合わせる"},
            {"from": "stock", "to": "api", "text": "残りの数（倉庫ごと）", "reply": True}]},
        {"from": "api", "to": "mail", "text": "知らせを頼む（離れた相手）"},
        {"from": "api", "to": "caller", "text": "受付番号", "reply": True},
    ],
}


def drawn(source: dict):
    return build(json.dumps(source, ensure_ascii=False, indent=1), "図.shapes.json")


def texts(drawing):
    return {t["text"]: t for t in drawing.layout["texts"]}


def lines(drawing):
    return [e for e in drawing.layout["edges"] if e["start"] is None and e["end"] is None]


class SequenceLayoutTest(unittest.TestCase):
    def test_the_figures_draw_without_a_warning(self):
        for source in (BANDS, ORDERING):
            with self.subTest(source["participants"][0]["label"]):
                self.assertEqual([str(w) for w in drawn(source).warnings], [])

    def test_each_label_is_above_its_arrow_and_between_its_lifelines(self):
        d = drawn(ORDERING)
        boxes = {b["box"].text: b["box"] for b in d.layout["boxes"] if b["box"].text}
        centre = {name: boxes[name].cx for name in ("呼び出す側", "注文 API", "在庫", "メール送信")}
        arrows = [e for e in lines(d) if e["head"] in ("end", "both")]
        for step, (a, b) in {
            "数を問い合わせる": ("注文 API", "在庫"),
            "知らせを頼む（離れた相手）": ("注文 API", "メール送信"),
            "受付番号": ("呼び出す側", "注文 API"),
        }.items():
            with self.subTest(step):
                label = texts(d)[step]
                x0, y0, x1, y1 = label["rect"]
                left, right = sorted((centre[a], centre[b]))
                self.assertGreaterEqual(x0, left)
                self.assertLessEqual(x1, right)
                below = [e for e in arrows if e["points"][0][1] > y1 and min(p[0] for p in e["points"]) < x1 and max(p[0] for p in e["points"]) > x0]
                self.assertTrue(below, "no arrow under the label")
                self.assertLess(min(e["points"][0][1] for e in below) - y1, PX_PER_PT * 18)  # right above it

    def test_lifelines_stop_where_text_sits_on_them(self):
        d = drawn(ORDERING)
        dashed = [e for e in lines(d) if e["item"].get("dashed") and e["points"][0][0] == e["points"][1][0]]
        self.assertTrue(dashed)
        for text in d.layout["texts"]:
            x0, y0, x1, y1 = text["rect"]
            for e in dashed:
                (x, a), (_, b) = e["points"]
                if x0 < x < x1:
                    self.assertFalse(min(a, b) < y1 and max(a, b) > y0, f"a lifeline runs through 「{text['text']}」")

    def test_bands_are_one_width_and_hold_their_heading(self):
        d = drawn(BANDS)
        bands = [f["rect"] for f in d.layout["frames"]]
        self.assertEqual(len(bands), 2)
        self.assertEqual({(round(r[0], 1), round(r[2], 1)) for r in bands}.__len__(), 1)
        heading = texts(d)["1. 注文を受ける"]["rect"]
        self.assertTrue(any(r[0] <= heading[0] and heading[2] <= r[2] and r[1] <= heading[1] and heading[3] <= r[3] for r in bands))

    def test_numbers_count_messages_and_steps_in_notes(self):
        source = {
            "pattern": "sequence", "numbered": True, "participants": ["客", "店"],
            "steps": [
                {"from": "客", "to": "店", "text": "注文"},
                {"note": "在庫を見る", "right_of": "店", "step": True},
                {"note": "ただのメモ", "over": "客"},
                {"from": "店", "to": "客", "text": "品物", "reply": True},
            ],
        }
        d = drawn(source)
        self.assertIn("① 注文", texts(d))
        notes = {b["box"].text for b in d.layout["boxes"] if b["box"].kind == "note"}
        self.assertEqual(notes, {"② 在庫を見る", "ただのメモ"})
        self.assertIn("③ 品物", texts(d))

    def test_a_long_label_wraps_to_its_room_in_a_given_size(self):
        source = dict(BANDS, size=[10, 12])
        source["steps"] = [{"from": "c", "to": "s", "text": "とても長いメッセージの名前で、一行には入りきらない説明"}]
        d = drawn(source)
        label = next(t for t in d.layout["texts"] if t["text"].startswith("とても"))
        self.assertIn("\n", label["text"])
        self.assertEqual([str(w) for w in d.warnings], [])

    def test_text_is_the_size_asked_for_in_points(self):
        d = drawn(dict(BANDS, font_size=20))
        self.assertAlmostEqual(d.layout["base_size"], 20 * PX_PER_PT, places=1)

    def test_a_size_too_small_says_so_once(self):
        d = drawn(dict(BANDS, size=[8, 4]))
        codes = [w.code for w in d.warnings]
        self.assertEqual(codes.count("PATTERN_OVERFLOW"), 1)
        self.assertFalse(any("canvas" in str(w) for w in d.warnings))
        # Drawn whole, not cut at 8 cm: steps past the edge would be handed over missing.
        self.assertNotIn('width="8cm"', d.svg)
        self.assertIn("全体を描いた", next(str(w) for w in d.warnings if w.code == "PATTERN_OVERFLOW"))
        width = float(re.search(r'viewBox="[-\d.]+ [-\d.]+ ([\d.]+)', d.svg).group(1))
        right = max(b["box"].x + b["box"].w for b in d.layout["boxes"])
        self.assertLessEqual(right, width)

    def test_an_overflow_says_what_fits_and_each_way_is_right(self):
        # The advice is worked out by laying the figure out again: the text size it names
        # fits and one point more does not; so do the first so many steps and one more.
        source = {"pattern": "sequence", "size": [25, 14],
                  "participants": [{"id": "a", "label": "アプリ"}, {"id": "s", "label": "サーバー"}],
                  "steps": [{"from": "a" if i % 2 else "s", "to": "s" if i % 2 else "a", "text": f"やりとり {i}"} for i in range(1, 10)]}
        [warning] = [w for w in drawn(source).warnings if w.code == "PATTERN_OVERFLOW"]
        pt = int(re.search(r"font_size を (\d+) にすれば収まる", warning.message).group(1))
        first = int(re.search(r"steps の最初の (\d+) 個まで", warning.message).group(1))

        def overflows(changed: dict) -> bool:
            return any(w.code == "PATTERN_OVERFLOW" for w in drawn({**source, **changed}).warnings)

        self.assertFalse(overflows({"font_size": pt}))
        self.assertTrue(overflows({"font_size": pt + 1}))
        self.assertFalse(overflows({"steps": source["steps"][:first]}))
        self.assertTrue(overflows({"steps": source["steps"][:first + 1]}))

    def test_a_flow_is_split_where_its_lines_lead_on(self):
        # A decision pointing past the cut does not stop the first part being counted.
        steps = [{"text": f"手順 {i} を行う"} for i in range(1, 9)] + [{"id": "e", "text": "終わり", "end": True}]
        steps[3] = {"text": "うまくいった？", "no": "e"}
        d = drawn({"pattern": "flow", "size": [25, 14], "steps": steps})
        [warning] = [w for w in d.warnings if w.code == "PATTERN_OVERFLOW"]
        first = int(re.search(r"steps の最初の (\d+) 個まで", warning.message).group(1))
        self.assertGreaterEqual(first, 4)  # past the decision whose "no" leads to the end

    def test_a_cycle_is_not_split(self):
        d = drawn({"pattern": "cycle", "size": [6, 5], "steps": ["計画", "実行", "評価", "改善"]})
        [warning] = [w for w in d.warnings if w.code == "PATTERN_OVERFLOW"]
        self.assertNotIn("分けるなら", warning.message)


class SequenceMistakeTest(unittest.TestCase):
    def errors(self, source: dict):
        with self.assertRaises(ShapesError) as caught:
            drawn(source)
        return caught.exception.diagnostics

    def test_an_unknown_participant_is_reported_on_its_line(self):
        source = json.loads(json.dumps(BANDS))
        source["steps"][1]["steps"][0]["to"] = "x"
        [error] = self.errors(source)
        self.assertEqual(error.code, "BAD_VALUE")
        self.assertIn("「c」", error.message)  # the participants there are
        text = json.dumps(source, ensure_ascii=False, indent=1)
        self.assertIn('"to": "x"', text.splitlines()[error.line - 1 + 2])  # the step starts on its line

    def test_misspelt_keys_and_patterns(self):
        [error] = self.errors(dict(BANDS, numberd=True))
        self.assertEqual(error.code, "UNKNOWN_KEY")
        self.assertIn("numbered", error.message)
        [error] = self.errors(dict(BANDS, pattern="sequense"))
        self.assertIn("sequence", error.message)

    def test_a_step_must_be_one_thing(self):
        source = dict(BANDS, steps=[{"from": "c", "to": "s", "note": "x"}])
        self.assertIn("どれか 1 つ", self.errors(source)[0].message)


RETURNS = {
    "pattern": "flow", "numbered": True,
    "steps": [
        {"id": "open", "text": "返却箱を開ける"},
        {"id": "left", "text": "本が残る？", "no": "end"},
        {"text": "本を 1 冊取り出す"},
        {"text": "予約がある？", "no": "left"},
        {"text": "予約した人に知らせる"},
        {"text": "取り置きの棚に置く", "next": "left"},
        {"id": "end", "text": "終わり", "end": True},
    ],
}

EXPENSE = {
    "pattern": "lanes",
    "lanes": [
        {"label": "申請する人", "passes": "申請書と領収書", "steps": [
            {"text": "領収書", "kind": "data"}, {"text": "申請書に\n書く", "kind": "process"}, {"text": "申請書", "kind": "product"}]},
        {"label": "承認する人", "steps": [
            {"text": "規程と\n照らす", "kind": "process", "results": [
                {"if": "規程どおり", "text": "承認", "kind": "success"},
                {"if": "不備あり", "text": "差し戻し", "kind": "danger"}]}]},
    ],
}


def box_named(d, text):
    return next(b["box"] for b in d.layout["boxes"] if b["box"].text.endswith(text))


class FlowLayoutTest(unittest.TestCase):
    def test_draws_cleanly_with_numbers(self):
        d = drawn(RETURNS)
        self.assertEqual([str(w) for w in d.warnings], [])
        self.assertEqual(box_named(d, "返却箱を開ける").text, "① 返却箱を開ける")
        self.assertEqual(box_named(d, "終わり").text, "終わり")  # the end is not a numbered step
        self.assertEqual(box_named(d, "本が残る？").kind, "diamond")

    def test_every_way_back_to_a_step_is_one_line(self):
        d = drawn(RETURNS)
        column_left = min(b["box"].x for b in d.layout["boxes"] if b["box"].text != "終わり")
        vertical = [e for e in d.layout["edges"] if e["start"] is None and e["end"] is None
                    and e["points"][0][0] == e["points"][-1][0] and e["points"][0][0] < column_left]
        self.assertEqual(len(vertical), 1)  # ④'s "no" and ⑥ both go back to ② along it
        target = box_named(d, "本が残る？")
        arrow_in = [e for e in d.layout["edges"] if e["end"] is target]
        self.assertTrue(any(e["start"] is None for e in arrow_in))

    def test_the_end_sits_beside_its_decision(self):
        d = drawn(RETURNS)
        decision, end = box_named(d, "本が残る？"), box_named(d, "終わり")
        self.assertAlmostEqual(decision.cy, end.cy, places=1)
        self.assertGreater(end.x, decision.x + decision.w)

    def test_column_boxes_are_one_width(self):
        d = drawn(RETURNS)
        widths = {round(b["box"].w, 1) for b in d.layout["boxes"] if b["box"].kind == "round" and b["box"].text != "終わり"}
        self.assertEqual(len(widths), 1)

    def test_a_missing_target_names_the_ids_there_are(self):
        source = json.loads(json.dumps(RETURNS))
        source["steps"][3]["no"] = "lefft"
        with self.assertRaises(ShapesError) as caught:
            drawn(source)
        [error] = caught.exception.diagnostics
        self.assertIn("「left」", error.message)
        self.assertEqual(error.line, 17)

    def test_two_decisions_ending_three_ways_do_not_overlap(self):
        # Each decision has one place beside it: the end written right after the last
        # decision goes on down the column, the others sit beside their decision.
        written_with_no = {"pattern": "flow", "steps": [
            {"text": "受け付ける"},
            {"text": "在庫がある？", "no": "c"},
            {"text": "支払い済み？", "no": "b"},
            {"id": "a", "text": "発送する", "end": True},
            {"id": "b", "text": "支払いを待つ", "end": True},
            {"id": "c", "text": "取り寄せる", "end": True}]}
        written_with_both = json.loads(json.dumps(written_with_no))
        written_with_both["steps"][1].update({"id": "d1", "yes": "d2"})
        written_with_both["steps"][2].update({"id": "d2", "yes": "a"})
        for source in (written_with_no, written_with_both):
            d = drawn(source)
            self.assertEqual([str(w) for w in d.warnings], [])
            first, second = box_named(d, "在庫がある？"), box_named(d, "支払い済み？")
            for decision, end in ((first, box_named(d, "取り寄せる")), (second, box_named(d, "支払いを待つ"))):
                self.assertAlmostEqual(decision.cy, end.cy, places=1)
                self.assertGreater(end.x, decision.x + decision.w)
            below = box_named(d, "発送する")
            self.assertGreater(below.y, second.y + second.h)
            self.assertAlmostEqual(below.cx, second.cx, places=1)

    def test_an_end_beside_its_decision_moves_below_rather_than_be_crossed(self):
        # The line from 支払えた？ to 3 回以内？ runs along the right: an end beside
        # 3 回以内？ would sit on it, so that end goes below its decision instead.
        d = drawn({"pattern": "flow", "steps": [
            {"text": "注文を受ける"},
            {"id": "pay", "text": "支払う"},
            {"text": "支払えた？", "no": "retry"},
            {"text": "発送する"},
            {"id": "ok", "text": "配送完了", "end": True, "style": "success"},
            {"id": "retry", "text": "3 回以内？", "yes": "pay", "no": "ng"},
            {"id": "ng", "text": "注文を取り消す", "end": True, "style": "danger"}]})
        self.assertEqual([str(w) for w in d.warnings], [])
        retry, cancel = box_named(d, "3 回以内？"), box_named(d, "注文を取り消す")
        self.assertGreater(cancel.y, retry.y + retry.h)
        done = box_named(d, "配送完了")
        self.assertGreater(retry.y - (done.y + done.h), 40)  # a clear gap below an end

    def test_of_two_ends_the_one_written_next_stays_below(self):
        d = drawn({"pattern": "flow", "steps": [
            {"text": "受け付ける"},
            {"text": "在庫がある？", "yes": "ok", "no": "ng"},
            {"id": "ng", "text": "取り寄せる", "end": True},
            {"id": "ok", "text": "発送する", "end": True}]})
        self.assertEqual([str(w) for w in d.warnings], [])
        decision = box_named(d, "在庫がある？")
        self.assertGreater(box_named(d, "取り寄せる").y, decision.y + decision.h)
        self.assertAlmostEqual(box_named(d, "発送する").cy, decision.cy, places=1)

    def test_a_step_is_highlighted_as_in_the_other_patterns(self):
        source = json.loads(json.dumps(RETURNS))
        source["steps"][2]["highlight"] = True
        d = drawn(source)
        self.assertEqual([str(w) for w in d.warnings], [])
        highlighted = box_named(d, "本を 1 冊取り出す")
        self.assertEqual(highlighted.style, "strong")  # the solid accent, as steps and sequence use
        self.assertNotEqual(box_named(d, "予約した人に知らせる").style, "strong")

    def test_highlight_and_style_together_are_refused(self):
        source = json.loads(json.dumps(RETURNS))
        source["steps"][2].update({"highlight": True, "style": "danger"})
        with self.assertRaises(ShapesError) as caught:
            drawn(source)
        self.assertEqual([e.code for e in caught.exception.diagnostics], ["BAD_VALUE"])


class LanesLayoutTest(unittest.TestCase):
    def test_lanes_are_one_height_and_the_hand_over_is_straight(self):
        d = drawn(EXPENSE)
        self.assertEqual([str(w) for w in d.warnings], [])
        frames = [f["rect"] for f in d.layout["frames"]]
        self.assertEqual({(round(f[1], 1), round(f[3], 1)) for f in frames}.__len__(), 1)
        hand_over = next(e for e in d.layout["edges"] if e["label"] and e["label"]["text"] == "申請書と領収書")
        self.assertAlmostEqual(hand_over["points"][0][1], hand_over["points"][-1][1], places=1)

    def test_outcomes_keep_their_meaning_and_conditions_label_their_lines(self):
        d = drawn(EXPENSE)
        self.assertEqual(box_named(d, "承認").style, "success")
        self.assertEqual(box_named(d, "差し戻し").style, "danger")
        labels = {e["label"]["text"] for e in d.layout["edges"] if e["label"]}
        self.assertEqual(labels, {"申請書と領収書", "規程どおり", "不備あり"})

    def test_a_label_inside_a_lane_sits_on_the_lane_colour(self):
        d = drawn(EXPENSE)
        label = next(e["label"] for e in d.layout["edges"] if e["label"] and e["label"]["text"] == "規程どおり")
        self.assertIsNotNone(label["frame"])
        self.assertIn('fill="#F1F3F4" fill-opacity="0.92"', d.svg)


@unittest.skipIf(not HAVE_PPTX, "python-pptx がない")
class NumberFromTest(unittest.TestCase):
    """A figure split in two goes on numbering where the first part stopped."""

    def test_the_second_part_starts_where_asked(self):
        d = drawn({"pattern": "steps", "numbered": True, "number_from": 6, "steps": [{"text": "審査"}, {"text": "承認"}]})
        self.assertEqual([b["box"].text for b in d.layout["boxes"]], ["⑥ 審査", "⑦ 承認"])

    def test_it_must_be_a_step_number(self):
        with self.assertRaises(ShapesError) as caught:
            drawn({"pattern": "steps", "numbered": True, "number_from": 0, "steps": [{"text": "審査"}, {"text": "承認"}]})
        self.assertEqual(caught.exception.diagnostics[0].code, "BAD_VALUE")

    def test_the_split_advice_says_where_the_next_part_starts(self):
        steps = [{"text": f"手順 {i} を行う"} for i in range(1, 10)]
        d = drawn({"pattern": "flow", "numbered": True, "size": [25, 14], "steps": steps})
        [warning] = [w for w in d.warnings if w.code == "PATTERN_OVERFLOW"]
        first = int(re.search(r"steps の最初の (\d+) 個まで", warning.message).group(1))
        self.assertIn(f'"number_from": {first + 1} で番号を続ける', warning.message)


class ListErrorsTest(unittest.TestCase):
    def test_too_many_steps_says_how_to_split(self):
        with self.assertRaises(ShapesError) as caught:
            drawn({"pattern": "steps", "numbered": True, "steps": [f"手順 {i}" for i in range(1, 11)]})
        [error] = caught.exception.diagnostics
        self.assertEqual(error.code, "TOO_MANY")
        self.assertIn("steps は 2 から 7 個", error.message)
        self.assertIn("最初の 5 個と、残りの 5 個", error.message)
        self.assertIn('"number_from": 6', error.message)

    def test_too_many_events_is_one_error(self):
        events = [{"when": f"{m} 月", "text": f"工程 {m}"} for m in range(1, 13)]
        with self.assertRaises(ShapesError) as caught:
            drawn({"pattern": "timeline", "events": events, "now": "6 月"})
        self.assertEqual([d.code for d in caught.exception.diagnostics], ["TOO_MANY"])

    def test_a_cycle_is_not_told_to_split(self):
        with self.assertRaises(ShapesError) as caught:
            drawn({"pattern": "cycle", "steps": [f"段階 {i}" for i in range(1, 11)]})
        self.assertNotIn("2 枚に分ける", caught.exception.diagnostics[0].message)

    def test_a_decision_going_one_way_is_refused(self):
        for steps in (
            [{"text": "a"}, {"id": "q", "text": "b?", "yes": "e", "no": "e"}, {"text": "c"}, {"id": "e", "text": "e", "end": True}],
            [{"text": "a"}, {"id": "q", "text": "b?", "no": "c"}, {"id": "c", "text": "c"}, {"id": "e", "text": "e", "end": True}],
        ):
            with self.subTest(steps=steps), self.assertRaises(ShapesError) as caught:
                drawn({"pattern": "flow", "steps": steps})
            self.assertIn("yes と no が同じ行き先", caught.exception.diagnostics[0].message)


class LayersAdviceTest(unittest.TestCase):
    def test_a_layers_figure_too_wide_names_its_fullest_layer(self):
        from drawsmith.patterns import crowded_note

        data = {"pattern": "layers", "layers": [
            {"label": "入口", "items": ["CDN", "WAF"]},
            {"label": "アプリ", "items": ["注文 API", "在庫 API", "請求 API", "通知", "認証", "検索"]}]}
        note = crowded_note(data)
        self.assertIn("「アプリ」（6 個）", note)
        self.assertIn("3 個と 3 個", note)
        self.assertEqual(crowded_note({"pattern": "steps", "steps": ["a", "b"]}), "")


class SequenceErrorsTest(unittest.TestCase):
    def test_one_participant_is_one_error(self):
        # Steps naming the one participant written are not wrong too.
        with self.assertRaises(ShapesError) as caught:
            drawn({"pattern": "sequence", "participants": ["客"], "steps": [{"from": "客", "to": "客", "text": "考える"}]})
        messages = [d.message for d in caught.exception.diagnostics]
        self.assertEqual(len(messages), 1, messages)
        self.assertIn("2 つ以上", messages[0])

    def test_a_missing_participant_lists_those_there_are(self):
        with self.assertRaises(ShapesError) as caught:
            drawn({"pattern": "sequence", "participants": ["客", "店"], "steps": [{"from": "客", "to": "倉庫", "text": "頼む"}]})
        self.assertIn("いるのは 「客」、「店」", caught.exception.diagnostics[0].message)


class FlowAcrossTest(unittest.TestCase):
    """"direction": "right" lays a flow left to right: the same choices as top to
    bottom, turned (ends below their decision, lines back above the row)."""

    BOOKS = {"pattern": "flow", "numbered": True, "direction": "right", "steps": [
        {"id": "open", "text": "返却箱を開ける"}, {"id": "left", "text": "本が残る？", "no": "end"},
        {"text": "本を 1 冊取り出す"}, {"text": "予約がある？", "no": "left"}, {"text": "予約した人に知らせる"},
        {"text": "取り置きの棚に置く", "next": "left"}, {"id": "end", "text": "終わり", "end": True}]}

    def test_the_row_runs_left_to_right_with_ends_below_and_loops_above(self):
        d = drawn(self.BOOKS)
        boxes = {"".join(b["box"].text.split()): b["box"] for b in d.layout["boxes"]}
        row = [b for name, b in boxes.items() if name != "終わり"]
        self.assertEqual(len({round(b.cy) for b in row}), 1)  # one line
        written = [b for b in d.layout["boxes"] if b["box"] in row]
        self.assertEqual([b["box"].x for b in written], sorted(b["box"].x for b in written))  # in the order written
        decision = next(b for b in row if "残る" in b.text)
        end = boxes["終わり"]
        self.assertGreater(end.y, decision.y + decision.h)  # below its decision
        self.assertEqual([str(w) for w in d.warnings], [])
        lanes = [e for e in d.layout["edges"] if len(e["points"]) == 2 and e["points"][0][1] == e["points"][1][1]
                 and e["points"][0][1] < min(b.y for b in row)]
        self.assertTrue(lanes)  # a line back runs above the row

    def test_a_direction_not_known_is_refused(self):
        with self.assertRaises(ShapesError) as caught:
            drawn(dict(self.BOOKS, direction="left"))
        self.assertEqual(caught.exception.diagnostics[0].code, "BAD_VALUE")

    def test_a_flow_too_tall_for_a_slide_is_told_it_fits_across(self):
        from drawsmith.patterns import fits_whole, turned

        tall = {"pattern": "flow", "steps": [{"text": f"手順 {i} を行う"} for i in range(1, 8)]}
        text = json.dumps(tall, ensure_ascii=False)
        self.assertFalse(fits_whole(tall, text, "f", 18, (30, 14)))
        self.assertTrue(fits_whole(turned(tall), text, "f", 18, (30, 14)))
        self.assertIsNone(turned(dict(tall, direction="right")))


class FlowSplitTest(unittest.TestCase):
    """Advice to split a flow can be followed as written: a first part that
    stops before the ends its decisions reach would point at steps it lacks."""

    LOGIN = {"pattern": "flow", "numbered": True, "size": [30, 14], "font_size": 24, "steps": [
        {"text": "ログイン画面を開く"}, {"text": "ID とパスワードを入力する"},
        {"id": "q1", "text": "パスワードが正しい？", "no": "fail"},
        {"id": "q2", "text": "二要素認証に成功？", "no": "lock"},
        {"text": "セッションを作る"}, {"text": "監査ログに書く"},
        {"id": "ok", "text": "ホーム画面へ", "end": True, "style": "success"},
        {"id": "fail", "text": "エラーを表示", "end": True, "style": "danger"},
        {"id": "lock", "text": "アカウントをロック", "end": True, "style": "warning"},
    ]}

    def test_the_first_part_takes_the_ends_it_reaches_and_draws(self):
        [warning] = [w for w in drawn(self.LOGIN).warnings if w.code == "PATTERN_OVERFLOW"]
        first = int(re.search(r"steps の最初の (\d+) 個まで", warning.message).group(1))
        kept = self.LOGIN["steps"][:first]
        reached = {s[k] for s in kept for k in ("yes", "no") if k in s}
        ends = [s for s in self.LOGIN["steps"][first:] if s.get("id") in reached]
        for end in ends:
            self.assertIn(f"「{end['text']}」", warning.message)
        drawn({**self.LOGIN, "steps": kept + ends})  # as advised: no step pointing nowhere

    def test_a_line_to_a_later_step_is_told_how_to_end(self):
        from drawsmith.patterns import part_note

        data = {"pattern": "flow", "steps": [{"text": "a"}, {"id": "q", "text": "b?", "no": "d"}, {"text": "c"}, {"id": "d", "text": "d"}]}
        note = part_note(data, 2)
        self.assertIn("「b?」の no", note)  # the field to change, named by the step's text
        self.assertIn("次の図へ", note)

    def test_lines_back_from_the_second_figure_are_told_how_to_end(self):
        from drawsmith.patterns import part_note

        data = {"pattern": "flow", "steps": [
            {"text": "受ける"}, {"id": "chk", "text": "在庫がある？", "no": "wait"}, {"text": "送る"}, {"text": "請求する"},
            {"id": "wait", "text": "入荷を待つ", "next": "chk"}, {"id": "end", "text": "完了", "end": True}]}
        note = part_note(data, 2)
        self.assertIn("「在庫がある？」の no", note)
        self.assertIn("「入荷を待つ」の next（「在庫がある？」へ戻る）", note)
        self.assertIn("前の図へ", note)

    def test_a_part_ending_at_a_decision_goes_on_to_the_next_figure(self):
        # Cut after "パスワードが正しい？": its "yes" is the next figure, not the
        # end carried along after it (which would make both answers one step).
        from drawsmith.patterns.flow import first_part

        part = first_part(self.LOGIN, 3)
        decision = part["steps"][2]
        self.assertEqual(decision["yes"], "_continued")
        drawn(part)

    def test_a_cut_that_leaves_only_ends_is_not_offered(self):
        from drawsmith.patterns.flow import first_part

        self.assertIsNone(first_part(self.LOGIN, 6))  # the rest is three ends the first part reaches or not
        self.assertIsNotNone(first_part(self.LOGIN, 4))


class UnknownKeyTest(unittest.TestCase):
    def test_a_close_guess_comes_with_every_name_there_is(self):
        # kind looks close to id, which means something else: the names allowed are listed too.
        with self.assertRaises(ShapesError) as caught:
            drawn({"pattern": "flow", "steps": [{"text": "a", "kind": "success"}, {"text": "b"}]})
        [error] = caught.exception.diagnostics
        self.assertEqual(error.code, "UNKNOWN_KEY")
        self.assertIn("使えるのは end, highlight, id, next, no, style, text, yes", error.message)


class LayersLayoutTest(unittest.TestCase):
    def test_long_names_stay_whole_and_inside_their_band(self):
        # A name wrapped to three lines spilled into the next band; a katakana word
        # longer than the name column was broken inside (パブリックサ / ブネット).
        d = drawn({"pattern": "layers", "layers": [
            {"label": "利用者", "items": ["ブラウザ"]},
            {"label": "パブリックサブネット", "items": ["CDN", "ロードバランサー"]},
            {"label": "プライベートサブネット（アプリ）", "items": ["アプリ 1", "アプリ 2", "アプリ 3", "ワーカー"]},
            {"label": "プライベートサブネット（データ）", "items": ["キャッシュ", "DB 主", "DB 複製", "キュー"]}]})
        self.assertEqual([str(w) for w in d.warnings], [])
        names = [t["text"] for t in d.layout["texts"] if "サブネット" in t["text"]]
        self.assertEqual(len(names), 3)
        self.assertTrue(all(n.splitlines()[0].endswith("サブネット") for n in names), names)


class SequencePowerPointTest(TempDirCase):
    def test_one_group_theme_colours_and_text_at_size(self):
        src = self.write("注文の流れ.shapes.json", json.dumps(BANDS, ensure_ascii=False))
        result = render(src, formats=["pptx"])
        self.assertTrue(result.ok, result.errors)
        with zipfile.ZipFile(self.dir / "注文の流れ.pptx") as z:
            xml = z.read("ppt/slides/slide1.xml").decode("utf-8")
        self.assertEqual(xml.count("<p:grpSp>"), 1)
        sizes = set(re.findall(r'<a:rPr[^>]*\bsz="(\d+)"', xml))
        self.assertIn("1800", sizes)  # 18 pt on the slide, as asked
        self.assertFalse({s for s in sizes if int(s) < 1200}, sizes)
        self.assertIn('<a:schemeClr val="accent1">', xml)  # the highlighted heading follows the deck
        self.assertNotIn("srgbClr", re.sub(r"<a:srgbClr val=\"(FFFFFF)\"/>", "", xml))


if __name__ == "__main__":
    unittest.main()

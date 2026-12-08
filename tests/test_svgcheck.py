"""Problems read from a figure an engine laid out (Mermaid, Graphviz): a line through
text other than its own label, text on text, text cut off at the edge. The engines
report none of it; without this check such a figure passed with no warning."""

import unittest

from helpers import TempDirCase

from drawsmith import render
from drawsmith.adapters.graphviz import GraphvizAdapter
from drawsmith.adapters.mermaid import MermaidAdapter
from drawsmith.svgcheck import problems

GRAPHVIZ = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 200">
<g class="graph" transform="translate(4 196)">
<g id="node1" class="node"><title>a</title><text text-anchor="middle" x="60" y="-100" font-size="14">受付</text></g>
<g id="node2" class="node"><title>b</title><text text-anchor="middle" x="300" y="-100" font-size="14">審査</text></g>
<g id="node3" class="node"><title>c</title><text text-anchor="middle" x="180" y="-104" font-size="14">真ん中の箱</text></g>
<g id="edge1" class="edge"><title>a&#45;&gt;b</title><path fill="none" d="M80,-104C150,-104 220,-104 280,-104"/>
<text text-anchor="middle" x="180" y="-130" font-size="14">書類</text></g>
<g id="edge2" class="edge"><title>a&#45;&gt;c</title><path fill="none" d="M60,-90L60,-20"/>
<text text-anchor="middle" x="60" y="-40" font-size="14">自分のラベル</text></g>
<text text-anchor="middle" x="200" y="-192" font-size="14">上で切れる</text>
</g></svg>"""


class ReadTest(unittest.TestCase):
    def test_each_kind_of_problem_is_found(self):
        found = problems(GRAPHVIZ.encode("utf-8"), "graphviz")
        codes = {code for code, _ in found}
        self.assertEqual(codes, {"LINE_OVER_TEXT", "TEXT_CLIPPED"})
        messages = " ".join(m for _, m in found)
        self.assertIn("線（a → b）が文字「真ん中の箱」の上を通っている", messages)
        self.assertIn("文字「上で切れる」が図の外にはみ出して切れる", messages)

    def test_a_lines_own_label_and_the_boxes_it_joins_are_not_reported(self):
        messages = " ".join(m for _, m in problems(GRAPHVIZ.encode("utf-8"), "graphviz"))
        self.assertNotIn("自分のラベル", messages)
        self.assertNotIn("「受付」", messages)
        self.assertNotIn("「審査」", messages)

    def test_text_on_text(self):
        svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 100">
<text x="100" y="50" font-size="16" text-anchor="middle">重なる文字</text>
<text x="110" y="52" font-size="16" text-anchor="middle">もう一つ</text></svg>"""
        self.assertEqual([c for c, _ in problems(svg.encode("utf-8"), "graphviz")], ["TEXT_OVERLAP"])

    def test_a_drawing_with_entities_is_not_read(self):
        svg = b'<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY a "x">]><svg xmlns="http://www.w3.org/2000/svg"><text>&a;</text></svg>'
        self.assertEqual(problems(svg, "graphviz"), [])


@unittest.skipIf(GraphvizAdapter().missing(), "Graphviz がない")
def plantuml(note: bool) -> bytes:
    """A PlantUML sequence diagram as it writes it: the lifelines first, then a
    message whose label spans the middle participant, or a note over its lifeline."""
    over = (
        '<path d="M80,60 L80,90 L200,90 L200,60 Z" fill="#FEFFDD"/><text x="90" y="80" font-size="13">監査ログも書く</text>'
        if note else
        '<g class="message" id="msg1"><line x1="20" y1="80" x2="250" y2="80"/><text x="30" y="75" font-size="13">在庫を問い合わせる長い文</text></g>'
    )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 200">'
        '<g class="participant-lifeline" id="p1"><rect x="16" y="40" width="8" height="140" fill="#000" fill-opacity="0"/>'
        '<line x1="20" y1="40" x2="20" y2="180"/></g>'
        '<g class="participant-lifeline" id="p2"><line x1="120" y1="40" x2="120" y2="180"/></g>'
        '<g class="participant-lifeline" id="p3"><line x1="250" y1="40" x2="250" y2="180"/></g>'
        + over + "</svg>"
    ).encode("utf-8")


class PlantUmlTest(unittest.TestCase):
    def test_a_lifeline_through_a_message_label_is_found(self):
        found = problems(plantuml(note=False), "plantuml")
        self.assertIn(("LINE_OVER_TEXT", "線（生存線）が文字「在庫を問い合わせる長い文」の上を通っている"), found)

    def test_a_note_drawn_over_a_lifeline_hides_it(self):
        self.assertEqual(problems(plantuml(note=True), "plantuml"), [])


class GraphvizTest(TempDirCase):
    def test_a_clean_figure_has_no_warning(self):
        src = self.write("流れ.dot", 'digraph { rankdir=LR; node [shape=box]; 受付 -> 審査 [label="書類"]; 審査 -> 承認 [label="OK"]; '
                                     '審査 -> 差し戻し [label="不備"]; 差し戻し -> 受付; }')
        result = render(src, formats=["svg"])
        self.assertEqual([w.code for w in result.warnings], [])


@unittest.skipIf(MermaidAdapter().missing(), "mermaid-cli がない（drawsmith setup mermaid）")
class MermaidTest(TempDirCase):
    def test_clean_figures_have_no_warning(self):
        flow = ("flowchart TD\n  start([開始]) --> q1{入力は正しい？}\n  q1 -->|いいえ| err[エラーを表示]\n"
                "  q1 -->|はい| q2{在庫がある？}\n  q2 -->|いいえ| wait[入荷を待つ] --> q2\n  q2 -->|はい| ship[出荷する] --> done([終了])\n")
        states = "stateDiagram-v2\n  [*] --> 待機\n  待機 --> 処理中: 依頼を受ける\n  処理中 --> 完了: 成功\n  処理中 --> 待機: 再試行\n  完了 --> [*]\n"
        for name, text in (("流れ.mmd", flow), ("状態.mmd", states)):
            with self.subTest(name):
                result = render(self.write(name, text), formats=["svg"])
                self.assertEqual([w.message for w in result.warnings], [])

    def test_a_message_across_a_participant_is_reported(self):
        # From the browser to the auth server, past the app server: its lifeline runs through the label.
        text = ("sequenceDiagram\n  participant B as ブラウザ\n  participant A as アプリサーバー\n  participant S as 認証サーバー\n"
                "  B->>S: 認可リクエストを送る（クライアント ID と戻り先）\n  S-->>B: ログイン画面\n")
        result = render(self.write("順番.mmd", text), formats=["svg"])
        crossed = [w for w in result.warnings if w.code == "LINE_OVER_TEXT"]
        self.assertTrue(crossed, [w.message for w in result.warnings])
        self.assertIn("participant の順", crossed[0].message)


if __name__ == "__main__":
    unittest.main()

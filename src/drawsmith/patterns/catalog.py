"""The patterns there are, by name, and what each is for (for the gallery and the guide)."""

from pathlib import Path

from . import compare, cycle, flow, hub, lanes, layers, matrix, numbers, sequence, states, steps, timeline, tree

PATTERNS = {
    "sequence": sequence,
    "flow": flow,
    "lanes": lanes,
    "states": states,
    "steps": steps,
    "compare": compare,
    "layers": layers,
    "timeline": timeline,
    "cycle": cycle,
    "matrix": matrix,
    "tree": tree,
    "hub": hub,
    "numbers": numbers,
}

# What each pattern says, in the words of the slide it is for.
PURPOSE = {
    "sequence": "やりとりの順番（誰が誰に何を送るか）",
    "flow": "手順と分岐・繰り返し（番号付きのフローチャート）",
    "lanes": "立場をまたぐ流れ（誰が何をして、何を渡すか）",
    "states": "状態の変化を段ごとに（並べ替えの各段など）",
    "steps": "数段の工程を左から右へ（各段の説明つき）",
    "compare": "前と後、案 A と案 B を項目ごとに比べる",
    "layers": "構成・階層（上から下への層）",
    "timeline": "時系列・予定（いまどこか）",
    "cycle": "繰り返す流れ（PDCA など）",
    "matrix": "2 つの軸で分類（2×2 など）",
    "tree": "全体と部分（組織、分解、木構造）",
    "hub": "中心と周り（共通の基盤とつながるもの）",
    "numbers": "要点の数値を大きく（比較と結論）",
}

EXAMPLES = Path(__file__).resolve().parent / "examples"


def example_path(name: str) -> Path:
    """The example source of a pattern: the kind of slide figure it is for."""
    return EXAMPLES / f"{name}.shapes.json"

"""Tree: a whole and its parts (an organisation, a breakdown, a module tree).

    {"pattern": "tree",
     "root": {"text": "注文システム", "children": [
       {"text": "受付", "children": [{"text": "画面"}, {"text": "API"}]},
       {"text": "在庫", "highlight": true},
       {"text": "請求", "children": [{"text": "請求書"}, {"text": "入金消込"}]}]}}

Top down. Leaves are spaced evenly and each parent sits centred over its
children, the lines from it splitting at one height, so every level is one
row. Boxes of a level are one size. The root is outlined in the accent; a
highlighted part (the root too) is filled with it.
"""

from __future__ import annotations

from .base import Figure, Source, box_size, check_keys, flag, text_of, wrap

KEYS = {"root"}
MAX_DEPTH = 5


def layout(src: Source, data: dict, fig: Figure, area) -> None:
    t = fig.tokens
    body = t.body

    def read(node, path, depth):
        line = src.at(*path)
        if isinstance(node, str):
            node = {"text": node}
        if not isinstance(node, dict):
            src.error(line, "木の節は {\"text\": ..., \"children\": [...]} か文字にする")
            return None
        check_keys(src, "", node, {"text", "children", "highlight"}, line)
        if depth > MAX_DEPTH:
            src.error(line, f"木は {MAX_DEPTH} 段まで（深いところは別の図に分ける）")
            return None
        children = node.get("children", [])
        if not isinstance(children, list):
            src.error(line, "children は節を並べる（[...]）")
            children = []
        kids = [k for k in (read(c, (*path, "children", n), depth + 1) for n, c in enumerate(children)) if k]
        return {"text": text_of(src, node.get("text"), "text ", line), "children": kids,
                "highlight": flag(src, node, "highlight", "", line), "line": line, "depth": depth}

    root = read(data.get("root"), ("root",), 0)
    src.raise_errors()

    levels: dict[int, list] = {}

    def collect(node):
        levels.setdefault(node["depth"], []).append(node)
        for kid in node["children"]:
            collect(kid)

    collect(root)
    leaves = sum(1 for nodes in levels.values() for n in nodes if not n["children"])
    for depth, nodes in levels.items():
        width = t.em(8) if not area else max(t.em(5), min(t.em(9), area[0] / max(leaves, 1) - t.em(0.6)))
        for n in nodes:
            n["wrapped"] = wrap(n["text"], width - 2 * t.pad, body)
        w = max(box_size(n["wrapped"], body, t, min_w=t.em(4))[0] for n in nodes)
        h = max(box_size(n["wrapped"], body, t)[1] for n in nodes)
        for n in nodes:
            n["w"], n["h"] = w, h
    slot = max(n["w"] for nodes in levels.values() for n in nodes) + t.em(0.6)
    level_gap = t.em(1.6)
    tops, y = {}, 0.0
    for depth in sorted(levels):
        tops[depth] = y
        y += max(n["h"] for n in levels[depth]) + level_gap

    cursor = [0.0]

    def place(node):
        if node["children"]:
            for kid in node["children"]:
                place(kid)
            node["cx"] = (node["children"][0]["cx"] + node["children"][-1]["cx"]) / 2
        else:
            node["cx"] = cursor[0] + slot / 2
            cursor[0] += slot

    place(root)

    def draw(node):
        fig.at = node["line"]
        if node["highlight"]:
            style = "strong"  # the one part the slide is about
        elif node["depth"] == 0:
            style = "emphasis"
        else:
            style = "subtle" if node["children"] else "default"
        node["id"] = fig.box(node["cx"] - node["w"] / 2, tops[node["depth"]], node["w"], node["h"], node["wrapped"],
                             kind="round" if node["children"] or node["depth"] == 0 else "rect", style=style,
                             bold=bool(node["children"]) or node["depth"] == 0)
        for kid in node["children"]:
            draw(kid)
            fig.at = kid["line"]
            fig.line(node["id"], kid["id"], route="elbow", first="v", from_side="bottom", to_side="top")

    draw(root)

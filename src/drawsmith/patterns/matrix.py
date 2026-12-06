"""Matrix: things sorted on two axes (a 2 x 2, or up to 4 x 4).

    {"pattern": "matrix",
     "x": {"label": "効果", "values": ["小さい", "大きい"]},
     "y": {"label": "手間", "values": ["少ない", "多い"]},
     "cells": [["すぐやる", "計画してやる"], ["やらない", "考える"]],
     "highlight": [[0, 0]]}

cells[row][column], the first row at the bottom ("y" values go up, as on a
graph) and the first column at the left. The axis names run along the
outside with an arrow showing which way is more; each column and row is
named at its edge. Highlighted cells (by [row, column]) are filled with the
accent: where the slide says to go.
"""

from __future__ import annotations

from .base import Figure, Source, box_size, check_keys, measure, text_of, wrap

KEYS = {"x", "y", "cells", "highlight"}


def _axis(src: Source, data: dict, key: str) -> dict:
    line = src.at(key)
    axis = data.get(key)
    if not isinstance(axis, dict):
        src.error(line, f'{key} は {{"label": "効果", "values": ["小さい", "大きい"]}} の形にする')
        return {"label": "", "values": []}
    check_keys(src, f"{key} ", axis, {"label", "values"}, line)
    values = axis.get("values")
    if not isinstance(values, list) or not 2 <= len(values) <= 4 or not all(isinstance(v, str) for v in values):
        src.error(line, f"{key} の values に目盛りを 2 から 4 つ、文字で並べる")
        values = []
    return {"label": text_of(src, axis.get("label"), f"{key} の label ", line, required=False), "values": values}


def layout(src: Source, data: dict, fig: Figure, area) -> None:
    t = fig.tokens
    body, small = t.body, t.small
    x_axis, y_axis = _axis(src, data, "x"), _axis(src, data, "y")
    cells = data.get("cells")
    cols, rows = len(x_axis["values"]), len(y_axis["values"])
    if not (isinstance(cells, list) and len(cells) == rows and all(isinstance(r, list) and len(r) == cols for r in cells)):
        src.error(src.at("cells"), f"cells は y の値の数（{rows}）だけ行を、各行に x の値の数（{cols}）だけ文字を並べる（最初の行がいちばん下）")
        src.raise_errors()
    highlight = data.get("highlight", [])
    if not isinstance(highlight, list) or not all(
        isinstance(h, list) and len(h) == 2 and all(isinstance(i, int) and not isinstance(i, bool) for i in h)
        and 0 <= h[0] < rows and 0 <= h[1] < cols for h in highlight
    ):
        src.error(src.at("highlight"), "highlight は [行, 列] を並べる（0 から。行は 0 が下）", "BAD_VALUE")
        highlight = []
    src.raise_errors()

    texts = [[str(c) if c is not None else "" for c in row] for row in cells]
    natural = max(box_size(wrap(c, t.em(8), body), body, t, min_w=t.em(6))[0] for row in texts for c in row)
    y_tick_w = max(measure(v, small)[0] for v in y_axis["values"]) + t.em(0.6)
    if area:
        natural = max(natural, (area[0] - y_tick_w - t.em(0.5)) / cols)
    w = natural
    h = max(max(box_size(wrap(c, w - 2 * t.pad, body), body, t)[1] for row in texts for c in row), w * 0.55)
    gap = t.em(0.25)
    x0 = y_tick_w
    top = (measure(y_axis["label"], body)[1] + t.em(0.4)) if y_axis["label"] else 0
    marked = {tuple(h_) for h_ in highlight}
    for r in range(rows):
        for c in range(cols):
            x = x0 + c * (w + gap)
            y = top + (rows - 1 - r) * (h + gap)
            fig.at = src.at("cells", r, c)
            fig.box(x, y, w, h, wrap(texts[r][c], w - 2 * t.pad, body), kind="rect",
                    style="strong" if (r, c) in marked else "subtle", bold=(r, c) in marked)
    fig.at = src.at("y")
    grid_h = rows * h + (rows - 1) * gap
    for r, value in enumerate(y_axis["values"]):
        y = top + (rows - 1 - r) * (h + gap) + h / 2
        fig.text(x0 - t.em(0.35), y, value, size=small, anchor="end", style="muted")
    if y_axis["label"]:
        # The axis names say which way is more: up, and to the right.
        fig.text(x0, measure(y_axis["label"], body)[1] / 2, f"{y_axis['label']} ↑", size=body, bold=True)
    fig.at = src.at("x")
    grid_w = cols * w + (cols - 1) * gap
    tick_y = top + grid_h + t.em(0.25) + measure("あ", small)[1] / 2
    for c, value in enumerate(x_axis["values"]):
        fig.text(x0 + c * (w + gap) + w / 2, tick_y, value, size=small, anchor="middle", style="muted")
    if x_axis["label"]:
        title_y = tick_y + measure("あ", small)[1] / 2 + t.em(0.35) + measure(x_axis["label"], body)[1] / 2
        fig.text(x0 + grid_w, title_y, f"{x_axis['label']} →", size=body, bold=True, anchor="end")

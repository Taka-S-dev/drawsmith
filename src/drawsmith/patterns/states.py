"""States: how something changes, step by step, one row per step.

    {"pattern": "states",
     "rows": [
       {"cells": ["A", "B", "C", "D"], "text": "受付開始"},
       {"cells": ["A", {"text": "B", "as": "focus"}, "C", "D"], "text": "1 件目：B が予約される"},
       {"cells": ["A", "B", "|", "C", "D"], "text": "2 つの部屋に分ける"}],
     "legend": {"focus": "この件で予約された", "done": "予約済み"}}

Every cell is one size, so the columns line up from row to row and the change
is what the eye sees. A cell "as" focus (what moved now) or done (what is
settled) is filled with one of the two accents; "dim" greys it out. "|" in a
row leaves a gap: a list split into parts. The row's text sits to the right,
all rows starting at one line.
"""

from __future__ import annotations

from .base import Figure, Source, box_size, check_keys, entries, flag, measure, text_of, wrap

KEYS = {"rows", "legend", "numbered"}
STATES = {"focus": "strong2", "done": "strong", "dim": "muted", "plain": "subtle"}  # dim: white, grey text


def layout(src: Source, data: dict, fig: Figure, area) -> None:
    t = fig.tokens
    body, small = t.body, t.small
    rows = entries(src, data.get("rows"), ("rows",), "rows", {"cells"},
                   '[{"cells": [5, 2, 4], "text": "はじめ"}, ...]', low=1, high=16, required=False, split=True, numbered=bool(data.get("numbered")))
    for n, row in enumerate(rows):
        cells = []
        raw = row.get("cells")
        if not isinstance(raw, list) or not raw:
            src.error(row["line"], f'rows[{n}] の cells に値を並べる（[5, 2, {{"text": 4, "as": "focus"}}, "|", 1]）')
            continue
        for k, cell in enumerate(raw):
            line = src.at("rows", n, "cells", k)
            if cell == "|":
                cells.append(None)
                continue
            if isinstance(cell, dict):
                check_keys(src, f"rows[{n}] の cells[{k}] ", cell, {"text", "as"}, line)
                state = cell.get("as", "plain")
                if state not in STATES:
                    src.error(line, f"rows[{n}] の cells[{k}] の as は {', '.join(STATES)} のどれか（いまは {state!r}）", "BAD_VALUE")
                    state = "plain"
                cells.append((text_of(src, cell.get("text"), f"rows[{n}] の cells[{k}] の text ", line), state))
            elif isinstance(cell, (str, int, float)) and not isinstance(cell, bool):
                cells.append((str(cell), "plain"))
            else:
                src.error(line, f"rows[{n}] の cells[{k}] は値か {{\"text\": ..., \"as\": \"focus\"}} にする")
        row["cells"] = cells
    legend = data.get("legend", {})
    if not isinstance(legend, dict) or not all(k in STATES and isinstance(v, str) for k, v in legend.items()):
        src.error(src.at("legend"), f'legend は {{"focus": "この件で予約された", "done": "予約済み"}} の形（使える色: {", ".join(STATES)}）', "BAD_VALUE")
        legend = {}
    numbered = flag(src, data, "numbered", "", src.at("numbered"))
    src.raise_errors()

    # One cell size for all: the widest value, made square at least.
    values = [c[0] for row in rows for c in row["cells"] if c]
    side = max(max((max(box_size(v, body, t)) for v in values), default=0), t.em(1.9))
    gap = t.em(0.18)
    split = t.em(0.9)
    row_gap = t.em(0.45)

    def width(cells) -> float:
        w = 0.0
        for k, cell in enumerate(cells):
            if cell is None:
                w += split - gap
                continue
            w += side + (gap if k < len(cells) - 1 else 0)
        return w

    text_x = max(width(row["cells"]) for row in rows) + t.em(1.4)
    text_room = (area[0] - text_x) if area else t.em(30)
    y = 0.0
    number = 0
    for n, row in enumerate(rows):
        fig.at = row["line"]
        x = 0.0
        for cell in row["cells"]:
            if cell is None:
                x += split - gap
                continue
            value, state = cell
            fig.box(x, y, side, side, value, kind="rect", style=STATES[state], bold=True)
            x += side + gap
        if row["text"]:
            number += 1  # rows with text are the steps; a row without one is not counted
            label = f"{_circled(number)} {row['text']}" if numbered else row["text"]
            wrapped = wrap(label, max(text_room, t.em(8)), body)
            fig.text(text_x, y + side / 2, wrapped, size=body)
        y += side + row_gap
    if legend:
        fig.at = src.at("legend")
        y += t.em(0.4)
        x = 0.0
        key = t.em(0.8)
        for state, words in legend.items():
            fig.box(x, y, key, key, kind="rect", style=STATES[state])
            fig.text(x + key + t.em(0.35), y + key / 2, words, size=small)
            x += key + t.em(0.35) + measure(words, small)[0] + t.em(1.4)


def _circled(n: int) -> str:
    from .base import circled

    return circled(n)

"""Compare: two (or three) things side by side, point by point.

    {"pattern": "compare", "arrow": true,
     "columns": [
       {"label": "今（手作業）", "items": ["集計に 2 時間", "転記ミスが月 3 件"]},
       {"label": "導入後", "items": ["集計は 5 分", "転記ミスは 0 件"], "highlight": true}]}

Columns of one width with a heading each; the n-th point of every column on
one row, the rows as tall as their tallest point, so a point reads across
against its counterpart. With "arrow", a wide arrow between the columns says
"from this to that" (before and after). The highlighted column, the one the
slide argues for, has a solid heading and an accent outline.
"""

from __future__ import annotations

from .base import Figure, Source, box_size, check_keys, entries, flag, measure, text_of, wrap

KEYS = {"columns", "arrow"}


def layout(src: Source, data: dict, fig: Figure, area) -> None:
    t = fig.tokens
    body = t.body
    raw = data.get("columns")
    if not isinstance(raw, list) or not 2 <= len(raw) <= 3:
        src.error(src.at("columns"), 'columns に比べるものを 2 つか 3 つ並べる（[{"label": "今", "items": [...]}, ...]）')
        src.raise_errors()
    columns = []
    for n, column in enumerate(raw):
        line = src.at("columns", n)
        if not isinstance(column, dict):
            src.error(line, f"columns[{n}] は {{\"label\": ..., \"items\": [...]}} の形にする")
            continue
        check_keys(src, f"columns[{n}] ", column, {"label", "items", "highlight"}, line)
        items = entries(src, column.get("items"), ("columns", n, "items"), f"columns[{n}] の items", set(),
                        '["集計に 2 時間", ...]', low=1, high=8)
        columns.append({"label": text_of(src, column.get("label"), f"columns[{n}] の label ", line), "items": items,
                        "highlight": flag(src, column, "highlight", f"columns[{n}] ", line), "line": line})
    arrow = flag(src, data, "arrow", "", src.at("arrow"))
    if arrow and len(columns) != 2:
        src.error(src.at("arrow"), "arrow は前と後の 2 つを比べるときだけ（3 つの案は並べて比べる。矢印は順番に見える）", "BAD_VALUE")
    src.raise_errors()

    count = len(columns)
    between = t.em(2.4) if arrow else t.em(0.8)
    natural = max(max(box_size(wrap(i["text"], t.em(11), body), body, t)[0] for i in c["items"]) for c in columns)
    natural = max(natural, max(measure(c["label"], body)[0] + 2 * t.pad for c in columns), t.em(8))
    w = natural if not area else max(natural, (area[0] - between * (count - 1)) / count)
    head_h = max(box_size(wrap(c["label"], w - 2 * t.pad, body), body, t)[1] for c in columns)
    rows = max(len(c["items"]) for c in columns)
    heights = []
    for r in range(rows):
        texts = [wrap(c["items"][r]["text"], w - 2 * t.pad, body) for c in columns if r < len(c["items"])]
        heights.append(max(box_size(x, body, t)[1] for x in texts))
    gap = t.em(0.35)
    for n, column in enumerate(columns):
        x = n * (w + between)
        fig.at = column["line"]
        fig.box(x, 0, w, head_h, wrap(column["label"], w - 2 * t.pad, body), kind="rect",
                style="strong" if column["highlight"] else "subtle", bold=True)
        y = head_h + gap
        for r in range(rows):
            if r < len(column["items"]):
                item = column["items"][r]
                fig.at = item["line"]
                fig.box(x, y, w, heights[r], wrap(item["text"], w - 2 * t.pad, body), kind="rect",
                        style="emphasis" if column["highlight"] else "default")
            y += heights[r] + gap
    if arrow:
        total = head_h + gap + sum(heights) + gap * (rows - 1)
        for n in range(count - 1):
            x0 = n * (w + between) + w + t.em(0.5)
            x1 = (n + 1) * (w + between) - t.em(0.5)
            fig.at = columns[n]["line"]
            fig.line((x0, total / 2), (x1, total / 2), arrow=True, width=round(t.stroke * 2, 2))

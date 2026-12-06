"""Numbers: a few figures that make the point, large, side by side.

    {"pattern": "numbers",
     "items": [
       {"label": "これまで", "value": "4.5", "unit": "時間"},
       {"label": "導入後", "value": "0.5", "unit": "時間"},
       {"value": "約 9 倍", "text": "返答までの平均", "highlight": true}]}

Cards of one size in a row, laid out alike: the label above in body text,
the value about two and a half times larger and bold with its unit, a note
below in small text, each on a row shared by every card, all centred. One
card can be highlighted (solid accent, light text): the conclusion the
others lead to.
"""

from __future__ import annotations

from .base import Figure, Source, entries, flag, measure, wrap

KEYS = {"items"}


def layout(src: Source, data: dict, fig: Figure, area) -> None:
    t = fig.tokens
    body, small = t.body, t.small
    big = body * 2.4
    items = entries(src, data.get("items"), ("items",), "items", {"label", "value", "unit", "highlight"},
                    '[{"label": "今", "value": "337", "unit": "ミリ秒"}, ...]', low=1, high=5, required=False)
    for n, item in enumerate(items):
        if not isinstance(item.get("value"), (str, int, float)) or isinstance(item.get("value"), bool):
            src.error(item["line"], f"items[{n}] に value（大きく見せる数）を書く")
        item["highlight"] = flag(src, item, "highlight", f"items[{n}] ", item["line"])
        for key in ("label", "unit"):
            if key in item and not isinstance(item[key], str):
                src.error(item["line"], f"items[{n}] の {key} は文字にする", "BAD_VALUE")
    src.raise_errors()

    pad = t.em(0.9)
    gap = t.em(0.8)
    between = t.em(0.3)
    count = len(items)
    natural = max(_card_width(i, body, small, big, t) for i in items)
    card_w = natural if not area else max(natural, (area[0] - gap * (count - 1)) / count)
    inner = card_w - 2 * pad
    # One layout for every card: the label, the value and the note each on a row
    # shared by all cards, centred, so the numbers line up across the row.
    labels = [wrap(i.get("label", ""), inner, body) if i.get("label") else "" for i in items]
    notes = [wrap(i["text"], inner, small) if i["text"] else "" for i in items]
    label_h = max((measure(l, body)[1] for l in labels if l), default=0)
    value_h = big * 1.25
    note_h = max((measure(n, small)[1] for n in notes if n), default=0)
    rows = [h for h in (label_h, value_h, note_h) if h]
    card_h = sum(rows) + between * (len(rows) - 1) + 2 * pad
    for n, (item, label, note) in enumerate(zip(items, labels, notes)):
        fig.at = item["line"]
        x = n * (card_w + gap)
        mid = x + card_w / 2
        on_solid = item["highlight"]
        fig.area(x, 0, card_w, card_h, style="strong" if on_solid else "subtle", stroke="none")
        y = pad
        if label_h:
            if label:
                fig.text(mid, y + label_h / 2, label, size=body, style="strong" if on_solid else "default", bold=True, anchor="middle")
            y += label_h + between
        value = str(item["value"]) + (f" {item['unit']}" if item.get("unit") else "")
        fig.text(mid, y + value_h / 2, value, size=big, style="strong" if on_solid else "default", bold=True, anchor="middle")
        y += value_h + between
        if note_h and note:
            fig.text(mid, y + note_h / 2, note, size=small, style="strong" if on_solid else "muted", anchor="middle")


def _card_width(item: dict, body: float, small: float, big: float, t) -> float:
    value = str(item.get("value", "")) + (f" {item['unit']}" if item.get("unit") else "")
    widths = [measure(value, big)[0], min(measure(item.get("label", ""), body)[0], t.em(10)),
              min(measure(item.get("text", ""), small)[0], t.em(12))]
    return max(widths) + 2 * t.em(0.9)

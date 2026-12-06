"""Hub: one thing in the middle that many others connect to.

    {"pattern": "hub", "center": "認証基盤", "arrows": "out",
     "around": ["社内ポータル", "メール", {"text": "経費精算", "label": "SAML"}, "勤怠"]}

The centre is outlined in the accent; the others are spaced evenly round it (an oval, wider
than tall, as a slide is), each joined to the centre by a line, with an
optional label on it. "arrows" says which way things go: "out" from the
centre, "in" to it, "both", or "none".
"""

from __future__ import annotations

import math

from .base import Figure, Source, box_size, entries, flag, text_of, wrap

KEYS = {"center", "around", "arrows"}


def layout(src: Source, data: dict, fig: Figure, area) -> None:
    t = fig.tokens
    body, small = t.body, t.small
    center = text_of(src, data.get("center"), "center ", src.at("center"))
    around = entries(src, data.get("around"), ("around",), "around", {"label", "highlight"},
                     '["社内ポータル", "メール", ...]', low=2, high=10)
    for n, item in enumerate(around):
        item["highlight"] = flag(src, item, "highlight", f"around[{n}] ", item["line"])
        if "label" in item and not isinstance(item["label"], str):
            src.error(item["line"], f"around[{n}] の label は文字にする", "BAD_VALUE")
    arrows = data.get("arrows", "none")
    if arrows not in ("in", "out", "both", "none"):
        src.error(src.at("arrows"), f"arrows は in、out、both、none のどれか（いまは {arrows!r}）", "BAD_VALUE")
    src.raise_errors()

    labels = [wrap(i["text"], t.em(7), body) for i in around]
    w = max(box_size(l, body, t, min_w=t.em(5))[0] for l in labels)
    h = max(box_size(l, body, t)[1] for l in labels)
    centre_text = wrap(center, t.em(7), body)
    cw, ch = box_size(centre_text, body, t, min_w=t.em(6))
    count = len(around)
    # Out far enough that neighbours do not touch and each line has room for its label.
    longest = max((box_size(i.get("label", ""), small, t)[0] for i in around if i.get("label")), default=0)
    ry = max((h + t.em(0.8)) / (2 * math.sin(math.pi / count)) if count > 2 else h * 1.5, ch / 2 + h / 2 + t.em(1.6) + (t.em(1) if longest else 0))
    rx = max(ry * 1.6, cw / 2 + w / 2 + longest + t.em(2.4))
    fig.at = src.at("center")
    hub = fig.box(-cw / 2, -ch / 2, cw, ch, centre_text, kind="round", style="emphasis", bold=True)
    for n, (item, label) in enumerate(zip(around, labels)):
        angle = -math.pi / 2 + 2 * math.pi * n / count
        x, y = rx * math.cos(angle), ry * math.sin(angle)
        fig.at = item["line"]
        other = fig.box(x - w / 2, y - h / 2, w, h, label, kind="round", style="strong" if item["highlight"] else "subtle",
                        bold=item["highlight"])
        head = {"out": "end", "in": "start", "both": "both", "none": "none"}[arrows]
        fig.line(hub, other, arrow=head != "none", head=head if head != "none" else None,
                 label=item.get("label") or None, font_size=round(small, 2) if item.get("label") else None)

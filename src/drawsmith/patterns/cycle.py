"""Cycle: stages that come round again (PDCA, a release cycle, a feedback loop).

    {"pattern": "cycle", "center": "改善の輪", "steps": ["計画", "実行", "評価", "改善"]}

The stages on a circle, clockwise from the top, each joined to the next by an
arrow, the last back to the first. An optional word in the middle names the
cycle. Boxes are one size, so the circle looks even.
"""

from __future__ import annotations

import math

from .base import Figure, Source, box_size, circled, entries, flag, measure, text_of, wrap

KEYS = {"steps", "center", "numbered"}


def layout(src: Source, data: dict, fig: Figure, area) -> None:
    t = fig.tokens
    body = t.body
    steps = entries(src, data.get("steps"), ("steps",), "steps", {"highlight"}, '["計画", "実行", "評価", "改善"]', low=3, high=8)
    for n, step in enumerate(steps):
        step["highlight"] = flag(src, step, "highlight", f"steps[{n}] ", step["line"])
    center = text_of(src, data.get("center"), "center ", src.at("center"), required=False)
    numbered = flag(src, data, "numbered", "", src.at("numbered"))
    src.raise_errors()

    count = len(steps)
    labels = [wrap(f"{circled(n + 1)} {s['text']}" if numbered else s["text"], t.em(6.5), body) for n, s in enumerate(steps)]
    w = max(box_size(l, body, t, min_w=t.em(5))[0] for l in labels)
    h = max(box_size(l, body, t)[1] for l in labels)
    # Far enough out that neighbouring boxes leave room for an arrow between them.
    chord = math.hypot(w, h) + t.em(1.6)
    radius = chord / (2 * math.sin(math.pi / count))
    if center:
        # The name in the middle clear of the boxes at the sides by a good gap.
        cw = measure(wrap(center, t.em(7), body * 1.2), body * 1.2)[0]
        radius = max(radius, (cw / 2 + w / 2 + t.em(1.4)) / 1.15)
    ids = []
    for n, (step, label) in enumerate(zip(steps, labels)):
        angle = -math.pi / 2 + 2 * math.pi * n / count
        cx, cy = radius * math.cos(angle) * 1.15, radius * math.sin(angle)
        fig.at = step["line"]
        ids.append(fig.box(cx - w / 2, cy - h / 2, w, h, label, kind="round", style="strong" if step["highlight"] else "subtle", bold=True))
    for n in range(count):
        fig.at = steps[n]["line"]
        fig.line(ids[n], ids[(n + 1) % count], arrow=True, width=round(t.stroke * 1.4, 2))
    if center:
        fig.at = src.at("center")
        fig.text(0, 0, wrap(center, t.em(7), body * 1.2), size=body * 1.2, bold=True, anchor="middle")

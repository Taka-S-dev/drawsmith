"""Timeline: when things happen, along one line.

    {"pattern": "timeline", "now": "6 月",
     "events": [
       {"when": "4 月", "text": "要件定義"},
       {"when": "6 月", "text": "設計・試作"},
       {"when": "9 月", "text": "本番開始", "highlight": true}]}

One axis, a marker per event at equal spacing; the date above the marker in
bold, what happens below it, wrapped to the space it has. Events before
"now" are done (filled grey markers), "now" is marked in the accent, later
ones are open circles: where the plan stands is seen at a glance.
"""

from __future__ import annotations

from .base import Figure, Source, entries, flag, measure, text_of, wrap

KEYS = {"events", "now"}


def layout(src: Source, data: dict, fig: Figure, area) -> None:
    t = fig.tokens
    body = t.body
    events = entries(src, data.get("events"), ("events",), "events", {"when", "highlight"},
                     '[{"when": "4 月", "text": "要件定義"}, ...]', low=2, high=10, split=True)
    for n, event in enumerate(events):
        event["when"] = text_of(src, event.get("when"), f"events[{n}] の when ", event["line"])
        event["highlight"] = flag(src, event, "highlight", f"events[{n}] ", event["line"])
    now = data.get("now")
    whens = [e["when"] for e in events]
    if now is not None and events and now not in whens:  # events refused already: no second error about them
        src.error(src.at("now"), f"now「{now}」が events の when にない（{', '.join(whens)}）", "BAD_VALUE")
    src.raise_errors()

    count = len(events)
    natural = max(max(measure(e["when"], body)[0], min(measure(e["text"], body)[0], t.em(7))) for e in events) + t.em(1.2)
    step = natural if not area else max(natural, area[0] / count)
    now_index = whens.index(now) if now is not None else None
    marker = t.em(0.75)
    when_h = max(measure(e["when"], body)[1] for e in events)
    axis_y = when_h + t.em(0.5) + marker / 2
    # The axis runs between the markers, not through them.
    sizes = [marker * (1.35 if n == now_index or e["highlight"] else 1) for n, e in enumerate(events)]
    fig.at = src.at("events")
    edges = [0.0] + [step * n + step / 2 for n in range(count)] + [step * count]
    for n in range(count + 1):
        a = edges[n] + (sizes[n - 1] / 2 + 2 if n > 0 else 0)
        b = edges[n + 1] - (sizes[n] / 2 + 2 if n < count else 0)
        if b - a > 2:
            last = n == count
            fig.line((a, axis_y), (b, axis_y), width=round(t.stroke * 1.5, 2), arrow=last, head="end" if last else None)
    for n, event in enumerate(events):
        fig.at = event["line"]
        cx = step * n + step / 2
        if n == now_index:
            style = "strong"
        elif event["highlight"]:
            style = "emphasis"  # a milestone: in the accent, but not where things stand
        elif now_index is not None and n < now_index:
            style = "muted"
        else:
            style = "subtle"
        size = sizes[n]
        fig.box(cx - size / 2, axis_y - size / 2, size, size, kind="ellipse", style=style)
        emphasis = n == now_index or event["highlight"]
        fig.text(cx, when_h / 2, event["when"], size=body, bold=True, anchor="middle", style="emphasis" if emphasis else "default")
        text = wrap(event["text"], step - t.em(0.6), body)
        th = measure(text, body)[1]
        below = axis_y + max(sizes) / 2 + t.em(0.5)  # every text starts on one line
        fig.text(cx, below + th / 2, text, size=body, anchor="middle",
                 style="muted" if now_index is not None and n < now_index else "default")

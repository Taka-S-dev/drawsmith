"""Steps: a few stages in order, left to right, each with what happens in it.

    {"pattern": "steps", "numbered": true,
     "steps": [
       {"text": "受け付け", "detail": "フォームで申し込む"},
       {"text": "審査", "detail": "2 営業日以内", "highlight": true},
       {"text": "契約", "detail": "電子署名で完了"}]}

Boxes of one size in a row with arrows between, numbered ①②③; what happens
in each stage below its box, wrapped to the box's width. One
stage can be highlighted (solid accent). For stages that branch or loop back,
use the flow pattern.
"""

from __future__ import annotations

from .base import Figure, Source, box_size, circled, entries, flag, measure, wrap

KEYS = {"steps", "numbered"}


def layout(src: Source, data: dict, fig: Figure, area) -> None:
    t = fig.tokens
    body = t.body
    steps = entries(src, data.get("steps"), ("steps",), "steps", {"detail", "highlight"},
                    '[{"text": "受け付け", "detail": "フォームで申し込む"}, ...]', low=2, high=7, split=True, numbered=bool(data.get("numbered")))
    for n, step in enumerate(steps):
        step["highlight"] = flag(src, step, "highlight", f"steps[{n}] ", step["line"])
        if "detail" in step and not isinstance(step["detail"], str):
            src.error(step["line"], f"steps[{n}] の detail は文字にする", "BAD_VALUE")
    numbered = flag(src, data, "numbered", "", src.at("numbered"))
    src.raise_errors()

    count = len(steps)
    arrow = t.em(1.5)
    labels = [f"{circled(n + 1)} {s['text']}" if numbered else s["text"] for n, s in enumerate(steps)]
    natural = max(box_size(wrap(l, t.em(7), body), body, t, min_w=t.em(5))[0] for l in labels)
    if area:
        natural = max(natural, min((area[0] - arrow * (count - 1)) / count, t.em(11)))
    w = natural
    wrapped = [wrap(l, w - 2 * t.pad, body) for l in labels]
    h = max(box_size(x, body, t)[1] for x in wrapped)
    ids = []
    for n, (step, text) in enumerate(zip(steps, wrapped)):
        fig.at = step["line"]
        x = n * (w + arrow)
        ids.append(fig.box(x, 0, w, h, text, kind="round", style="strong" if step["highlight"] else "subtle", bold=True))
        if step.get("detail"):
            # What happens in the stage is content, read as much as its name: body size.
            detail = wrap(step["detail"], w + arrow * 0.8, body)  # may use the room under the arrows
            dh = measure(detail, body)[1]
            fig.text(x + w / 2, h + t.em(0.5) + dh / 2, detail, size=body, anchor="middle")
    for n, (a, b) in enumerate(zip(ids, ids[1:])):
        fig.at = steps[n]["line"]
        fig.line(a, b, arrow=True, from_side="right", to_side="left", width=round(t.stroke * 1.3, 2))

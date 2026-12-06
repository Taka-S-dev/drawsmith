"""Lanes: a flow that crosses from one party to another.

    {"pattern": "lanes",
     "lanes": [
       {"label": "申請する人", "passes": "申請書と領収書", "steps": [
         {"text": "領収書", "kind": "data"},
         {"text": "申請書に\\n書く", "kind": "process"},
         {"text": "申請書", "kind": "product"}]},
       {"label": "承認する人", "steps": [
         {"text": "規程と\\n照らす", "kind": "process", "results": [
           {"if": "規程どおり", "text": "承認", "kind": "success"},
           {"if": "不備あり", "text": "差し戻し", "kind": "danger"}]}]}]}

Each lane is a dashed frame with its party's name; inside, steps run left to
right. What passes from one party to the next ("passes") labels the line
between the frames. A step's "results" branch off it, each line labelled
with its condition: the first to the right, the second below. Every lane
is the same height and the steps share one row, so the hand-over is one
straight line. At most two results (right and below); a lane that ends in
results is the last lane. The kind of each step decides its shape and colour.
"""

from __future__ import annotations

from .base import KINDS, Figure, Source, box_size, check_keys, kind_of, measure, text_of, wrap

KEYS = {"lanes"}
LANE_KEYS = {"label", "steps", "passes"}
STEP_KEYS = {"text", "kind", "results"}
RESULT_KEYS = {"if", "text", "kind"}


def layout(src: Source, data: dict, fig: Figure, area) -> None:
    t = fig.tokens
    body, small = t.body, t.small
    raw = data.get("lanes")
    if not isinstance(raw, list) or not raw:
        src.error(src.at("lanes"), 'lanes に、立場ごとのまとまりを並べる（[{"label": "送る人", "steps": [...]}, ...]）')
        src.raise_errors()
    lanes = []
    for n, lane in enumerate(raw):
        line = src.at("lanes", n)
        where = f"lanes[{n}] "
        if not isinstance(lane, dict):
            src.error(line, f"{where}は {{\"label\": ..., \"steps\": [...]}} の形にする")
            continue
        check_keys(src, where, lane, LANE_KEYS, line)
        label = text_of(src, lane.get("label"), f"{where}label ", line)
        passes = text_of(src, lane.get("passes"), f"{where}passes ", line, required=False)
        if passes and n == len(raw) - 1:
            src.error(line, f"{where}passes は次の立場へ渡すもの。最後の立場には書けない")
        steps = []
        if not isinstance(lane.get("steps"), list) or not lane["steps"]:
            src.error(line, f"{where}steps に手順を 1 つ以上並べる")
        for m, step in enumerate(lane.get("steps") or []):
            sline = src.at("lanes", n, "steps", m)
            swhere = f"{where}steps[{m}] "
            if isinstance(step, str):
                step = {"text": step}
            if not isinstance(step, dict):
                src.error(sline, f"{swhere}は {{\"text\": ...}} か文字にする")
                continue
            check_keys(src, swhere, step, STEP_KEYS, sline)
            results = []
            raw_results = step.get("results", [])
            if not isinstance(raw_results, list) or len(raw_results) > 2:
                # Two have a place each (right, below); a third would cross them.
                src.error(sline, f'{swhere}results は分かれ先を 2 つまで並べる（[{{"if": "規程どおり", "text": "承認", "kind": "success"}}, ...]）。'
                          "3 つ以上に分かれるなら flow で描く")
                raw_results = []
            if raw_results and m != len(lane["steps"]) - 1:
                src.error(sline, f"{swhere}results（分かれ先）はその立場の最後の手順にだけ付けられる")
            for k, result in enumerate(raw_results):
                rline = src.at("lanes", n, "steps", m, "results", k)
                if not isinstance(result, dict):
                    src.error(rline, f"{swhere}results[{k}] は {{\"if\": ..., \"text\": ...}} の形にする")
                    continue
                check_keys(src, f"{swhere}results[{k}] ", result, RESULT_KEYS, rline)
                results.append((
                    text_of(src, result.get("if"), f"{swhere}results[{k}] の if ", rline, required=False),
                    text_of(src, result.get("text"), f"{swhere}results[{k}] の text ", rline),
                    kind_of(src, result.get("kind"), f"{swhere}results[{k}] の ", rline, "plain"),
                    rline,
                ))
            steps.append({"text": text_of(src, step.get("text"), f"{swhere}text ", sline),
                          "kind": kind_of(src, step.get("kind"), swhere, sline, "process"), "results": results, "line": sline})
        if steps and steps[-1]["results"] and n < len(raw) - 1:
            src.error(line, f"{where}は最後の手順が結果に分かれているので、次の立場へ渡す線が引けない。"
                            "分かれる手順を最後の立場に置くか、分かれた後の手順を次の立場に書く")
        lanes.append({"label": label, "passes": passes, "steps": steps, "line": line})
    src.raise_errors()

    wrap_w = t.em(7)
    gap = t.em(1.6)  # between steps, room for an arrow
    pad = t.em(0.8)  # inside a lane
    title_h = measure("あ", body)[1] + t.em(0.5)

    # Sizes first: every box in the row as tall as the tallest, so the row is one line.
    def sized(text: str, size=body):
        wrapped = wrap(text, wrap_w, size)
        return wrapped, *box_size(wrapped, size, t, min_w=t.em(3.2))

    for lane in lanes:
        for step in lane["steps"]:
            step["wrapped"], step["w"], step["h"] = sized(step["text"])
            step["outs"] = [(cond, *sized(text), kind, line) for cond, text, kind, line in step["results"]]
    row_h = max(max(s["h"] for s in lane["steps"]) for lane in lanes)
    for lane in lanes:
        for step in lane["steps"]:
            step["h"] = row_h

    row_cy = title_h + pad + row_h / 2
    x = 0.0
    frames = []
    shapes: list[list[str]] = []
    bottom = row_cy + row_h / 2
    for n, lane in enumerate(lanes):
        lx0 = x
        cursor = lx0 + pad
        ids = []
        for step in lane["steps"]:
            shape, style, bold = KINDS[step["kind"]]
            fig.at = step["line"]
            sid = fig.box(cursor, row_cy - row_h / 2, step["w"], row_h, step["wrapped"], kind=shape, style=style, bold=bold)
            ids.append(sid)
            step["id"], step["x"] = sid, cursor
            cursor += step["w"]
            if step["outs"]:
                # First result to the right, on the row; second below the step; third below the first.
                placed = []
                for k, (cond, wrapped, w, h, kind, line) in enumerate(step["outs"]):
                    rshape, rstyle, rbold = KINDS[kind]
                    cond_w, cond_h = measure(cond, small) if cond else (0, 0)
                    fig.at = line
                    if k == 0:
                        rx = cursor + cond_w + t.em(1.6)
                        rid = fig.box(rx, row_cy - h / 2, w, h, wrapped, kind=rshape, style=rstyle, bold=rbold)
                        fig.line(sid, rid, arrow=True, label=cond or None, from_side="right", to_side="left", font_size=round(small, 2))
                        right_end = rx + w
                    else:
                        ry = row_cy + row_h / 2 + max(cond_h, 0) + t.em(1.4)
                        rx = step["x"] + step["w"] / 2 - w / 2
                        rid = fig.box(rx, ry, w, h, wrapped, kind=rshape, style=rstyle, bold=rbold)
                        fig.line(sid, rid, arrow=True, label=cond or None, from_side="bottom", to_side="top", font_size=round(small, 2))
                        bottom = max(bottom, ry + h)
                        right_end = max(right_end, rx + w + (cond_w + 12 if cond else 0))
                    placed.append((rx, rid))
                cursor = max(cursor, right_end)
            cursor += gap
        cursor -= gap
        frames.append([lx0, cursor + pad, lane])
        shapes.append(ids)
        passes_w = measure(lane["passes"], small)[0] if lane["passes"] else 0
        x = cursor + pad + passes_w + t.em(2.4)
        # Steps in a lane follow each other.
        for a, b, step in zip(ids, ids[1:], lane["steps"]):
            fig.at = step["line"]
            fig.line(a, b, arrow=True, from_side="right", to_side="left")
    frame_bottom = bottom + pad
    for lx0, lx1, lane in frames:
        fig.at = lane["line"]
        fig.area(lx0, 0, lx1 - lx0, frame_bottom, style="subtle", dashed=True, label=lane["label"],
                 font_size=round(body, 2), fill=None)
    # Hand-overs: the last step of a lane to the first of the next, straight across.
    for n, lane in enumerate(lanes[:-1]):
        last = lane["steps"][-1]
        fig.at = lane["line"]
        fig.line(last["id"], lanes[n + 1]["steps"][0]["id"], arrow=True, label=lane["passes"] or None,
                 from_side="right", to_side="left", font_size=round(small, 2))

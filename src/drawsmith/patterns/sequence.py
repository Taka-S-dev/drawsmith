"""Sequence: who sends what to whom, in order.

    {"pattern": "sequence",
     "participants": [{"id": "c", "label": "画面"}, {"id": "s", "label": "注文 API", "highlight": true}],
     "numbered": true,
     "steps": [
       {"band": "1. 注文を受ける", "highlight": true, "steps": [
         {"from": "c", "to": "s", "text": "注文を送る"},
         {"from": "s", "to": "c", "text": "受付番号", "reply": true}]},
       {"note": "内容を見直す", "right_of": "c"},
       {"loop": "商品ごと（n 回）", "steps": [...]},
       {"alt": [{"if": "在庫あり", "steps": [...]}, {"if": "在庫なし", "steps": [...]}]},
       {"aside": "ここから先は後から届く"}]}

Laid out so that it reads: participants spaced so every message's label fits
between its two lifelines (or wrapped to fit, in a given size); labels always
above their arrow; lifelines broken where a heading, a label or a note sits
on them; bands of equal width with their heading inside; the highlighted
participant and band headings in the accent colour, the rest grey.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .base import Figure, Source, box_size, check_keys, circled, flag, measure, text_of, wrap

KEYS = {"participants", "steps", "numbered"}
GROUPS = ("band", "loop", "opt", "par", "critical", "group")
MESSAGE_KEYS = {"from", "to", "text", "reply", "both", "dashed", "activate"}
NOTE_KEYS = {"note", "over", "right_of", "left_of", "step"}


@dataclass
class Participant:
    key: str
    label: str
    highlight: bool
    line: int | None


@dataclass
class Message:
    src: int
    dst: int
    text: str
    reply: bool
    both: bool
    dashed: bool
    activate: bool
    line: int | None
    number: int = 0
    wrapped: str = ""


@dataclass
class Note:
    text: str
    cols: list
    side: str | None  # None: over the participants; "right" or "left" of one
    line: int | None
    wrapped: str = ""
    number: int = 0  # a numbered step done by one participant (when "step": true)


@dataclass
class Aside:
    text: str
    line: int | None
    wrapped: str = ""


@dataclass
class Group:
    kind: str
    label: str
    highlight: bool
    sections: list  # [(label, [steps])]
    line: int | None
    cols: tuple = (0, 0)


@dataclass
class Plan:
    participants: list
    steps: list
    numbered: bool
    messages: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    asides: list = field(default_factory=list)


# ---------------------------------------------------------------- reading


def _read(src: Source, data: dict) -> Plan:
    raw = data.get("participants")
    participants: list[Participant] = []
    if not isinstance(raw, list) or len(raw) < 2:
        src.error(src.at("participants"), 'participants に、やりとりする相手を 2 つ以上並べる（[{"id": "b", "label": "ブラウザ"}, ...] か ["ブラウザ", ...]）')
        if not isinstance(raw, list):
            raw = []  # one participant is still read: steps naming it are not wrong as well
    keys: dict[str, int] = {}
    for n, entry in enumerate(raw):
        line = src.at("participants", n)
        if isinstance(entry, str):
            entry = {"id": entry, "label": entry}
        if not isinstance(entry, dict):
            src.error(line, f"participants[{n}] は {{\"id\": ..., \"label\": ...}} か文字にする")
            continue
        check_keys(src, f"participants[{n}] ", entry, {"id", "label", "highlight"}, line)
        key = entry.get("id", entry.get("label"))
        if not isinstance(key, str) or not key:
            src.error(line, f"participants[{n}] に id（文字）を書く")
            continue
        if key in keys:
            src.error(line, f"participants の id「{key}」が重なっている")
            continue
        label = text_of(src, entry.get("label", key), f"participants[{n}] の label ", line)
        keys[key] = len(participants)
        participants.append(Participant(key, label, flag(src, entry, "highlight", f"participants[{n}] ", line), line))
    numbered = flag(src, data, "numbered", "", src.at("numbered"))
    plan = Plan(participants, [], numbered)
    counter = [0]  # steps numbered in order, notes marked "step" included

    def col(value, where: str, line) -> int | None:
        if value not in keys:
            hint = "、".join(f"「{k}」" for k in keys)
            src.error(line, f"{where}「{value}」という参加者がない" + (f"（いるのは {hint}）" if hint else "（participants に書く）"), "BAD_VALUE")
            return None
        return keys[value]

    def steps(raw_steps, path) -> list:
        out = []
        if not isinstance(raw_steps, list):
            src.error(src.at(*path), "steps はやりとりを並べる（[...]）")
            return out
        for n, step in enumerate(raw_steps):
            here = (*path, n)
            line = src.at(*here)
            where = f"steps[{n}] "
            if not isinstance(step, dict):
                src.error(line, f"{where}は {{...}} の形にする")
                continue
            kinds = [k for k in ("from", "note", "aside", "alt", *GROUPS) if k in step]
            if len(kinds) != 1:
                src.error(line, f'{where}は、やりとり（"from"・"to"）、メモ（"note"）、横の注記（"aside"）、まとまり（"band"・"loop"・"alt" など）のどれか 1 つにする')
                continue
            kind = kinds[0]
            if kind == "from":
                check_keys(src, where, step, MESSAGE_KEYS, line)
                a, b = col(step.get("from"), f"{where}from の", line), col(step.get("to"), f"{where}to の", line)
                text = text_of(src, step.get("text", ""), f"{where}text ", line, required=False)
                if a is None or b is None:
                    continue
                message = Message(a, b, text, flag(src, step, "reply", where, line), flag(src, step, "both", where, line),
                                  flag(src, step, "dashed", where, line), flag(src, step, "activate", where, line), line)
                plan.messages.append(message)
                counter[0] += 1
                message.number = counter[0]
                out.append(message)
            elif kind == "note":
                check_keys(src, where, step, NOTE_KEYS, line)
                text = text_of(src, step.get("note"), f"{where}note ", line)
                sides = [s for s in ("over", "right_of", "left_of") if s in step]
                if len(sides) != 1:
                    src.error(line, f'{where}メモの置き場所を "over"・"right_of"・"left_of" のどれか 1 つで書く')
                    continue
                side = sides[0]
                targets = step[side] if isinstance(step[side], list) else [step[side]]
                if side != "over" and len(targets) != 1 or not 1 <= len(targets) <= 2:
                    src.error(line, f"{where}{side} には参加者を{'1 つか 2 つ' if side == 'over' else '1 つ'}書く")
                    continue
                cols = [col(t, f"{where}{side} の", line) for t in targets]
                if None in cols:
                    continue
                note = Note(text, sorted(cols), None if side == "over" else side.split("_")[0], line)
                if flag(src, step, "step", where, line):
                    counter[0] += 1
                    note.number = counter[0]
                plan.notes.append(note)
                out.append(note)
            elif kind == "aside":
                check_keys(src, where, step, {"aside"}, line)
                aside = Aside(text_of(src, step.get("aside"), f"{where}aside ", line), line)
                plan.asides.append(aside)
                out.append(aside)
            elif kind == "alt":
                check_keys(src, where, step, {"alt"}, line)
                sections = []
                if not isinstance(step["alt"], list) or len(step["alt"]) < 2:
                    src.error(line, f'{where}alt には場合分けを 2 つ以上並べる（[{{"if": "成功", "steps": [...]}}, {{"if": "失敗", ...}}]）')
                    continue
                for m, section in enumerate(step["alt"]):
                    sline = src.at(*here, "alt", m)
                    if not isinstance(section, dict):
                        src.error(sline, f"{where}alt[{m}] は {{\"if\": ..., \"steps\": [...]}} の形にする")
                        continue
                    check_keys(src, f"{where}alt[{m}] ", section, {"if", "steps"}, sline)
                    label = text_of(src, section.get("if"), f"{where}alt[{m}] の if ", sline)
                    sections.append((label, steps(section.get("steps"), (*here, "alt", m, "steps"))))
                out.append(Group("alt", "alt", False, sections, line))
            else:
                check_keys(src, where, step, {kind, "steps", "highlight"}, line)
                label = text_of(src, step.get(kind), f"{where}{kind} ", line)
                if kind != "band" and "highlight" in step:
                    src.error(line, f"{where}highlight は band にだけ使える")
                inner = steps(step.get("steps"), (*here, "steps"))
                out.append(Group(kind, label, flag(src, step, "highlight", where, line), [("", inner)], line))
        return out

    plan.steps = steps(data.get("steps"), ("steps",))
    if not plan.messages and not src.errors:
        src.error(src.at("steps"), 'steps に、やりとりを 1 つ以上書く（{"from": "b", "to": "s", "text": "要求"}）')
    return plan


# ---------------------------------------------------------------- layout


def layout(src: Source, data: dict, fig: Figure, area) -> tuple[float, float]:
    plan = _read(src, data)
    src.raise_errors()
    t = fig.tokens
    n = len(plan.participants)
    body, small = t.body, t.small
    margin = t.em(0.6)  # between a label and the lifelines it runs between

    # Participant boxes: one height, each as wide as its name (wrapped if long).
    boxes = []
    for p in plan.participants:
        text = wrap(p.label, t.em(8), body)
        w, h = box_size(text, body, t, min_w=t.em(4))
        boxes.append([text, w, h])
    box_h = max(b[2] for b in boxes)
    half = [b[1] / 2 for b in boxes]

    def label_width(message: Message) -> float:
        return measure(_label(plan, message), body)[0]

    # Room each message needs between its lifelines; a message to itself, to the right.
    loop_w = t.em(1.3)
    base = [half[i] + half[i + 1] + t.em(1.0) for i in range(n - 1)]
    want = list(base)
    right_extra = half[-1]
    left_extra = half[0]
    for m in plan.messages:
        lw = label_width(m)
        if m.src == m.dst:
            room = loop_w + t.em(0.4) + lw + t.em(0.5)
            if m.src < n - 1:
                want[m.src] = max(want[m.src], room + half[m.src + 1] * 0.2)
            else:
                right_extra = max(right_extra, room)
            continue
        a, b = sorted((m.src, m.dst))
        need = lw + 2 * margin
        span = sum(want[a:b])
        if span < need:
            for i in range(a, b):
                want[i] += (need - span) / (b - a)
    note_w = t.em(12)
    for note in plan.notes:
        nw = min(box_size(_note_text(plan, note), body if note.number else small, t)[0], note_w)
        if note.side == "right":
            if note.cols[0] < n - 1:
                want[note.cols[0]] = max(want[note.cols[0]], nw + t.em(1.2))
            else:
                right_extra = max(right_extra, nw + t.em(0.8))
        elif note.side == "left":
            if note.cols[0] > 0:
                want[note.cols[0] - 1] = max(want[note.cols[0] - 1], nw + t.em(1.2))
            else:
                left_extra = max(left_extra, nw + t.em(0.8))
    aside_w = 0.0
    if plan.asides:
        aside_w = min(max(measure(a.text, small)[0] for a in plan.asides), t.em(13)) + t.em(1.0)

    gaps = list(want)
    if area:
        room = area[0] - left_extra - right_extra - aside_w
        total = sum(want)
        floor = sum(base)
        if total <= room:
            stretch = min(room / total, 2.2) if total else 1
            gaps = [g * stretch for g in want]
        elif floor <= room:
            extra = room - floor
            deficit = total - floor
            gaps = [b + (w - b) * extra / deficit for b, w in zip(base, want)]
        else:
            gaps = list(base)  # the participants alone are wider than the area: reported as overflow
    cx = [left_extra]
    for g in gaps:
        cx.append(cx[-1] + g)
    right_edge = cx[-1] + right_extra
    # Labels wrapped to the room between their lifelines.
    for m in plan.messages:
        if m.src == m.dst:
            room = (cx[m.src + 1] - cx[m.src] - loop_w - t.em(0.9)) if m.src < n - 1 else right_extra - loop_w - t.em(0.9)
        else:
            a, b = sorted((m.src, m.dst))
            room = cx[b] - cx[a] - 2 * margin
        m.wrapped = wrap(_label(plan, m), max(room, t.em(3)), body)
    for note in plan.notes:
        if note.side is None and len(note.cols) == 2:
            room = cx[note.cols[1]] - cx[note.cols[0]] + t.em(1.5)
        elif note.side == "right":
            room = (cx[note.cols[0] + 1] - cx[note.cols[0]] - t.em(1.2)) if note.cols[0] < n - 1 else right_extra - t.em(0.8)
        elif note.side == "left":
            room = (cx[note.cols[0]] - cx[note.cols[0] - 1] - t.em(1.2)) if note.cols[0] > 0 else left_extra - t.em(0.8)
        else:
            room = note_w
        note.wrapped = wrap(_note_text(plan, note), max(room - 2 * t.pad - 2, t.em(3)), body if note.number else small)
    for aside in plan.asides:
        aside.wrapped = wrap(aside.text, max(aside_w - t.em(1.0), t.em(4)), small)
    # Tighter rhythm than a page: a message row is its label, a hair, the arrow.
    above, after = t.em(0.15), t.em(0.55)

    # Participants along the top.
    y = 0.0
    for p, (text, w, _), x in zip(plan.participants, boxes, cx):
        fig.at = p.line
        fig.box(x - w / 2, y, w, box_h, text, kind="rect", style="primary" if p.highlight else "subtle", bold=True)
    top = box_h
    y = top + t.em(0.8)
    blockers: list[tuple[float, float, float, float]] = []  # what the lifelines stop at
    active: dict[int, float] = {}  # participant -> y its activation started at
    bars: list[tuple[int, float, float]] = []
    bar_half = t.em(0.28)
    any_highlight = any(isinstance(s, Group) and s.highlight for s in _walk(plan.steps))
    aside_bottom = [0.0]
    left, right = cx[0] - half[0], cx[-1] + half[-1]

    def cols_of(steps) -> tuple[int, int]:
        found = []
        for s in _walk(steps):
            if isinstance(s, Message):
                found += [s.src, s.dst]
            elif isinstance(s, Note):
                found += s.cols
        return (min(found), max(found)) if found else (0, n - 1)

    def emit(steps, depth: int, x0: float, x1: float) -> None:
        for step in steps:
            fig.at = step.line
            if isinstance(step, Message):
                emit_message(step)
            elif isinstance(step, Note):
                emit_note(step)
            elif isinstance(step, Aside):
                tw, th = measure(step.wrapped, small)
                ay = max(y, aside_bottom[0])
                line_h = measure("あ", small)[1]
                # A thin line from the last lifeline to the remark marks where "from here" is.
                fig.line((cx[-1] + t.em(0.3), ay + line_h / 2), (right_edge + t.em(0.7), ay + line_h / 2),
                         dashed=True, width=round(t.stroke * 0.6, 2))
                fig.text(right_edge + t.em(1.0), ay + th / 2, step.wrapped, size=small, style="muted")
                aside_bottom[0] = ay + th + t.em(0.3)
            else:
                emit_group(step, depth, x0, x1)

    def emit_message(m: Message) -> None:
        nonlocal y
        tw, th = measure(m.wrapped, body)
        if m.src == m.dst:
            x = cx[m.src] + (bar_half if m.src in active else 0)
            y1 = y + t.em(0.2)
            y2 = y1 + max(t.em(1.1), th)
            fig.line((x, y1), (x + loop_w, y1), width=t.stroke, dashed=m.dashed or m.reply)
            fig.line((x + loop_w, y1), (x + loop_w, y2), width=t.stroke, dashed=m.dashed or m.reply)
            fig.line((x + loop_w, y2), (x, y2), arrow=True, width=t.stroke, dashed=m.dashed or m.reply)
            fig.text(x + loop_w + t.em(0.4), (y1 + y2) / 2, m.wrapped, size=body)
            y = y2 + after
            return
        line_y = y + th + above
        direction = 1 if m.dst > m.src else -1
        if m.activate and m.dst not in active:
            active[m.dst] = line_y - t.em(0.15)
        start = cx[m.src] + direction * (bar_half if m.src in active else 0)
        end = cx[m.dst] - direction * (bar_half if m.dst in active else 0)
        mid = (cx[m.src] + cx[m.dst]) / 2
        fig.text(mid, y + th / 2, m.wrapped, size=body, anchor="middle")
        a, b = sorted((m.src, m.dst))
        if b - a > 1:  # a label across another participant's lifeline breaks it there
            blockers.append((mid - tw / 2, y, mid + tw / 2, y + th))
        fig.line((start, line_y), (end, line_y), arrow=True, dashed=m.reply or m.dashed, head="both" if m.both else None)
        if m.reply and m.src in active:
            bars.append((m.src, active.pop(m.src), line_y + t.em(0.15)))
        y = line_y + after

    def emit_note(note: Note) -> None:
        nonlocal y
        size = body if note.number else small  # a numbered note is a step like the others
        w, h = box_size(note.wrapped, size, t)
        if note.side == "right":
            x = cx[note.cols[0]] + t.em(0.6)
        elif note.side == "left":
            x = cx[note.cols[0]] - t.em(0.6) - w
        elif len(note.cols) == 2:
            x0, x1 = cx[note.cols[0]] - t.em(0.75), cx[note.cols[1]] + t.em(0.75)
            w = max(w, x1 - x0)
            x = (x0 + x1) / 2 - w / 2
        else:
            x = cx[note.cols[0]] - w / 2
        fig.box(x, y, w, h, note.wrapped, kind="note", style="note", size=size)
        blockers.append((x, y, x + w, y + h))
        y += h + after

    def emit_group(g: Group, depth: int, x0: float, x1: float) -> None:
        nonlocal y
        inset = t.em(0.45)
        if g.kind == "band":
            gx0, gx1 = x0, x1
        else:
            a, b = cols_of([s for _, steps in g.sections for s in steps])
            gx0 = max(x0, cx[a] - t.em(1.4))
            gx1 = min(x1, cx[b] + t.em(1.4))
            if any(isinstance(s, Message) and s.src == s.dst == b for _, steps in g.sections for s in _walk(steps)):
                gx1 = min(x1, max(gx1, cx[b] + loop_w + t.em(3)))
        top_y = y
        if g.kind == "band":
            style = "emphasis" if g.highlight else ("muted" if any_highlight else "default")
            heading = wrap(g.label, gx1 - gx0 - t.em(1.0), body)
            hw, hh = measure(heading, body)
            hy = y + t.em(0.3)
            fig.text(gx0 + t.em(0.5), hy + hh / 2, heading, size=body, style=style, bold=True)
            blockers.append((gx0 + t.em(0.5), hy, gx0 + t.em(0.5) + hw, hy + hh))
            y = hy + hh + t.em(0.25)
            emit(g.sections[0][1], depth + 1, gx0 + inset, gx1 - inset)
            bottom = y - after + t.em(0.3)
            fig.at = g.line
            fig.area(gx0, top_y, gx1 - gx0, bottom - top_y, style="subtle", stroke="none")
            y = bottom + t.em(0.3)
            return
        title = g.label if g.kind == "alt" else f"{g.kind}  {g.label}" if g.label else g.kind
        lw, lh = measure(title, small)
        y += small * 1.4 + 6 + t.em(0.45)
        blockers.append((gx0 + 10, top_y + 6, gx0 + 10 + lw, top_y + 6 + lh))
        for k, (label, steps) in enumerate(g.sections):
            if g.kind == "alt":
                if k:
                    fig.at = g.line
                    fig.line((gx0, y - t.em(0.2)), (gx1, y - t.em(0.2)), dashed=True, width=t.stroke * 0.8, style="muted")
                    y += t.em(0.2)
                cond = f"[{label}]"
                cw, ch = measure(cond, small)
                fig.text(gx0 + t.em(0.4), y + ch / 2, cond, size=small, style="muted", bold=True)
                blockers.append((gx0 + t.em(0.4), y, gx0 + t.em(0.4) + cw, y + ch))
                y += ch + t.em(0.3)
            emit(steps, depth + 1, gx0 + inset, gx1 - inset)
        bottom = y - t.em(0.2)
        fig.at = g.line
        label = "alt" if g.kind == "alt" else f"{g.kind}  {g.label}".strip()
        fig.area(gx0, top_y, gx1 - gx0, bottom - top_y, style="muted", dashed=True, fill="none", label=label, font_size=round(small, 2))
        y = bottom + t.em(0.45)

    band_pad = t.em(0.6)
    emit(plan.steps, 0, left - band_pad * 0.5, right + band_pad * 0.5)
    end_y = max(y, aside_bottom[0])
    for col, start in active.items():
        bars.append((col, start, end_y - t.em(0.3)))
    fig.at = None
    gap = t.em(0.15)
    labels = list(blockers)  # headings, labels and notes: what bars must not cover either
    for col, y0, y1 in bars:
        x = cx[col]
        cuts = sorted((r[1] - gap, r[3] + gap) for r in labels if r[0] - 2 <= x + bar_half and x - bar_half <= r[2] + 2)
        start = y0
        for c0, c1 in cuts + [(y1, y1)]:
            if c0 > start + t.em(0.3):
                fig.box(x - bar_half, start, 2 * bar_half, min(c0, y1) - start, kind="rect", style="primary")
            start = max(start, c1)
            if start >= y1:
                break
        blockers.append((x - bar_half, y0, x + bar_half, y1))
    # Lifelines: dashed, broken where something sits on them.
    for x in cx:
        cuts = sorted((r[1] - gap, r[3] + gap) for r in blockers if r[0] - 2 <= x <= r[2] + 2)
        start = top
        for c0, c1 in cuts:
            if c0 > start + 2:
                fig.line((x, start), (x, c0), dashed=True, width=t.stroke * 0.75, style="muted")
            start = max(start, c1)
        if end_y > start + 2:
            fig.line((x, start), (x, end_y), dashed=True, width=t.stroke * 0.75, style="muted")
    used_w = right_edge + (aside_w if plan.asides else 0)
    return used_w, end_y


def _label(plan: Plan, m: Message) -> str:
    return f"{circled(m.number)} {m.text}".strip() if plan.numbered else m.text


def _note_text(plan: Plan, note: Note) -> str:
    return f"{circled(note.number)} {note.text}" if plan.numbered and note.number else note.text


def _walk(steps):
    for s in steps:
        yield s
        if isinstance(s, Group):
            for _, inner in s.sections:
                yield from _walk(inner)

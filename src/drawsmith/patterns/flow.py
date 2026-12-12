"""Flow: steps top to bottom, with decisions, loops back and ends.

    {"pattern": "flow", "numbered": true,
     "steps": [
       {"id": "open", "text": "返却箱を開ける"},
       {"id": "left", "text": "本が残る？", "no": "end"},
       {"text": "本を 1 冊取り出す"},
       {"text": "予約がある？", "no": "left"},
       {"text": "予約した人に知らせる"},
       {"text": "取り置きの棚に置く", "next": "left"},
       {"id": "end", "text": "終わり", "end": true}]}

A step with "no" (or "yes") is a decision: the other answer goes on to the
next step. "next" jumps elsewhere; "end": true stops. The layout:

- one column, every box as wide as the widest, so the flow reads straight down;
- the answer that goes on is labelled beside the arrow down; an end reached
  from a decision sits to its right, on the line that leads to it (one per
  decision: when both answers end, the end written next goes on down);
- lines back up (loops) run on the left, every line back to the same step
  merged into one, joining it from the side; jumps forward run on the right;
- steps are numbered ①②③ when "numbered" is set, so code and text can point at them;
- "highlight": true marks the step the slide is about (solid accent, as in the
  other patterns); "style" picks any other colour role;
- "direction": "right" lays it left to right instead (_layout_across).
"""

from __future__ import annotations

from dataclasses import dataclass

from .base import Figure, Source, box_size, check_keys, circled, flag, measure, text_of, wrap

KEYS = {"steps", "numbered", "answers", "direction"}
STEP_KEYS = {"id", "text", "yes", "no", "next", "end", "style", "highlight"}
STYLES = ("default", "strong", "emphasis", "subtle", "success", "danger", "warning")


@dataclass
class Step:
    index: int
    id: str
    text: str
    yes: str | None
    no: str | None
    next: str | None
    end: bool
    style: str | None
    line: int | None
    highlight: bool = False
    number: int = 0
    side: bool = False  # an end placed beside the decision that leads to it
    x: float = 0.0
    y: float = 0.0
    w: float = 0.0
    h: float = 0.0
    shape_id: str = ""

    @property
    def decision(self) -> bool:
        return self.yes is not None or self.no is not None

    @property
    def cy(self) -> float:
        return self.y + self.h / 2


def _read(src: Source, data: dict) -> tuple[list[Step], tuple[str, str], bool]:
    raw = data.get("steps")
    steps: list[Step] = []
    if not isinstance(raw, list) or len(raw) < 2:
        src.error(src.at("steps"), 'steps に、手順を 2 つ以上並べる（[{"text": "受け付ける"}, {"text": "在庫がある？", "no": "断る"}, ...]）')
        return steps, ("はい", "いいえ"), False
    answers = data.get("answers", ["はい", "いいえ"])
    if not (isinstance(answers, list) and len(answers) == 2 and all(isinstance(a, str) for a in answers)):
        src.error(src.at("answers"), 'answers は判断の答えの言葉を 2 つ（["はい", "いいえ"] など）', "BAD_VALUE")
        answers = ["はい", "いいえ"]
    ids: dict[str, int] = {}
    for n, raw_step in enumerate(raw):
        line = src.at("steps", n)
        where = f"steps[{n}] "
        if isinstance(raw_step, str):
            raw_step = {"text": raw_step}
        if not isinstance(raw_step, dict):
            src.error(line, f"{where}は {{\"text\": ...}} か文字にする")
            continue
        check_keys(src, where, raw_step, STEP_KEYS, line)
        step_id = raw_step.get("id", f"#{n}")
        if not isinstance(step_id, str) or not step_id:
            src.error(line, f"{where}id は文字にする")
            continue
        if step_id in ids:
            src.error(line, f"{where}id「{step_id}」が重なっている")
            continue
        style = raw_step.get("style")
        if style is not None and style not in STYLES:
            src.error(line, f"{where}style は {', '.join(STYLES)} のどれか（いまは {style!r}）", "BAD_VALUE")
            style = None
        highlight = flag(src, raw_step, "highlight", where, line)
        if highlight and style is not None:
            src.error(line, f"{where}highlight と style は一緒に使えない（highlight は style \"strong\" で太字にするのと同じ）", "BAD_VALUE")
        elif highlight:
            style = "strong"  # the accent every pattern uses for what is highlighted
        refs = {}
        for key in ("yes", "no", "next"):
            value = raw_step.get(key)
            if value is not None and not isinstance(value, str):
                src.error(line, f"{where}{key} は行き先の手順の id（文字）にする", "BAD_VALUE")
                value = None
            refs[key] = value
        if refs["next"] and (refs["yes"] or refs["no"]):
            src.error(line, f"{where}next と yes・no は一緒に使えない（判断の行き先は yes・no で書く）")
        end = flag(src, raw_step, "end", where, line)
        if end and (refs["next"] or refs["yes"] or refs["no"]):
            src.error(line, f"{where}end の手順に行き先は書けない")
        ids[step_id] = len(steps)
        steps.append(Step(len(steps), step_id, text_of(src, raw_step.get("text"), f"{where}text ", line), refs["yes"], refs["no"],
                          refs["next"], end, style, line, highlight))
    for step in steps:
        for key in ("yes", "no", "next"):
            target = getattr(step, key)
            if target is not None and target not in ids:
                known = "、".join(f"「{s.id}」" for s in steps if not s.id.startswith("#"))
                src.error(step.line, f"「{step.text}」の {key} の行き先「{target}」という手順がない（id を付けた手順: {known or 'なし'}）", "BAD_VALUE")
            elif target == step.id:
                src.error(step.line, f"「{step.text}」の {key} が自分自身を指している")
        if step.decision:
            # An answer not written goes on to the next step.
            following = steps[step.index + 1].id if step.index + 1 < len(steps) else None
            yes, no = step.yes or following, step.no or following
            if yes is not None and yes == no:
                where = "次の手順" if yes == following and not (step.yes and step.no) else f"「{yes}」"
                src.error(step.line, f"「{step.text}」の yes と no が同じ行き先（{where}）になっている。判断なら答えごとに別の手順へ行かせ、"
                          "分かれないなら yes・no を外して普通の手順にする", "BAD_VALUE")
    return steps, (answers[0], answers[1]), flag(src, data, "numbered", "", src.at("numbered"))


def first_part(data: dict, n: int) -> dict:
    """The first n steps as a figure of their own, for working out where a flow too
    long for its size can be split: a way out to a step left for the next figure
    ends at one marked "continued" instead."""
    kept, carried, onward = _split(data, n)
    if kept is None:
        return None
    gone = "_continued"
    ids = {s.get("id") for s in kept + carried}
    for step in kept:
        for key in ("yes", "no", "next"):
            if isinstance(step.get(key), str) and step[key] not in ids:
                step[key] = gone
    # The last step kept goes on to the next figure: the answer or the line not
    # written would otherwise lead to the ends carried along after it.
    last = kept[-1]
    if not last.get("end"):
        if "yes" in last or "no" in last:
            for key in ("yes", "no"):
                last.setdefault(key, gone)
        else:
            last.setdefault("next", gone)
    onward = onward or any(step.get(key) == gone for step in kept for key in ("yes", "no", "next"))
    if onward:
        carried = carried + [{"id": gone, "text": "（次の図へ）", "end": True}]
    return {**data, "steps": kept + carried}


def _split(data: dict, n: int):
    """(the first n steps, the ends further on that they lead to, the ids of
    the other steps further on they lead to). Ends are written last in most
    flows, so the first figure takes the ends its decisions reach. (None, ...)
    when what is left for the next figure would be only ends."""
    steps = [dict(s) if isinstance(s, dict) else {"text": s} for s in data["steps"]]
    kept, later = steps[:n], steps[n:]
    by_id = {s["id"]: s for s in later if isinstance(s.get("id"), str)}
    targets = [s[key] for s in kept for key in ("yes", "no", "next") if isinstance(s.get(key), str)]
    carried = [by_id[t] for t in dict.fromkeys(targets) if t in by_id and by_id[t].get("end")]
    onward = [t for t in dict.fromkeys(targets) if t in by_id and not by_id[t].get("end")]
    if all(s.get("end") for s in later):
        return None, [], []
    return kept, carried, onward


def part_note(data: dict, n: int) -> str:
    """What the first figure of a split takes besides its first n steps, and how
    its lines to later steps end: what makes the advice workable as written."""
    kept, carried, onward = _split(data, n)
    if kept is None:
        return ""
    notes = []
    if carried:
        names = "・".join(f"「{s.get('text', s.get('id'))}」" for s in carried)
        notes.append(f"1 枚目には、そこから行く終わり（{names}）も入れる")
    steps = [dict(s) if isinstance(s, dict) else {"text": s} for s in data["steps"]]
    text_of_id = {s["id"]: s.get("text", s["id"]) for s in steps if isinstance(s.get("id"), str)}
    # Which field of which step to point at "続き", as written: "no" of 「在庫がある？」.
    fields = [f"「{s.get('text')}」の {key}" for s in kept for key in ("yes", "no", "next") if s.get(key) in onward]
    last = kept[-1]
    if not last.get("end") and carried:
        # The way on from the last step kept, not written, would lead to the ends written after it.
        missing = [k for k in ("yes", "no") if k not in last] if ("yes" in last or "no" in last) else (["next"] if "next" not in last else [])
        fields += [f"「{last.get('text')}」の {key}（書いていなければ足す）" for key in missing]
    if fields:
        notes.append(f"1 枚目では、{'・'.join(fields)} を \"続き\" にして、{{\"id\": \"続き\", \"text\": \"次の図へ\", \"end\": true}} を足す")
    # Lines in the second figure back to a step of the first.
    kept_ids = {s["id"] for s in kept if isinstance(s.get("id"), str)}
    back = [(s, key) for s in steps[n:] if not s.get("end") for key in ("yes", "no", "next") if s.get(key) in kept_ids]
    if back:
        fields = [f"「{s.get('text')}」の {key}（「{text_of_id[s[key]]}」へ戻る）" for s, key in back]
        notes.append(f"2 枚目では、{'・'.join(fields)} を \"前へ\" に変え、{{\"id\": \"前へ\", \"text\": \"前の図へ\", \"end\": true}} を足す")
    return "".join(f"。{note}" for note in notes)


def layout(src: Source, data: dict, fig: Figure, area) -> None:
    steps, (yes_word, no_word), numbered = _read(src, data)
    direction = data.get("direction", "down")
    if direction not in ("down", "right"):
        src.error(src.at("direction"), f"direction は down（上から下、既定）か right（左から右）にする（いまは {direction!r}）", "BAD_VALUE")
    across = direction == "right"
    src.raise_errors()
    t = fig.tokens
    body, small = t.body, t.small
    by_id = {s.id: s for s in steps}

    # Where each step goes: a decision to its two answers (the one not named goes
    # on to the next step), any other step to "next" or the step after it.
    def after(s: Step) -> str | None:
        return steps[s.index + 1].id if s.index + 1 < len(steps) else None

    outgoing: dict[str, list] = {}
    for s in steps:
        if s.end:
            outgoing[s.id] = []
        elif s.decision:
            pairs = [(s.yes or after(s), yes_word), (s.no or after(s), no_word)]
            outgoing[s.id] = [(target, word) for target, word in pairs if target]
        else:
            target = s.next or after(s)
            outgoing[s.id] = [(target, None)] if target else []
    incoming: dict[str, list] = {s.id: [] for s in steps}
    for s in steps:
        for target, word in outgoing[s.id]:
            incoming[target].append((s, word))

    # An end reached from one decision only, from above, sits beside it. A decision
    # has one place beside it: when both its answers end, the end written right after
    # it stays in the column below (the first, if neither is), and the other goes beside.
    beside: dict[str, list[Step]] = {}
    for s in steps:
        sources = incoming[s.id]
        if s.end and len(sources) == 1 and sources[0][0].decision and sources[0][0].index < s.index:
            beside.setdefault(sources[0][0].id, []).append(s)
    in_column: set[str] = set()  # ends that would block a line along the right, kept in the column

    def arrange():
        """Which ends sit beside their decision, the column, and the side each line
        along the column runs on: worked out again when an end is moved back."""
        for s in steps:
            s.side = False
        for decision_id, ends in beside.items():
            if len(ends) > 1:
                following = after(by_id[decision_id])
                stays = next((e for e in ends if e.id == following), ends[0])
                ends = [e for e in ends if e is not stays]
            for e in ends:
                e.side = e.id not in in_column
        column = [s for s in steps if not s.side]
        row = {s.id: n for n, s in enumerate(column)}

        def down(s: Step):
            if s.id not in row or row[s.id] + 1 >= len(column):
                return None
            below = column[row[s.id] + 1].id
            return next(((target, word) for target, word in outgoing[s.id] if target == below), None)

        groups: dict[tuple, list] = {}  # (target, up or down) -> [(source, word)]
        for s in steps:
            for target_id, word in outgoing[s.id]:
                if down(s) != (target_id, word) and not by_id[target_id].side:
                    groups.setdefault((target_id, "up" if row[target_id] < row[s.id] else "down"), []).append((s, word))
        return column, row, down, groups

    def choose_sides(row, groups):
        """The side of the column each line runs along (see below), and the rows that
        an end beside its decision closes on the right."""
        blocked_right = {row[incoming[s.id][0][0].id] for s in steps if s.side}

        def span(key) -> tuple[int, int]:
            rows = [row[key[0]]] + [row[src.id] for src, _ in groups[key]]
            return min(rows), max(rows)

        def clash(a, b) -> bool:
            (a0, a1), (b0, b1) = a, b
            if a1 < b0 or b1 < a0:
                return False  # apart
            if (a0 < b0 and b1 < a1) or (b0 < a0 and a1 < b1):
                return False  # one inside the other
            return True

        keys = sorted(groups, key=lambda k: span(k)[1] - span(k)[0])

        def natural(key) -> str:
            return "left" if key[1] == "up" else "right"

        def rows_used(key) -> set[int]:
            return {row[key[0]]} | {row[src.id] for src, _ in groups[key]}

        def cost(sides: dict) -> tuple[int, int]:
            """(crossings, lines off their natural side): the fewer the better, crossings first."""
            crossings = 0
            for n, a in enumerate(keys):
                if sides[a] == "right" and rows_used(a) & blocked_right:
                    crossings += 1
                for b in keys[n + 1:]:
                    if sides[a] == sides[b] and clash(span(a), span(b)):
                        crossings += 1
            return crossings, sum(1 for k in keys if sides[k] != natural(k))

        if len(keys) <= 10:
            import itertools

            best = None
            for choice in itertools.product(("left", "right"), repeat=len(keys)):
                sides = dict(zip(keys, choice))
                if best is None or cost(sides) < cost(best):
                    best = sides
            sides = best or {}
        else:  # too many to try every way: each on its natural side unless that crosses
            sides = {}
            for key in keys:
                other = "right" if natural(key) == "left" else "left"
                sides[key] = natural(key)
                if any(sides.get(o) == natural(key) and clash(span(key), span(o)) for o in sides if o != key):
                    sides[key] = other
        blocked_lines = {r for k in keys if sides.get(k) == "right" for r in rows_used(k) & blocked_right}
        return keys, sides, span, clash, blocked_lines

    # A line along the right through a row closed by an end beside its decision would
    # cross that end: the end goes back into the column (at its place in the list:
    # straight below its decision when written next), and everything is worked out again.
    while True:
        column, row, down, groups = arrange()
        keys, sides, span, clash, blocked_lines = choose_sides(row, groups)
        movable = [s for s in steps if s.side and row[incoming[s.id][0][0].id] in blocked_lines]
        if not movable:
            break
        in_column.update(s.id for s in movable)
    count = 0
    for s in column:
        if numbered and not s.end:
            count += 1
            s.number = count

    def label(s: Step) -> str:
        return f"{circled(s.number)} {s.text}" if s.number else s.text

    if across:
        _layout_across(fig, steps, column, down, incoming, outgoing, by_id, keys, sides, span, clash, groups, label, area)
        return

    wrap_w = t.em(12) if not area else min(t.em(12), area[0] * 0.6)
    texts = {s.id: wrap(label(s), wrap_w, body) for s in steps}
    col_w = max((box_size(texts[s.id], body, t, min_w=t.em(7))[0] for s in column if not s.decision), default=t.em(7))
    # A diamond holds text in its middle half: one long line makes it four times as
    # wide as tall. Wrapped to about the column's width, it stays near 2 : 1.
    for s in steps:
        if s.decision and measure(texts[s.id], body)[0] * 2 > col_w * 1.4:
            texts[s.id] = wrap(label(s), max(col_w * 0.75 - t.pad, t.em(7)), body)
    for s in steps:
        tw, th = measure(texts[s.id], body)
        if s.decision:
            s.w = max(col_w * 1.15, 2 * tw + 2 * t.pad + 16)
            s.h = max(2 * th + t.pad, t.em(2.4))
        else:
            s.w = col_w if not s.side else box_size(texts[s.id], body, t, min_w=t.em(5))[0]
            s.h = box_size(texts[s.id], body, t)[1]
    diamond_w = max((s.w for s in steps if s.decision), default=0)
    for s in steps:
        if s.decision:
            s.w = diamond_w  # one width for every decision, so the column's edges line up

    # Down the column; a labelled gap is tall enough for "はい" beside the arrow.
    gap = t.em(1.0)
    labelled_gap = t.em(1.0) + small * 1.4
    y = 0.0
    for s in column:
        s.x, s.y = -s.w / 2, y
        edge = down(s)
        # Below an end nothing follows on: a wider gap, so the next step does not read as its continuation.
        y += s.h + (labelled_gap if edge and edge[1] else gap * 2.4 if s.end else gap)
    for s in steps:
        if s.side:
            source, word = incoming[s.id][0]
            s.x = source.x + source.w + measure(word, small)[0] + t.em(1.6)
            s.y = source.cy - s.h / 2

    def style_of(s: Step) -> str:
        if s.style:
            return s.style
        if s.end or (s is column[0] and not s.decision):
            return "emphasis"  # where the flow starts and stops: marked, not highlighted
        return "subtle" if s.decision else "default"

    for s in steps:
        fig.at = s.line
        s.shape_id = fig.box(s.x, s.y, s.w, s.h, texts[s.id], kind="diamond" if s.decision else "round",
                             style=style_of(s), bold=s.end or s is column[0] or s.highlight, id=f"_{s.id}")

    # Every edge: straight down to the step below, beside to an end of its own,
    # or along a side of the column. Lines along one side must nest or keep apart;
    # one that would cross another (or meet it on a row) goes to the other side.
    # Loops back go left first, jumps ahead right; a row with an end beside it is
    # closed on the right (choose_sides, above).
    for s in steps:
        for target_id, word in outgoing[s.id]:
            target = by_id[target_id]
            fig.at = s.line
            if down(s) == (target_id, word):
                fig.line(s.shape_id, target.shape_id, arrow=True, label=word, from_side="bottom", to_side="top",
                         font_size=round(small, 2) if word else None)
            elif target.side:
                fig.line(s.shape_id, target.shape_id, arrow=True, label=word, from_side="right", to_side="left",
                         font_size=round(small, 2) if word else None)
    placed: dict[str, list] = {"left": [k for k in keys if sides.get(k) == "left"], "right": [k for k in keys if sides.get(k) == "right"]}

    lane = t.em(0.9)
    columns_left = min(s.x for s in column)
    columns_right = max([s.x + s.w for s in steps] + [0.0])
    for side, keys in placed.items():
        if not keys:
            continue
        words = [measure(w, small)[0] for key in keys for _, w in groups[key] if w]
        stub = max(words, default=0) + t.em(1.4)
        depth: dict = {}
        for key in keys:  # shortest first: a line's lane is one outside every line it encloses or crosses
            inner = [depth[o] for o in depth if (span(o)[0] >= span(key)[0] and span(o)[1] <= span(key)[1]) or clash(span(o), span(key))]
            depth[key] = 1 + max(inner, default=-1)
        for key in keys:
            target = by_id[key[0]]
            sources = groups[key]
            if side == "left":
                x = columns_left - stub - depth[key] * lane
            else:
                x = columns_right + stub + depth[key] * lane
            ys = [target.cy] + [src.cy for src, _ in sources]
            for src, word in sources:
                fig.at = src.line
                edge = src.x if side == "left" else src.x + src.w
                fig.line((edge, src.cy), (x, src.cy), label=word, font_size=round(small, 2) if word else None)
            fig.at = target.line
            fig.line((x, min(ys)), (x, max(ys)))  # one line for every way to this step
            fig.line((x, target.cy), target.shape_id, arrow=True, to_side=side)


def _layout_across(fig: Figure, steps, column, down, incoming, outgoing, by_id, keys, sides, span, clash, groups, label, area) -> None:
    """The flow left to right ("direction": "right"): the column turned into a row.
    Which ends sit beside their decision, and which lines run on which side, are
    the same choices as top to bottom: an end beside its decision hangs below it,
    lines back (the left of the column) run above the row, jumps ahead (the right)
    below it. A slide is wider than tall, so a flow of many steps fits larger."""
    t = fig.tokens
    body, small = t.body, t.small
    gap = t.em(1.6)
    texts: dict = {}

    def size_all(wrap_w: float) -> tuple[float, float]:
        """Wrap every step's text to wrap_w and size the boxes: (the row's width,
        the figure's height), roughly, to choose the wrap that fits the place best."""
        texts.update({s.id: wrap(label(s), wrap_w, body) for s in steps})
        for s in steps:
            tw, th = measure(texts[s.id], body)
            if s.decision:
                s.w = 2 * tw + 2 * t.pad + 16
                s.h = max(2 * th + t.pad, t.em(2.4))
            else:
                s.w, s.h = box_size(texts[s.id], body, t, min_w=t.em(4.5))
        # One height for the steps of the row, so it reads as one line.
        row_h = max((s.h for s in column if not s.decision), default=t.em(2))
        for s in steps:
            if not s.decision:
                s.h = row_h
        width = sum(s.w for s in column) + gap * (len(column) - 1)
        tallest = max(s.h for s in column)
        hanging = max((s.h for s in steps if s.side), default=0)
        height = tallest + (hanging + small * 1.4 + t.em(1.2) if hanging else 0) + t.em(2.2) * (1 + len(keys) / 2)
        return width, height

    # The wrap that makes the figure largest in its place: narrow text makes the
    # row shorter and the boxes taller. The place is the size given, else a slide.
    room_w, room_h = area if area else (30.0, 14.0)
    # Narrower than about six characters, Japanese words break inside.
    # A narrow wrap that breaks words inside costs: a larger figure is no use
    # if 「パスワー / ド」 has to be read across two lines.
    def inside_words(text: str) -> float:
        """How many line breaks fall inside a word: between two katakana or two
        Latin letters (a whole break), between two kanji (half: a compound split)."""
        count = 0.0
        rows = text.splitlines()
        for a, b in zip(rows, rows[1:]):
            last, first = a.rstrip()[-1:], b.lstrip()[:1]
            if not last or not first:
                continue
            if (_katakana(last) and _katakana(first)) or (last.isascii() and first.isascii() and last.isalnum() and first.isalnum()):
                count += 1
            elif _kanji(last) and _kanji(first):
                count += 0.5
        return count

    def worth(wrap_w: float) -> float:
        width, height = size_all(wrap_w)
        broken = sum(inside_words(texts[s.id]) for s in steps)
        return min(room_w / width, room_h / height) * 0.8 ** broken

    candidates = [t.em(n / 2) for n in range(8, 21)]
    best = max(candidates, key=worth)
    size_all(best)

    # Along the row; a labelled gap is wide enough for "はい" on the arrow.
    x = 0.0
    for s in column:
        s.x, s.y = x, -s.h / 2
        edge = down(s)
        word_gap = measure(edge[1], small)[0] + t.em(1.4) if edge and edge[1] else 0
        x += s.w + max(gap, word_gap) * (1.6 if s.end and not word_gap else 1)
    for s in steps:
        if s.side:
            source, word = incoming[s.id][0]
            s.x = source.x + source.w / 2 - s.w / 2
            s.y = source.y + source.h + small * 1.4 + t.em(1.2)

    first = column[0]

    def style_of(s) -> str:
        if s.style:
            return s.style
        if s.end or (s is first and not s.decision):
            return "emphasis"
        return "subtle" if s.decision else "default"

    for s in steps:
        fig.at = s.line
        s.shape_id = fig.box(s.x, s.y, s.w, s.h, texts[s.id], kind="diamond" if s.decision else "round",
                             style=style_of(s), bold=s.end or s is first or s.highlight, id=f"_{s.id}")

    for s in steps:
        for target_id, word in outgoing[s.id]:
            target = by_id[target_id]
            fig.at = s.line
            if down(s) == (target_id, word):
                fig.line(s.shape_id, target.shape_id, arrow=True, label=word, from_side="right", to_side="left",
                         font_size=round(small, 2) if word else None)
            elif target.side:
                fig.line(s.shape_id, target.shape_id, arrow=True, label=word, from_side="bottom", to_side="top",
                         font_size=round(small, 2) if word else None)

    # Lines along the row: above it for lines back, below it (and below the ends
    # hanging there) for jumps ahead; nested by span as in the column.
    lane = t.em(0.9)
    stub = small * 1.4 + t.em(0.8)
    top = min(s.y for s in column)
    bottom = max(s.y + s.h for s in steps)
    for side, where in (("left", "top"), ("right", "bottom")):
        mine = [k for k in keys if sides.get(k) == side]
        depth: dict = {}
        for key in mine:  # shortest first: a line's lane is one outside every line it encloses or crosses
            inner = [depth[o] for o in depth if (span(o)[0] >= span(key)[0] and span(o)[1] <= span(key)[1]) or clash(span(o), span(key))]
            depth[key] = 1 + max(inner, default=-1)
        for key in mine:
            target = by_id[key[0]]
            sources = groups[key]
            y = top - stub - depth[key] * lane if where == "top" else bottom + stub + depth[key] * lane
            xs = [target.x + target.w / 2] + [src.x + src.w / 2 for src, _ in sources]
            for src, word in sources:
                fig.at = src.line
                edge = src.y if where == "top" else src.y + src.h
                fig.line((src.x + src.w / 2, edge), (src.x + src.w / 2, y), label=word, font_size=round(small, 2) if word else None)
            fig.at = target.line
            fig.line((min(xs), y), (max(xs), y))
            fig.line((target.x + target.w / 2, y), target.shape_id, arrow=True, to_side=where)


def _katakana(ch: str) -> bool:
    return "゠" <= ch <= "ヿ"


def _kanji(ch: str) -> bool:
    return "一" <= ch <= "鿿"

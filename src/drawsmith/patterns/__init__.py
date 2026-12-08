"""Patterns: figures written as what is to be said, laid out by the tool.

    {"pattern": "sequence", "participants": [...], "steps": [...]}

becomes the items of the shapes language (see base.py for the shared design
rules). Every pattern takes "font_size" (points, as on the slide; 18 by
default, 12 with --mode read) and "size" ([width, height] in centimetres: the area the figure is
laid out to fill, and the size it is placed at).
"""

from __future__ import annotations

from ..core import Diagnostic
from .base import DEFAULT_PT, MAX_PT, READ_PT, MIN_PT, PX_PER_PT, Figure, PatternError, Source, Tokens, did_you_mean

PX_PER_CM = 96 / 2.54
COMMON_KEYS = {"pattern", "font_size", "size", "alt", "number_from"}
# The list a pattern lays out one after another: when the figure does not fit its
# size, the first so many of these that do fit are where to split it in two.
# (A cycle, a hub, a tree, a matrix, side-by-side columns and lanes are one whole.)
SPLIT_KEYS = {"sequence": "steps", "flow": "steps", "steps": "steps", "states": "rows", "timeline": "events",
              "layers": "layers", "numbers": "items"}


def _modules() -> dict:
    from . import catalog

    return catalog.PATTERNS


def names() -> list[str]:
    return sorted(_modules())


def default_pt(mode: str = "present") -> float:
    """The text size of a pattern that does not set font_size."""
    return READ_PT if mode == "read" else DEFAULT_PT


def expand(data: dict, text: str, file: str, mode: str = "present") -> tuple[dict, list[Diagnostic], list[int | None]]:
    """(shapes data, warnings, the source line of each item) for a pattern source.
    Raises PatternError for mistakes in it. mode "read" makes the text 12 pt
    unless the source sets font_size."""
    src = Source(text, file)
    patterns = _modules()
    name = data.get("pattern")
    if name not in patterns:
        src.error(src.line_of("pattern"), f"pattern「{name}」はない{did_you_mean(str(name), patterns)}", "BAD_VALUE")
        src.raise_errors()
    module = patterns[name]

    fallback = default_pt(mode)
    pt = data.get("font_size", fallback)
    if isinstance(pt, bool) or not isinstance(pt, (int, float)) or not MIN_PT <= pt <= MAX_PT:
        src.error(src.line_of("font_size"), f"font_size は {MIN_PT:g} から {MAX_PT:g} の数（pt、スライドでの大きさ）にする（いまは {pt!r}）", "BAD_VALUE")
        pt = fallback
    size = data.get("size")
    if size is not None and not (
        isinstance(size, list) and len(size) == 2
        and all(isinstance(v, (int, float)) and not isinstance(v, bool) and 2 <= v <= 60 for v in size)
    ):
        src.error(src.line_of("size"), f"size は [幅, 高さ] を cm で書く（スライドの半分なら [15, 13] など。いまは {size!r}）", "BAD_VALUE")
        size = None
    known = COMMON_KEYS | set(module.KEYS)
    for key in sorted(set(data) - known):
        src.error(src.line_of(key), f"{name} に知らない項目「{key}」{did_you_mean(key, known)}", "UNKNOWN_KEY")

    first = data.get("number_from", 1)
    if isinstance(first, bool) or not isinstance(first, int) or not 1 <= first <= 50:
        src.error(src.line_of("number_from"), f"number_from は最初の手順の番号（1 から 50 の整数。2 枚目の図を ⑥ から始めるなら 6。いまは {first!r}）", "BAD_VALUE")
        first = 1
    tokens = Tokens(float(pt))
    figure = Figure(tokens)
    margin = tokens.em(0.5)
    area = (size[0] * PX_PER_CM - 2 * margin, size[1] * PX_PER_CM - 2 * margin) if size else None
    from .base import NUMBER_FROM

    token = NUMBER_FROM.set(first)
    try:
        module.layout(src, data, figure, area)
    finally:
        NUMBER_FROM.reset(token)
    src.raise_errors()

    # What was drawn, measured: patterns lay out around their own origin
    # (a loop line can run left of the first box), so everything is moved to start at 0.
    x0, y0, x1, y1 = _bounds(figure.items, tokens)
    _shift(figure.items, -x0, -y0)
    used = (x1 - x0, y1 - y0)
    overflow = bool(size) and (used[0] > area[0] + 1 or used[1] > area[1] + 1)
    if size:
        used_w, used_h = used
        if overflow:
            need_w, need_h = (used_w + 2 * margin) / PX_PER_CM, (used_h + 2 * margin) / PX_PER_CM
            src.warning(
                figure, src.line_of("size"),
                f"指定の大きさ（{size[0]:g} × {size[1]:g} cm）に収まらない（{need_w:.1f} × {need_h:.1f} cm 要る）。"
                "切らずに全体を描いたので、図は指定より大きい。"
                + _ways_to_fit(module, name, data, text, file, pt, size),
                "PATTERN_OVERFLOW",
            )
    if size and not overflow:
        # Centred in the area (a figure smaller than its area does not hug a corner).
        dx = margin + max(0.0, (area[0] - used_w) / 2)
        dy = margin + max(0.0, (area[1] - used_h) / 2)
        _shift(figure.items, dx, dy)
        out = {"items": figure.items, "font_size": round(tokens.body, 2), "size": list(size)}
    else:
        # Too large for its size, it is drawn whole: steps cut off at the edge
        # would be handed over missing, with nothing in the picture to say so.
        out = {"items": figure.items, "font_size": round(tokens.body, 2), "canvas": {"padding": round(tokens.em(0.6), 2)}}
    if "alt" in data:
        out["alt"] = data["alt"]  # checked with the drawing's other top-level keys
    lines = list(figure.source_lines)
    lines += [None] * (len(figure.items) - len(lines))
    return out, figure.warnings, lines


def _fits(module, data: dict, text: str, file: str, pt: float, size: list) -> bool:
    """Whether the pattern, laid out again at this text size, fits the size."""
    import copy

    tokens = Tokens(float(pt))
    figure = Figure(tokens)
    margin = tokens.em(0.5)
    area = (size[0] * PX_PER_CM - 2 * margin, size[1] * PX_PER_CM - 2 * margin)
    src = Source(text, file)
    try:
        module.layout(src, copy.deepcopy(data), figure, area)
        src.raise_errors()
    except Exception:  # noqa: BLE001 - a trial (a shortened list may leave a step pointing nowhere) only advises
        return False
    x0, y0, x1, y1 = _bounds(figure.items, tokens)
    return x1 - x0 <= area[0] + 1 and y1 - y0 <= area[1] + 1


def _ways_to_fit(module, name: str, data: dict, text: str, file: str, pt: float, size: list) -> str:
    """How to make an overflowing pattern fit its size, each way tried by laying it out
    again: the largest text size that fits, and how many of its steps fit on one slide."""
    import math

    ways = []
    smaller = next((p for p in range(math.ceil(pt) - 1, int(MIN_PT) - 1, -1) if _fits(module, data, text, file, p, size)), None)
    if smaller is not None:
        ways.append(f"font_size を {smaller} にすれば収まる")
    split = _first_that_fit(module, name, data, text, file, pt, size)
    if split is not None:
        ways.append(f"分けるなら、{split[0]} の最初の {split[1]} 個までがこの大きさの 1 枚に収まる" + part_note(data, split[1]) + _numbering_note(data, split[1]))
    if split is None and crowded_note(data):
        ways.append(crowded_note(data))
    ways.append("size を大きくする" if ways else "font_size を小さくするか、size を大きくするか、図を分ける")
    return "。".join(ways[:-1] + [("または " if len(ways) > 1 else "") + ways[-1]])


def _first_that_fit(module, name: str, data: dict, text: str, file: str, pt: float, size: list) -> tuple[str, int] | None:
    """(the list, how many of its first entries fit the size at this text size), laid
    out to see; None for a pattern that is one whole, or when not even two fit."""
    key = SPLIT_KEYS.get(name)
    entries = data.get(key) if key else None
    if not (isinstance(entries, list) and len(entries) > 2):
        return None
    cut = getattr(module, "first_part", None) or (lambda d, n: {**d, key: d[key][:n]})
    # Two or more to a figure: one step a slide is not a way to split.
    first = next((n for n in range(len(entries) - 1, 1, -1) if _fits(module, cut(data, n), text, file, pt, size)), None)
    return (key, first) if first is not None else None


def crowded_note(data: dict) -> str:
    """What makes a pattern too wide, where the pattern can tell (a layers
    figure: its fullest layer); "" otherwise."""
    module = _modules().get(data.get("pattern"))
    note = getattr(module, "crowded", None)
    return note(data) if note else ""


def part_note(data: dict, first: int) -> str:
    """What else the first figure of a split takes (a flow's ends its decisions
    reach), so the advice can be followed as written; "" for most patterns."""
    module = _modules().get(data.get("pattern"))
    note = getattr(module, "part_note", None)
    return note(data, first) if note else ""


def _numbering_note(data: dict, first: int) -> str:
    """For a numbered figure split in two: how the second part goes on numbering."""
    if not data.get("numbered"):
        return ""
    return f"。続きの図は \"number_from\": {data.get('number_from', 1) + first} で番号を続ける"


def fits_whole(data: dict, text: str, file: str, pt: float, size_cm: tuple[float, float]) -> bool:
    """Whether the whole pattern, laid out again, has its text at pt in an area of size_cm."""
    module = _modules().get(data.get("pattern"))
    return module is not None and _fits(module, data, text, file, pt, list(size_cm))


def turned(data: dict) -> dict | None:
    """The pattern laid the other way, where it can be (a flow top to bottom, left
    to right): a slide is wider than tall, so a long flow fits it larger across."""
    if data.get("pattern") == "flow" and data.get("direction", "down") == "down":
        return {**data, "direction": "right"}
    return None


def split_point(data: dict, text: str, file: str, pt: float, size_cm: tuple[float, float]) -> tuple[str, int] | None:
    """Where to split a pattern so its first part has its text at pt in an area of
    size_cm (a slide's, a page's): (the list, how many of its first entries), or None.
    A pattern's text grows with the whole figure, so a larger font_size cannot make it
    larger once fitted: splitting can."""
    module = _modules().get(data.get("pattern"))
    if module is None:
        return None
    return _first_that_fit(module, data["pattern"], data, text, file, pt, list(size_cm))


def _bounds(items: list, tokens: Tokens) -> tuple[float, float, float, float]:
    """The area the items cover, their text included."""
    from .base import measure

    rects = []
    for item in items:
        kind = item.get("type")
        size = item.get("font_size", tokens.body)
        if kind == "text":
            w, h = measure(item.get("text", ""), size)
            left = item["x"] - {"start": 0, "middle": w / 2, "end": w}[item.get("anchor", "start")]
            rects.append((left, item["y"] - h / 2, left + w, item["y"] + h / 2))
        elif "w" in item:
            rects.append((item["x"], item["y"], item["x"] + item["w"], item["y"] + item["h"]))
        else:
            points = [item[e] for e in ("from", "to") if isinstance(item.get(e), list)]
            if points:
                xs, ys = [p[0] for p in points], [p[1] for p in points]
                rects.append((min(xs), min(ys), max(xs), max(ys)))
                if item.get("label"):
                    w, h = measure(item["label"], item.get("font_size", tokens.body - 1))
                    mx, my = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
                    rects.append((mx - w / 2 - 3, my - h / 2, mx + w / 2 + 3, my + h / 2))
    if not rects:
        return (0.0, 0.0, 0.0, 0.0)
    return (min(r[0] for r in rects), min(r[1] for r in rects), max(r[2] for r in rects), max(r[3] for r in rects))


def _shift(items: list, dx: float, dy: float) -> None:
    for item in items:
        if "x" in item and "y" in item:
            item["x"] = round(item["x"] + dx, 2)
            item["y"] = round(item["y"] + dy, 2)
        for end in ("from", "to"):
            if isinstance(item.get(end), list):
                item[end] = [round(item[end][0] + dx, 2), round(item[end][1] + dy, 2)]
        if "points" in item:
            item["points"] = [[round(p[0] + dx, 2), round(p[1] + dy, 2)] for p in item["points"]]


__all__ = ["expand", "names", "split_point", "PatternError", "PX_PER_PT"]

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
COMMON_KEYS = {"pattern", "font_size", "size"}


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

    tokens = Tokens(float(pt))
    figure = Figure(tokens)
    margin = tokens.em(0.5)
    area = (size[0] * PX_PER_CM - 2 * margin, size[1] * PX_PER_CM - 2 * margin) if size else None
    module.layout(src, data, figure, area)
    src.raise_errors()

    # What was drawn, measured: patterns lay out around their own origin
    # (a loop line can run left of the first box), so everything is moved to start at 0.
    x0, y0, x1, y1 = _bounds(figure.items, tokens)
    _shift(figure.items, -x0, -y0)
    used = (x1 - x0, y1 - y0)
    if size:
        used_w, used_h = used
        if used_w > area[0] + 1 or used_h > area[1] + 1:
            need_w, need_h = (used_w + 2 * margin) / PX_PER_CM, (used_h + 2 * margin) / PX_PER_CM
            src.warning(
                figure, src.line_of("size"),
                f"指定の大きさ（{size[0]:g} × {size[1]:g} cm）に収まらない（{need_w:.1f} × {need_h:.1f} cm 要る）。"
                "font_size を小さくするか、size を大きくするか、図を分ける",
                "PATTERN_OVERFLOW",
            )
        # Centred in the area (a figure smaller than its area does not hug a corner).
        dx = margin + max(0.0, (area[0] - used_w) / 2)
        dy = margin + max(0.0, (area[1] - used_h) / 2)
        _shift(figure.items, dx, dy)
        out = {"items": figure.items, "font_size": round(tokens.body, 2), "size": list(size)}
    else:
        out = {"items": figure.items, "font_size": round(tokens.body, 2), "canvas": {"padding": round(tokens.em(0.6), 2)}}
    lines = list(figure.source_lines)
    lines += [None] * (len(figure.items) - len(lines))
    return out, figure.warnings, lines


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


__all__ = ["expand", "names", "PatternError", "PX_PER_PT"]

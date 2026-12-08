"""A small drawing language for free-form figures: boxes, arrows, frames, text and freehand lines.

The source is JSON (`図.shapes.json`):

    {
      "items": [
        {"id": "web", "type": "round", "x": 0, "y": 0, "text": "画面"},
        {"id": "api", "type": "rect", "at": {"right_of": "web", "gap": 80}, "text": "API", "style": "primary"},
        {"type": "arrow", "from": "web", "to": "api", "label": "HTTPS"},
        {"type": "frame", "contains": ["web", "api"], "label": "社内"},
        {"type": "path", "points": [[0, 120], [60, 100], [120, 130]], "smooth": true}
      ]
    }

Layout is resolved here (relative placement, sizes from text), then checked for the
mistakes that make a figure hard to read (text that does not fit, boxes on top of
each other, arrows through other boxes), then written as plain SVG.
"""

from __future__ import annotations

import base64
import contextvars
import json
import math
import re
import zlib
from dataclasses import dataclass, field
from html import escape

from .core import Diagnostic
from .colors import resolve as resolve_color
from .metrics import estimate_width, measurer_for

BOX_TYPES = ("rect", "round", "ellipse", "diamond", "cylinder", "note")
TYPES = BOX_TYPES + ("text", "arrow", "line", "frame", "path")
SIDES = ("top", "bottom", "left", "right")
PLACEMENTS = {"right_of", "left_of", "below", "above"}

# The keys each kind of item reads. Anything else is reported, with the
# nearest known key, rather than ignored.
_COMMON_KEYS = {"type", "id", "style", "font_size", "color", "fill", "stroke", "dx", "dy", "gap"}
ITEM_KEYS = {
    **{kind: _COMMON_KEYS | {"x", "y", "w", "h", "at", "text", "bold", "width", "dashed"} for kind in BOX_TYPES},
    "text": _COMMON_KEYS | {"x", "y", "text", "anchor", "bold"},
    "arrow": _COMMON_KEYS | {"from", "to", "from_side", "to_side", "route", "first", "label", "dashed", "head", "width"},
    "line": _COMMON_KEYS | {"from", "to", "from_side", "to_side", "route", "first", "label", "dashed", "head", "width"},
    # A frame goes round the boxes it contains, or covers the area x, y, w, h
    # (a band behind a row of a pattern, the same size as its neighbours).
    "frame": _COMMON_KEYS | {"contains", "label", "padding", "dashed", "x", "y", "w", "h", "bold"},
    "path": _COMMON_KEYS | {"points", "d", "smooth", "closed", "width", "dashed"},
}
TOP_KEYS = {"items", "font_size", "canvas", "size", "alt"}
CANVAS_KEYS = {"width", "height", "padding", "background"}


def _did_you_mean(key: str, known) -> str:
    import difflib

    close = difflib.get_close_matches(key, sorted(known), n=1, cutoff=0.6)
    return f"（「{close[0]}」のことなら直す）" if close else f"（使えるのは {', '.join(sorted(known))}）"

# The accents of the theme a new PowerPoint file starts with (python-pptx's default).
NEW_FILE_ACCENTS = ("#4F81BD", "#C0504D", "#9BBB59", "#8064A2", "#4BACC6", "#F79646")
DEFAULT_FONT_SIZE = 14
PX_PER_CM = 96 / 2.54
LINE_HEIGHT = 1.4
PAD_X, PAD_Y = 14, 9
MIN_W, MIN_H = 72, 36
DEFAULT_GAP = 48
FRAME_PAD = 18
CANVAS_PAD = 20

# Colours that mean something on their own keep it in every theme: a success
# does not turn orange because a deck's sixth accent is orange.
SEMANTIC = {
    "success": ("#E6F4EA", "#1E8E3E", "#0D652D"),
    "danger": ("#FCE8E6", "#D93025", "#A50E0E"),
    "warning": ("#FEF7E0", "#E37400", "#7A4100"),
    # A note is a yellow sheet in every deck, as one stuck on a page.
    "note": ("#FFF8C5", "#D4A72C", "#5C4A00"),
}

PALETTES = {
    "default": {
        "default": ("#FFFFFF", "#3B4252", "#1F2328"),
        "primary": ("#E8F0FE", "#1A73E8", "#1F2328"),
        "accent": ("#FEF3E2", "#E8710A", "#1F2328"),
        "success": SEMANTIC["success"],
        "danger": SEMANTIC["danger"],
        "warning": SEMANTIC["warning"],
        # Pushed back: white, grey outline, grey text (not the grey ground of "subtle").
        "muted": ("#FFFFFF", "#BDC1C6", "#80868B"),
        "note": SEMANTIC["note"],
        "plain": ("none", "none", "#1F2328"),
        # A light grey ground with dark text: things that are there but not the point.
        "subtle": ("#F1F3F4", "#B4B9BF", "#1F2328"),
        # The one thing to look at: solid accent with light text.
        "strong": ("#1A73E8", "#1A73E8", "#FFFFFF"),
        # A second solid colour, for a second kind of thing to look at.
        "strong2": ("#E8710A", "#E8710A", "#FFFFFF"),
        # Text or an outline in the accent colour, on a pale tint of it.
        "emphasis": ("#E8F0FE", "#1A73E8", "#1A56B8"),
    },
    "mono": {
        "default": ("#FFFFFF", "#222222", "#111111"),
        "primary": ("#EDEDED", "#222222", "#111111"),
        "accent": ("#DADADA", "#222222", "#111111"),
        "success": ("#FFFFFF", "#222222", "#111111"),
        "danger": ("#FFFFFF", "#000000", "#000000"),
        "warning": ("#F2F2F2", "#000000", "#000000"),
        "muted": ("#F7F7F7", "#888888", "#555555"),
        "note": ("#F7F7F7", "#555555", "#111111"),
        "plain": ("none", "none", "#111111"),
        "subtle": ("#F2F2F2", "#BBBBBB", "#111111"),
        "strong": ("#222222", "#222222", "#FFFFFF"),
        "strong2": ("#7A7A7A", "#7A7A7A", "#FFFFFF"),
        "emphasis": ("#EDEDED", "#111111", "#000000"),
    },
}
LINE_COLORS = {"default": "#3B4252", "mono": "#222222"}


def _line_role(palette: dict, item: dict, line_color: str) -> str:
    """A line's colour from its style (the style's outline colour: muted is the grey of
    a structure line, such as a lifeline or a frame), else the figure's line colour."""
    style = item.get("style")
    return palette[style][1] if style not in (None, "default") and style in palette else line_color
FRAME_COLORS = {"default": ("#5F6368", "#FAFBFC"), "mono": ("#444444", "none")}

_PATH_DATA = re.compile(r"^[MmLlHhVvCcSsQqTtAaZz0-9eE,.\s+-]*$")


class ShapesError(Exception):
    def __init__(self, diagnostics: list[Diagnostic]):
        super().__init__("; ".join(str(d) for d in diagnostics))
        self.diagnostics = diagnostics


@dataclass
class Box:
    id: str | None
    kind: str
    x: float
    y: float
    w: float
    h: float
    text: str
    style: str
    item: dict
    line: int | None

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        return self.y + self.h / 2


@dataclass
class Drawing:
    svg: str
    width: float
    height: float
    warnings: list[Diagnostic] = field(default_factory=list)
    drawio: str = ""
    # Everything as laid out, for other writers (.pptx): see build().
    layout: dict = field(default_factory=dict)
    drawio_warnings: list[Diagnostic] = field(default_factory=list)
    alt: str = ""  # the figure in words, for a screen reader: the SVG's <title>, the slide group's alt text


# ---------------------------------------------------------------- text sizes


_MEASURE: contextvars.ContextVar = contextvars.ContextVar("drawsmith_measure", default=None)


def text_width(text: str, size: float) -> float:
    """Width of one line: measured with the figure's font while build() runs, else estimated."""
    measurer = _MEASURE.get()
    if measurer is not None:
        try:
            return measurer.width(text, size)
        except OSError:
            pass
    return estimate_width(text, size)


def text_size(text: str, size: float) -> tuple[float, float]:
    lines = text.split("\n") if text else []
    if not lines:
        return 0.0, 0.0
    return max(text_width(l, size) for l in lines), len(lines) * size * LINE_HEIGHT


# ---------------------------------------------------------------- source lines


def item_lines(text: str, array: str = "items") -> list[int]:
    """1-based line where each element of the top-level array `array` starts, for messages.

    Every element counts, not only objects, so a stray string or number in the
    array does not shift the lines of the items after it.
    """
    lines: list[int] = []
    stack: list[str] = []
    line = 1
    key = None
    items_depth = None
    finished = False
    expect = False  # the next value at items depth starts a new element
    i = 0
    while i < len(text):
        c = text[i]
        at_items = items_depth is not None and len(stack) == items_depth
        if c == "\n":
            line += 1
            i += 1
            continue
        if c in " \t\r":
            i += 1
            continue
        if at_items and expect and c not in ",]":
            lines.append(line)
            expect = False
        if c == '"':
            j = i + 1
            while j < len(text) and text[j] != '"':
                if text[j] == "\\":
                    j += 1
                elif text[j] == "\n":
                    line += 1
                j += 1
            key = text[i + 1 : j]
            i = j + 1
            continue
        if c in "{[":
            if c == "[" and not finished and items_depth is None and stack == ["{"] and key == array:
                items_depth = 2
                expect = True
            stack.append(c)
        elif c in "}]":
            if stack:
                stack.pop()
            if items_depth is not None and len(stack) < items_depth:
                items_depth, finished = None, True
        elif c == "," and at_items:
            expect = True
        i += 1
    return lines


# ---------------------------------------------------------------- build


def build(text: str, file: str, theme: str = "default", fonts: tuple[str, ...] = (), deck=None, mode: str = "present") -> Drawing:
    """Parse, lay out, check and draw. Raises ShapesError for mistakes in the source.

    Text is measured with the first of `fonts` that can be found (the font the
    SVG will be drawn in), or estimated when none can. mode "read" sets the
    default text size of a pattern for reading on a screen.
    """
    token = _MEASURE.set(measurer_for(tuple(fonts)) if fonts else None)
    try:
        return _build(text, file, theme, fonts, deck, mode)
    finally:
        _MEASURE.reset(token)


def _build(text: str, file: str, theme: str, fonts: tuple[str, ...], deck, mode: str = "present") -> Drawing:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ShapesError([Diagnostic(file, e.lineno, f"JSON として読めない: {e.msg}")]) from None
    pattern_warnings: list[Diagnostic] = []
    pattern_lines = None
    pattern_name = data.get("pattern") if isinstance(data, dict) else None
    if isinstance(data, dict) and "pattern" in data:
        # A pattern is laid out into ordinary items, which are then checked and drawn like any others.
        from .patterns import PatternError, expand

        try:
            data, pattern_warnings, pattern_lines = expand(data, text, file, mode)
        except PatternError as e:
            raise ShapesError(e.diagnostics) from None
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise ShapesError([Diagnostic(file, 1, '一番外は {"items": [...]} の形にする（決まった形で描くなら {"pattern": "sequence", ...}）')])

    lines = pattern_lines if pattern_lines is not None else item_lines(text)
    items: list[dict] = data["items"]
    errors: list[Diagnostic] = []

    def where(index: int) -> int | None:
        return lines[index] if index < len(lines) else None

    def err(index: int, message: str, code: str | None = None) -> None:
        item = items[index] if isinstance(items[index], dict) else {}
        name = _item_name(item, index)
        errors.append(Diagnostic(file, where(index), f"{name}: {message}", code))

    top_errors = []
    for key in sorted(set(data) - TOP_KEYS):
        top_errors.append(Diagnostic(file, None, f"一番外に知らない項目「{key}」{_did_you_mean(key, TOP_KEYS)}", "UNKNOWN_KEY"))
    if isinstance(data.get("canvas"), dict):
        for key in sorted(set(data["canvas"]) - CANVAS_KEYS):
            top_errors.append(
                Diagnostic(file, None, f"canvas に知らない項目「{key}」{_did_you_mean(key, CANVAS_KEYS)}", "UNKNOWN_KEY")
            )
    if "font_size" in data and not _positive(data["font_size"]):
        top_errors.append(Diagnostic(file, None, "font_size は 0 より大きい数にする"))
    if "alt" in data and not (isinstance(data["alt"], str) and data["alt"].strip()):
        top_errors.append(Diagnostic(file, None, "alt は図を言葉で言った文字にする（読み上げや、Office の代替テキストになる）", "BAD_VALUE"))
    if "size" in data and not (
        isinstance(data["size"], list) and len(data["size"]) == 2 and all(_positive(v) and v <= 100 for v in data["size"])
    ):
        top_errors.append(Diagnostic(file, None, f'size は [幅, 高さ] を cm で書く（[15, 11] など。いまは {data["size"]!r}）', "BAD_VALUE"))
    canvas = data.get("canvas", {})
    if not isinstance(canvas, dict):
        top_errors.append(Diagnostic(file, None, 'canvas は {"width": 数, "height": 数} の形にする'))
    else:
        for k in ("width", "height", "padding"):
            if k in canvas and not (_positive(canvas[k]) or (k == "padding" and canvas[k] == 0)):
                top_errors.append(Diagnostic(file, None, f"canvas の {k} は 0 より大きい数にする"))
        if "background" in canvas and resolve_color(canvas["background"]) is None:
            top_errors.append(Diagnostic(file, None, f"canvas の background の色「{canvas['background']}」がわからない", "BAD_VALUE"))
    if top_errors:
        raise ShapesError(top_errors)

    base_size = _number(data.get("font_size"), DEFAULT_FONT_SIZE)
    palette = _deck_palette(deck) if deck is not None else PALETTES.get(theme, PALETTES["default"])
    font_family = ", ".join([*(f"'{f}'" for f in fonts), "sans-serif"])

    # 1. Check the items one by one.
    ids: dict[str, int] = {}
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            errors.append(Diagnostic(file, where(index), f"items[{index}]: {{...}} の形にする"))
            items[index] = {}
            continue
        kind = item.get("type")
        if kind not in TYPES:
            err(index, f"type は {', '.join(TYPES)} のどれか（いまは {kind!r}）")
            continue
        # A misspelt key ("font_szie") would otherwise be ignored without a word.
        for key in sorted(set(item) - ITEM_KEYS[kind]):
            err(index, f"{kind} に知らない項目「{key}」{_did_you_mean(key, ITEM_KEYS[kind])}", "UNKNOWN_KEY")
        if "id" in item:
            if not isinstance(item["id"], str) or not item["id"]:
                err(index, "id は空でない文字列にする")
            elif item["id"] in ids:
                err(index, f"id {item['id']!r} が重なっている（{where(ids[item['id']])} 行目にもある）")
            else:
                ids[item["id"]] = index
        style = item.get("style", "default")
        if kind in BOX_TYPES + ("text", "arrow", "line", "path") and (not isinstance(style, str) or style not in palette):
            err(index, f"style は {', '.join(palette)} のどれか（いまは {style!r}）")
        for k in ("x", "y", "dx", "dy"):
            if k in item and not _finite(item[k]):
                err(index, f"{k} は数にする")
        for k in ("w", "h", "font_size"):
            if k in item and not _positive(item[k]):
                err(index, f"{k} は 0 より大きい数にする")
        for k in ("width", "padding", "gap"):
            if k in item and not (_finite(item[k]) and item[k] >= 0):
                err(index, f"{k} は 0 以上の数にする")
        for k in ("text", "label"):
            if k in item and not isinstance(item[k], (str, int, float)):
                err(index, f"{k} は文字にする")
        # Values, not only names: "bold": "false" would otherwise be bold.
        for k in ("bold", "dashed", "smooth", "closed"):
            if k in item and not isinstance(item[k], bool):
                err(index, f"{k} は true か false にする（いまは {item[k]!r}）", "BAD_VALUE")
        for k in ("fill", "stroke", "color"):
            if k in item and resolve_color(item[k]) is None:
                err(index, f"{k} の色「{item[k]}」がわからない（#RRGGBB、#RGB、rgb(r, g, b)、red などの色の名前、none）", "BAD_VALUE")
        if "anchor" in item and item["anchor"] not in ("start", "middle", "end"):
            err(index, f"anchor は start、middle、end のどれか（いまは {item['anchor']!r}）", "BAD_VALUE")
        if "head" in item and item["head"] not in ("end", "start", "both", "none"):
            err(index, f"head は end、start、both、none のどれか（いまは {item['head']!r}）", "BAD_VALUE")
        if "first" in item and item["first"] not in ("h", "v"):
            err(index, f"first は h（横から）か v（縦から）（いまは {item['first']!r}）", "BAD_VALUE")
        if kind in BOX_TYPES:
            has_xy = "x" in item and "y" in item
            at = item.get("at")
            if not has_xy and not at:
                err(index, '置き場所がない。"x" と "y"、または "at": {"right_of": "id"} のように書く')
            if at is not None:
                if not isinstance(at, dict) or len(PLACEMENTS & set(at)) != 1:
                    err(index, f'"at" には {", ".join(sorted(PLACEMENTS))} のどれか 1 つを書く')
                else:
                    unknown = set(at) - PLACEMENTS - {"gap", "dx", "dy"}
                    if unknown:
                        err(index, f'"at" に知らない項目: {", ".join(sorted(unknown))}')
                    if not all(isinstance(at[k], str) for k in PLACEMENTS & set(at)):
                        err(index, '"at" の基準は箱の id（文字）にする')
                    if not all(_finite(at[k]) for k in ("gap", "dx", "dy") if k in at):
                        err(index, '"at" の gap・dx・dy は数にする')
        if kind == "text" and not ("x" in item and "y" in item):
            err(index, 'text には "x" と "y" が要る')
        if kind in ("arrow", "line"):
            for end in ("from", "to"):
                ref = item.get(end)
                if not (isinstance(ref, str) or _is_point(ref)):
                    err(index, f'"{end}" には箱の id か [x, y] を書く')
            for side in ("from_side", "to_side"):
                if side in item and item[side] not in SIDES:
                    err(index, f"{side} は {', '.join(SIDES)} のどれか")
            if item.get("route", "straight") not in ("straight", "elbow", "corner"):
                err(index, "route は straight、elbow、corner のどれか")
        if kind == "frame":
            area = all(k in item for k in ("x", "y", "w", "h"))
            if "contains" in item or not area:
                if (
                    not isinstance(item.get("contains"), list)
                    or not item["contains"]
                    or not all(isinstance(ref, str) for ref in item["contains"])
                ):
                    err(index, '"contains" に囲む箱の id（文字）を並べる（または "x"・"y"・"w"・"h" で場所を決める）')
            if style != "default" and (not isinstance(style, str) or style not in palette):
                err(index, f"style は {', '.join(palette)} のどれか（いまは {style!r}）")
        if kind == "path":
            if "d" in item:
                if not isinstance(item["d"], str) or not _PATH_DATA.match(item["d"]):
                    err(index, '"d" は SVG のパスの命令と数だけにする')
            elif not (isinstance(item.get("points"), list) and len(item["points"]) >= 2 and all(_is_point(p) for p in item["points"])):
                err(index, '"points" に [x, y] を 2 つ以上並べる（または "d" にパスを書く）')
    if errors:
        raise ShapesError(errors)

    # 2. References must name boxes.
    box_ids = {i for i, n in ids.items() if items[n]["type"] in BOX_TYPES}
    for index, item in enumerate(items):
        kind = item["type"]
        refs = []
        if kind in ("arrow", "line"):
            refs = [item[e] for e in ("from", "to") if isinstance(item[e], str)]
        elif kind == "frame":
            refs = list(item.get("contains", []))
        elif kind in BOX_TYPES and item.get("at"):
            refs = [v for k, v in item["at"].items() if k in PLACEMENTS]
        for ref in refs:
            if ref not in box_ids:
                err(index, f"{ref!r} という箱がない{_did_you_mean(str(ref), box_ids) if box_ids else ''}")
    if errors:
        raise ShapesError(errors)

    # 3. Sizes from text, then positions (relative ones in dependency order).
    boxes: dict[int, Box] = {}
    sizes: dict[int, tuple[float, float]] = {}
    for index, item in enumerate(items):
        if item["type"] not in BOX_TYPES:
            continue
        size = _number(item.get("font_size"), base_size)
        tw, th = text_size(str(item.get("text", "")), size)
        need_w, need_h = tw + 2 * PAD_X, th + 2 * PAD_Y
        if item["type"] == "diamond":  # text fits in the middle half of a diamond
            need_w, need_h = tw * 2 + 2 * PAD_X, th * 2 + PAD_Y
        elif item["type"] == "ellipse":
            need_w, need_h = tw * 1.42 + PAD_X, th * 1.42 + PAD_Y
        elif item["type"] == "cylinder":
            need_h = th + 2 * PAD_Y + 16
        w = _number(item.get("w"), max(MIN_W, need_w))
        h = _number(item.get("h"), max(MIN_H, need_h))
        sizes[index] = (w, h)  # too small for the text is reported after placement

    pending = [i for i in sizes if not ("x" in items[i] and "y" in items[i])]
    for index in sizes:
        if index not in pending:
            item = items[index]
            boxes[index] = _box(item, item["x"], item["y"], *sizes[index], where(index))
    while pending:
        progressed = False
        for index in list(pending):
            at = items[index]["at"]
            placement = next(k for k in at if k in PLACEMENTS)
            anchor_index = ids[at[placement]]
            if anchor_index not in boxes:
                continue
            a = boxes[anchor_index]
            w, h = sizes[index]
            gap = _number(at.get("gap"), DEFAULT_GAP)
            if placement == "right_of":
                x, y = a.x + a.w + gap, a.cy - h / 2
            elif placement == "left_of":
                x, y = a.x - gap - w, a.cy - h / 2
            elif placement == "below":
                x, y = a.cx - w / 2, a.y + a.h + gap
            else:
                x, y = a.cx - w / 2, a.y - gap - h
            x += _number(at.get("dx"), 0)
            y += _number(at.get("dy"), 0)
            boxes[index] = _box(items[index], x, y, w, h, where(index))
            pending.remove(index)
            progressed = True
        if not progressed:
            for index in pending:
                err(index, '"at" がたどれない（互いを基準にしている）')
            raise ShapesError(errors)

    by_id = {b.id: b for b in boxes.values() if b.id}

    # 4. Frames, arrows, paths and free text become drawing parts.
    warnings: list[Diagnostic] = list(pattern_warnings)

    def warn(index: int, message: str, code: str | None = None) -> None:
        item = items[index]
        name = _item_name(item, index)
        warnings.append(Diagnostic(file, where(index), f"{name}: {message}", code))

    canvas_background = (data.get("canvas") or {}).get("background", "#FFFFFF") if isinstance(data.get("canvas"), dict) else "#FFFFFF"
    line_color = deck.color("dk2") if deck is not None else LINE_COLORS.get(theme, LINE_COLORS["default"])
    frame_stroke, frame_fill = (
        (deck.color("dk2"), deck.tint("lt2", 0.6)) if deck is not None else FRAME_COLORS.get(theme, FRAME_COLORS["default"])
    )
    back: list[str] = []  # frames, drawn first
    middle: list[str] = []  # boxes
    front: list[str] = []  # lines, labels, text
    label_rects: list[tuple[int, tuple[float, float, float, float]]] = []  # line labels and free text
    frame_rects: list[tuple[int, tuple[float, float, float, float]]] = []
    frame_fills: dict[int, str] = {}
    bounds: list[tuple[float, float, float, float]] = []
    markers: set[str] = set()
    cells = _DrawioCells(fonts)
    layout: dict = {
        "boxes": [], "frames": [], "edges": [], "texts": [], "freehands": [], "base_size": base_size, "theme": theme,
        # The role colours as drawn, for outputs that cannot follow a deck's theme.
        "palette": {role: tuple(_color(c) for c in colors) for role, colors in palette.items()},
        # The deck's accents drawn as "primary" and "accent" (grey ones skipped).
        "accents": deck_accents(deck) if deck is not None else accents_of(list(NEW_FILE_ACCENTS)),
    }
    drawio_warnings: list[Diagnostic] = []
    # Freehand lines (index, polylines, filled) and the text they must not cover:
    # (what it is, its rectangle, the item it belongs to or None when drawn under everything in front).
    freehands: list[tuple[int, list[list[tuple[float, float]]], bool]] = []
    line_paths: list[tuple[int, list[tuple[float, float]]]] = []  # arrows and lines, as drawn
    under_text: list[tuple[str, tuple[float, float, float, float]]] = []

    # Frames, smallest first, so a frame around other frames is sized to hold
    # them (their labels and padding included), not just their boxes.
    frame_indexes = sorted(
        (i for i, item in enumerate(items) if item["type"] == "frame"),
        key=lambda i: len(set(items[i].get("contains", []))),
    )
    placed_frames: list[tuple[int, tuple[float, float, float, float]]] = []
    for index in frame_indexes:
        item = items[index]
        if "contains" not in item:  # an area of its own
            x0, y0 = float(item["x"]), float(item["y"])
            placed_frames.append((index, (x0, y0, x0 + float(item["w"]), y0 + float(item["h"]))))
            continue
        members = [by_id[i] for i in item["contains"]]
        pad = _number(item.get("padding"), FRAME_PAD)
        label = str(item.get("label", ""))
        size = _number(item.get("font_size"), base_size)
        top_room = size * LINE_HEIGHT + 6 if label else 0
        x0 = min(b.x for b in members) - pad
        y0 = min(b.y for b in members) - pad - top_room
        x1 = max(b.x + b.w for b in members) + pad
        y1 = max(b.y + b.h for b in members) + pad
        own = set(item["contains"])
        for other_index, (ox0, oy0, ox1, oy1) in placed_frames:
            if "contains" in items[other_index] and set(items[other_index]["contains"]) < own:
                x0, y0 = min(x0, ox0 - pad), min(y0, oy0 - pad - top_room)
                x1, y1 = max(x1, ox1 + pad), max(y1, oy1 + pad)
        placed_frames.append((index, (x0, y0, x1, y1)))

    # Drawn largest first, so an outer frame's fill does not hide the inner ones.
    for index, (x0, y0, x1, y1) in sorted(placed_frames, key=lambda f: -(f[1][2] - f[1][0]) * (f[1][3] - f[1][1])):
        item = items[index]
        label = str(item.get("label", ""))
        size = _number(item.get("font_size"), base_size)
        role = palette.get(item.get("style")) if item.get("style") not in (None, "default") else None
        stroke = item.get("stroke", role[1] if role else frame_stroke)
        fill = item.get("fill", role[0] if role else frame_fill)
        label_color = item.get("color", role[2] if role else stroke)
        dash = ' stroke-dasharray="6 4"' if item.get("dashed", True) else ""
        back.append(
            f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{x1 - x0:.1f}" height="{y1 - y0:.1f}" rx="6" '
            f'fill="{_color(fill)}" stroke="{_color(stroke)}" stroke-width="1.2"{dash}/>'
        )
        if label:
            back.append(_text_svg(label, x0 + 10, y0 + 6 + size * 0.5 * LINE_HEIGHT, size, _color(label_color), "start", bold=item.get("bold", True)))
            lw, lh = text_size(label, size)
            under_text.append((f"囲みの見出し「{label}」", (x0 + 10, y0 + 6, x0 + 10 + lw, y0 + 6 + lh)))
        bounds.append((x0, y0, x1, y1))
        frame_rects.append((index, (x0, y0, x1, y1)))
        frame_fills[index] = _color(fill)
        cells.frame(label, (x0, y0, x1, y1), _color(fill), _color(stroke), size, bool(item.get("dashed", True)))
        layout["frames"].append({"index": index, "rect": (x0, y0, x1, y1), "label": label, "size": size, "item": item})
        # Boxes that are not members must stay outside the frame (an area frame
        # holds whatever is drawn on it).
        for b in boxes.values():
            if "contains" in item and b.id not in item["contains"] and _overlaps((b.x, b.y, b.x + b.w, b.y + b.h), (x0, y0, x1, y1)):
                warn(index, f"囲みの中に、囲む指定のない箱「{_shown(b)}」が入っている")

    for index, box in boxes.items():
        middle.append(_box_svg(box, palette, base_size))
        cells.box(index, box, palette, base_size)
        layout["boxes"].append({"index": index, "box": box})
        bounds.append((box.x, box.y, box.x + box.w, box.y + box.h))
        size = _number(box.item.get("font_size"), base_size)
        tw, th = text_size(box.text, size)
        if box.text:
            ty = box.cy + (5 if box.kind == "cylinder" else 0)
            under_text.append((f"箱「{_shown(box)}」の文字", (box.cx - tw / 2, ty - th / 2, box.cx + tw / 2, ty + th / 2)))
        room_w, room_h = box.w - 2 * PAD_X, box.h - 2 * PAD_Y
        if box.kind == "diamond":
            room_w, room_h = box.w / 2 - PAD_X / 2, box.h / 2
        elif box.kind == "ellipse":
            room_w, room_h = box.w / 1.42 - PAD_X / 2, box.h / 1.42 - PAD_Y / 2
        if box.text and (tw > room_w + 0.5 or th > room_h + 0.5):
            warn(index, f"文字が箱からはみ出す（文字の幅 {tw:.0f}、高さ {th:.0f}。w・h を外すと文字に合わせる）")

    # Boxes on top of each other.
    ordered = sorted(boxes.items())
    for n, (i, a) in enumerate(ordered):
        for j, b in ordered[n + 1 :]:
            if _overlaps(_rect(a), _rect(b)):
                warn(j, f"箱「{_shown(a)}」と重なっている")

    for index, item in enumerate(items):
        kind = item["type"]
        if kind in ("arrow", "line"):
            start_box = by_id.get(item["from"]) if isinstance(item["from"], str) else None
            end_box = by_id.get(item["to"]) if isinstance(item["to"], str) else None
            points = _route(item, start_box, end_box)
            color = _color(item.get("stroke", _line_role(palette, item, line_color)))
            width = _number(item.get("width"), 1.6)
            dash = ' stroke-dasharray="6 4"' if item.get("dashed") else ""
            head = item.get("head", "end" if kind == "arrow" else "none")
            marker_attrs = ""
            if head in ("end", "both"):
                markers.add(color)
                marker_attrs += f' marker-end="url(#{_marker_id(color)})"'
            if head in ("start", "both"):
                markers.add(color)
                marker_attrs += f' marker-start="url(#{_marker_id(color)}-start)"'
            d = "M " + " L ".join(f"{x:.1f} {y:.1f}" for x, y in points)
            front.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}"{dash}{marker_attrs}/>')
            xs, ys = [p[0] for p in points], [p[1] for p in points]
            bounds.append((min(xs), min(ys), max(xs), max(ys)))

            label_size = _number(item.get("font_size"), base_size - 1)
            edge_layout = {"index": index, "points": points, "start": start_box, "end": end_box, "head": head,
                           "width": width, "item": item, "label": None}
            layout["edges"].append(edge_layout)
            cells.edge(
                points,
                _box_index(boxes, start_box),
                start_box,
                _box_index(boxes, end_box),
                end_box,
                str(item.get("label", "")),
                color,
                width,
                bool(item.get("dashed")),
                head,
                item.get("route", "straight") != "straight",
                label_size,
            )

            line_paths.append((index, points))
            for b in boxes.values():
                if b is start_box or b is end_box:
                    continue
                if any(_segment_hits_rect(p, q, _shrink(_rect(b), 2)) for p, q in zip(points, points[1:])):
                    warn(index, f"線が箱「{_shown(b)}」の上を通っている（route を変えるか、箱をずらす）")

            label = str(item.get("label", ""))
            if label:
                size = _number(item.get("font_size"), base_size - 1)
                lx, ly, vertical = _label_point(points)
                tw, th = text_size(label, size)
                if vertical:
                    lx += tw / 2 + 6  # beside a vertical segment, not on it
                rect = (lx - tw / 2 - 3, ly - th / 2 - 1, lx + tw / 2 + 3, ly + th / 2 + 1)
                # The label's ground is what it sits on: the frame around it, or the canvas.
                holder = _holding_frame(rect, frame_rects, frame_fills)
                ground = frame_fills[holder] if holder is not None else _color(canvas_background)
                front.append(
                    f'<rect x="{rect[0]:.1f}" y="{rect[1]:.1f}" width="{rect[2] - rect[0]:.1f}" '
                    f'height="{rect[3] - rect[1]:.1f}" fill="{ground}" fill-opacity="0.92"/>'
                )
                front.append(_text_svg(label, lx, ly, size, color, "middle"))
                edge_layout["label"] = {"text": label, "rect": rect, "size": size, "frame": holder}
                label_rects.append((index, rect))
                bounds.append(rect)
        elif kind == "path":
            color = _color(item.get("stroke", _line_role(palette, item, line_color)))
            fill = _color(item.get("fill", "none"))
            width = _number(item.get("width"), 2)
            if "d" in item:
                d = item["d"]
            else:
                pts = [(float(p[0]), float(p[1])) for p in item["points"]]
                d = _smooth_path(pts, item.get("closed", False)) if item.get("smooth") else (
                    "M " + " L ".join(f"{x:.1f} {y:.1f}" for x, y in pts) + (" Z" if item.get("closed") else "")
                )
            cells.freehand(item, color, fill, width)
            layout["freehands"].append({"index": index, "item": item, "width": width})
            polylines = [line for line in _freehand_polylines(item) if line]
            drawn = [p for line in polylines for p in line]
            if drawn:
                # Half the stroke on every side, so a thick line is not cut at the canvas edge.
                half = width / 2
                xs, ys = [p[0] for p in drawn], [p[1] for p in drawn]
                bounds.append((min(xs) - half, min(ys) - half, max(xs) + half, max(ys) + half))
            freehands.append((index, polylines, fill != "none"))
            dash = ' stroke-dasharray="6 4"' if item.get("dashed") else ""
            front.append(
                f'<path d="{escape(d)}" fill="{fill}" stroke="{color}" stroke-width="{width}" '
                f'stroke-linecap="round" stroke-linejoin="round"{dash}/>'
            )
        elif kind == "text":
            size = _number(item.get("font_size"), base_size)
            style = item.get("style", "default")
            color = _color(item.get("color", palette[style][2]))
            anchor = item.get("anchor", "start")
            if anchor not in ("start", "middle", "end"):
                anchor = "start"
            content = str(item.get("text", ""))
            front.append(_text_svg(content, item["x"], item["y"], size, color, anchor, bold=bool(item.get("bold"))))
            tw, th = text_size(content, size)
            left = item["x"] - (tw / 2 if anchor == "middle" else tw if anchor == "end" else 0)
            rect = (left, item["y"] - th / 2, left + tw, item["y"] + th / 2)
            bounds.append(rect)
            label_rects.append((index, rect))
            cells.text(content, rect, anchor, size, color, bool(item.get("bold")))
            layout["texts"].append({"index": index, "rect": rect, "anchor": anchor, "size": size, "text": content, "item": item})

    def _end_name(ref) -> str:
        """A line's end as a message names it: the id written, or what the box
        says when a pattern made it (its ids start with "_" and are written nowhere)."""
        if not isinstance(ref, str):
            return "点"
        if ref.startswith("_") and ids.get(ref) in boxes:
            return f"「{_shown(boxes[ids[ref]])}」"
        return ref

    def _frame_name(frame_index: int) -> str:
        """A frame as a message names it: its heading, else the boxes it holds."""
        frame = items[frame_index]
        if frame.get("label"):
            return f"囲み「{str(frame['label']).splitlines()[0]}」"
        held = [f"「{_shown(boxes[ids[ref]])}」" for ref in frame.get("contains", []) if ids.get(ref) in boxes]
        if held:
            return "".join(held[:2]) + ("など" if len(held) > 2 else "") + "を囲む囲み"
        return f"囲み（items[{frame_index}]）"

    for index, rect in label_rects:
        what = "文字" if items[index]["type"] == "text" else "線のラベル"
        for b in boxes.values():
            if _overlaps(rect, _shrink(_rect(b), 1)):
                warn(index, f"{what}が箱「{_shown(b)}」にかぶっている")
        for frame_index, frame in frame_rects:
            if _crosses_border(rect, frame):
                warn(index, f"{what}が{_frame_name(frame_index)}の線にかかっている")
        # Another arrow or line running through this text (a line's own label sits on it by design).
        for other, points in line_paths:
            if other == index:
                continue
            if any(_segment_hits_rect(p, q, _shrink(rect, 1)) for p, q in zip(points, points[1:])):
                warn(index, f"{what}の上を、別の線（{_line_name(items[other], other, _end_name)}）が通っている（ラベルの線を短くするか、箱をずらす）")

    # Two pieces of text over each other (free text, line labels): reported on the later one.
    def _text_name(i: int) -> str:
        item = items[i]
        if item["type"] == "text":
            return f"文字「{item.get('text', '')}」"
        return f"線のラベル「{item.get('label', '')}」"

    for n, (index, rect) in enumerate(label_rects):
        for other, other_rect in label_rects[:n]:
            if _overlaps(_shrink(rect, 1), _shrink(other_rect, 1)):
                warn(index, f"{_text_name(index)}が{_text_name(other)}と重なっている（どちらかをずらす）", "TEXT_OVERLAP")

    # Freehand lines are free to cross boxes and lines (a circle around a box is
    # the point of them), but not to run through text, and a filled shape must
    # not hide what is under it.
    for index, polylines, filled in freehands:
        texts = list(under_text)
        for other, rect in label_rects:
            what = "文字" if items[other]["type"] == "text" else "線のラベル"
            content = str(items[other].get("text" if what == "文字" else "label", ""))
            texts.append((f"{what}「{content}」", rect, other))
        segments = [(p, q) for line in polylines for p, q in zip(line, line[1:])]
        for entry in texts:
            name, rect = entry[0], entry[1]
            if any(_segment_hits_rect(p, q, _shrink(rect, 1)) for p, q in segments):
                warn(index, f"フリーハンドの線が{name}にかかっている")
        if not filled or not polylines or len(polylines[0]) < 3:
            continue
        polygon = polylines[0]
        for b in boxes.values():
            if _polygon_overlaps_rect(polygon, _shrink(_rect(b), 1)):
                warn(index, f"塗った形が箱「{_shown(b)}」を隠している（fill を外すか、形をずらす）")
        for entry in texts:
            name, rect = entry[0], entry[1]
            drawn_before = len(entry) == 2 or entry[2] < index  # text later in the list is drawn on top
            if drawn_before and not name.startswith("箱「") and _polygon_overlaps_rect(polygon, _shrink(rect, 1)):
                warn(index, f"塗った形が{name}を隠している（その文字を形より後に書くか、形をずらす）")

    # 5. Canvas.
    if not bounds:
        raise ShapesError([Diagnostic(file, 1, "描くものがない")])
    canvas = data.get("canvas") or {}
    physical = data.get("size")
    if physical is not None:
        # A size in centimetres: the figure is laid out for that area (a pattern
        # fills it) and placed at that size, not enlarged to fill a slide.
        vw, vh = physical[0] * PX_PER_CM, physical[1] * PX_PER_CM
        canvas = {"width": vw, "height": vh, **{k: v for k, v in canvas.items() if k == "background"}}
    if canvas.get("width") and canvas.get("height"):
        vw, vh = float(canvas["width"]), float(canvas["height"])
        x0, y0 = min(b[0] for b in bounds), min(b[1] for b in bounds)
        x1, y1 = max(b[2] for b in bounds), max(b[3] for b in bounds)
        # A box placed below a narrower one is centred on it, so it can reach left of
        # the first box's x = 0. What fits the size is drawn whole: the view moves to it.
        vx = _view_start(x0, x1, vw)
        vy = _view_start(y0, y1, vh)
        overflow_said = any(w.code == "PATTERN_OVERFLOW" for w in pattern_warnings)
        if (x0 < vx or y0 < vy or x1 > vx + vw or y1 > vy + vh) and not overflow_said:
            warnings.append(Diagnostic(file, None, f"canvas（{vw:.0f}×{vh:.0f}）からはみ出している（中身は {x0:.0f},{y0:.0f}〜{x1:.0f},{y1:.0f}）"))
    else:
        pad = _number(canvas.get("padding"), CANVAS_PAD)
        x0, y0 = min(b[0] for b in bounds) - pad, min(b[1] for b in bounds) - pad
        x1, y1 = max(b[2] for b in bounds) + pad, max(b[3] for b in bounds) + pad
        vx, vy, vw, vh = x0, y0, x1 - x0, y1 - y0

    background = canvas.get("background", "#FFFFFF")
    defs = "".join(_marker_defs(c) for c in sorted(markers))
    alt = data["alt"].strip() if isinstance(data.get("alt"), str) else describe(items, pattern_name)
    # Japanese text drawn with Japanese glyph shapes (without it, a pan-CJK font may pick Chinese ones).
    written = data["alt"] if isinstance(data.get("alt"), str) else ""
    lang = ' xml:lang="ja" lang="ja"' if any(is_japanese(ch) for ch in written + "".join(_words(items))) else ""
    # With a size, the width and height are centimetres: Office places it at that size.
    size_attrs = f'width="{physical[0]:g}cm" height="{physical[1]:g}cm"' if physical is not None else f'width="{vw:.0f}" height="{vh:.0f}"'
    svg = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" {size_attrs} '
        f'viewBox="{vx:.1f} {vy:.1f} {vw:.1f} {vh:.1f}" font-family="{escape(font_family)}"{lang} '
        'role="img" aria-labelledby="drawsmith-alt">\n'
        f'<title id="drawsmith-alt">{escape(alt)}</title>\n'
        f"<defs>{defs}</defs>\n"
        f'<rect x="{vx:.1f}" y="{vy:.1f}" width="{vw:.1f}" height="{vh:.1f}" fill="{_color(background)}"/>\n'
        + "\n".join(back + middle + front)
        + "\n</svg>\n"
    )
    return Drawing(
        svg=svg,
        width=vw,
        height=vh,
        warnings=warnings,
        drawio=cells.document(vx, vy, vw, vh, _color(background)),
        layout={**layout, "view": (vx, vy, vw, vh), "placed": physical is not None, "pattern": pattern_lines is not None},
        drawio_warnings=drawio_warnings,
        alt=alt,
    )


ALT_LIMIT = 250  # about what a screen reader user hears out before skipping on


def is_japanese(ch: str) -> bool:
    return "\u3040" <= ch <= "\u30ff" or "\u4e00" <= ch <= "\u9fff" or "\uff00" <= ch <= "\uffef"  # kana, kanji, full-width forms


def _words(items: list[dict]) -> list[str]:
    """What the figure says, once each, in the order it was written."""
    words: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        line = item.get("type") in ("arrow", "line")
        value = item.get("label") if line or item.get("type") == "frame" else item.get("text")
        if line and isinstance(value, str) and len(value.strip()) <= 3:
            continue  # はい・いいえ, OK: how two boxes connect, not what the figure says
        if isinstance(value, str) and value.strip():
            word = " ".join(value.split())
            if word not in words:
                words.append(word)
    return words


def describe(items: list[dict], pattern: str | None = None) -> str:
    """The figure in words, from what it says, in the order it was written (a pattern
    writes its steps in order): box and free text, the labels of lines, the headings
    of frames. Long figures end with how many more there are."""
    words = _words(items)
    head = "図"
    if pattern:
        from .patterns.catalog import PURPOSE

        purpose = PURPOSE.get(pattern, "")
        head = f"図（{purpose.split('（')[0]}）" if purpose else "図"
    shown: list[str] = []
    for word in words:
        if len("、".join(shown + [word])) > ALT_LIMIT:
            break
        shown.append(word)
    rest = len(words) - len(shown)
    if not shown:
        return head
    return f"{head}：{'、'.join(shown)}" + (f"、ほか {rest} 個" if rest else "")


# ---------------------------------------------------------------- pieces


def _view_start(low: float, high: float, length: float) -> float:
    """Where a view of this length starts along one axis: at 0, unless the content
    lies partly outside 0..length but would fit, when it starts where the content does."""
    if low >= 0 and high <= length:
        return 0.0
    if high - low > length:
        return 0.0  # does not fit either way: drawn from 0, and the overflow is reported
    return low if low < 0 else high - length


def _holding_frame(rect, frame_rects, fills) -> int | None:
    """The innermost filled frame the rectangle lies in, if any."""
    inside = [
        (index, (f[2] - f[0]) * (f[3] - f[1]))
        for index, f in frame_rects
        if f[0] <= rect[0] and f[1] <= rect[1] and rect[2] <= f[2] and rect[3] <= f[3] and fills.get(index, "none") != "none"
    ]
    return min(inside, key=lambda entry: entry[1])[0] if inside else None


def _item_name(item: dict, index: int) -> str:
    """How a message names an item: by its id, or, for the parts a pattern made
    (ids starting with "_"), by what it says."""
    if item.get("id") and not str(item["id"]).startswith("_"):
        return f"「{item['id']}」"
    for key in ("text", "label"):
        if item.get(key):
            return f"「{_one_line(str(item[key]))}」"
    return f"items[{index}]" if not item.get("id") else "図の部品"


def _shown(box) -> str:
    if box.id and not box.id.startswith("_"):
        return box.id
    return _one_line(box.text) if box.text else "（文字のない箱）"


def _one_line(text: str, limit: int = 24) -> str:
    """Text on one line, as a message quotes it: wrapped Japanese joined as it
    was written ("プライベート" alone does not say which of two subnets)."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    joined = lines[0] if lines else ""
    for line in lines[1:]:
        glue = "" if is_japanese(joined[-1]) or is_japanese(line[0]) else " "
        joined += glue + line
    return joined if len(joined) <= limit else joined[: limit - 1] + "…"


def _deck_palette(deck) -> dict:
    """Style roles in a deck's theme colours: fills are light tints of the accents,
    outlines the accents themselves, text the theme's dark colour. "danger" keeps
    its red: a warning should not turn blue because the deck's accent is blue."""
    from .theme import mix

    text = deck.color("dk1")
    first, second = deck_accents(deck)
    strong = deck.color(first)
    return {
        "default": (deck.color("lt1"), deck.color("dk2"), text),
        "primary": (deck.tint(first, 0.85), strong, text),
        "accent": (deck.tint(second, 0.85), deck.color(second), text),
        "success": SEMANTIC["success"],
        "danger": SEMANTIC["danger"],
        "warning": SEMANTIC["warning"],
        "muted": (deck.color("lt1"), deck.tint("dk1", 0.7), deck.tint("dk1", 0.45)),
        "note": SEMANTIC["note"],
        "plain": ("none", "none", text),
        "subtle": (mix(deck.color("lt1"), text, 0.06), mix(deck.color("lt1"), text, 0.3), text),
        "strong": (strong, strong, ink_on(strong, deck.color("lt1"), text)),
        "strong2": (deck.color(second), deck.color(second), ink_on(deck.color(second), deck.color("lt1"), text)),
        "emphasis": (deck.tint(first, 0.88), strong, mix(strong, "#000000", 0.25)),
    }


def deck_accents(deck) -> tuple[str, str]:
    """The deck's accents that "primary" and "accent" (and strong, strong2) are drawn in."""
    return accents_of([deck.color(f"accent{i}") for i in range(1, 7)])


def accents_of(colors: list[str]) -> tuple[str, str]:
    """(first, second) accent slots from the six accent colours: the first that
    does not pass for grey nor red nor green (those mean failure and success: a
    flow's first step in the deck's red read as its error end), and a second
    likewise, an orange if there is one. A deck whose only vivid colour is red
    keeps it."""
    import colorsys

    vivid, hues = [], {}
    for n, color in enumerate(colors, 1):
        r, g, b = (int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))
        hue, lightness, saturation = colorsys.rgb_to_hls(r, g, b)
        if saturation * (1 - abs(2 * lightness - 1)) >= 0.2:
            vivid.append(f"accent{n}")
            hues[f"accent{n}"] = hue * 360
    def meaning(slot: str) -> bool:  # red or green: failure or success
        return hues[slot] < 20 or hues[slot] > 340 or 75 <= hues[slot] <= 165

    first = next((s for s in vivid if not meaning(s)), vivid[0] if vivid else "accent1")
    rest = [s for s in vivid if s != first and not meaning(s)]
    orange = [s for s in rest if 20 <= hues[s] <= 55]
    second = (orange or rest or [s for s in vivid if s != first] or ["accent2"])[0]
    return first, second


def ink_on(fill: str, light: str = "#FFFFFF", dark: str = "#1F2328") -> str:
    """Light or dark text, whichever has more contrast on the fill (WCAG luminance)."""
    def luminance(color: str) -> float:
        parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    on = luminance(fill)
    return light if (luminance(light) + 0.05) / (on + 0.05) > (on + 0.05) / (luminance(dark) + 0.05) else dark


def _finite(value) -> bool:
    """A real number: not true/false (which Python counts as numbers), not NaN or Infinity (which JSON lets through)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _positive(value) -> bool:
    return _finite(value) and value > 0


def _number(value, default: float) -> float:
    return float(value) if _finite(value) else float(default)


def _is_point(value) -> bool:
    return isinstance(value, list) and len(value) == 2 and all(_finite(v) for v in value)


_COLOR = re.compile(r"^(#[0-9A-Fa-f]{3,8}|[a-zA-Z]+|none)$")


def _color(value) -> str:
    """The colour as #RRGGBB (or none): what every output is given. Only plain
    colours reach the SVG: no url(...) or anything else that could load."""
    return resolve_color(value) or "#000000"


def _box(item: dict, x: float, y: float, w: float, h: float, line: int | None) -> Box:
    return Box(
        id=item.get("id"),
        kind=item["type"],
        x=float(x),
        y=float(y),
        w=w,
        h=h,
        text=str(item.get("text", "")),
        style=item.get("style", "note" if item["type"] == "note" else "default"),
        item=item,
        line=line,
    )


def _rect(b: Box) -> tuple[float, float, float, float]:
    return (b.x, b.y, b.x + b.w, b.y + b.h)


def _shrink(r, by: float):
    return (r[0] + by, r[1] + by, r[2] - by, r[3] - by)


def _overlaps(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _line_name(item: dict, index: int, end=None) -> str:
    """A line as a message names it: its ends, its label, and where it is in
    items (left out for a pattern's lines, whose items nobody wrote)."""
    if end is None:
        def end(ref):
            return ref if isinstance(ref, str) else "点"

    label = item.get("label")
    made = any(isinstance(item.get(k), str) and item[k].startswith("_") for k in ("from", "to"))
    return f"{end(item['from'])} → {end(item['to'])}" + (f"「{label}」" if label else "") + ("" if made else f"、items[{index}]")


def _crosses_border(inner, frame) -> bool:
    """Whether a rectangle sits on the outline of another: overlapping it, but not inside it."""
    inside = inner[0] >= frame[0] and inner[1] >= frame[1] and inner[2] <= frame[2] and inner[3] <= frame[3]
    return _overlaps(inner, frame) and not inside


def _segment_hits_rect(p, q, r) -> bool:
    """Liang-Barsky clipping: does segment p-q pass through rectangle r?"""
    (x0, y0), (x1, y1) = p, q
    dx, dy = x1 - x0, y1 - y0
    t0, t1 = 0.0, 1.0
    for edge_p, edge_q in ((-dx, x0 - r[0]), (dx, r[2] - x0), (-dy, y0 - r[1]), (dy, r[3] - y0)):
        if edge_p == 0:
            if edge_q < 0:
                return False
        else:
            t = edge_q / edge_p
            if edge_p < 0:
                t0 = max(t0, t)
            else:
                t1 = min(t1, t)
            if t0 > t1:
                return False
    return True


def _side_point(b: Box, side: str) -> tuple[float, float]:
    return {
        "top": (b.cx, b.y),
        "bottom": (b.cx, b.y + b.h),
        "left": (b.x, b.cy),
        "right": (b.x + b.w, b.cy),
    }[side]


def _boundary_point(b: Box, toward: tuple[float, float]) -> tuple[float, float]:
    """Where the line from the box centre toward a point leaves the box outline."""
    dx, dy = toward[0] - b.cx, toward[1] - b.cy
    if dx == 0 and dy == 0:
        return (b.cx, b.cy)
    hw, hh = b.w / 2, b.h / 2
    if b.kind == "ellipse":
        t = 1 / math.sqrt((dx / hw) ** 2 + (dy / hh) ** 2)
    elif b.kind == "diamond":
        t = 1 / (abs(dx) / hw + abs(dy) / hh)
    else:
        t = min(hw / abs(dx) if dx else math.inf, hh / abs(dy) if dy else math.inf)
    return (b.cx + dx * t, b.cy + dy * t)


def _end(item: dict, key: str, box: Box | None):
    value = item[key]
    return (float(value[0]), float(value[1])) if box is None else None


def _route(item: dict, a: Box | None, b: Box | None) -> list[tuple[float, float]]:
    route = item.get("route", "straight")
    pa = _end(item, "from", a)
    pb = _end(item, "to", b)
    ca = pa or (a.cx, a.cy)
    cb = pb or (b.cx, b.cy)

    if route == "straight":
        start = _side_point(a, item["from_side"]) if a and "from_side" in item else (pa or _boundary_point(a, cb))
        end = _side_point(b, item["to_side"]) if b and "to_side" in item else (pb or _boundary_point(b, start))
        return [start, end]

    dx, dy = cb[0] - ca[0], cb[1] - ca[1]
    if route == "corner":
        # One bend: leave sideways, arrive from above or below (or the other way round).
        horizontal_first = item.get("first", "h" if abs(dx) >= abs(dy) else "v") == "h"
        if horizontal_first:
            start = pa or _side_point(a, "right" if dx >= 0 else "left")
            end = pb or _side_point(b, "top" if dy >= 0 else "bottom")
            return [start, (end[0], start[1]), end]
        start = pa or _side_point(a, "bottom" if dy >= 0 else "top")
        end = pb or _side_point(b, "left" if dx >= 0 else "right")
        return [start, (start[0], end[1]), end]

    # elbow: leave and arrive on facing sides, bending halfway.
    gap_x = (b.x - (a.x + a.w) if dx >= 0 else a.x - (b.x + b.w)) if a and b else abs(dx)
    gap_y = (b.y - (a.y + a.h) if dy >= 0 else a.y - (b.y + b.h)) if a and b else abs(dy)
    horizontal = item.get("first", "h" if gap_x >= gap_y else "v") == "h"
    if horizontal:
        start = pa or _side_point(a, item.get("from_side", "right" if dx >= 0 else "left"))
        end = pb or _side_point(b, item.get("to_side", "left" if dx >= 0 else "right"))
        if abs(start[1] - end[1]) < 0.5:
            return [start, end]
        mid = (start[0] + end[0]) / 2
        return [start, (mid, start[1]), (mid, end[1]), end]
    start = pa or _side_point(a, item.get("from_side", "bottom" if dy >= 0 else "top"))
    end = pb or _side_point(b, item.get("to_side", "top" if dy >= 0 else "bottom"))
    if abs(start[0] - end[0]) < 0.5:
        return [start, end]
    mid = (start[1] + end[1]) / 2
    return [start, (start[0], mid), (end[0], mid), end]


def _label_point(points) -> tuple[float, float, bool]:
    """Middle of the longest segment, and whether that segment is vertical."""
    best = max(zip(points, points[1:]), key=lambda s: math.dist(s[0], s[1]))
    (x0, y0), (x1, y1) = best
    return (x0 + x1) / 2, (y0 + y1) / 2, abs(x1 - x0) < abs(y1 - y0) * 0.3


def _smooth_segments(points, closed: bool):
    """Catmull-Rom spline through the points, as cubic Bézier segments (start, c1, c2, end)."""
    pts = list(points)
    if closed:
        pts = [pts[-1], *pts, pts[0], pts[1]]
    else:
        pts = [pts[0], *pts, pts[-1]]
    segments = []
    for i in range(1, len(pts) - 2):
        p0, p1, p2, p3 = pts[i - 1], pts[i], pts[i + 1], pts[i + 2]
        c1 = (p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6)
        c2 = (p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6)
        segments.append((p1, c1, c2, p2))
    return segments


def _smooth_path(points, closed: bool) -> str:
    segments = _smooth_segments(points, closed)
    start = segments[0][0]
    d = [f"M {start[0]:.1f} {start[1]:.1f}"]
    for _, c1, c2, end in segments:
        d.append(f"C {c1[0]:.1f} {c1[1]:.1f} {c2[0]:.1f} {c2[1]:.1f} {end[0]:.1f} {end[1]:.1f}")
    if closed:
        d.append("Z")
    return " ".join(d)


_CURVE_STEPS = 24


def _cubic_points(p0, c1, c2, p1, steps: int = _CURVE_STEPS):
    out = []
    for k in range(1, steps + 1):
        t = k / steps
        u = 1 - t
        out.append(
            (
                u * u * u * p0[0] + 3 * u * u * t * c1[0] + 3 * u * t * t * c2[0] + t * t * t * p1[0],
                u * u * u * p0[1] + 3 * u * u * t * c1[1] + 3 * u * t * t * c2[1] + t * t * t * p1[1],
            )
        )
    return out


def _quadratic_points(p0, c, p1, steps: int = _CURVE_STEPS):
    out = []
    for k in range(1, steps + 1):
        t = k / steps
        u = 1 - t
        out.append((u * u * p0[0] + 2 * u * t * c[0] + t * t * p1[0], u * u * p0[1] + 2 * u * t * c[1] + t * t * p1[1]))
    return out


def _freehand_polylines(item: dict) -> list[list[tuple[float, float]]]:
    """The line a path item actually draws, as polylines (one per subpath), curves sampled along the curve."""
    if "d" in item:
        return _path_polylines(item["d"])
    pts = [(float(p[0]), float(p[1])) for p in item["points"]]
    closed = bool(item.get("closed"))
    if item.get("smooth"):
        segments = _smooth_segments(pts, closed)
        line = [segments[0][0]]
        for p0, c1, c2, p1 in segments:
            line += _cubic_points(p0, c1, c2, p1)
        return [line]
    return [pts + ([pts[0]] if closed else [])]


_PATH_TOKEN = re.compile(r"[MmLlHhVvCcSsQqTtAaZz]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_PATH_ARGS = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0}


def _path_polylines(d: str) -> list[list[tuple[float, float]]]:
    """SVG path data as the polylines it draws (one per subpath).

    Follows relative commands, the shorthand curves (S, T reflect the previous
    control point) and arcs, and samples curves along the curve itself, so both
    the canvas size and the overlap checks see the line that is really drawn.
    """
    tokens = _PATH_TOKEN.findall(d)
    lines: list[list[tuple[float, float]]] = []
    current: list[tuple[float, float]] = []
    x = y = start_x = start_y = 0.0
    last_control = None  # for S/T: the previous curve's last control point
    previous = ""
    i = 0
    command = None
    while i < len(tokens):
        if tokens[i].isalpha():
            command = tokens[i]
            i += 1
            if command in "Zz":
                if current:
                    current.append((start_x, start_y))
                x, y = start_x, start_y
                previous, last_control = "Z", None
                continue
        if command is None:
            break
        n = _PATH_ARGS[command.upper()]
        if i + n > len(tokens) or any(t.isalpha() for t in tokens[i : i + n]):
            break
        args = [float(t) for t in tokens[i : i + n]]
        i += n
        rel = command.islower()
        kind = command.upper()
        ox, oy = (x, y) if rel else (0.0, 0.0)

        def pt(k):
            return (args[k] + ox, args[k + 1] + oy)

        if kind == "M":
            if current:
                lines.append(current)
            x, y = pt(0)
            start_x, start_y = x, y
            current = [(x, y)]
            command = "l" if rel else "L"  # further pairs after a move are lines
            previous, last_control = "M", None
            continue
        if not current:
            current = [(x, y)]
        if kind == "L":
            x, y = pt(0)
            current.append((x, y))
            last_control = None
        elif kind == "H":
            x = args[0] + ox
            current.append((x, y))
            last_control = None
        elif kind == "V":
            y = args[0] + oy
            current.append((x, y))
            last_control = None
        elif kind == "C":
            c1, c2, end = pt(0), pt(2), pt(4)
            current += _cubic_points((x, y), c1, c2, end)
            last_control, (x, y) = c2, end
        elif kind == "S":
            c1 = (2 * x - last_control[0], 2 * y - last_control[1]) if previous in "CS" and last_control else (x, y)
            c2, end = pt(0), pt(2)
            current += _cubic_points((x, y), c1, c2, end)
            last_control, (x, y) = c2, end
        elif kind == "Q":
            c, end = pt(0), pt(2)
            current += _quadratic_points((x, y), c, end)
            last_control, (x, y) = c, end
        elif kind == "T":
            c = (2 * x - last_control[0], 2 * y - last_control[1]) if previous in "QT" and last_control else (x, y)
            end = pt(0)
            current += _quadratic_points((x, y), c, end)
            last_control, (x, y) = c, end
        elif kind == "A":
            rx, ry, rotation, large, sweep = args[:5]
            end = (args[5] + ox, args[6] + oy)
            current += _arc_points(x, y, rx, ry, rotation, large != 0, sweep != 0, *end)
            (x, y), last_control = end, None
        previous = kind
    if current:
        lines.append(current)
    return lines


def _path_bounds(d: str):
    """Bounding box of SVG path data (see _path_polylines)."""
    points = [p for line in _path_polylines(d) for p in line]
    if not points:
        return []
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return [(min(xs), min(ys), max(xs), max(ys))]


def _point_in_polygon(point, polygon) -> bool:
    x, y = point
    inside = False
    for (x0, y0), (x1, y1) in zip(polygon, polygon[1:] + polygon[:1]):
        if (y0 > y) != (y1 > y) and x < (x1 - x0) * (y - y0) / (y1 - y0) + x0:
            inside = not inside
    return inside


def _polygon_overlaps_rect(polygon, rect) -> bool:
    x0, y0, x1, y1 = rect
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    if any(_point_in_polygon(c, polygon) for c in corners):
        return True
    if any(x0 <= px <= x1 and y0 <= py <= y1 for px, py in polygon):
        return True
    return any(_segment_hits_rect(p, q, rect) for p, q in zip(polygon, polygon[1:] + polygon[:1]))


def _arc_points(x1, y1, rx, ry, rotation, large, sweep, x2, y2, steps: int = 48):
    """Points along an SVG elliptical arc (SVG 1.1, appendix F.6.5)."""
    if rx == 0 or ry == 0 or (x1, y1) == (x2, y2):
        return [(x2, y2)]
    rx, ry = abs(rx), abs(ry)
    phi = math.radians(rotation)
    cos_p, sin_p = math.cos(phi), math.sin(phi)
    dx, dy = (x1 - x2) / 2, (y1 - y2) / 2
    x1p = cos_p * dx + sin_p * dy
    y1p = -sin_p * dx + cos_p * dy
    scale = (x1p / rx) ** 2 + (y1p / ry) ** 2
    if scale > 1:  # radii too small for the two ends: grown just enough, as SVG does
        rx, ry = rx * math.sqrt(scale), ry * math.sqrt(scale)
    num = rx * rx * ry * ry - rx * rx * y1p * y1p - ry * ry * x1p * x1p
    den = rx * rx * y1p * y1p + ry * ry * x1p * x1p
    factor = math.sqrt(max(0.0, num / den)) if den else 0.0
    if large == sweep:
        factor = -factor
    cxp, cyp = factor * rx * y1p / ry, -factor * ry * x1p / rx
    cx = cos_p * cxp - sin_p * cyp + (x1 + x2) / 2
    cy = sin_p * cxp + cos_p * cyp + (y1 + y2) / 2

    def angle(ux, uy, vx, vy):
        return math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)

    start = angle(1, 0, (x1p - cxp) / rx, (y1p - cyp) / ry)
    sweep_angle = angle((x1p - cxp) / rx, (y1p - cyp) / ry, (-x1p - cxp) / rx, (-y1p - cyp) / ry)
    if not sweep and sweep_angle > 0:
        sweep_angle -= 2 * math.pi
    elif sweep and sweep_angle < 0:
        sweep_angle += 2 * math.pi
    points = []
    for k in range(1, steps + 1):
        t = start + sweep_angle * k / steps
        ex, ey = rx * math.cos(t), ry * math.sin(t)
        points.append((cos_p * ex - sin_p * ey + cx, sin_p * ex + cos_p * ey + cy))
    return points


def _marker_id(color: str) -> str:
    return "arrow-" + re.sub(r"[^0-9A-Za-z]", "", color)


def _marker_defs(color: str) -> str:
    mid = _marker_id(color)
    return (
        f'<marker id="{mid}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto">'
        f'<path d="M 0 0 L 10 5 L 0 10 z" fill="{color}"/></marker>'
        f'<marker id="{mid}-start" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="8" markerHeight="8" orient="auto">'
        f'<path d="M 10 0 L 0 5 L 10 10 z" fill="{color}"/></marker>'
    )


def _text_svg(text: str, x: float, y: float, size: float, color: str, anchor: str, bold: bool = False) -> str:
    """Text centred on y, one <tspan> per line. Baselines are computed here rather than
    left to dominant-baseline, which tools other than browsers often ignore."""
    lines = text.split("\n")
    step = size * LINE_HEIGHT
    first = y - (len(lines) - 1) * step / 2 + size * 0.35
    weight = ' font-weight="bold"' if bold else ""
    spans = "".join(
        f'<tspan x="{x:.1f}" y="{first + i * step:.1f}">{escape(line)}</tspan>' for i, line in enumerate(lines)
    )
    return f'<text font-size="{size:g}" fill="{color}" text-anchor="{anchor}"{weight}>{spans}</text>'


def _box_svg(b: Box, palette: dict, base_size: float) -> str:
    fill, stroke, text_color = palette.get(b.style, palette["default"])
    fill = _color(b.item.get("fill", fill))
    stroke = _color(b.item.get("stroke", stroke))
    text_color = _color(b.item.get("color", text_color))
    width = _number(b.item.get("width"), 1.4)
    dash = ' stroke-dasharray="6 4"' if b.item.get("dashed") else ""
    common = f'fill="{fill}" stroke="{stroke}" stroke-width="{width}"{dash}'
    x, y, w, h = b.x, b.y, b.w, b.h
    if b.kind in ("rect", "round"):
        rx = 10 if b.kind == "round" else 2
        shape = f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{rx}" {common}/>'
    elif b.kind == "ellipse":
        shape = f'<ellipse cx="{b.cx:.1f}" cy="{b.cy:.1f}" rx="{w / 2:.1f}" ry="{h / 2:.1f}" {common}/>'
    elif b.kind == "diamond":
        pts = f"{b.cx:.1f},{y:.1f} {x + w:.1f},{b.cy:.1f} {b.cx:.1f},{y + h:.1f} {x:.1f},{b.cy:.1f}"
        shape = f'<polygon points="{pts}" {common}/>'
    elif b.kind == "cylinder":
        ry = min(10.0, h / 6)
        shape = (
            f'<path d="M {x:.1f} {y + ry:.1f} A {w / 2:.1f} {ry:.1f} 0 0 1 {x + w:.1f} {y + ry:.1f} '
            f'L {x + w:.1f} {y + h - ry:.1f} A {w / 2:.1f} {ry:.1f} 0 0 1 {x:.1f} {y + h - ry:.1f} Z" {common}/>'
            f'<path d="M {x:.1f} {y + ry:.1f} A {w / 2:.1f} {ry:.1f} 0 0 0 {x + w:.1f} {y + ry:.1f}" '
            f'fill="none" stroke="{stroke}" stroke-width="{width}"/>'
        )
    else:  # note: a sheet with a folded corner
        fold = min(14.0, w / 5, h / 3)
        pts = f"{x:.1f},{y:.1f} {x + w - fold:.1f},{y:.1f} {x + w:.1f},{y + fold:.1f} {x + w:.1f},{y + h:.1f} {x:.1f},{y + h:.1f}"
        shape = (
            f'<polygon points="{pts}" {common}/>'
            f'<path d="M {x + w - fold:.1f} {y:.1f} L {x + w - fold:.1f} {y + fold:.1f} L {x + w:.1f} {y + fold:.1f}" '
            f'fill="none" stroke="{stroke}" stroke-width="{width}"/>'
        )
    size = _number(b.item.get("font_size"), base_size)
    cy = b.cy + (5 if b.kind == "cylinder" else 0)
    label = _text_svg(b.text, b.cx, cy, size, text_color, "middle", bold=bool(b.item.get("bold"))) if b.text else ""
    title = f"<title>{escape(b.id)}</title>" if b.id else ""
    return f"<g>{title}{shape}{label}</g>"


# ---------------------------------------------------------------- draw.io


def _box_index(boxes: dict[int, Box], box: Box | None) -> int | None:
    if box is None:
        return None
    return next(i for i, b in boxes.items() if b is box)


_DRAWIO_SHAPES = {
    "rect": "rounded=0;",
    "round": "rounded=1;arcSize=18;",
    "ellipse": "ellipse;",
    "diamond": "rhombus;",
    "cylinder": "shape=cylinder3;boundedLbl=1;backgroundOutline=1;size=10;",
    "note": "shape=note;size=14;backgroundOutline=1;",
}


def _drawio_compress(xml: str) -> str:
    """draw.io's encoding for inline stencils: URI-encode, raw deflate, base64 (Graph.compress)."""
    from urllib.parse import quote

    deflater = zlib.compressobj(9, zlib.DEFLATED, -15)
    data = deflater.compress(quote(xml, safe="-_.!~*'()").encode("ascii")) + deflater.flush()
    return base64.b64encode(data).decode("ascii")


def _drawio_value(text: str) -> str:
    """Label text for html=1 cells: escaped as HTML (so it is shown, never run), then as an XML attribute."""
    return escape(escape(text).replace("\n", "<br>"), quote=True)


class _DrawioCells:
    """draw.io (mxGraph) cells for the same layout as the SVG.

    Boxes become vertices and lines become edges joined to them by id, so moving
    a box in draw.io drags its lines along. Bends and the points where lines meet
    boxes are passed on as computed, so the file opens looking like the SVG.
    """

    def __init__(self, fonts: tuple[str, ...]):
        from .environment import first_installed_font

        font = first_installed_font(fonts) or (fonts[0] if fonts else "Helvetica")
        # The name goes into a style string ("key=value;...") inside an XML
        # attribute: characters that end a value or the attribute are dropped,
        # and the rest is escaped, whatever checks happened before.
        self.font = escape(re.sub(r'[;="<>&]', "", font), quote=True) or "Helvetica"
        self.cells: list[str] = []
        self.count = 0

    def _id(self) -> str:
        self.count += 1
        return f"c{self.count}"

    def _font(self, size: float, color: str, bold: bool) -> str:
        return f"fontFamily={self.font};fontSize={size:g};fontColor={color};" + ("fontStyle=1;" if bold else "")

    @staticmethod
    def _geometry(x: float, y: float, w: float, h: float) -> str:
        return f'<mxGeometry x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" as="geometry"/>'

    def frame(self, label: str, rect, fill: str, stroke: str, size: float, dashed: bool) -> None:
        x0, y0, x1, y1 = rect
        style = (
            f"rounded=1;arcSize=2;whiteSpace=wrap;html=1;fillColor={fill};strokeColor={stroke};"
            f"verticalAlign=top;align=left;spacingLeft=10;spacingTop=4;{'dashed=1;' if dashed else ''}"
            + self._font(size, stroke, True)
        )
        self.cells.append(
            f'<mxCell id="{self._id()}" value="{_drawio_value(label)}" style="{style}" vertex="1" parent="1">'
            f"{self._geometry(x0, y0, x1 - x0, y1 - y0)}</mxCell>"
        )

    def box(self, index: int, b: Box, palette: dict, base_size: float) -> None:
        fill, stroke, text_color = palette.get(b.style, palette["default"])
        fill = _color(b.item.get("fill", fill))
        stroke = _color(b.item.get("stroke", stroke))
        text_color = _color(b.item.get("color", text_color))
        size = _number(b.item.get("font_size"), base_size)
        width = _number(b.item.get("width"), 1.4)
        style = (
            _DRAWIO_SHAPES[b.kind]
            + f"whiteSpace=wrap;html=1;fillColor={fill};strokeColor={stroke};strokeWidth={width:g};"
            + ("dashed=1;" if b.item.get("dashed") else "")
            + self._font(size, text_color, bool(b.item.get("bold")))
        )
        self.cells.append(
            f'<mxCell id="box{index}" value="{_drawio_value(b.text)}" style="{style}" vertex="1" parent="1">'
            f"{self._geometry(b.x, b.y, b.w, b.h)}</mxCell>"
        )

    def edge(self, points, start_index, start_box, end_index, end_box, label, color, width, dashed, head, bent, label_size) -> None:
        start, end = points[0], points[-1]
        style = (
            f"html=1;rounded=0;strokeColor={color};strokeWidth={width:g};"
            + ("dashed=1;" if dashed else "")
            + f"endArrow={'block' if head in ('end', 'both') else 'none'};endFill=1;"
            + f"startArrow={'block' if head in ('start', 'both') else 'none'};startFill=1;"
            + ("edgeStyle=orthogonalEdgeStyle;" if bent else "")
            + "labelBackgroundColor=#FFFFFF;"
            + self._font(label_size, color, False)
        )
        if start_box is not None:
            style += f"exitX={(start[0] - start_box.x) / start_box.w:.4f};exitY={(start[1] - start_box.y) / start_box.h:.4f};exitDx=0;exitDy=0;"
        if end_box is not None:
            style += f"entryX={(end[0] - end_box.x) / end_box.w:.4f};entryY={(end[1] - end_box.y) / end_box.h:.4f};entryDx=0;entryDy=0;"
        ends = ""
        if start_index is not None:
            ends += f' source="box{start_index}"'
        if end_index is not None:
            ends += f' target="box{end_index}"'
        geometry = '<mxGeometry relative="1" as="geometry">'
        if start_box is None:
            geometry += f'<mxPoint x="{start[0]:.1f}" y="{start[1]:.1f}" as="sourcePoint"/>'
        if end_box is None:
            geometry += f'<mxPoint x="{end[0]:.1f}" y="{end[1]:.1f}" as="targetPoint"/>'
        bends = points[1:-1]
        if bends:
            geometry += '<Array as="points">' + "".join(f'<mxPoint x="{x:.1f}" y="{y:.1f}"/>' for x, y in bends) + "</Array>"
        geometry += "</mxGeometry>"
        self.cells.append(
            f'<mxCell id="{self._id()}" value="{_drawio_value(label)}" style="{style}" edge="1" parent="1"{ends}>{geometry}</mxCell>'
        )

    def freehand(self, item: dict, color: str, fill: str, width: float) -> None:
        """A freehand line as a draw.io stencil: a shape of our own, drawn exactly like the SVG.

        A draw.io edge cannot be closed or filled, and its curved style draws a
        different curve, so a closed shape came out open and unfilled. A stencil
        keeps the curve, the fill and the closing, and can still be moved and resized.
        """
        closed = bool(item.get("closed")) and "d" not in item
        if "d" not in item and item.get("smooth"):
            pts = [(float(p[0]), float(p[1])) for p in item["points"]]
            segments = _smooth_segments(pts, closed)
            subpaths = [("curve", segments)]
            every = [p for seg in segments for p in seg]
        else:
            subpaths = [("line", line) for line in _freehand_polylines(item) if len(line) >= 2]
            every = [p for _, line in subpaths for p in line]
        if not every:
            return
        x0, y0 = min(p[0] for p in every), min(p[1] for p in every)
        w = max(max(p[0] for p in every) - x0, 1.0)
        h = max(max(p[1] for p in every) - y0, 1.0)

        def at(p) -> str:
            return f'x="{p[0] - x0:.2f}" y="{p[1] - y0:.2f}"'

        body = []
        for kind, data in subpaths:
            if kind == "curve":
                body.append(f"<move {at(data[0][0])}/>")
                for _, c1, c2, end in data:
                    body.append(
                        f'<curve x1="{c1[0] - x0:.2f}" y1="{c1[1] - y0:.2f}" x2="{c2[0] - x0:.2f}" y2="{c2[1] - y0:.2f}" '
                        f'x3="{end[0] - x0:.2f}" y3="{end[1] - y0:.2f}"/>'
                    )
            else:
                body.append(f"<move {at(data[0])}/>" + "".join(f"<line {at(p)}/>" for p in data[1:]))
        if closed:
            body.append("<close/>")
        paint = "<fillstroke/>" if fill != "none" else "<stroke/>"
        stencil = (
            f'<shape name="freehand" w="{w:.2f}" h="{h:.2f}" aspect="variable" strokewidth="inherit">'
            f"<connections/><background><path>{''.join(body)}</path></background><foreground>{paint}</foreground></shape>"
        )
        style = (
            f"shape=stencil({_drawio_compress(stencil)});html=1;fillColor={fill};strokeColor={color};strokeWidth={width:g};"
            + ("dashed=1;" if item.get("dashed") else "")
        )
        self.cells.append(
            f'<mxCell id="{self._id()}" value="" style="{style}" vertex="1" parent="1">{self._geometry(x0, y0, w, h)}</mxCell>'
        )

    def text(self, content, rect, anchor, size, color, bold) -> None:
        x0, y0, x1, y1 = rect
        align = {"start": "left", "middle": "center", "end": "right"}[anchor]
        style = (
            f"text;html=1;whiteSpace=nowrap;align={align};verticalAlign=middle;spacing=0;"
            + self._font(size, color, bold)
        )
        # A little wider than the estimate, so draw.io does not wrap the line.
        self.cells.append(
            f'<mxCell id="{self._id()}" value="{_drawio_value(content)}" style="{style}" vertex="1" parent="1">'
            f"{self._geometry(x0 - 4, y0, x1 - x0 + 8, y1 - y0)}</mxCell>"
        )

    def document(self, vx: float, vy: float, vw: float, vh: float, background: str) -> str:
        bg = "" if background == "none" else f' background="{background}"'
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<mxfile host="drawsmith" type="device">'
            '<diagram id="figure" name="図">'
            f'<mxGraphModel dx="{vw:.0f}" dy="{vh:.0f}" grid="1" gridSize="10" guides="1" tooltips="1" connect="1" '
            f'arrows="1" fold="1" page="0" pageScale="1" pageWidth="{vw:.0f}" pageHeight="{vh:.0f}"{bg} math="0" shadow="0">'
            '<root><mxCell id="0"/><mxCell id="1" parent="0"/>'
            + "".join(self.cells)
            + "</root></mxGraphModel></diagram></mxfile>\n"
        )

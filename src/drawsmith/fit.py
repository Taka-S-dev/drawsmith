"""How large the text of a drawing comes out where it is pasted.

A figure for a slide or a report is scaled to the space it goes into. A wide
tree that is fine on screen can end up with 6 pt text once fitted to a page,
and nothing in the drawing itself says so. This reads the SVG (its size, and
the size every piece of text is drawn at), scales it to fill the destination's
area as far as it can, and gives the size the body text comes out at.

Three answers, never a guess passed off as a pass: "pass", "fail", or
"unknown" when some text's size could not be worked out (a stylesheet rule this
does not understand, a size in em) or the SVG does not say how large it is.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

_CM = 96 / 2.54  # CSS pixels per centimetre
_PT = 96 / 72  # CSS pixels per point


@dataclass(frozen=True)
class Destination:
    name: str
    label: str
    width_cm: float
    height_cm: float
    min_pt: float


# The space a figure gets, and the smallest body text that still reads there.
# slide: a 16:9 slide (33.9 x 19.1 cm) less its margins and title.
# page: the body of an A4 portrait page in a word processor (Word's default
# margins leave about 15 cm; part of the height is kept for the text around it).
DESTINATIONS = {
    "slide": Destination("slide", "スライド", 30.0, 14.0, 12.0),
    "page": Destination("page", "A4 縦の本文", 15.0, 20.0, 8.0),
}

# What a figure is for. present: shown to a room (the sizes above). read: read
# on a screen, zoomed in as needed, so a whole process may sit on one slide in
# smaller text (an explainer a person or an agent reads at their own pace).
MODES = ("present", "read")
READ_MIN_PT = {"slide": 10.0, "page": 7.0}


# Body text on a slide shown to a room: what --min-pt 18 asks for.
PRESENT_PT = 18.0


def floor_pt(destination: str, mode: str = "present") -> float:
    """The smallest body text that passes at a destination, for a mode."""
    return READ_MIN_PT[destination] if mode == "read" else DESTINATIONS[destination].min_pt

def shown_pt(pt: float) -> float:
    """A text size as the messages show it (one decimal). The verdict compares this,
    so a size shown as 18.0 pt never fails an 18 pt floor."""
    return round(pt, 1)


_SVG_TAG = re.compile(rb"<svg\b[^>]*>", re.S)
_ATTR = r'\b{}\s*=\s*"([^"]*)"'
_LENGTH = re.compile(r"^\s*([\d.]+)\s*(px|pt|cm|mm|in|%)?\s*$")
_UNITS = {None: 1.0, "px": 1.0, "pt": _PT, "cm": _CM, "mm": _CM / 10, "in": 96.0}
_SIZE_VALUE = re.compile(r"^\s*([\d.]+)\s*(px|pt)?\s*$")
_STYLE_SIZE = re.compile(r"font-size\s*:\s*([^;]+)")
# The font shorthand ("font: 12px 'Yu Gothic'", as matplotlib before 3.7 writes):
# the size is the length before the family.
_FONT_SHORTHAND = re.compile(r"(?<![-\w])font\s*:\s*([^;]*?)(\d+(?:\.\d+)?(?:px|pt)?)(?:\s*/\s*[\d.]+\w*)?\s+[^;]*")
_TRANSFORM = re.compile(r"(matrix|scale|translate|rotate|skewX|skewY)\s*\(([^)]*)\)")
_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")


@dataclass(frozen=True)
class Fit:
    destination: Destination
    body_pt: float | None
    limited_by: str | None  # "width" or "height"
    reason: str = ""  # why it is unknown

    @property
    def status(self) -> str:
        if self.body_pt is None:
            return "unknown"
        return "pass" if shown_pt(self.body_pt) >= self.destination.min_pt else "fail"

    @property
    def ok(self) -> bool:
        return self.status == "pass"

    def to_dict(self) -> dict:
        return {
            "destination": self.destination.name,
            "body_pt": None if self.body_pt is None else shown_pt(self.body_pt),
            "min_pt": self.destination.min_pt,
            "status": self.status,
            "ok": self.ok,
        }

    def message(self, advice: str | None = None) -> str:
        d = self.destination
        if self.body_pt is None:
            return f"{d.label}に収めたときの文字の大きさを測れなかった（{self.reason}）。PNG を見て確かめる"
        size = f"{d.label}（幅 {d.width_cm:g} cm・高さ {d.height_cm:g} cm）に収めると、本文の文字が {self.body_pt:.1f} pt になる"
        if self.ok:
            return size
        shape = "横に広すぎる" if self.limited_by == "width" else "縦に長すぎる"
        if advice is None:
            if self.limited_by == "width":
                advice = "図を分けるか、縦に並べる（Mermaid・Graphviz は TD、matplotlib は figsize を縦長に）か、文字を大きくする"
            else:
                advice = "図を分けるか、横に並べる（Mermaid・Graphviz は LR、matplotlib は figsize を横長に）か、文字を大きくする"
        return f"{size}。{d.min_pt:g} pt より小さく読みにくい（図が{shape}）。{advice}"


def measure(svg: bytes, destination: Destination) -> Fit:
    """The body text size of the drawing fitted to the destination."""
    size = _physical_size(svg)
    if size is None:
        return Fit(destination, None, None, "SVG に大きさが書かれていない")
    sizes, reason = _drawn_text_sizes(svg)
    if reason:
        return Fit(destination, None, None, reason)
    if not sizes:
        return Fit(destination, None, None, "文字がない")
    most = max(sizes.values())
    body = min(s for s, c in sizes.items() if c == most)
    width_px, height_px, unit_px = size
    across = destination.width_cm * _CM / width_px
    down = destination.height_cm * _CM / height_px
    scale = min(across, down)
    if _placed(svg):
        scale = min(scale, 1.0)  # a size in centimetres is where it goes: shrunk if too large, never enlarged
    return Fit(destination, body * unit_px * scale / _PT, "width" if across <= down else "height")


def _placed(svg: bytes) -> bool:
    """Whether the drawing says its size in centimetres or millimetres (a figure
    laid out for a given area), not in pixels."""
    tag = _SVG_TAG.search(svg)
    if not tag:
        return False
    text = tag.group(0).decode("utf-8", "replace")
    return all(re.search(r"\d\s*(cm|mm)\s*$", _attr(text, k) or "") for k in ("width", "height"))


def _physical_size(svg: bytes) -> tuple[float, float, float] | None:
    """(width px, height px, px per user unit) of the drawing as Office places it."""
    tag = _SVG_TAG.search(svg)
    if not tag:
        return None
    text = tag.group(0).decode("utf-8", "replace")
    box = _attr(text, "viewBox")
    view = None
    if box:
        parts = box.replace(",", " ").split()
        if len(parts) == 4:
            try:
                view = (float(parts[2]), float(parts[3]))
            except ValueError:
                view = None
    width = _length(_attr(text, "width"))
    height = _length(_attr(text, "height"))
    if view and view[0] > 0 and view[1] > 0:
        # A width in % (Mermaid's width="100%") means the drawing has no size of
        # its own: Office then takes the viewBox in pixels.
        if width is None:
            width = view[0] * (height / view[1]) if height else view[0]
        if height is None:
            height = view[1] * width / view[0]
        # Scaled to the box by the smaller of the two ratios (preserveAspectRatio meet).
        return width, height, min(width / view[0], height / view[1])
    if width and height:
        return width, height, 1.0
    return None


def _attr(tag: str, name: str) -> str | None:
    match = re.search(_ATTR.format(name), tag)
    return match.group(1) if match else None


def _length(value: str | None) -> float | None:
    if not value:
        return None
    match = _LENGTH.match(value)
    if not match or match.group(2) == "%":
        return None
    number = float(match.group(1))
    return number * _UNITS[match.group(2)] if number > 0 else None


# ---------------------------------------------------------------- text sizes


def _drawn_text_sizes(svg: bytes) -> tuple[Counter, str]:
    """Each run of text (a <text> or <tspan> holding characters) at the size it
    is drawn, in user units of the root: its own size (attribute, style, or the
    stylesheet rules that select it), else its parent's, times the scale of
    every transform above it. Returns (sizes, why unknown or "")."""
    import xml.etree.ElementTree as ET

    if b"<!ENTITY" in svg:
        return Counter(), "実体の宣言がある"
    try:
        root = ET.fromstring(svg)
    except ET.ParseError:
        return Counter(), "XML として読めない"
    rules = _stylesheet_rules(root)
    sizes: Counter = Counter()
    unknown: list[str] = []

    def walk(element, ancestors: list, scale: float, size: float | None, size_known: bool) -> None:
        own, own_known = _own_size(element, ancestors, rules)
        if own_known is False:
            size, size_known = None, False
        elif own is not None:
            size, size_known = own, True
        scale *= _transform_scale(element.get("transform"))
        tag = _tag(element)
        if tag in ("text", "tspan") and (element.text or "").strip():
            if size is None:
                unknown.append((element.text or "").strip()[:20])
            else:
                sizes[round(size * scale, 2)] += 1
        for child in element:
            walk(child, ancestors + [element], scale, size, size_known)
            if tag in ("text", "tspan") and (child.tail or "").strip():
                if size is None:
                    unknown.append(child.tail.strip()[:20])
                else:
                    sizes[round(size * scale, 2)] += 1

    walk(root, [], 1.0, None, True)
    if unknown:
        return sizes, f"大きさのわからない文字がある（「{unknown[0]}」など {len(unknown)} か所）"
    return sizes, ""


def _tag(element) -> str:
    return element.tag.rsplit("}", 1)[-1] if isinstance(element.tag, str) else ""


def _own_size(element, ancestors: list, rules: list) -> tuple[float | None, bool | None]:
    """(size in user units or None, False when a size is given but cannot be read).

    Precedence as in CSS for what an SVG from these engines uses: the style
    attribute, then stylesheet rules (the later of equal ones), then the
    presentation attribute."""
    style = element.get("style")
    if style:
        match = _STYLE_SIZE.search(style)
        if match:
            return _size_value(match.group(1))
        match = _FONT_SHORTHAND.search(style)
        if match:
            return _size_value(match.group(2))
    chosen = None
    for selector, value in rules:
        if _selects(selector, element, ancestors):
            chosen = value
    if chosen is not None:
        return _size_value(chosen)
    attribute = element.get("font-size")
    if attribute:
        return _size_value(attribute)
    return None, None


def _size_value(value: str) -> tuple[float | None, bool]:
    value = value.replace("!important", "").strip()
    match = _SIZE_VALUE.match(value)
    if not match:
        return None, False  # em, %, keywords: not worked out here
    number = float(match.group(1)) * (_PT if match.group(2) == "pt" else 1)
    return (number, True) if number > 0 else (None, False)


def _stylesheet_rules(root) -> list[tuple[list, str]]:
    """(selector as a list of compound parts, font-size value) for every rule that sets one."""
    text = "".join((element.text or "") for element in root.iter() if _tag(element) == "style")
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    rules = []
    for selectors, body in _RULE.findall(text):
        match = _STYLE_SIZE.search(body)
        if not match:
            continue
        for selector in selectors.split(","):
            parts = selector.strip().split()
            if parts and all(re.fullmatch(r"[\w#.\-]+", p) for p in parts):
                rules.append((parts, match.group(1)))
            elif parts:
                # A rule this does not understand (">", ":hover", attributes) may
                # still select some text; it is kept so that text counts as unknown.
                rules.append(([None], match.group(1)))
    return rules


def _selects(selector: list, element, ancestors: list) -> bool:
    """Whether a descendant selector (compound parts of tag, #id, .class) selects the element."""
    if selector == [None]:
        return False
    *before, last = selector
    if not _compound(last, element):
        return False
    remaining = list(reversed(ancestors))
    for part in reversed(before):
        while remaining and not _compound(part, remaining[0]):
            remaining.pop(0)
        if not remaining:
            return False
        remaining.pop(0)
    return True


def _compound(part: str, element) -> bool:
    pieces = re.findall(r"[#.]?[\w\-]+", part)
    classes = (element.get("class") or "").split()
    for piece in pieces:
        if piece.startswith("#"):
            if element.get("id") != piece[1:]:
                return False
        elif piece.startswith("."):
            if piece[1:] not in classes:
                return False
        elif piece != "*" and _tag(element) != piece:
            return False
    return True


def _transform_scale(transform: str | None) -> float:
    """How much a transform shrinks text: the smaller of its two axis scales."""
    if not transform:
        return 1.0
    factor = 1.0
    for name, args in _TRANSFORM.findall(transform):
        numbers = [float(n) for n in re.findall(r"-?(?:\d+\.?\d*|\.\d+)(?:e-?\d+)?", args)]
        if name == "scale" and numbers:
            sx = abs(numbers[0])
            sy = abs(numbers[1]) if len(numbers) > 1 else sx
            factor *= min(sx, sy)
        elif name == "matrix" and len(numbers) == 6:
            a, b, c, d = numbers[:4]
            factor *= min((a * a + b * b) ** 0.5, (c * c + d * d) ** 0.5)
    return factor


# ---------------------------------------------------------------- .pptx


_PPTX_SIZE = re.compile(rb"<a:(?:rPr|defRPr)\b[^>]*\bsz=\"(\d+)\"")


@dataclass(frozen=True)
class DeckFit:
    """The body text size in a .pptx this tool wrote, read from the file itself:
    the slide is the destination, so no scaling is assumed."""

    destination: Destination
    body_pt: float | None
    reason: str = ""

    @property
    def status(self) -> str:
        if self.body_pt is None:
            return "unknown"
        return "pass" if shown_pt(self.body_pt) >= self.destination.min_pt else "fail"

    @property
    def ok(self) -> bool:
        return self.status == "pass"

    def to_dict(self) -> dict:
        return {
            "destination": self.destination.name,
            "body_pt": None if self.body_pt is None else shown_pt(self.body_pt),
            "min_pt": self.destination.min_pt,
            "status": self.status,
            "ok": self.ok,
        }

    def message(self, advice: str | None = None) -> str:
        if self.body_pt is None:
            return f"PowerPoint のスライドの文字の大きさを測れなかった（{self.reason}）"
        size = f"PowerPoint のスライドでは、本文の文字が {self.body_pt:.1f} pt"
        if self.ok:
            return size
        return f"{size}。{self.destination.min_pt:g} pt より小さく読みにくい。{advice or '文字を大きくする（図形とグラフは font_size）か、図を分ける'}"


def measure_pptx(path, destination: Destination) -> DeckFit:
    """The most common text size on the slides and charts of a .pptx."""
    import zipfile

    sizes: Counter = Counter()
    try:
        with zipfile.ZipFile(path) as z:
            for name in z.namelist():
                if re.match(r"ppt/(slides/slide|charts/chart)\d+\.xml$", name):
                    for match in _PPTX_SIZE.finditer(z.read(name)):
                        sizes[int(match.group(1)) / 100] += 1
    except (OSError, zipfile.BadZipFile) as e:
        return DeckFit(destination, None, f"開けない: {e}")
    if not sizes:
        return DeckFit(destination, None, "文字の大きさが書かれていない")
    most = max(sizes.values())
    return DeckFit(destination, min(size for size, count in sizes.items() if count == most))


def recorded(found) -> dict:
    """What a measurement keeps in the record: the facts, not the verdict (the
    verdict depends on the smallest size asked for, which may differ next time)."""
    kind = "pptx" if isinstance(found, DeckFit) else "svg"
    return {
        "kind": kind,
        "body_pt": found.body_pt,
        "limited_by": getattr(found, "limited_by", None),
        "reason": found.reason,
    }


def judge(entry: dict, destination: str, min_pt: float | None, advice: str | None, mode: str = "present") -> dict:
    """A recorded measurement judged for a destination and smallest size
    (min_pt, else the floor of the destination for the mode)."""
    import dataclasses

    base = DESTINATIONS["slide"] if entry["kind"] == "pptx" else DESTINATIONS[destination]
    floor = min_pt if min_pt is not None else floor_pt(base.name, mode)
    target = dataclasses.replace(base, min_pt=floor)
    if entry["kind"] == "pptx":
        found = DeckFit(target, entry["body_pt"], entry.get("reason", ""))
    else:
        found = Fit(target, entry["body_pt"], entry.get("limited_by"), entry.get("reason", ""))
    message = found.message(advice if not found.ok else None)
    if found.ok and base.name == "slide" and min_pt is None and mode == "present" and found.body_pt is not None and shown_pt(found.body_pt) < PRESENT_PT:
        # Passing 12 pt is readable as a figure's labels, not from the back of a room.
        message += f"（投影して見せるスライドなら {PRESENT_PT:g} pt が目安：--min-pt {PRESENT_PT:g} で確かめる）"
    return {**found.to_dict(), "message": message}

"""Problems a reader sees in a figure an engine laid out (Mermaid, Graphviz), read
from the SVG it drew: a line that runs through text other than its own label, text
on text, and text cut off at the edge of the figure.

The engines lay out their own figures and report none of this; the shapes engine
checks its own drawing as it lays it out (shapes.py). Text boxes are estimated from
the font size and the measured width of each line, then trimmed a little, so a box
that only touches is not reported: what is reported is clearly there.
"""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET

_NS = "{http://www.w3.org/2000/svg}"
_TRANSFORM = re.compile(r"(matrix|scale|translate|rotate)\s*\(([^)]*)\)")
_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_PATH_TOKEN = re.compile(r"[MmLlHhVvCcSsQqTtAaZz]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_FONT_SIZE = re.compile(r"font-size\s*:\s*([\d.]+)\s*(px|pt)?")
TRIM = 0.2  # each side of a text box given up before boxes count as overlapping: what only touches is not reported

Matrix = tuple[float, float, float, float, float, float]
IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def problems(svg: bytes, engine: str, fonts: tuple[str, ...] = ()) -> list[tuple[str, str]]:
    """What is wrong with the drawing: (code, the words of the warning). Text is
    measured with the first of fonts that can be found (the font it is drawn in)."""
    from .shapes import _MEASURE, measurer_for

    token = _MEASURE.set(measurer_for(tuple(fonts)) if fonts else None)
    try:
        return _problems(svg, engine)
    finally:
        _MEASURE.reset(token)


def _problems(svg: bytes, engine: str) -> list[tuple[str, str]]:
    if b"<!ENTITY" in svg:
        return []  # an entity could expand without end: such a drawing is not read (the engines write none)
    try:
        root = ET.fromstring(svg)
    except ET.ParseError:
        return []
    default_size = _default_font_size(svg, engine)
    texts: list[dict] = []
    lines: list[dict] = []
    # Mermaid centres a flowchart box's text in its style sheet, not on the text.
    centred = bool(re.search(rb"\.node \.label text[^{]*\{[^}]*text-anchor\s*:\s*middle", svg))
    owners = {"centred": centred, "order": 0, "covers": []}
    _walk(root, IDENTITY, default_size, owners, texts, lines, engine)
    covers = owners["covers"]
    found: list[tuple[str, str]] = []

    for line in lines:
        ends = (line["points"][0], line["points"][-1])
        for text in texts:
            if text["owner"] is not None and text["owner"] == line["owner"]:
                continue  # a line's own label sits on it
            if text["owner"] is None and any(_distance(end, text["box"]) <= text["size"] * 1.5 for end in ends):
                continue  # the name of a box the line starts or ends at (another line's label is not)
            box = _trimmed(text["box"])
            if box is not None and any(c["order"] > line["order"] and _inside(box, c["box"]) for c in covers):
                continue  # a filled shape drawn later (a note, a box) hides the line under the text
            if box is not None and any(_segment_hits(p, q, box) for p, q in zip(line["points"], line["points"][1:])):
                found.append(("LINE_OVER_TEXT", f"線（{line['name']}）が文字「{text['text']}」の上を通っている"))
    for i, a in enumerate(texts):
        for b in texts[i + 1:]:
            if _overlap(_trimmed(a["box"]), _trimmed(b["box"])):
                found.append(("TEXT_OVERLAP", f"文字「{a['text']}」と「{b['text']}」が重なっている"))
    view = _view(root)
    if view is not None:
        vx, vy, vw, vh = view
        for text in texts:
            x0, y0, x1, y1 = text["ink"]
            if x0 < vx - 1 or y0 < vy - 1 or x1 > vx + vw + 1 or y1 > vy + vh + 1:
                found.append(("TEXT_CLIPPED", f"文字「{text['text']}」が図の外にはみ出して切れる"))
    seen: list[tuple[str, str]] = []
    for message in found:
        if message not in seen:
            seen.append(message)
    return seen


def describe(svg: bytes, engine: str) -> str:
    """The figure in words, for its alt text: its text in the order it is drawn,
    once each (as the shapes engine describes its own figures)."""
    if b"<!ENTITY" in svg:
        return "図"
    try:
        root = ET.fromstring(svg)
    except ET.ParseError:
        return "図"
    words: list[str] = []
    for node in root.iter():
        if node.tag.replace(_NS, "") == "text":
            word = " ".join("".join(node.itertext()).split())
            if word and word not in words:
                words.append(word)
    shown: list[str] = []
    for word in words:
        if len("、".join(shown + [word])) > 250:
            break
        shown.append(word)
    rest = len(words) - len(shown)
    if not shown:
        return "図"
    return "図：" + "、".join(shown) + (f"、ほか {rest} 個" if rest else "")


# ---------------------------------------------------------------- reading


def _default_font_size(svg: bytes, engine: str) -> float:
    """The size text has when nothing on it says otherwise: Mermaid writes it in its
    style sheet for the whole figure (#my-svg{...font-size:16px}); Graphviz on each text."""
    match = re.search(rb"#[\w-]+\s*\{[^}]*?font-size\s*:\s*([\d.]+)px", svg)
    return float(match.group(1)) if match else 16.0 if engine == "mermaid" else 14.0


def _walk(node, matrix: Matrix, size: float, owners: dict, texts: list, lines: list, engine: str, owner=None, edge_name=None,
          within: frozenset = frozenset()) -> None:
    tag = node.tag.replace(_NS, "")
    if tag in ("defs", "style", "title", "desc", "metadata", "marker", "clipPath", "mask", "pattern"):
        return
    matrix = _compose(matrix, _parse_transform(node.get("transform")))
    size = _size_of(node, size)
    classes = (node.get("class") or "").split()
    within = within | set(classes)
    owners["order"] = owners.get("order", 0) + 1
    if "covers" in owners and tag in ("rect", "path", "polygon", "ellipse", "circle") and _filled(node):
        corners = _outline(node, tag)
        if corners:
            placed = [_apply(matrix, p) for p in corners]
            xs, ys = [p[0] for p in placed], [p[1] for p in placed]
            owners["covers"].append({"box": (min(xs), min(ys), max(xs), max(ys)), "order": owners["order"]})
    if engine == "graphviz" and tag == "g" and "edge" in classes:
        title = node.find(f"{_NS}title")
        edge_name = title.text.replace("->", " → ").replace("--", " — ") if title is not None and title.text else "線"
        owner = node.get("id") or edge_name
    if engine == "mermaid" and tag == "g" and "label" in classes and node.get("data-id"):
        owner = node.get("data-id")  # an edge label: its edge's path has the id <figure>-<data-id>
    if engine == "plantuml" and tag == "g" and ("message" in classes or "link" in classes):
        # A message or a link holds its line and its own labels together.
        owner = node.get("id") or f"{tag}-{len(lines)}"
        edge_name = "やりとり" if "message" in classes else "線"

    if tag == "text":
        centred = owners.get("centred") and {"node", "label"} <= within
        text = _text_box(node, matrix, size, "middle" if centred else "start")
        if text is not None:
            text["owner"] = owner
            texts.append(text)
        return
    if tag == "path" and _is_line(node, classes, engine, owner):
        points = _path_points(node.get("d") or "")
        if len(points) >= 2:
            if engine == "mermaid":
                path_id = node.get("id") or ""
                own = path_id.split("-", 2)[-1] if path_id.count("-") >= 2 else path_id
                name = _mermaid_edge_name(own)
            else:
                own, name = owner, edge_name or "線"
            lines.append({"points": [_apply(matrix, p) for p in points], "owner": own, "name": name, "order": owners.get("order", 0)})
    if tag == "line" and engine == "mermaid" and ("actor-line" in classes or "actor-line" in (node.get("class") or "")):
        points = [(_float(node.get("x1")), _float(node.get("y1"))), (_float(node.get("x2")), _float(node.get("y2")))]
        lines.append({"points": [_apply(matrix, p) for p in points], "owner": None, "name": "生存線", "order": owners.get("order", 0)})
    if tag == "line" and engine == "plantuml" and ("participant-lifeline" in within or "message" in within):
        points = [(_float(node.get("x1")), _float(node.get("y1"))), (_float(node.get("x2")), _float(node.get("y2")))]
        lifeline = "participant-lifeline" in within
        lines.append({"points": [_apply(matrix, p) for p in points], "owner": None if lifeline else owner,
                      "name": "生存線" if lifeline else edge_name or "やりとり", "order": owners.get("order", 0)})
    for child in node:
        _walk(child, matrix, size, owners, texts, lines, engine, owner, edge_name, within)


def _filled(node) -> bool:
    """Whether the shape is painted over what is under it (not "none", not transparent)."""
    fill = node.get("fill") or _style(node, "fill")
    if fill is None or fill.strip().lower() in ("none", "transparent"):
        return False
    for name in ("fill-opacity", "opacity"):
        value = node.get(name) or _style(node, name)
        try:
            if value is not None and float(value) < 0.5:
                return False
        except ValueError:
            pass
    return True


def _outline(node, tag: str) -> list[tuple[float, float]]:
    """Points enough to bound the shape (its corners, or its path's points)."""
    if tag == "rect":
        x, y, w, h = (_float(node.get(k)) for k in ("x", "y", "width", "height"))
        return [(x, y), (x + w, y + h)] if w > 0 and h > 0 else []
    if tag in ("ellipse", "circle"):
        cx, cy = _float(node.get("cx")), _float(node.get("cy"))
        rx = _float(node.get("rx") or node.get("r"))
        ry = _float(node.get("ry") or node.get("r"))
        return [(cx - rx, cy - ry), (cx + rx, cy + ry)] if rx > 0 and ry > 0 else []
    if tag == "polygon":
        values = [float(v) for v in re.findall(r"-?[\d.]+(?:e-?\d+)?", node.get("points") or "")]
        return list(zip(values[0::2], values[1::2]))
    return _path_points(node.get("d") or "")


def _inside(inner, outer) -> bool:
    return outer[0] <= inner[0] and outer[1] <= inner[1] and inner[2] <= outer[2] and inner[3] <= outer[3]


def _is_line(node, classes: list[str], engine: str, owner) -> bool:
    """A connecting line, not the outline of a box."""
    if engine == "mermaid":
        return "flowchart-link" in classes or "transition" in classes
    return owner is not None and (node.get("fill") in (None, "none"))


def _mermaid_edge_name(own: str) -> str:
    """L_A_B_0 → A → B (Mermaid's id of the line from node A to node B)."""
    parts = own.split("_")
    if len(parts) >= 4 and parts[0] == "L":
        return f"{'_'.join(parts[1:-2]) or parts[1]} → {parts[-2]}"
    return own or "線"


def _size_of(node, inherited: float) -> float:
    if node.get("font-size"):
        value = _NUMBER.match(node.get("font-size").strip())
        if value:
            return float(value.group(0))
    match = _FONT_SIZE.search(node.get("style") or "")
    if match:
        return float(match.group(1)) * (4 / 3 if match.group(2) == "pt" else 1)
    return inherited


def _text_box(node, matrix: Matrix, size: float, anchor_default: str = "start") -> dict | None:
    """The text's lines and the box they take (in the figure's units): "box" from the
    top of a capital to the descent, "ink" to the top of a kanji (taller), for clipping."""
    from .shapes import text_width

    x, y = _length(node.get("x"), size), _length(node.get("y"), size)
    anchor = node.get("text-anchor") or _style(node, "text-anchor") or anchor_default
    lines: list[str] = []
    baselines: list[float] = []
    current, baseline = (node.text or "").strip(), y
    for child in node:
        if child.tag.replace(_NS, "") != "tspan":
            continue
        piece = "".join(child.itertext()).strip()
        if child.get("y") is not None or child.get("dy") not in (None, "0", "0em"):
            # A line of its own: y sets where it is (Mermaid: in em), dy moves it on.
            row = _length(child.get("y"), size) if child.get("y") is not None else baseline
            row += _length(child.get("dy"), size)
            if current:
                lines.append(current)
                baselines.append(baseline)
            current, baseline = piece, row
        else:
            current = (current + " " + piece).strip() if current and piece else current or piece
    if current:
        lines.append(current)
        baselines.append(baseline)
    if not lines:
        return None
    width = max(text_width(line, size) for line in lines)
    left = {"start": x, "middle": x - width / 2, "end": x - width}.get(anchor, x - width / 2)
    top, bottom = min(baselines) - size * 0.8, max(baselines) + size * 0.25
    ink_top = min(baselines) - size * 0.88  # a kanji reaches higher than a capital

    def box(upper: float) -> tuple[float, float, float, float]:
        (ax, ay), (bx, by) = _apply(matrix, (left, upper)), _apply(matrix, (left + width, bottom))
        return (min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))

    scale = math.hypot(matrix[0], matrix[1]) or 1.0
    return {"text": " ".join(lines)[:30], "box": box(top), "ink": box(ink_top), "size": size * scale}


def _style(node, name: str) -> str | None:
    match = re.search(rf"{name}\s*:\s*([^;]+)", node.get("style") or "")
    return match.group(1).strip() if match else None


def _view(root) -> tuple[float, float, float, float] | None:
    numbers = _NUMBER.findall(root.get("viewBox") or "")
    return tuple(float(n) for n in numbers) if len(numbers) == 4 else None


def _float(value) -> float:
    match = _NUMBER.match((value or "").strip())
    return float(match.group(0)) if match else 0.0


def _length(value, size: float) -> float:
    """A coordinate or a shift: a number, or em (times the font size)."""
    text = (value or "").strip()
    return _float(text) * (size if text.endswith("em") else 1.0)


def _distance(p: tuple[float, float], box) -> float:
    x0, y0, x1, y1 = box
    dx = max(x0 - p[0], 0.0, p[0] - x1)
    dy = max(y0 - p[1], 0.0, p[1] - y1)
    return math.hypot(dx, dy)


# ---------------------------------------------------------------- geometry


def _parse_transform(text: str | None) -> Matrix:
    matrix = IDENTITY
    for name, args in _TRANSFORM.findall(text or ""):
        n = [float(v) for v in _NUMBER.findall(args)]
        if name == "translate" and n:
            step = (1, 0, 0, 1, n[0], n[1] if len(n) > 1 else 0)
        elif name == "scale" and n:
            step = (n[0], 0, 0, n[1] if len(n) > 1 else n[0], 0, 0)
        elif name == "matrix" and len(n) == 6:
            step = tuple(n)
        elif name == "rotate" and n:
            angle = math.radians(n[0])
            step = (math.cos(angle), math.sin(angle), -math.sin(angle), math.cos(angle), 0, 0)
            if len(n) == 3:
                cx, cy = n[1], n[2]
                step = _compose(_compose((1, 0, 0, 1, cx, cy), step), (1, 0, 0, 1, -cx, -cy))
        else:
            continue
        matrix = _compose(matrix, step)
    return matrix


def _compose(m: Matrix, n: Matrix) -> Matrix:
    a, b, c, d, e, f = m
    a2, b2, c2, d2, e2, f2 = n
    return (a * a2 + c * b2, b * a2 + d * b2, a * c2 + c * d2, b * c2 + d * d2, a * e2 + c * f2 + e, b * e2 + d * f2 + f)


def _apply(m: Matrix, p: tuple[float, float]) -> tuple[float, float]:
    a, b, c, d, e, f = m
    return (a * p[0] + c * p[1] + e, b * p[0] + d * p[1] + f)


def _path_points(d: str) -> list[tuple[float, float]]:
    """The path as points along it (curves sampled), in its own coordinates."""
    tokens = _PATH_TOKEN.findall(d)
    points: list[tuple[float, float]] = []
    x = y = 0.0
    start = (0.0, 0.0)
    command = ""
    i = 0

    def take(count: int) -> list[float] | None:
        nonlocal i
        values = tokens[i:i + count]
        if len(values) < count or any(v.isalpha() for v in values):
            return None
        i += count
        return [float(v) for v in values]

    while i < len(tokens):
        if tokens[i].isalpha():
            command = tokens[i]
            i += 1
            if command in "Zz":
                points.append(start)
                x, y = start
                continue
        relative = command.islower()
        kind = command.upper()
        if kind in ("M", "L", "T"):
            v = take(2)
            if v is None:
                break
            x, y = (x + v[0], y + v[1]) if relative else (v[0], v[1])
            if kind == "M":
                start = (x, y)
                command = "l" if relative else "L"
            points.append((x, y))
        elif kind == "H":
            v = take(1)
            if v is None:
                break
            x = x + v[0] if relative else v[0]
            points.append((x, y))
        elif kind == "V":
            v = take(1)
            if v is None:
                break
            y = y + v[0] if relative else v[0]
            points.append((x, y))
        elif kind in ("C", "S", "Q"):
            count = {"C": 6, "S": 4, "Q": 4}[kind]
            v = take(count)
            if v is None:
                break
            if relative:
                v = [value + (x if k % 2 == 0 else y) for k, value in enumerate(v)]
            controls = [(x, y)] + [(v[k], v[k + 1]) for k in range(0, count, 2)]
            for step in range(1, 9):
                points.append(_bezier(controls, step / 8))
            x, y = controls[-1]
        elif kind == "A":
            v = take(7)
            if v is None:
                break
            x, y = (x + v[5], y + v[6]) if relative else (v[5], v[6])
            points.append((x, y))
        else:
            break
    return points


def _bezier(controls: list[tuple[float, float]], t: float) -> tuple[float, float]:
    while len(controls) > 1:
        controls = [((1 - t) * p[0] + t * q[0], (1 - t) * p[1] + t * q[1]) for p, q in zip(controls, controls[1:])]
    return controls[0]


def _trimmed(box):
    if box is None:
        return None
    x0, y0, x1, y1 = box
    dx, dy = (x1 - x0) * TRIM / 2, (y1 - y0) * TRIM / 2
    return (x0 + dx, y0 + dy, x1 - dx, y1 - dy)


def _overlap(a, b) -> bool:
    if a is None or b is None:
        return False
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _segment_hits(p, q, box) -> bool:
    x0, y0, x1, y1 = box
    for k in range(0, 21):
        t = k / 20
        x, y = p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t
        if x0 < x < x1 and y0 < y < y1:
            return True
    return False

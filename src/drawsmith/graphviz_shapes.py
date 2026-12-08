"""A Graphviz layout as the built-in shapes language, for a slide whose boxes and
arrows can be edited in PowerPoint.

dot lays the figure out (`dot -Tjson`: where each node is, its shape and size,
each cluster, each edge's ends); here that becomes boxes at those places, frames
round the clusters and arrows glued to the boxes on the sides dot drew them
leaving and arriving. dot's curves are not kept: an arrow is a connector, so a
box moved in PowerPoint takes its arrows with it.

What has no box to stand for it (record shapes, HTML-like labels, ports) raises
Unsupported, and the figure is placed on the slide as a picture instead.
"""

from __future__ import annotations

import re

PX_PER_PT = 4 / 3  # dot works in points; the shapes language in CSS pixels

# dot's node shapes, as the boxes the shapes language has (the closest look).
_SHAPES = {
    "box": "rect", "rect": "rect", "rectangle": "rect", "square": "rect", "box3d": "rect", "component": "rect",
    "folder": "rect", "tab": "rect", "hexagon": "rect", "octagon": "rect", "parallelogram": "rect",
    "trapezium": "rect", "house": "rect", "invhouse": "rect", "cds": "rect", "signature": "rect",
    "ellipse": "ellipse", "oval": "ellipse", "circle": "ellipse", "doublecircle": "ellipse", "egg": "ellipse",
    "diamond": "diamond", "Mdiamond": "diamond",
    "cylinder": "cylinder", "note": "note",
    "plaintext": "text", "plain": "text", "none": "text", "underline": "text",
}
_UNSUPPORTED_SHAPES = {"record", "Mrecord"}


class Unsupported(Exception):
    """The figure uses something the shapes language cannot stand for."""


def _floats(text: str) -> list[float]:
    return [float(v) for v in re.findall(r"-?[\d.]+(?:e-?\d+)?", text)]


def _label(raw, name: str) -> str:
    text = str(raw if raw is not None else "\\N")
    text = text.replace("\\N", name).replace("\\G", "")
    # dot's line breaks: \n centred, \l left, \r right; all are a line break here.
    text = re.sub(r"\\[nlr]", "\n", text)
    return text.rstrip("\n")


def _colors(ops: list | None) -> dict[str, str]:
    """The pen ("c") and fill ("C") colours dot resolved for a node, as #rrggbb."""
    found = {}
    for op in ops or []:
        if op.get("op") in ("c", "C") and isinstance(op.get("color"), str) and re.fullmatch(r"#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", op["color"]):
            found.setdefault(op["op"], op["color"][:7].upper())
    return found


def _font_size(ops: list | None) -> float | None:
    for op in ops or []:
        if op.get("op") == "F" and isinstance(op.get("size"), (int, float)):
            return float(op["size"])
    return None


def _side(point: tuple[float, float], box: dict) -> str:
    """Which side of the box (x, y, w, h, y down) the point lies on."""
    cx, cy = box["x"] + box["w"] / 2, box["y"] + box["h"] / 2
    dx, dy = (point[0] - cx) / max(box["w"] / 2, 1), (point[1] - cy) / max(box["h"] / 2, 1)
    if abs(dx) >= abs(dy):
        return "right" if dx > 0 else "left"
    return "bottom" if dy > 0 else "top"


def to_shapes(layout: dict, source: str = "", fonts: tuple[str, ...] = ()) -> dict:
    """The shapes-language document for a `dot -Tjson` layout (see convert)."""
    return convert(layout, source, fonts)[0]


def convert(layout: dict, source: str = "", fonts: tuple[str, ...] = ()) -> tuple[dict, list[str]]:
    """The shapes-language document for a `dot -Tjson` layout, and notes on what
    it could not keep (in words). source is the DOT
    text, read only for what the layout no longer shows (HTML-like labels); fonts
    are those the slide is drawn in, which boxes are sized to hold the text in."""
    if re.search(r"\blabel\s*=\s*<", source):
        raise Unsupported("HTML の書き方のラベル（label=<...>）は図形の文字にできない")
    bb = _floats(layout.get("bb", "0,0,0,0"))
    top = bb[3] if len(bb) == 4 else 0.0

    def y_down(y: float) -> float:
        return (top - y) * PX_PER_PT

    items: list[dict] = []
    boxes: dict[int, dict] = {}
    sizes: list[float] = []
    clusters = []
    notes: list[str] = []
    approximated: set[str] = set()
    for obj in layout.get("objects", []):
        if "nodes" in obj or "_subgraph_cnt" in obj or "edges" in obj and "pos" not in obj:
            # A subgraph: only a cluster is drawn (rank=same groups are for the layout).
            if str(obj.get("name", "")).startswith("cluster") and "invis" not in str(obj.get("style", "")):
                clusters.append(obj)
            continue
        if "invis" in str(obj.get("style", "")):
            continue  # dot draws nothing for it: a step of the layout, such as a row's anchor
        shape = obj.get("shape", "ellipse")
        if shape in _UNSUPPORTED_SHAPES:
            raise Unsupported(f"shape={shape} の箱は図形にできない")
        if "pos" not in obj:
            continue  # a node dot did not place (in a graph it could not lay out)
        x, y = _floats(obj["pos"])[:2]
        w, h = float(obj.get("width", 0.75)) * 72 * PX_PER_PT, float(obj.get("height", 0.5)) * 72 * PX_PER_PT
        kind = _SHAPES.get(shape, "rect")
        if shape not in _SHAPES and shape != "point":
            approximated.add(shape)
        if shape == "box" and "rounded" in str(obj.get("style", "")):
            kind = "round"
        if shape == "point":
            # A dot: a small filled circle, no text.
            size = max(w, h, 8.0)
            boxes[obj["_gvid"]] = {"id": f"_n{obj['_gvid']}", "type": "ellipse", "x": round(x * PX_PER_PT - size / 2, 2),
                                   "y": round(y_down(y) - size / 2, 2), "w": round(size, 2), "h": round(size, 2), "text": "", "style": "strong"}
            items.append(boxes[obj["_gvid"]])
            continue
        item = {"id": f"_n{obj['_gvid']}", "type": kind, "x": round(x * PX_PER_PT - w / 2, 2), "y": round(y_down(y) - h / 2, 2),
                "w": round(w, 2), "h": round(h, 2), "text": _label(obj.get("label"), str(obj.get("name", "")))}
        if kind == "text":
            item = {"id": item["id"], "type": "rect", "x": item["x"], "y": item["y"], "w": item["w"], "h": item["h"],
                    "text": item["text"], "style": "plain"}
        for extra in ("xlabel",):
            if obj.get(extra):
                notes.append(f"箱「{_one(item['text'])}」の {extra}（{_one(_label(obj[extra], ''))}）は図形にしていない")
        # Colours the source set are kept; otherwise the theme's colours apply.
        colors = _colors(obj.get("_draw_"))
        style = str(obj.get("style", ""))
        if "filled" in style and "C" in colors:
            item["fill"] = colors["C"]
        if "color" in obj and "c" in colors:
            item["stroke"] = colors["c"]
        if "dashed" in style or "dotted" in style:
            item["dashed"] = True
        size = _font_size(obj.get("_ldraw_"))
        if size:
            sizes.append(size)
        boxes[obj["_gvid"]] = item
        items.append(item)
    if not boxes:
        raise Unsupported("箱が 1 つもない")

    frames = []
    for cluster in clusters:
        held = [f"_n{n}" for n in cluster.get("nodes", []) if n in boxes]
        if not held:
            continue
        frame = {"type": "frame", "contains": held}
        if cluster.get("label"):
            frame["label"] = _label(cluster["label"], str(cluster.get("name", "")))
        if "dashed" in str(cluster.get("style", "")):
            frame["dashed"] = True
        frames.append((len(held), frame))
    # Outer frames first, so an inner one is drawn on top of its parent's fill.
    items[:0] = [frame for _, frame in sorted(frames, key=lambda f: -f[0])]

    directed = bool(layout.get("directed", True))
    for edge in layout.get("edges", []):
        if "invis" in str(edge.get("style", "")):
            continue  # an invisible edge holds the layout together; dot draws nothing for it
        tail, head = boxes.get(edge.get("tail")), boxes.get(edge.get("head"))
        if tail is None or head is None:
            continue
        if ":" in str(edge.get("tailport", "")) or ":" in str(edge.get("headport", "")):
            raise Unsupported("ポート（a:p1 -> b）の線は図形にできない")
        if tail is head:
            raise Unsupported("自分へ戻る線（a -> a）は図形の線にできない")
        for extra in ("xlabel", "headlabel", "taillabel"):
            if edge.get(extra):
                notes.append(f"線「{_one(tail['text'])} → {_one(head['text'])}」の {extra}（{_one(_label(edge[extra], ''))}）は図形にしていない")
        arrow = {"type": "arrow", "from": tail["id"], "to": head["id"]}
        if tail is not head:
            points = _edge_points(edge.get("pos", ""))
            if points:
                start, end = points[0], points[-1]
                arrow["from_side"] = _side((start[0] * PX_PER_PT, y_down(start[1])), tail)
                arrow["to_side"] = _side((end[0] * PX_PER_PT, y_down(end[1])), head)
        if edge.get("label"):
            arrow["label"] = _label(edge["label"], "")
        style = str(edge.get("style", ""))
        if "dashed" in style or "dotted" in style:
            arrow["dashed"] = True
        direction = edge.get("dir", "forward" if directed else "none")
        arrow["head"] = {"forward": "end", "back": "start", "both": "both", "none": "none"}.get(direction, "end")
        colors = _colors(edge.get("_draw_"))
        if "color" in edge and "c" in colors:
            arrow["stroke"] = colors["c"]
        if edge.get("penwidth"):
            try:
                arrow["width"] = round(float(edge["penwidth"]) * PX_PER_PT, 2)
            except ValueError:
                pass
        items.append(arrow)
    if layout.get("label"):
        # The graph's title, where dot put it (labelloc: bottom unless "t").
        title = _label(layout["label"], "")
        at_top = str(layout.get("labelloc", "b")).startswith("t")
        left = min(i["x"] for i in boxes.values())
        y_title = min(i["y"] for i in boxes.values()) - 40 if at_top else max(i["y"] + i["h"] for i in boxes.values()) + 30
        items.append({"type": "text", "x": left, "y": round(y_title, 2), "text": title, "bold": True})
    if approximated:
        notes.append("形 " + "・".join(sorted(approximated)) + " は四角で描いた")

    document = {"items": items}
    if sizes:
        document["font_size"] = round(max(set(sizes), key=sizes.count) * PX_PER_PT, 2)
    font_px = document.get("font_size", 14 * PX_PER_PT)
    from .metrics import measurer_for
    from .shapes import _MEASURE

    token = _MEASURE.set(measurer_for(tuple(fonts)) if fonts else None)
    try:
        _fit_text(items, font_px)
        notes += _choose_routes(items, font_px)
    finally:
        _MEASURE.reset(token)
    return document, notes


def _fit_text(items: list[dict], font_px: float) -> None:
    """Widen a box, about its centre, whose text the shapes language would find
    too large for it: dot measured the text with its own estimate."""
    from .shapes import PAD_X, PAD_Y, text_size

    for item in items:
        if "w" not in item or not item.get("text") or item.get("type") == "frame":
            continue
        tw, th = text_size(item["text"], font_px)
        kind = item["type"]
        if kind == "diamond":
            need_w, need_h = 2 * (tw + PAD_X / 2), 2 * th
        elif kind == "ellipse":
            need_w, need_h = 1.42 * (tw + PAD_X / 2), 1.42 * (th + PAD_Y / 2)
        else:
            need_w, need_h = tw + 2 * PAD_X, th + 2 * PAD_Y + (10 if kind == "cylinder" else 0)
        for key, need, at in (("w", need_w, "x"), ("h", need_h, "y")):
            if need > item[key] + 0.5:
                item[at] = round(item[at] - (need - item[key]) / 2, 2)
                item[key] = round(need + 1, 2)


_NORMALS = {"top": (0, -1), "bottom": (0, 1), "left": (-1, 0), "right": (1, 0)}
_CHOICES = (
    [{"route": "straight"}]
    + [{"route": "straight", "from_side": a, "to_side": b} for a in ("top", "bottom", "left", "right") for b in ("top", "bottom", "left", "right")]
    + [{"route": r, "first": f} for r in ("elbow", "corner") for f in ("h", "v")]
)


def _choose_routes(items: list[dict], font_px: float) -> list[str]:
    """For each arrow, a way that crosses no other box: dot curved round what was
    in the way, and a connector does not. The sides dot left and arrived by come
    first; then straight lines from other sides; then lines with bends. Two
    arrows between the same boxes take different ways. Returns what is left
    crossed, in words, for a note."""
    from .shapes import FRAME_PAD, LINE_HEIGHT, _box, _crosses_border, _label_point, _overlaps, _rect, _route, _segment_hits_rect, _shrink, text_size

    boxes = {i["id"]: _box(i, i["x"], i["y"], i["w"], i["h"], None) for i in items if "w" in i and i.get("type") != "frame"}
    # Where the shapes language will draw each frame: round what it holds, its heading above.
    frames = []
    for frame in [i for i in items if i.get("type") == "frame"]:
        held = [boxes[k] for k in frame["contains"] if k in boxes]
        top = (font_px * LINE_HEIGHT + 6) if frame.get("label") else 0
        frames.append((min(b.x for b in held) - FRAME_PAD, min(b.y for b in held) - FRAME_PAD - top,
                       max(b.x + b.w for b in held) + FRAME_PAD, max(b.y + b.h for b in held) + FRAME_PAD))
    taken: list[list[tuple[float, float]]] = []
    left_crossed: list[str] = []
    for arrow in [i for i in items if i.get("type") == "arrow" and i["from"] != i["to"]]:
        a, b = boxes[arrow["from"]], boxes[arrow["to"]]
        others = [_shrink(_rect(box), 2) for key, box in boxes.items() if key not in (arrow["from"], arrow["to"])]
        given = {k: arrow[k] for k in ("from_side", "to_side") if k in arrow}

        def cost(choice: dict) -> float:
            trial = {"from": arrow["from"], "to": arrow["to"], **choice}
            points = _route(trial, a, b)
            hits = sum(any(_segment_hits_rect(p, q, r) for p, q in zip(points, points[1:])) for r in others)
            # Through its own boxes: a line leaving by the far side runs across the box it leaves.
            through = sum(any(_segment_hits_rect(p, q, _shrink(_rect(box), 3)) for p, q in zip(points, points[1:])) for box in (a, b))
            length = sum(abs(p[0] - q[0]) + abs(p[1] - q[1]) for p, q in zip(points, points[1:]))
            if arrow.get("label"):
                # The label sits on the middle of the longest segment: on another box it hides it.
                lx, ly, vertical = _label_point(points)
                tw, th = text_size(arrow["label"], font_px - 1)
                if vertical:
                    lx += tw / 2 + 6
                label = (lx - tw / 2 - 3, ly - th / 2 - 1, lx + tw / 2 + 3, ly + th / 2 + 1)
                hits += sum(_overlaps(label, r) for r in others + [_shrink(_rect(a), 2), _shrink(_rect(b), 2)])
                hits += 0.3 * sum(_crosses_border(label, f) for f in frames)  # still readable, unlike a label on a box
            # A line leaves its side outwards and arrives from outside: one sliding
            # along a box's edge reads as part of the box.
            slant = 0
            if len(points) >= 2:
                for side, (p, q) in ((choice.get("from_side"), (points[0], points[1])), (choice.get("to_side"), (points[-1], points[-2]))):
                    if side:
                        nx, ny = _NORMALS[side]
                        dx, dy = q[0] - p[0], q[1] - p[1]
                        span = max((dx * dx + dy * dy) ** 0.5, 1e-6)
                        slant += (dx * nx + dy * ny) / span < 0.3
            same = 0 if choice.get("route") == "straight" and all(choice.get(k) == v for k, v in given.items()) and given else 1
            # On top of another arrow already placed (two lines between the same boxes): one hides the other.
            shape = sorted((round(p[0]), round(p[1])) for p in (points[0], points[-1]))
            doubled = sum(1 for other in taken if other == shape)
            return hits * 1000 + through * 1000 + doubled * 800 + slant * 300 + same * 5 + (len(points) - 2) * 20 + length * 0.01

        options = ([{"route": "straight", **given}] if given else []) + list(_CHOICES)
        best = min(options, key=cost)
        points = _route({"from": arrow["from"], "to": arrow["to"], **best}, a, b)
        taken.append(sorted((round(p[0]), round(p[1])) for p in (points[0], points[-1])))
        crossed = [box.text for key, box in boxes.items() if key not in (arrow["from"], arrow["to"])
                   and any(_segment_hits_rect(p, q, _shrink(_rect(box), 2)) for p, q in zip(points, points[1:]))]
        if crossed:
            left_crossed.append(f"線「{_one(a.text)} → {_one(b.text)}」が箱「{'」「'.join(_one(c) for c in crossed)}」の上を通る")
        for key in ("route", "first", "from_side", "to_side"):
            arrow.pop(key, None)
        arrow.update({k: v for k, v in best.items() if not (k == "route" and v == "straight")})
    return left_crossed


def _one(text: str) -> str:
    return "".join(text.split()) or "点"


def _edge_points(pos: str) -> list[tuple[float, float]]:
    """The points of a dot edge, from where it leaves its tail to where it
    reaches its head ("e,x,y" is the arrow's tip, "s,x,y" its start)."""
    start = end = None
    points = []
    for part in pos.split():
        if part.startswith("e,"):
            end = tuple(_floats(part[2:])[:2])
        elif part.startswith("s,"):
            start = tuple(_floats(part[2:])[:2])
        else:
            values = _floats(part)
            if len(values) >= 2:
                points.append((values[0], values[1]))
    if start:
        points.insert(0, start)
    if end:
        points.append(end)
    return points

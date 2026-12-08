""".pptx output for figures from the shapes language: real PowerPoint shapes, not a picture.

One 16:9 slide holds the figure as a single named group. What makes it fit into
someone's deck:
- colours are theme colours (accent 1 lightened, text 2, ...), so pasted into
  another deck the figure takes that deck's colours. Only colours that mean
  something on their own (the red of "danger", colours written in the source)
  stay as they are;
- no font is named, so text takes the deck's theme fonts;
- arrows are connectors glued to the boxes: move a box and its arrows follow.
"""

from __future__ import annotations

import re
from pathlib import Path

PX = 9525  # EMU per CSS pixel (96 per inch)
SLIDE_W, SLIDE_H = 12192000, 6858000  # 13.333 x 7.5 inches, 16:9
MARGIN = 457200  # half an inch
BODY_PT = 18.0  # body text a small figure is enlarged to on the slide (what reads when projected)


_JAPANESE = re.compile(r"[　-ヿ㐀-鿿＀-￯]")


class PptxError(Exception):
    pass


def write(drawing, path: Path, title: str, template: str | None = None) -> float:
    """Write the figure as one slide. With `template` (the deck whose theme was used),
    the file is made from that deck, so it shows the deck's colours and fonts and
    its slide size; its own slides are left out."""
    try:
        from pptx import Presentation
    except ImportError:
        raise PptxError("python-pptx が入っていない。pip install python-pptx で入れる") from None
    if template:
        prs = _from_template(Path(template))
        width, height = prs.slide_width, prs.slide_height
    else:
        prs = Presentation()
        prs.slide_width, prs.slide_height = width, height = SLIDE_W, SLIDE_H
    area = _content_area(prs) if template else None
    writer = _Writer(drawing.layout, title, width, height, area)
    writer.template = template
    writer.alt = getattr(drawing, "alt", "")
    writer.save(prs, path)
    return writer.scale


def _from_template(deck: Path):
    """A presentation built on a deck (or a .potx template), with none of its slides."""
    import tempfile
    import zipfile

    from pptx import Presentation

    source = deck
    with tempfile.TemporaryDirectory(prefix="drawsmith-", ignore_cleanup_errors=True) as tmp:
        if deck.suffix.lower() == ".potx":
            # python-pptx opens presentations only: give the template a presentation's content type.
            source = Path(tmp) / "template.pptx"
            with zipfile.ZipFile(deck) as zin, zipfile.ZipFile(source, "w", zipfile.ZIP_DEFLATED) as zout:
                for item in zin.infolist():
                    data = zin.read(item.filename)
                    if item.filename == "[Content_Types].xml":
                        data = data.replace(
                            b"presentationml.template.main+xml", b"presentationml.presentation.main+xml"
                        )
                    zout.writestr(item, data)
        try:
            prs = Presentation(str(source))
        except Exception as e:  # noqa: BLE001 - any failure to open the deck is reported the same way
            raise PptxError(f"ひな形の資料を開けない（{deck.name}: {e}）") from None
    slide_ids = prs.slides._sldIdLst
    for slide_id in list(slide_ids):
        prs.part.drop_rel(slide_id.rId)  # the slide part is no longer reachable and is not saved
        slide_ids.remove(slide_id)
    return prs


class _Writer:
    template: str | None = None  # the deck the slide is made from, when there is one
    alt: str = ""  # the figure in words: the group's alt text

    def __init__(self, layout: dict, title: str, slide_w: int = SLIDE_W, slide_h: int = SLIDE_H, area=None):
        self.layout = layout
        self.title = title
        vx, vy, vw, vh = layout["view"]
        self.vx, self.vy = vx, vy
        # As drawn, but never larger than the slide; a small figure is enlarged
        # until its body text reaches BODY_PT, so it reads on a slide. A figure
        # with a size of its own is placed at that size: its text is the size it says.
        # Where the figure goes: the deck's content area (below its title band), or the slide less a margin.
        left, top, room_w, room_h = area or (MARGIN, MARGIN, slide_w - 2 * MARGIN, slide_h - 2 * MARGIN)
        fits = min(room_w / (vw * PX), room_h / (vh * PX))
        readable = 1.0 if layout.get("placed") else max(1.0, BODY_PT / (layout["base_size"] * 0.75))
        self.scale = min(fits, readable)
        self.ox = left + (room_w - vw * PX * self.scale) / 2
        self.oy = top + (room_h - vh * PX * self.scale) / 2
        self.box_shapes: dict[int, object] = {}

    # ------------------------------------------------------------ coordinates

    def x(self, value: float) -> int:
        return round(self.ox + (value - self.vx) * PX * self.scale)

    def y(self, value: float) -> int:
        return round(self.oy + (value - self.vy) * PX * self.scale)

    def length(self, value: float) -> int:
        return max(1, round(value * PX * self.scale))

    def points(self, size_px: float):
        from pptx.util import Pt

        return Pt(max(1.0, size_px * 0.75 * self.scale))

    # ------------------------------------------------------------ colours

    def _mono(self) -> bool:
        # The colours are written as drawn, instead of the deck's theme colours,
        # when they cannot come from a theme: white-and-black (a choice about the
        # figure itself, for printing), and colours from a colour file with no
        # deck to take a theme from.
        return self.layout.get("theme") == "mono" or (self.layout.get("theme") == "custom" and not self.template)

    def _line_default(self):
        from pptx.enum.dml import MSO_THEME_COLOR as T

        return ("rgb", "#222222") if self._mono() else ("theme", T.TEXT_2, 0)

    def _line_role(self, item: dict, roles: dict):
        """A line in its style's outline colour (muted: the grey of a structure line), as in the SVG."""
        style = item.get("style")
        return roles[style][1] if style not in (None, "default") and style in roles else self._line_default()

    def _roles(self):
        from pptx.enum.dml import MSO_THEME_COLOR as T

        if self._mono():
            return {
                role: tuple(None if color == "none" else ("rgb", color) for color in colors)
                for role, colors in self.layout["palette"].items()
            }
        from .shapes import SEMANTIC

        text = ("theme", T.TEXT_1, 0)
        first, second = (getattr(T, slot.replace("accent", "ACCENT_")) for slot in self.layout.get("accents", ("accent1", "accent2")))
        drawn = self.layout["palette"]

        def semantic(role):  # the same colours in every theme
            return tuple(("rgb", c) for c in SEMANTIC[role])

        # Light text on the solid accent unless it was drawn in the dark text colour (a pale accent).
        light_on_strong = drawn.get("strong", ("", "", ""))[2] != drawn["default"][2]
        light_on_strong2 = drawn.get("strong2", ("", "", ""))[2] != drawn["default"][2]
        return {
            "default": (("theme", T.BACKGROUND_1, 0), ("theme", T.TEXT_2, 0), text),
            "primary": (("theme", first, 0.8), ("theme", first, 0), text),
            "accent": (("theme", second, 0.8), ("theme", second, 0), text),
            "success": semantic("success"),
            "danger": semantic("danger"),
            "warning": semantic("warning"),
            # Pushed back: the slide's own colour, a grey outline and grey text.
            "muted": (("theme", T.BACKGROUND_1, 0), ("theme", T.TEXT_1, 0.65), ("theme", T.TEXT_1, 0.45)),
            "note": semantic("note"),
            "plain": (None, None, text),
            "subtle": (("theme", T.BACKGROUND_1, -0.05), ("theme", T.BACKGROUND_1, -0.3), text),
            "strong": (("theme", first, 0), ("theme", first, 0), ("theme", T.BACKGROUND_1, 0) if light_on_strong else text),
            "strong2": (("theme", second, 0), ("theme", second, 0), ("theme", T.BACKGROUND_1, 0) if light_on_strong2 else text),
            "emphasis": (("theme", first, 0.88), ("theme", first, 0), ("theme", first, -0.25)),
        }

    @staticmethod
    def _explicit(value, fallback):
        """A colour written in the source stays as written (only #RRGGBB can be carried over)."""
        if value is None:
            return fallback
        value = str(value)
        if value == "none":
            return None
        from .colors import resolve

        resolved = resolve(value)  # "red" and "#f00" are red here too, as in the SVG
        if resolved and resolved != "none":
            return ("rgb", resolved)
        return fallback

    @staticmethod
    def _paint(color_format, spec) -> None:
        from pptx.dml.color import RGBColor

        if spec[0] == "theme":
            color_format.theme_color = spec[1]
            if spec[2]:
                color_format.brightness = spec[2]
        else:
            color_format.rgb = RGBColor.from_string(spec[1][1:].upper())

    def fill(self, shape, spec) -> None:
        if spec is None:
            shape.fill.background()
        else:
            shape.fill.solid()
            self._paint(shape.fill.fore_color, spec)

    def line(self, shape, spec, width_px: float, dashed: bool) -> None:
        from pptx.enum.dml import MSO_LINE_DASH_STYLE

        if spec is None:
            shape.line.fill.background()
            return
        shape.line.fill.solid()
        self._paint(shape.line.color, spec)
        shape.line.width = self.points(width_px)
        if dashed:
            shape.line.dash_style = MSO_LINE_DASH_STYLE.DASH

    def text(self, shape, content: str, size: float, color, bold: bool, align: str, anchor: str = "middle") -> None:
        from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN

        frame = shape.text_frame
        frame.auto_size = MSO_AUTO_SIZE.NONE
        frame.word_wrap = False
        frame.vertical_anchor = {"top": MSO_ANCHOR.TOP, "middle": MSO_ANCHOR.MIDDLE}[anchor]
        for side in ("margin_left", "margin_right", "margin_top", "margin_bottom"):
            setattr(frame, side, 0)
        for i, line in enumerate(content.split("\n")):
            paragraph = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
            paragraph.alignment = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT}[align]
            run = paragraph.add_run()
            run.text = line
            run.font.size = self.points(size)
            if _JAPANESE.search(line):
                # Marked as Japanese, PowerPoint applies Japanese line breaking
                # (no comma or closing bracket at the start of a line) when the
                # text is edited and wraps.
                run.font._rPr.set("lang", "ja-JP")
                run.font._rPr.set("altLang", "en-US")
            run.font.bold = bold
            if color is not None:
                self._paint(run.font.color, color)

    # ------------------------------------------------------------ parts

    def save(self, prs, path: Path) -> None:
        slide = prs.slides.add_slide(_blank_layout(prs))
        for placeholder in list(slide.placeholders):  # a layout with no blank one still leaves the slide empty
            placeholder._element.getparent().remove(placeholder._element)
        group = slide.shapes.add_group_shape()
        group.name = f"図: {self.title}"
        if self.alt:
            # Alt text on the group: a screen reader reads the figure as one picture, and
            # Office's accessibility checker does not report it as missing.
            group._element.nvGrpSpPr.cNvPr.set("descr", self.alt)
        shapes = group.shapes
        roles = self._roles()

        for frame in self.layout["frames"]:  # largest first already, so inner frames stay visible
            self._frame(shapes, frame, roles)
        for entry in self.layout["boxes"]:
            self._box(shapes, entry, roles)
        front = (
            [("edge", e["index"], e) for e in self.layout["edges"]]
            + [("text", t["index"], t) for t in self.layout["texts"]]
            + [("freehand", f["index"], f) for f in self.layout["freehands"]]
        )
        for kind, _, entry in sorted(front, key=lambda part: part[1]):  # source order, as in the SVG
            getattr(self, f"_{kind}")(shapes, entry, roles)
        # Preset shapes pick up the theme's effect style (a drop shadow in many
        # themes); the figure has none, so every part says so explicitly.
        for shape in group.shapes:
            shape.shadow.inherit = False
        prs.save(str(path))

    def _frame(self, shapes, frame, roles) -> None:
        from pptx.enum.shapes import MSO_SHAPE

        x0, y0, x1, y1 = frame["rect"]
        item = frame["item"]
        shape = shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, self.x(x0), self.y(y0), self.length(x1 - x0), self.length(y1 - y0))
        shape.adjustments[0] = min(0.5, 6 / max(1.0, min(x1 - x0, y1 - y0)))
        shape.name = f"囲み: {frame['label']}" if frame["label"] else "囲み"
        role = roles.get(item.get("style")) if item.get("style") not in (None, "default") else None
        self.fill(shape, self._explicit(item.get("fill"), role[0] if role else roles["subtle"][0]))
        stroke = self._explicit(item.get("stroke"), role[1] if role else self._line_default())
        self.line(shape, stroke, 1.2, bool(item.get("dashed", True)))
        if frame["label"]:
            from pptx.util import Emu

            frame_text = shape.text_frame
            label_color = self._explicit(item.get("color"), role[2] if role else stroke)
            self.text(shape, frame["label"], frame["size"], label_color, bool(item.get("bold", True)), "left", anchor="top")
            frame_text.margin_left = Emu(self.length(10))
            frame_text.margin_top = Emu(self.length(6))

    def _box(self, shapes, entry, roles) -> None:
        from pptx.enum.shapes import MSO_SHAPE

        box = entry["box"]
        kinds = {
            "rect": MSO_SHAPE.RECTANGLE,
            "round": MSO_SHAPE.ROUNDED_RECTANGLE,
            "ellipse": MSO_SHAPE.OVAL,
            "diamond": MSO_SHAPE.DIAMOND,
            "cylinder": MSO_SHAPE.CAN,
            "note": MSO_SHAPE.FOLDED_CORNER,
        }
        shape = shapes.add_shape(kinds[box.kind], self.x(box.x), self.y(box.y), self.length(box.w), self.length(box.h))
        shape.name = f"箱: {_named(box)}"
        fill, stroke, text_color = roles.get(box.style, roles["default"])
        item = box.item
        self.fill(shape, self._explicit(item.get("fill"), fill))
        self.line(shape, self._explicit(item.get("stroke"), stroke), float(item.get("width", 1.4)), bool(item.get("dashed")))
        if box.text:
            size = float(item.get("font_size", self.layout["base_size"]))
            self.text(shape, box.text, size, self._explicit(item.get("color"), text_color), bool(item.get("bold")), "center")
        self.box_shapes[entry["index"]] = shape

    def _edge(self, shapes, edge, roles) -> None:
        from pptx.enum.shapes import MSO_CONNECTOR

        item = edge["item"]
        start_box, end_box = edge["start"], edge["end"]
        points = edge["points"]
        route = item.get("route", "straight")
        start_side = _side(start_box, points[0]) if start_box else None
        end_side = _side(end_box, points[-1]) if end_box else None
        if route == "straight":
            # Drawn where the SVG draws it (toward the other box's centre, not
            # from a side's middle), and still glued: PowerPoint redraws it from
            # the glue points only when a box is moved.
            start, end = points[0], points[-1]
        else:
            start = _side_point(start_box, start_side) if start_box else points[0]
            end = _side_point(end_box, end_side) if end_box else points[-1]

        if route == "straight" or (abs(start[0] - end[0]) < 0.5 or abs(start[1] - end[1]) < 0.5):
            prst = "line"
        elif route == "corner":
            prst = "bentConnector2"
        else:
            prst = "bentConnector3"
        connector = shapes.add_connector(MSO_CONNECTOR.STRAIGHT, self.x(start[0]), self.y(start[1]), self.x(end[0]), self.y(end[1]))
        label = item.get("label")
        connector.name = f"線: {_named(start_box) if start_box else _ref(item['from'])} → {_named(end_box) if end_box else _ref(item['to'])}" + (f"「{label}」" if label else "")
        stroke = self._explicit(item.get("stroke"), self._line_role(item, roles))
        self.line(connector, stroke, edge["width"], bool(item.get("dashed")))
        if prst != "line":
            vertical_first = start_side in ("top", "bottom") if start_side else abs(end[1] - start[1]) > abs(end[0] - start[0])
            _bend(connector, prst, (self.x(start[0]), self.y(start[1])), (self.x(end[0]), self.y(end[1])), vertical_first)
        _arrowheads(connector, edge["head"])
        start_index = next((i for i, s in self.box_shapes.items() if self._box_of(i) is start_box), None)
        end_index = next((i for i, s in self.box_shapes.items() if self._box_of(i) is end_box), None)
        if start_box is not None and start_index is not None:
            _glue(connector, "stCxn", self.box_shapes[start_index], _site(start_box.kind, start_side))
        if end_box is not None and end_index is not None:
            _glue(connector, "endCxn", self.box_shapes[end_index], _site(end_box.kind, end_side))

        if edge["label"]:
            lx0, ly0, lx1, ly1 = edge["label"]["rect"]
            box = shapes.add_textbox(self.x(lx0), self.y(ly0), self.length(lx1 - lx0), self.length(ly1 - ly0))
            box.name = f"ラベル: {edge['label']['text']}"
            self.fill(box, self._ground(edge["label"].get("frame"), roles))
            self.text(box, edge["label"]["text"], edge["label"]["size"], stroke, False, "center")

    def _ground(self, frame_index, roles):
        """The colour under a label: its frame's fill, as the frame is painted, or the slide's."""
        from pptx.enum.dml import MSO_THEME_COLOR as T

        frame = next((f for f in self.layout["frames"] if f["index"] == frame_index), None)
        if frame is None:
            return ("theme", T.BACKGROUND_1, 0)
        item = frame["item"]
        role = roles.get(item.get("style")) if item.get("style") not in (None, "default") else None
        return self._explicit(item.get("fill"), role[0] if role else roles["subtle"][0]) or ("theme", T.BACKGROUND_1, 0)

    def _box_of(self, index: int):
        return next(e["box"] for e in self.layout["boxes"] if e["index"] == index)

    def _text(self, shapes, entry, roles) -> None:
        item = entry["item"]
        x0, y0, x1, y1 = entry["rect"]
        pad = 4
        box = shapes.add_textbox(self.x(x0 - pad), self.y(y0), self.length(x1 - x0 + 2 * pad), self.length(y1 - y0))
        box.name = f"文字: {entry['text'][:20]}"
        _, _, text_color = roles.get(item.get("style", "default"), roles["default"])
        align = {"start": "left", "middle": "center", "end": "right"}[entry["anchor"]]
        self.text(box, entry["text"], entry["size"], self._explicit(item.get("color"), text_color), bool(item.get("bold")), align)
        frame = box.text_frame
        from pptx.util import Emu

        frame.margin_left = frame.margin_right = Emu(self.length(pad))

    def _freehand(self, shapes, entry, roles) -> None:

        from .shapes import _freehand_polylines

        item = entry["item"]
        lines = [line for line in _freehand_polylines(item) if len(line) >= 2]
        if not lines:
            return
        builder = shapes.build_freeform(self.x(lines[0][0][0]), self.y(lines[0][0][1]))
        closed = bool(item.get("closed")) or "d" in item and str(item["d"]).rstrip().lower().endswith("z")
        for n, line in enumerate(lines):
            if n:
                builder.move_to(self.x(line[0][0]), self.y(line[0][1]))
            builder.add_line_segments([(self.x(px), self.y(py)) for px, py in line[1:]], close=closed)
        shape = builder.convert_to_shape()
        shape.name = "フリーハンド"
        self.fill(shape, self._explicit(item.get("fill"), None))
        self.line(shape, self._explicit(item.get("stroke"), self._line_role(item, roles)), entry["width"], bool(item.get("dashed")))


def _content_area(prs):
    """(left, top, width, height) of where a deck puts a slide's content: the body
    placeholder of its title-and-content layout. A figure placed there clears the
    deck's title band and footer, as the deck's own slides do."""
    best = None
    for layout in prs.slide_layouts:
        kinds = [p.placeholder_format.type for p in layout.placeholders]
        titles = sum(1 for k in kinds if k is not None and int(k) in (1, 3))  # TITLE, CENTER_TITLE
        for p in layout.placeholders:
            kind = p.placeholder_format.type
            if kind is None or int(kind) not in (2, 7) or p.width is None or p.height is None:  # BODY, OBJECT
                continue
            size = int(p.width) * int(p.height)
            if titles == 1 and (best is None or size > best[0]):
                best = (size, (int(p.left), int(p.top), int(p.width), int(p.height)))
    return best[1] if best else None


def _blank_layout(prs):
    """The layout with the fewest placeholders: "Blank" in most decks, whatever its name."""
    return min(prs.slide_layouts, key=lambda layout: len(layout.placeholders))


# ---------------------------------------------------------------- connector helpers


def _named(box) -> str:
    """A box as the selection pane names it: the id written, or its text when a
    pattern or a Graphviz layout made the box (ids starting with "_" are written nowhere)."""
    from .shapes import _shown

    return _shown(box)


def _ref(value) -> str:
    return value if isinstance(value, str) else "点"


def _side(box, point) -> str:
    """Which side of the box a line leaves from, judged by the direction from its centre."""
    dx = (point[0] - box.cx) / max(box.w, 1)
    dy = (point[1] - box.cy) / max(box.h, 1)
    if abs(dx) >= abs(dy):
        return "right" if dx >= 0 else "left"
    return "bottom" if dy >= 0 else "top"


def _side_point(box, side: str):
    return {
        "top": (box.cx, box.y),
        "bottom": (box.cx, box.y + box.h),
        "left": (box.x, box.cy),
        "right": (box.x + box.w, box.cy),
    }[side]


# Connection sites of PowerPoint's preset shapes. Most have four (top, left,
# bottom, right); the ellipse has eight, going round from the top.
_SITES = {"ellipse": {"top": 0, "left": 2, "bottom": 4, "right": 6}}
_FOUR_SITES = {"top": 0, "left": 1, "bottom": 2, "right": 3}


def _site(kind: str, side: str) -> int:
    return _SITES.get(kind, _FOUR_SITES)[side]


def _glue(connector, tag: str, shape, site: int) -> None:
    from pptx.oxml.ns import qn

    c_nv = connector._element.nvCxnSpPr.cNvCxnSpPr
    for old in c_nv.findall(qn(f"a:{tag}")):
        c_nv.remove(old)
    glue = c_nv.makeelement(qn(f"a:{tag}"), {"id": str(shape.shape_id), "idx": str(site)})
    if tag == "stCxn":
        c_nv.insert(0, glue)
    else:
        c_nv.append(glue)


def _arrowheads(connector, head: str) -> None:
    from pptx.oxml.ns import qn

    ln = connector.line._get_or_add_ln()
    for tag, wanted in (("a:headEnd", head in ("start", "both")), ("a:tailEnd", head in ("end", "both"))):
        for old in ln.findall(qn(tag)):
            ln.remove(old)
        if wanted:
            ln.append(ln.makeelement(qn(tag), {"type": "triangle", "w": "med", "len": "med"}))


def _bend(connector, prst: str, start, end, vertical_first: bool) -> None:
    """Turn the connector into an elbow that leaves and arrives the way the SVG line does.

    PowerPoint's bent connectors run horizontally first, from the top-left to the
    bottom-right of their box. Flips cover the other directions; a connector that
    must leave vertically is the same shape turned a quarter round, with width
    and height swapped.
    """
    from pptx.oxml.ns import qn

    sp_pr = connector._element.spPr
    xfrm = sp_pr.find(qn("a:xfrm"))
    geom = sp_pr.find(qn("a:prstGeom"))
    geom.set("prst", prst)
    (x1, y1), (x2, y2) = start, end
    dx, dy = x2 - x1, y2 - y1
    for attr in ("flipH", "flipV", "rot"):
        if attr in xfrm.attrib:
            del xfrm.attrib[attr]
    off, ext = xfrm.find(qn("a:off")), xfrm.find(qn("a:ext"))
    if not vertical_first:
        off.set("x", str(min(x1, x2)))
        off.set("y", str(min(y1, y2)))
        ext.set("cx", str(abs(dx)))
        ext.set("cy", str(abs(dy)))
        if dx < 0:
            xfrm.set("flipH", "1")
        if dy < 0:
            xfrm.set("flipV", "1")
        return
    # A quarter turn clockwise: the box's own x runs down the slide and its own y
    # runs right to left. Unflipped, the path goes from the top-right corner of
    # the turned box down to its bottom-left corner.
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    w, h = abs(dy), abs(dx)
    off.set("x", str(round(cx - w / 2)))
    off.set("y", str(round(cy - h / 2)))
    ext.set("cx", str(w))
    ext.set("cy", str(h))
    xfrm.set("rot", "5400000")
    if dy < 0:
        xfrm.set("flipH", "1")
    if dx > 0:
        xfrm.set("flipV", "1")

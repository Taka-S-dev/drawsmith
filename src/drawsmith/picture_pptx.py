"""A figure an engine drew (Mermaid, PlantUML, Graphviz, matplotlib) as one slide
holding it as a picture: the SVG, with the PNG for applications that cannot show SVG.

This is the form PowerPoint itself writes when an SVG is inserted (Office 2019 and
Microsoft 365): the picture's blip is the PNG, and an extension on it names the SVG
part, which PowerPoint draws instead, sharp at any zoom. LibreOffice and older
Office show the PNG. The picture has its alt text, so the accessibility checker
does not report it, and it is sized to the deck's content area when a deck is given.
On Windows Microsoft 365, "Convert to Shape" turns it into shapes for rough edits;
the source text stays the way to change it.
"""

from __future__ import annotations

from pathlib import Path

SVG_EXTENSION = "{96DAC541-7B7A-43D3-8B79-37D633B846F1}"
SVG_NAMESPACE = "http://schemas.microsoft.com/office/drawing/2016/SVG/main"


class PictureError(Exception):
    pass


def write(svg: Path, png: Path, path: Path, title: str, template: str | None = None, alt: str = "") -> None:
    """Write the slide. The picture keeps the PNG's proportions and is as large as
    the content area allows (the slide less a margin, or the deck's body area)."""
    try:
        from pptx import Presentation
        from pptx.opc.constants import RELATIONSHIP_TYPE as RT
        from pptx.opc.package import Part
        from pptx.opc.packuri import PackURI
        from pptx.oxml import parse_xml
        from pptx.util import Emu
    except ImportError:
        raise PictureError("python-pptx が入っていない。pip install python-pptx で入れる") from None
    from .pptx_out import MARGIN, SLIDE_H, SLIDE_W, _blank_layout, _content_area, _from_template

    if template:
        prs = _from_template(Path(template))
        area = _content_area(prs)
    else:
        prs = Presentation()
        prs.slide_width, prs.slide_height = SLIDE_W, SLIDE_H
        area = None
    width, height = int(prs.slide_width), int(prs.slide_height)
    left, top, room_w, room_h = area or (MARGIN, MARGIN, width - 2 * MARGIN, height - 2 * MARGIN)

    from PIL import Image

    with Image.open(png) as image:
        pw, ph = image.size
    scale = min(room_w / pw, room_h / ph)
    w, h = int(pw * scale), int(ph * scale)
    slide = prs.slides.add_slide(_blank_layout(prs))
    for placeholder in list(slide.placeholders):
        placeholder._element.getparent().remove(placeholder._element)
    picture = slide.shapes.add_picture(str(png), Emu(left + (room_w - w) // 2), Emu(top + (room_h - h) // 2), Emu(w), Emu(h))
    picture.name = f"図: {title}"
    if alt:
        picture._element.nvPicPr.cNvPr.set("descr", alt)

    # The SVG as a part of its own, named from the picture's blip by Office's extension.
    package = prs.part.package
    index = 1
    while any(str(p.partname) == f"/ppt/media/drawsmith{index}.svg" for p in package.iter_parts()):
        index += 1
    part = Part(PackURI(f"/ppt/media/drawsmith{index}.svg"), "image/svg+xml", package, svg.read_bytes())
    relation = slide.part.relate_to(part, RT.IMAGE)
    blip = picture._element.blipFill.blip
    blip.append(parse_xml(
        f'<a:extLst xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        f'<a:ext uri="{SVG_EXTENSION}"><asvg:svgBlip xmlns:asvg="{SVG_NAMESPACE}" '
        f'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" r:embed="{relation}"/></a:ext></a:extLst>'
    ))
    prs.save(str(path))

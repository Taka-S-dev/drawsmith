"""The built-in shapes language (.shapes.json): laid out and drawn here, no outside engine."""

from __future__ import annotations

from pathlib import Path

from ..core import FONT_FAMILIES, PNG_TARGET_WIDTH, Diagnostic, Options, RenderError
from ..metrics import measurer_for
from ..environment import find_browser
from ..shapes import ShapesError, build
from ..pptx_out import PptxError
from ..pptx_out import write as write_pptx
from ..snapshot import SnapshotError, svg_to_png
from .base import Adapter, output_path, read_source


class ShapesAdapter(Adapter):
    name = "shapes"
    extensions = (".shapes.json",)
    formats = ("svg", "png", "drawio", "pptx")

    def missing(self) -> str | None:
        return None  # SVG needs nothing; PNG needs a browser, reported when asked for

    def version_token(self) -> str:
        # Text widths size the boxes: a drawing measured with another font (or
        # estimated) is not the same drawing.
        measurer = measurer_for(FONT_FAMILIES)
        return f"metrics:{measurer.path}:{measurer.index}" if measurer else "metrics:estimate"

    def details(self) -> str | None:
        browser = find_browser()
        png = f"PNG はブラウザで作る: {browser}" if browser else "ブラウザがないので SVG だけ作れる"
        measurer = measurer_for(FONT_FAMILIES)
        text = f"文字の幅は {measurer.describe()} で測る" if measurer else "文字の幅は見積もり（Pillow かフォントのファイルがない）"
        return f"{png}、{text}"

    def render(self, src: Path, out_base: Path, options: Options) -> tuple[list[Path], list[Diagnostic]]:
        text = read_source(src)
        try:
            drawing = build(text, str(src), theme=options.theme, fonts=options.fonts, deck=options.palette, mode=options.mode)
        except ShapesError as e:
            raise RenderError(e.diagnostics) from None

        svg = output_path(out_base, "svg")
        svg.write_text(drawing.svg, encoding="utf-8")
        outputs = [svg] if "svg" in options.formats else []
        if "png" in options.formats:
            png = output_path(out_base, "png")
            try:
                svg_to_png(svg, png, drawing.width, drawing.height, PNG_TARGET_WIDTH, options.timeout, options.png_scale)
            except SnapshotError as e:
                raise RenderError([Diagnostic(str(src), None, str(e))]) from None
            outputs.append(png)
        warnings = list(drawing.warnings)
        if "drawio" in options.formats:
            drawio = output_path(out_base, "drawio")
            drawio.write_text(drawing.drawio, encoding="utf-8")
            outputs.append(drawio)
            warnings += drawing.drawio_warnings
        if "pptx" in options.formats:
            pptx_path = output_path(out_base, "pptx")
            try:
                template = None
                if options.palette is not None and options.palette.source.lower().endswith((".pptx", ".potx", ".pptm")):
                    template = options.palette.source
                scale = write_pptx(drawing, pptx_path, out_base.name, template=template)
                if drawing.layout.get("pattern") and scale < 0.97:
                    # A pattern's text is the size it says; shrunk to fit the slide, it is not.
                    asked = drawing.layout["base_size"] * 0.75
                    warnings.append(Diagnostic(
                        str(src), None,
                        f"{pptx_path.name}: スライドに収めるため、文字が {asked * scale:.1f} pt に縮んだ（指定は {asked:.0f} pt）。"
                        "項目を減らすか、図を分けるか、size でスライドの一部に置く大きさを決める",
                        "TEXT_SHRUNK",
                    ))
            except PptxError as e:
                raise RenderError([Diagnostic(str(src), None, str(e))]) from None
            outputs.append(pptx_path)
        if "svg" not in options.formats:
            svg.unlink()
        return outputs, warnings

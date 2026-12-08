"""What each engine and option can do in each output format, in one place.

"yes": the same in every format. "otherwise": shown in another way in that
format (said in a note when it happens). "no": not possible there, refused
before drawing. `drawsmith capabilities` prints this.
"""

from __future__ import annotations

YES, OTHERWISE, NO = "yes", "otherwise", "no"

CHART_FORMATS = ("svg", "png", "pptx", "xlsx")

# Chart options, by output format. Kinds an option applies to are checked when the source is read.
CHART_OPTIONS = {
    "title": dict.fromkeys(CHART_FORMATS, YES),
    "x_label": dict.fromkeys(CHART_FORMATS, YES),
    "y_label": dict.fromkeys(CHART_FORMATS, YES),
    "labels": dict.fromkeys(CHART_FORMATS, YES),
    "log": dict.fromkeys(CHART_FORMATS, YES),
    "horizontal": dict.fromkeys(CHART_FORMATS, YES),
    "y_min": dict.fromkeys(CHART_FORMATS, YES),
    "y_max": dict.fromkeys(CHART_FORMATS, YES),
    "number": dict.fromkeys(CHART_FORMATS, YES),
    # Excel keeps its own chart text size: the picture and PowerPoint follow font_size.
    "font_size": {"svg": YES, "png": YES, "pptx": YES, "xlsx": OTHERWISE},
    # A dashed line and its label in the picture, the point's own label in
    # PowerPoint; Excel's chart has no place for it, so it goes in a column of the table.
    "marks": {"svg": YES, "png": YES, "pptx": OTHERWISE, "xlsx": OTHERWISE},
    # Highlighted series in the palette's (or the deck's) first colours, the others grey.
    "highlight": dict.fromkeys(CHART_FORMATS, YES),
    # Value labels on a filled piece take light or dark text, whichever reads on it.
    "legend": dict.fromkeys(CHART_FORMATS, YES),
    "series.color": dict.fromkeys(CHART_FORMATS, YES),
}

CHART_KINDS = {
    "bar": {"horizontal": YES, "log": YES, "marks": YES},
    "line": {"horizontal": NO, "log": YES, "marks": YES},
    "stacked": {"horizontal": YES, "log": NO, "marks": YES},
    "pie": {"horizontal": NO, "log": NO, "marks": NO, "y_min": NO, "y_max": NO, "highlight": NO, "legend": NO, "series.color": NO},
    "scatter": {"horizontal": NO, "log": YES, "marks": NO},
}

# The shapes language, by output format.
SHAPES = {
    "boxes, arrows, frames, text": {"svg": YES, "png": YES, "drawio": YES, "pptx": YES},
    "colours written in the source": {"svg": YES, "png": YES, "drawio": YES, "pptx": YES},
    "theme colours (default style)": {"svg": YES, "png": YES, "drawio": OTHERWISE, "pptx": YES},
    "freehand paths": {"svg": YES, "png": YES, "drawio": YES, "pptx": OTHERWISE},
}

NOTES = {
    "chart.marks.pptx": "その点のラベル（値も添える）",
    "chart.marks.xlsx": "表の「印」の列",
    "chart.font_size.xlsx": "Excel のグラフの文字の大きさは変えない（Excel の既定のまま）",
    "shapes.theme colours (default style).drawio": "色の値で書く（draw.io にテーマ色はない）",
    "shapes.freehand paths.pptx": "曲線は細かく点を取った折れ線",
}


def describe() -> dict:
    from .adapters import ADAPTERS
    from .core import PICTURE_SLIDE_ENGINES

    return {
        "engines": {
            a.name: {
                # pptx for the engines that draw pictures: a slide holding the picture (SVG, with its PNG);
                # Graphviz's is its layout as boxes and arrows that can be edited.
                "extensions": list(a.extensions), "formats": list(a.formats) + (["pptx"] if a.name in PICTURE_SLIDE_ENGINES else []),
                "several_figures": a.numbered, "cached": a.cacheable,
                # A script is code: drawn only with --allow-script (allow_scripts=True).
                "runs_code": a.name == "matplotlib",
                # What a pptx holds: boxes and arrows to edit, a chart to edit, or a picture.
                "pptx": {"graphviz": "shapes", "shapes": "shapes", "chart": "chart"}.get(a.name, "picture" if a.name in PICTURE_SLIDE_ENGINES else None),
            }
            for a in ADAPTERS
        },
        "chart": {"options": CHART_OPTIONS, "kinds": CHART_KINDS},
        "shapes": SHAPES,
        "otherwise": NOTES,
        "patterns": _patterns(),
    }


def _patterns() -> dict:
    from .patterns.catalog import PURPOSE

    return dict(PURPOSE)

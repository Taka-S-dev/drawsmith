"""Charts from data (.chart.json): a picture, and the same chart as a real
PowerPoint or Excel chart that can be edited where it is pasted.

The source is the data and a few choices (kind, titles, log axis). From it:
- SVG and PNG, drawn with matplotlib's object API (no pyplot, no global state);
- .pptx: a slide holding a PowerPoint chart. No colours or fonts are named, so
  pasted into a deck the chart takes that deck's theme;
- .xlsx: the data on a sheet and an Excel chart that reads it, so changing a
  number changes the chart.

No user code runs here: the source is JSON, read and checked like the shapes language.
"""

from __future__ import annotations

import json
import math
import re
import warnings
from dataclasses import dataclass, field
from pathlib import Path

from .core import Diagnostic
from .shapes import item_lines

KINDS = ("bar", "line", "stacked", "pie", "scatter")
FIGSIZE = (8.0, 4.5)  # inches, 16:9: fits a slide and the width of a page
FONT_PT = 12
PNG_DPI = 200

# Office's default accent colours (2013 to 2022), so the picture looks like the
# chart Office would draw in a default deck.
DEFAULT_COLORS = ("#4472C4", "#ED7D31", "#A5A5A5", "#FFC000", "#5B9BD5", "#70AD47")
MONO_COLORS = ("#404040", "#8C8C8C", "#BFBFBF", "#1A1A1A", "#666666", "#D9D9D9")
MONO_HATCHES = ("", "//", "..", "xx", "\\\\", "--")
MAX_SERIES = 6
MAX_SLICES = 6
LEGENDS = ("auto", "top", "bottom", "right", "none")
# Series not highlighted: a grey that stays behind the highlighted ones.
GREY = "#BFBFBF"
MONO_HIGHLIGHT = ("#1A1A1A", "#595959", "#808080")
MONO_GREY = "#D9D9D9"
# The accents of the theme a new PowerPoint or Excel file starts with (python-pptx's
# and openpyxl's default theme): what the chart shows when no colour is written.
OFFICE_THEME = ("#4F81BD", "#C0504D", "#9BBB59", "#8064A2", "#4BACC6", "#F79646")
# Value labels on a filled piece: the text colour that reads on it.
INK_DARK = "#262626"
INK_LIGHT = "#FFFFFF"
# The room a stacked bar's piece has for its value label, from the picture's
# plot area (about 240 pt high, 400 pt wide in the 8 x 4.5 inch figure). One
# decision for every format, so the picture, PowerPoint and Excel leave out the same labels.
PLOT_HEIGHT_PT = 240
PLOT_WIDTH_PT = 400


class ChartError(Exception):
    def __init__(self, diagnostics: list[Diagnostic]):
        super().__init__("; ".join(str(d) for d in diagnostics))
        self.diagnostics = diagnostics


@dataclass
class Series:
    name: str
    values: list[float | None] = field(default_factory=list)  # bar, line, stacked, pie
    points: list[tuple[float, float]] = field(default_factory=list)  # scatter
    color: str | None = None  # "#RRGGBB" written in the source


@dataclass
class Chart:
    kind: str
    title: str
    categories: list[str]
    series: list[Series]
    x_label: str = ""
    y_label: str = ""
    horizontal: bool = False
    log: bool = False
    labels: bool = False  # any value labels
    y_min: float | None = None
    y_max: float | None = None
    marks: list[tuple[int, str]] = field(default_factory=list)  # (category index, label)
    decimals: int | None = None  # asked for; None: worked out from the values
    font_pt: float = FONT_PT  # body text of the picture (titles 2 pt larger, value labels 2 pt smaller)
    percent: bool = False  # values are fractions, shown as %
    warnings: list[Diagnostic] = field(default_factory=list)
    notes: list[Diagnostic] = field(default_factory=list)
    # How every value is shown, decided once for the whole chart (the picture,
    # PowerPoint and Excel show the same digits): places after the point, or
    # three significant digits in scientific notation.
    places: int = 0
    scientific: bool = False
    x_places: int = 0  # the same, for the x values of a scatter chart
    x_scientific: bool = False
    labeled: set[int] = field(default_factory=set)  # series whose values are labelled
    skipped: set[tuple[int, int]] = field(default_factory=set)  # (series, category) too thin for its label
    highlight: list[int] = field(default_factory=list)  # series in colour; the others grey
    legend: str = "auto"
    alt: str = ""  # the chart in words, as written ("alt"); empty: described from the data (describe())

    def shows_label(self, series: int, category: int | None = None) -> bool:
        return series in self.labeled and (series, category) not in self.skipped


# ---------------------------------------------------------------- reading


def parse(text: str, file: str) -> Chart:
    """Read and check a chart source. Raises ChartError with lines for mistakes."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ChartError([Diagnostic(file, e.lineno, f"JSON として読めない: {e.msg}")]) from None
    if not isinstance(data, dict):
        raise ChartError([Diagnostic(file, 1, '一番外は {"type": ..., "series": [...]} の形にする')])

    errors: list[Diagnostic] = []
    series_lines = item_lines(text, "series")

    def at(key: str) -> int | None:
        return _key_line(text, key)

    def err(line: int | None, message: str, code: str | None = None) -> None:
        errors.append(Diagnostic(file, line, message, code))

    known = {"type", "title", "categories", "series", "x_label", "y_label", "horizontal", "log", "labels", "y_min", "y_max", "marks", "number", "font_size", "highlight", "legend", "alt"}
    for key in data:
        if key not in known:
            err(at(key), f"知らない項目「{key}」{_did_you_mean(key, known)}", "UNKNOWN_KEY")

    kind = data.get("type", "bar")
    if kind not in KINDS:
        err(at("type"), f"type は {', '.join(KINDS)} のどれか（{kind!r} になっている）")
        raise ChartError(errors)

    texts = {}
    for key in ("title", "x_label", "y_label"):
        value = data.get(key, "")
        if not isinstance(value, str):
            err(at(key), f"{key} は文字にする")
            value = ""
        texts[key] = value
    flags = {}
    for key in ("horizontal", "log"):
        value = data.get(key, False)
        if not isinstance(value, bool):
            err(at(key), f"{key} は true か false にする")
            value = False
        flags[key] = value

    bounds = {}
    for key in ("y_min", "y_max"):
        value = data.get(key)
        if value is not None and not _is_number(value):
            err(at(key), f"{key} は数にする")
            value = None
        bounds[key] = None if value is None else float(value)
    if bounds["y_min"] is not None and bounds["y_max"] is not None and bounds["y_min"] >= bounds["y_max"]:
        err(at("y_max"), "y_max は y_min より大きくする")
    if kind == "pie" and (bounds["y_min"] is not None or bounds["y_max"] is not None):
        err(at("y_min") or at("y_max"), "円グラフに値の軸はない（y_min・y_max を外す）")

    font_pt = data.get("font_size", FONT_PT)
    if isinstance(font_pt, bool) or not isinstance(font_pt, (int, float)) or not 6 <= font_pt <= 48:
        err(at("font_size"), f"font_size は 6 から 48 の数（pt）にする（いまは {font_pt!r}）", "BAD_VALUE")
        font_pt = FONT_PT

    number = data.get("number", {})
    decimals, percent = None, False
    if not isinstance(number, dict):
        err(at("number"), 'number は {"decimals": 1, "percent": true} の形にする')
    else:
        for key in sorted(set(number) - {"decimals", "percent"}):
            err(at("number"), f"number に知らない項目「{key}」（使えるのは decimals、percent）", "UNKNOWN_KEY")
        if "decimals" in number:
            decimals = number["decimals"]
            if isinstance(decimals, bool) or not isinstance(decimals, int) or not 0 <= decimals <= 10:
                err(at("number"), "number の decimals は 0 から 10 の整数にする")
                decimals = None
        percent = number.get("percent", False)
        if not isinstance(percent, bool):
            err(at("number"), "number の percent は true か false にする")
            percent = False

    categories: list[str] = []
    if kind != "scatter":
        raw = data.get("categories")
        if not isinstance(raw, list) or not raw:
            err(at("categories") or 1, "categories に、項目の名前を 1 つ以上並べる（横軸の目盛り、円グラフの切れ）")
        else:
            for value in raw:
                if isinstance(value, bool) or not isinstance(value, (str, int, float)):
                    err(at("categories"), f"categories の要素は文字か数にする（{value!r}）")
                    break
            categories = [_label(v) for v in raw]

    raw_series = data.get("series")
    series: list[Series] = []
    if not isinstance(raw_series, list) or not raw_series:
        err(at("series") or 1, 'series に、系列を 1 つ以上並べる（{"name": "売上", "values": [...]}）')
        raw_series = []
    for index, item in enumerate(raw_series):
        line = series_lines[index] if index < len(series_lines) else at("series")
        where = f"series[{index}]"
        if not isinstance(item, dict):
            err(line, f"{where}: {{\"name\": ..., \"values\": [...]}} の形にする")
            continue
        name = item.get("name", "" if len(raw_series) == 1 else f"系列 {index + 1}")
        if not isinstance(name, (str, int, float)) or isinstance(name, bool):
            err(line, f"{where}: name は文字にする")
            name = f"系列 {index + 1}"
        name = _label(name)
        extra = set(item) - {"name", "values", "points", "color"}
        if extra:
            err(line, f"{where}: 知らない項目 {', '.join(sorted(extra))}（使えるのは name、{'points' if kind == 'scatter' else 'values'}、color）", "UNKNOWN_KEY")
        color = None
        if "color" in item:
            from .colors import resolve

            color = resolve(item["color"])
            if kind == "pie":
                err(line, f"{where}: 円グラフの色は切れごとに決まる（color は使えない）")
            elif color in (None, "none"):
                err(line, f"{where}: color は色にする（#1F77B4、red など。いまは {item['color']!r}）", "BAD_VALUE")
                color = None
        if kind == "scatter":
            points = item.get("points")
            if not isinstance(points, list) or not points or not all(_is_point(p) for p in points):
                err(line, f"{where}: points に [x, y] の数の組を 1 つ以上並べる")
                continue
            series.append(Series(name, points=[(float(p[0]), float(p[1])) for p in points], color=color))
            continue
        values = item.get("values")
        if not isinstance(values, list) or not all(v is None or _is_number(v) for v in values):
            err(line, f"{where}: values は数を並べる（ない値は null）")
            continue
        if categories and len(values) != len(categories):
            err(line, f"{where}: values が {len(values)} 個で、categories の {len(categories)} 個と合わない")
            continue
        series.append(Series(name, values=[None if v is None else float(v) for v in values], color=color))

    marks: list[tuple[int, str]] = []
    raw_marks = data.get("marks", [])
    if raw_marks and kind not in ("bar", "line", "stacked"):
        err(at("marks"), "marks は項目の軸のあるグラフ（bar、line、stacked）にだけ使える")
    elif not isinstance(raw_marks, list):
        err(at("marks"), 'marks は [{"at": "7 月", "label": "新プラン開始"}] の形にする')
    else:
        for item in raw_marks:
            if not isinstance(item, dict) or set(item) - {"at", "label"} or not isinstance(item.get("label"), str):
                err(at("marks"), 'marks の要素は {"at": 項目の名前, "label": "文"} の形にする')
                continue
            name = _label(item.get("at")) if isinstance(item.get("at"), (str, int, float)) else None
            if name not in categories:
                err(at("marks"), f"marks の at「{item.get('at')}」が categories にない")
                continue
            marks.append((categories.index(name), item["label"]))

    names = [s.name for s in series]

    def series_named(key: str, wanted) -> list[int]:
        """Indexes of the series a list names; each name must be a series."""
        if not isinstance(wanted, list) or not wanted or not all(isinstance(w, (str, int, float)) and not isinstance(w, bool) for w in wanted):
            err(at(key), f'{key} は系列の名前を並べる（["売上"] の形）')
            return []
        found = []
        for name in (_label(w) for w in wanted):
            if name not in names:
                hint = "、".join(f"「{n}」" for n in names if n)
                err(at(key), f"{key} の「{name}」という系列がない（{hint or '系列に name を付ける'}）", "BAD_VALUE")
            elif names.index(name) not in found:
                found.append(names.index(name))
        return found

    raw_labels = data.get("labels", False)
    labeled: set[int] = set()
    if isinstance(raw_labels, bool):
        labeled = set(range(len(series))) if raw_labels else set()
    elif isinstance(raw_labels, list) and kind != "pie":
        labeled = set(series_named("labels", raw_labels))
    else:
        err(at("labels"), "labels は true か false にする" + ("" if kind == "pie" else "か、値を書く系列の名前を並べる（[\"売上\"]）"))

    highlight: list[int] = []
    if "highlight" in data:
        if kind == "pie":
            err(at("highlight"), "円グラフに highlight は使えない（系列が 1 つなので、強調する切れは棒グラフで見せる）")
        else:
            highlight = series_named("highlight", data["highlight"])

    legend = data.get("legend", "auto")
    if legend not in LEGENDS:
        err(at("legend"), f"legend は {', '.join(LEGENDS)} のどれか（いまは {legend!r}）", "BAD_VALUE")
        legend = "auto"
    elif kind == "pie" and legend != "auto":
        err(at("legend"), "円グラフは切れに名前を書くので、legend は使わない")
        legend = "auto"

    alt = data.get("alt", "")
    if "alt" in data and not (isinstance(alt, str) and alt.strip()):
        err(at("alt"), "alt はグラフを言葉で言った文字にする（読み上げや、Office の代替テキストになる）", "BAD_VALUE")
        alt = ""

    if errors:
        raise ChartError(errors)

    chart = Chart(
        kind, texts["title"], categories, series, texts["x_label"], texts["y_label"],
        **flags, labels=bool(labeled), **bounds, marks=marks, decimals=decimals, percent=percent, font_pt=float(font_pt),
        labeled=labeled, highlight=highlight, legend=legend, alt=alt.strip(),
    )
    _check(chart, file, at, series_lines)
    _decide_number_style(chart, file, at)
    _skip_thin_labels(chart, file, at)
    return chart


def _skip_thin_labels(chart: Chart, file: str, at) -> None:
    """A stacked bar's piece too thin for its value leaves the value out (in
    every format, the same pieces), rather than print it over its neighbours."""
    if chart.kind != "stacked" or not chart.labels:
        return
    count = len(chart.categories)
    ups = [sum(v for s in chart.series for v in [s.values[i]] if v is not None and v > 0) for i in range(count)]
    downs = [sum(v for s in chart.series for v in [s.values[i]] if v is not None and v < 0) for i in range(count)]
    high = chart.y_max if chart.y_max is not None else max(ups + [0.0])
    low = chart.y_min if chart.y_min is not None else min(downs + [0.0])
    span = high - low
    if span <= 0:
        return
    room = PLOT_WIDTH_PT if chart.horizontal else PLOT_HEIGHT_PT
    size = chart.font_pt - 2
    for s in sorted(chart.labeled):
        for i, value in enumerate(chart.series[s].values):
            if value is None:
                continue
            need = len(_value_text(chart, value)) * size * 0.62 + 4 if chart.horizontal else size * 1.3
            if abs(value) / span * room < need:
                chart.skipped.add((s, i))
    if chart.skipped:
        chart.notes.append(
            Diagnostic(
                file, at("labels"),
                f"積み上げの薄いところ {len(chart.skipped)} か所は、値のラベルを省いた（文字が収まらない）。値は表やデータで見られる",
                "LABELS_SKIPPED",
            )
        )


def _check(chart: Chart, file: str, at, series_lines: list[int]) -> None:
    errors: list[Diagnostic] = []
    values = [v for s in chart.series for v in s.values if v is not None]
    values += [c for s in chart.series for p in s.points for c in p]
    if chart.kind == "pie":
        if len(chart.series) != 1:
            errors.append(Diagnostic(file, at("series"), "円グラフ（pie）の系列は 1 つにする"))
        elif any(v is None or v < 0 for v in chart.series[0].values) or sum(values) <= 0:
            errors.append(Diagnostic(file, series_lines[0] if series_lines else None, "円グラフの値は 0 以上の数にし、合計を 0 より大きくする"))
        if chart.log:
            errors.append(Diagnostic(file, at("log"), "円グラフに対数の軸はない（log を外す）"))
        if chart.horizontal:
            errors.append(Diagnostic(file, at("horizontal"), "horizontal は棒グラフ（bar、stacked）にだけ使える"))
    if chart.kind in ("line", "scatter") and chart.horizontal:
        errors.append(Diagnostic(file, at("horizontal"), "horizontal は棒グラフ（bar、stacked）にだけ使える"))
    if not values:
        errors.append(Diagnostic(file, at("series"), "値が 1 つもない（すべて null）。描くものがない", "EMPTY_DATA"))
    if chart.log:
        checked = values if chart.kind != "scatter" else [p[1] for s in chart.series for p in s.points]
        if any(v <= 0 for v in checked):
            errors.append(Diagnostic(file, at("log"), "対数の軸（log）には 0 以下の値を置けない"))
        if chart.kind == "stacked":
            errors.append(Diagnostic(file, at("log"), "積み上げ（stacked）に対数の軸は使わない（積んだ高さが読めなくなる）"))
        for key in ("y_min", "y_max"):
            bound = getattr(chart, key)
            if bound is not None and bound <= 0:
                errors.append(Diagnostic(file, at(key), f"対数の軸（log）の {key} は 0 より大きくする"))
    if errors:
        raise ChartError(errors)

    shown = values if chart.kind != "scatter" else [p[1] for s in chart.series for p in s.points]
    if chart.kind == "stacked":
        count = len(chart.categories)
        shown = [sum(v for s in chart.series for v in [s.values[i]] if v is not None and v > 0) for i in range(count)]
        shown += [sum(v for s in chart.series for v in [s.values[i]] if v is not None and v < 0) for i in range(count)]
    outside = [v for v in shown if (chart.y_min is not None and v < chart.y_min) or (chart.y_max is not None and v > chart.y_max)]
    if outside:
        chart.warnings.append(
            Diagnostic(
                file,
                at("y_min") or at("y_max"),
                f"y_min・y_max の範囲の外に値がある（{_number(outside[0])} など {len(outside)} 個）。外の値は切れて描かれる。範囲を広げる",
                "DATA_OUTSIDE_RANGE",
            )
        )

    if chart.kind in ("bar", "stacked") and not chart.log and chart.y_min is not None and chart.y_min > 0:
        # A bar shows its value by its length: cut at y_min, a bar of 98 looks twice one of 94.
        chart.warnings.append(
            Diagnostic(
                file, at("y_min"),
                f"棒グラフの値の軸が {_number(chart.y_min)} から始まっている。棒の長さが値に比例せず、差が実際より大きく見える。"
                "y_min を外して 0 から描くか、差の変化を見せたいなら折れ線（line）にする",
                "AXIS_NOT_FROM_ZERO",
            )
        )

    if chart.kind == "pie" and len(chart.categories) > MAX_SLICES:
        chart.warnings.append(
            Diagnostic(file, at("categories"), f"円グラフの切れが {len(chart.categories)} 個ある。{MAX_SLICES} 個までにまとめるか、棒グラフ（bar、horizontal）にする", "TOO_MANY_SLICES")
        )
    if chart.kind != "pie" and len(chart.series) > MAX_SERIES:
        chart.warnings.append(
            Diagnostic(file, at("series"), f"系列が {len(chart.series)} 個あり、色が見分けにくい。{MAX_SERIES} 個までにするか、グラフを分ける", "TOO_MANY_SERIES")
        )
    if values and chart.kind in ("bar", "line") and not chart.log:
        positive = [abs(v) for v in values if v]
        if positive and max(positive) / min(positive) >= 1000:
            chart.warnings.append(
                Diagnostic(file, at("series"), "値の大きさが 1000 倍以上ちがい、小さい値が見えない。倍率を比べるなら \"log\": true で対数の軸に、差の量を見せるならグラフを分ける", "NEEDS_LOG_AXIS")
            )


def _key_line(text: str, key: str) -> int | None:
    match = re.search(r'"' + re.escape(key) + r'"\s*:', text)
    return text.count("\n", 0, match.start()) + 1 if match else None


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _is_point(value) -> bool:
    return isinstance(value, list) and len(value) == 2 and all(_is_number(v) for v in value)


def _label(value) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _did_you_mean(key: str, known) -> str:
    import difflib

    close = difflib.get_close_matches(key, sorted(known), n=1, cutoff=0.6)
    return f"（「{close[0]}」のことなら直す）" if close else f"（使えるのは {', '.join(sorted(known))}）"


def _all_values(chart: Chart, axis: int = 1) -> list[float]:
    if chart.kind == "scatter":
        return [p[axis] for s in chart.series for p in s.points]
    return [v for s in chart.series for v in s.values if v is not None]


def _style_for(values: list[float], decimals: int | None) -> tuple[int, bool, bool]:
    """(places, scientific, rounded) for showing every value of one axis.

    With decimals asked for, that many. Otherwise the fewest places (up to 6)
    that show every value exactly; when that is not enough, three significant
    digits of the smallest value, in scientific notation past 6 places.
    """
    if decimals is not None:
        return decimals, False, False
    exact = next((p for p in range(7) if all(abs(round(v, p) - v) <= 1e-9 * max(1.0, abs(v)) for v in values)), None)
    if exact is not None:
        return exact, False, False
    smallest = min((abs(v) for v in values if v), default=1.0)
    places = max(0, 2 - math.floor(math.log10(smallest)))
    if places > 6:
        return 2, True, True
    return places, False, True


def _decide_number_style(chart: Chart, file: str, at) -> None:
    """How the values are shown, decided once per axis (not per label), and the
    same in the picture, PowerPoint and Excel. A value that is not zero is
    never shown as zero without a warning."""
    values = [v * 100 if chart.percent else v for v in _all_values(chart)]
    chart.places, chart.scientific, rounded = _style_for(values, chart.decimals)
    if chart.percent and chart.scientific:
        # Office has no number format that is both scientific and a percentage
        # (Excel refuses "0.00E+00%" and the workbook will not open), so values
        # that small are shown as fractions in scientific notation, the same in
        # every format, and the note says so.
        chart.percent = False
        values = _all_values(chart)
        chart.places, chart.scientific, rounded = _style_for(values, chart.decimals)
        chart.notes.append(
            Diagnostic(file, at("number"), "値が小さすぎて % では示せないので、割合（1 = 100%）のまま指数表記で示す", "PERCENT_AS_FRACTION")
        )
    if rounded:
        chart.notes.append(
            Diagnostic(file, at("series"), f"値は {'有効数字 3 桁の指数表記' if chart.scientific else f'小数 {chart.places} 桁'}で表示する（細かい桁は丸める）", "VALUES_ROUNDED")
        )
    hidden = [v for v in values if v and float(_formatted(chart, v, scaled=True).replace(",", "").rstrip("%")) == 0]
    if hidden:
        chart.warnings.append(
            Diagnostic(
                file,
                at("number") or at("series"),
                f"0 でない値が 0 と表示される（{hidden[0]:g} など {len(hidden)} 個）。number の decimals を増やすか、単位を変える",
                "VALUES_SHOWN_AS_ZERO",
            )
        )
    if chart.kind == "scatter":
        # The x values are numbers too, on their own axis: their own style.
        chart.x_places, chart.x_scientific, rounded = _style_for(_all_values(chart, axis=0), None)
        if rounded:
            chart.notes.append(Diagnostic(file, at("series"), "横軸の値を丸めて表示する", "VALUES_ROUNDED"))


def _formatted(chart: Chart, value: float, scaled: bool = False) -> str:
    shown = value if scaled or not chart.percent else value * 100
    text = f"{shown:.{chart.places}e}" if chart.scientific else f"{shown:,.{chart.places}f}"
    return text + ("%" if chart.percent else "")


KIND_WORDS = {"bar": "棒グラフ", "line": "折れ線グラフ", "stacked": "積み上げ棒グラフ", "pie": "円グラフ", "scatter": "散布図"}
ALT_LIMIT = 250  # about what a screen reader user hears out before skipping on


def describe(chart: Chart) -> str:
    """The chart in words, for a screen reader and Office's alt text: what it shows
    and, for each series, where it is highest and lowest (a pie: each slice's share).
    The "alt" written in the source wins."""
    if chart.alt:
        return chart.alt
    head = [chart.title] if chart.title else []
    kind = KIND_WORDS[chart.kind]
    if chart.kind == "scatter":
        count = sum(len(s.points) for s in chart.series)
        axes = "と".join(t for t in (chart.x_label, chart.y_label) if t)
        names = "、".join(s.name for s in chart.series if s.name)
        body = [f"{kind}：{axes + 'の関係、' if axes else ''}{names + 'の' if names else ''}{count} 点"]
    else:
        cats = chart.categories
        if chart.kind == "pie":
            values = chart.series[0].values
            total = sum(v for v in values if v)
            shares = "、".join(f"{c} {v / total:.0%}" for c, v in zip(cats, values) if v is not None) if total else "、".join(cats)
            body = [f"{kind}：{shares}"]
        else:
            what = "、".join(cats) if len(cats) <= 8 else f"{cats[0]}〜{cats[-1]}（{len(cats)} 項目）"
            body = [f"{kind}：{what}{'の' + chart.y_label if chart.y_label else ''}"]
            for s in chart.series:
                pairs = [(v, c) for c, v in zip(cats, s.values) if v is not None]
                if not pairs:
                    continue
                high, low = max(pairs), min(pairs)
                name = f"{s.name}は" if s.name and len(chart.series) > 1 else ""
                body.append(f"{name}最大が{high[1]}の {_formatted(chart, high[0])}、最小が{low[1]}の {_formatted(chart, low[0])}")
    text = "。".join(head + body)
    return text if len(text) <= ALT_LIMIT else text[: ALT_LIMIT - 1] + "…"


def _with_alt_svg(svg: str, alt: str, text: str = "") -> str:
    """The picture's SVG with the chart in words: a <title> a screen reader reads,
    and the language of the text, so Japanese is drawn with Japanese glyph shapes."""
    from xml.sax.saxutils import escape

    from .shapes import is_japanese

    japanese = any(is_japanese(ch) for ch in alt + text)
    attrs = ' role="img" aria-labelledby="drawsmith-alt"' + (' xml:lang="ja" lang="ja"' if japanese else "")
    match = re.search(r"<svg\b[^>]*>", svg)
    if match is None:
        return svg
    tag = match.group(0)
    opened = tag[:-1] + attrs + ">"
    title = f'\n<title id="drawsmith-alt">{escape(alt)}</title>'
    return svg[: match.start()] + opened + title + svg[match.end():]


def _number(value: float) -> str:
    if float(value).is_integer() and abs(value) < 1e15:
        return f"{int(value):,}"
    return f"{value:,.6g}"


# ---------------------------------------------------------------- picture


def draw(
    chart: Chart, out_base: Path, formats: tuple[str, ...], fonts: tuple[str, ...], theme: str, deck_colors: dict | None,
    png_scale: float = 1.0,
) -> tuple[list[Path], list[str]]:
    """Write the SVG and PNG asked for (the PNG png_scale times its usual size).
    Returns the files and warnings about the picture."""
    import logging

    import matplotlib
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from matplotlib.ticker import FuncFormatter, NullFormatter

    logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
    colors, hatches = _series_colors(chart, theme, deck_colors)
    text_color = deck_colors["dk1"] if deck_colors else "#262626"
    rc = {
        "font.family": "sans-serif",
        "font.sans-serif": list(fonts) + list(matplotlib.rcParams["font.sans-serif"]),
        "font.size": chart.font_pt,
        "axes.unicode_minus": False,
        "svg.fonttype": "none",  # text stays text when pasted into a document
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.edgecolor": "#808080",
        "axes.titlelocation": "left",
        "axes.titlesize": chart.font_pt + 2,
        "axes.titleweight": "bold",
        "axes.axisbelow": True,
        "grid.color": "#D9D9D9",
        "legend.frameon": False,
        "text.color": text_color,
        "axes.labelcolor": text_color,
        "xtick.color": text_color,
        "ytick.color": text_color,
        "figure.facecolor": deck_colors["lt1"] if deck_colors else "white",
        "axes.facecolor": deck_colors["lt1"] if deck_colors else "white",
    }
    outputs: list[Path] = []
    crowded: list[str] = []
    with matplotlib.rc_context(rc), warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        fig = Figure(figsize=FIGSIZE, layout="constrained")
        FigureCanvasAgg(fig)  # a canvas that can measure text, for placing marks
        ax = fig.subplots()
        if chart.kind == "pie":
            _pie(ax, chart, colors, hatches)
        elif chart.kind == "scatter":
            _scatter(ax, chart, colors)
        elif chart.kind == "line":
            _line(ax, chart, colors)
        else:
            _bars(ax, chart, colors, hatches)
        if chart.title:
            ax.set_title(chart.title)
        if chart.kind != "pie":
            value_axis = ax.xaxis if chart.horizontal else ax.yaxis
            if chart.log:
                (ax.set_xscale if chart.horizontal else ax.set_yscale)("log")
                value_axis.set_minor_formatter(NullFormatter())
            value_axis.set_major_formatter(FuncFormatter(lambda v, _: f"{v * 100:,.10g}%" if chart.percent else _number(v)))
            ax.grid(True, axis="x" if chart.horizontal else "y")
            if chart.kind == "scatter":
                ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: _number(v)))
                ax.grid(True, axis="both")
            x_label, y_label = chart.x_label, chart.y_label
            if chart.horizontal:
                x_label, y_label = y_label, x_label  # the value axis is across
            ax.set_xlabel(x_label)
            ax.set_ylabel(y_label)
            if chart.y_min is not None or chart.y_max is not None:
                (ax.set_xlim if chart.horizontal else ax.set_ylim)(chart.y_min, chart.y_max)
            for index, label in chart.marks:
                if not _mark(fig, ax, chart, index, label):
                    crowded.append(label)
            _legend(fig, ax, chart)
        clashes = _text_clashes(fig, ax, chart)
        # What was checked is what is saved: the layout is not worked out again.
        fig.set_layout_engine("none")
        clashes += _collapsed(fig, ax)
        clashes += _indistinct_highlight(chart, theme, deck_colors)
        for fmt in ("svg", "png"):
            if fmt in formats:
                path = out_base.parent / f"{out_base.name}.{fmt}"
                fig.savefig(path, format=fmt, dpi=PNG_DPI * png_scale if fmt == "png" else PNG_DPI)
                if fmt == "svg":
                    path.write_text(_with_alt_svg(path.read_text(encoding="utf-8"), describe(chart), " ".join([chart.title, chart.x_label, chart.y_label, *chart.categories, *(s.name for s in chart.series)])), encoding="utf-8")
                outputs.append(path)
    notes = [
        ("MARK_CROWDED", f"印「{label}」の見出しを、ほかの文字や線にかからない場所に置けなかった（見出しを短くするか、値のラベルを外す）")
        for label in crowded
    ]
    notes += clashes
    seen: set[str] = set()
    for warning in caught:
        message = str(warning.message)
        if message in seen:
            continue
        seen.add(message)
        if "Glyph" in message and "missing" in message:
            notes.append(("GLYPH_MISSING", f"フォントにない文字がある（□ で表示される）: {message}"))
        else:
            notes.append(("ENGINE_WARNING", f"matplotlib の警告: {message}"))
    return outputs, notes


def _mark(fig, ax, chart: Chart, index: int, label: str) -> bool:
    """A dashed line across the chart at the category, and its label where it
    covers no other text or line: inside the top or bottom edge, on either side
    of the line. Returns False when every place is taken (the first is used)."""
    style = {"fontsize": chart.font_pt - 2, "color": "#595959", "textcoords": "offset points"}
    if chart.horizontal:
        ax.axhline(index, color="#808080", linestyle="--", linewidth=1, zorder=0.5)
        places = [((1, index), ("axes fraction", "data"), "right", "bottom", (0, 3)),
                  ((1, index), ("axes fraction", "data"), "right", "top", (0, -3)),
                  ((0, index), ("axes fraction", "data"), "left", "bottom", (4, 3)),
                  ((0, index), ("axes fraction", "data"), "left", "top", (4, -3))]
    else:
        ax.axvline(index, color="#808080", linestyle="--", linewidth=1, zorder=0.5)
        places = [((index, 1), ("data", "axes fraction"), "left", "top", (4, -2)),
                  ((index, 1), ("data", "axes fraction"), "right", "top", (-4, -2)),
                  ((index, 0), ("data", "axes fraction"), "left", "bottom", (4, 4)),
                  ((index, 0), ("data", "axes fraction"), "right", "bottom", (-4, 4))]
    # A real draw: without it, a title's extent is not laid out yet (it measures as zero wide).
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    taken = [t.get_window_extent(renderer) for t in ax.texts if t.get_text()]
    taken += [p.get_window_extent(renderer) for p in ax.patches]
    lines = [line for line in ax.lines if line.get_linestyle() != "--"]
    first = None
    for xy, coords, ha, va, offset in places:
        text = ax.annotate(label, xy, xycoords=coords, ha=ha, va=va, xytext=offset, **style)
        box = text.get_window_extent(renderer).expanded(1.05, 1.15)
        clear = not any(box.overlaps(other) for other in taken) and not any(
            box.count_contains(line.get_transform().transform(line.get_xydata())) for line in lines
        ) and not _crosses_lines(box, lines)
        if clear:
            if first is not None:
                first.remove()
            return True
        if first is None:
            first = text
        else:
            text.remove()
    return False


def _text_clashes(fig, ax, chart: Chart) -> list[tuple[str, str]]:
    """Text drawn over other text, measured on the drawn chart: tick labels
    against each other, and every other piece of text (values, pie labels,
    titles, legend) against everything. Font size alone cannot tell this: twenty
    long category names are all 12 pt and still unreadable on top of each other."""
    # A real draw: without it, a title's extent is not laid out yet (it measures as zero wide).
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()

    def boxes(texts):
        return [
            (t.get_text(), t.get_window_extent(renderer).shrunk(0.96, 0.9))
            for t in texts
            if t.get_visible() and t.get_text().strip()
        ]

    notes: list[tuple[str, str]] = []
    # Text running off the figure is cut off in the picture.
    whole = fig.bbox
    legend = ax.get_legend()
    legend_texts = legend.get_texts() if legend is not None else []
    for text in [*_titles(ax), ax.xaxis.label, ax.yaxis.label, *ax.texts, *legend_texts, *_shown_ticks(ax, "x"), *_shown_ticks(ax, "y")]:
        if not text.get_visible() or not text.get_text().strip():
            continue
        box = text.get_window_extent(renderer)
        if box.x0 < whole.x0 - 1 or box.x1 > whole.x1 + 1 or box.y0 < whole.y0 - 1 or box.y1 > whole.y1 + 1:
            notes.append(("TEXT_CLIPPED", f"文字「{text.get_text()[:30]}」が図の外にはみ出して切れる（短くするか、改行を入れる）"))
    ticks = {"x": boxes(_shown_ticks(ax, "x")), "y": boxes(_shown_ticks(ax, "y"))}
    for axis, labels in ticks.items():
        crowded = sum(1 for (_, a), (_, b) in zip(labels, labels[1:]) if a.overlaps(b))
        if not crowded:
            continue
        categories = chart.kind in ("bar", "line", "stacked") and (axis == "y") == chart.horizontal
        if categories and not chart.horizontal:
            fix = "horizontal: true（横向きの棒）にするか、項目を減らす・名前を短くする"
        elif categories:
            fix = "項目を減らすか、グラフを分ける"
        else:
            fix = "y_min・y_max で範囲を決めるか、値の桁を単位でまとめる（千円 → 百万円など）"
        notes.append(("TEXT_OVERLAP", f"{'横' if axis == 'x' else '縦'}軸の目盛りの文字が {crowded} か所で重なっている。{fix}"))
    others = boxes(ax.texts) + boxes([*_titles(ax), ax.xaxis.label, ax.yaxis.label])
    legend = ax.get_legend()
    if legend is not None:
        others += boxes(legend.get_texts())
    every_tick = ticks["x"] + ticks["y"]
    seen: set[tuple[str, str]] = set()
    for n, (text, box) in enumerate(others):
        for other, other_box in others[:n] + every_tick:
            if box.overlaps(other_box) and (other, text) not in seen:
                seen.add((text, other))
                notes.append(("TEXT_OVERLAP", f"文字「{text}」と「{other}」が重なっている（値のラベルを外す、系列や項目を減らす、名前を短くする）"))
    if chart.kind == "line":
        notes += _lines_over_values(ax, renderer)
    return notes


def _lines_over_values(ax, renderer) -> list[tuple[str, str]]:
    """Value labels a line runs through, measured on the drawn chart: where the
    lines crowd together no side of a point is clear, and such a label is unreadable."""
    import numpy as np

    # Named by series and category where the label says which (a bare 122 repeats across series).
    labels = [(f"{t.drawsmith_name}の「{t.get_text()}」" if getattr(t, "drawsmith_name", None) else f"「{t.get_text()}」", t.get_window_extent(renderer).shrunk(0.8, 0.6))
              for t in ax.texts if t.get_visible() and t.get_text().strip()]
    paths = []
    for line in ax.get_lines():
        xy = ax.transData.transform(np.column_stack(line.get_data()).astype(float))
        paths.append(xy[~np.isnan(xy).any(axis=1)])
    hit = []
    for text, box in labels:
        for xy in paths:
            if any(_segment_in_box(p, q, box) for p, q in zip(xy, xy[1:])):
                hit.append(text)
                break
    if not hit:
        return []
    shown = "、".join(hit[:5]) + (f" ほか {len(hit) - 5} 個" if len(hit) > 5 else "")
    return [("LINE_OVER_TEXT", f"値のラベル {shown} に線がかかっている（線が混み合っていて、どちら側にも置けない。"
             "値は一部の系列だけに付ける〈\"labels\": [\"系列の名前\"]〉か、系列を減らす）")]


def _segment_in_box(p, q, box) -> bool:
    """Whether the segment from p to q passes through the box (sampled)."""
    for k in range(0, 41):
        t = k / 40
        x, y = p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t
        if box.x0 <= x <= box.x1 and box.y0 <= y <= box.y1:
            return True
    return False


def _titles(ax) -> list:
    """The axes' three title slots: a left-aligned title (as here) is not ax.title."""
    return [t for t in (getattr(ax, "_left_title", None), ax.title, getattr(ax, "_right_title", None)) if t is not None]


def _shown_ticks(ax, axis: str) -> list:
    """Tick labels that are drawn: matplotlib also keeps labels for ticks
    outside the view, which are never drawn and must not count as cut off."""
    low, high = sorted(ax.get_xlim() if axis == "x" else ax.get_ylim())
    labels = ax.get_xticklabels() if axis == "x" else ax.get_yticklabels()
    index = 0 if axis == "x" else 1
    span = (high - low) or 1.0
    return [t for t in labels if low - span * 1e-9 <= t.get_position()[index] <= high + span * 1e-9]


def _crosses_lines(box, lines) -> bool:
    """Whether any segment of the lines passes through the box (points may lie outside it)."""
    from matplotlib.path import Path as MplPath

    for line in lines:
        points = line.get_transform().transform(line.get_xydata())
        if MplPath(points).intersects_bbox(box, filled=False):
            return True
    return False


def _legend(fig, ax, chart: Chart) -> None:
    """The legend where it was asked for: right of the plot (the default with
    two or more series), in a row above or below it, or none."""
    from matplotlib.transforms import offset_copy

    place = _legend_place(chart, office=False)
    if place is None:
        return
    if place == "right":
        ax.legend(loc="center left", bbox_to_anchor=(1.0, 0.5))
        return
    fig.canvas.draw()  # the plot as laid out without the legend
    renderer = fig.canvas.get_renderer()
    points = 72 / fig.dpi
    # Below the tick labels and the axis title, at a distance in points, which
    # does not change when the layout resizes the plot.
    below = (ax.bbox.y0 - ax.xaxis.get_tightbbox(renderer).y0) * points
    count = len(chart.series)
    # The legend stays within the plot's width, in as few rows as that allows
    # (rows of even length). Wider, it would reach past the figure, and the
    # layout, making room for it, would shrink the plot until it collapsed.
    for rows in range(1, count + 1):
        columns = math.ceil(count / rows)
        if place == "top":
            legend = ax.legend(
                loc="lower left", bbox_to_anchor=(0, 1), bbox_transform=offset_copy(ax.transAxes, fig=fig, y=4, units="points"),
                ncol=columns, borderaxespad=0, handlelength=1.4, columnspacing=1.2,
            )
        else:
            legend = ax.legend(
                loc="upper center", bbox_to_anchor=(0.5, 0), bbox_transform=offset_copy(ax.transAxes, fig=fig, y=-(below + 6), units="points"),
                ncol=columns, borderaxespad=0, handlelength=1.4, columnspacing=1.2,
            )
        if legend.get_window_extent(renderer).width <= ax.bbox.width or columns == 1:
            break
        legend.remove()
    if place == "top":
        # The title moves up over the legend (a blank one keeps the room when there is no title).
        ax.set_title(chart.title or " ", pad=legend.get_window_extent(renderer).height * points + 10)


def _collapsed(fig, ax) -> list[tuple[str, str]]:
    """The plot squeezed to a sliver by what is around it (legend, long names)."""
    wide = ax.bbox.width / fig.bbox.width
    high = ax.bbox.height / fig.bbox.height
    if wide >= 0.3 and high >= 0.3:
        return []
    side = "幅" if wide < 0.3 else "高さ"
    return [(
        "LAYOUT_COLLAPSED",
        f"グラフの本体が、図の{side}の {min(wide, high):.0%} に縮んでいる（凡例・項目の名前・見出しが場所を取りすぎている）。"
        "名前を短くするか、legend を変えるか、系列や項目を減らす",
    )]


def _indistinct_highlight(chart: Chart, theme: str, deck_colors: dict | None) -> list[tuple[str, str]]:
    """More highlighted series than the palette has colours that stand apart from grey."""
    if not chart.highlight or (theme == "mono" and not deck_colors):
        return []
    vivid = _vivid(_colors(theme, deck_colors)[0])
    own = sum(1 for i in chart.highlight if chart.series[i].color)
    if len(chart.highlight) - own <= len(vivid):
        return []
    return [(
        "HIGHLIGHT_INDISTINCT",
        f"強調する系列が {len(chart.highlight)} つあるが、色の並びで灰色と見分けられる色は {len(vivid)} つしかない。"
        "強調を減らすか、系列に color を書く",
    )]


def _vivid(palette) -> list[int]:
    """Indexes of the palette's colours that do not pass for grey (a theme's
    accents often include one): highlighted series take these, in order."""
    import colorsys

    found = []
    for index, color in enumerate(palette):
        r, g, b = (int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))
        _, lightness, saturation = colorsys.rgb_to_hls(r, g, b)
        if saturation * (1 - abs(2 * lightness - 1)) >= 0.2:  # chroma: how far from grey
            found.append(index)
    return found or [0]


def _ink(fill: str) -> str:
    """Light or dark text, whichever has more contrast on the fill (WCAG luminance)."""
    def luminance(color: str) -> float:
        parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    on = luminance(fill)
    light = (luminance(INK_LIGHT) + 0.05) / (on + 0.05)
    dark = (on + 0.05) / (luminance(INK_DARK) + 0.05)
    return INK_LIGHT if light > dark else INK_DARK


def _legend_place(chart: Chart, office: bool) -> str | None:
    """"top", "bottom", "right" or None. By default the picture puts it on the
    right and Office below, with two or more series (a pie names its slices)."""
    if chart.kind == "pie":
        return "right" if office else None
    if chart.legend == "none":
        return None
    if chart.legend == "auto":
        return ("bottom" if office else "right") if len(chart.series) > 1 else None
    return chart.legend


def _colors(theme: str, deck_colors: dict | None) -> tuple[tuple[str, ...], tuple[str, ...]]:
    if deck_colors:
        return tuple(deck_colors[f"accent{i}"] for i in range(1, 7)), ("",) * 6
    if theme == "mono":
        return MONO_COLORS, MONO_HATCHES
    return DEFAULT_COLORS, ("",) * 6


def _series_colors(chart: Chart, theme: str, deck_colors: dict | None) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Each series' colour (and hatch): the palette in turn; with highlight, the
    highlighted series take the palette's first colours and the others grey;
    a colour written on a series wins."""
    palette, hatches = _colors(theme, deck_colors)
    return _paint(chart, palette, hatches, mono=theme == "mono" and not deck_colors)


def _paint(chart: Chart, palette, hatches=("",), mono: bool = False) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """_series_colors with the palette given: also used for the colours a theme
    shows in Office when none are written."""
    if chart.kind == "pie" or (not chart.highlight and not any(s.color for s in chart.series)):
        return tuple(_pick(palette, i) for i in range(max(len(chart.series), len(palette)))), tuple(hatches)
    vivid = _vivid(palette)
    colors, marks = [], []
    for index, series in enumerate(chart.series):
        if chart.highlight:
            rank = chart.highlight.index(index) if index in chart.highlight else None
            if mono:
                color = _pick(MONO_HIGHLIGHT, rank) if rank is not None else MONO_GREY
            else:
                color = palette[_pick(vivid, rank)] if rank is not None else GREY
            hatch = ""
        else:
            color, hatch = _pick(palette, index), _pick(hatches, index)
        colors.append(series.color or color)
        marks.append(hatch)
    return tuple(colors), tuple(marks)


def _pick(sequence, index: int):
    return sequence[index % len(sequence)]


def _bars(ax, chart: Chart, colors, hatches) -> None:
    count = len(chart.categories)
    positions = list(range(count))
    stacked = chart.kind == "stacked"
    width = 0.7 if stacked else 0.8 / len(chart.series)
    up = [0.0] * count
    down = [0.0] * count
    plot = ax.barh if chart.horizontal else ax.bar
    for index, series in enumerate(chart.series):
        values = [0.0 if v is None else v for v in series.values]
        if stacked:
            base = [down[i] if v < 0 else up[i] for i, v in enumerate(values)]
            where = positions
        else:
            base = None
            where = [p - 0.4 + width * (index + 0.5) for p in positions]
        # A second round of colours gets a hatch, so it is not taken for the first.
        hatch = _pick(hatches, index) or ("//" if index >= len(colors) and not chart.highlight else "")
        kwargs = {"color": _pick(colors, index), "hatch": hatch, "edgecolor": "white" if not hatch else "#404040", "linewidth": 0.6}
        if chart.horizontal:
            bars = plot(where, values, height=width, left=base, label=series.name, **kwargs)
        else:
            bars = plot(where, values, width=width, bottom=base, label=series.name, **kwargs)
        if stacked:
            for i, v in enumerate(values):
                if v < 0:
                    down[i] += v
                else:
                    up[i] += v
        if chart.shows_label(index) or any(chart.shows_label(index, i) for i in range(count)):
            shown = ["" if v is None or not chart.shows_label(index, i) else _value_text(chart, v) for i, v in enumerate(series.values)]
            texts = ax.bar_label(bars, labels=shown, label_type="center" if stacked else "edge", padding=0 if stacked else 2, fontsize=chart.font_pt - 2)
            for text in texts:
                if stacked and not chart.marks:
                    text.set_color(_ink(_pick(colors, index)))  # on the piece's fill
                _over_marks(chart, text)
    if chart.horizontal:
        ax.set_yticks(positions, chart.categories)
        ax.invert_yaxis()  # first category on top, as it reads in the source
    else:
        ax.set_xticks(positions, chart.categories)


def _over_marks(chart: Chart, text) -> None:
    """A value label stays readable where a mark's dashed line runs through
    its category: the label gets a background that covers the line."""
    if chart.marks:
        text.set_bbox({"facecolor": "white", "edgecolor": "none", "pad": 1.0, "alpha": 0.9})
        text.set_zorder(1)  # above the mark's line (0.5), under the data line (2): it covers only the mark


def _line(ax, chart: Chart, colors) -> None:
    positions = list(range(len(chart.categories)))
    styles = ("-", "--", ":", "-.")
    markers = ("o", "s", "^", "D", "v", "P")
    for index, series in enumerate(chart.series):
        values = [math.nan if v is None else v for v in series.values]
        faded = bool(chart.highlight) and index not in chart.highlight
        ax.plot(
            positions, values, color=_pick(colors, index), marker=_pick(markers, index),
            linestyle="-" if chart.highlight else styles[(index // len(colors)) % len(styles)],
            linewidth=1.5 if faded else 2.5 if chart.highlight else 2, label=series.name, zorder=2 if faded else 3,
        )
        if chart.shows_label(index):
            for n, (x, v, side) in enumerate(zip(positions, series.values, line_label_sides(chart, index))):
                if v is not None:
                    offset, ha, va = _SIDE_PLACE[side]
                    label = ax.annotate(_value_text(chart, v), (x, v), textcoords="offset points", xytext=offset,
                                        ha=ha, va=va, fontsize=chart.font_pt - 2)
                    label.drawsmith_name = f"{series.name}・{chart.categories[n]}" if n < len(chart.categories) else series.name  # for warnings, not the SVG
                    _over_marks(chart, label)
    ax.set_xticks(positions, chart.categories)


# Where a line chart's value label sits beside its point, by Office's own names
# (dLblPos): above, below, right, left. The picture places it the same way.
_SIDE_PLACE = {"t": ((0, 7), "center", "bottom"), "b": ((0, -7), "center", "top"),
               "r": ((7, 0), "left", "center"), "l": ((-7, 0), "right", "center")}
_LABEL_GAP = 7.0  # points between the point and its label
# The plot area of a line chart with a legend on top, in points, as the 8 x 4.5
# inch picture draws it (measured): where a line runs past a label depends on its slope.
_LABEL_PLOT = (505.0, 255.0)


def line_label_sides(chart: Chart, index: int, office: bool = False) -> list[str | None]:
    """Where each value label of a line goes so the line does not run through it:
    the first of above, below, right, left (below first in a valley) that neither
    line to a neighbouring point crosses, and never below the plot. Worked out from
    the values on a plot of the picture's size, on the value axis each format draws:
    the picture's spans the values; Office's (office=True) starts from 0 unless the
    values lie close together, so its lines are flatter and its labels sit otherwise."""
    return _place_line_labels(chart, office)[index]


def _place_line_labels(chart: Chart, office: bool) -> list[list[str | None]]:
    """Every series' label sides at once, the series in order: a label keeps off
    its own line, the other series' lines and points, and the labels placed before it."""
    known = [v for s in chart.series for v in s.values if v is not None]
    if not known:
        return [[None] * len(s.values) for s in chart.series]
    low = chart.y_min if chart.y_min is not None else min(known)
    high = chart.y_max if chart.y_max is not None else max(known)
    if office and not chart.log:
        # Office's automatic axis: from 0 when the values' spread is a sixth of the
        # largest or more (all positive), to 0 likewise when all are negative.
        if chart.y_min is None and min(known) >= 0 and max(known) - min(known) >= max(known) / 6:
            low = 0.0
        if chart.y_max is None and max(known) <= 0 and max(known) - min(known) >= -min(known) / 6:
            high = 0.0
    if chart.log and low > 0 and high > 0:
        scale = lambda v: math.log10(v) if v and v > 0 else math.log10(low)  # noqa: E731
        low, high = math.log10(low), math.log10(high)
    else:
        scale = lambda v: v  # noqa: E731
    span = (high - low) or 1.0
    count = max((len(s.values) for s in chart.series), default=1)
    step = _LABEL_PLOT[0] / max(1, count)

    def at(values: list, i: int) -> tuple[float, float] | None:
        if not 0 <= i < len(values) or values[i] is None:
            return None
        return i * step, (scale(values[i]) - low) / span * _LABEL_PLOT[1]

    size = chart.font_pt - 2
    marker = 3.0  # half a point's marker
    placed: list[tuple[float, float, float, float]] = []  # labels already put down
    every: list[list[str | None]] = []
    for index, series in enumerate(chart.series):
        values = series.values
        sides: list[str | None] = []
        shown = chart.shows_label(index)
        for i, value in enumerate(values):
            point = at(values, i)
            if value is None or point is None or not shown:
                sides.append(None)
                continue
            x, y = point
            near = [q for q in (at(values, i - 1), at(values, i + 1)) if q is not None]
            # The other series' lines and points around this one: a label on them is as unreadable.
            lines, points = [], []
            for other_index, other in enumerate(chart.series):
                if other_index == index:
                    continue
                around = [at(other.values, j) for j in (i - 1, i, i + 1)]
                lines += [(p, q) for p, q in zip(around, around[1:]) if p is not None and q is not None]
                points += [p for p in around if p is not None]
            w, h = len(_value_text(chart, value)) * size * 0.6, size * 1.2
            boxes = {
                "t": (x - w / 2, y + _LABEL_GAP, x + w / 2, y + _LABEL_GAP + h),
                "b": (x - w / 2, y - _LABEL_GAP - h, x + w / 2, y - _LABEL_GAP),
                "r": (x + _LABEL_GAP, y - h / 2, x + _LABEL_GAP + w, y + h / 2),
                "l": (x - _LABEL_GAP - w, y - h / 2, x - _LABEL_GAP, y + h / 2),
            }
            valley = bool(near) and all(ny > y for _, ny in near)
            order = ("b", "t", "r", "l") if valley else ("t", "b", "r", "l")
            # Below the plot is the axis and its category names: a label is not put there.
            floor = -0.05 * _LABEL_PLOT[1]

            def cost(box) -> int:
                hits = sum(_crosses((x, y), q, box) for q in near)
                hits += sum(_crosses(p, q, box) for p, q in lines)
                hits += sum(1 for px, py in points if box[0] - marker <= px <= box[2] + marker and box[1] - marker <= py <= box[3] + marker)
                hits += sum(1 for b in placed if b[0] < box[2] and box[0] < b[2] and b[1] < box[3] and box[1] < b[3])
                return hits + (2 if box[1] < floor else 0)

            crossed = {side: cost(box) for side, box in boxes.items()}
            side = min(order, key=lambda s: (crossed[s], order.index(s)))
            sides.append(side)
            placed.append(boxes[side])
        every.append(sides)
    return every


def _crosses(p: tuple[float, float], q: tuple[float, float], box: tuple[float, float, float, float]) -> bool:
    """Whether the line from p to q runs through the box (sampled along its length)."""
    x0, y0, x1, y1 = box
    for k in range(1, 41):
        t = k / 40
        x, y = p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t
        if x0 <= x <= x1 and y0 <= y <= y1:
            return True
    return False


def _scatter(ax, chart: Chart, colors) -> None:
    markers = ("o", "s", "^", "D", "v", "P")
    for index, series in enumerate(chart.series):
        xs = [p[0] for p in series.points]
        ys = [p[1] for p in series.points]
        faded = bool(chart.highlight) and index not in chart.highlight
        ax.scatter(xs, ys, color=_pick(colors, index), marker=_pick(markers, index), label=series.name, s=36, zorder=2 if faded else 3)
        if chart.shows_label(index):
            for x, y in series.points:
                ax.annotate(_value_text(chart, y), (x, y), textcoords="offset points", xytext=(0, 7), ha="center", fontsize=chart.font_pt - 2)


def _pie(ax, chart: Chart, colors, hatches) -> None:
    values = [v or 0.0 for v in chart.series[0].values]
    wedges, _, *percents = ax.pie(
        values,
        labels=chart.categories,
        colors=[_pick(colors, i) for i in range(len(values))],
        startangle=90,
        counterclock=False,
        autopct="%1.0f%%" if chart.labels else None,
        wedgeprops={"edgecolor": "white", "linewidth": 1},
    )
    # Hatches set wedge by wedge: pie(hatch=...) only came in matplotlib 3.7.
    for index, wedge in enumerate(wedges):
        wedge.set_hatch(_pick(hatches, index))
    for index, text in enumerate(percents[0] if percents else []):
        text.set_color(_ink(_pick(colors, index)))  # the percentage sits on its slice
    ax.set_aspect("equal")


# ---------------------------------------------------------------- PowerPoint


def write_pptx(chart: Chart, path: Path, title: str, template: str | None, theme: str, deck_colors: dict | None = None) -> None:
    """One 16:9 slide holding the chart as a PowerPoint chart.

    Colours: from a deck (the template), none are written, so the deck's theme
    colours the chart; from a colour file (no template), the colours are
    written, since a new deck has its own theme; white-and-black writes greys."""
    from pptx import Presentation
    from pptx.util import Emu, Pt

    from .pptx_out import MARGIN, SLIDE_H, SLIDE_W, _blank_layout, _from_template

    if template:
        prs = _from_template(Path(template))
    else:
        prs = Presentation()
        prs.slide_width, prs.slide_height = SLIDE_W, SLIDE_H
    width, height = prs.slide_width, prs.slide_height
    slide = prs.slides.add_slide(_blank_layout(prs))
    for placeholder in list(slide.placeholders):
        placeholder._element.getparent().remove(placeholder._element)
    kind, data = _pptx_data(chart)
    frame = slide.shapes.add_chart(kind, Emu(MARGIN), Emu(MARGIN), Emu(width - 2 * MARGIN), Emu(height - 2 * MARGIN), data)
    frame.name = f"グラフ: {title}"
    frame._element.nvGraphicFramePr.cNvPr.set("descr", describe(chart))  # alt text: Office's checker asks for it
    native = frame.chart
    # Readable on a slide (14 pt for the picture's 12), and larger with font_size;
    # the font itself is the deck's.
    native.font.size = Pt(round(chart.font_pt * 14 / FONT_PT))
    _common_native(native, chart)
    if theme == "mono":
        fills = _series_colors(chart, "mono", None)[0]
    elif deck_colors and not template:
        fills = _series_colors(chart, theme, deck_colors)[0]
    else:  # the theme's own colours: the deck's, or a new file's
        fills = _paint(chart, tuple(deck_colors[f"accent{i}"] for i in range(1, 7)) if deck_colors else OFFICE_THEME)[0]
    _label_ink_pptx(native, chart, fills, written=theme == "mono" or bool(deck_colors and not template))
    if theme == "mono":
        _fill_series_pptx(native, chart, _series_colors(chart, "mono", None)[0])
    elif deck_colors and not template:
        _fill_series_pptx(native, chart, _series_colors(chart, theme, deck_colors)[0])
    elif chart.highlight or any(s.color for s in chart.series):
        _theme_series_pptx(native, chart, deck_colors)
    prs.save(str(path))


def _text_kept_data():
    """python-pptx's chart data classes, writing the embedded workbook with text kept as text.

    The workbook inside a PowerPoint chart is written by XlsxWriter, which by
    default turns a string starting with "=" into a formula and one that looks
    like a URL into a link: a category named "=1+1" would become a calculation
    when the chart's data is opened in Excel. The .xlsx output keeps such text
    as text (_text_cell); this keeps the .pptx the same.
    """
    from contextlib import contextmanager

    from pptx.chart.data import CategoryChartData, XyChartData
    from pptx.chart.xlsx import CategoryWorkbookWriter, XyWorkbookWriter
    from xlsxwriter import Workbook

    def text_only(writer):
        class Writer(writer):
            @contextmanager
            def _open_worksheet(self, xlsx_file):
                workbook = Workbook(xlsx_file, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False})
                worksheet = workbook.add_worksheet()
                yield workbook, worksheet
                workbook.close()

        return Writer

    category_writer, xy_writer = text_only(CategoryWorkbookWriter), text_only(XyWorkbookWriter)

    class Category(CategoryChartData):
        @property
        def _workbook_writer(self):
            return category_writer(self)

    class Xy(XyChartData):
        @property
        def _workbook_writer(self):
            return xy_writer(self)

    return Category, Xy


def _pptx_data(chart: Chart):
    from pptx.enum.chart import XL_CHART_TYPE as T

    CategoryChartData, XyChartData = _text_kept_data()

    if chart.kind == "scatter":
        data = XyChartData()
        for series in chart.series:
            target = data.add_series(series.name or "系列 1")
            for x, y in series.points:
                target.add_data_point(x, y)
        return T.XY_SCATTER, data
    data = CategoryChartData()
    data.categories = chart.categories
    for series in chart.series:
        data.add_series(series.name or "系列 1", series.values)
    kind = {
        ("bar", False): T.COLUMN_CLUSTERED,
        ("bar", True): T.BAR_CLUSTERED,
        ("stacked", False): T.COLUMN_STACKED,
        ("stacked", True): T.BAR_STACKED,
        ("line", False): T.LINE_MARKERS,
        ("pie", False): T.PIE,
    }[(chart.kind, chart.horizontal)]
    return kind, data


def _common_native(native, chart: Chart) -> None:
    """Title, axis titles, legend, labels and log axis: the same for slides and sheets."""
    from pptx.enum.chart import XL_LEGEND_POSITION

    if chart.title:
        native.has_title = True
        native.chart_title.text_frame.text = chart.title
    else:
        native.has_title = False
    place = _legend_place(chart, office=True)
    native.has_legend = place is not None
    if place is not None:
        native.legend.position = {"top": XL_LEGEND_POSITION.TOP, "bottom": XL_LEGEND_POSITION.BOTTOM, "right": XL_LEGEND_POSITION.RIGHT}[place]
        native.legend.include_in_layout = False
    if chart.kind == "pie":
        native.plots[0].vary_by_categories = True
        if chart.labels:
            plot = native.plots[0]
            plot.has_data_labels = True
            plot.data_labels.show_percentage = True
            plot.data_labels.show_value = False
            plot.data_labels.number_format = "0%"
            plot.data_labels.number_format_is_linked = False
        return
    native.plots[0].vary_by_categories = False
    if chart.labels and chart.kind == "scatter":
        _scatter_labels(native, chart)
    elif chart.labels:
        _series_labels_pptx(native, chart)
    category_axis = native.category_axis
    value_axis = native.value_axis
    for axis, label in ((category_axis, chart.x_label), (value_axis, chart.y_label)):
        if label:
            axis.has_title = True
            axis.axis_title.text_frame.text = label
    value_axis.has_major_gridlines = True
    # Bare gridlines come out black; light grey from the theme's background, so
    # it suits whatever deck the chart is pasted into.
    from pptx.enum.dml import MSO_THEME_COLOR

    grid = value_axis.major_gridlines.format.line
    grid.color.theme_color = MSO_THEME_COLOR.BACKGROUND_1
    grid.color.brightness = -0.15
    value_axis.tick_labels.number_format = _axis_format(chart)
    value_axis.tick_labels.number_format_is_linked = False
    if chart.kind == "scatter":
        category_axis.tick_labels.number_format = _axis_format(chart, axis=0)
        category_axis.tick_labels.number_format_is_linked = False
    if chart.log:
        _log_axis(value_axis._element)
    if chart.horizontal:
        # Office lists bar categories from the bottom up; the source (and the
        # picture) reads from the top. The value axis then crosses at the last
        # category, which is now at the bottom (python-pptx's crosses leaves
        # the XML as it was, so it is written directly).
        from pptx.oxml.ns import qn

        category_axis.reverse_order = True
        value_axis._element.find(qn("c:crosses")).set("val", "max")
    if chart.y_min is not None:
        value_axis.minimum_scale = chart.y_min
    if chart.y_max is not None:
        value_axis.maximum_scale = chart.y_max
    if chart.kind == "line":
        for series in native.plots[0].series:
            series.smooth = False
    # A mark becomes a label on the first series' point at that category: it
    # stays with the point when the chart is moved, and can be edited there.
    first = native.plots[0].series[0]
    if chart.marks:
        from pptx.enum.chart import XL_LABEL_POSITION

        # A label on one point gives the series its own label settings, which
        # show nothing unless told: the values asked for are restated there.
        first.data_labels.show_value = chart.shows_label(0)
        if chart.shows_label(0):
            first.data_labels.number_format = _excel_format(chart)
            first.data_labels.number_format_is_linked = False
            if chart.kind == "line":
                first.data_labels.position = XL_LABEL_POSITION.ABOVE
    for index, label in chart.marks:
        point_label = first.points[index].data_label
        point_label.has_text_frame = True
        value = chart.series[0].values[index]
        # The mark takes the place of the point's value, so the value goes with it.
        point_label.text_frame.text = f"{label}（{_value_text(chart, value)}）" if chart.shows_label(0) and value is not None else label
        point_label.position = XL_LABEL_POSITION.ABOVE if chart.kind == "line" else XL_LABEL_POSITION.INSIDE_BASE


def _scatter_labels(native, chart: Chart) -> None:
    """Value labels on each scatter series. Set on the plot, python-pptx writes
    them where the schema does not allow them in a scatter chart (and the file
    fails to save); each series takes them before its x values instead."""
    from pptx.oxml import parse_xml
    from pptx.oxml.ns import nsdecls, qn

    labels = (
        f'<c:dLbls {nsdecls("c")}><c:numFmt formatCode="{_excel_format(chart)}" sourceLinked="0"/>'
        '<c:dLblPos val="t"/><c:showLegendKey val="0"/><c:showVal val="1"/><c:showCatName val="0"/>'
        '<c:showSerName val="0"/><c:showPercent val="0"/><c:showBubbleSize val="0"/></c:dLbls>'
    )
    for index, series in enumerate(native.plots[0].series):
        if not chart.shows_label(index):
            continue
        element = series._element
        before = element.find(qn("c:xVal"))
        if before is None:
            before = element.find(qn("c:yVal"))
        before.addprevious(parse_xml(labels))


def _series_labels_pptx(native, chart: Chart) -> None:
    """Value labels on the series asked for; a stacked piece too thin for its
    label has that label deleted (the same pieces as in the picture)."""
    from pptx.enum.chart import XL_LABEL_POSITION
    from pptx.oxml import parse_xml
    from pptx.oxml.ns import nsdecls, qn

    for index, series in enumerate(native.plots[0].series):
        if not chart.shows_label(index):
            continue
        labels = series.data_labels
        labels.show_value = True
        labels.number_format = _excel_format(chart)
        labels.number_format_is_linked = False
        if chart.kind == "line":
            labels.position = XL_LABEL_POSITION.ABOVE  # beside the point, the label sits on the line
            from xml.sax.saxutils import quoteattr

            for point, side in enumerate(line_label_sides(chart, index, office=True)):
                if side in (None, "t"):
                    continue
                # Where the line would run through it above, as in the picture. A point's
                # label replaces the series' settings, so it carries the number format too
                # (and no text properties of its own, which would reset the chart's font).
                element = series._element.get_or_add_dLbls().get_or_add_dLbl_for_point(point)
                for child in list(element):
                    if child.tag != qn("c:idx"):
                        element.remove(child)
                for part in (f'<c:numFmt {nsdecls("c")} formatCode={quoteattr(_excel_format(chart))} sourceLinked="0"/>',
                             f'<c:dLblPos {nsdecls("c")} val="{side}"/>', f'<c:showLegendKey {nsdecls("c")} val="0"/>',
                             f'<c:showVal {nsdecls("c")} val="1"/>', f'<c:showCatName {nsdecls("c")} val="0"/>',
                             f'<c:showSerName {nsdecls("c")} val="0"/>', f'<c:showPercent {nsdecls("c")} val="0"/>',
                             f'<c:showBubbleSize {nsdecls("c")} val="0"/>'):
                    element.append(parse_xml(part))
        for category in sorted(c for s, c in chart.skipped if s == index):
            element = series._element.get_or_add_dLbls().get_or_add_dLbl_for_point(category)
            for child in list(element):
                if child.tag != qn("c:idx"):
                    element.remove(child)
            element.append(parse_xml(f'<c:delete {nsdecls("c")} val="1"/>'))


def _theme_series_pptx(native, chart: Chart, deck_colors: dict | None = None) -> None:
    """Highlight in the deck's own colours: highlighted series take its accents
    (those that do not pass for grey), the others a grey from its background;
    a colour written on a series is kept."""
    from pptx.dml.color import RGBColor
    from pptx.enum.dml import MSO_THEME_COLOR

    accents = [getattr(MSO_THEME_COLOR, f"ACCENT_{i}") for i in range(1, 7)]
    theme = tuple(deck_colors[f"accent{i}"] for i in range(1, 7)) if deck_colors else OFFICE_THEME
    vivid = _vivid(theme)
    for index, series in enumerate(native.plots[0].series):
        own = chart.series[index].color
        if chart.highlight:
            rank = _pick(vivid, chart.highlight.index(index)) if index in chart.highlight else None
        else:
            rank = index
        targets = []
        if chart.kind in ("line", "scatter"):
            series.marker.format.fill.solid()
            targets.append(series.marker.format.fill.fore_color)
            if chart.kind == "line":
                targets.append(series.format.line.color)
        else:
            series.format.fill.solid()
            targets.append(series.format.fill.fore_color)
        for color in targets:
            if own:
                color.rgb = RGBColor.from_string(own[1:])
            elif rank is not None:
                color.theme_color = _pick(accents, rank)
            else:
                color.theme_color = MSO_THEME_COLOR.BACKGROUND_1
                color.brightness = -0.25


def _label_ink_pptx(native, chart: Chart, fills, written: bool) -> None:
    """Value labels that sit on a fill (stacked pieces, pie slices) in the text
    colour that reads on it: the theme's light or dark text when the fill is a
    theme colour, so the label follows the deck with its piece."""
    from pptx.dml.color import RGBColor
    from pptx.enum.chart import XL_LABEL_POSITION
    from pptx.enum.dml import MSO_THEME_COLOR

    if not chart.labels or chart.kind not in ("stacked", "pie"):
        return

    def paint(font, fill: str, own: bool) -> None:
        light = _ink(fill) == INK_LIGHT
        if written or own:
            font.color.rgb = RGBColor.from_string((INK_LIGHT if light else INK_DARK)[1:])
        else:
            font.color.theme_color = MSO_THEME_COLOR.BACKGROUND_1 if light else MSO_THEME_COLOR.TEXT_1

    plot = native.plots[0]
    if chart.kind == "pie":
        # One label per slice, written whole: a label python-pptx adds for one
        # point shows the value, not the percentage.
        from pptx.oxml import parse_xml
        from pptx.oxml.ns import nsdecls, qn

        plot.data_labels.position = XL_LABEL_POSITION.CENTER  # on the slice, as in the picture
        flags = (
            '<c:dLblPos val="ctr"/><c:showLegendKey val="0"/><c:showVal val="0"/><c:showCatName val="0"/>'
            '<c:showSerName val="0"/><c:showPercent val="1"/><c:showBubbleSize val="0"/>'
        )
        points = ""
        for index in range(len(chart.categories)):
            light = _ink(_pick(fills, index)) == INK_LIGHT
            color = f'<a:schemeClr val="{"bg1" if light else "tx1"}"/>' if not written else f'<a:srgbClr val="{(INK_LIGHT if light else INK_DARK)[1:]}"/>'
            points += (
                f'<c:dLbl><c:idx val="{index}"/><c:numFmt formatCode="0%" sourceLinked="0"/><c:spPr><a:noFill/><a:ln><a:noFill/></a:ln></c:spPr>'
                f'<c:txPr><a:bodyPr/><a:lstStyle/><a:p><a:pPr><a:defRPr><a:solidFill>{color}</a:solidFill></a:defRPr></a:pPr>'
                f'<a:endParaRPr lang="ja-JP"/></a:p></c:txPr>{flags}</c:dLbl>'
            )
        labels = parse_xml(
            f'<c:dLbls {nsdecls("c", "a")}>{points}<c:numFmt formatCode="0%" sourceLinked="0"/>{flags}<c:showLeaderLines val="0"/></c:dLbls>'
        )
        series = plot.series[0]._element
        for old in series.findall(qn("c:dLbls")):
            series.remove(old)
        series.find(qn("c:cat")).addprevious(labels)
        return
    for index, series in enumerate(plot.series):
        if chart.shows_label(index) or any(chart.shows_label(index, i) for i in range(len(chart.categories))):
            paint(series.data_labels.font, _pick(fills, index), bool(chart.series[index].color))


def _log_axis(axis_element) -> None:
    from pptx.oxml.ns import qn
    from lxml import etree

    scaling = axis_element.find(qn("c:scaling"))
    if scaling.find(qn("c:logBase")) is None:
        log_base = etree.SubElement(scaling, qn("c:logBase"))
        log_base.set("val", "10")
        scaling.remove(log_base)
        scaling.insert(0, log_base)  # logBase comes first in c:scaling


def _fill_series_pptx(native, chart: Chart, colors) -> None:
    from pptx.dml.color import RGBColor

    if chart.kind == "pie":
        for index, point in enumerate(native.plots[0].series[0].points):
            point.format.fill.solid()
            point.format.fill.fore_color.rgb = RGBColor.from_string(_pick(colors, index)[1:])
        return
    for index, series in enumerate(native.plots[0].series):
        color = RGBColor.from_string(_pick(colors, index)[1:])
        if chart.kind in ("line", "scatter"):
            if chart.kind == "line":  # a scatter has no line to colour; colouring one would draw it
                series.format.line.color.rgb = color
            series.marker.format.fill.solid()
            series.marker.format.fill.fore_color.rgb = color
        else:
            series.format.fill.solid()
            series.format.fill.fore_color.rgb = color


# ---------------------------------------------------------------- Excel


def write_xlsx(chart: Chart, path: Path, title: str, theme: str, deck_colors: dict | None) -> None:
    """The data on a sheet, and an Excel chart that reads it."""
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, LineChart, PieChart, Reference, ScatterChart, Series as XlSeries
    from openpyxl.chart.data_source import NumFmt
    from openpyxl.chart.label import DataLabelList
    from openpyxl.styles import Font

    book = Workbook()
    sheet = book.active
    sheet.title = "データ"
    bold = Font(bold=True)
    rows = 0
    if chart.kind == "scatter":
        # One pair of columns per series: x, y.
        for index, series in enumerate(chart.series):
            column = 1 + index * 2
            _text_cell(sheet, 1, column, chart.x_label or "x").font = bold
            _text_cell(sheet, 1, column + 1, series.name or "y").font = bold
            for row, (x, y) in enumerate(series.points, start=2):
                sheet.cell(row, column, x).number_format = _excel_format(chart, axis=0)
                sheet.cell(row, column + 1, y).number_format = _excel_format(chart)
            rows = max(rows, len(series.points))
        columns = len(chart.series) * 2
    else:
        _text_cell(sheet, 1, 1, chart.x_label or "項目").font = bold
        for row, name in enumerate(chart.categories, start=2):
            _text_cell(sheet, row, 1, name)
        for index, series in enumerate(chart.series, start=2):
            _text_cell(sheet, 1, index, series.name or chart.y_label or "値").font = bold
            for row, value in enumerate(series.values, start=2):
                # Data labels follow the cell's format, so it is set here too.
                sheet.cell(row, index, value).number_format = _excel_format(chart)
        rows = len(chart.categories)
        columns = 1 + len(chart.series)
    used = columns
    if chart.marks:
        # openpyxl cannot write a label of its own on one point, so the marks
        # go next to the data, on the rows of their categories.
        used += 1
        sheet.cell(1, used, "印").font = bold
        for index, label in chart.marks:
            _text_cell(sheet, 2 + index, used, label)
    for column in range(1, used + 1):
        sheet.column_dimensions[sheet.cell(1, column).column_letter].width = 14

    if chart.kind == "scatter":
        native = ScatterChart()
        for index, series in enumerate(chart.series):
            column = 1 + index * 2
            xs = Reference(sheet, min_col=column, min_row=2, max_row=1 + len(series.points))
            ys = Reference(sheet, min_col=column + 1, min_row=1, max_row=1 + len(series.points))
            entry = XlSeries(ys, xs, title_from_data=True)
            entry.marker.symbol = "circle"
            entry.graphicalProperties.line.noFill = True
            native.series.append(entry)
    else:
        if chart.kind == "pie":
            native = PieChart()
        elif chart.kind == "line":
            native = LineChart()
        else:
            native = BarChart()
            native.type = "bar" if chart.horizontal else "col"
            if chart.kind == "stacked":
                native.grouping = "stacked"
                native.overlap = 100
        data = Reference(sheet, min_col=2, max_col=columns, min_row=1, max_row=1 + rows)
        native.add_data(data, titles_from_data=True)
        native.set_categories(Reference(sheet, min_col=1, min_row=2, max_row=1 + rows))
        if chart.kind == "line":
            for entry in native.series:
                entry.marker.symbol = "circle"
                entry.smooth = False

    # openpyxl leaves out what it is not told, and Excel reads a missing
    # "overlay" or "show..." as yes: titles drawn over the plot, data labels
    # carrying the series and category names. Everything is said explicitly.
    if chart.title:
        native.title = chart.title
        native.title.overlay = False
    if chart.kind != "pie":
        native.varyColors = False  # otherwise Excel colours each scatter point differently
        for axis, label in ((native.x_axis, chart.x_label), (native.y_axis, chart.y_label)):
            axis.delete = False  # openpyxl marks axes deleted; recent Excel then hides them
            if label:
                axis.title = label
                axis.title.overlay = False
        native.y_axis.numFmt = NumFmt(formatCode=_axis_format(chart), sourceLinked=False)
        native.y_axis.majorGridlines = _gridlines()
        native.x_axis.majorGridlines = None
        if chart.kind == "scatter":
            native.x_axis.numFmt = NumFmt(formatCode=_axis_format(chart, axis=0), sourceLinked=False)
        if chart.log:
            native.y_axis.scaling.logBase = 10
        if chart.y_min is not None:
            native.y_axis.scaling.min = chart.y_min
        if chart.y_max is not None:
            native.y_axis.scaling.max = chart.y_max
        if chart.horizontal:  # first category on top, value axis at the bottom
            native.x_axis.scaling.orientation = "maxMin"
            native.y_axis.crosses = "max"
        place = _legend_place(chart, office=True)
        if place is None:
            native.legend = None
        else:
            from openpyxl.chart.legend import Legend

            native.legend = native.legend or Legend()
            native.legend.position = {"top": "t", "bottom": "b", "right": "r"}[place]
            native.legend.overlay = False
    else:
        native.legend.overlay = False
    if chart.labels and chart.kind == "pie":
        labels = DataLabelList(showLegendKey=False, showSerName=False, showCatName=False, showLeaderLines=False)
        labels.showVal = False
        labels.showPercent = True
        native.dataLabels = labels
    elif chart.labels:
        _series_labels_xlsx(native, chart)
    colors = None
    if deck_colors or theme == "mono" or chart.highlight or any(s.color for s in chart.series):
        # Excel has no deck to take colours from: what the picture shows is written.
        colors = _series_colors(chart, theme, deck_colors)[0]
    if colors:
        _fill_series_xlsx(native, chart, colors)
    _label_ink_xlsx(native, chart, colors or _paint(chart, OFFICE_THEME)[0])
    native.width = 20  # cm, 16:9 like the picture
    native.height = 11.25
    sheet.add_chart(native, sheet.cell(1, used + 2).coordinate)
    book.properties.title = title
    book.save(str(path))
    _alt_text_xlsx(path, describe(chart))


def _alt_text_xlsx(path: Path, alt: str) -> None:
    """Write the chart's alt text into the saved workbook: openpyxl cannot, so the
    drawing part that places the chart gets it on its (only) shape."""
    import shutil
    import tempfile
    import zipfile
    from xml.sax.saxutils import quoteattr

    with tempfile.TemporaryDirectory(prefix="drawsmith-", ignore_cleanup_errors=True) as tmp:
        copy = Path(tmp) / "book.xlsx"
        with zipfile.ZipFile(path) as zin, zipfile.ZipFile(copy, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if re.fullmatch(r"xl/drawings/drawing\d+\.xml", item.filename):
                    text = data.decode("utf-8")
                    text = re.sub(r"(<(?:xdr:)?cNvPr\b(?![^>]*\bdescr=)[^>]*?)(/?>)", lambda m: f"{m.group(1)} descr={quoteattr(alt)}{m.group(2)}", text, count=1)
                    data = text.encode("utf-8")
                zout.writestr(item, data)
        shutil.copyfile(copy, path)


def _series_labels_xlsx(native, chart: Chart) -> None:
    """Value labels on the series asked for; a piece too thin for its label
    shows nothing there (openpyxl has no "delete": every part is switched off)."""
    from openpyxl.chart.label import DataLabel, DataLabelList

    off = {"showLegendKey": False, "showSerName": False, "showCatName": False, "showPercent": False}
    for index, entry in enumerate(native.series):
        if not chart.shows_label(index):
            continue
        hidden = [DataLabel(idx=c, showVal=False, **off) for s, c in sorted(chart.skipped) if s == index]
        if chart.kind == "line":
            # Each label where the picture puts it: off the line.
            hidden += [DataLabel(idx=p, showVal=True, dLblPos=side, numFmt=_excel_format(chart), **off)
                       for p, side in enumerate(line_label_sides(chart, index, office=True)) if side not in (None, "t")]
        labels = DataLabelList(dLbl=hidden, showVal=True, showLeaderLines=False, **off)
        labels.numFmt = _excel_format(chart)
        if chart.kind == "line":
            labels.dLblPos = "t"
        entry.dLbls = labels


def _label_ink_xlsx(native, chart: Chart, fills) -> None:
    """Value labels on a fill (stacked pieces, pie slices) in the text colour that reads on it."""
    from openpyxl.chart.label import DataLabel
    from openpyxl.chart.text import RichText
    from openpyxl.drawing.text import CharacterProperties, Paragraph, ParagraphProperties

    if not chart.labels or chart.kind not in ("stacked", "pie"):
        return

    def text_in(fill: str) -> RichText:
        ink = CharacterProperties(solidFill=_ink(fill)[1:])
        return RichText(p=[Paragraph(pPr=ParagraphProperties(defRPr=ink), endParaRPr=ink)])

    if chart.kind == "pie":
        labels = native.dataLabels
        labels.dLblPos = "ctr"  # on the slice, as in the picture
        off = {"showLegendKey": False, "showSerName": False, "showCatName": False, "showVal": False, "showLeaderLines": False}
        labels.dLbl = [
            DataLabel(idx=i, txPr=text_in(_pick(fills, i)), dLblPos="ctr", showPercent=True, **off)
            for i in range(len(chart.categories))
        ]
        return
    for index, entry in enumerate(native.series):
        if entry.dLbls is not None:
            entry.dLbls.txPr = text_in(_pick(fills, index))


def _text_cell(sheet, row: int, column: int, text: str):
    """A cell holding text as text. openpyxl takes a string starting with "="
    for a formula, so a category named "=1+1" would become a calculation."""
    cell = sheet.cell(row, column)
    cell.value = text
    cell.data_type = "s"
    return cell


def _value_text(chart: Chart, value: float) -> str:
    return _formatted(chart, value)


def _axis_format(chart: Chart, axis: int = 1) -> str:
    """The format of an axis's tick labels. Not the values' format: Office puts
    ticks between the values (0.5 apart for values 1 and 2), and a format with
    no decimals would show 0, 1, 1, 2, 2. Office's own choice ("General") shows
    each tick as it is; a percentage or scientific axis keeps its unit."""
    scientific = chart.x_scientific if axis == 0 else chart.scientific
    percent = chart.percent if axis == 1 else False
    if scientific:
        return "0.00E+00"
    if percent:
        return "0" + ("." + "0" * chart.places if chart.places else "") + "%"  # "0.###%" leaves "50.%" in Excel
    values = _all_values(chart, axis=axis)
    if values and all(float(v).is_integer() for v in values) and max(abs(v) for v in values) >= 1000:
        return "#,##0"  # whole numbers that large get whole ticks: separators help, and nothing rounds
    return "General"


def _excel_format(chart: Chart, axis: int = 1) -> str:
    """The chart's number style as an Office number format: the same digits as
    the picture. Only shapes Excel and PowerPoint were seen to accept are
    written ("#,##0", "#,##0.00", "#,##0.0%", "0.00E+00"): a format they refuse
    makes the whole file fail to open."""
    if axis == 0:  # the x values of a scatter chart
        places, scientific, percent = chart.x_places, chart.x_scientific, False
    else:
        places, scientific, percent = chart.places, chart.scientific, chart.percent
    if scientific:
        return "0." + "0" * max(places, 1) + "E+00"  # never with %: Office refuses that
    return "#,##0" + ("." + "0" * places if places else "") + ("%" if percent else "")


def _gridlines():
    """Light grey, as Office draws them (openpyxl's bare gridlines come out black)."""
    from openpyxl.chart.axis import ChartLines
    from openpyxl.chart.shapes import GraphicalProperties

    lines = ChartLines()
    lines.spPr = GraphicalProperties()
    lines.spPr.line.solidFill = "D9D9D9"
    return lines


def _fill_series_xlsx(native, chart: Chart, colors) -> None:
    from openpyxl.chart.marker import DataPoint
    from openpyxl.chart.shapes import GraphicalProperties

    if chart.kind == "pie":
        entry = native.series[0]
        for index in range(len(chart.categories)):
            point = DataPoint(idx=index)
            point.graphicalProperties.solidFill = _pick(colors, index)[1:]
            entry.dPt.append(point)
        return
    for index, entry in enumerate(native.series):
        color = _pick(colors, index)[1:]
        if chart.kind in ("line", "scatter"):
            marker = GraphicalProperties(solidFill=color)
            marker.line.solidFill = color
            entry.marker.graphicalProperties = marker
            if chart.kind == "line":
                entry.graphicalProperties.line.solidFill = color
        else:
            entry.graphicalProperties.solidFill = color

"""Colours and fonts taken from a slide deck's theme (or a small JSON file), for every engine.

`--theme 資料.pptx` reads the deck's theme: the twelve theme colours (dk1, lt1,
dk2, lt2, accent1-6) and the heading and body fonts, including the East Asian
font. Each engine is then given colours from it, so a figure pasted into that
deck matches it.

A JSON theme gives the same thing by hand:
    {"colors": {"dk1": "#1F2328", "lt1": "#FFFFFF", "accent1": "#1F4E79", ...},
     "font": "Yu Gothic"}
"""

from __future__ import annotations

import json
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

SLOTS = ("dk1", "lt1", "dk2", "lt2", "accent1", "accent2", "accent3", "accent4", "accent5", "accent6")
DECK_SUFFIXES = (".pptx", ".potx", ".pptm")
_NS = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
_HEX = re.compile(r"^#?([0-9A-Fa-f]{6})$")


class ThemeError(Exception):
    pass


@dataclass(frozen=True)
class Palette:
    colors: dict = field(default_factory=dict)  # slot -> "#RRGGBB"
    font: str | None = None  # the font to try first (East Asian font if the theme has one)
    source: str = ""
    # Hash of the whole deck when it is also the template of .pptx output: its
    # slide size, masters and layouts shape that output, not only its colours.
    template: str = ""

    def color(self, slot: str) -> str:
        return self.colors[slot]

    def tint(self, slot: str, amount: float) -> str:
        """The slot's colour mixed with white: amount 0 is the colour, 1 is white."""
        return mix(self.colors[slot], "#FFFFFF", amount)

    def key(self) -> dict:
        return {"colors": dict(sorted(self.colors.items())), "font": self.font, "template": self.template}


def mix(a: str, b: str, amount: float) -> str:
    ra, ga, ba = (int(a[i : i + 2], 16) for i in (1, 3, 5))
    rb, gb, bb = (int(b[i : i + 2], 16) for i in (1, 3, 5))
    return "#{:02X}{:02X}{:02X}".format(
        round(ra + (rb - ra) * amount), round(ga + (gb - ga) * amount), round(ba + (bb - ba) * amount)
    )


def is_theme_file(spec: str) -> bool:
    return Path(spec).suffix.lower() in DECK_SUFFIXES + (".json",)


def load(spec: str) -> Palette:
    path = Path(spec)
    if not path.is_file():
        raise ThemeError(f"テーマのファイルがない: {spec}")
    if path.suffix.lower() in DECK_SUFFIXES:
        import dataclasses
        import hashlib

        return dataclasses.replace(_from_deck(path), template=hashlib.sha256(path.read_bytes()).hexdigest())
    if path.suffix.lower() == ".json":
        return _from_json(path)
    raise ThemeError(f"テーマに使えるのは .pptx・.potx・.json（{path.name}）")


def _from_json(path: Path) -> Palette:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ThemeError(f"テーマの JSON が読めない: {e}") from None
    colors = data.get("colors") if isinstance(data, dict) else None
    if not isinstance(colors, dict):
        raise ThemeError('テーマの JSON は {"colors": {"accent1": "#RRGGBB", ...}} の形にする')
    parsed = {}
    for slot, value in colors.items():
        if slot not in SLOTS:
            raise ThemeError(f"知らない色の名前: {slot}（使えるのは {', '.join(SLOTS)}）")
        m = _HEX.match(str(value))
        if not m:
            raise ThemeError(f"{slot} の色は #RRGGBB で書く（いまは {value!r}）")
        parsed[slot] = "#" + m.group(1).upper()
    font = data.get("font")
    if font is not None and not isinstance(font, str):
        raise ThemeError("font は文字で書く")
    return _complete(Palette(colors=parsed, font=font or None, source=str(path)))


_MAX_PART = 5 * 1024 * 1024  # a theme part is a few kilobytes; anything near this is not one


def _read_xml(z: zipfile.ZipFile, name: str) -> ET.Element:
    """Parse one part of a deck that may have come from anyone.

    Office parts never carry a DTD, so one is refused outright: that closes
    external entities and entity expansion ("billion laughs") without a parser
    that has to defend against them. The size cap stops a zip bomb.
    """
    info = z.getinfo(name)
    if info.file_size > _MAX_PART:
        raise ThemeError(f"資料の {name} が大きすぎる（{info.file_size} バイト）")
    data = z.read(name)
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise ThemeError(f"資料の {name} に DTD がある（Office の資料には入らないもの）ので読まない")
    return ET.fromstring(data)


def _from_deck(path: Path) -> Palette:
    try:
        with zipfile.ZipFile(path) as z:
            root = _read_xml(z, _master_theme(z, z.namelist()))
    except (zipfile.BadZipFile, KeyError, ET.ParseError) as e:
        raise ThemeError(f"資料のテーマが読めない（{path.name}: {e}）") from None

    colors = {}
    scheme = root.find(".//a:clrScheme", _NS)
    if scheme is None:
        raise ThemeError(f"資料にテーマの色がない（{path.name}）")
    for slot in SLOTS:
        node = scheme.find(f"a:{slot}", _NS)
        if node is None:
            continue
        srgb = node.find("a:srgbClr", _NS)
        system = node.find("a:sysClr", _NS)
        value = srgb.get("val") if srgb is not None else system.get("lastClr") if system is not None else None
        if value and _HEX.match(value):
            colors[slot] = "#" + value.upper()

    font = None
    fonts = root.find(".//a:fontScheme", _NS)
    if fonts is not None:
        minor = fonts.find("a:minorFont", _NS)  # body text; figures are mostly body-sized text
        if minor is not None:
            east_asian = minor.find("a:ea", _NS)
            japanese = minor.find("a:font[@script='Jpan']", _NS)
            latin = minor.find("a:latin", _NS)
            for node in (east_asian, japanese, latin):
                if node is not None and node.get("typeface") and not node.get("typeface").startswith("+"):
                    font = node.get("typeface")
                    break
    return _complete(Palette(colors=colors, font=font, source=str(path)))


def _master_theme(z: zipfile.ZipFile, names: list[str]) -> str:
    """The theme of the first slide master (a deck can carry several themes)."""
    rels = "ppt/slideMasters/_rels/slideMaster1.xml.rels"
    if rels in names:
        for rel in _read_xml(z, rels):
            target = rel.get("Target", "")
            if target.endswith(".xml") and "theme" in target:
                return "ppt/" + target.replace("../", "")
    themes = sorted(n for n in names if re.match(r"ppt/theme/theme\d+\.xml$", n))
    if not themes:
        raise KeyError("ppt/theme/theme1.xml")
    return themes[0]


# A font name as fonts are named: letters (any script), digits, spaces and a few
# marks. Anything else (";", "=", quotes, "<") could break out of where the name
# is written (a draw.io style, an SVG attribute, a command-line argument).
_FONT_NAME = re.compile(r"^[\w ・ー\-.+&'()]{1,64}$")


def _safe_font(name: str | None, source: str) -> str | None:
    if name is None:
        return None
    if not _FONT_NAME.match(name):
        raise ThemeError(f"フォント名に使えない文字がある（{source}: {name!r}）")
    return name


def _complete(palette: Palette) -> Palette:
    """Fill slots a theme left out, so every engine can count on all of them."""
    defaults = {
        "dk1": "#1F2328",
        "lt1": "#FFFFFF",
        "dk2": "#44546A",
        "lt2": "#E7E6E6",
        "accent1": "#4472C4",
        "accent2": "#ED7D31",
        "accent3": "#A5A5A5",
        "accent4": "#FFC000",
        "accent5": "#5B9BD5",
        "accent6": "#70AD47",
    }
    colors = {**defaults, **palette.colors}
    return Palette(colors=colors, font=_safe_font(palette.font, Path(palette.source).name), source=palette.source)

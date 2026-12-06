"""Text widths measured with the font the figure is drawn in, when that font can be found.

The shapes engine sizes boxes and checks overlaps from text widths. Estimating
them (one em for full-width characters, about 0.6 em for others) is right for
Japanese but off by up to a fifth for Latin text: "WWWWWW" at 14 px is 78 px
wide, not the 60 an estimate gives, and that is how text spills out of a box
unnoticed. So the font's own file is measured with Pillow. Without Pillow or
the font file, the estimate is used, and doctor says so.

DRAWSMITH_TEXT_METRICS=estimate forces the estimate (for results that must not
depend on the fonts of the machine).
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import unicodedata
from functools import lru_cache
from pathlib import Path

from .environment import find_program


def estimate_width(text: str, size: float) -> float:
    """Full-width characters are one em, others about 0.6 em."""
    width = 0.0
    for ch in text:
        if unicodedata.east_asian_width(ch) in ("W", "F"):
            width += size
        elif ch in "il.,:;|!'":
            width += size * 0.3
        elif ch.isupper() or ch in "mwMW@%":
            width += size * 0.72
        else:
            width += size * 0.56
    return width


class Measurer:
    def __init__(self, family: str, path: Path, index: int):
        self.family, self.path, self.index = family, path, index
        self._fonts: dict[float, object] = {}

    def width(self, text: str, size: float) -> float:
        font = self._fonts.get(size)
        if font is None:
            from PIL import ImageFont

            font = ImageFont.truetype(str(self.path), size=size, index=self.index)
            self._fonts[size] = font
        return float(font.getlength(text))

    def describe(self) -> str:
        return f"{self.family}（{self.path}）"


@lru_cache(maxsize=8)
def measurer_for(fonts: tuple[str, ...]) -> Measurer | None:
    """A measurer for the first of `fonts` whose file can be found, or None."""
    if os.environ.get("DRAWSMITH_TEXT_METRICS") == "estimate":
        return None
    if importlib.util.find_spec("PIL") is None:
        return None
    for family in fonts:
        found = _find_font(family)
        if found:
            return Measurer(family, *found)
    return None


def _find_font(family: str) -> tuple[Path, int] | None:
    for path in _candidate_files(family):
        index = _face_index(path, family)
        if index is not None:
            return path, index
    return None


def _candidate_files(family: str) -> list[Path]:
    wanted = family.lower()
    files: list[Path] = []
    if sys.platform == "win32":
        import winreg

        key_path = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"
        system_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(root, key_path) as key:
                    index = 0
                    while True:
                        try:
                            name, value, _ = winreg.EnumValue(key, index)
                        except OSError:
                            break
                        index += 1
                        names = [part.strip().lower() for part in name.split("(")[0].split("&")]
                        # "Yu Gothic Regular" before "Yu Gothic Bold": regular weight first.
                        if any(n == wanted or n == wanted + " regular" for n in names):
                            files.insert(0, Path(value) if os.path.isabs(value) else system_fonts / value)
                        elif any(n.startswith(wanted + " ") for n in names):
                            files.append(Path(value) if os.path.isabs(value) else system_fonts / value)
            except OSError:
                continue
    elif find_program("fc-match"):
        try:
            out = subprocess.run(
                [find_program("fc-match"), "-f", "%{file}", f"{family}:style=Regular"], capture_output=True, text=True, timeout=10
            ).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            out = ""
        if out:
            files.append(Path(out))
    return [f for f in files if f.is_file()]


def _face_index(path: Path, family: str) -> int | None:
    """Which face in the file is `family` (a .ttc holds several), preferring the regular one."""
    from PIL import ImageFont

    wanted = family.lower()
    match = None
    for index in range(16):
        try:
            name, style = ImageFont.truetype(str(path), size=10, index=index).getname()
        except OSError:
            break
        if (name or "").lower() == wanted:
            if (style or "").lower() in ("regular", "normal", "book", "w3"):
                return index
            match = index if match is None else match
    return match

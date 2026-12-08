"""What every pattern shares: the design rules, text wrapping, and the drawing they build.

A pattern is written as what is to be said ("these participants exchange these
messages", "these steps, this decision"), and laid out here into the ordinary
items of the shapes language: boxes, lines, frames, text. Everything the shapes
language checks (text that does not fit, lines through text, boxes on top of
each other, the size of the text on a slide) is then checked on the result.

The design rules are one set for every pattern, so figures made with different
patterns look like one deck when they sit side by side:

- sizes come from the body text size (in points, as on the slide): spacing is
  in fractions of it, so a figure with larger text keeps its proportions;
- colour means something or is not there: a light grey ground, dark text, one
  accent for what is highlighted ("strong" solid, "emphasis" outlined), and
  fixed colours for success, failure and warning;
- the kind of thing decides the shape: a thing or data is a rectangle, a step
  or process a rounded box, something produced a sheet with a folded corner,
  a decision a diamond, an outcome a box in its meaning's colour;
- steps are numbered with circled numbers (①②③), so the figure, the code next
  to it and the text can point at the same step.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..core import Diagnostic

PX_PER_PT = 4 / 3  # the drawing is in CSS pixels; sizes are given in points
DEFAULT_PT = 18.0  # body text on a slide, as projected
READ_PT = 12.0  # body text on a slide read on a screen, zoomed in as needed (--mode read)
MIN_PT, MAX_PT = 8.0, 48.0

CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳"


# The number the first step gets ("number_from"): a figure split in two goes on
# numbering where the first part stopped. Set while a pattern is laid out.
import contextvars

NUMBER_FROM: contextvars.ContextVar = contextvars.ContextVar("drawsmith_number_from", default=1)


def circled(n: int) -> str:
    """The n-th step's number as drawn: ①②③, counted on from number_from."""
    n += NUMBER_FROM.get() - 1
    return CIRCLED[n - 1] if 1 <= n <= len(CIRCLED) else f"({n})"


class PatternError(Exception):
    def __init__(self, diagnostics: list[Diagnostic]):
        super().__init__("; ".join(str(d) for d in diagnostics))
        self.diagnostics = diagnostics


@dataclass
class Tokens:
    """The design rules in drawing pixels, from the body text size in points."""

    pt: float

    @property
    def body(self) -> float:  # body text, px
        return self.pt * PX_PER_PT

    @property
    def small(self) -> float:  # notes and labels beside the flow: a step smaller, never tiny
        return max(self.pt - 2, min(self.pt, 12)) * PX_PER_PT

    @property
    def heading(self) -> float:
        return self.body

    def em(self, n: float) -> float:
        return n * self.body

    @property
    def line(self) -> float:  # line height of body text
        return self.body * 1.4

    @property
    def stroke(self) -> float:
        return max(1.5, self.body / 14)

    @property
    def pad(self) -> float:  # inside a box, around its text
        return self.em(0.55)


# ---------------------------------------------------------------- text


_OPENING = "（「『【〔［｛〈《(\"'"
# Characters that must not start a line (Japanese line breaking, kinsoku).
_NO_START = "、。，．・：；？！ー）」』】〕］｝〉》ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮヵヶ々〜,.:;?!)]}%"
_CLOSING = "、。，．：；？！）」』】〕］｝〉》,.:;?!)]}"
_PARTICLES = set("のをにでとがはへもやか")
# What is kept whole: a Latin word or number, a katakana word, a run of up to
# four kanji (a compound), or one other character.
_ATOM = re.compile(
    r"[A-Za-z0-9@#$%&*+\-=/\\_.,:;'\"()<>\[\]{}!?~^|`]+"
    r"|[ァ-ヺー・]+"
    r"|[一-鿿々〆]{1,4}"
    r"|\s+|.",
    re.S,
)


def _kind(ch: str) -> str:
    if "ぁ" <= ch <= "ゟ":
        return "hira"
    if "ァ" <= ch <= "ヿ":
        return "kata"
    if "一" <= ch <= "鿿" or ch in "々〆":
        return "kanji"
    if ch.isspace():
        return "space"
    if ch.isascii() and ch.isalnum():
        return "latin"
    return "other"


def _score(before: str, after: str) -> float:
    """How good a place to break a line between two pieces is (higher is
    better; below zero, not allowed)."""
    if not before or not after:
        return -1
    last, first = before[-1], after[0]
    if first in _NO_START or last in _OPENING:
        return -1
    if last.isspace() or first.isspace() or last in _CLOSING:
        return 4  # after a word space or punctuation
    a, b = _kind(last), _kind(first)
    if a == "hira" and last in _PARTICLES and b != "hira":
        return 3  # after a particle: 「入力し直しの / 依頼」
    if a == "hira" and b in ("kanji", "kata", "latin"):
        return 2  # where a word ends and the next begins: 「管理する / 共通基盤」
    if a in ("kanji", "kata", "latin") and b == "hira":
        return 0  # a word and its ending: 「管理 / する」 only when nothing better
    return 1


def wrap(text: str, width: float, size: float) -> str:
    """The text broken into lines no wider than `width`, kept readable:
    Latin words, katakana words and short kanji compounds stay whole; a line
    breaks by preference after punctuation or a particle, or where a word
    ends; no line starts with a closing bracket, punctuation or a long-vowel
    mark. Line breaks already in the text are kept.

    The lines are balanced: as few lines as the width allows, as narrow as
    they can be, so a paragraph does not end with one character alone."""
    out = []
    for paragraph in str(text).split("\n"):
        lines = _greedy(paragraph, width, size)
        if lines.count("\n") >= 1:
            from ..shapes import text_width

            count = lines.count("\n")
            # Never narrower than the widest piece that is kept whole (a katakana
            # word, a compound): balancing must not break words.
            widest = max((text_width(a, size) for a in _ATOM.findall(paragraph) if not a.isspace()), default=0)
            # Nor make the breaks worse: narrowing must not move a break from after a
            # particle into the middle of a word (「4 月の締めか / ら新システム」).
            quality = _break_quality(lines)
            low, high = max(width / (count + 1), min(widest, width)), width
            for _ in range(14):
                mid = (low + high) / 2
                trial = _greedy(paragraph, mid, size)
                if trial.count("\n") > count or _break_quality(trial) < quality:
                    low = mid
                else:
                    high = mid
            lines = _greedy(paragraph, high, size)
        out.append(lines)
    return "\n".join(out)


def _break_quality(lines: str) -> float:
    """The worst of the places the text is broken at (see _score)."""
    rows = lines.split("\n")
    return min((_score(a.rstrip() or a, b.lstrip() or b) for a, b in zip(rows, rows[1:])), default=5.0)


def _greedy(paragraph: str, width: float, size: float) -> str:
    """Lines filled up to the width, each broken at the best place in it."""
    from ..shapes import text_width

    width += 0.5  # what was measured to fit exactly still fits
    if text_width(paragraph, size) <= width:
        return paragraph
    atoms = _ATOM.findall(paragraph)
    # A piece wider than the whole width can only be broken inside.
    pieces: list[str] = []
    for atom in atoms:
        if text_width(atom, size) > width and len(atom) > 1:
            pieces.extend(atom)
        else:
            pieces.append(atom)
    lines: list[str] = []
    line: list[str] = []
    for piece in pieces:
        line.append(piece)
        if text_width("".join(line).strip(), size) <= width or len(line) == 1:
            continue
        # Over the width: break at the best place, preferring the later of equals,
        # and not so early that the line is left under half full.
        best, best_score = None, -1.0
        for k in range(1, len(line)):
            head = "".join(line[:k])
            score = _score(head.rstrip() or head, "".join(line[k:]).lstrip() or "".join(line[k:]))
            if score < 0 or text_width(head.strip(), size) > width:
                continue
            if text_width(head.strip(), size) < width * 0.5:
                score -= 2.5
            if score >= best_score:
                best, best_score = k, score
        if best is None:
            best = len(line) - 1
        lines.append("".join(line[:best]).strip())
        line = line[best:]
        while line and line[0].isspace():
            line.pop(0)
    if "".join(line).strip():
        lines.append("".join(line).strip())
    return "\n".join(lines)


def measure(text: str, size: float) -> tuple[float, float]:
    from ..shapes import text_size

    return text_size(str(text), size)


def box_size(text: str, size: float, tokens: "Tokens", min_w: float = 0.0) -> tuple[float, float]:
    """A box that holds the text with the design's padding (never less than the
    padding the shapes language checks against)."""
    from ..shapes import PAD_X, PAD_Y

    w, h = measure(text, size)
    return max(w + 2 * max(PAD_X, tokens.pad) + 1, min_w), h + 2 * max(PAD_Y, tokens.pad * 0.6) + 1


# ---------------------------------------------------------------- kinds of things

# The kind of a thing decides its shape and colour, in every pattern:
# (shape, colour role, bold).
KINDS = {
    "data": ("rect", "default", False),       # a thing, a document, data
    "process": ("round", "primary", True),    # a step someone does (a pale accent: an action, not the point)
    "product": ("note", "note", False),       # something made by a step
    "store": ("cylinder", "default", False),  # where data is kept
    "actor": ("rect", "subtle", True),        # a person or system
    "start": ("round", "emphasis", True),     # where it starts or stops: marked, not highlighted
    "end": ("round", "emphasis", True),
    "success": ("rect", "success", False),    # outcomes, in their meaning's colour
    "danger": ("rect", "danger", False),
    "warning": ("rect", "warning", False),
    "plain": ("round", "default", False),
    "highlight": ("round", "strong", True),
}


def kind_of(src: "Source", value, where: str, line, default: str = "plain") -> str:
    if value is None:
        return default
    if value not in KINDS:
        src.error(line, f"{where}kind は {', '.join(KINDS)} のどれか（いまは {value!r}）{did_you_mean(str(value), KINDS)}", "BAD_VALUE")
        return default
    return value


# ---------------------------------------------------------------- the drawing


@dataclass
class Figure:
    """The items a pattern lays out, and what it found wrong while doing so."""

    tokens: Tokens
    items: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    source_lines: list = field(default_factory=list)  # the source line each item comes from
    at: int | None = None  # the line of what is being laid out now
    _count: int = 0

    def _add(self, item: dict) -> None:
        self.items.append(item)
        self.source_lines.append(self.at)

    def new_id(self, hint: str = "p") -> str:
        self._count += 1
        return f"_{hint}{self._count}"

    def box(self, x, y, w, h, text="", kind="round", style="default", size=None, bold=False, id=None, **extra) -> str:
        id = id or self.new_id("b")
        item = {"type": kind, "id": id, "x": round(x, 2), "y": round(y, 2), "w": round(w, 2), "h": round(h, 2), "style": style}
        if text:
            item["text"] = text
        if size is not None and abs(size - self.tokens.body) > 0.01:
            item["font_size"] = round(size, 2)
        if bold:
            item["bold"] = True
        item.update({k: v for k, v in extra.items() if v is not None})
        self._add(item)
        return id

    def text(self, x, y, text, size=None, style="default", bold=False, anchor="start", **extra) -> None:
        item = {"type": "text", "x": round(x, 2), "y": round(y, 2), "text": text, "style": style, "anchor": anchor}
        if size is not None and abs(size - self.tokens.body) > 0.01:
            item["font_size"] = round(size, 2)
        if bold:
            item["bold"] = True
        item.update({k: v for k, v in extra.items() if v is not None})
        self._add(item)

    def line(self, a, b, arrow=False, dashed=False, label=None, head=None, **extra) -> None:
        item = {"type": "arrow" if arrow else "line", "from": a if isinstance(a, str) else [round(a[0], 2), round(a[1], 2)],
                "to": b if isinstance(b, str) else [round(b[0], 2), round(b[1], 2)]}
        if dashed:
            item["dashed"] = True
        if label:
            item["label"] = label
        if head:
            item["head"] = head
        item.setdefault("width", round(self.tokens.stroke, 2))
        item.update({k: v for k, v in extra.items() if v is not None})
        self._add(item)

    def area(self, x, y, w, h, style="muted", label=None, dashed=False, **extra) -> None:
        item = {"type": "frame", "x": round(x, 2), "y": round(y, 2), "w": round(w, 2), "h": round(h, 2), "style": style, "dashed": dashed}
        if label:
            item["label"] = label
        item.update({k: v for k, v in extra.items() if v is not None})
        self._add(item)


def json_lines(text: str) -> dict[tuple, int]:
    """The line each value starts on, by its path ("steps", 0, "steps", 1, ...).
    The text is known to be valid JSON."""
    import json

    lines: dict[tuple, int] = {}
    stack: list[list] = []  # [kind, key or index, expecting a key]
    line = 1
    i = 0

    def value_start() -> None:
        if stack and stack[-1][0] == "a":
            stack[-1][1] += 1
        lines[tuple(entry[1] for entry in stack)] = line

    def value_done() -> None:
        if stack and stack[-1][0] == "o":
            stack[-1][2] = True

    while i < len(text):
        c = text[i]
        if c == "\n":
            line += 1
            i += 1
        elif c in " \t\r,:":
            i += 1
        elif c == '"':
            j = i + 1
            while text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            if stack and stack[-1][0] == "o" and stack[-1][2]:
                stack[-1][1] = json.loads(text[i : j + 1])
                stack[-1][2] = False
            else:
                value_start()
                value_done()
            line += text.count("\n", i, j)
            i = j + 1
        elif c in "{[":
            value_start()
            stack.append(["o", None, True] if c == "{" else ["a", -1, False])
            i += 1
        elif c in "}]":
            stack.pop()
            value_done()
            i += 1
        else:
            j = i
            while j < len(text) and text[j] not in ",}] \t\r\n":
                j += 1
            value_start()
            value_done()
            i = j
    return lines


class Source:
    """The pattern's source, for messages with line numbers."""

    def __init__(self, text: str, file: str):
        self.text = text
        self.file = file
        self.errors: list[Diagnostic] = []
        self.paths = json_lines(text)

    def at(self, *path) -> int | None:
        """The line of the value at `path`, or of the nearest enclosing one."""
        path = tuple(path)
        while path:
            if path in self.paths:
                return self.paths[path]
            path = path[:-1]
        return self.paths.get((), 1)

    def line_of(self, key: str, nth: int = 0) -> int | None:
        matches = list(re.finditer(r'"' + re.escape(key) + r'"\s*:', self.text))
        if not matches:
            return None
        match = matches[min(nth, len(matches) - 1)]
        return self.text.count("\n", 0, match.start()) + 1

    def lines_of(self, array: str) -> list[int]:
        """The line each element of a top-level array starts on."""
        from ..shapes import item_lines

        return item_lines(self.text, array)

    def error(self, line: int | None, message: str, code: str | None = None) -> None:
        self.errors.append(Diagnostic(self.file, line, message, code))

    def warning(self, figure: Figure, line: int | None, message: str, code: str | None = None) -> None:
        figure.warnings.append(Diagnostic(self.file, line, message, code))

    def raise_errors(self) -> None:
        if self.errors:
            raise PatternError(self.errors)


def did_you_mean(key: str, known) -> str:
    import difflib

    close = difflib.get_close_matches(key, sorted(known), n=1, cutoff=0.6)
    allowed = f"使えるのは {', '.join(sorted(known))}"
    # A short name can look close to another that means something else (kind and id):
    # the names there are come with the guess, so the right one is in the message either way.
    return f"（「{close[0]}」のことなら直す。{allowed}）" if close else f"（{allowed}）"


def check_keys(src: Source, where: str, data: dict, known: set, line: int | None) -> None:
    for key in sorted(set(data) - known):
        src.error(line, f"{where}に知らない項目「{key}」{did_you_mean(key, known)}", "UNKNOWN_KEY")


def text_of(src: Source, value, where: str, line: int | None, required: bool = True) -> str:
    if value is None:
        if required:
            src.error(line, f"{where}に文字がない")
        return ""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        src.error(line, f"{where}は文字にする（いまは {value!r}）", "BAD_VALUE")
        return ""
    return str(value)


def entries(src: Source, raw, path: tuple, where: str, keys: set, example: str, low: int = 1, high: int = 99,
            required: bool = True, split: bool = False, numbered: bool = False) -> list[dict]:
    """A list whose elements are text or {"text": ..., ...}, read into dicts
    (with "line"), each checked for unknown keys. split: a list read in order
    (steps, events), where too many is told how to make two figures of it."""
    if not isinstance(raw, list) or not low <= len(raw) <= high:
        count = f"{low} から {high} 個" if high < 99 else f"{low} 個以上"
        topic = f"{where} は" if where[-1:].isascii() else f"{where}は"
        if split and isinstance(raw, list) and len(raw) > high:
            # Too many for one figure: where to split, so the next try is the last.
            first = min(high, -(-len(raw) // 2))
            src.error(
                src.at(*path),
                f"{topic} {count}並べる（いまは {len(raw)} 個）。図を 2 枚に分ける：最初の {first} 個と、残りの {len(raw) - first} 個"
                + (f"（2 枚目は \"number_from\": {first + 1} で番号を続ける）" if numbered else ""),
                "TOO_MANY",
            )
            return []
        src.error(src.at(*path), f"{topic} {count}並べる（{example}）")
        return []
    out = []
    for n, entry in enumerate(raw):
        line = src.at(*path, n)
        if isinstance(entry, (str, int, float)) and not isinstance(entry, bool):
            entry = {"text": str(entry)}
        if not isinstance(entry, dict):
            src.error(line, f"{where}[{n}] は文字か {{\"text\": ...}} にする")
            continue
        check_keys(src, f"{where}[{n}] ", entry, keys | {"text"}, line)
        entry = dict(entry)
        entry["text"] = text_of(src, entry.get("text"), f"{where}[{n}] の text ", line, required=required)
        entry["line"] = line
        out.append(entry)
    return out


def flag(src: Source, data: dict, key: str, where: str, line: int | None) -> bool:
    value = data.get(key, False)
    if not isinstance(value, bool):
        src.error(line, f"{where}の {key} は true か false にする（いまは {value!r}）", "BAD_VALUE")
        return False
    return value

"""Shared types and the render entry point.

What a run promises, whatever the mix of sources:

- **Inputs are never written.** Sources, extracted diagram blocks given as
  sources too, and the deck used as a theme are all inputs; no output may land
  on one, with or without --force.
- **Every output has one owner.** Before anything is written, every path the
  run would write (and, for scripts that make several figures, every name it
  could write) is checked against the others and against the record of what
  earlier runs wrote (`.drawsmith.json`): a file that belongs to another
  source that still exists is not taken over, and a file this tool did not write,
  or that has been changed since it did, is not overwritten without --force.
- **A figure's files change together or not at all.** Each figure is made
  whole in a staging folder, checked, and moved into place as a set; a failure
  at any point leaves the previous set.
- **Unchanged means the same answer.** A figure taken as unchanged reports the
  warnings, notes and measured sizes it reported when it was drawn, so --strict
  does not pass on a second run.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import tempfile
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path

FORMATS = ("svg", "png", "drawio", "pptx", "xlsx")
DEFAULT_FORMATS = ("svg", "png")
THEMES = ("default", "mono")
DEFAULT_TIMEOUT = 30.0
TOOL_VERSION = "0.3.0"

# Font candidates for Japanese text, in order of preference.
FONT_FAMILIES = ("Yu Gothic", "Meiryo", "Hiragino Sans", "Noto Sans CJK JP", "Noto Sans JP")

# Target width of PNG output in pixels: large enough for the text to be readable.
PNG_TARGET_WIDTH = 1600
PNG_DPI_RANGE = (96, 200)
# --png-scale: a PNG to be read zoomed in, pasted where an SVG cannot go, is drawn
# this many times larger (the target width and every engine's upper limit grow alike).
PNG_SCALE_RANGE = (1.0, 4.0)

# Earlier versions marked their SVGs and PNGs with this instead of keeping a
# record; such a file is recognised as this tool's when it is first replaced.
_STAMP_PREFIX = b"<!-- drawsmith-source: "
_PNG_KEYWORD = b"drawsmith-source"
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


@dataclass
class Diagnostic:
    """One problem in a source file, in the shape `file:line: message`."""

    file: str
    line: int | None
    message: str
    # A fixed name for the kind of problem (TEXT_OVERLAP, TEXT_TOO_SMALL, ...),
    # so an agent can act on it without reading the sentence. None when unnamed.
    code: str | None = None

    def __str__(self) -> str:
        where = f"{self.file}:{self.line}" if self.line is not None else self.file
        return f"{where}: {self.message}"


@dataclass
class Result:
    source: str
    engine: str | None
    outputs: list[str] = field(default_factory=list)
    errors: list[Diagnostic] = field(default_factory=list)
    # Problems with the figure: it was drawn, but should be looked at (--strict fails on these).
    warnings: list[Diagnostic] = field(default_factory=list)
    # Facts that are not problems: a format left out, something shown another way.
    notes: list[Diagnostic] = field(default_factory=list)
    cached: bool = False
    # With fit: per output measured, the body text size at the destination.
    fit: list[dict] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict:
        data = asdict(self)
        data["ok"] = self.ok
        return data


SCRIPT_NOT_ALLOWED = (
    ".py の図は Python のコードとして動かすので、指定がなければ描かない。"
    "自分で書いたか中身を読んだスクリプトなら --allow-script を付けて描く"
    "（数値のグラフは .chart.json なら、コードを動かさずに描ける）"
)


@dataclass
class Options:
    formats: tuple[str, ...] = DEFAULT_FORMATS
    timeout: float = DEFAULT_TIMEOUT
    fonts: tuple[str, ...] = FONT_FAMILIES
    theme: str = "default"  # "default", "mono", or "custom" when colours come from a theme file
    palette: object = None  # theme.Palette for "custom"
    inputs: tuple[str, ...] = ()  # files read besides the source (the theme's deck or colour file)
    isolated: bool = True  # run a script in the box (isolation.py); False only with --no-isolation
    script_inputs: tuple[str, ...] = ()  # files a script may read, copied next to it in the box
    mode: str = "present"  # "present" (shown to a room) or "read" (read on a screen): see fit.MODES
    png_scale: float = 1.0  # how many times larger than usual the PNG is drawn (--png-scale)


class RenderError(Exception):
    """Raised by an adapter when the source cannot be drawn."""

    def __init__(self, diagnostics: list[Diagnostic]):
        super().__init__("; ".join(str(d) for d in diagnostics))
        self.diagnostics = diagnostics


def png_dpi(width_inches: float, scale: float = 1.0) -> int:
    """DPI that makes a figure of the given width about PNG_TARGET_WIDTH pixels wide
    (scale times that, with the upper limit raised alike, for --png-scale)."""
    low, high = PNG_DPI_RANGE
    if width_inches <= 0:
        return low
    return int(max(low, min(high * scale, PNG_TARGET_WIDTH * scale / width_inches)))


def default_theme() -> str:
    """DRAWSMITH_THEME sets the theme for every run: `mono`, or a deck (.pptx) whose colours to use."""
    from .theme import is_theme_file

    theme = os.environ.get("DRAWSMITH_THEME", "default")
    return theme if theme in THEMES or is_theme_file(theme) else "default"


def render(
    source: str | Path,
    formats: tuple[str, ...] | list[str] = DEFAULT_FORMATS,
    out_dir: str | Path | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    theme: str | None = None,
    use_cache: bool = True,
    fit: str | None = None,
    force: bool = False,
    min_pt: float | None = None,
    allow_scripts: bool = False,
    script_inputs: tuple | list = (),
    isolated: bool = True,
    mode: str = "present",
    png_scale: float = 1.0,
) -> Result:
    """Render one source file. Never raises for problems in the source: they are in Result.errors.

    A matplotlib script (.py) is Python code and runs as such: it is drawn only
    with allow_scripts=True (`--allow-script`), for a script the person wrote or
    has read. It runs in a box the operating system keeps closed (isolation.py),
    seeing a copy of itself and of `script_inputs` only; where no box is
    available it is refused unless isolated=False (`--no-isolation`). A chart
    (.chart.json) draws the same kinds of graph without code.
    """
    return render_many(
        [source], formats=formats, out_dir=out_dir, timeout=timeout, theme=theme, use_cache=use_cache, fit=fit, force=force,
        min_pt=min_pt, allow_scripts=allow_scripts, script_inputs=script_inputs, isolated=isolated, mode=mode,
        png_scale=png_scale,
    )[0]


# ---------------------------------------------------------------- planning


@dataclass
class Job:
    """One figure to draw: a source file, or one diagram block of a Markdown file."""

    owner: int  # index of the source given to the run
    src: Path
    adapter: object | None
    out_base: Path | None
    formats: tuple[str, ...] = ()  # formats asked for that this engine makes
    options: Options | None = None
    key: str = ""
    source_hash: str = ""
    errors: list[Diagnostic] = field(default_factory=list)
    notes: list[Diagnostic] = field(default_factory=list)
    min_pt: float | None = None  # the smallest body text asked for at the destination (--min-pt)
    mode: str = "present"  # what the figure is for (--mode): sets the default floor and pattern text size


@dataclass
class Write:
    """A file a run would write: an exact path, or for a numbered figure a pattern in a folder."""

    owner: int
    folder: Path
    name: str | None  # exact file name
    pattern: re.Pattern | None  # names a numbered figure may take
    source: Path  # recorded as the file's owner
    label: str  # how the output is named in messages

    def matches(self, name: str) -> bool:
        if self.name is not None:
            return os.path.normcase(self.name) == os.path.normcase(name)
        return bool(self.pattern.match(name))


@dataclass
class Plan:
    sources: list[Path]
    formats: tuple[str, ...]
    fit: str | None
    refused: dict[int, list[Diagnostic]] = field(default_factory=dict)
    documents: dict = field(default_factory=dict)  # owner index -> markdown.Document
    jobs: list[Job] = field(default_factory=list)  # in order: plain sources, then each document's blocks
    writes: list[Write] = field(default_factory=list)
    inputs: list[Path] = field(default_factory=list)

    def refuse(self, owner: int, diagnostic: Diagnostic) -> None:
        found = self.refused.setdefault(owner, [])
        if diagnostic.message not in [d.message for d in found]:
            found.append(diagnostic)

    def to_dict(self) -> dict:
        """What `drawsmith plan` shows: every input, every write, and what is refused."""
        entries = []
        for owner, src in enumerate(self.sources):
            writes = [w for w in self.writes if w.owner == owner]
            entries.append(
                {
                    "source": str(src),
                    "writes": [str(w.folder / w.name) if w.name else str(w.folder / w.pattern.pattern) for w in writes],
                    "ok": owner not in self.refused and not any(j.errors for j in self.jobs if j.owner == owner),
                    "errors": [asdict(d) for d in self.refused.get(owner, [])]
                    + [asdict(d) for j in self.jobs if j.owner == owner for d in j.errors],
                }
            )
        return {"inputs": [str(p) for p in self.inputs], "sources": entries}


def plan(
    sources: list[str | Path],
    formats: tuple[str, ...] | list[str] = DEFAULT_FORMATS,
    out_dir: str | Path | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    theme: str | None = None,
    fit: str | None = None,
    force: bool = False,
    min_pt: float | None = None,
    allow_scripts: bool = False,
    script_inputs: tuple | list = (),
    isolated: bool = True,
    mode: str = "present",
    png_scale: float = 1.0,
) -> Plan:
    """Everything a run would read and write, checked, without writing anything."""
    from . import markdown
    from .adapters import adapter_for, source_stem, supported_extensions
    from .fit import DESTINATIONS, MODES
    from .theme import ThemeError, is_theme_file, load

    sources = [Path(s) for s in sources]
    formats = tuple(formats)
    result = Plan(sources=sources, formats=formats, fit=fit)

    def everyone(message: str, code: str | None = None) -> Plan:
        for owner, src in enumerate(sources):
            result.refuse(owner, Diagnostic(str(src), None, message, code))
        return result

    if not formats:
        return everyone("出力形式がない（--format に svg,png のように書く）", "UNKNOWN_FORMAT")
    bad = [f for f in formats if f not in FORMATS]
    if bad:
        # The formats this source can be drawn to: every format there is would
        # offer a Mermaid figure xlsx.
        for owner, src in enumerate(sources):
            adapter = adapter_for(src)
            offered = FORMATS if adapter is None else adapter.formats + (("pptx",) if adapter.name in PICTURE_SLIDE_ENGINES else ())
            result.refuse(owner, Diagnostic(str(src), None, f"対応していない出力形式: {', '.join(bad)}（この図で出せるのは {', '.join(offered)}）", "UNKNOWN_FORMAT"))
        return result
    if fit is not None and fit not in DESTINATIONS:
        return everyone(f"対応していない貼り先: {fit}（対応: {', '.join(DESTINATIONS)}）", "UNKNOWN_DESTINATION")
    if min_pt is not None and not (isinstance(min_pt, (int, float)) and 0 < min_pt <= 200):
        return everyone(f"--min-pt は 0 より大きい数にする（いまは {min_pt}）", "BAD_VALUE")
    if min_pt is not None and fit is None:
        # Without a destination nothing is measured, and the size asked for would pass unchecked.
        return everyone("--min-pt は --fit と一緒に使う（--fit slide か --fit page で、貼り先での文字の大きさを測る）", "BAD_VALUE")
    if mode not in MODES:
        return everyone(f"対応していないモード: {mode}（対応: {', '.join(MODES)}）", "BAD_VALUE")
    low, high = PNG_SCALE_RANGE
    if isinstance(png_scale, bool) or not isinstance(png_scale, (int, float)) or not low <= png_scale <= high:
        return everyone(f"--png-scale は {low:g} から {high:g} の数にする（いまは {png_scale}）", "BAD_VALUE")
    theme = theme or default_theme()
    palette = None
    theme_name = theme
    if theme not in THEMES:
        if not is_theme_file(theme):
            return everyone(f"対応していないテーマ: {theme}（対応: {', '.join(THEMES)}、または資料の .pptx・.potx、色を書いた .json）", "UNKNOWN_THEME")
        try:
            palette = load(theme)
        except ThemeError as e:
            return everyone(str(e), "THEME_UNREADABLE")
        theme_name = "custom"
        result.inputs.append(Path(theme))
    result.inputs[:0] = [s for s in sources if s.is_file()]

    fonts = FONT_FAMILIES
    if palette is not None and palette.font and palette.font not in FONT_FAMILIES:
        fonts = (palette.font, *FONT_FAMILIES)

    # What a script may read besides itself: named files only, copied next to it in the box.
    from .isolation import unavailable

    box_missing = unavailable() if isolated and allow_scripts else None
    input_problems, input_names, checked = [], set(), []
    for given in script_inputs:
        path = Path(given)
        if not path.is_file():
            input_problems.append(f"入力 {path} がない（--input にはファイルを渡す）")
        elif path.name in input_names:
            input_problems.append(f"入力の名前 {path.name} が 2 つある（箱の中では同じフォルダに並ぶので、名前を変える）")
        else:
            input_names.add(path.name)
            checked.append(str(path.resolve()))
            result.inputs.append(path)
    checked_inputs = tuple(checked)

    def job_for(owner: int, src: Path, data: bytes | None, target: Path) -> Job:
        job = Job(owner=owner, src=src, adapter=None, out_base=None)
        if data is None:
            if not src.is_file():
                job.errors.append(Diagnostic(str(src), None, "ファイルがない", "NO_SOURCE"))
                return job
            data = src.read_bytes()
        adapter = adapter_for(src)
        if adapter is None:
            message = f"対応していない拡張子 {src.suffix or '（なし）'}（対応: {', '.join(supported_extensions())}）"
            job.errors.append(Diagnostic(str(src), None, message, "UNKNOWN_EXTENSION"))
            return job
        job.adapter = adapter
        if adapter.name == "matplotlib":
            if not allow_scripts:
                job.errors.append(Diagnostic(str(src), None, SCRIPT_NOT_ALLOWED, "SCRIPT_NOT_ALLOWED"))
                return job
            if isolated and box_missing:
                message = f"{box_missing}。箱なしで動かすなら --no-isolation を付ける（そのときスクリプトは、中の見張りだけで動く）"
                job.errors.append(Diagnostic(str(src), None, message, "ISOLATION_UNAVAILABLE"))
                return job
            unusable = [why for why in input_problems] + ([f"入力の名前が、スクリプトの名前（{src.name}）と同じ"] if src.name in input_names else [])
            if unusable:
                for why in unusable:
                    job.errors.append(Diagnostic(str(src), None, why, "INPUT_UNUSABLE"))
                return job
        # An engine that draws pictures only gives a slide holding its picture (picture_pptx.py).
        offered = adapter.formats + (("pptx",) if adapter.name in PICTURE_SLIDE_ENGINES else ())
        made = tuple(f for f in formats if f in offered)
        if not made:
            message = f"{adapter.name} は {', '.join(formats)} を出せない（出せるのは {', '.join(offered)}）"
            job.errors.append(Diagnostic(str(src), None, message, "FORMAT_UNSUPPORTED"))
            return job
        left = [f for f in formats if f not in offered]
        if left:
            # One format only some engines make must not cost the others their files.
            message = f"{adapter.name} は {', '.join(left)} を出せないので、出さなかった（{'・'.join(made)} は出した）"
            job.notes.append(Diagnostic(str(src), None, message, "FORMAT_SKIPPED"))
        # The SVG is always made, even for a PNG alone: the guard and the size
        # measurements look at it. An SVG nobody asked for is removed after.
        internal = made if "svg" in made or "svg" not in adapter.formats else ("svg", *made)
        if "pptx" in made and adapter.name in PICTURE_SLIDE_ENGINES:
            # The slide is made from the SVG and the PNG (its stand-in), drawn whatever was asked.
            internal = ("svg", "png") + tuple(f for f in internal if f not in ("svg", "png", "pptx"))
        given = (str(Path(theme).resolve()),) if palette is not None else ()
        job.options = Options(
            formats=internal, timeout=timeout, theme=theme_name, fonts=fonts, palette=palette, inputs=given,
            isolated=isolated, script_inputs=checked_inputs if adapter.name == "matplotlib" else (), mode=mode,
            png_scale=float(png_scale),
        )
        job.formats = made
        job.out_base = target / source_stem(src, adapter)
        job.key = _source_key(data, adapter, job.options)
        job.min_pt = min_pt
        job.mode = mode
        job.source_hash = hashlib.sha256(data).hexdigest()
        return job

    def claim_outputs(job: Job, owner_source: Path) -> None:
        if job.out_base is None:
            return
        folder, stem = job.out_base.parent, job.out_base.name
        label = str(owner_source)
        for fmt in job.formats:
            result.writes.append(Write(job.owner, folder, f"{stem}.{fmt}", None, job.src, label))
        if job.adapter.numbered:
            kinds = "|".join(re.escape(f) for f in job.formats)
            pattern = re.compile(rf"^{re.escape(stem)}-\d+\.(?:{kinds})$", re.IGNORECASE)
            result.writes.append(Write(job.owner, folder, None, pattern, job.src, label))

    # Plain sources first, Markdown blocks after (the order results come back in is restored at the end).
    blocks: list[Job] = []
    for owner, src in enumerate(sources):
        target = Path(out_dir) if out_dir is not None else src.parent
        if src.suffix.lower() in markdown.EXTENSIONS and src.is_file():
            try:
                document = markdown.extract(src, Path(out_dir) if out_dir is not None else None)
            except markdown.MarkdownError as e:
                result.refuse(owner, Diagnostic(str(src), None, str(e), "SOURCE_UNREADABLE"))
                continue
            result.documents[owner] = document
            result.writes.append(Write(owner, document.rendered.parent, document.rendered.name, None, src, str(src)))
            for block in document.blocks:
                result.writes.append(Write(owner, block.path.parent, block.path.name, None, src, str(src)))
                job = job_for(owner, block.path, block.body.encode("utf-8"), block.path.parent)
                claim_outputs(job, src)
                blocks.append(job)
            continue
        job = job_for(owner, src, None, target)
        claim_outputs(job, src)
        result.jobs.append(job)
    result.jobs.extend(blocks)

    _check_writes(result, force)
    return result


def _check_writes(plan: Plan, force: bool) -> None:
    """Refuse every source whose writes would land on an input, on another
    source's output, or on a file that is not this tool's to replace."""
    from .manifest import ManifestError

    inputs = {_norm(p) for p in plan.inputs}
    exact: dict[str, Write] = {}
    for write in plan.writes:
        if write.name is None:
            continue
        path = write.folder / write.name
        key = _norm(path)
        source = plan.sources[write.owner]
        if key in inputs:
            message = f"{path.name} に書くことになるが、それは入力（図の文字かテーマの資料）なので書かない。出力先（--out）か名前を変える"
            plan.refuse(write.owner, Diagnostic(str(source), None, message, "INPUT_OVERWRITE"))
        elif key in exact and exact[key].owner != write.owner:
            message = f"出力 {path.name} が {exact[key].label} の出力と同じになる。ファイル名か --out を変える"
            plan.refuse(write.owner, Diagnostic(str(source), None, message, "OUTPUT_COLLISION"))
        else:
            exact[key] = write

    for write in plan.writes:
        if write.pattern is None:
            continue
        source = plan.sources[write.owner]
        for other in plan.writes:
            if other.owner == write.owner or other.name is None or _norm(other.folder) != _norm(write.folder):
                continue
            if write.matches(other.name):
                later = max(write, other, key=lambda w: w.owner)
                first = other if later is write else write
                message = f"{other.name} を {first.label} と {later.label} の両方が書きうる（何枚も描くスクリプトの出力は 名前-1, 名前-2, …）。ファイル名を変える"
                plan.refuse(later.owner, Diagnostic(str(plan.sources[later.owner]), None, message, "OUTPUT_COLLISION"))
        for path in plan.inputs:
            if _norm(path.parent) == _norm(write.folder) and write.matches(path.name):
                message = f"{path.name} は入力だが、何枚も描くスクリプトの出力の名前と重なる。名前を変える"
                plan.refuse(write.owner, Diagnostic(str(source), None, message, "INPUT_OVERWRITE"))

    # A folder where an earlier failure left old files to put back is not
    # written to until they are: writing could bury the only copy.
    from .publish import pending_recoveries

    for write in plan.writes:
        if write.owner not in plan.refused and pending_recoveries(write.folder):
            message = f"{write.folder} に、前の失敗で戻しきれていない出力がある。drawsmith recover {write.folder} で戻してから描く"
            plan.refuse(write.owner, Diagnostic(str(plan.sources[write.owner]), None, message, "RECOVERY_PENDING"))

    # Files already there: whose are they, and may they be replaced?
    manifests: dict[str, object] = {}
    for write in plan.writes:
        if write.owner in plan.refused:
            continue
        source = plan.sources[write.owner]
        try:
            existing = _existing(write)
        except OSError:
            continue
        for path in existing:
            try:
                problem = ownership_problem(path, write.source, force, manifests)
            except ManifestError as e:
                problem = (str(e), "RECORD_UNREADABLE")
            if problem:
                plan.refuse(write.owner, Diagnostic(str(source), None, problem[0], problem[1]))


def _existing(write: Write) -> list[Path]:
    if write.name is not None:
        path = write.folder / write.name
        return [path] if path.exists() else []
    if not write.folder.is_dir():
        return []
    return [p for p in write.folder.iterdir() if write.matches(p.name)]


def ownership_problem(path: Path, source: Path, force: bool, manifests: dict | None = None) -> tuple[str, str] | None:
    """Why `path` may not be replaced by output of `source` ((message, code)), or None.

    - recorded as this source's and unchanged since: replace;
    - recorded as another source's, and that source still exists: never;
    - recorded as this source's but changed since (someone edited it), or not
      recorded at all (this tool did not write it): only with --force.
    """
    from .manifest import Manifest, file_hash, same_path

    if path.is_dir():
        return (f"{path.name} という名前のフォルダがあるので、そこに書けない", "OUTPUT_BLOCKED")
    folder = path.parent
    cache = manifests if manifests is not None else {}
    key = _norm(folder)
    if key not in cache:
        cache[key] = Manifest.load(folder)
    manifest = cache[key]
    owned = manifest.owner(path.name)
    if owned is not None:
        _, record = owned
        owner = manifest.source_of(record)
        if not same_path(owner, source):
            if owner.exists():
                return (f"{path.name} は {owner} から描いた図。別の図の文字で上書きしない（名前か --out を変える）", "OUTPUT_COLLISION")
            return None  # its source is gone: the name is free
        entry = manifest.entry(record, path.name)
        if force or file_hash(path) == entry["hash"]:
            return None
        return (f"{path.name} は前に描いたあとで書き換えられている（人が直した？）。上書きするなら --force", "OUTPUT_EDITED")
    if force or _made_by_earlier_version(path):
        return None
    return (f"{path.name} はこの道具が作ったファイルではない。上書きするなら --force（名前か --out を変えるほうが安全）", "OUTPUT_NOT_OURS")


def _made_by_earlier_version(path: Path) -> bool:
    """Outputs of versions that marked files instead of keeping a record."""
    suffix = path.suffix.lower()
    try:
        if suffix == ".svg":
            with open(path, "rb") as f:
                return _STAMP_PREFIX in f.read(4096)
        if suffix == ".png":
            return _png_has_text(path.read_bytes(), _PNG_KEYWORD)
        svg = path.with_suffix(".svg")
        if svg.is_file():
            with open(svg, "rb") as f:
                return _STAMP_PREFIX in f.read(4096)
    except OSError:
        return False
    return False


def _png_has_text(data: bytes, keyword: bytes) -> bool:
    import struct

    if not data.startswith(_PNG_SIGNATURE):
        return False
    position = 8
    while position + 8 <= len(data):
        (length,) = struct.unpack(">I", data[position : position + 4])
        kind = data[position + 4 : position + 8]
        if kind == b"tEXt" and data[position + 8 : position + 8 + length].partition(b"\0")[0] == keyword:
            return True
        if kind == b"IEND":
            break
        position += 12 + length
    return False


def _norm(path: Path) -> str:
    return os.path.normcase(str(Path(path).resolve()))


# ---------------------------------------------------------------- running


def render_many(
    sources: list[str | Path],
    formats: tuple[str, ...] | list[str] = DEFAULT_FORMATS,
    out_dir: str | Path | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    theme: str | None = None,
    use_cache: bool = True,
    fit: str | None = None,
    force: bool = False,
    min_pt: float | None = None,
    allow_scripts: bool = False,
    script_inputs: tuple | list = (),
    isolated: bool = True,
    mode: str = "present",
    png_scale: float = 1.0,
) -> list[Result]:
    """Render several files, handing each engine all of its files at once.

    Engines that are slow to start (a browser for Mermaid) draw them in one go.
    A Markdown file stands for the diagrams in its code blocks. Results come back
    in the order of `sources`. With `fit` (slide or page), each result says how
    large its text comes out there, and warns when it is too small to read.
    """
    from . import markdown

    the_plan = plan(sources, formats, out_dir, timeout, theme, fit, force, min_pt, allow_scripts, script_inputs, isolated, mode, png_scale)
    sources = the_plan.sources
    job_results: dict[int, Result] = {}

    # Markdown blocks are sources too: their files are written (as outputs of
    # the document) before they are drawn.
    for owner, document in the_plan.documents.items():
        if owner in the_plan.refused:
            continue
        problem = _write_block_sources(document, force)
        if problem:
            the_plan.refuse(owner, problem)

    live = [(i, job) for i, job in enumerate(the_plan.jobs) if job.owner not in the_plan.refused]
    for i, job in live:
        if job.errors:
            job_results[i] = Result(source=str(job.src), engine=job.adapter.name if job.adapter else None, errors=list(job.errors))
    pending = [(i, job) for i, job in live if i not in job_results]
    if use_cache:
        for i, job in pending:
            cached = _cached(job, fit)
            if cached is not None:
                job_results[i] = cached
                if fit is not None:
                    _remember_asked(job, fit)
    _draw([(i, job) for i, job in pending if i not in job_results], job_results, fit, force)

    results: list[Result] = []
    for owner, src in enumerate(sources):
        if owner in the_plan.refused:
            results.append(Result(source=str(src), engine=None, errors=list(the_plan.refused[owner])))
            continue
        mine = [job_results[i] for i, job in enumerate(the_plan.jobs) if job.owner == owner]
        if owner in the_plan.documents:
            document = the_plan.documents[owner]
            combined, text = markdown.assemble(document, mine)
            if text is not None:
                problem = _write_text(document.rendered, text, src, force)
                if problem:
                    combined.errors.append(problem)
                else:
                    combined.outputs.insert(0, str(document.rendered))
            results.append(combined)
        else:
            results.append(mine[0])
    return results


def _write_block_sources(document, force: bool) -> Diagnostic | None:
    """Put each block's text in its file in the figures folder (as one set)."""
    changed = []
    for block in document.blocks:
        try:
            current = block.path.read_bytes() if block.path.is_file() else None
        except OSError:
            current = None
        if current != block.body.encode("utf-8"):
            changed.append((block.path.name, block.body.encode("utf-8")))
    if not changed and all(b.path.is_file() for b in document.blocks):
        return None
    return _write_set(document.figures_dir, changed, document.source, "markdown", force, figure_for=lambda name: name)


def _write_text(path: Path, text: str, source: Path, force: bool) -> Diagnostic | None:
    return _write_set(path.parent, [(path.name, text.encode("utf-8"))], source, "markdown", force, figure_for=lambda name: name)


def _write_set(folder: Path, files: list[tuple[str, bytes]], source: Path, key: str, force: bool, figure_for) -> Diagnostic | None:
    """Write files (name, bytes) into folder as one set, recorded as source's outputs."""
    if not files:
        return None
    try:
        folder.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".drawsmith-", dir=folder))
    except OSError as e:
        return Diagnostic(str(source), None, f"{folder} に書けない（{e}）", "PUBLISH_FAILED")
    keep = False
    try:
        staged = []
        for name, data in files:
            (staging / name).write_bytes(data)
            staged.append(staging / name)
        source_hash = hashlib.sha256(source.read_bytes()).hexdigest() if source.is_file() else ""

        def update(record) -> None:
            for path in staged:
                record.put(figure_for(path.name), source, "markdown", key, source_hash, [path], {"warnings": [], "notes": [], "fit": {}})

        _commit(folder, staging, staged, source, force, update)
        return None
    except _Refused as e:
        return Diagnostic(str(source), None, e.message, e.code)
    except Exception as e:  # noqa: BLE001 - reported on the document
        problem, keep = _publish_problem(source, e)
        return problem
    finally:
        if not keep:
            shutil.rmtree(staging, ignore_errors=True)


class _Refused(Exception):
    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.message, self.code = message, code


def _commit(folder: Path, staging: Path, staged: list[Path], source: Path, force: bool, update) -> list[Path]:
    """Put staged files in place together with the folder's updated record, as
    one set: the record never describes files that are not there, nor misses
    files that are. Raises _Refused, PublishError or ManifestError."""
    from .manifest import NAME, Manifest, locked
    from .publish import pending_recoveries, publish

    with locked(folder):
        if pending_recoveries(folder):
            raise _Refused(f"{folder} に、前の失敗で戻しきれていない出力がある。drawsmith recover {folder} で戻してから描く", "RECOVERY_PENDING")
        manifests: dict = {}
        for path in staged:
            final = folder / path.name
            if final.exists():
                problem = ownership_problem(final, source, force, manifests)
                if problem:
                    raise _Refused(problem[0], problem[1])
        record = Manifest.load(folder)
        update(record)
        (staging / NAME).write_text(record.dumps(), encoding="utf-8")
        published = publish([*staged, staging / NAME], folder, staging)
    return [p for p in published if p.name != NAME]


def _publish_problem(source: Path, error: Exception) -> tuple[Diagnostic, bool]:
    """The diagnostic for a failed commit, and whether its staging folder must be kept."""
    from .publish import PublishError

    if isinstance(error, PublishError) and error.staging is not None:
        names = "、".join(p.name for p in error.unrestored)
        message = (
            f"出力を置く途中で失敗し、{names} を前のものに戻せなかった（{error}）。"
            f"前のファイルは {error.staging} に残してある。drawsmith recover {error.staging.parent} で戻せる"
        )
        return Diagnostic(str(source), None, message, "PUBLISH_INCOMPLETE"), True
    if isinstance(error, PublishError):
        return Diagnostic(str(source), None, f"出力を置けなかったので、前の一式（記録も）に戻した（{error}）", "PUBLISH_FAILED"), False
    return Diagnostic(str(source), None, f"出力を置けなかった（{type(error).__name__}: {error}）。何も置き換えていない", "PUBLISH_FAILED"), False


def _cached(job: Job, fit: str | None) -> Result | None:
    """The result of drawing this job earlier, if every output asked for is
    there, made from this same request, and unchanged since."""
    from .manifest import Manifest, ManifestError, file_hash, same_path

    if not job.adapter.cacheable:
        return None
    folder, figure = job.out_base.parent, job.out_base.name
    try:
        manifest = Manifest.load(folder)
    except ManifestError:
        return None
    record = manifest.record(figure)
    if not record or not same_path(manifest.source_of(record), job.src):
        return None
    report = record.get("reports", {}).get(job.key)
    if report is None:
        return None
    paths = []
    for fmt in job.formats:
        path = folder / f"{figure}.{fmt}"
        entry = manifest.entry(record, path.name)
        if entry is None or entry["key"] != job.key or not path.is_file() or file_hash(path) != entry["hash"]:
            return None
        paths.append(path)
    result = Result(source=str(job.src), engine=job.adapter.name, outputs=[str(p) for p in paths], cached=True)
    _apply_report(result, job, report, fit, record.get("growth", []))
    return result


def _apply_report(result: Result, job: Job, report: dict, fit: str | None, history: list | None = None) -> None:
    """The warnings, notes and sizes of a drawing, as a result reports them
    (the sizes judged now, against the smallest size asked for this time)."""
    from .fit import judge

    def diagnostics(items: list[dict]) -> list[Diagnostic]:
        return [Diagnostic(str(job.src), d.get("line"), d["message"], d.get("code")) for d in items]

    result.warnings = diagnostics(report.get("warnings", []))
    result.notes = list(job.notes) + diagnostics(report.get("notes", []))
    if fit is None:
        return
    measured = report.get("fit", {}).get(fit, [])
    result.fit = []
    failed = []
    for entry in measured:
        judged = judge(entry, fit, job.min_pt, _advice(job, entry, fit, history), job.mode)
        judged = {"file": entry["file"], "svg": entry["file"], **judged}
        result.fit.append(judged)
        prefix = f"{entry['file']}: " if len(measured) > 1 else ""
        if judged["status"] == "fail":
            failed.append(judged)
        elif judged["status"] == "unknown":
            result.warnings.append(Diagnostic(str(job.src), None, prefix + judged["message"], "FIT_UNKNOWN"))
    if any(entry.get("kind") == "pptx" and entry.get("body_pt") is not None for entry in measured):
        # The slide's text size is judged against the size asked for; the
        # warning that it shrank from the pattern's own size says the same less exactly.
        result.warnings = [w for w in result.warnings if w.code != "TEXT_SHRUNK"]
    if failed:
        result.warnings.append(Diagnostic(str(job.src), None, _too_small(failed, len(measured) > 1), "TEXT_TOO_SMALL"))


def _too_small(failed: list[dict], named: bool) -> str:
    """One warning for every output too small to read: the same figure is
    measured once per output (SVG and slide), and the fix is the same."""
    first = failed[0]
    message = f"{first['file']}: {first['message']}" if named else first["message"]
    if len(failed) == 1:
        return message
    size, _, rest = message.partition("。")
    others = "、".join(f"{f['file']} は {f['body_pt']:.1f} pt" for f in failed[1:])
    return f"{size}（{others}）。{rest}"


# The text size each engine uses when the source does not set one.
_DEFAULT_TEXT = {"mermaid": 16.0, "graphviz": 14.0, "plantuml": 14.0, "matplotlib": 10.0, "shapes": 14.0, "chart": 12.0}


def _text_size(job: Job) -> float | None:
    """The text size the source sets (or the engine's default when it sets none),
    in the unit the source writes it in: what larger sizes are worked out from."""
    return _text_size_and_rest(job)[0]


def _text_size_and_rest(job: Job) -> tuple[float | None, str | None]:
    """The text size the source sets (see _text_size), and a fingerprint of the
    rest of the source: two drawings with the same fingerprint differ only in
    their text size, so how their text came out can be set side by side."""
    import hashlib

    engine = job.adapter.name if job.adapter is not None else ""
    try:
        text = job.src.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None, None
    found, rest = None, text

    def without(pattern: str, flags: int = 0) -> None:
        nonlocal found, rest
        match = re.search(pattern, text, flags)
        if match:
            found = match.group(1)
            rest = text[: match.start(1)] + "#" + text[match.end(1):]

    if engine == "mermaid":
        without(r"""(?m)^[ \t]*%%\{[^\n]*?["']?fontSize["']?\s*:\s*["']?(\d+(?:\.\d+)?)""")
    elif engine == "plantuml":
        without(r"skinparam\s+defaultFontSize\s+(\d+(?:\.\d+)?)", re.IGNORECASE)
    elif engine == "graphviz":
        without(r"node\s*\[[^\]]*?fontsize\s*=\s*\"?(\d+(?:\.\d+)?)")
    elif engine == "matplotlib":
        without(r"""font\.size["']\s*\]\s*=\s*(\d+(?:\.\d+)?)""")
    elif engine in ("shapes", "chart"):
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if isinstance(data, dict):
            if isinstance(data.get("font_size"), (int, float)) and not isinstance(data.get("font_size"), bool):
                found = data["font_size"]
            elif "pattern" in data:
                from .patterns import default_pt

                found = default_pt(job.mode)  # a pattern's text is 18 pt (12 to read) unless it says otherwise
            rest = json.dumps({k: v for k, v in data.items() if k != "font_size"}, sort_keys=True, ensure_ascii=False)
    shape = hashlib.sha256(rest.encode("utf-8")).hexdigest()[:16]
    if found is not None:
        return float(found), shape
    return _DEFAULT_TEXT.get(engine), shape


def _growth(points: list[tuple[float, float]]) -> tuple[float, float] | None:
    """How the text at the destination grows with the size set in the source.

    Larger text makes the whole figure larger, which is then shrunk to fit, so
    the gain tapers off: text = size / (A + B * size), a straight line between
    1/text and 1/size. From two or more sizes, (A, B); B > 0 means a ceiling of 1/B.
    """
    pairs = [(1 / s, 1 / p) for s, p in points if s and p]
    if len({x for x, _ in pairs}) < 2:
        return None
    n = len(pairs)
    mean_x = sum(x for x, _ in pairs) / n
    mean_y = sum(y for _, y in pairs) / n
    spread = sum((x - mean_x) ** 2 for x, _ in pairs)
    a = sum((x - mean_x) * (y - mean_y) for x, y in pairs) / spread
    b = mean_y - a * mean_x
    return (a, b) if a > 0 else None


def _advice(job: Job, entry: dict, fit: str, history: list | None = None) -> str | None:
    """How to make the text larger, in this engine's own words, for this kind of
    diagram: from the size the source sets now, and, once it has been drawn at
    two sizes, from how this figure's text actually grew (with its ceiling)."""
    from .fit import floor_pt

    body, limited = entry.get("body_pt"), entry.get("limited_by")
    kind = entry.get("kind")
    target = job.min_pt or floor_pt("slide" if kind == "pptx" else fit, job.mode)
    current = _text_size(job)
    engine = job.adapter.name if job.adapter is not None else ""

    points = [
        (h["size"], h["fit"][fit])
        for h in (history or [])
        if kind != "pptx" and isinstance(h, dict) and h.get("size") and h.get("fit", {}).get(fit)
    ]
    model = _growth(points)
    ceiling_note = ""
    if model is not None:
        a, b = model
        ceiling = 1 / b if b > 0 else None
        if ceiling is not None and target >= ceiling * 0.97:
            return (
                f"この図では文字を大きくしても、{ceiling:.1f} pt あたりで頭打ちになる（{len(points)} 回の描画から見積もり）。"
                f"{target:g} pt には届かないので、図を分ける"
                + ("（やりとりの場面ごとに 1 枚）" if engine == "mermaid" and _mermaid_kind(job) == "sequenceDiagram" else "")
            )
        wanted = math.ceil(a / (1 / target - b)) if (1 / target - b) > 0 else None
        if ceiling is not None:
            ceiling_note = f"（この図の上限はおよそ {ceiling:.0f} pt。{len(points)} 回の描画から見積もり）"
        else:
            ceiling_note = f"（{len(points)} 回の描画から見積もり）"
    else:
        factor = target / body if (target and body) else 1.5
        base = current or _DEFAULT_TEXT.get(engine, 14.0)
        wanted = math.ceil(base * max(factor, 1.1))
        ceiling_note = "（図も大きくなって縮むので伸びは鈍る。描き直すと、2 回分からこの図の上限を見積もって案内する）"
    if wanted is not None and current is not None:
        wanted = max(wanted, math.ceil(current) + 1)  # never a smaller size than the one set now
    size = wanted or "大きい値"

    if job.mode == "read":
        return _read_advice(job, engine, size, ceiling_note)
    if engine == "shapes" and _is_pattern(job, placed=False):
        return _pattern_advice(job, "slide" if kind == "pptx" else fit, target)
    if kind == "pptx":
        return f"文字を大きくする：一番外の \"font_size\" を {size} にする{ceiling_note}か、図を分ける"
    if engine == "mermaid":
        return _mermaid_advice(job, body, limited, target, f'1 行目の %%{{init: {{"fontSize": {size}}}}}%% で文字を大きくする{ceiling_note}')
    if engine == "graphviz":
        turn = "rankdir=TB" if limited == "width" else "rankdir=LR"
        return f"{turn} で向きを変えるか、node [fontsize={size}]; で文字を大きくする{ceiling_note}か、図を分ける"
    if engine == "plantuml":
        return f"skinparam defaultFontSize {size} で文字を大きくする{ceiling_note}か、図を分ける"
    if engine == "matplotlib":
        shape = "縦長" if limited == "width" else "横長"
        return f"figsize を{shape}にするか、plt.rcParams[\"font.size\"] = {size} で文字を大きくする{ceiling_note}か、図を分ける"
    if engine == "shapes":
        if _is_pattern(job):
            # A pattern lays itself out: what is left is the text size, the area, or splitting it.
            return f"一番外の \"font_size\" を {size} にする{ceiling_note}か、図を分ける（手順や段を 2 枚に分ける）"
        turn = "縦" if limited == "width" else "横"
        return f"一番外の \"font_size\" を {size} にして文字を大きくする{ceiling_note}か、図を分ける。箱を{turn}に並べ直す手もある"
    if engine == "chart":
        return f"一番外の \"font_size\" を {size} にして文字を大きくする{ceiling_note}か、項目を減らす"
    return None


def _is_pattern(job: Job, placed: bool | None = None) -> bool:
    """Whether the source is a pattern (and, with placed, whether it sets its own "size")."""
    try:
        data = json.loads(job.src.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not (isinstance(data, dict) and "pattern" in data):
        return False
    return placed is None or ("size" in data) == placed


def _read_advice(job: Job, engine: str, size, ceiling_note: str) -> str:
    """For a figure read on screen (--mode read): the whole process stays on one
    figure, so splitting is not offered; it is read zoomed in, and made larger in
    ways that keep it whole."""
    keep = "読む用（--mode read）なので分けずに 1 枚に載せる。画面で拡大して読めるよう SVG で貼り（貼れない先は --png-scale 2 の PNG）、文字を大きくするなら"
    if engine == "mermaid":
        kind = _mermaid_kind(job)
        if kind in ("flowchart", "graph"):
            return keep + "、一直線に伸びた列を Graphviz で段に折り返す（{ rank=same; A; B; C; }）"
        return keep + f" 1 行目の %%{{init: {{\"fontSize\": {size}}}}}%% にする{ceiling_note}"
    if engine == "graphviz":
        return keep + f"、node [fontsize={size}]; にするか、長い列を {{ rank=same; ... }} で段に折り返す{ceiling_note}"
    if engine == "plantuml":
        return keep + f" skinparam defaultFontSize {size} にする{ceiling_note}"
    if engine == "matplotlib":
        return keep + f" plt.rcParams[\"font.size\"] = {size} にする{ceiling_note}"
    if engine == "shapes" and _is_pattern(job):
        return keep + "、項目の文を短くする（パターンは文字を大きくすると図ごと大きくなり、収めると同じ大きさに戻る）"
    return keep + f" 一番外の \"font_size\" を {size} にする{ceiling_note}"


def _pattern_advice(job: Job, destination: str, target: float) -> str:
    """A pattern fitted to a page or slide: its text grows with the whole figure, so a
    larger font_size gives the same size once fitted. Where to split it is worked out
    by laying out its first steps at the size wanted, in the destination's area."""
    from .fit import DESTINATIONS
    from .patterns import split_point

    place = DESTINATIONS[destination]
    same = "パターンは、文字を大きくすると図ごと大きくなり、収めると同じ大きさに戻る（font_size では大きくならない）。"
    room = (place.width_cm, place.height_cm)
    turn = None
    try:
        text = job.src.read_text(encoding="utf-8")
        split = split_point(json.loads(text), text, str(job.src), target, room)
        from .patterns import fits_whole, turned

        turn = turned(json.loads(text))
        if turn is not None and fits_whole(turn, text, str(job.src), target, room):
            return same + f"横に並べる：一番外に \"direction\": \"right\" を書けば、{place.label}に {target:g} pt で収まる（試し描きで確かめた）"
        across = split_point(turn, text, str(job.src), target, room) if turn is not None else None
        if across is not None and (split is None or across[1] > split[1]):
            split = across  # more steps to a figure laid across
        else:
            turn = None
    except (OSError, ValueError):
        split = None
    if split is None:
        from .patterns import crowded_note

        try:
            note = crowded_note(json.loads(text))
        except (ValueError, UnboundLocalError):
            note = ""
        from .patterns import SPLIT_KEYS

        try:
            whole = json.loads(text).get("pattern") not in SPLIT_KEYS
        except (ValueError, UnboundLocalError, AttributeError):
            whole = False
        # A cycle, a hub, a matrix are one whole: halves of them say nothing.
        return same + (note or ("項目を減らすか、文を短くする" if whole else "項目を減らすか、図を分ける"))
    key, first = split
    from .patterns import _numbering_note, part_note

    data = json.loads(text)
    way = "\"direction\": \"right\" で横に並べ、" if turn is not None else ""
    return (
        same + f"図を分ける：{way}{key} の最初の {first} 個までなら、{place.label}に {target:g} pt で収まる（残りは次の図へ）"
        + part_note(data, first) + _numbering_note(data, first)
    )


_MERMAID_ARROW = re.compile(r"\s*(?:<?[-=.]{2,}[>xo]?|--[^-]*?-->|==[^=]*?==>)\s*(?:\|[^|]*\|)?\s*")
_MERMAID_NODE = re.compile(r"^([A-Za-z_\u3040-\u30ff\u4e00-\u9fff][\w\u3040-\u30ff\u4e00-\u9fff]*)")
_SEQUENCE_MESSAGE = re.compile(r"^\s*[^\s:]+?\s*(?:-{1,2}>>|-{1,2}>|-{1,2}[x)]|<<-{1,2}>>)\s*[+-]?[^:]+:")


def _mermaid_lines(job: Job) -> list[str]:
    try:
        return job.src.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return []


def _mermaid_direction(job: Job) -> str:
    """The direction a flowchart or state diagram declares (TB when it says none)."""
    lines = [line.strip() for line in _mermaid_lines(job) if line.strip() and not line.strip().startswith("%%")]
    head = next((line.split() for line in lines if line.split()[0] in ("flowchart", "graph")), None)
    if head:
        return head[1].upper() if len(head) > 1 else "TB"
    found = next((line.split()[1].upper() for line in lines if line.startswith("direction ") and len(line.split()) > 1), "TB")
    return "TB" if found == "TD" else found


def _mermaid_nodes(job: Job) -> int:
    """About how many boxes a flowchart or state diagram has: the names on either side of its lines."""
    names = set()
    for line in _mermaid_lines(job):
        text = line.strip()
        if not text or text.startswith(("%%", "flowchart", "graph", "stateDiagram", "subgraph", "end", "classDef", "class ", "style ", "direction", "linkStyle", "note", "click")):
            continue
        for part in _MERMAID_ARROW.split(text):
            match = _MERMAID_NODE.match(part.strip().removeprefix("[*]").strip() or "")
            if match:
                names.add(match.group(1))
    return len(names)


def _mermaid_advice(job: Job, body: float | None, limited: str | None, target: float, size_line: str) -> str:
    """How to make a Mermaid figure's text larger, for its kind and the way it runs now."""
    kind = _mermaid_kind(job)
    if kind == "sequenceDiagram":
        count = sum(1 for line in _mermaid_lines(job) if _SEQUENCE_MESSAGE.match(line))
        split = ""
        if count >= 2 and body and target > body and limited == "height":
            # The height grows with the messages: so many to a figure reach the size.
            per = int(count * body / target)
            if 1 <= per < count:
                split = (f"やりとりが {count} 個ある。{target:g} pt にするには、やりとりの場面ごとに、1 枚に {per} 個ほどずつに分ける"
                         "（文字を大きくしても図が縦に伸びて縮むので、届きにくい）")
        if split:
            return f"シーケンス図は縦に伸びる形で、横には並べられない。{split}"
        return f"シーケンス図は縦に伸びる形で、横には並べられない。{size_line}か、やりとりの場面ごとに図を分ける"
    nodes = _mermaid_nodes(job) if kind.startswith(("flowchart", "graph", "stateDiagram")) else 0
    crowd = f"箱が {nodes} 個ほどある。20 を超えたら全体の図と部分の図に分けるか、Graphviz で段に折り返す（rank=same）。" if nodes > 20 else ""
    direction = _mermaid_direction(job)
    lying = direction in ("LR", "RL")
    if kind in ("flowchart", "graph"):
        if limited == "width":
            turn = "縦に並べる（flowchart TD）" if lying else "縦に並べても横に広いので、横に並ぶ箱（分かれ道）を減らす"
        else:
            turn = "横に並べる（flowchart LR）" if not lying else "横に並べても縦に長いので、縦に並ぶ箱を減らす"
    elif kind.startswith("stateDiagram"):
        if limited == "width":
            turn = "縦に並べる（2 行目に direction TB）" if lying else "縦に並べても横に広いので、状態を減らす"
        else:
            turn = "横に並べる（2 行目に direction LR）" if not lying else "横に並べても縦に長いので、状態を減らす"
    else:
        turn = ""
    return f"{crowd}{turn + 'か、' if turn else ''}{size_line}か、図を分ける"


def _mermaid_kind(job: Job) -> str:
    """The diagram type a Mermaid source declares (its first word after directives)."""
    try:
        lines = job.src.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return ""
    in_front = False
    for index, line in enumerate(lines):
        text = line.strip()
        if index == 0 and text == "---":
            in_front = True
            continue
        if in_front:
            in_front = text != "---"
            continue
        if not text or text.startswith("%%"):
            continue
        return text.split()[0]
    return ""


def _draw(pending: list[tuple[int, Job]], job_results: dict[int, Result], fit: str | None, force: bool) -> None:
    batches: dict[str, list[tuple[int, Job]]] = {}
    for i, job in pending:
        batches.setdefault(job.adapter.name, []).append((i, job))

    for name, items in batches.items():
        adapter = items[0][1].adapter
        missing = adapter.missing()
        if missing:
            for i, job in items:
                job_results[i] = Result(str(job.src), name, errors=[Diagnostic(str(job.src), None, f"{name} が使えない: {missing}", "ENGINE_MISSING")])
            continue
        # One batch per set of options (a Markdown block and a file may differ only in where they go).
        groups: dict[tuple, list[tuple[int, Job]]] = {}
        for i, job in items:
            groups.setdefault(job.options.formats, []).append((i, job))
        for group in groups.values():
            _draw_group(adapter, group, job_results, fit, force)


def _draw_group(adapter, items: list[tuple[int, Job]], job_results: dict[int, Result], fit: str | None, force: bool) -> None:
    stagings: list[Path] = []
    staged_jobs = []
    options = items[0][1].options
    try:
        for _, job in items:
            job.out_base.parent.mkdir(parents=True, exist_ok=True)
            staging = Path(tempfile.mkdtemp(prefix=".drawsmith-", dir=job.out_base.parent))
            stagings.append(staging)
            staged_jobs.append((job.src, staging / job.out_base.name))
        outcomes = adapter.render_batch(staged_jobs, options)
    except Exception as e:  # noqa: BLE001 - reported per file; the other engines still run
        outcomes = [RenderError([Diagnostic(str(job.src), None, f"描く途中で思わぬ誤りが起きた（{type(e).__name__}: {e}）")]) for _, job in items]

    for position, ((i, job), outcome) in enumerate(zip(items, outcomes)):
        result = Result(source=str(job.src), engine=adapter.name)
        job_results[i] = result
        keep = False
        try:
            if position < len(stagings):
                keep = _finish(result, job, stagings[position], staged_jobs[position][1], outcome, fit, force)
            else:
                result.errors.extend(outcome.diagnostics if isinstance(outcome, RenderError) else [])
        except Exception as e:  # noqa: BLE001 - whatever happens to one figure is reported on it
            result.errors.append(Diagnostic(str(job.src), None, f"仕上げの途中で思わぬ誤りが起きた（{type(e).__name__}: {e}）", "INTERNAL"))
        finally:
            # A staging folder holding old files that could not be put back is
            # the only copy of them: it stays, and the error says where it is.
            if position < len(stagings) and not keep:
                shutil.rmtree(stagings[position], ignore_errors=True)
        if result.errors:
            result.notes = list(job.notes) + result.notes
            result.warnings += _left_behind(job)


def _finish(result: Result, job: Job, staging: Path, staged_base: Path, outcome, fit: str | None, force: bool) -> bool:
    """Check a staged drawing, measure it, and put it in place with its record.
    Returns whether the staging folder must be kept (old files that could not be put back)."""
    if isinstance(outcome, RenderError):
        result.errors.extend(outcome.diagnostics)
        return False
    outputs, warnings, *rest = outcome
    meta = rest[0] if rest else {}
    outputs = [Path(p) for p in outputs]
    blocked = _guard(job.src, outputs)
    if blocked:
        result.errors.extend(blocked)
        return False
    stray = [p for p in outputs if not _is_own(p.name, job)]
    if stray:
        result.errors.append(Diagnostic(str(job.src), None, f"描いた出力の名前がこの図のものでない（{stray[0].name}）", "INTERNAL"))
        return False
    engine_notes = [d for d in warnings if d.code in _NOTE_CODES]
    warnings = [d for d in warnings if d.code not in _NOTE_CODES] + _engine_layout_problems(job, outputs)
    measured = _measure_all(outputs)
    if "pptx" in job.formats and job.adapter.name in PICTURE_SLIDE_ENGINES:
        slides, problems, slide_notes, editable = _picture_slides(job, outputs)
        if problems:
            result.errors.extend(problems)
            return False
        outputs += slides
        # Placed as a picture, or what boxes could not show: said, not something to fix in the source.
        engine_notes += slide_notes
        # A slide of boxes has text sizes of its own; a picture's are its SVG's,
        # named by the slide when the SVG itself is not kept.
        extra = _measure_all(editable)
        for destination, entries in measured.items():
            kept = []
            for entry in entries:
                if entry["file"].endswith(".svg") and "svg" not in job.formats:
                    slide = entry["file"][:-4] + ".pptx"
                    if any(s.name == slide for s in editable):
                        continue
                    entry = {**entry, "file": slide}
                kept.append(entry)
            measured[destination] = kept + extra.get(destination, [])
    for kind in ("svg", "png"):
        if kind not in job.formats:
            for path in [p for p in outputs if p.suffix.lower() == "." + kind]:
                path.unlink(missing_ok=True)
            outputs = [p for p in outputs if p.suffix.lower() != "." + kind]
    report = {
        "warnings": [_plain(d) for d in warnings],
        "notes": [_plain(d) for d in engine_notes],
        "fit": measured,
    }
    folder = job.out_base.parent
    depends = _depends(job.src, meta.get("depends", []))

    text_size, shape = _text_size_and_rest(job)
    history: list = []

    def update(record) -> None:
        record.put(job.out_base.name, job.src, job.adapter.name, job.key, job.source_hash, outputs, report, depends)
        history[:] = _remember_growth(record.record(job.out_base.name), text_size, measured, shape)
        if fit is not None:
            record.record(job.out_base.name)["asked"] = _asked(job, fit)

    try:
        published = _commit(folder, staging, outputs, job.src, force, update)
    except _Refused as e:
        result.errors.append(Diagnostic(str(job.src), None, e.message, e.code))
        return False
    except Exception as e:  # noqa: BLE001 - a folder that cannot be written is reported on the figure
        problem, keep = _publish_problem(job.src, e)
        result.errors.append(problem)
        return keep
    result.outputs = [str(p) for p in published]
    _apply_report(result, job, report, fit, history)
    return False


def _asked(job: Job, fit: str) -> dict:
    """Where the figure was last asked to go, and how small its text may be
    there: verify judges the recorded sizes against it again."""
    return {"fit": fit, "min_pt": job.min_pt, "mode": job.mode}


def _remember_asked(job: Job, fit: str) -> None:
    """Record the destination asked for on a drawing taken from the cache (its
    outputs are not written again, so the record is written on its own)."""
    from .manifest import Manifest, ManifestError, locked

    folder = job.out_base.parent
    try:
        with locked(folder):
            manifest = Manifest.load(folder)
            record = manifest.record(job.out_base.name)
            if record is not None and record.get("asked") != _asked(job, fit):
                record["asked"] = _asked(job, fit)
                manifest.save()
    except (ManifestError, OSError):
        pass  # what verify checks the size against stays as it was; the drawing is fine


def _remember_growth(record: dict, text_size: float | None, measured: dict, shape: str | None = None) -> list:
    """Keep, per figure, the text size the source set and the size its text came
    out at each destination: two sizes show how far larger text can go. Only
    drawings of the same figure count: once anything but the text size changes
    (a box added, the direction turned), the sizes drawn before say nothing about it."""
    history = [h for h in record.get("growth", []) if isinstance(h, dict) and h.get("shape") == shape]
    if text_size is not None:
        first = {dest: next((e["body_pt"] for e in entries if e.get("kind") == "svg" and e.get("body_pt")), None) for dest, entries in measured.items()}
        history = [h for h in history if h.get("size") != text_size] + [{"size": text_size, "fit": first, "shape": shape}]
        history = history[-6:]
    record["growth"] = history
    return history


def _depends(src: Path, read: list) -> dict[str, str]:
    """The files a drawing read next to its source, with their hashes now:
    a figure is current only while they are unchanged too."""
    from .manifest import file_hash

    base = src.resolve().parent
    found = {}
    for item in read:
        path = Path(item)
        try:
            relative = path.resolve().relative_to(base)
        except ValueError:
            continue
        if path.is_file() and path.resolve() != src.resolve():
            found[relative.as_posix()] = file_hash(path)
    return found


# Engine messages that are facts, not problems with the figure.
_NOTE_CODES = {"SHOWN_OTHERWISE", "VALUES_ROUNDED", "PERCENT_AS_FRACTION", "LABELS_SKIPPED"}


PICTURE_SLIDE_ENGINES = ("mermaid", "plantuml", "graphviz", "matplotlib")


def _picture_slides(job: Job, outputs: list[Path]) -> tuple[list[Path], list[Diagnostic], list[Diagnostic], list[Path]]:
    """A slide (.pptx) for each SVG drawn: (slides, errors, notes, the slides made of
    boxes rather than a picture). A Graphviz
    figure becomes boxes and arrows that can be edited (graphviz_shapes.py); any
    other, or one with what boxes cannot stand for, is held as a picture with its PNG."""
    from .picture_pptx import PictureError, write
    from .svgcheck import describe

    slides: list[Path] = []
    editable: list[Path] = []
    found: list[Diagnostic] = []
    template = job.options.palette.source if job.options and job.options.palette is not None else None
    if template and not template.lower().endswith((".pptx", ".potx", ".pptm")):
        template = None
    for svg in [p for p in outputs if p.suffix.lower() == ".svg"]:
        png = svg.with_suffix(".png")
        slide = svg.with_suffix(".pptx")
        if job.adapter.name == "graphviz":
            made, notes = _editable_graphviz(job, slide, svg.stem, template)
            found += notes
            if made:
                slides.append(slide)
                editable.append(slide)
                continue
        if not png.is_file():
            continue
        try:
            write(svg, png, slide, svg.stem, template, describe(svg.read_bytes(), job.adapter.name))
        except (PictureError, OSError) as e:
            return [], [Diagnostic(str(job.src), None, f"PowerPoint の形式で出せなかった（{e}）", "FORMAT_FAILED")], [], []
        slides.append(slide)
    return slides, [], found, editable


def _editable_graphviz(job: Job, slide: Path, title: str, template: str | None) -> tuple[bool, list[Diagnostic]]:
    """Write a Graphviz figure's slide as boxes and arrows, laid out where dot
    put them: (written, warnings). Not written, the caller places the picture."""
    from .adapters.graphviz import layout_of
    from .graphviz_shapes import Unsupported, convert
    from .pptx_out import PptxError
    from .pptx_out import write as write_pptx
    from .shapes import ShapesError, build

    options = job.options or Options()
    try:
        layout, text = layout_of(job.src, options)
        document, converted_notes = convert(layout, text, options.fonts)
        drawing = build(json.dumps(document, ensure_ascii=False), str(job.src), theme=options.theme, fonts=options.fonts,
                        deck=options.palette, mode=options.mode)
        write_pptx(drawing, slide, title, template=template)
    except Unsupported as e:
        return False, [Diagnostic(str(job.src), None, f"{slide.name}: {e}ので、図形ではなく絵として置いた（PowerPoint で箱を動かせない）", "PPTX_AS_PICTURE")]
    except (RenderError, ShapesError, PptxError, ValueError, KeyError, OSError) as e:
        return False, [Diagnostic(str(job.src), None, f"{slide.name}: 図形にできなかったので、絵として置いた（{e}）", "PPTX_AS_PICTURE")]
    # What the boxes and straight arrows show that dot's curves did not, and what was
    # left out: said as notes, since nothing in the DOT source can change them.
    said: list[str] = []
    for note in converted_notes:
        if note not in said:
            said.append(note)
    return True, [Diagnostic(str(job.src), None, f"{slide.name}（図形）: {n}。PowerPoint で直せる", "PPTX_SHAPES_NOTE") for n in said]


def _plantuml_sequence(job: Job) -> bool:
    """Whether a PlantUML source is a sequence diagram (participants and messages)."""
    try:
        text = job.src.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    return bool(re.search(r"^\s*(participant|actor|boundary|control|entity|database|collections|queue)\b", text, re.M)) or bool(
        re.search(r"^\s*\S+\s*-+>>?\s*\S+\s*:", text, re.M))


def _engine_layout_problems(job: Job, outputs: list[Path]) -> list[Diagnostic]:
    """What a reader would see wrong in a figure Mermaid or Graphviz laid out: lines
    through text, text on text, text cut off (svgcheck.py). The engines report none of it."""
    if job.adapter is None or job.adapter.name not in ("mermaid", "graphviz", "plantuml"):
        return []
    from .svgcheck import problems

    engine = job.adapter.name
    kind = _mermaid_kind(job) if engine == "mermaid" else ""
    if engine == "mermaid" and not kind.startswith(("flowchart", "graph", "stateDiagram", "sequenceDiagram")):
        return []  # the kinds whose drawing is read here; others lay out their text differently
    sequence = kind == "sequenceDiagram"
    hints = {
        ("graphviz", "TEXT_CLIPPED"): '（graph [pad="0.3"]; で周りに余白を足す）',
        ("graphviz", "LINE_OVER_TEXT"): "（ラベルを短くするか、nodesep・ranksep で間を広げるか、rankdir で向きを変える）",
        ("graphviz", "TEXT_OVERLAP"): "（ラベルを短くするか、nodesep・ranksep で間を広げる）",
        ("mermaid", "TEXT_CLIPPED"): "（ラベルを短くするか、<br> で改行する）",
        ("mermaid", "LINE_OVER_TEXT"): (
            "（やりとりのラベルが、間にいる参加者の生存線にかかっている。やりとりする 2 者が隣り合うように participant の順を変えるか、"
            'ラベルを短くする。隣どうしでかかるなら、1 行目の %%{init: {"sequence": {"actorMargin": 120}}}%% で間を広げる）' if sequence
            else "（ラベルを短くするか、向き〈TD・LR〉を変えるか、図を分ける）"),
        ("mermaid", "TEXT_OVERLAP"): "（ラベルを短くするか、<br> で改行するか、図を分ける）",
        ("plantuml", "LINE_OVER_TEXT"): (
            "（やりとりのラベルが、間にいる参加者の生存線にかかっている。やりとりする 2 者が隣り合うように participant の順を変えるか、"
            "ラベルを短くするか、\\n で改行する）" if _plantuml_sequence(job) else "（ラベルを短くするか、\\n で改行するか、線の向き〈-up-> など〉を変える）"),
        ("plantuml", "TEXT_OVERLAP"): "（ラベルを短くするか、\\n で改行する）",
        ("plantuml", "TEXT_CLIPPED"): "（ラベルを短くするか、\\n で改行する）",
    }
    found: list[Diagnostic] = []
    for path in outputs:
        if path.suffix.lower() == ".svg" and path.is_file():
            for code, message in problems(path.read_bytes(), engine, tuple(job.options.fonts) if job.options else ()):
                found.append(Diagnostic(str(job.src), None, message + hints.get((engine, code), ""), code))
    return found


def _plain(d: Diagnostic) -> dict:
    return {"line": d.line, "message": d.message, "code": d.code}


def _is_own(name: str, job: Job) -> bool:
    stem = job.out_base.name
    if not name.startswith(stem):
        return False
    rest = name[len(stem) :]
    suffix = rest.rsplit(".", 1)[-1].lower() if "." in rest else ""
    middle = rest[: -(len(suffix) + 1)] if suffix else rest
    if suffix not in job.options.formats:
        return False
    return middle == "" or (job.adapter.numbered and middle.startswith("-") and middle[1:].isdigit())


def _measure_all(outputs: list[Path]) -> dict:
    """Body text size of each SVG and .pptx at every destination: kept with the
    drawing, so asking with another --fit, or again, needs no new drawing."""
    from .fit import DESTINATIONS, measure, measure_pptx, recorded

    sizes: dict[str, list[dict]] = {}
    for name, destination in DESTINATIONS.items():
        entries = []
        for path in outputs:
            suffix = path.suffix.lower()
            if suffix == ".svg":
                found = measure(path.read_bytes(), destination)
            elif suffix == ".pptx":
                found = measure_pptx(path, DESTINATIONS["slide"])
            else:
                continue
            entries.append({"file": path.name, **recorded(found)})
        sizes[name] = entries
    return sizes


def _left_behind(job: Job) -> list[Diagnostic]:
    """Outputs of an earlier drawing still in place after this one failed: they
    are kept (the last good set), but do not show the current source."""
    if job.out_base is None:
        return []
    old = [job.out_base.parent / f"{job.out_base.name}.{fmt}" for fmt in (job.formats or FORMATS)]
    old = [p for p in old if p.is_file()]
    if not old:
        return []
    names = "、".join(p.name for p in old)
    message = f"前に描いた {names} が残っている。いまの図の文字とは合っていない（直して描き直すまで使わない）"
    return [Diagnostic(str(job.src), None, message, "STALE_OUTPUT")]


def _guard(src: Path, outputs: list[Path]) -> list[Diagnostic]:
    """Refuse a drawing whose SVG would load or run anything, or is not well-formed."""
    from .guard import malformed, problems

    found: list[str] = []
    broken: list[str] = []
    for path in outputs:
        if path.suffix.lower() == ".svg" and path.is_file():
            data = path.read_bytes()
            found += [p for p in problems(data) if p not in found]
            why = malformed(data)
            if why:
                broken.append(why)
    return [
        Diagnostic(str(src), None, f"描いた図に {what} が入るので、出力を取り消した（外のものを読む書き方を外す）", "SVG_EXTERNAL")
        for what in found
    ] + [
        Diagnostic(
            str(src),
            None,
            f"描いた SVG が XML として壊れているので、出力を取り消した（{why}）。図の文字に制御文字（\\u0000 など）がないか確かめる",
            "SVG_MALFORMED",
        )
        for why in broken
    ]


@lru_cache(maxsize=1)
def _tool_fingerprint() -> str:
    """Hash of this tool's own code. A drawing made by older code is not current,
    even when the version number was not raised."""
    digest = hashlib.sha256(TOOL_VERSION.encode())
    root = Path(__file__).parent
    for path in sorted([*root.rglob("*.py"), *root.rglob("*.mjs")]):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _source_key(data: bytes, adapter, options: Options) -> str:
    """Everything a drawing depends on: the source text, the tool, the engine and every option."""
    digest = hashlib.sha256()
    digest.update(
        json.dumps(
            {
                "tool": _tool_fingerprint(),
                "engine": adapter.name,
                "engine_version": adapter.version_token(),
                "formats": list(options.formats),
                "fonts": list(options.fonts),
                "theme": options.theme,
                "palette": options.palette.key() if options.palette is not None else None,
                # The mode changes only a pattern's text size (in the shapes engine); elsewhere
                # it changes how the same drawing is judged, and present keeps the keys it always had.
                **({"mode": options.mode} if options.mode != "present" and adapter.name == "shapes" else {}),
                # A larger PNG is another drawing; at the usual size the keys stay as they were.
                **({"png_scale": options.png_scale} if options.png_scale != 1 and "png" in options.formats else {}),
            },
            sort_keys=True,
        ).encode("utf-8")
    )
    digest.update(data)
    return digest.hexdigest()

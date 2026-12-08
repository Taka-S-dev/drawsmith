"""Graphviz (DOT) through the `dot` command."""

from __future__ import annotations

import os
import re
from pathlib import Path

from ..core import Diagnostic, Options, RenderError, png_dpi
from ..guard import problems
from ..environment import find_program
from .base import Adapter, output_path, read_source, run

# Attributes that make dot read other files, or make the SVG load something when
# it is opened. This check on the source only gives a clear message with a line
# number; it can be dodged by spelling. The guard that cannot be dodged is the
# check of what dot actually drew (see render): every file dot reads in shows up
# in its SVG as <image xlink:href=...>. (Graphviz 13 has no sandbox: setting
# GV_FILE_PATH makes it refuse to run.)
_UNSAFE_NAMES = "image|shapefile|imagepath|fontpath|stylesheet"
_UNSAFE_ATTR = re.compile(rf"\b({_UNSAFE_NAMES})\s*=", re.IGNORECASE)
_UNSAFE_QUOTED_ATTR = re.compile(rf'"\s*({_UNSAFE_NAMES})\s*"\s*=', re.IGNORECASE)
_HTML_IMG = re.compile(r"<\s*(img)\b", re.IGNORECASE)
_QUOTED = re.compile(r'"(?:[^"\\]|\\.)*"', re.DOTALL)
_LINE = re.compile(r"\s*in line (\d+)")
# Every attribute Graphviz knows (graphviz.org/doc/info/attrs.html): dot ignores
# any other name without a word, so a typo such as "labl" or "rankdr" did nothing.
ATTRIBUTES = frozenset("""
_background area arrowhead arrowsize arrowtail bb beautify bgcolor center charset class cluster clusterrank
color colorscheme comment compound concentrate constraint Damping decorate defaultdist dim dimen dir
diredgeconstraints distortion dpi edgehref edgetarget edgetooltip edgeURL epsilon esep fillcolor fixedsize
fontcolor fontname fontnames fontpath fontsize forcelabels gradientangle group head_lp headclip headhref
headlabel headport headtarget headtooltip headURL height href id image imagepath imagepos imagescale
inputscale K label label_scheme labelangle labeldistance labelfloat labelfontcolor labelfontname
labelfontsize labelhref labeljust labelloc labeltarget labeltooltip labelURL landscape layer layerlistsep
layers layerselect layersep layout len levels levelsgap lhead lheight linelength lp ltail lwidth margin
maxiter mclimit mindist minlen mode model newrank nodesep nojustify normalize notranslate nslimit nslimit1
oneblock ordering orientation outputorder overlap overlap_scaling overlap_shrink pack packmode pad page
pagedir pencolor penwidth peripheries pin pos quadtree quantum radius rank rankdir ranksep ratio rects
regular remincross repulsiveforce resolution root rotate rotation samehead sametail samplepoints scale
searchsize sep shape shapefile showboxes sides size skew smoothing sortv splines start style stylesheet
tail_lp tailclip tailhref taillabel tailport tailtarget tailtooltip tailURL target TBbalance tooltip
truecolor URL vertices viewport voro_margin weight width xdotversion xlabel xlp z
""".split())
_ASSIGNED = re.compile(r"(?<![\w.\-])([A-Za-z_][A-Za-z0-9_]*)\s*=")
_COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/|^\s*#[^\n]*", re.DOTALL | re.MULTILINE)
_SVG_WIDTH = re.compile(rb'<svg[^>]*\swidth="([\d.]+)pt"')


class GraphvizAdapter(Adapter):
    name = "graphviz"
    extensions = (".dot", ".gv")

    def version_token(self) -> str:
        dot = find_program("dot")
        return f"{dot}:{os.path.getmtime(dot)}" if dot else ""

    def missing(self) -> str | None:
        if find_program("dot"):
            return None
        return "dot が見つからない。https://graphviz.org/download/ から Graphviz を入れ、PATH を通す"

    def render(self, src: Path, out_base: Path, options: Options) -> tuple[list[Path], list[Diagnostic]]:
        text = read_source(src)
        self._check_safe(src, text)
        data = _with_default_font(text, ",".join(options.fonts), options.palette).encode("utf-8")

        # The source goes in on stdin and the drawing comes out on stdout, so file
        # names with non-ASCII characters never reach dot.
        svg, warnings = self._dot(["-Tsvg"], data, src, options.timeout)
        # Before anything is written, and before the PNG (which would carry the
        # pixels of a file dot read in): refuse a drawing that pulled anything in.
        found = problems(svg)
        if found:
            raise RenderError(
                [Diagnostic(str(src), None, f"描いた図に {what} が入るので、描かなかった（外のものを読む書き方を外す）") for what in found]
            )

        outputs: list[Path] = []
        if "svg" in options.formats:
            path = output_path(out_base, "svg")
            path.write_bytes(svg)
            outputs.append(path)
        if "png" in options.formats:
            dpi = png_dpi(self._width_inches(svg), options.png_scale)
            png, _ = self._dot(["-Tpng:cairo", f"-Gdpi={dpi}"], data, src, options.timeout)
            path = output_path(out_base, "png")
            path.write_bytes(png)
            outputs.append(path)
        return outputs, unknown_attributes(text, src) + warnings

    @staticmethod
    def _check_safe(src: Path, text: str) -> None:
        # Quoted strings blanked out (line breaks kept, so offsets still give lines),
        # so a label that merely mentions "image=" is not taken for the attribute.
        blanked = _QUOTED.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)
        found: dict[int, str] = {}
        for pattern, haystack in ((_UNSAFE_ATTR, blanked), (_UNSAFE_QUOTED_ATTR, text), (_HTML_IMG, text)):
            for m in pattern.finditer(haystack):
                line = text.count("\n", 0, m.start()) + 1
                found.setdefault(line, m.group(1))
        if found:
            raise RenderError(
                [Diagnostic(str(src), line, f"ほかのファイルを読む書き方 {name} は使えない") for line, name in sorted(found.items())]
            )

    @staticmethod
    def _dot(args: list[str], data: bytes, src: Path, timeout: float) -> tuple[bytes, list[Diagnostic]]:
        dot = find_program("dot")
        if not dot:
            raise RenderError([Diagnostic(str(src), None, "dot が見つからない")])
        proc = run([dot, *args], src, timeout, input=data)
        diagnostics = _parse_stderr(proc.stderr.decode("utf-8", errors="replace"), src)
        errors = [d for kind, d in diagnostics if kind == "error"]
        warnings = [d for kind, d in diagnostics if kind == "warning"]
        if proc.returncode != 0:
            raise RenderError(errors or warnings or [Diagnostic(str(src), None, f"dot が失敗した（終了コード {proc.returncode}）")])
        return proc.stdout, errors + warnings

    @staticmethod
    def _width_inches(svg: bytes) -> float:
        m = _SVG_WIDTH.search(svg)
        return float(m.group(1)) / 72 if m else 0.0


def layout_of(src: Path, options: Options) -> tuple[dict, str]:
    """dot's layout of the source (-Tjson) and the source itself. Only the font is
    added: colours the source does not set are left to the theme of the slide."""
    import json

    text = read_source(src)
    GraphvizAdapter._check_safe(src, text)
    data = _with_default_font(text, ",".join(options.fonts)).encode("utf-8")
    out, _ = GraphvizAdapter._dot(["-Tjson"], data, src, options.timeout)
    return json.loads(out.decode("utf-8")), text


def _with_default_font(text: str, font: str, deck=None) -> str:
    """Put font (and, with a deck theme, colour) defaults right after the graph's opening brace.

    Not -G/-N/-E on the command line: those beat `node [fontname=...]` in the
    source, and the source should have the last word. The defaults go on the same
    line as the brace, so line numbers in dot's messages still match the file.
    """
    index = _first_brace(text)
    if index is None:
        return text  # Let dot report the malformed graph.
    quoted = font.replace("\\", "\\\\").replace('"', '\\"')
    graph, node, edge = f'fontname="{quoted}"', f'fontname="{quoted}"', f'fontname="{quoted}"'
    if deck is not None:
        text_color, line = deck.color("dk1"), deck.color("dk2")
        graph += f', fontcolor="{text_color}", color="{line}"'
        node += f', fontcolor="{text_color}", color="{deck.color("accent1")}", fillcolor="{deck.tint("accent1", 0.85)}"'
        edge += f', fontcolor="{text_color}", color="{line}"'
    defaults = f" graph [{graph}]; node [{node}]; edge [{edge}];"
    return text[: index + 1] + defaults + text[index + 1 :]


def _first_brace(text: str) -> int | None:
    """Index of the first `{` outside strings and comments."""
    i, n = 0, len(text)
    at_line_start = True
    while i < n:
        c = text[i]
        if c == "\n":
            at_line_start = True
            i += 1
            continue
        if at_line_start and c == "#":  # preprocessor-style line, ignored by dot
            end = text.find("\n", i)
            i = n if end < 0 else end
            continue
        if not c.isspace():
            at_line_start = False
        if text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end < 0 else end
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
        elif c == '"':
            m = _QUOTED.match(text, i)
            i = m.end() if m else n
        elif c == "{":
            return i
        else:
            i += 1
    return None


def _blank(text: str) -> str:
    """The source with strings, comments and HTML labels blanked out (line
    breaks kept), so only the DOT itself is read for attribute names."""
    def keep_lines(m):
        return re.sub(r"[^\n]", " ", m.group(0))

    text = _QUOTED.sub(keep_lines, text)
    text = _COMMENT.sub(keep_lines, text)
    out, depth = [], 0
    for ch in text:  # <...> labels nest
        if ch == "<":
            depth += 1
        if depth and ch != "\n":
            out.append(" ")
        else:
            out.append(ch)
        if ch == ">" and depth:
            depth -= 1
    return "".join(out)


def unknown_attributes(text: str, src: Path) -> list[Diagnostic]:
    """Attributes Graphviz does not know, which dot ignores without a word."""
    import difflib

    found = []
    blanked = _blank(text)
    for m in _ASSIGNED.finditer(blanked):
        name = m.group(1)
        if name in ATTRIBUTES:
            continue
        line = text.count("\n", 0, m.start()) + 1
        close = difflib.get_close_matches(name, ATTRIBUTES, n=1, cutoff=0.7) or [a for a in ATTRIBUTES if a.lower() == name.lower()]
        hint = f"。「{close[0]}」のこと？" if close else ""
        found.append(Diagnostic(str(src), line, f"Graphviz の属性に「{name}」はない（dot は黙って無視する）{hint}", "UNKNOWN_ATTRIBUTE"))
    return found


def _parse_stderr(stderr: str, src: Path) -> list[tuple[str, Diagnostic]]:
    """Turn dot's messages such as `Error: <stdin>: syntax error in line 3 near '}'` into diagnostics."""
    found = []
    for raw in stderr.splitlines():
        line = raw.strip()
        if not line:
            continue
        kind = "error"
        if line.startswith("Warning:"):
            kind, line = "warning", line[len("Warning:"):].strip()
        elif line.startswith("Error:"):
            line = line[len("Error:"):].strip()
        line = line.removeprefix("<stdin>:").strip()
        number = None
        m = _LINE.search(line)
        if m:
            number = int(m.group(1))
            line = (line[: m.start()] + line[m.end():]).strip()
        found.append((kind, Diagnostic(str(src), number, line)))
    return found

"""Diagrams written as code blocks in a Markdown file.

`説明.md` with ```mermaid blocks becomes:
  説明.figures/説明-1.mmd, 説明-1.svg, 説明-1.png, ...   one source and drawing per block
  説明.rendered.md                                        the text with each block shown as its picture
Errors point at lines of the Markdown file, not of the extracted sources.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from .core import Diagnostic, Result

EXTENSIONS = (".md", ".markdown")
RENDERED_SUFFIX = ".rendered.md"

# Code block language -> source extension. Python blocks are left alone: most
# Python in a document is code to read, not a chart to draw.
LANGUAGES = {
    "mermaid": ".mmd",
    "plantuml": ".puml",
    "puml": ".puml",
    "dot": ".dot",
    "graphviz": ".dot",
    "shapes": ".shapes.json",
    "chart": ".chart.json",
}

_FENCE = re.compile(r"^( {0,3})(`{3,}|~{3,})\s*([^\s`]*)")


@dataclass
class Block:
    number: int
    language: str
    fence_line: int  # 1-based line of the opening fence
    first_line: int  # 1-based line of the first line inside the block
    last_line: int  # 1-based line of the closing fence
    path: Path
    body: str = ""


@dataclass
class Document:
    source: Path
    lines: list[str]
    figures_dir: Path
    rendered: Path
    blocks: list[Block] = field(default_factory=list)


class MarkdownError(Exception):
    pass


def extract(source: Path, out_dir: Path | None = None) -> Document:
    """Find the diagram blocks. Writes nothing: where the document's outputs go is
    checked against the other documents first (see write_sources)."""
    try:
        text = source.read_text(encoding="utf-8")
    except UnicodeDecodeError as e:
        raise MarkdownError(f"UTF-8 として読めない（{e.reason}）") from None
    except OSError as e:
        raise MarkdownError(f"読めない（{e.strerror or e}）") from None
    lines = text.splitlines(keepends=True)
    target = out_dir or source.parent
    stem = source.name[: -len(source.suffix)]
    document = Document(
        source=source,
        lines=lines,
        figures_dir=target / f"{stem}.figures",
        rendered=target / f"{stem}{RENDERED_SUFFIX}",
    )

    i = 0
    while i < len(lines):
        m = _FENCE.match(lines[i])
        if not m:
            i += 1
            continue
        fence, language = m.group(2), m.group(3).lower()
        close = re.compile(rf"^ {{0,3}}{re.escape(fence[0])}{{{len(fence)},}}\s*$")
        j = i + 1
        while j < len(lines) and not close.match(lines[j]):
            j += 1
        if language in LANGUAGES and j < len(lines):
            number = len(document.blocks) + 1
            path = document.figures_dir / f"{stem}-{number}{LANGUAGES[language]}"
            body = "".join(lines[i + 1 : j])
            document.blocks.append(Block(number, language, i + 1, i + 2, j + 1, path, body))
        i = j + 1
    return document


def assemble(document: Document, results: list[Result]) -> tuple[Result, str | None]:
    """Map block results back onto the Markdown file. Returns the combined result
    and the text of the rendered copy (None when there is nothing to write); the
    caller puts the copy in place, as it does every output."""
    combined = Result(source=str(document.source), engine="markdown")
    combined.cached = bool(results) and all(r.cached for r in results)

    def moved(d: Diagnostic, block: Block) -> Diagnostic:
        line = block.first_line + d.line - 1 if d.line is not None else block.fence_line
        return Diagnostic(str(document.source), line, f"{block.number} 番目の図（{block.language}）: {d.message}", d.code)

    pictures: dict[int, Path] = {}
    for block, result in zip(document.blocks, results):
        combined.errors.extend(moved(d, block) for d in result.errors)
        combined.warnings.extend(moved(d, block) for d in result.warnings)
        combined.notes.extend(moved(d, block) for d in result.notes)
        combined.outputs.extend(result.outputs)
        combined.fit.extend(result.fit)
        outputs = [Path(p) for p in result.outputs]
        # Only a picture can be shown in place; a deck or workbook is linked.
        picture = (
            next((p for p in outputs if p.suffix == ".svg"), None)
            or next((p for p in outputs if p.suffix == ".png"), None)
            or next(iter(outputs), None)
        )
        if result.ok and picture:
            pictures[block.number] = picture

    if not document.blocks:
        combined.warnings.append(
            Diagnostic(str(document.source), None, f"図のブロックがない（対応: {', '.join(sorted(LANGUAGES))}）", "NO_DIAGRAMS")
        )
        return combined, None

    out: list[str] = []
    line = 1
    for block in document.blocks:
        out.extend(_relinked(document, document.lines[line - 1 : block.fence_line - 1]))
        original = "".join(document.lines[block.fence_line - 1 : block.last_line])
        picture = pictures.get(block.number)
        if picture is None:
            out.append(original)  # not drawn: leave the block as it was
        else:
            link = os.path.relpath(picture, document.rendered.parent).replace(os.sep, "/")
            if not original.endswith("\n"):
                original += "\n"
            if picture.suffix in (".svg", ".png"):
                shown = f"![図 {block.number}]({_link(link)})"
            else:
                shown = f"[図 {block.number}（{picture.suffix[1:]}）]({_link(link)})"
            out.append(
                f"{shown}\n\n"
                f"<details><summary>図 {block.number} の元の文字</summary>\n\n{original}\n</details>\n"
            )
        line = block.last_line + 1
    out.extend(_relinked(document, document.lines[line - 1 :]))
    return combined, "".join(out)


# A Markdown link or image target, and an HTML src/href: the part that is a path.
# Where a link's target is written: an inline link or image ("](target"), a
# reference definition ("[ref]: target" on its own line), and HTML src/href.
_INLINE_LINK = re.compile(r"(\]\(\s*<?)([^)>\s]+)|(\b(?:src|href)\s*=\s*[\"'])([^\"']+)")
_REFERENCE = re.compile(r"^( {0,3}\[[^\]]+\]:[ \t]*<?)([^\s>]+)")
_CODE_SPAN = re.compile(r"(`+)(?:(?!\1).)+?\1")


def _relinked(document: Document, lines: list[str]) -> list[str]:
    """The text with relative links pointing at the same files from where the
    rendered copy is written (it may be in another folder, with --out).

    Code is left exactly as written, fenced blocks and inline code spans alike:
    a link shown as an example is not a link."""
    source_dir = document.source.resolve().parent
    rendered_dir = document.rendered.resolve().parent
    if source_dir == rendered_dir:
        return lines

    def moved(target: str) -> str:
        if re.match(r"^(?:[a-zA-Z][a-zA-Z0-9+.-]*:|#|/|\\)", target):
            return target  # a URL, an anchor, or an absolute path
        path, _, fragment = target.partition("#")
        return os.path.relpath(source_dir / path, rendered_dir).replace(os.sep, "/") + (f"#{fragment}" if fragment else "")

    def fix_inline(match: re.Match) -> str:
        lead, target = (match.group(1), match.group(2)) if match.group(1) else (match.group(3), match.group(4))
        return lead + moved(target)

    def fix_prose(text: str) -> str:
        # Links are rewritten only outside inline code spans.
        out, last = [], 0
        for span in _CODE_SPAN.finditer(text):
            out.append(_INLINE_LINK.sub(fix_inline, text[last : span.start()]))
            out.append(span.group(0))
            last = span.end()
        out.append(_INLINE_LINK.sub(fix_inline, text[last:]))
        return "".join(out)

    result = []
    fence = None
    for line in lines:
        opening = _FENCE.match(line)
        if fence is None and opening:
            fence = re.compile(rf"^ {{0,3}}{re.escape(opening.group(2)[0])}{{{len(opening.group(2))},}}\s*$")
            result.append(line)
            continue
        if fence is not None:
            if fence.match(line):
                fence = None
            result.append(line)
            continue
        reference = _REFERENCE.match(line)
        if reference:
            line = reference.group(1) + moved(reference.group(2)) + line[reference.end() :]
            result.append(line)
            continue
        result.append(fix_prose(line))
    return result


def _link(path: str) -> str:
    # Angle brackets let the path hold spaces and parentheses.
    return f"<{path}>" if any(c in path for c in " ()") else path

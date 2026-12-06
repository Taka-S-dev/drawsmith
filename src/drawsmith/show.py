"""A single self-contained HTML page that shows several figures next to their source text."""

from __future__ import annotations

import base64
import html
import re
from datetime import datetime
from pathlib import Path

IMAGE_TYPES = {".svg": "image/svg+xml", ".png": "image/png"}
_FIGURE_NUMBER = re.compile(r"-\d+$")
_SVG_TAG = re.compile(rb"<svg\b[^>]*>", re.DOTALL)
_ATTR = r'\s{}="([^"]*)"'
_LENGTH = re.compile(r"^\s*([\d.]+)\s*(px|pt)?\s*$")


def svg_natural_width(data: bytes) -> float | None:
    """Width in CSS pixels an SVG is meant to be shown at.

    Some engines write width="100%" (Mermaid), which would stretch the picture to
    the page; fall back to the viewBox for those.
    """
    m = _SVG_TAG.search(data)
    if not m:
        return None
    tag = m.group(0).decode("utf-8", errors="replace")
    width = re.search(_ATTR.format("width"), tag)
    if width:
        length = _LENGTH.match(width.group(1))
        if length:
            value = float(length.group(1))
            return value * 4 / 3 if length.group(2) == "pt" else value
    view_box = re.search(_ATTR.format("viewBox"), tag)
    if view_box:
        parts = view_box.group(1).replace(",", " ").split()
        if len(parts) == 4:
            return float(parts[2])
    return None


def image_for(path: Path) -> Path | None:
    """The picture to show for a path: itself if it is a picture, else its SVG or PNG next to it."""
    from .adapters import adapter_for, source_stem
    from .manifest import Manifest, ManifestError, file_hash, same_path

    if path.suffix.lower() in IMAGE_TYPES:
        return path if path.is_file() else None
    # The same naming as drawing: "図.shapes.json" draws to "図.svg", not "図.shapes.svg".
    adapter = adapter_for(path)
    stem = source_stem(path, adapter) if adapter is not None else path.stem
    # What was drawn from the source as it is now, by the record of the folder:
    # an SVG left from before the source changed is not the figure, even when it
    # is the only picture there.
    try:
        manifest = Manifest.load(path.parent)
    except ManifestError:
        manifest = None
    record = manifest.record(stem) if manifest is not None else None
    if record is not None and path.is_file() and same_path(manifest.source_of(record), path):
        # Current: drawn from the source as it is now, and from the files the
        # drawing read (data next to a script) as they are now.
        for suffix in (".svg", ".png"):
            for name, entry in sorted(record["outputs"].items()):
                candidate = path.with_name(name)
                if (
                    name.lower().endswith(suffix)
                    and manifest.is_current(record, entry)
                    and candidate.is_file()
                    and file_hash(candidate) == entry["hash"]
                ):
                    return candidate
        return None
    for suffix in (".svg", ".png"):
        candidate = path.with_name(stem + suffix)
        if candidate.is_file():
            return candidate
    return None


def source_for(image: Path) -> Path | None:
    """The source text an image was drawn from, if it sits next to it."""
    from .adapters import supported_extensions

    stems = [image.stem]
    base = _FIGURE_NUMBER.sub("", image.stem)  # "図-2" from a script that drew several figures
    if base != image.stem:
        stems.append(base)
    for stem in stems:
        for ext in supported_extensions():
            candidate = image.with_name(stem + ext)
            if candidate.is_file():
                return candidate
    return None


def build_gallery(images: list[Path], out: Path, title: str = "図") -> Path:
    cards = []
    for image in images:
        raw = image.read_bytes()
        data = base64.b64encode(raw).decode("ascii")
        mime = IMAGE_TYPES[image.suffix.lower()]
        width = svg_natural_width(raw) if mime == "image/svg+xml" else None
        size = f' style="width: {width:.0f}px"' if width else ""
        source = source_for(image)
        source_html = ""
        if source is not None:
            text = source.read_text(encoding="utf-8", errors="replace")
            source_html = (
                f"<details><summary>元の文字（{html.escape(source.name)}）</summary>"
                f"<pre><code>{html.escape(text)}</code></pre></details>"
            )
        cards.append(
            f'<section class="card"><h2>{html.escape(image.name)}</h2>'
            # <img> rather than inline <svg>: ids inside different SVGs cannot clash,
            # and nothing in a picture can run script in the page.
            f'<a href="data:{mime};base64,{data}" target="_blank"><img src="data:{mime};base64,{data}" alt="{html.escape(image.name)}"{size}></a>'
            f"{source_html}</section>"
        )

    page = f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
  :root {{ color-scheme: light; --line: #d9dce1; --muted: #5f6672; }}
  body {{ margin: 0; padding: 24px; background: #f4f5f7; color: #1d2128;
         font-family: "Yu Gothic Medium", "Yu Gothic", "Hiragino Sans", "Noto Sans JP", sans-serif; }}
  header {{ max-width: 1200px; margin: 0 auto 16px; display: flex; align-items: baseline; gap: 12px; }}
  header h1 {{ font-size: 20px; margin: 0; }}
  header span {{ color: var(--muted); font-size: 13px; }}
  main {{ max-width: 1200px; margin: 0 auto; display: grid; gap: 16px; }}
  .card {{ background: #fff; border: 1px solid var(--line); border-radius: 8px; padding: 16px; }}
  .card h2 {{ font-size: 14px; margin: 0 0 12px; color: var(--muted); font-weight: 600; }}
  .card img {{ display: block; max-width: 100%; max-height: 80vh; margin: 0 auto; }}
  details {{ margin-top: 12px; border-top: 1px solid var(--line); padding-top: 8px; }}
  summary {{ cursor: pointer; color: var(--muted); font-size: 13px; }}
  pre {{ background: #f7f8fa; border-radius: 6px; padding: 12px; overflow: auto; font-size: 13px; }}
</style>
</head>
<body>
<header><h1>{html.escape(title)}</h1><span>{len(images)} 枚 · {datetime.now():%Y-%m-%d %H:%M}</span></header>
<main>
{"".join(cards)}
</main>
</body>
</html>
"""
    out.write_text(page, encoding="utf-8")
    return out

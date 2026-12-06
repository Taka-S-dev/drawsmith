"""Engine adapters. Adding an engine means adding one adapter to ADAPTERS."""

from __future__ import annotations

from pathlib import Path

from .base import Adapter
from .chart import ChartAdapter
from .graphviz import GraphvizAdapter
from .mermaid import MermaidAdapter
from .mpl import MatplotlibAdapter
from .plantuml import PlantUmlAdapter
from .shapes import ShapesAdapter

ADAPTERS: tuple[Adapter, ...] = (MermaidAdapter(), PlantUmlAdapter(), GraphvizAdapter(), MatplotlibAdapter(), ShapesAdapter(), ChartAdapter())


def _matching_extension(path: Path) -> tuple[Adapter, str] | None:
    # Longest first, so "x.shapes.json" is not taken for some other ".json".
    name = path.name.lower()
    found = [(a, ext) for a in ADAPTERS for ext in a.extensions if name.endswith(ext)]
    return max(found, key=lambda pair: len(pair[1])) if found else None


def adapter_for(path: Path) -> Adapter | None:
    match = _matching_extension(path)
    return match[0] if match else None


def source_stem(path: Path, adapter: Adapter) -> str:
    """The file name without the engine's extension: "図.shapes.json" -> "図"."""
    match = _matching_extension(path)
    if match is None:
        return path.stem
    return path.name[: -len(match[1])]


def supported_extensions() -> list[str]:
    return [ext for adapter in ADAPTERS for ext in adapter.extensions]

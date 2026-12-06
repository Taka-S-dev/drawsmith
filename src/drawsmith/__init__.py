"""Render diagram source text to SVG and PNG through one entry point."""

from .core import Diagnostic, Result, render, render_many

__all__ = ["Diagnostic", "Result", "render", "render_many"]

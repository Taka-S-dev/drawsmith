"""Mermaid through mermaid-cli, driven by a small Node script that keeps one browser for all diagrams."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from ..core import PNG_TARGET_WIDTH, Diagnostic, Options, RenderError
from ..environment import OFFLINE_BROWSER_ARGS, find_browser, find_program, home
from .base import Adapter, run

_RUNNER = Path(__file__).with_name("_mermaid_runner.mjs")
# Device scale factor for PNG: at least 1, at most 3 (very small diagrams).
_PNG_SCALE_RANGE = (1, 3)
# Starting the browser comes on top of the per-diagram limit.
_STARTUP_SECONDS = 60


def mermaid_home() -> Path:
    return home() / "mermaid"


def _cli_installed() -> bool:
    return (mermaid_home() / "node_modules" / "@mermaid-js" / "mermaid-cli" / "package.json").is_file()


class MermaidAdapter(Adapter):
    name = "mermaid"
    extensions = (".mmd", ".mermaid")

    def missing(self) -> str | None:
        if not find_program("node"):
            return "node が見つからない。Node.js（https://nodejs.org/）を入れ、そのあと drawsmith setup mermaid を実行する"
        if not _cli_installed():
            return "mermaid-cli が入っていない。drawsmith setup mermaid を実行する"
        return None

    def version_token(self) -> str:
        package = mermaid_home() / "node_modules" / "@mermaid-js" / "mermaid-cli" / "package.json"
        try:
            return json.loads(package.read_text(encoding="utf-8"))["version"]
        except (OSError, ValueError, KeyError):
            return ""

    def details(self) -> str | None:
        browser = find_browser()
        where = str(browser) if browser else "見つからない（mermaid-cli が自分で落としたものを使う）"
        from ..install import MERMAID_CLI_VERSION, installed_mermaid_version

        version = installed_mermaid_version()
        pin = "固定した版" if version == MERMAID_CLI_VERSION else f"固定した版（{MERMAID_CLI_VERSION}）と違う。drawsmith setup mermaid で入れ直す"
        return f"mermaid-cli {version}（{pin}）、置き場所 {mermaid_home()}、ブラウザ {where}"

    def render(self, src: Path, out_base: Path, options: Options) -> tuple[list[Path], list[Diagnostic]]:
        [outcome] = self.render_batch([(src, out_base)], options)
        if isinstance(outcome, RenderError):
            raise outcome
        return outcome

    def render_batch(
        self, jobs: list[tuple[Path, Path]], options: Options
    ) -> list[tuple[list[Path], list[Diagnostic]] | RenderError]:
        browser = find_browser()
        with tempfile.TemporaryDirectory(prefix="drawsmith-", ignore_cleanup_errors=True) as tmp:
            job_path = Path(tmp) / "job.json"
            report = Path(tmp) / "result.json"
            job_path.write_text(
                json.dumps(
                    {
                        "home": str(mermaid_home()),
                        "browser": str(browser) if browser else None,
                        "browser_args": list(OFFLINE_BROWSER_ARGS),
                        "fonts": _browser_fonts(options.fonts),
                        "theme": "base" if options.palette is not None else "neutral" if options.theme == "mono" else "default",
                        "theme_variables": _theme_variables(options.palette) if options.palette is not None else {},
                        "timeout_ms": int(options.timeout * 1000),
                        "png_target_width": PNG_TARGET_WIDTH * options.png_scale,
                        "png_scale_range": [_PNG_SCALE_RANGE[0] * options.png_scale, _PNG_SCALE_RANGE[1] * options.png_scale],
                        "result": str(report),
                        "jobs": [
                            {"source": str(src.resolve()), "out_base": str(out_base.resolve()), "formats": list(options.formats)}
                            for src, out_base in jobs
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            total = _STARTUP_SECONDS + options.timeout * 2 * len(jobs)
            env = dict(os.environ, PUPPETEER_SKIP_DOWNLOAD="1")
            first_src = jobs[0][0]
            try:
                proc = run([find_program("node") or "node", str(_RUNNER), str(job_path)], first_src, total, env=env)
            except RenderError as e:
                return [e for _ in jobs]
            if not report.is_file():
                tail = proc.stderr.decode("utf-8", errors="replace").strip().splitlines()[-3:]
                detail = " / ".join(tail) if tail else f"終了コード {proc.returncode}"
                return [RenderError([Diagnostic(str(src), None, f"Mermaid を描く処理が止まった（{detail}）")]) for src, _ in jobs]
            data = json.loads(report.read_text(encoding="utf-8"))

        outcomes: list[tuple[list[Path], list[Diagnostic]] | RenderError] = []
        for (src, _), item in zip(jobs, data):
            if item["errors"]:
                outcomes.append(RenderError([Diagnostic(str(src), e["line"], e["message"]) for e in item["errors"]]))
            else:
                warnings = [Diagnostic(str(src), w.get("line"), w["message"]) for w in item["warnings"]]
                outcomes.append(([Path(p) for p in item["outputs"]], warnings))
        return outcomes



def _browser_fonts(fonts: tuple[str, ...]) -> list[str]:
    # Chrome on Windows draws "Yu Gothic" with its thin Regular face; the Medium
    # face reads like the other engines' output. Elsewhere the name is unknown and skipped.
    out: list[str] = []
    for family in fonts:
        if family == "Yu Gothic":
            out.append("Yu Gothic Medium")
        out.append(family)
    return out


def _theme_variables(deck) -> dict:
    """Mermaid's "base" theme in a deck's colours: light accent fills, accent outlines, the theme's dark text."""
    text, line = deck.color("dk1"), deck.color("dk2")
    return {
        # The base theme otherwise draws outlines as a gradient from accent 1 to
        # accent 2 (an orange edge on a navy box with a navy-orange deck) and adds
        # a drop shadow. Plain outlines, no shadow: what a deck's own shapes look like.
        "useGradient": False,
        "dropShadow": "none",
        "background": deck.color("lt1"),
        "textColor": text,
        "lineColor": line,
        "primaryColor": deck.tint("accent1", 0.85),
        "primaryBorderColor": deck.color("accent1"),
        "primaryTextColor": text,
        "secondaryColor": deck.tint("accent2", 0.85),
        "secondaryBorderColor": deck.color("accent2"),
        "secondaryTextColor": text,
        "tertiaryColor": deck.tint("accent3", 0.85),
        "tertiaryBorderColor": deck.color("accent3"),
        "tertiaryTextColor": text,
        "noteBkgColor": deck.tint("accent4", 0.8),
        "noteBorderColor": deck.color("accent4"),
        "noteTextColor": text,
        "actorBkg": deck.tint("accent1", 0.85),
        "actorBorder": deck.color("accent1"),
        "actorTextColor": text,
        "actorLineColor": line,
        "signalColor": line,
        "signalTextColor": text,
        "labelBoxBkgColor": deck.tint("accent1", 0.85),
        "labelBoxBorderColor": deck.color("accent1"),
        "labelTextColor": text,
        "loopTextColor": text,
        "edgeLabelBackground": deck.color("lt1"),
        "clusterBkg": deck.tint("lt2", 0.5),
        "clusterBorder": line,
    }

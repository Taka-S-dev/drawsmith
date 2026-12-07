"""PlantUML through the jar, with the SANDBOX security profile and no outside Graphviz.

SANDBOX stops PlantUML itself from reading files and URLs, but not the Graphviz
it hands graphs to: `@startdot` with `image="..."` drew a local file into the PNG.
So PlantUML is never given a Graphviz to run. Layout is done by Smetana, the
Graphviz port inside the jar, and GRAPHVIZ_DOT points at a file that does not
exist, so no path through PlantUML can start dot.
"""

from __future__ import annotations

import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..core import Diagnostic, Options, RenderError, png_dpi
from ..environment import find_program, first_installed_font, home
from ..install import find_plantuml_jar
from .base import Adapter, output_path, read_source, run, unexpected

_ERROR_LINE = re.compile(r"Error line (\d+)")
_START = re.compile(r"^[ \t]*@start\w+", re.MULTILINE)
_START_DOT = re.compile(r"^[ \t]*@startdot\b", re.MULTILINE | re.IGNORECASE)
_SVG_WIDTH = re.compile(rb'<svg[^>]*\swidth="([\d.]+)px"')
# PlantUML draws at 96 dpi unless told otherwise.
_BASE_DPI = 96


class PlantUmlAdapter(Adapter):
    name = "plantuml"
    extensions = (".puml", ".plantuml", ".pu")

    def missing(self) -> str | None:
        if not find_program("java"):
            return "java が見つからない。Java 11 以降（たとえば https://adoptium.net/）を入れ、そのあと drawsmith setup plantuml を実行する"
        if find_plantuml_jar() is None:
            return "PlantUML の jar がない。drawsmith setup plantuml を実行する"
        return None

    def version_token(self) -> str:
        # The jar itself: a file named plain "plantuml.jar" can be replaced by another version.
        jar = find_plantuml_jar()
        if not jar:
            return ""
        stat = jar.stat()
        return f"{jar.name}:{stat.st_size}:{stat.st_mtime}:smetana"

    def details(self) -> str | None:
        from ..install import PLANTUML_VERSION, plantuml_matches_pin

        jar = find_plantuml_jar()
        pin = (
            f"固定した版 {PLANTUML_VERSION}（ハッシュ一致）"
            if jar and plantuml_matches_pin(jar)
            else f"固定した版（{PLANTUML_VERSION}）と違う。drawsmith setup plantuml で入れ直す"
        )
        return f"jar {jar}（{pin}）、並べ方は jar の中の Smetana（外の Graphviz は使わない）"

    def render(self, src: Path, out_base: Path, options: Options) -> tuple[list[Path], list[Diagnostic]]:
        text = read_source(src)
        starts = list(_START.finditer(text))
        if len(starts) > 1:
            # -pipe would write every diagram into the one output, giving a broken SVG.
            line = text.count("\n", 0, starts[1].start()) + 1
            raise RenderError([Diagnostic(str(src), line, "1 つのファイルに図は 1 つにする（2 つ目の @start がある）。ファイルを分ける")])
        dot = _START_DOT.search(text)
        if dot:
            line = text.count("\n", 0, dot.start()) + 1
            raise RenderError([Diagnostic(str(src), line, "@startdot は使えない（Graphviz の図は .dot のファイルに書く）")])
        data = text.encode("utf-8")
        jar = find_plantuml_jar()
        assert jar is not None  # missing() was checked first
        font = first_installed_font(options.fonts)

        def draw(fmt: str, extra: list[str]) -> bytes:
            cmd = [find_program("java") or "java", "-Djava.awt.headless=true", "-DPLANTUML_SECURITY_PROFILE=SANDBOX", "-jar", str(jar)]
            cmd += ["-pipe", "-charset", "UTF-8", f"-t{fmt}", "-Playout=smetana"]
            if font:
                cmd.append(f"-SdefaultFontName={font}")
            if options.palette is not None:
                cmd += [f"-S{name}={value}" for name, value in _skinparams(options.palette)]
            elif options.theme == "mono":
                cmd += ["-theme", "plain"]
            proc = run(cmd + extra, src, options.timeout, input=data, env=_env())
            errors = _parse_stderr(proc.stderr.decode("utf-8", errors="replace"), src)
            if proc.returncode != 0 or errors:
                raise RenderError(errors or [Diagnostic(str(src), None, f"PlantUML が失敗した（終了コード {proc.returncode}）")])
            return proc.stdout

        svg = draw("svg", [])
        outputs: list[Path] = []
        if "svg" in options.formats:
            path = output_path(out_base, "svg")
            path.write_bytes(svg)
            outputs.append(path)
        if "png" in options.formats:
            m = _SVG_WIDTH.search(svg)
            dpi = png_dpi(float(m.group(1)) / _BASE_DPI, options.png_scale) if m else round(_BASE_DPI * options.png_scale)
            png = draw("png", [f"-Sdpi={dpi}"])
            path = output_path(out_base, "png")
            path.write_bytes(png)
            outputs.append(path)
        return outputs, []

    def render_batch(
        self, jobs: list[tuple[Path, Path]], options: Options
    ) -> list[tuple[list[Path], list[Diagnostic]] | RenderError]:
        # Each call starts a JVM (a second or two); run a few side by side.
        def one(job: tuple[Path, Path]):
            try:
                return self.render(job[0], job[1], options)
            except RenderError as e:
                return e
            except Exception as e:  # noqa: BLE001 - one bad file must not take the others down
                return unexpected(job[0], e)

        with ThreadPoolExecutor(max_workers=min(4, len(jobs))) as pool:
            return list(pool.map(one, jobs))


def _env() -> dict[str, str]:
    env = dict(os.environ, PLANTUML_SECURITY_PROFILE="SANDBOX")
    # A path that does not exist: should anything in PlantUML still look for dot, it finds none.
    env["GRAPHVIZ_DOT"] = str(home() / "no-graphviz-for-plantuml" / ("dot.exe" if os.name == "nt" else "dot"))
    return env


def _parse_stderr(stderr: str, src: Path) -> list[Diagnostic]:
    """PlantUML reports `ERROR / <n> / <message...> / Error line N in standard input`."""
    lines = [l.strip() for l in stderr.splitlines() if l.strip()]
    if "ERROR" not in lines:
        return []
    start = lines.index("ERROR")
    body = lines[start + 1 :]
    if body and body[0].isdigit():
        body = body[1:]
    number = None
    message_lines = []
    for line in body:
        m = _ERROR_LINE.match(line)
        if m:
            number = int(m.group(1))
        else:
            message_lines.append(line)
    message = " / ".join(message_lines) or "書き方の誤り"
    return [Diagnostic(str(src), number, message)]


def _skinparams(deck) -> list[tuple[str, str]]:
    """PlantUML skin parameters in a deck's colours (light accent fills, accent outlines, dark text)."""
    fill1, line1 = deck.tint("accent1", 0.85), deck.color("accent1")
    fill2, line2 = deck.tint("accent2", 0.85), deck.color("accent2")
    note_fill, note_line = deck.tint("accent4", 0.8), deck.color("accent4")
    text, line = deck.color("dk1"), deck.color("dk2")
    params = [
        ("BackgroundColor", deck.color("lt1")),
        ("DefaultFontColor", text),
        ("ArrowColor", line),
        ("LifeLineBorderColor", line),
        ("SequenceGroupBorderColor", line),
        ("PackageBorderColor", line),
        ("NoteBackgroundColor", note_fill),
        ("NoteBorderColor", note_line),
        ("ActivityDiamondBackgroundColor", fill2),
        ("ActivityDiamondBorderColor", line2),
    ]
    for element in ("Participant", "Actor", "Class", "Interface", "Component", "Rectangle", "Activity",
                    "State", "Usecase", "Database", "Node", "Entity", "Object"):
        params += [(f"{element}BackgroundColor", fill1), (f"{element}BorderColor", line1)]
    return params

"""What every engine adapter provides, and helpers they share."""

from __future__ import annotations

import subprocess
from pathlib import Path

from ..core import Diagnostic, Options, RenderError
from ..environment import kill_tree, new_group


class Adapter:
    """One engine. Subclasses fill in the four things the design asks for."""

    name: str = ""
    extensions: tuple[str, ...] = ()
    # Whether a drawing depends only on the source text (and so can be skipped
    # when the stamp in its SVG matches). Not so for scripts that read data files.
    cacheable: bool = True
    # Output formats this engine can make.
    formats: tuple[str, ...] = ("svg", "png")
    # Whether one source may make several figures, named <stem>-1, <stem>-2, ...
    # The names are known only after drawing, so they are claimed as a pattern.
    numbered: bool = False

    def version_token(self) -> str:
        """Something that changes when the engine changes, for the stamp in the SVG."""
        return ""

    def missing(self) -> str | None:
        """None when the engine can be used; otherwise how to install it."""
        raise NotImplementedError

    def render(self, src: Path, out_base: Path, options: Options) -> tuple[list[Path], list[Diagnostic]]:
        """Draw src into out_base.<format> files. Return (outputs, warnings), or
        (outputs, warnings, {"depends": [files read]}) when the drawing read files
        next to its source; raise RenderError on failure."""
        raise NotImplementedError

    def render_batch(
        self, jobs: list[tuple[Path, Path]], options: Options
    ) -> list[tuple[list[Path], list[Diagnostic]] | RenderError]:
        """Draw several (src, out_base) pairs. Engines with a costly start override this."""
        outcomes: list[tuple[list[Path], list[Diagnostic]] | RenderError] = []
        for src, out_base in jobs:
            try:
                outcomes.append(self.render(src, out_base, options))
            except RenderError as e:
                outcomes.append(e)
            except Exception as e:  # noqa: BLE001 - one bad file must not take the others down
                outcomes.append(unexpected(src, e))
        return outcomes

    def details(self) -> str | None:
        """Extra facts for doctor, such as where the engine was found."""
        return None


def unexpected(src: Path, error: BaseException) -> RenderError:
    """An error nobody planned for, reported against the file instead of stopping the run."""
    return RenderError([Diagnostic(str(src), None, f"描く途中で思わぬ誤りが起きた（{type(error).__name__}: {error}）")])


def output_path(out_base: Path, fmt: str, suffix: str = "") -> Path:
    # Not Path.with_suffix: a stem such as "v1.2" would lose its ".2".
    return out_base.parent / f"{out_base.name}{suffix}.{fmt}"


def read_source(src: Path) -> str:
    try:
        return src.read_text(encoding="utf-8")
    except UnicodeDecodeError as e:
        raise RenderError([Diagnostic(str(src), None, f"UTF-8 として読めない（{e.reason}）")]) from None


def run(
    cmd: list[str],
    src: Path,
    timeout: float,
    *,
    input: bytes | None = None,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """Run an engine command; turn a timeout or a missing command into a RenderError.

    On a timeout the whole process tree is stopped, not just the command: an
    engine that started a browser or a JVM must not leave it running.
    """
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            env=env,
            **new_group(),
        )
    except OSError as e:
        raise RenderError([Diagnostic(str(src), None, f"{cmd[0]} を起動できない（{e}）")]) from None
    try:
        stdout, stderr = proc.communicate(input=input, timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_tree(proc)
        raise RenderError([Diagnostic(str(src), None, f"時間の上限（{timeout:g} 秒）を超えたので止めた")]) from None
    return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)

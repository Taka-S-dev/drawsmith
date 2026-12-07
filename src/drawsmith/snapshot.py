"""SVG to PNG with a headless browser that cannot reach the network."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from .environment import OFFLINE_BROWSER_ARGS, find_browser, kill_tree, new_group

# Device scale factor for PNG: at least 1, at most 3 (very small figures).
SCALE_RANGE = (1.0, 3.0)
# The smallest window (CSS pixels) the figure is drawn in; see svg_to_png.
MIN_WINDOW = (500, 300)


class SnapshotError(Exception):
    pass


def svg_to_png(svg: Path, png: Path, width: float, height: float, target_width: int, timeout: float, png_scale: float = 1.0) -> None:
    """Draw the SVG as a PNG about target_width pixels wide, png_scale times that (and
    the upper limit raised alike) for --png-scale."""
    browser = find_browser()
    if browser is None:
        raise SnapshotError(
            "PNG を作るブラウザ（Chrome / Edge）が見つからない。入れるか、DRAWSMITH_BROWSER にパスを書く。SVG だけなら --format svg"
        )
    w, h = max(1, round(width)), max(1, round(height))
    scale = max(SCALE_RANGE[0], min(SCALE_RANGE[1] * png_scale, target_width * png_scale / w))
    # Headless Chrome does not draw a window below a certain size correctly: at
    # 402x132 only the top band of the figure came out. So a small figure is shown
    # k times larger in a window at least MIN_WINDOW, and the device scale factor
    # is divided by k: the PNG ends up the same size, and the figure is vector, so
    # nothing is lost.
    k = max(1.0, MIN_WINDOW[0] / w, MIN_WINDOW[1] / h)
    css_w, css_h = round(w * k), round(h * k)
    dsf = scale / k
    with tempfile.TemporaryDirectory(prefix="drawsmith-", ignore_cleanup_errors=True) as tmp:
        folder = Path(tmp)
        shutil.copyfile(svg, folder / "figure.svg")
        # <img>: a picture cannot run script or load anything, whatever the SVG says.
        (folder / "page.html").write_text(
            "<!DOCTYPE html><html><head><style>html,body{margin:0;background:#fff;overflow:hidden}</style></head>"
            f'<body><img src="figure.svg" width="{css_w}" height="{css_h}" style="display:block"></body></html>',
            encoding="utf-8",
        )
        out = folder / "shot.png"
        cmd = [
            str(browser),
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            f"--user-data-dir={folder / 'profile'}",
            f"--window-size={css_w},{css_h}",
            f"--force-device-scale-factor={dsf:.4f}",
            f"--screenshot={out}",
            *OFFLINE_BROWSER_ARGS,
            (folder / "page.html").as_uri(),
        ]
        # No pipes: helper processes Chrome leaves behind would hold them open,
        # and waiting for their end would wait until the timeout.
        proc = subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **new_group()
        )
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_tree(proc)
            raise SnapshotError(f"PNG を作る時間の上限（{timeout:g} 秒）を超えた") from None
        if not out.is_file():
            raise SnapshotError("ブラウザが PNG を作らなかった")
        shutil.copyfile(out, png)

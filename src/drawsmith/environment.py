"""Where engines are installed, and what the machine already has (browser, fonts)."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from functools import lru_cache
from pathlib import Path


def home() -> Path:
    """Per-user folder for engines this tool installs. DRAWSMITH_HOME overrides it."""
    override = os.environ.get("DRAWSMITH_HOME")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "drawsmith"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "drawsmith"
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "drawsmith"


# Flags that keep a headless browser off the network. Every request that is not
# served from inside the browser goes to a proxy on a closed port, loopback
# included, and host names do not resolve; the rest turn off Chrome's own
# background traffic (updates, metrics). Not --disable-sync: together with the
# blocked network it makes headless Chrome hang instead of exiting, and a fresh
# profile with no account has nothing to sync anyway.
OFFLINE_BROWSER_ARGS = (
    "--proxy-server=http://127.0.0.1:9",
    "--proxy-bypass-list=<-loopback>",
    "--host-resolver-rules=MAP * ~NOTFOUND",
    "--disable-background-networking",
    "--disable-component-update",
    "--disable-domain-reliability",
    "--disable-breakpad",
    "--metrics-recording-only",
    "--no-pings",
    "--no-first-run",
    "--no-default-browser-check",
)


def find_browser() -> Path | None:
    """A Chrome-family browser to draw Mermaid with. DRAWSMITH_BROWSER overrides the search."""
    override = os.environ.get("DRAWSMITH_BROWSER")
    if override:
        return Path(override) if Path(override).is_file() else None

    candidates: list[Path] = []
    if sys.platform == "win32":
        for env in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(env)
            if base:
                candidates += [
                    Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe",
                    Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                ]
    elif sys.platform == "darwin":
        candidates += [
            Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
            Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
        ]
    for path in candidates:
        if path.is_file():
            return path
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"):
        found = find_program(name)
        if found:
            return Path(found)
    return None


@lru_cache(maxsize=1)
def installed_font_families() -> frozenset[str] | None:
    """Lower-cased names of installed font families, or None when they cannot be listed."""
    names: set[str] = set()
    if sys.platform == "win32":
        import winreg

        key_path = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(root, key_path) as key:
                    index = 0
                    while True:
                        try:
                            value_name, _, _ = winreg.EnumValue(key, index)
                        except OSError:
                            break
                        # e.g. "Yu Gothic Regular & Yu Gothic UI Semilight (TrueType)"
                        for part in value_name.split("(")[0].split("&"):
                            names.add(part.strip().lower())
                        index += 1
            except OSError:
                continue
        return frozenset(names)
    fc_list = find_program("fc-list")
    if fc_list:
        try:
            out = subprocess.run([fc_list, ":", "family"], capture_output=True, text=True, timeout=10).stdout
        except (OSError, subprocess.TimeoutExpired):
            return None
        for line in out.splitlines():
            for part in line.split(","):
                names.add(part.strip().lower())
        return frozenset(names)
    return None


def first_installed_font(candidates: tuple[str, ...]) -> str | None:
    """The first candidate that is installed, for engines that take a single font name."""
    installed = installed_font_families()
    if installed is None:
        return None
    for family in candidates:
        wanted = family.lower()
        if any(name == wanted or name.startswith(wanted + " ") for name in installed):
            return family
    return None


def find_program(name: str) -> str | None:
    """The absolute path of a program on PATH, never one in the current folder.

    Windows looks in the current folder before PATH when a program is started
    by name (and shutil.which does the same), so a dot.exe or java.exe left in
    the folder being drawn would run instead. Only absolute PATH entries are
    searched, the current folder is skipped, and the caller starts the program
    by the path returned.
    """
    here = os.path.normcase(os.path.abspath(os.getcwd()))
    exts = [""]
    if sys.platform == "win32":
        exts = [e for e in os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").lower().split(";") if e]
        if Path(name).suffix.lower() in exts:
            exts = [""]
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        folder = folder.strip().strip('"')
        if not folder or not os.path.isabs(folder) or os.path.normcase(os.path.abspath(folder)) == here:
            continue
        for ext in exts:
            candidate = os.path.join(folder, name + ext)
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
    return None


def _system_program(name: str) -> str:
    """A Windows program from System32, by its full path."""
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    return os.path.join(root, "System32", name)


def new_group() -> dict:
    """Popen arguments that start a command in its own process group, so it can be stopped with its children."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def kill_tree(proc: subprocess.Popen) -> None:
    """Stop a command and everything it started (a browser, a JVM)."""
    try:
        if sys.platform == "win32":
            subprocess.run([_system_program("taskkill.exe"), "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=15)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.TimeoutExpired):
        pass
    proc.kill()
    try:
        proc.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        pass

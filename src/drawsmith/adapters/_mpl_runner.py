"""Runs one matplotlib script in a fresh process and saves every figure it leaves open.

Usage: python _mpl_runner.py job.json
Reads its settings from job.json and writes {"outputs", "errors", "warnings"} to the
path named in it. Uses only the standard library and matplotlib, so it can run
without the package being importable.
"""

from __future__ import annotations

import json
import logging
import os
import re
import runpy
import sys
import traceback
import warnings

# Started as a script, Python puts this folder first on sys.path. Drop it so the
# drawing script cannot import the adapter modules next to this file by accident.
_HERE = os.path.normcase(os.path.dirname(os.path.abspath(__file__)))
if sys.path and os.path.normcase(os.path.abspath(sys.path[0])) == _HERE:
    sys.path.pop(0)


def _same_file(a: str | None, b: str) -> bool:
    if not a:
        return False
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _error_line(exc: BaseException, source: str) -> int | None:
    if isinstance(exc, SyntaxError) and _same_file(exc.filename, source):
        return exc.lineno
    line = None
    for frame in traceback.extract_tb(exc.__traceback__):
        if _same_file(frame.filename, source):
            line = frame.lineno
    return line


# ---------------------------------------------------------------- the fence
#
# From just before the script runs until the process ends, an audit hook
# (PEP 578) refuses what a chart has no business doing: network access (DNS
# lookups included), starting programs, native calls (ctypes, _winapi), the
# registry, reading files outside the script's folder, Python and the fonts,
# writing anywhere but the script's folder and this drawing's own output files,
# making links, and walking the garbage collector to reach the hook itself.
#
# It stays on to the end, with no switch: an object the script left behind (an
# artist whose draw() runs during savefig, an atexit handler) runs under the
# same rules. Paths are compared after resolving links and junctions.
#
# This is not a sandbox. Python says plainly that audit hooks cannot be one (a
# script can still rewrite memory through tricks that raise no event). It stops
# a script that reaches for the network or for other files by ordinary means,
# which is what an agent writing a chart would do by mistake. Isolation at the
# operating-system level (another user, a firewall rule) is outside this tool.

_REFUSED_PREFIXES = (
    "socket.", "subprocess.", "ctypes.", "_winapi.", "winreg.", "msvcrt.",
    "http.client.", "urllib.", "ftplib.", "smtplib.", "poplib.", "imaplib.", "nntplib.", "telnetlib.",
    "webbrowser.", "os.exec", "os.spawn", "os.posix_spawn", "os.fork", "os.forkpty",
    # sqlite reaches files by itself (ATTACH, VACUUM INTO, a URI name) and can
    # load native extensions, none of it through Python's open(); a chart needs none of it.
    "sqlite3.",
)
_REFUSED = {
    "os.system", "os.startfile", "os.kill", "os.killpg", "os.link", "os.symlink",
    "shutil.unpack_archive", "shutil.make_archive", "os.chown", "os.chflags", "os.lchflags",
    "os.setxattr", "os.removexattr", "gc.get_objects", "gc.get_referrers", "gc.get_referents",
    "sys.setprofile", "sys.settrace", "sys._current_frames", "mmap.__new__",
}
_READS = {"os.listdir", "os.scandir", "glob.glob", "os.chdir", "os.listxattr", "os.getxattr"}
_CHANGES = {
    "os.remove", "os.rmdir", "os.mkdir", "os.chmod", "os.truncate", "os.utime", "os.rename", "os.replace",
    "shutil.rmtree", "shutil.copyfile", "shutil.copytree", "shutil.move", "shutil.copymode", "shutil.copystat",
}


def _real(path) -> str:
    """The path with links and junctions resolved, in one spelling for comparison."""
    return os.path.normcase(os.path.realpath(os.fsdecode(path)))


def _within(path: str, roots) -> bool:
    return any(path == root or path.startswith(root.rstrip("\\/") + os.sep) for root in roots)


def _readable_roots(script_dir: str) -> list[str]:
    import site

    import matplotlib
    from matplotlib import font_manager

    roots = {script_dir, sys.prefix, sys.base_prefix, sys.exec_prefix}
    roots.update(p for p in sys.path if p and os.path.isdir(p))
    try:
        roots.update(site.getsitepackages())
        roots.add(site.getusersitepackages())
    except AttributeError:
        pass
    roots.update({matplotlib.get_data_path(), matplotlib.get_cachedir(), matplotlib.get_configdir()})
    # The fonts matplotlib knows: the folders it found them in.
    roots.update(os.path.dirname(f.fname) for f in font_manager.fontManager.ttflist)
    for env, sub in (("WINDIR", "Fonts"), ("LOCALAPPDATA", os.path.join("Microsoft", "Windows", "Fonts"))):
        if os.environ.get(env):
            roots.add(os.path.join(os.environ[env], sub))
    return sorted({_real(r) for r in roots if r})


_NATIVE_SUFFIXES = (".pyd", ".so", ".dll", ".dylib")


def _native_modules(script_dir: str) -> list[str]:
    """Extension modules in the script's folder or below: importing one runs native
    code no audit hook sees. (The fence also refuses writing such files, so the
    script cannot add one after this check.)"""
    found = []
    for folder, _, names in os.walk(script_dir):
        found += [os.path.relpath(os.path.join(folder, n), script_dir) for n in names if n.lower().endswith(_NATIVE_SUFFIXES)]
    return sorted(found)


def _source_only_imports(script_dir: str) -> None:
    """Modules in the script's folder (and its subfolders) load from Python source only.

    However a native module got there or is spelled, the import machinery for
    that folder has no loader for extension modules (or bytecode), so none is
    ever loaded from it: native code would run where no audit hook can see.
    """
    from importlib.machinery import SOURCE_SUFFIXES, FileFinder, SourceFileLoader

    root = (_real(script_dir),)

    def source_only(path: str):
        # Folders only: runpy asks the path hooks about the script file itself,
        # and a file must fall through so it is run as a plain script.
        if not os.path.isdir(path) or not _within(_real(path), root):
            raise ImportError  # not ours: the next path hook handles it
        return FileFinder(path, (SourceFileLoader, SOURCE_SUFFIXES))

    sys.path_hooks.insert(0, source_only)
    sys.path_importer_cache.clear()


# Files in the script's folder the script may not write: what this tool reads
# (another figure's source, a deck used as a theme, the record of what it drew)
# and what it writes for other figures. A script that rewrote them would change
# what the next drawing runs or trusts.
_PROTECTED_SUFFIXES = (
    ".py", ".mmd", ".mermaid", ".puml", ".plantuml", ".pu", ".dot", ".gv", ".shapes.json", ".chart.json", ".md", ".markdown",
    ".svg", ".png", ".pptx", ".potx", ".thmx", ".xlsx", ".drawio", ".lock",
)
_RECORD_PREFIX = ".drawsmith"

# What a script may write besides its figure: data files, directly in its own
# folder (not in a subfolder, not hidden). Anything else (a hook in .git, a
# task in .vscode, a .bat, a module) could run later outside this drawing.
_DATA_SUFFIXES = (".csv", ".tsv", ".txt", ".json", ".dat", ".npy", ".npz", ".log")


def _no_programs(*args, **kwargs):
    """Put in place of _posixsubprocess.fork_exec. Defined here, apart from the
    hook, so that nothing reachable through it (its closure, its defaults) is
    shared with the hook."""
    raise PermissionError(
        "drawsmith: スクリプトからほかのプログラムの起動、ネイティブの呼び出し、レジストリ、リンクの作成などの操作は"
        "できない（_posixsubprocess.fork_exec）。図を描くことだけを書く"
    )


def _install_fence(script_dir: str, readable: list[str], out_base: str, inputs=()):
    """Add the hook. Everything it decides with is captured here, out of the script's reach.

    The hook reads no module global and no attribute of a module the script can
    reach: the sets, the path functions and the builtins it uses are bound now,
    as locals of this closure. A script that empties this module's tables or
    replaces os.path.realpath afterwards changes nothing the hook sees.

    The hook never runs the script's code: it reads a path only when it is a
    str or bytes (decided by the exact type). open() and the os functions hand
    their event the path as the text they will use; shutil's functions hand
    over what the script gave, and a path object there is let through, since
    every file operation inside them raises its own event and is checked there.

    Returns the set of files the script read in its own folder (its data): a
    figure drawn from them is current only while they are unchanged.
    """
    # Bound once; the hook below uses only these names.
    realpath, normcase = os.path.realpath, os.path.normcase
    _type, _bytes, _decode = type, bytes, bytes.decode
    fs_encoding, fs_errors = sys.getfilesystemencoding(), sys.getfilesystemencodeerrors()
    basename, split, splitdrive, dirname = os.path.basename, os.path.split, os.path.splitdrive, os.path.dirname
    sep = os.sep
    # Flags that only say how to read. Any other flag counts as a write:
    # O_TRUNC empties a file opened "for reading", O_TEMPORARY deletes it on close.
    read_only_flags = 0
    for flag in ("O_BINARY", "O_TEXT", "O_NOINHERIT", "O_CLOEXEC", "O_RANDOM", "O_SEQUENTIAL",
                 "O_NOFOLLOW", "O_DIRECTORY", "O_NONBLOCK", "O_NOCTTY", "O_NOATIME", "O_LARGEFILE", "O_PATH"):
        read_only_flags |= getattr(os, flag, 0)
    not_reading = ~read_only_flags
    _any, _len, _int, _str = any, len, int, str
    _PermissionError = PermissionError
    refused = frozenset(_REFUSED)
    refused_prefixes = tuple(_REFUSED_PREFIXES)
    network_prefixes = ("socket.", "http.", "urllib.", "ftplib.", "smtplib.", "poplib.", "imaplib.", "nntplib.", "telnetlib.", "webbrowser.")
    reads_events = frozenset(_READS)
    change_events = frozenset(_CHANGES)
    native = tuple(_NATIVE_SUFFIXES)
    # Python's own source and bytecode suffixes (".pyw" on Windows, ".pyc" in
    # __pycache__, which an import of a module next to the script would load)
    # and ".pth" files count as sources too.
    from importlib.machinery import BYTECODE_SUFFIXES, SOURCE_SUFFIXES

    protected = tuple(_PROTECTED_SUFFIXES) + tuple(SOURCE_SUFFIXES) + tuple(BYTECODE_SUFFIXES) + (".pth",)
    data_suffixes = tuple(_DATA_SUFFIXES)
    _stat = os.stat
    from stat import S_ISDIR as is_dir_mode

    def is_dir(path: str) -> bool:
        try:
            return is_dir_mode(_stat(path).st_mode)
        except (OSError, ValueError):
            return False
    record_prefix = _RECORD_PREFIX

    def text_of(path):
        """The path as text, or None for anything but str and bytes (decided by
        the exact type, so no code of the script's runs here)."""
        kind = _type(path)
        if kind is _str:
            return path
        if kind is _bytes:
            return _decode(path, fs_encoding, fs_errors)
        return None

    def real(path) -> str:
        return normcase(realpath(path))

    def within(path: str, roots) -> bool:
        return _any(path == root or path.startswith(root.rstrip("\\/") + sep) for root in roots)

    readable = tuple(readable)
    own_folder = (real(script_dir),)
    # Where a native module may come from: Python and its packages, never the
    # script's folder. Python reports every module it loads from a file with
    # the "import" event, whatever the file is called, so a native module
    # copied in under another name ("data.bin") is caught there too.
    trusted = tuple(r for r in (real(x) for x in readable) if not within(r, own_folder))
    sources = (".py", ".pyc")
    read_here: set[str] = set()
    writable_dirs = own_folder
    out_dir = real(dirname(out_base))
    out_stem = normcase(basename(out_base))
    # The files this drawing was given besides the script (a deck or a colour
    # file used as the theme): never written, wherever they are.
    given = frozenset(real(p) for p in inputs)

    def own_output(path: str) -> bool:
        # This drawing's own outputs: <stem>.svg / .png, or <stem>-N.svg / .png for several figures.
        folder, name = split(path)
        if folder != out_dir or not name.startswith(out_stem):
            return False
        rest = name[_len(out_stem):]
        stem, _, ext = rest.rpartition(".")
        return ext in ("svg", "png") and (stem == "" or (stem.startswith("-") and stem[1:].isdigit()))

    def may_write(path: str) -> bool:
        # Windows reads "x.pyd::$DATA" (a named stream) and "x.pyd." / "x.pyd "
        # (trailing dots and spaces dropped) as x.pyd: refuse streams outright,
        # and look at the name the way Windows will.
        if ":" in splitdrive(path)[1]:
            return False
        name = basename(path).rstrip(". ").lower()
        if name.endswith(native):
            return False  # a native module written now could be imported next
        if path in given:
            return False
        if own_output(path):
            return True
        folder, _ = split(path)
        if folder != own_folder[0] or not name or name.startswith("."):
            return False  # only directly in the script's folder, nothing hidden
        if record_prefix in name or name.endswith(protected):
            return False  # the record, a source or another figure's output
        return name.endswith(data_suffixes)

    def why_not(path: str, doing: str) -> str:
        if within(path, writable_dirs):
            kinds = "・".join(data_suffixes)
            return (f"データのファイル（スクリプトのフォルダの直下の {kinds}）のほかの{doing}"
                    "（図の文字や描いた記録など、このツールが読むファイルや、隠しフォルダ・サブフォルダのファイル）")
        return f"スクリプトのフォルダの外{'への書き込み' if doing == '書き込み' else 'のファイルの変更'}"

    def refuse(what: str, event: str):
        raise _PermissionError(f"drawsmith: スクリプトから{what}はできない（{event}）。図を描くことだけを書く")

    def hook(event: str, args) -> None:
        if event == "import":
            module = args[0] if args else None
            if module == "_posixsubprocess":
                refuse("ほかのプログラムの起動、ネイティブの呼び出し、レジストリ、リンクの作成などの操作", "import _posixsubprocess")
            filename = args[1] if _len(args) > 1 else None
            if _type(filename) is _str and not filename.lower().endswith(sources):
                target = real(filename)
                if within(target, own_folder) or not within(target, trusted):
                    refuse(f"ネイティブのモジュールの読み込み（{filename}）", event)
            return
        if event in refused or event.startswith(refused_prefixes):
            if event.startswith(network_prefixes):
                refuse("通信", event)
            refuse("ほかのプログラムの起動、ネイティブの呼び出し、レジストリ、リンクの作成などの操作", event)
        if event == "open":
            path = args[0] if args else None
            if path is None or _type(path) is _int:
                return
            text = text_of(path)
            if text is None:
                refuse("パスのオブジェクトのままファイルを開くこと（str(パス) で文字列にして渡す）", event)
            if text == ":memory:":
                return
            mode = args[1] if _len(args) > 1 else "r"
            flags = args[2] if _len(args) > 2 else 0
            writing = (_type(mode) is _str and _any(c in mode for c in "wax+")) or (
                _type(flags) is _int and flags & not_reading
            )
            target = real(text)
            if writing and not may_write(target):
                refuse(f"{why_not(target, '書き込み')}（{path}）", event)
            if not writing and not within(target, readable):
                refuse(f"スクリプトのフォルダの外のファイルの読み込み（{path}）", event)
            if is_dir(target):
                # A folder opened as a file is a base for paths relative to it
                # (dir_fd), which this hook would read against the current folder.
                refuse(f"フォルダを開くこと（{path}）", event)
            if not writing and within(target, own_folder) and not target.endswith(".pyc"):
                read_here.add(target)
            return
        if event in reads_events:
            path = args[0] if args else "."
            if path is None or _type(path) is _int:
                return
            text = text_of(path)
            if text is None:
                refuse("パスのオブジェクトのままの一覧の取得（str(パス) で文字列にして渡す）", event)
            if not within(real(text), readable):
                refuse(f"スクリプトのフォルダの外の一覧の取得（{path}）", event)
            return
        if event in change_events:
            for path in args[:2]:
                if path is None or _type(path) is _int:
                    continue
                text = text_of(path)
                if text is None:
                    continue  # shutil's own event: the operations inside it are checked one by one
                if not may_write(real(text)):
                    refuse(f"{why_not(real(text), '変更')}（{text}）", event)

    # On POSIX, subprocess starts programs through _posixsubprocess.fork_exec,
    # which raises no audit event of its own. It is already loaded (subprocess
    # imports it), so the loaded copy is disarmed here, and loading it again is
    # refused by the hook.
    for module_name, attribute in (("_posixsubprocess", "fork_exec"), ("subprocess", "_fork_exec")):
        loaded = sys.modules.get(module_name)
        if loaded is not None and hasattr(loaded, attribute):
            setattr(loaded, attribute, _no_programs)

    sys.addaudithook(hook)
    return read_here


def _dpi(width_inches: float, target: int, low: int, high: int) -> int:
    if width_inches <= 0:
        return low
    return int(max(low, min(high, target / width_inches)))


def main() -> None:
    with open(sys.argv[1], encoding="utf-8") as f:
        job = json.load(f)
    # Opened before the fence goes up, and the only way the report is written:
    # the report path itself is never writable from the script.
    report = open(job["result"], "w", encoding="utf-8")  # noqa: SIM115 - closed at the end of main
    source = job["source"]
    result: dict = {"outputs": [], "errors": [], "warnings": []}

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from cycler import cycler

    # Few colours (six accents, a handful of greys) would come round again, and
    # the seventh line would look like the first. Each round of colours gets the
    # next line style instead: solid, then dashed, dotted, dash-dot.
    styles = cycler(linestyle=["-", "--", ":", "-."])
    if job.get("theme") == "mono":
        plt.style.use("grayscale")
        plt.rcParams["axes.prop_cycle"] = styles * cycler(color=plt.rcParams["axes.prop_cycle"].by_key()["color"])
    deck = job.get("palette")
    if deck:
        # A deck's theme: series in accent1..6, text and axes in its dark colours.
        plt.rcParams["axes.prop_cycle"] = styles * cycler(color=[deck[f"accent{i}"] for i in range(1, 7)])
        for key in ("text.color", "axes.labelcolor", "xtick.color", "ytick.color", "axes.titlecolor"):
            plt.rcParams[key] = deck["dk1"]
        plt.rcParams["axes.edgecolor"] = deck["dk2"]
        plt.rcParams["figure.facecolor"] = deck["lt1"]
        plt.rcParams["axes.facecolor"] = deck["lt1"]
    plt.rcParams["font.family"] = "sans-serif"
    plt.rcParams["font.sans-serif"] = list(job["fonts"]) + list(plt.rcParams["font.sans-serif"])
    plt.rcParams["axes.unicode_minus"] = False
    # Text stays text in the SVG, as in the other engines: once pasted into a
    # document it can be searched and its words corrected. The PNG is drawn by
    # matplotlib itself and does not depend on this.
    plt.rcParams["svg.fonttype"] = "none"
    # Missing candidates are expected; the glyph warnings below are what matters.
    logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
    plt.show = lambda *args, **kwargs: None

    script_dir = os.path.dirname(os.path.abspath(source))
    native = _native_modules(script_dir)
    if native:
        result["errors"].append(
            {"line": None, "message": f"スクリプトのフォルダにネイティブのモジュールがあるので描かない（{', '.join(native)}）。図のための専用のフォルダに置く"}
        )
        json.dump(result, report, ensure_ascii=False)
        report.close()
        return
    reads = _install_fence(script_dir, _readable_roots(script_dir), job["out_base"], job.get("inputs", ()))

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        # Like running the script directly: modules next to it can be imported.
        sys.path.insert(0, script_dir)
        _source_only_imports(script_dir)
        try:
            runpy.run_path(source, run_name="__main__")
        except SystemExit as e:
            if e.code not in (None, 0):
                result["errors"].append({"line": _error_line(e, source), "message": f"スクリプトが終了コード {e.code} で終わった"})
        except BaseException as e:  # noqa: BLE001 - every failure of the script is reported
            result["errors"].append({"line": _error_line(e, source), "message": f"{type(e).__name__}: {e}"})

        if not result["errors"]:
            numbers = plt.get_fignums()
            if not numbers:
                result["errors"].append({"line": None, "message": "図が描かれていない（plt.subplots() などで図を作る）"})
            low, high = job["png_dpi_range"]
            # Saving runs code the script left behind (an artist's draw()), still
            # inside the fence: a failure there is the script's, reported against
            # its line, and nothing half-saved is kept.
            try:
                for index, number in enumerate(numbers, 1):
                    fig = plt.figure(number)
                    suffix = "" if len(numbers) == 1 else f"-{index}"
                    for fmt in job["formats"]:
                        path = f"{job['out_base']}{suffix}.{fmt}"
                        kwargs = {"bbox_inches": "tight"}
                        if fmt == "png":
                            kwargs["dpi"] = _dpi(fig.get_figwidth(), job["png_target_width"], low, high)
                        result["outputs"].append(path)
                        fig.savefig(path, **kwargs)
            except BaseException as e:  # noqa: BLE001 - reported like any failure of the script
                result["errors"].append({"line": _error_line(e, source), "message": f"保存の途中で: {type(e).__name__}: {e}"})
                for path in result["outputs"]:
                    try:
                        os.remove(path)
                    except OSError:
                        pass
                result["outputs"] = []

    # A glyph missing from the font is about the figure (the text shows as boxes).
    # Other warnings raised from a line of the script (a file it left open, a
    # deprecated call) are about the script, and are marked so they are not taken
    # for a problem in the drawing. matplotlib reports warnings against the caller,
    # so the file name alone cannot tell the two apart.
    seen = set()
    figure_notes, script_notes = [], []
    for w in caught:
        message = str(w.message)
        if message in seen:
            continue
        seen.add(message)
        from_script = _same_file(w.filename, source)
        line = w.lineno if from_script else None
        if re.search(r"Glyph \d+ .*missing from font", message) or not from_script:
            figure_notes.append({"line": line, "message": message})
        else:
            label = f"{w.category.__name__}: " if w.category is not UserWarning else ""
            script_notes.append({"line": line, "message": f"スクリプトの注意（図には関係しない）: {label}{message}"})
    result["warnings"] = figure_notes + script_notes
    result["reads"] = sorted(reads)

    json.dump(result, report, ensure_ascii=False)
    report.close()


if __name__ == "__main__":
    main()

"""`drawsmith setup`: install the engines that are not plain commands on PATH."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import urllib.request
from pathlib import Path

from .environment import find_browser, find_program, home

# Pinned versions: the same bytes on every machine, checked against hashes kept
# here, so a compromised release or registry entry is refused rather than run.
# To move to a newer version, change these (and the lock file) on purpose.
MERMAID_LOCK_DIR = Path(__file__).parent / "engines" / "mermaid"  # package.json + package-lock.json (with integrity hashes)
MERMAID_CLI_VERSION = "12.2.0"
# The MIT-licensed build, so that nothing GPL ends up next to this tool.
PLANTUML_VERSION = "1.2026.10"
PLANTUML_JAR = f"plantuml-mit-{PLANTUML_VERSION}.jar"
PLANTUML_URL = f"https://github.com/plantuml/plantuml/releases/download/v{PLANTUML_VERSION}/{PLANTUML_JAR}"
PLANTUML_SHA256 = "30a66b81a16127fd3ec560992f31964fe9ae3f1233c614ef4558a4558a21489e"


class SetupError(Exception):
    pass


def setup_mermaid(log=print, package: str | None = None) -> Path:
    """Install mermaid-cli with npm, exactly as pinned.

    The pinned package.json and package-lock.json are copied in and installed
    with `npm ci`: every package at the locked version, each checked against the
    integrity hash in the lock file. npm follows the user's .npmrc (an in-house
    registry, a proxy), so this works behind a company network too. With a
    browser already on the machine, install scripts are not run at all
    (puppeteer's, which only downloads a browser, is the only one in the lock).

    `package` installs something else instead (a version, a local .tgz) with
    `npm install`; that is not pinned, and says so. With no registry at all, copy
    the folder this creates from a machine that has one.
    """
    npm = find_program("npm")
    if not npm:
        raise SetupError("npm が見つからない。Node.js（https://nodejs.org/）を入れてから、もう一度実行する")
    target = home() / "mermaid"
    target.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    browser = find_browser()
    if browser:
        env["PUPPETEER_SKIP_DOWNLOAD"] = "1"
        log(f"ブラウザは入っているものを使う: {browser}")
    else:
        log("ブラウザが見つからないので、mermaid-cli が Chromium を落とす（数百 MB）")

    if package:
        log(f"指定されたものを入れる（版は固定されない）: {package}")
        spec = str(Path(package).resolve()) if Path(package).exists() else package
        (target / "package.json").write_text('{"private": true}\n', encoding="utf-8")
        (target / "package-lock.json").unlink(missing_ok=True)
        cmd = [npm, "install", "--no-audit", "--no-fund", spec]
    else:
        log(f"mermaid-cli {MERMAID_CLI_VERSION} を、固定した版とハッシュのとおりに入れる: {target}")
        for name in ("package.json", "package-lock.json"):
            shutil.copyfile(MERMAID_LOCK_DIR / name, target / name)
        cmd = [npm, "ci", "--no-audit", "--no-fund"]
        if browser:
            cmd.append("--ignore-scripts")
    proc = subprocess.run(cmd, cwd=target, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-10:])
        raise SetupError(f"{' '.join(cmd[1:3])} が失敗した:\n{tail}")
    version = installed_mermaid_version()
    log(f"mermaid-cli {version} を入れた")
    return target


def installed_mermaid_version() -> str | None:
    package = home() / "mermaid" / "node_modules" / "@mermaid-js" / "mermaid-cli" / "package.json"
    try:
        return json.loads(package.read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        return None


def plantuml_dir() -> Path:
    return home() / "plantuml"


def find_plantuml_jar() -> Path | None:
    override = os.environ.get("DRAWSMITH_PLANTUML_JAR")
    if override:
        return Path(override) if Path(override).is_file() else None
    jars = sorted(plantuml_dir().glob("plantuml*.jar"), key=lambda p: p.stat().st_mtime)
    return jars[-1] if jars else None


def setup_plantuml(log=print, jar: str | None = None, sha256: str | None = None) -> Path:
    """Fetch the pinned MIT build of PlantUML and check it against the pinned hash,
    or copy a jar given as `jar` (no network)."""
    if not find_program("java"):
        raise SetupError("java が見つからない。Java 11 以降（たとえば https://adoptium.net/）を入れてから、もう一度実行する")
    if jar:
        return _install_local_jar(Path(jar), sha256, log)

    target_dir = plantuml_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / PLANTUML_JAR
    log(f"{PLANTUML_JAR} を落とす")
    partial = target.with_suffix(".part")
    digest = hashlib.sha256()
    request = urllib.request.Request(PLANTUML_URL, headers={"User-Agent": "drawsmith-setup"})
    with urllib.request.urlopen(request, timeout=120) as response, open(partial, "wb") as out:
        while chunk := response.read(1 << 16):
            digest.update(chunk)
            out.write(chunk)
    if digest.hexdigest() != PLANTUML_SHA256:
        partial.unlink(missing_ok=True)
        raise SetupError(f"落としたファイルのハッシュが、固定した値と合わない（{digest.hexdigest()}）。入れなかった")
    partial.replace(target)
    for old in target_dir.glob("plantuml*.jar"):
        if old != target:
            old.unlink()
    log(f"PlantUML {PLANTUML_VERSION} を入れた: {target}（固定したハッシュと一致）")
    return target


def plantuml_matches_pin(jar: Path) -> bool:
    digest = hashlib.sha256()
    with open(jar, "rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest() == PLANTUML_SHA256


def _install_local_jar(source: Path, sha256: str | None, log) -> Path:
    if not source.is_file():
        raise SetupError(f"{source} がない")
    data = source.read_bytes()
    if not data.startswith(b"PK"):
        raise SetupError(f"{source} は jar（zip）ではない")
    digest = hashlib.sha256(data).hexdigest()
    expected = sha256.lower().removeprefix("sha256:") if sha256 else PLANTUML_SHA256
    if digest != expected:
        if sha256:
            raise SetupError(f"ハッシュが合わない（{digest}）")
        log(f"注意: 固定した版（{PLANTUML_VERSION}）の jar ではない（sha256 {digest}）。指定された jar をそのまま入れる")
    target_dir = plantuml_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    name = source.name if source.name.startswith("plantuml") else f"plantuml-{source.name}"
    target = target_dir / name
    target.write_bytes(data)
    for old in target_dir.glob("plantuml*.jar"):
        if old != target:
            old.unlink()
    log(f"PlantUML を入れた: {target}（sha256 {digest}{'、確かめた' if digest == expected else ''}）")
    return target


# The Python that runs matplotlib scripts in the box: python.org's embeddable
# package, pinned by its SHA-256 (the value python.org publishes for this file).
PYTHON_RUNTIME_ZIP = "python-3.13.17-embed-amd64.zip"
PYTHON_RUNTIME_URL = f"https://www.python.org/ftp/python/3.13.17/{PYTHON_RUNTIME_ZIP}"
PYTHON_RUNTIME_SHA256 = "9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38"


def setup_python(log=print, zip_path: str | None = None, wheels: str | None = None) -> Path:
    """Install the Python that runs matplotlib scripts in the box, and make the box.

    The embeddable package is checked against the pinned hash, and numpy and
    matplotlib are installed from wheels pinned by version and hash
    (engines/python/requirements.txt) with this Python's pip, from the package
    index or from a folder of wheels (`wheels`, no network). It is built next to
    the old one and swapped in only once it imports and draws.
    """
    import platform
    import sys
    import zipfile

    from . import isolation

    if sys.platform != "win32":
        raise SetupError("箱で使う Python は、いまは Windows だけ")
    if platform.machine().lower() not in ("amd64", "x86_64"):
        raise SetupError(f"この CPU（{platform.machine()}）向けの箱の Python はまだない（64 ビットの x86 だけ）")

    target = isolation.runtime_dir()
    target.parent.mkdir(parents=True, exist_ok=True)
    building = target.with_name(target.name + ".new")
    old = target.with_name(target.name + ".old")
    for leftover in (building, old):
        if leftover.exists():
            shutil.rmtree(leftover)

    archive = target.parent / PYTHON_RUNTIME_ZIP
    if zip_path:
        source = Path(zip_path)
        if not source.is_file():
            raise SetupError(f"{source} がない")
        shutil.copyfile(source, archive)
    else:
        log(f"{PYTHON_RUNTIME_ZIP} を落とす")
        request = urllib.request.Request(PYTHON_RUNTIME_URL, headers={"User-Agent": "drawsmith-setup"})
        with urllib.request.urlopen(request, timeout=300) as response, open(archive, "wb") as out:
            while chunk := response.read(1 << 16):
                out.write(chunk)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    if digest != PYTHON_RUNTIME_SHA256:
        archive.unlink(missing_ok=True)
        raise SetupError(f"Python の配布物のハッシュが、固定した値と合わない（{digest}）。入れなかった")

    try:
        with zipfile.ZipFile(archive) as z:
            z.extractall(building)
        archive.unlink(missing_ok=True)
        # The embeddable Python finds its paths in this file only: its library and our packages.
        site_packages = building / "Lib" / "site-packages"
        site_packages.mkdir(parents=True)
        (building / "python313._pth").write_text("python313.zip\n.\nLib\\site-packages\n", encoding="utf-8")

        log("numpy と matplotlib を、固定した版とハッシュのとおりに入れる")
        command = [
            sys.executable, "-m", "pip", "install", "--target", str(site_packages), "--no-deps", "--require-hashes",
            "--only-binary=:all:", "--platform", "win_amd64", "--python-version", "3.13", "--implementation", "cp",
            "--abi", "cp313", "--abi", "abi3", "--abi", "none", "--no-compile", "--disable-pip-version-check",
            "-r", str(isolation.REQUIREMENTS),
        ]
        if wheels:
            command += ["--no-index", "--find-links", str(Path(wheels).resolve())]
        done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if done.returncode != 0:
            tail = "\n".join(done.stderr.strip().splitlines()[-8:])
            raise SetupError(f"パッケージを入れられなかった（pip の終了コード {done.returncode}）:\n{tail}")

        # Check it runs, and build matplotlib's font list once, here, so a drawing
        # in the box does not rebuild it every time (it gets a copy).
        python = building / "python.exe"
        cache = building / "mplcache"
        check = subprocess.run(
            [str(python), "-I", "-B", "-c", "import numpy, matplotlib, matplotlib.font_manager; print(numpy.__version__, matplotlib.__version__)"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env={**os.environ, "MPLCONFIGDIR": str(cache)},
        )
        if check.returncode != 0:
            raise SetupError(f"入れた Python で matplotlib を読み込めない: {check.stderr.strip()[-300:]}")
    except BaseException:
        shutil.rmtree(building, ignore_errors=True)
        archive.unlink(missing_ok=True)
        raise

    if target.exists():
        target.rename(old)
    building.rename(target)
    shutil.rmtree(old, ignore_errors=True)

    report = isolation.prepare(log)
    if "error" in report:
        raise SetupError(f"箱を用意できなかった: {report['error']}")
    (target / isolation.MARKER).write_text(
        json.dumps({"python": isolation.RUNTIME_VERSION, "requirements": isolation.requirements_digest(), "boxes": report["boxes"]}),
        encoding="utf-8",
    )
    versions = check.stdout.strip().split()
    log(f"箱で使う Python {isolation.RUNTIME_VERSION}（numpy {versions[0]}、matplotlib {versions[1]}）を入れた: {target}")
    log(".py の図は、回ごとに新しく作る箱の中で描く（終わったら消す）")
    return target


SETUPS = {"mermaid": setup_mermaid, "plantuml": setup_plantuml, "python": setup_python}

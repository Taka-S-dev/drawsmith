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


SETUPS = {"mermaid": setup_mermaid, "plantuml": setup_plantuml}

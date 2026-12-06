"""The record of what this tool wrote in a folder: `.drawsmith.json`.

One file per output folder. For every figure (keyed by its output base name,
"図" for 図.svg, 図.png, ...) it holds:

- the source it was drawn from (relative to the folder, so a folder copied or
  moved with its sources keeps working), and for each output file: its hash,
  the hash of the source text it was made from, the hashes of the files the
  drawing read (data next to a script), and the key of the whole request;
- what drawing it reported: warnings, notes, and the text sizes measured for
  every destination, so a figure taken as unchanged reports exactly what it
  reported when it was drawn.

The record is replaced together with the outputs it describes (see
core._commit): it never says something the files in the folder do not.

Names are compared the way the file system compares them: on Windows, ITEM.svg
and item.svg are one file, and so one owner.

Nothing of the drawings is copied here: only names, hashes and reports.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

NAME = ".drawsmith.json"
LOCK = ".drawsmith.lock"
VERSION = 1
LOCK_WAIT = 60.0  # seconds to wait for another run writing to the same folder
LOCK_STALE = 600.0  # a lock older than this was left by a run that died


class ManifestError(Exception):
    pass


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def same_path(a: Path, b: Path) -> bool:
    return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))


def same_name(a: str, b: str) -> bool:
    return os.path.normcase(a) == os.path.normcase(b)


def _problems(data) -> list[str]:
    """Where the record is not in the shape this tool writes."""
    if not isinstance(data, dict):
        return ["一番外が {} ではない"]
    if data.get("version") != VERSION:
        return [f"版が {data.get('version')!r}（この道具は {VERSION}）"]
    figures = data.get("figures")
    if not isinstance(figures, dict):
        return ["figures が {} ではない"]
    found = []
    for figure, record in figures.items():
        where = f"figures.{figure}"
        if not isinstance(record, dict):
            found.append(f"{where} が {{}} ではない")
            continue
        if not isinstance(record.get("source"), str):
            found.append(f"{where}.source が文字ではない")
        outputs = record.get("outputs")
        if not isinstance(outputs, dict):
            found.append(f"{where}.outputs が {{}} ではない")
            continue
        for name, entry in outputs.items():
            if not isinstance(entry, dict) or not all(isinstance(entry.get(k), str) for k in ("hash", "source_hash", "key")):
                found.append(f"{where}.outputs.{name} に hash・source_hash・key がそろっていない")
            elif "depends" in entry and not (
                isinstance(entry["depends"], dict) and all(isinstance(v, str) for v in entry["depends"].values())
            ):
                found.append(f"{where}.outputs.{name}.depends の形が違う")
        if not isinstance(record.get("reports", {}), dict):
            found.append(f"{where}.reports が {{}} ではない")
    return found


class Manifest:
    def __init__(self, folder: Path, data: dict | None = None):
        self.folder = Path(folder)
        self.data = data if data is not None else {"version": VERSION, "figures": {}}

    @property
    def figures(self) -> dict:
        return self.data.setdefault("figures", {})

    # ------------------------------------------------------------ reading

    @classmethod
    def load(cls, folder: Path) -> "Manifest":
        path = Path(folder) / NAME
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return cls(folder)
        except (OSError, ValueError) as e:
            raise ManifestError(f"{path} を読めない（{e}）。drawsmith recover {Path(folder)} で、読めない記録を脇に置いて直せる") from None
        problems = _problems(data)
        if problems:
            raise ManifestError(
                f"{path} の形が違う（{problems[0]}{' など' if len(problems) > 1 else ''}）。"
                f"drawsmith recover {Path(folder)} で、壊れた記録だけを外して直せる（元のファイルは残す）"
            )
        return cls(folder, data)

    @classmethod
    def salvage(cls, folder: Path) -> tuple["Manifest", list[str]]:
        """The record with only the entries that are in shape, and what was dropped."""
        path = Path(folder) / NAME
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return cls(folder), []
        except (OSError, ValueError) as e:
            return cls(folder), [f"読めない（{e}）"]
        kept = cls(folder)
        dropped = []
        if isinstance(data, dict) and isinstance(data.get("figures"), dict) and data.get("version") == VERSION:
            for figure, record in data["figures"].items():
                problems = _problems({"version": VERSION, "figures": {figure: record}})
                if problems:
                    dropped.extend(problems)
                else:
                    kept.figures[figure] = record
        else:
            dropped.extend(_problems(data))
        return kept, dropped

    def figure_key(self, figure: str) -> str | None:
        """The key the figure is recorded under (names compared as the file system does)."""
        return next((key for key in self.figures if same_name(key, figure)), None)

    def record(self, figure: str) -> dict | None:
        key = self.figure_key(figure)
        return self.figures[key] if key is not None else None

    def owner(self, name: str) -> tuple[str, dict] | None:
        """(figure name, its record) of the figure that wrote the file `name`, if any."""
        for figure, record in self.figures.items():
            if any(same_name(name, written) for written in record.get("outputs", {})):
                return figure, record
        return None

    def source_of(self, record: dict) -> Path:
        """The source a record was drawn from (recorded relative to this folder when it could be)."""
        source = Path(record["source"])
        return source if source.is_absolute() else (self.folder / source)

    @staticmethod
    def entry(record: dict, name: str) -> dict | None:
        return next((e for n, e in record.get("outputs", {}).items() if same_name(n, name)), None)

    def is_current(self, record: dict, entry: dict) -> bool:
        """Whether an output was drawn from its source as it is now, and from the
        files the drawing read as they are now."""
        source = self.source_of(record)
        if not source.is_file() or file_hash(source) != entry["source_hash"]:
            return False
        base = source.parent
        for relative, digest in entry.get("depends", {}).items():
            path = base / relative
            if not path.is_file() or file_hash(path) != digest:
                return False
        return True

    # ------------------------------------------------------------ writing

    def put(
        self,
        figure: str,
        source: Path,
        engine: str | None,
        key: str,
        source_hash: str,
        written: list[Path],
        report: dict,
        depends: dict[str, str] | None = None,
    ) -> None:
        """Record that `written` (files to be in this folder; hashed where they
        are now, by name) were made from `source`."""
        figure = self.figure_key(figure) or figure
        record = self.figures.setdefault(figure, {"outputs": {}, "reports": {}})
        record["source"] = self._relative(source)
        record["engine"] = engine
        made = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for path in written:
            for old in [n for n in record["outputs"] if same_name(n, path.name)]:
                del record["outputs"][old]
            entry = {"hash": file_hash(path), "source_hash": source_hash, "key": key, "made": made}
            if depends:
                entry["depends"] = dict(depends)
            record["outputs"][path.name] = entry
        record.setdefault("reports", {})[key] = report
        # Reports nothing refers to any more are dropped, so the record does not grow.
        used = {entry["key"] for entry in record["outputs"].values()}
        record["reports"] = {k: v for k, v in record["reports"].items() if k in used}

    def _relative(self, source: Path) -> str:
        source = Path(source).resolve()
        try:
            return Path(os.path.relpath(source, self.folder.resolve())).as_posix()
        except ValueError:  # another drive: no relative path
            return str(source)

    def dumps(self) -> str:
        return json.dumps(self.data, ensure_ascii=False, indent=1, sort_keys=True)

    def save(self) -> None:
        """Write the record on its own (used only when repairing it; drawings
        replace it together with their outputs)."""
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / NAME
        temporary = path.with_name(f"{NAME}.{os.getpid()}.tmp")
        temporary.write_text(self.dumps(), encoding="utf-8")
        os.replace(temporary, path)


@contextmanager
def locked(folder: Path):
    """Only one run writes into a folder at a time (outputs and the record together)."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    lock = folder / LOCK
    deadline = time.monotonic() + LOCK_WAIT
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > LOCK_STALE:
                    lock.unlink(missing_ok=True)
                    continue
            except OSError:
                continue
            if time.monotonic() > deadline:
                raise ManifestError(f"{folder} にほかの実行が書いている（{LOCK} が {LOCK_WAIT:g} 秒消えない）") from None
            time.sleep(0.05)
    try:
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        yield
    finally:
        lock.unlink(missing_ok=True)

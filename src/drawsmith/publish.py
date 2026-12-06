"""Putting a finished set of files in place as one: all of them, or none.

A drawing is made whole in a staging folder next to where it goes, together
with the folder's new record (`.drawsmith.json`). Publishing first moves every
file it replaces aside (into the staging folder), then moves the new files in.
If any step fails (a file held open by another program, a full disk), what was
moved in is taken out again and what was moved aside is put back, so the folder
holds the old set or the new set, never a mixture.

If putting the old files back fails too, nothing is thrown away: the staging
folder is kept with a `recovery.json` that says which old file belongs where,
the error names it, and `drawsmith recover` puts the old set back later. A
folder with an unfinished recovery is not written to until it is recovered.
"""

from __future__ import annotations

import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

RECOVERY = "recovery.json"
STAGING_PREFIX = ".drawsmith-"


class PublishError(Exception):
    def __init__(self, cause: OSError, unrestored: list[Path], staging: Path | None):
        self.cause = cause
        self.unrestored = unrestored
        self.staging = staging  # kept, with the old files, when something could not be put back
        detail = f"{type(cause).__name__}: {cause}"
        super().__init__(detail)


def publish(staged: list[Path], folder: Path, staging: Path) -> list[Path]:
    """Move `staged` files (all in `staging`) into `folder`, replacing files of the
    same names. Returns the published paths; raises PublishError having restored
    the folder when any move fails, or, if restoring failed too, having kept the
    old files and a note of where they go."""
    aside = staging / ".previous"
    aside.mkdir(exist_ok=True)
    moved_aside: list[tuple[Path, Path]] = []
    placed: list[tuple[Path, Path]] = []
    try:
        for path in staged:
            final = folder / path.name
            if final.exists():
                backup = aside / path.name
                _move(final, backup)
                moved_aside.append((final, backup))
        for path in staged:
            final = folder / path.name
            _move(path, final)
            placed.append((final, path))
    except OSError as e:
        stuck_new: list[Path] = []  # new files that could not be taken out again
        for final, origin in reversed(placed):
            try:
                _move(final, origin)
            except OSError:
                stuck_new.append(final)
        pending = []
        for final, backup in reversed(moved_aside):
            try:
                _move(backup, final)  # replaces a stuck new file of that name too
            except OSError:
                pending.append(final.name)
        had_old = {final for final, _ in moved_aside}
        to_remove = [p for p in stuck_new if p not in had_old]  # nothing was there before
        unrestored = [folder / name for name in pending] + to_remove
        if unrestored:
            # The old files are the last good copy: write down where each belongs
            # and keep them, instead of letting the staging folder be removed.
            # Names only, never paths: recovery rebuilds every path inside this
            # folder and this staging folder, so a note cannot point elsewhere.
            note = {
                "made": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "restore": pending,
                "remove": [p.name for p in to_remove],
                "error": f"{type(e).__name__}: {e}",
            }
            (staging / RECOVERY).write_text(json.dumps(note, ensure_ascii=False, indent=1), encoding="utf-8")
            raise PublishError(e, unrestored, staging) from None
        raise PublishError(e, [], None) from None
    return [final for final, _ in placed]


def pending_recoveries(folder: Path) -> list[Path]:
    """Staging folders left in `folder` by a publish that could not be undone."""
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.is_dir() and p.name.startswith(STAGING_PREFIX) and (p / RECOVERY).is_file())


def _plain_name(name) -> bool:
    """A bare file name: no folder part, no way up, no drive or stream."""
    return (
        isinstance(name, str)
        and name not in ("", ".", "..")
        and Path(name).name == name
        and not any(c in name for c in "/\\:")
    )


def recover(folder: Path) -> list[str]:
    """Put back the old files of every unfinished publish in `folder`.

    The note is only trusted for file names: every path is rebuilt inside
    `folder` and the staging folder's `.previous`, a staging folder or
    `.previous` that is a link is refused, so a note placed by anyone cannot
    make this move or delete files elsewhere. Returns what was done; raises
    OSError if a file still cannot be moved (the note is kept, to try again)."""
    folder = Path(folder)
    done = []
    for staging in pending_recoveries(folder):
        aside = staging / ".previous"
        # Judged on where things really are, not on is_symlink(), which does not
        # see Windows junctions: the staging folder must be a child of the
        # folder, and .previous a child of it.
        real_folder = folder.resolve()
        if staging.resolve() != real_folder / staging.name or aside.resolve() != real_folder / staging.name / ".previous":
            raise OSError(f"{staging} はリンクか、フォルダの外を指しているので扱わない")
        note = json.loads((staging / RECOVERY).read_text(encoding="utf-8"))
        restore, remove = note.get("restore", []), note.get("remove", [])
        if not isinstance(restore, list) or not isinstance(remove, list) or not all(_plain_name(n) for n in [*restore, *remove]):
            raise OSError(f"{staging / RECOVERY} にファイルの名前でないものがあるので扱わない")
        remaining = []
        for name in restore:
            backup, target = aside / name, folder / name
            if not backup.is_file() or backup.is_symlink() or backup.resolve() != aside.resolve() / name:
                continue
            try:
                _move(backup, target)
                done.append(f"{name} を前のものに戻した")
            except OSError:
                remaining.append(name)
        leftover = []
        for name in remove:
            try:
                (folder / name).unlink(missing_ok=True)
                done.append(f"{name} を取り除いた（前はなかったファイル）")
            except OSError:
                leftover.append(name)
        if remaining or leftover:
            note["restore"], note["remove"] = remaining, leftover
            (staging / RECOVERY).write_text(json.dumps(note, ensure_ascii=False, indent=1), encoding="utf-8")
            raise OSError(f"まだ戻せないファイルがある: {', '.join(remaining + leftover)}（{staging}）")
        shutil.rmtree(staging, ignore_errors=True)
    return done


def _move(source: Path, target: Path) -> None:
    # A seam for tests that make one move fail.
    os.replace(source, target)

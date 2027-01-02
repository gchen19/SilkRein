"""The files of a composed project: put in place without losing what somebody changed by hand."""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from silkrein.core.authoring.board_record import rewrite_bytes, sha256
from silkrein.core.authoring.sheet_record import COMPOSED
from silkrein.core.kicad_files import read_project

RECORD = COMPOSED  # what compose_sheets wrote last, beside the project


def sheets_before(out: Path, project: str) -> tuple[str, ...]:
    """The sheets of the spec that the project in ``out`` has from an earlier call."""
    return tuple(_read(out / f"{project}{RECORD}").get("sheets") or ())


def put_in_place(made: Path, out: Path, project: str, sheets=(), *, wrong: bool = False) -> dict:
    """Move the files of ``made`` to ``out``. One that is there and is not as this tool left it is
    copied to ``<file>.<time>.bak`` first; with ``wrong`` (the new nets are not the spec's,
    or could not be compared) every drawing that is replaced is. ``{"backed_up", "left_over"}``:
    file names."""
    record = out / f"{project}{RECORD}"
    known = _read(record).get("files") or {}
    stamp, backed_up, hashes = time.strftime("%Y%m%d-%H%M%S"), [], {}
    for new in sorted(p for p in made.iterdir() if p.suffix != ".kicad_prl"):  # KiCad's own
        old = out / new.name
        # its rules and net classes are the build's or the user's, and stay: nothing to back up
        merged = new.suffix == ".kicad_pro" and _with_sheets_of(new, old)
        hashes[new.name] = sha256(new)
        now = sha256(old) if old.is_file() else None
        if now == hashes[new.name]:
            continue
        if now and not merged and (wrong or now != known.get(new.name)):
            backup = _free(out / f"{new.name}.{stamp}.bak")
            shutil.copy2(old, backup)
            backed_up.append(backup.name)
        if new.suffix == ".kicad_pro":  # a board file: the next build is to know it (#1162)
            rewrite_bytes(old, new.read_bytes())
        else:
            shutil.copyfile(new, old)
    left = sorted(n for n in known if n not in hashes and (out / n).is_file())
    files = hashes | {n: known[n] for n in left}
    said = {"schema": 1, "sheets": list(sheets), "files": files}
    record.write_text(json.dumps(said, indent=1), encoding="utf-8")
    return {"backed_up": backed_up, "left_over": left}


def _free(path: Path) -> Path:
    names = (path, *(path.with_name(f"{path.name[:-4]}-{k}.bak") for k in range(1, 999)))
    return next(p for p in names if not p.exists())


def _read(path: Path) -> dict:
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _with_sheets_of(new: Path, old: Path) -> bool:
    """Give ``new`` everything of the project file ``old`` but the list of sheets."""
    try:
        was = read_project(old)
    except (OSError, ValueError):
        return False
    if not was or not isinstance(was, dict):
        return False
    was["sheets"] = _read(new)["sheets"]
    new.write_text(json.dumps(was, indent=2) + "\n", encoding="utf-8")
    return True

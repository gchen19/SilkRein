"""Which library files are ours to replace, and where a result goes when one is not (#59).

Every tool that writes a ``.kicad_mod``, ``.kicad_sym`` or 3D model notes it in a companion
file beside it, ``<stem>.provenance.json`` (the sidecar ``fetch_footprint`` already wrote),
under ``written``: the SHA-256 of the file as we left it, and the part it is of.

A file may be replaced only when that note is there, the file is still what it says, and it is
of the same part. Anything else stays as it is: a file somebody else made, one of ours that was
edited since, another part's, a link, a read-only file, and one that SilkRein wrote before
there were such notes, which cannot be told from the user's. The result then goes beside it
as ``<stem>_silkrein`` (``_silkrein2``, ... when that is not ours either), and the caller is
told. The same call made again finds its own companion and replaces that.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import stat
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from silkrein.core import sexpr

SCHEMA = "kicad_mcp.footprint_provenance.v1"
SUFFIX = "_silkrein"
#: ``fetch_footprint`` lets its backends work in a directory of this ending: all ours.
SCRATCH = ".fetch_scratch"


def symbol_names(path: Path) -> list[str] | None:
    """The top-level symbols of a ``.kicad_sym``; ``None`` when it does not parse.
    Parsed, not scanned by line: a library indented with spaces is not empty."""
    try:
        root = sexpr.loads(path.read_text(encoding="utf-8"))
    except Exception:  # unreadable: no opinion
        return None
    if sexpr.tag_of(root) != "kicad_symbol_lib":
        return None
    return [str(s[1]) for s in root if sexpr.tag_of(s) == "symbol" and len(s) > 1]


# --- the companion file ------------------------------------------------------

def sidecar_path(path: Path) -> Path:
    return path.with_name(f"{path.stem}.provenance.json")


def _read_sidecar(path: Path) -> dict[str, Any] | None:
    """What ``path``'s sidecar holds, ``{}`` when there is none (or an empty file),
    ``None`` when a file of that name is not a sidecar of ours, or cannot be read as one."""
    side = sidecar_path(path)
    if side.is_symlink():
        return None
    try:
        text = side.read_text(encoding="utf-8")
        data = json.loads(text) if text.strip() else {"schema": SCHEMA}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("schema") == SCHEMA else None


def _note_of(path: Path) -> dict[str, Any]:
    """The entry for ``path`` itself, ``{}`` without one."""
    written = (_read_sidecar(path) or {}).get("written")
    note = written.get(path.name) if isinstance(written, dict) else None
    return note if isinstance(note, dict) else {}


def _digest(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _in_scratch(path: Path) -> bool:
    return any(part.endswith(SCRATCH) for part in path.parts)


def record(path: Path, *, part: str, manufacturer: str | None = None) -> None:
    """Note that ``path`` is ours as it is now. Best effort: a file that could not be
    noted is only kept the next time."""
    path = Path(path)
    digest = _digest(path)
    data = _read_sidecar(path)
    if digest is None or data is None or _in_scratch(path):
        return
    written = data.get("written")
    note = {"sha256": digest, "part": part,
            **({"manufacturer": manufacturer} if manufacturer else {})}
    written = written if isinstance(written, dict) else {}
    if written.get(path.name) == note:
        return
    data = {"schema": SCHEMA, "part_number": part, **data,
            "written": {**written, path.name: note}}
    side = sidecar_path(path)
    tmp = side.with_name(f".{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(side)
    except OSError:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)


def is_ours(path: Path) -> bool:
    """Is ``path`` noted as ours, and unchanged since?"""
    digest = _note_of(Path(path)).get("sha256")
    return digest is not None and digest == _digest(Path(path))


def part_of(path: Path) -> str | None:
    """The part ``path`` was written for, when its note says so."""
    part = _note_of(Path(path)).get("part")
    return part if isinstance(part, str) else None


@contextlib.contextmanager
def editing(*paths: Path | None) -> Iterator[None]:
    """Our own changes to those of ``paths`` that are ours leave them ours."""
    ours = {p: _note_of(p) for p in map(Path, filter(None, paths)) if is_ours(p)}
    try:
        yield
    finally:
        for path, note in ours.items():
            record(path, part=note.get("part") or "", manufacturer=note.get("manufacturer"))


def provenance_place(path: Path, used: Path | None, notes: list[str]) -> Path:
    """Where the record of a fetch that was meant for ``path`` and went to ``used`` goes:
    beside ``path``, unless the sidecar there is somebody else's, or is the record of the file
    that was kept. Then beside ``used``, or the next name that is free."""
    side, old = sidecar_path(path), _read_sidecar(path)
    files = (old or {}).get("files")
    of_kept = (used not in (None, path) and isinstance(files, dict)
               and path.name in files.values() and os.path.lexists(path))
    if old is not None and not of_kept:
        return side
    names = _candidates(used if of_kept and used else path)
    new = next(sidecar_path(n) for n in names if _read_sidecar(n) is not None)
    if old is None:
        notes.append(f"{side} was not overwritten: it is not a record SilkRein wrote. The "
                     f"record of this fetch is in {new.name} beside it")
    return new


# --- where a result goes -----------------------------------------------------

def _same_maker(one: str | None, other: str | None) -> bool:
    """Not told apart unless both are stated and have no name in common."""
    if not one or not other:
        return True
    from silkrein.parts.footprints.lcsc import _manufacturer_needles
    return bool({one.lower(), *_manufacturer_needles(one)}
                & {other.lower(), *_manufacturer_needles(other)})


def _what_it_is(path: Path) -> str:
    """A file without a note, as the warning calls it."""
    if path.suffix != ".kicad_sym":
        return "it was there before, and nothing says that SilkRein wrote it"
    names = symbol_names(path)
    if names is None:
        return "it is not a symbol library that can be read"
    if len(names) > 1:
        return f"it is a library of {len(names)} symbols that SilkRein did not write"
    return "it was there before, and nothing says that SilkRein wrote it"


def _not_to_be_written(path: Path) -> str | None:
    """Why ``path`` is no plain, writable file, or ``None``."""
    st = path.lstat()
    if stat.S_ISLNK(st.st_mode) or (stat.S_ISREG(st.st_mode) and st.st_nlink > 1):
        return "it is a link to another file"
    if not stat.S_ISREG(st.st_mode):
        return "it is not a file"
    return None if st.st_mode & 0o222 else "it is read-only"


def _not_this_part(note: dict[str, Any], part: str, manufacturer: str | None) -> str | None:
    whose, maker = str(note.get("part") or ""), note.get("manufacturer")
    if whose.strip().casefold() != part.strip().casefold():
        return f"it is the file of {whose or 'another part'}, not of {part}"
    return None if _same_maker(maker, manufacturer) else (
        f"it is {maker}'s {part}, not {manufacturer}'s")


def why_kept(path: Path, *, part: str, manufacturer: str | None = None) -> str | None:
    """Why ``path`` may not be written for ``part``, or ``None``."""
    path = Path(path)
    if not os.path.lexists(path) or _in_scratch(path):
        return None
    if why := _not_to_be_written(path):
        return why
    note = _note_of(path)
    if not note:
        return _what_it_is(path)
    if note.get("sha256") != _digest(path):
        return "it was changed after SilkRein wrote it"
    return _not_this_part(note, part, manufacturer)


def _candidates(path: Path) -> Iterator[Path]:
    """``path``, then the names beside it, in the order they are tried."""
    yield path
    m = re.fullmatch(rf"(.+?){SUFFIX}(\d*)", path.stem)
    base, n = (m[1], int(m[2] or 1)) if m else (path.stem, 0)
    while True:
        n += 1
        yield path.with_name(f"{base}{SUFFIX}{n if n > 1 else ''}{path.suffix}")


def _say(notes: list[str], path: Path, why: str | None, used: Path) -> None:
    if why:
        notes.append(f"{path} was not overwritten: {why}. This result is in {used.name} beside "
                     f"it; to get it under the first name, move that file away and run again")


def choose(
    path: Path | str, *, part: str, notes: list[str], manufacturer: str | None = None,
) -> Path:
    """Where to write what should go to ``path``: there, or beside a file that is kept,
    which ``notes`` then says. :func:`record` the file once it is written."""
    path, kept = Path(path), None
    for name in _candidates(path):
        why = why_kept(name, part=part, manufacturer=manufacturer)
        if why is None:
            _say(notes, path, kept, name)
            return name
        kept = kept or why
    raise AssertionError  # the names never end


def holds(path: Path, data: bytes) -> bool:
    try:
        return path.is_file() and path.read_bytes() == data
    except OSError:
        return False


def write_generated(
    path: Path | str, data: bytes, *, part: str, notes: list[str],
) -> Path:
    """Write what a generator drew, and note it. A plain file that holds exactly this already
    has nothing of anybody else in it, and becomes ours: output from before there were notes."""
    path = Path(path)
    if holds(path, data) and not path.is_symlink() and path.stat().st_nlink == 1:
        if not is_ours(path):
            record(path, part=part)
        return path
    path = choose(path, part=part, notes=notes)
    path.write_bytes(data)
    record(path, part=part)
    return path


def place_copy(
    src: Path | str, path: Path | str, *, part: str, notes: list[str],
    manufacturer: str | None = None, reuse: bool = False,
) -> Path:
    """Copy somebody's file to ``path``, and note it. With ``reuse`` a file that holds the
    same already is named and left alone: for one that nothing edits later, a 3D model."""
    path, src = Path(path), Path(src)
    if path.exists() and path.samefile(src):
        return path
    if reuse:
        data = src.read_bytes()
        for name in _candidates(path):
            if holds(name, data):
                return name
            if name != path and not os.path.lexists(name):
                break
    path = choose(path, part=part, notes=notes, manufacturer=manufacturer)
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, path)
    record(path, part=part, manufacturer=manufacturer)
    return path


__all__ = [
    "SCHEMA", "choose", "editing", "holds", "is_ours", "part_of", "place_copy",
    "provenance_place", "record",
    "sidecar_path", "symbol_names", "why_kept", "write_generated",
]

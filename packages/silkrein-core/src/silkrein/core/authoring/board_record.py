"""The record a build keeps of its board files, while the build is still writing them.

``<project>.kicad_mcp.board.json`` is written when a build ends (``board_keep`` in the
authoring package): the hashes under ``files``, the build's own rules under ``dru_rules``.
A build that raises or is killed before that leaves files the record does not know. So the
build also notes, before it happens, what it is about to do. These keys are only in the
record of a build that has not finished:

* ``files_pending``: ``{file name: [SHA-256, ...]}``, the bytes a build was about to put in
  the file. The hash of what stood there stays beside it when a stopped build wrote that
  too, since a stop can come before the write as well as after it;
* ``edits_pending``: the hand-edited files a build found and then replaced, so that the next
  build to finish still says where the copy is;
* ``dru_rules_pending``: see :mod:`.dru_build_rules`.

A hash proves the bytes and nothing else: a file somebody edited after the stop has another
one. A write is noted only inside :func:`board_writes`, and not when somebody else changed
the file since this build last wrote it, because their change may be in the new bytes.

A tool that rewrites a board file after the build uses :func:`rewrite_bytes`, under the same
rule (#1162).
"""
from __future__ import annotations

import hashlib
import io
import json
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path

FILES = "files_pending"
EDITS = "edits_pending"
_SUFFIXES = (".kicad_pcb", ".kicad_pro", ".kicad_dru")


def record_path(pcb_path: Path | str) -> Path:
    """The sidecar beside ``<project>.kicad_pcb``: ``<project>.kicad_mcp.board.json``."""
    pcb = Path(pcb_path)
    return pcb.with_name(f"{pcb.stem}.kicad_mcp.board.json")


def read_record(pcb_path: Path | str) -> dict:
    """The whole record, ``{}`` when there is none that can be read."""
    try:
        data = json.loads(record_path(pcb_path).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_record(pcb_path: Path | str, record: dict) -> None:
    """Replace the record whole: a stop here costs nothing of the old one."""
    path = record_path(pcb_path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    tmp.replace(path)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pending_hashes(record: dict, name: str) -> list[str]:
    """What a build that did not finish wrote, or was about to write, in ``name``."""
    files = record.get(FILES)
    hashes = files.get(name) if isinstance(files, dict) else None
    return hashes if isinstance(hashes, list) else []


@dataclass
class _Writes:
    pcb: Path
    edits: list[dict]
    last: dict[str, str] = field(default_factory=dict)       # what this build put in each


_OPEN: ContextVar[_Writes | None] = ContextVar("board_writes", default=None)


@contextmanager
def board_writes(pcb_path: Path | str, edits: Iterable[dict] = ()) -> Iterator[None]:
    """A build writes the files of ``pcb_path`` in this block. ``edits`` are the
    hand-edited ones it found (``board_keep.guard_edited_board``)."""
    token = _OPEN.set(_Writes(Path(pcb_path).absolute(), list(edits)))
    try:
        yield
    finally:
        _OPEN.reset(token)


def _same_edit(a: dict, b: dict) -> bool:
    return (a["file"], a["sha256_before"]) == (b["file"], b["sha256_before"])


def _note(path: Path, data: bytes) -> None:
    writes, path = _OPEN.get(), path.absolute()
    if (writes is None or path.suffix not in _SUFFIXES
            or path.with_suffix("") != writes.pcb.with_suffix("")):
        return                                   # no build, or a probe board of one
    name, here = path.name, sha256(path) if path.is_file() else None
    if name in writes.last and here != writes.last[name]:
        return                                   # not ours alone any more
    new = hashlib.sha256(data).hexdigest()
    record = read_record(writes.pcb)
    was = pending_hashes(record, name)
    now = list(dict.fromkeys([*(h for h in was if h == here), new]))
    had = record.get(EDITS) or []
    # names, not paths: the project directory may move
    found = [{**e, "file": name, "backup": e["backup"] and Path(e["backup"]).name}
             for e in writes.edits if Path(e["file"]).name == name]
    edits = had + [e for e in found if not any(_same_edit(e, h) for h in had)]
    if now != was or edits != had:
        files = record.get(FILES)
        write_record(writes.pcb, {
            **record, FILES: {**(files if isinstance(files, dict) else {}), name: now},
            **({EDITS: edits} if edits else {})})
    writes.last[name] = new


def write_bytes(path: Path | str, data: bytes) -> None:
    """Write a file; one of the board files of a running build is noted first."""
    path = Path(path)
    _note(path, data)
    path.write_bytes(data)


def write_text(path: Path | str, text: str, encoding: str | None = None) -> None:
    """:func:`write_bytes` with the very bytes ``Path.write_text`` would write."""
    raw = io.BytesIO()
    with io.TextIOWrapper(raw, encoding=io.text_encoding(encoding)) as out:
        out.write(text)
        out.flush()
        data = raw.getvalue()
    write_bytes(path, data)


def write_outside_build(pcb_path: Path | str, path: Path, data: bytes) -> None:
    """A tool writes ``path``, a rule file of ``pcb_path``, with bytes the next build makes
    again from the spec (#1161). The record follows only when the file was still what the
    last build left: an edit somebody made before that stays one the next build finds."""
    record = read_record(pcb_path)
    files = record.get("files")
    ours = (isinstance(files, dict) and path.is_file()
            and files.get(path.name) == sha256(path))
    path.write_bytes(data)
    if ours:
        now = hashlib.sha256(data).hexdigest()
        write_record(pcb_path, {**record, "files": {**files, path.name: now}})


def rewrite_bytes(path: Path | str, data: bytes) -> None:
    """Write a board file outside a build, and keep the record true: the next build then does
    not take the new bytes for an edit by hand. Only when the file was as the record has it. One
    that somebody edited stays an edit, since their work is in the new bytes too.

    Only for a tool whose work a build and the same tool make again (the list of sheets in the
    ``.kicad_pro``, the net names of the sheets). Never for one that adds work of its own, such
    as a router: that board must be backed up."""
    path = Path(path)
    record, name = read_record(path), path.name
    files = record.get("files") if isinstance(record.get("files"), dict) else {}
    known = {files.get(name), *pending_hashes(record, name)}
    ours = bool(record) and (not path.is_file() or sha256(path) in known)
    path.write_bytes(data)
    if not ours:
        return
    new = hashlib.sha256(data).hexdigest()
    if files:
        write_record(path, {**record, "files": {**files, name: new}})
    else:                                        # only a build that did not finish wrote it
        pending = record.get(FILES)
        write_record(path, {**record, FILES: {
            **(pending if isinstance(pending, dict) else {}), name: [new]}})


def edits_of_stopped_builds(record: dict, pcb_path: Path | str) -> list[dict]:
    """``edits_pending`` with paths again, but for a copy somebody removed since."""
    folder = Path(pcb_path).parent
    out = [{**e, "file": str(folder / e["file"]),
            "backup": e["backup"] and str(folder / e["backup"])}
           for e in record.get(EDITS) or ()]
    return [e for e in out if not e["backup"] or Path(e["backup"]).is_file()]

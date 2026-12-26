"""Zones that share an id, which KiCad 10's zone filler waits on forever (#661).

Measured with kicad-cli 10.0.9: ``pcb drc --refill-zones`` and ``export gerbers
--check-zones`` never return, at almost no processor use, when two zones

* carry the same id,
* overlap on a layer, on different nets, and
* have the same priority.

The filler uses the id to settle which of two such zones is filled first; with equal
ids each waits for the other. Many KiCad 4 and 5 boards write ``(tstamp 0)`` on every
zone, which KiCad 10 keeps as the all-zero UUID, so that is the common case, but any
shared id does it (a zone block copied by hand or by a script). A zone with no id at
all is safe: KiCad gives each its own at load. A DRC or a plot of the stored fill
does not hang.

So kicad-cli is handed a board on which every zone has its own id:

* :func:`renumbered_copy` -- a private copy, for a DRC or a plot that must not
  touch the caller's board. :func:`restore_report_ids` then puts the board's own
  ids back into the report;
* :func:`distinct_ids` -- in place, for a refill that saves the board anyway. The
  original bytes come back when the refill fails.

The new ids are derived from the old id and the zone's place in the file, so a
refill in memory and a later one that saves agree on them. Where two overlapping
zones have equal priority, the id also decides which one gets the shared copper;
the board has to say so with priorities if it matters.
"""
from __future__ import annotations

import json
import re
import shutil
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

_NIL = str(uuid.UUID(int=0))
_STRING = r'"(?:[^"\\]|\\.)*"'
#: A zone's opening, wherever it sits (board or footprint), but not inside a string.
_ZONE_RE = re.compile(rf"{_STRING}|(?P<zone>\(zone(?=[\s()]))", re.DOTALL)
_TOKEN_RE = re.compile(
    rf'\((?:uuid|tstamp)\s+"?(?P<id>[^"\s()]+)"?\s*\)|{_STRING}|(?P<paren>[()])', re.DOTALL)
_SIDECARS = (".kicad_pro", ".kicad_dru")


def _canonical(raw: str) -> str | None:
    """``raw`` as KiCad 10 loads it, or ``None`` when KiCad replaces it with a new id.
    Up to 8 characters is a KiCad 5 time stamp: ``0`` and ``00000000`` are both nil."""
    try:
        return str(uuid.UUID(int=int(raw, 16)) if len(raw) <= 8 else uuid.UUID(raw))
    except ValueError:
        return None


def _zone_id_spans(text: str) -> list[tuple[int, int, str]]:
    """``(start, end, canonical id)`` of the id of every zone that has one."""
    spans = []
    for zone in _ZONE_RE.finditer(text):
        if zone["zone"] is None:
            continue
        depth = 1
        for tok in _TOKEN_RE.finditer(text, zone.end()):
            if tok["id"] is not None:
                if depth == 1:
                    key = _canonical(tok["id"])
                    if key:
                        spans.append((*tok.span("id"), key))
                    break
            elif tok["paren"]:
                depth += 1 if tok["paren"] == "(" else -1
                if depth == 0:
                    break
    return spans


def _shared_spans(text: str) -> list[tuple[int, int, str]]:
    """The spans to renumber. Of the zones sharing a real id the first keeps it (a
    group may name it); the all-zero id names nothing, so every holder gets one."""
    by_id: dict[str, list[tuple[int, int, str]]] = {}
    for span in _zone_id_spans(text):
        by_id.setdefault(span[2], []).append(span)
    return sorted(s for key, spans in by_id.items() if len(spans) > 1
                  for s in spans[0 if key == _NIL else 1:])


def renumber_text(text: str) -> tuple[str, dict[str, str]]:
    """``text`` with an id of its own on every zone that shared one, and
    ``{new id: old id}``. The same text, and ``{}``, when no zone shares an id."""
    parts, last, new_ids = [], 0, {}
    for n, (start, end, key) in enumerate(_shared_spans(text)):
        salt = 0
        while (fresh := str(uuid.uuid5(uuid.NAMESPACE_OID, f"zone:{key}:{n}:{salt}"))) in text:
            salt += 1
        new_ids[fresh] = key
        # A bare ``(tstamp 0)`` stays bare: KiCad reads a UUID either way.
        parts += [text[last:start], fresh]
        last = end
    return "".join([*parts, text[last:]]), new_ids


def _read(pcb: Path | str) -> str:
    # Bytes, not text mode: line ends and any odd byte come back as they were.
    return Path(pcb).read_bytes().decode("utf-8", errors="surrogateescape")


def _write(pcb: Path | str, text: str) -> None:
    Path(pcb).write_bytes(text.encode("utf-8", errors="surrogateescape"))


def shared_zone_ids(pcb: Path | str) -> int:
    """How many zones of ``pcb`` need an id of their own; 0 for an unreadable file."""
    try:
        return len(_shared_spans(_read(pcb)))
    except OSError:
        return 0


def renumber(pcb: Path | str) -> dict[str, str]:
    """:func:`renumber_text` on the file, in place. Not written when nothing is shared."""
    text, new_ids = renumber_text(_read(pcb))
    if new_ids:
        _write(pcb, text)
    return new_ids


def renumbered_copy(pcb: Path | str, dest_dir: Path | str) -> tuple[Path, dict[str, str]]:
    """``pcb`` renumbered, under its own name in ``dest_dir``, with the files beside it
    that a DRC reads: its rules, and the project's footprint library table with
    ``${KIPRJMOD}`` still meaning the board's own directory."""
    pcb, out = Path(pcb), Path(dest_dir) / Path(pcb).name
    text, new_ids = renumber_text(_read(pcb))
    _write(out, text)
    for ext in _SIDECARS:
        if pcb.with_suffix(ext).is_file():
            shutil.copyfile(pcb.with_suffix(ext), out.with_suffix(ext))
    table = pcb.parent / "fp-lib-table"
    if table.is_file():
        _write(out.parent / table.name,
               _read(table).replace("${KIPRJMOD}", pcb.resolve().parent.as_posix()))
    return out, new_ids


@contextmanager
def distinct_ids(pcb: Path | str) -> Iterator[dict[str, Any]]:
    """Give ``pcb``'s zones distinct ids in place for a refill that saves the board.

    Yields ``{"new_ids": …, "keep": False}``; the original bytes are put back on the
    way out unless the caller sets ``keep``, so a failed refill changes nothing."""
    pcb = Path(pcb)
    original = pcb.read_bytes() if shared_zone_ids(pcb) else None
    state: dict[str, Any] = {"new_ids": renumber(pcb) if original is not None else {},
                             "keep": False}
    try:
        yield state
    finally:
        if original is not None and not state["keep"]:
            pcb.write_bytes(original)


def restore_report_ids(report: Any, new_ids: dict[str, str]) -> Any:
    """``report`` naming the board's own zone ids again instead of the copy's."""
    text = json.dumps(report)
    for new, old in new_ids.items():
        text = text.replace(new, old)
    return json.loads(text)


def record(new_ids: dict[str, str], *, board_changed: bool) -> dict | None:
    """What a result says about the repair; ``None`` when there was none."""
    if not new_ids:
        return None
    return {"renumbered": len(new_ids), "shared_ids": sorted(set(new_ids.values())),
            "board_changed": board_changed}


def changed_warning(board: str, count: int) -> str:
    """The sentence for a board that was WRITTEN with new zone ids."""
    return (f"{board}: {count} zone(s) shared an id with another zone (usual on boards "
            "from KiCad 4 and 5) and were each given their own, because KiCad 10 can wait "
            "forever refilling zones that share one. Where two overlapping zones have the "
            "same priority the id decides which gets the copper: set priorities if it matters")


def note_output(result: Any, pcb_in: Path | str, pcb_out: Path | str) -> None:
    """Say on a tool's ``result`` that ``pcb_out`` was written with zone ids that differ
    from ``pcb_in``'s: ``zone_ids`` and one entry in ``warnings``."""
    count = shared_zone_ids(pcb_in)
    if not count or shared_zone_ids(pcb_out):
        return
    result["zone_ids"] = {"renumbered": count, "board_changed": True}
    warning = changed_warning(Path(pcb_out).name, count)
    if warning not in (result.get("warnings") or []):
        result.setdefault("warnings", []).append(warning)


__all__ = ["changed_warning", "distinct_ids", "note_output", "record", "renumber",
           "renumber_text", "renumbered_copy", "restore_report_ids", "shared_zone_ids"]

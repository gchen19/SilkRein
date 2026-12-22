"""What an emit-block scan could not read (``result["scans_unchecked"]``).

Each scan in :mod:`.emit_scans` reads every ``*.kicad_sch`` in ``out_dir``. A sheet it
could not parse, score or find used to be skipped without a word, so the scan returned the
result of a clean sheet. "Could not look" is not "nothing found": each scan now notes
the sheet, and

* the note reaches the build result as ``scans_unchecked`` — ``[{scan, sheet, built,
  error}]``, ``scan`` being the result key the scan fills, ``built`` whether this build
  wrote the sheet — with one warning per sheet;
* under the scan's ``strict_*`` gate the build is refused: a gate that did not look has
  not passed.

Only a sheet THIS build wrote refuses. ``out_dir`` may hold a sheet from elsewhere (a
drawing saved by another tool, half a file from an interrupted copy) that is in no
project this build delivers; it is reported and never refused.
"""
from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path


class _Scope:
    """The sheets one build wrote, and what its scans could not read."""

    def __init__(self, built: Iterable) -> None:
        self.built = {Path(p).resolve() for p in built}
        self.rows: list[dict] = []


_SCOPE: ContextVar[_Scope | None] = ContextVar("emit_scan_scope", default=None)


@contextmanager
def noting_unread(built: Iterable) -> Iterator[list[dict]]:
    """Collect what the scans run inside the block could not read. ``built`` is the
    sheets this build wrote. Yields the ``scans_unchecked`` list."""
    scope = _Scope(built)
    token = _SCOPE.set(scope)
    try:
        yield scope.rows
    finally:
        _SCOPE.reset(token)


def _said(error) -> str:
    if not isinstance(error, BaseException):
        return str(error)
    return f"{type(error).__name__}: {error or 'no message'}"


class UnreadSheets:
    """One scan's reading list. ``scan`` is the result key it fills. Outside a
    :func:`noting_unread` block every sheet counts as built, so a scan called on its own
    refuses under its gate too."""

    def __init__(self, scan: str) -> None:
        self.scan = scan
        self.rows: list[dict] = []

    def sheets(self, out: Path) -> Iterator[Path]:
        """The ``*.kicad_sch`` files in ``out``, less (and noting) any that is not one,
        and any this build wrote that is no longer there."""
        found = sorted(out.glob("*.kicad_sch"))
        scope = _SCOPE.get()
        for gone in sorted((scope.built if scope else set()) - {p.resolve() for p in found}):
            self.note(gone, "this build wrote the sheet, and it is not in the output directory")
        for path in found:
            try:
                with path.open(encoding="utf-8") as fh:
                    head = fh.read(256)
            except (OSError, UnicodeDecodeError) as exc:
                self.note(path, exc)
                continue
            if head.lstrip().startswith("(kicad_sch"):
                yield path
            else:
                self.note(path, "not a KiCad schematic: the file does not start with "
                                "(kicad_sch")

    def note(self, path: Path, error) -> None:
        """Record that this scan could not read ``path``."""
        scope = _SCOPE.get()
        row = {"scan": self.scan, "sheet": path.name,
               "built": scope is None or path.resolve() in scope.built,
               "error": _said(error)}
        if row in self.rows:
            return
        self.rows.append(row)
        if scope is not None:
            scope.rows.append(row)

    def refuse(self, strict: bool, gate: str) -> None:
        """Raise when ``gate`` is on and a sheet this build wrote went unread."""
        rows = [r for r in self.rows if r["built"]]
        if not (strict and rows):
            return
        from silkroute.authoring.authoring.emit_scans import EmitBlockRefusal
        items = [{"sheet": r["sheet"], "location": None,
                  "description": f"not checked: {r['error']}"} for r in rows]
        msg = (f"build_project: the {self.scan} scan could not read {len(rows)} emitted "
               f"sheet(s), so {gate} did not look at them. Refusing ({gate}=True; pass "
               f"False to ship them unchecked). First: {rows[0]['sheet']} "
               f"({rows[0]['error']})")
        raise EmitBlockRefusal(msg, gate=gate, stage=self.scan, items=items)


def unread_warnings(rows: list[dict]) -> list[str]:
    """One warning per sheet some scan could not read."""
    by_sheet: dict[tuple, list[dict]] = {}
    for r in rows:
        by_sheet.setdefault((r["sheet"], r["built"]), []).append(r)
    return [
        f"NOT CHECKED: {sheet}{'' if built else ' (not written by this build)'} could not be "
        f"read by {len({r['scan'] for r in hits})} scan(s) "
        f"({', '.join(dict.fromkeys(r['scan'] for r in hits))}): {hits[0]['error']}. Their "
        "empty results say nothing about this sheet."
        for (sheet, built), hits in by_sheet.items()]

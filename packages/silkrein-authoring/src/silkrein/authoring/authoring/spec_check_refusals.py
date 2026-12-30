"""The spec-check rules that forecast a refusal of the schematic stage (#403).

The build refuses some authored input with a ``SchematicBuildError``. The refusals that
need no emitted sheet are found here by the functions the build raises them from, once per
planned sheet, so a finding has the same ``code``:

* ``schematic.pose_invalid`` / ``pose_conflict`` / ``pose_off_sheet``: the pins
  (``sch_at_mm`` / ``sch_rotation_deg``), by ``sch.sch_pins``.
* ``schematic.motif_not_applicable``: a cluster's declared ``motif``, by
  ``sch_gd.declared_motif_steer``.

A pin with no ``sch_rotation_deg`` leaves the rotation to the engine, which may turn the
symbol. Such a pin is judged at the rotation it has now: refused there and at every other
rotation it is an error, refused there but not at every other one it is
``schematic.pose_doubtful``, a warning. One that is fine as it is but would be refused if the
engine turned it is not reported, and a mirrored symbol is not tried. Where the sheets
cannot be planned at all, nothing here is reported: which symbols share a sheet is not known.

``net_split``, ``net_merged`` and ``pose_unroutable`` are facts of the emitted sheet and are
not forecast.
"""
from __future__ import annotations

import itertools
import warnings
from collections.abc import Iterator
from dataclasses import replace

from silkrein.core.sch_build_error import SchematicBuildError

ROOT = "<root>"
_TURNS = (0.0, 90.0, 180.0, 270.0)


def refusal_row(exc: SchematicBuildError, *, sheet: str | None = None) -> dict:
    """``exc`` as a finding row of ``check_spec``."""
    return {"rule": f"schematic.{exc.code}", "code": exc.code, "sheet": sheet or exc.sheet,
            "refs": [str(r).split("#", 1)[0] for r in exc.parts], "nets": list(exc.nets),
            "message": f"{exc}. The build refuses this: {exc.hint}.",
            "detail": exc.detail, "hint": exc.hint}


def refusal_rows(spec: dict, part_sheet: dict | None) -> list[dict]:
    """The rows of every rule here. ``part_sheet`` is the planned ``{ref: sheet}`` of a
    multi-sheet build, ``None`` for a flat one."""
    from silkrein.authoring.authoring.sheet_layout import pinned
    from silkrein.core.authoring.sch.pose import schematic_view
    from silkrein.schematic.authoring.sch_gd.declared_motif_steer import declares_motif

    if not pinned(spec) and not declares_motif(spec):
        return []
    rows: list[dict] = []
    for sheet, page in _pages(spec, part_sheet):
        view = schematic_view(page)                 # as the build's bridge reads it
        for check, wanted in ((_pin_rows, pinned(page)), (_motif_rows, declares_motif(page))):
            if not wanted:
                continue
            try:
                with warnings.catch_warnings():     # check_spec's own parse has said them
                    warnings.simplefilter("ignore")
                    rows.extend(check(view, sheet))
            except Exception as exc:
                rows.append(_not_checked(sheet, exc))
    return rows


def _pages(spec: dict, part_sheet: dict | None) -> list[tuple[str, dict]]:
    if not part_sheet:
        return [(ROOT, spec)]
    from silkrein.schematic.authoring.sch.hierarchy import _subset_spec_dict_for_sheet
    return [(s, _subset_spec_dict_for_sheet(spec, s, part_sheet))
            for s in sorted({s for s in part_sheet.values() if s is not None})]


def _not_checked(sheet: str, exc: Exception) -> dict:
    return {"rule": "poses.symbol_unresolved", "sheet": sheet,
            "message": f"the sch_at_mm pins or declared motifs of sheet {sheet!r} are not "
                       f"checked: the sheet could not be prepared ({type(exc).__name__}: {exc})."}


# --- pins ---------------------------------------------------------------------

def _pin_rows(spec: dict, sheet: str) -> Iterator[dict]:
    from silkrein.authoring.authoring.spec_check_motifs import _prepare
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec
    from silkrein.schematic.authoring.sch import sch_pins

    pins = sch_pins.pins_of(parse_spec(spec, strict=False, allow_pad_conflicts=True))
    try:
        sch_pins.check_grid(pins)
    except SchematicBuildError as exc:
        yield refusal_row(exc, sheet=sheet)
    _circuit, catalog, parts, _draw, _opts = _prepare(spec)
    for exc in sch_pins.refusals(pins, parts, catalog):
        # Off the sheet is one refusal for all its parts, an overlap one per pair.
        groups = [exc.parts] if exc.code == "pose_conflict" else [(r,) for r in exc.parts]
        for group in groups:
            yield _judged(exc.code, {r: pins[r] for r in group}, parts, catalog, sheet)


def _judged(code: str, pins: dict, parts: dict, catalog, sheet: str) -> dict:
    """The row for ``pins``, which are refused at the rotations the spec has now: the refusal
    itself, or a doubt when the engine could turn a symbol out of it."""
    from silkrein.schematic.authoring.sch import sch_pins

    turns = [_TURNS if pin.rot is None else (pin.rot,) for pin in pins.values()]
    found = (next(sch_pins.refusals(
                {name: replace(pin, rot=rot)
                 for (name, pin), rot in zip(pins.items(), rots, strict=True)},
                parts, catalog), None)
             for rots in itertools.product(*turns))
    exc = next(e for e in sch_pins.refusals(pins, parts, catalog) if e.code == code)
    row = refusal_row(exc, sheet=sheet)
    if all(f is not None for f in found):
        return row
    free = ", ".join(name for name, pin in pins.items() if pin.rot is None)
    return {**row, "rule": "schematic.pose_doubtful",
            "message": f"{exc} unless the engine turns {free}, which has no sch_rotation_deg. "
                       f"The build refuses it if not: {exc.hint}, or give sch_rotation_deg."}


# --- declared motifs ----------------------------------------------------------

def _motif_rows(spec: dict, sheet: str) -> list[dict]:
    from silkrein.schematic.authoring.sch_gd.declared_motif_steer import declared_preconditions
    return [refusal_row(SchematicBuildError(
                f["code"], f["message"], parts=f["parts"], nets=f["nets"],
                detail=f["detail"], hint=f["hint"]), sheet=sheet)
            for f in declared_preconditions(spec)]

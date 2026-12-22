"""``place_captions`` — the last step of ``build_project`` on the sheets it drew.

After the layout and the package-pin renumber, and before the board tail and the scans
read the sheets, :mod:`silkroute.schematic.authoring.sch.caption_place` moves the visible
Reference / Value texts of each sheet's parts to a tidy free place. Nothing else on a sheet
changes, so the netlist, the lock (part positions) and ``drawn_edits`` (labels, glyphs and
wires) read the same as without it.

Three sheets are not measured: one the caller reused from disk (``reuse_schematic=True``) is
the user's file and is left alone; one kept from the last build (``schematic_reuse.how:
"kept"``) already carries its captions, and the recorded report is returned; one there is no
time for under ``build_budget_seconds`` ships as it was laid out.

The scores in the result (``lever_selection``) were taken while the sheet was searched, before
this step; the scans (``lethal_*``, ``wire_across_flags``) read the sheet that ships.
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from silkroute.schematic.authoring.sch import sheet_reuse
from silkroute.schematic.authoring.sch.caption_place import place_captions, total

__all__ = ["settle_captions", "with_captions"]


def _settle_sheet(path: Path, time_left: Callable[[], float | None]) -> dict:
    kept = sheet_reuse.placed_captions(path)
    if kept is not None:
        return {**kept, "seconds": 0.0, "kept": True}
    before = sheet_reuse.sheet_sha(path)
    report = place_captions([path], time_left=time_left)
    if report["applied"]:
        sheet_reuse.record_captions(path, before, report)
    return report


def settle_captions(opts, sheet_paths, time_left: Callable[[], float | None], *,
                    reused: bool = False) -> dict | None:
    """Place the captions of the sheets just emitted; the ``captions`` report, or ``None``
    when ``place_captions`` is off. Several sheets are a hierarchy, reported per sheet."""
    if not opts.place_captions:
        return None
    if reused:
        return {"applied": False, "moved": 0, "seconds": 0.0,
                "reason": "the schematic was reused from disk and is not rewritten"}
    sheets = {Path(p).name: _settle_sheet(Path(p), time_left) for p in sheet_paths}
    return next(iter(sheets.values())) if len(sheets) == 1 else total(sheets)


def with_captions(report: dict | None, result: dict) -> dict:
    """``result`` with the ``captions`` report (absent when the pass was not asked for)."""
    if report is not None:
        result["captions"] = report
    return result

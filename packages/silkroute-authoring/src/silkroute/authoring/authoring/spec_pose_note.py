"""Say what a changed ``at_mm`` / ``rotation_deg`` did to a rebuild (SR-3276).

``at_mm`` and ``rotation_deg`` pose the symbol on the schematic sheet. A rebuild
whose spec changes one lays the sheet out again (``lock_yielded_to_spec``,
SR-3278). Agents changed ``rotation_deg`` to turn a footprint and got a different
drawing of the same circuit; the result named the parts and did not say that
``pcb_at_mm`` / ``pcb_rotation_deg`` are the board's fields.

This module only reports: it reads the schematic stage's report and the parsed
parts, and writes the result's ``lock_yielded_to_spec`` and one warning.
"""
from __future__ import annotations

from collections.abc import Iterable

_KEYS = ("changed", "released", "hand_edits_kept", "hand_edits_overridden")
_SHOWN = 12


def merged_lock_yield(sub_sheets: Iterable[dict]) -> dict | None:
    """One ``lock_yielded_to_spec`` for a multi-sheet build, in the single-sheet shape.

    Each sub-sheet keeps its own lock and decides for itself; the result lists
    every ref once, sorted. ``None`` when no sheet yielded.
    ``hand_edits_overridden`` is present only when a sheet reported it."""
    reports = [s["lock_yielded_to_spec"] for s in sub_sheets if s.get("lock_yielded_to_spec")]
    if not reports:
        return None
    merged = {k: sorted({ref for r in reports for ref in r.get(k, ())}) for k in _KEYS}
    if not merged["hand_edits_overridden"]:
        del merged["hand_edits_overridden"]
    return merged


def board_follows(changed: Iterable[str], parts: Iterable) -> list[str]:
    """The ``changed`` refs whose board pose still comes from the schematic fields:
    parts with no ``pcb_at_mm`` or no ``pcb_rotation_deg``. In ``changed`` order.
    #404: a ``sch_at_mm`` / ``sch_rotation_deg`` key poses the symbol alone, so the
    board does not follow the schematic on that axis."""
    lacking = {str(p.ref) for p in parts
               if (p.pcb_at_mm is None and getattr(p, "sch_at_mm", None) is None)
               or (p.pcb_rotation_deg is None
                   and not getattr(p, "sch_rotation_keyed", False))}
    return [ref for ref in changed if ref in lacking]


def pose_change_warning(refs: list[str]) -> str:
    """The one warning for ``refs`` (non-empty)."""
    shown = ", ".join(refs[:_SHOWN]) + (
        f" and {len(refs) - _SHOWN} more" if len(refs) > _SHOWN else "")
    return (
        f"at_mm / rotation_deg changed since the last build here on: {shown}. "
        "These fields pose the symbol on the schematic sheet, so the schematic was "
        "laid out again. To move or turn only the footprint, put at_mm / rotation_deg "
        "back and set pcb_at_mm / pcb_rotation_deg, for example "
        '{"ref": "' + refs[0] + '", ..., "pcb_rotation_deg": 90}. '
        "They place the footprint on the board and never change the schematic.")


def note_spec_pose_change(result: dict, report: dict | None, parts: Iterable) -> None:
    """Put ``report`` on ``result["lock_yielded_to_spec"]`` and warn when a changed
    part has no board pose of its own. Nothing is added when ``report`` is empty."""
    if not report:
        return
    result["lock_yielded_to_spec"] = report
    refs = board_follows(report.get("changed", ()), parts)
    if refs:
        result["warnings"].append(pose_change_warning(refs))


def note_lock_nudged(result: dict, nudged) -> None:
    """SR-3663: put the parts a lock rebuild stepped off a hand-moved part's pin on
    ``result["lock_nudged"]``, with one warning. Nothing is added when none was."""
    if not nudged:
        return
    result["lock_nudged"] = sorted(nudged)
    result["warnings"].append(
        "lock: " + ", ".join(sorted(nudged)) + " moved on the schematic — a hand-moved "
        "part's pin landed on its pin of another net, and two pins on one point are "
        "one net, so it was stepped to the nearest clear spot instead of shorting them "
        "(lock_nudged). Move either part if you want a different spot.")

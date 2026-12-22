"""Say when the board placer did not keep a board pose the spec gave (SR-3276).

Since SR-3279 the placer holds a part's ``pcb_at_mm`` / ``pcb_rotation_deg``
(``explicit_pose_hold``), so on most boards this module says nothing. It still
speaks when a pose was not kept: a layout recipe or ``.constraints.json`` entry
for the same part put it elsewhere, or two parts were given one point and the
placer spread them. Whatever the cause, a pose the spec gave is never dropped
silently.

This module only reports. It reads the parts as they entered the placer and the
placement that came back; it changes neither, so no emitted file moves.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping

POS_TOL_MM = 1e-3
ROT_TOL_DEG = 1e-2


def _rot_differs(a: float, b: float) -> bool:
    d = abs(float(a) - float(b)) % 360.0
    return min(d, 360.0 - d) > ROT_TOL_DEG


def overridden_parts(parts: Iterable, positions: Mapping, rotations: Mapping) -> list:
    """Parts whose explicit ``pcb_at_mm`` / ``pcb_rotation_deg`` the placer did not keep.

    ``parts`` are the parts as given to the placer; ``positions`` / ``rotations``
    are its answer, before any page centring. A part the placer held (a
    constraint, or a part the stacked-default guard anchored) comes back at the
    pose it asked for and is not named. A field the spec did not set is not
    compared."""
    out: list = []
    for p in parts:
        if p.ref not in positions:
            continue
        at, rot = p.pcb_at_mm, p.pcb_rotation_deg
        moved = at is not None and (
            abs(positions[p.ref][0] - at[0]) > POS_TOL_MM
            or abs(positions[p.ref][1] - at[1]) > POS_TOL_MM)
        turned = rot is not None and _rot_differs(
            rotations.get(p.ref, p.rotation_deg), rot)
        if moved or turned:
            out.append(p)
    return out


def override_warning(parts: list) -> str:
    """The one warning for ``parts`` (non-empty): who was not kept, and why that happens."""
    refs = [p.ref for p in parts]
    shown = ", ".join(refs[:12]) + (f" and {len(refs) - 12} more" if len(refs) > 12 else "")
    return (
        f"The board placer did not keep the pcb_at_mm / pcb_rotation_deg the spec gave "
        f"on: {shown}. The placer holds those fields unless a layout recipe or "
        "<name>.constraints.json entry for the same part says otherwise, or two parts "
        "are given one pcb_at_mm (those are placed apart). "
        "To place the board by hand, pass place_board=False and give every part "
        "pcb_at_mm, plus pcb_rotation_deg to turn it.")


def note_overridden_poses(parts: Iterable, placement, report: dict,
                          warnings_out: list) -> None:
    """Record overridden refs on ``report["pcb_pose_overridden"]`` and warn.

    Nothing is added when the placer kept every pose it was given."""
    hit = overridden_parts(parts, placement.positions, placement.rotations)
    if hit:
        report["pcb_pose_overridden"] = [p.ref for p in hit]
        warnings_out.append(override_warning(hit))

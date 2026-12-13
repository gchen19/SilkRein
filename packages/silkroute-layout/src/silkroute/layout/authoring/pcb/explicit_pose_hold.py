"""SR-3279 — a board pose the spec gives is kept when the board placer runs.

``pcb_at_mm`` / ``pcb_rotation_deg`` are the spec's way to place a footprint on
the board. With ``place_board=True`` the placer used to ignore both: it seeds
rotations from ``rotation_deg`` (the schematic pose) and
``BoardPlacement.apply_to`` overwrites every placed part's board pose, so a
caller who wrote ``U1: pcb_at_mm [130, 80], pcb_rotation_deg 90`` got the same
board as without them, and no word about it.

Decision: such a part is **held**, not seeded. A coordinate the caller typed is
a statement of where the part goes; a seed the placer may move away from would
be the same silent override with extra steps. It is the rule the stacked-guard
path (SR-1794) already applies to the positioned parts of a mixed spec.

* ``pcb_at_mm`` given — a hard anchor at that point, turned to
  ``pcb_rotation_deg`` (or ``rotation_deg`` when that is absent, which is the
  pose the board would have had with the placer off). The rest of the board is
  placed around it, and the board is not recentred on the page (an absolute
  lock pins the frame).
* only ``pcb_rotation_deg`` given — the placer chooses the point but starts the
  part at that rotation (a rotation-only constraint).

A recipe or sidecar anchor for the same ref is more specific and wins. Two
parts given one ``pcb_at_mm`` are not pinned on top of each other: like the
stacked guard's stacked refs, they keep their rotation and are placed. After
placement the poses are compared with what was asked and the misses recorded
as ``not_kept``; the one warning for a pose the placer did not keep is
``pose_override``'s, so this layer never claims a hold it did not deliver.
"""
from __future__ import annotations

from pathlib import Path

from silkroute.core.constraints import Constraint, Constraints

from .emit_geom import _effective_pose
from .stacked_guard import find_stacks

_POS_TOL_MM = 1e-3
_ROT_TOL_DEG = 1e-3


def _same_rot(a: float, b: float) -> bool:
    return abs(((float(a) - float(b)) + 180.0) % 360.0 - 180.0) <= _ROT_TOL_DEG


def hold_explicit_poses(circuit, *, place_board, extra_constraints, out_path,
                        skip_position_refs=()) -> tuple:
    """Turn each part's explicit board pose into a placer constraint.

    Returns ``(extra_constraints, info)``. With the placer off, or no part
    carrying ``pcb_at_mm`` / ``pcb_rotation_deg``, the inputs come back
    untouched and ``info`` is ``None`` — the build is byte-identical.

    ``skip_position_refs`` are parts whose ``pcb_at_mm`` is not to be held
    (the stacked guard's stacked refs: two parts given one point are placed,
    not pinned on top of each other); their ``pcb_rotation_deg`` still is. Parts
    whose ``pcb_at_mm`` coincide are treated the same way.
    """
    if not place_board:
        return extra_constraints, None
    existing = dict(extra_constraints.fixed) if extra_constraints is not None else {}
    skip = set(skip_position_refs)
    for group in find_stacks([p for p in circuit.parts if p.pcb_at_mm is not None]):
        skip.update(group)
    added: dict[str, Constraint] = {}
    held_pose: list[str] = []
    held_rotation: list[str] = []
    for p in circuit.parts:
        if p.ref in added or p.ref in existing:
            continue
        has_at = p.pcb_at_mm is not None and p.ref not in skip
        if not has_at and p.pcb_rotation_deg is None:
            continue
        if has_at:
            x, y, rot = _effective_pose(p)
            added[p.ref] = Constraint(
                ref=p.ref, x_mm=x, y_mm=y, rotation_deg=rot,
                reason="pcb_at_mm given by the spec; held while the "
                       "rest of the board is placed")
            held_pose.append(p.ref)
        else:
            added[p.ref] = Constraint(
                ref=p.ref, rotation_deg=float(p.pcb_rotation_deg),
                reason="pcb_rotation_deg given by the spec")
            held_rotation.append(p.ref)
    if not added:
        return extra_constraints, None
    merged = dict(added)
    merged.update(existing)  # recipe / stacked-guard anchors win for the same ref
    extra_constraints = Constraints(
        version=extra_constraints.version if extra_constraints is not None else 1,
        path=(extra_constraints.path if extra_constraints is not None
              else Path(str(out_path))),
        fixed=merged)
    info = {"held_refs": held_pose, "rotation_held_refs": held_rotation,
            "requested": {ref: {"x_mm": c.x_mm, "y_mm": c.y_mm,
                                "rotation_deg": c.rotation_deg}
                          for ref, c in added.items()}}
    return extra_constraints, info


def check_held_poses(info: dict, placed_circuit) -> dict:
    """Compare the placed poses with what was held; record any part not kept.

    Adds ``not_kept`` to ``info`` (and returns it). An anchor the sidecar file
    overrode is not a miss of ours — the placer did what the sidecar said — but
    it is still a pose the spec asked for and did not get, so it is recorded.
    The warning for it is ``pose_override``'s (``pcb_pose_overridden``), which
    also covers the stacked refs this layer does not pin.
    """
    by_ref = {}
    for p in placed_circuit.parts:
        by_ref.setdefault(p.ref, p)
    missed: list[str] = []
    for ref, want in info["requested"].items():
        p = by_ref.get(ref)
        if p is None:
            continue
        x, y, rot = _effective_pose(p)
        ok = want["rotation_deg"] is None or _same_rot(rot, want["rotation_deg"])
        if want["x_mm"] is not None:
            ok = ok and abs(x - want["x_mm"]) <= _POS_TOL_MM \
                and abs(y - want["y_mm"]) <= _POS_TOL_MM
        if not ok:
            missed.append(ref)
    info["not_kept"] = missed
    return info

"""Schematic-only pose keys ``sch_at_mm`` / ``sch_rotation_deg`` (#404).

A part's ``at_mm`` / ``rotation_deg`` do two jobs: they pose the symbol on the
sheet, and they are the board position wherever ``pcb_at_mm`` /
``pcb_rotation_deg`` are absent. ``sch_at_mm`` / ``sch_rotation_deg`` do only
the first. This module is the one place that says what that means:

* :func:`parse_sch_pose` reads and checks the two keys off a spec part dict.
  A value that cannot be used is a :class:`SchematicBuildError` with code
  ``pose_invalid``.
* :func:`schematic_pose` is the schematic side's accessor: the ``sch_*`` value
  when the spec gave one, the legacy key otherwise.
* :func:`schematic_view` is the spec dict as the schematic stage reads it:
  every part's ``at_mm`` / ``rotation_deg`` replaced by its ``sch_*`` value.
  The schematic bridge, the reuse key and the lock's recorded inputs all read
  this view, so a ``sch_*`` key poses the symbol exactly as the legacy key
  would, and the board (which reads the spec as written, ``pcb_*`` first,
  then ``at_mm``) never sees it.

The ``sch_*`` keys stay in the view, so a later stage can tell an authored
schematic pose from a legacy one. A spec with no ``sch_*`` key comes back as
the same object, which keeps every existing build byte-identical.
"""
from __future__ import annotations

import math
from typing import Any

from silkroute.core.sch_build_error import SchematicBuildError

__all__ = ["SCH_POSE_KEYS", "parse_sch_pose", "schematic_pose", "schematic_view"]

#: the spec part keys only the schematic stage reads.
SCH_POSE_KEYS = ("sch_at_mm", "sch_rotation_deg")


def _invalid(ref: str, key: str, value: Any, why: str) -> SchematicBuildError:
    return SchematicBuildError(
        "pose_invalid",
        f"part {ref!r}: {key} {value!r} {why}",
        parts=[ref], detail={"key": key, "value": value},
        hint=(f"give {key} as " + ("[x_mm, y_mm], two finite numbers"
                                   if key == "sch_at_mm" else "0, 90, 180 or 270")))


def _number(v: Any) -> bool:
    return (isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(float(v)))


def parse_sch_pose(p: dict, ref: str) -> tuple[tuple[float, float] | None, float | None]:
    """``(sch_at_mm, sch_rotation_deg)`` off spec part ``p``; ``None`` for a key the
    part does not carry (or carries as ``null``). Raises ``pose_invalid`` for a
    position that is not two finite numbers or a rotation that is not a multiple
    of 90 degrees (a symbol on a KiCad sheet turns in quarter turns only)."""
    at = p.get("sch_at_mm")
    rot = p.get("sch_rotation_deg")
    sch_at = None
    if at is not None:
        if (not isinstance(at, (list, tuple)) or len(at) != 2
                or not all(_number(v) for v in at)):
            raise _invalid(ref, "sch_at_mm", at, "is not a pair of finite numbers")
        sch_at = (float(at[0]), float(at[1]))
    sch_rot = None
    if rot is not None:
        if not _number(rot) or float(rot) % 90.0 != 0.0:
            raise _invalid(ref, "sch_rotation_deg", rot,
                           "is not a multiple of 90 degrees")
        sch_rot = float(rot)
    return sch_at, sch_rot


def schematic_pose(part) -> tuple[tuple[float, float], float]:
    """``(at_mm, rotation_deg)`` the symbol of ``part`` (a ``PartSpec``) is posed
    from: ``sch_at_mm`` / the spec's ``sch_rotation_deg`` when given, else the
    legacy ``at_mm`` / ``rotation_deg``. The board never calls this."""
    at = part.sch_at_mm if getattr(part, "sch_at_mm", None) is not None else part.at_mm
    rot = (part.sch_rotation_deg if getattr(part, "sch_rotation_keyed", False)
           else part.rotation_deg)
    return (float(at[0]), float(at[1])), float(rot)


def _view_part(p: Any) -> Any:
    if not isinstance(p, dict):
        return p
    at, rot = p.get("sch_at_mm"), p.get("sch_rotation_deg")
    if (at is None or p.get("at_mm") == at) and (rot is None or p.get("rotation_deg") == rot):
        return p
    q = dict(p)
    if at is not None:
        q["at_mm"] = at
    if rot is not None:
        q["rotation_deg"] = rot
    return q


def schematic_view(spec: Any) -> Any:
    """The spec dict as the schematic stage reads it (module docstring). Returns
    ``spec`` itself when no part needs a change, so it is idempotent and free on
    a spec with no ``sch_*`` key; anything but a dict passes through."""
    if not isinstance(spec, dict):
        return spec
    parts = spec.get("parts")
    if not isinstance(parts, list):
        return spec
    viewed = [_view_part(p) for p in parts]
    if all(a is b for a, b in zip(viewed, parts, strict=True)):
        return spec
    return {**spec, "parts": viewed}

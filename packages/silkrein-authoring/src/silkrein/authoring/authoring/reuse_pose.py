"""``reuse_schematic`` and a changed schematic pose (SR-3311).

``at_mm`` and ``rotation_deg`` pose the symbol on the sheet (SR-3276), and the
netlist fingerprint ``reuse_schematic`` compares (SR-1231) does not cover them: a
rebuild that only turned a part kept the old drawing and said the hash matched.
A pose change is a redraw, and the result says so (the user's decision on SR-3311).

So the lock carries, beside ``netlist_hash``, the pose every part's spec asked
for when the sheet on disk was written (``spec_poses`` — the SR-3278 key,
``lockfile.spec_pose_keys``). When the hash matches, :func:`verdict` compares
them and names the parts that differ in ``schematic_reused["changed"]``; the
build then falls through to the normal emit, whose own ``lock_yielded_to_spec``
and warning (SR-3278, SR-3276) say what the redraw did with the lock.

The poses are read off the dict spec parsed the way the schematic bridge parses
it, so the key is the pose the drawing is a function of. ``pcb_at_mm`` /
``pcb_rotation_deg`` are not part of it: they place the footprint.

A lock stamped before SR-3311 has no ``spec_poses``. Nothing says which poses its
sheet was drawn from, so it is redrawn ONCE (the reason says so); that build
stamps the lock and the next one reuses.

The rule layout (#366) draws only sheets without ``sch_at_mm`` / ``sch_rotation_deg`` and
does not read the legacy poses, so on a sheet it drew, and would draw again, a changed pose
changes the board alone: such a sheet is kept (``seeded=False``).
"""
from __future__ import annotations

from pathlib import Path

from silkrein.schematic.authoring import lockfile

REUSED = "netlist_hash matches the lock"
_SHOWN = 12


def _sheet_parts(spec, circuit):
    """The parts as the schematic bridge sees them (``gd_bridge`` re-parses the
    dict spec); the stage's circuit for a spec that is not a dict."""
    if isinstance(spec, dict):
        from silkrein.core.authoring.sch.pose import schematic_view
        from silkrein.parts.authoring.pcb.spec_parse import parse_spec
        return parse_spec(schematic_view(spec), strict=False).parts   # #404
    return circuit.parts


def verdict(lock_path: Path | str, spec, circuit, *, seeded: bool = True) -> dict:
    """The ``schematic_reused`` block once the netlist hash has matched: reused,
    or not — with ``changed``, the refs whose ``at_mm`` / ``rotation_deg`` differ
    from the ones the sheet on disk was drawn from. ``seeded=False``: the poses of this spec
    did not reach the drawing and would not reach the next one."""
    have = lockfile.read_spec_poses(lock_path)
    if have is None:
        return {"schematic_reused": False,
                "reason": "lock carries no spec_poses (written by an older build), so nothing "
                          "says which at_mm / rotation_deg the schematic was drawn "
                          "from; redrawn once"}
    now = lockfile.spec_pose_keys(_sheet_parts(spec, circuit))
    changed = sorted(ref for ref in set(have) | set(now)
                     if seeded and have.get(ref) != now.get(ref))
    if not changed:
        return {"schematic_reused": True, "reason": REUSED}
    shown = ", ".join(changed[:_SHOWN]) + (
        f" and {len(changed) - _SHOWN} more" if len(changed) > _SHOWN else "")
    return {"schematic_reused": False,
            "reason": "at_mm / rotation_deg changed since the schematic was emitted, "
                      f"on: {shown}. They pose the symbol on the sheet, so the "
                      "schematic was redrawn (pcb_at_mm / pcb_rotation_deg move only "
                      "the footprint)",
            "changed": changed}


def stamp(lock_path: Path | str, netlist_hash: str, spec, circuit) -> None:
    """Record what the schematic now on disk was built from: the netlist hash
    (SR-1231, SR-3272) and the spec poses. No-op with no lock."""
    lockfile.stamp_reuse_fingerprint(lock_path, netlist_hash, _sheet_parts(spec, circuit))

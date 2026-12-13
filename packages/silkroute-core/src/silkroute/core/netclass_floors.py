"""No net class below the board's own floors (SR-1895), read by the router too.

Moved here from ``analysis.layout_rules_classes`` / ``layout_rules_output`` in
SR-3089 (epic SR-3084): the router checks a project's classes against its floors
(``route_verdict.netclass_floor_check``) and may not import analysis, and the
rule is a pure read of project-file dicts. ``layout_rules_classes`` re-exports
``NetClassFloors`` and ``clamp_netclass_to_floors``; ``layout_rules_output``
imports :func:`project_netclass_floors` under its old private name.
"""
from __future__ import annotations

from dataclasses import dataclass

__all__ = ["NetClassFloors", "clamp_netclass_to_floors", "project_netclass_floors"]

#
# The templates above are fixed numbers picked for "a generic process", but a
# class is emitted next to a board whose ``.kicad_pro`` declares its OWN fab
# floors as DRC rules. ``DiffPair_USB`` / ``DiffPair`` shipped a 0.45/0.20 mm
# via beside ``min_through_hole_diameter: 0.3``; pcbnew exported it to the DSN
# (``Via[0-1]_450:200_um``), Freerouting laid it on the pair, and every routed
# USB board failed ``drill_out_of_range`` against a rule the same project file
# wrote. The class geometry is therefore clamped to the floors of the board it
# is emitted for — raised, never lowered — and every raise is reported.

_FLOOR_EPS = 1e-9


@dataclass(frozen=True)
class NetClassFloors:
    """The minimums a net class is emitted against, in mm.

    ``via_drill`` is the larger of the fab's via-drill and through-hole floors
    (KiCad checks a via's drill against ``min_through_hole_diameter``).
    ``microvia_*`` are ``None`` for a process with no microvia capability — the
    class's microvia fields are then inert placeholders and are left alone.
    ``source`` names where the floors came from, for the report.
    """
    track_width: float = 0.0
    clearance: float = 0.0
    via_diameter: float = 0.0
    via_drill: float = 0.0
    annular_ring: float = 0.0
    microvia_diameter: float | None = None
    microvia_drill: float | None = None
    source: str = ""


def clamp_netclass_to_floors(
    cls: dict, floors: NetClassFloors, *, keep_track_width: bool = False,
) -> list[dict]:
    """Raise every sub-floor field of one ``classes[]`` dict IN PLACE.

    The rule (SR-1895), for every class, whatever produced it:

    * ``track_width`` / ``diff_pair_width`` >= the track floor;
    * ``clearance`` / ``diff_pair_gap`` / ``diff_pair_via_gap`` >= the
      clearance floor;
    * ``via_drill`` >= the drill floor;
    * ``via_diameter`` >= ``max(via-diameter floor, drill + 2 x annular
      floor)``, with the drill being the already-clamped one — so the ring is
      legal too, not just the two diameters separately;
    * ``microvia_diameter`` / ``microvia_drill`` >= the microvia floors, only
      when the process has them.

    A field already at or above its floor is untouched, so a class under a
    profile that allows its geometry (an HDI process and a 0.45/0.20 via) is
    emitted exactly as designed. Nothing is ever lowered.

    ``keep_track_width`` is for an impedance class: its width is a solved
    electrical requirement that a clamp would silently turn into the wrong Z0,
    so it is reported (``clamped: False``) and left for the stackup to fix.

    Returns one record per sub-floor field:
    ``{netclass, field, requested, floor, clamped_to, clamped, rule, source}``.
    """
    out: list[dict] = []

    def raise_to(key: str, floor: float | None, rule: str,
                 *, keep: bool = False) -> None:
        if floor is None or key not in cls or cls[key] is None:
            return
        have = float(cls[key])
        if have >= floor - _FLOOR_EPS:
            return
        to = round(float(floor), 4)
        out.append({
            "netclass": cls.get("name"), "field": key, "requested": have,
            "floor": to, "clamped_to": have if keep else to,
            "clamped": not keep, "rule": rule, "source": floors.source,
        })
        if not keep:
            cls[key] = to

    raise_to("track_width", floors.track_width, "min track width",
             keep=keep_track_width)
    raise_to("diff_pair_width", floors.track_width, "min track width",
             keep=keep_track_width)
    for key in ("clearance", "diff_pair_gap", "diff_pair_via_gap"):
        raise_to(key, floors.clearance, "min clearance")
    raise_to("via_drill", floors.via_drill, "min via drill / through hole")
    drill = float(cls.get("via_drill") or 0.0)
    ring_dia = drill + 2.0 * floors.annular_ring
    if ring_dia > floors.via_diameter + _FLOOR_EPS:
        raise_to("via_diameter", ring_dia, "min annular ring")
    else:
        raise_to("via_diameter", floors.via_diameter, "min via diameter")
    raise_to("microvia_diameter", floors.microvia_diameter,
             "min microvia diameter")
    raise_to("microvia_drill", floors.microvia_drill, "min microvia drill")
    return out


def project_netclass_floors(doc: dict) -> NetClassFloors:
    """The floors a ``.kicad_pro`` declares for itself (SR-1895):
    ``board.design_settings.rules``, the block KiCad's DRC enforces. A project
    that declares none yields all-zero floors, i.e. no clamp — there is no fab
    to read here, only what the project says about its own board."""
    rules = ((doc.get("board") or {}).get("design_settings") or {}).get("rules") or {}

    def f(key: str) -> float:
        try:
            return float(rules.get(key) or 0.0)
        except (TypeError, ValueError):
            return 0.0

    return NetClassFloors(
        track_width=f("min_track_width"), clearance=f("min_clearance"),
        via_diameter=f("min_via_diameter"),
        via_drill=f("min_through_hole_diameter"),
        annular_ring=f("min_via_annular_width"),
        source="the project's own design rules",
    )

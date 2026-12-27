"""#969 — say so when a controlled-impedance solve gives a track far wider than
the board's default.

The width solve (:mod:`.impedance_width`, :mod:`.diff_pair_impedance`) has a
floor and no ceiling: 50 ohm on the 1.6 mm 2-layer stackup is a 2.8 mm track.
It is a right answer nobody asked for, so the build names it. A message only:
no width, class or rule changes. A target that states ``width_mm`` is silent.

Where the line falls (:func:`far_wider_than_mm`): four times the board's default
track, held between 0.8 and 1.5 mm. On every stackup the fab profiles offer up to
8 layers, 50 ohm is 0.08 to 0.39 mm when there is an inner plane, and a 90 ohm pair
at the default gap is at most 0.62 mm even on two layers. The next widths up are
0.93 mm (50 ohm on a 0.6 mm 2-layer board) and 2.8 mm. The bounds are for boards
whose default is not the usual 0.2 mm: at 0.09 mm a plain multiple would flag an
ordinary 0.39 mm line, and at 1 mm it would miss the 2.8 mm one.

Pad widths are not part of the rule: the solve sees the board and not the parts,
and an ordinary line into a fine-pitch pad is wider than that pad too.
"""
from __future__ import annotations

#: A solved track is far wider than the default past this multiple of it …
WIDE_MULTIPLE = 4.0
#: … but never under the first figure, and always over the second (mm).
WIDE_MIN_MM, WIDE_MAX_MM = 0.8, 1.5


def far_wider_than_mm(default_track_mm: float) -> float:
    """The width above which a solved track is worth a warning on a board with
    this default track (module docstring). Never under the default itself."""
    bounded = min(max(WIDE_MULTIPLE * default_track_mm, WIDE_MIN_MM), WIDE_MAX_MM)
    return max(bounded, default_track_mm)


def _plane_distance(geometry: dict) -> float:
    """Dielectric height to the nearest reference plane, from either geometry
    record (``height_mm`` of a microstrip, ``heights_mm`` of a stripline)."""
    return float(min(geometry.get("heights_mm") or (geometry["height_mm"],)))


def _message(what: str, width: float, default_mm: float, layer: str, plane_mm: float,
             copper_layers: int, accept: str, *, tighter_gap: bool = False) -> str:
    ways = (["more layers (a plane closer to the track)", "a thinner board"]
            if copper_layers <= 2 else
            [f"a stackup with a plane closer to {layer}"])
    if tighter_gap:
        ways.append("a smaller gap_mm")
    ways.append("a coplanar line (ground beside the track; the build does not solve one)")
    return (
        f"{what}: the solved track is {width:g} mm wide, {width / default_mm:.1f} times the "
        f"board's {default_mm:g} mm default. The nearest reference plane is {plane_mm:.3g} mm "
        f"from {layer} in this {copper_layers}-layer stackup, and the width for a given "
        f"impedance grows with that distance. What would narrow it: "
        f"{', '.join(ways[:-1])} or {ways[-1]}. To keep this width without the warning, "
        f"state {accept} in the target")


def wide_target_warnings(targets: list[dict], default_mm: float,
                         copper_layers: int) -> list[str]:
    """One line per distinct solve among the single-ended ``targets`` records
    (:func:`.impedance_width.solve_target`) that came out far wider than the
    default. Nets that share an impedance, a layer and a width share a line, so
    each net's class is named once."""
    limit = far_wider_than_mm(default_mm)
    groups: dict[tuple, list[dict]] = {}
    for rec in targets:
        if (rec["feasible"] and rec["requested_width_mm"] is None
                and rec["width_mm"] > limit + 1e-9):
            groups.setdefault((rec["z0_ohm"], rec["layer"], rec["width_mm"]), []).append(rec)
    out = []
    for (z0, layer, width), recs in groups.items():
        nets = ", ".join(repr(r["net"]) for r in recs)
        out.append(_message(
            f"impedance target{'s' if len(recs) > 1 else ''} {nets} ({z0:g} ohm on {layer})",
            width, default_mm, layer, _plane_distance(recs[0]["geometry"]),
            copper_layers, f"width_mm: {width:g}"))
    return out


def note_wide_pair(record: dict, entry: dict | None, geometry: dict, default_mm: float,
                   copper_layers: int, gap_floor_mm: float) -> None:
    """Add the line to a solved differential class's ``notes`` when each of its
    two tracks is far wider than the default. The gap is not counted: it is not
    copper. ``entry`` is the target as the spec wrote it, if it wrote one."""
    width, gap = record["width_mm"], record["gap_mm"]
    if (entry or {}).get("width_mm") is not None or width <= far_wider_than_mm(default_mm) + 1e-9:
        return
    record["notes"] = [*(record.get("notes") or ()), _message(
        f"net class {record['netclass']!r} ({record['zdiff_ohm']:g} ohm differential on "
        f"{record['layer']}, {gap:g} mm gap), each track of the pair",
        width, default_mm, record["layer"], _plane_distance(geometry), copper_layers,
        f"width_mm: {width:g} and gap_mm: {gap:g}", tighter_gap=gap > gap_floor_mm + 1e-9)]

"""Issue SR-2363 — the chip-antenna surrogate's counterpoise-coupling knobs, as
three more recorded rig knobs on ``2270-v1``.

SR-2325 closed the topology lane negative: three different conductors at
2450 MHz in the 3.2 × 1.6 × 1.3 mm block — the stacked pair, a single layer
under εr 331, the pair with a top plate — all read 15–18 MHz at −6 dB. The
width is set OUTSIDE the conductor, by the block's coupling to the
counterpoise; the one lever SR-2270 found (the feed slot, 0.263 → 1.0 mm) is a
coupling lever. This module is the next three, each a ``params`` entry like
the SR-2270 / SR-2325 ones, carried into every solve's ``params`` and the cache
key, defaults = the recorded rig so a ``2270-v1`` record builds the same CSX:

* ``feed_width_mm`` — the feed trace width (trace, channel, port). ``None``
  is the rig rule: the width a frozen closed form gives for 50 Ω at the 0.3 mm
  slot (:data:`~.chip_antenna.GCPW_GAP_MM`, :mod:`.chip_feed_rule`), whatever
  ``gcpw_gap_mm`` says. The records were fitted on it, so it stays (SR-3331,
  SR-3344): on the 2-D solve the impedance readers use, the record's 1.074 mm
  line reads 51.8 Ω at its own slot and 63.7 Ω at the 1.0 mm slot (SR-2270
  §4.5). The knob is bounded by the PACKAGE width: on the EVB stack a 50 Ω
  line re-solved for any slot ≥ 1.0 mm is 1.73–1.85 mm, wider than the
  1.6 mm pad, and a trace edge a fraction of a cell from the pad edge is two
  load-bearing mesh lines a fraction of a cell apart.
  :func:`feed_width_for_slot` is the per-slot solve with that cap and the
  model Z0 of what is drawn.
* ``ground_side_gap_mm`` — re-cuts the EVB's corner notch so the plane edge
  PARALLEL to the chip sits this far from the block's long side (both layers;
  the via wall follows the edge). ``None`` is the EVB's own notch (3.7 mm
  on the 2450AT18 EVB). EVB geometry only: on a user's board the clearance
  is drawn, not knobbed.
* ``ground_under_block`` — ``1`` fills the bottom layer's corner under the
  chip (the EVB clears BOTH layers), so the chip sits over 1.0 mm of FR4 and
  ground: SR-2226's re-open condition. EVB only.

:func:`apply_coupling_geometry` is the one geometry hook (called by
``surrogate_layout`` and ``simulate_chip_antenna`` so the layout, the CSX
and the recorded geometry agree); :func:`resolve_feed_width` the width hook;
:func:`coupling_layout` / :func:`coupling_record` what the layout and a
solve's ``params`` carry.
"""
from __future__ import annotations

from typing import Any

from .ifa_tune import VERDICT_MESH_RES_FINE_MM

__all__ = [
    "COUPLING_KNOBS",
    "apply_coupling_geometry",
    "coupling_knobs",
    "coupling_layout",
    "coupling_record",
    "feed_width_for_slot",
    "resolve_feed_width",
]

COUPLING_KNOBS = ("feed_width_mm", "ground_side_gap_mm", "ground_under_block")
#: One mesh cell: the narrowest feed trace and the smallest side gap drawn.
CELL_MM = VERDICT_MESH_RES_FINE_MM
#: The re-cut notch edge may not come closer than this to the board's far end
#: (a plane that is all notch is not the EVB any more).
MIN_NOTCH_EDGE_MM = 1.0
FEED_WIDTH_RULE = "rule (50 Ω at the 0.3 mm slot)"


def coupling_knobs(params: dict) -> tuple:
    """``(feed_width_mm or None, ground_side_gap_mm or None, ground_under_block)``
    out of ``params``, validated: a width or a gap is at least one cell when
    given; ``ground_under_block`` is 0 / 1 (``False`` / ``True``)."""
    out = []
    for k in ("feed_width_mm", "ground_side_gap_mm"):
        v = params.get(k)
        if v is not None:
            v = float(v)
            if not v >= CELL_MM - 1e-9:
                msg = f"{k} must be >= one mesh cell ({CELL_MM} mm) or absent, got {v}"
                raise ValueError(msg)
        out.append(v)
    gub = params.get("ground_under_block") or 0
    if float(gub) not in (0.0, 1.0):
        msg = f"ground_under_block must be 0 or 1, got {gub!r}"
        raise ValueError(msg)
    out.append(bool(float(gub)))
    return tuple(out)


def resolve_feed_width(params: dict, rule_width_mm: float, package_width_mm: float) -> tuple:
    """``(width_mm, from)``: the knob when given — refused wider than the
    package (the pad the trace lands on) — else the rig rule's width."""
    fw, _sg, _gub = coupling_knobs(params)
    if fw is None:
        return float(rule_width_mm), FEED_WIDTH_RULE
    if fw > float(package_width_mm) + 1e-9:
        msg = (f"feed_width_mm must be <= the package width ({package_width_mm:g} mm, the "
               f"pad the trace lands on), got {fw}: a trace wider than its pad puts a trace "
               f"edge a fraction of a cell from the pad edge, which the mesh cannot hold")
        raise ValueError(msg)
    return fw, "knob"


def feed_z0_model(geo: dict, width_mm: float, gap_mm: float | None, kind: str) -> float | None:
    """The model Z0 of the feed as drawn — GCPW with ``gap_mm`` when the top
    layer carries ground (the 2-D solve of the bare section, SR-3331), else
    microstrip — on the geometry's stack. ``None`` for a GCPW section outside
    that solve's range."""
    from silkroute.analysis.analysis.impedance import (
        OutsideModelRange,
        coplanar_z0,
        microstrip_z0,
    )
    h, eps = float(geo["h_mm"]), float(geo["eps_r"])
    t_cu = float(geo.get("copper_mm", 0.035))
    if kind == "gcpw" and gap_mm:
        try:
            return round(float(coplanar_z0(float(width_mm), float(gap_mm), h, t_cu, eps)), 2)
        except OutsideModelRange:
            return None
    return round(float(microstrip_z0(float(width_mm), h, t_cu, eps)), 2)


def feed_width_for_slot(entry: Any, geo: dict, gap_mm: float, *,
                        z0_ohm: float | None = None) -> dict:
    """The feed width a 50 Ω (or the entry's impedance) GCPW line WANTS at
    ``gap_mm`` on ``geo``'s stack, and what the rig can draw: ``solved_mm``,
    ``width_mm`` (capped at the package width), ``capped``, the model Z0 of
    the capped line (``z0_model_ohm``) and of the rig rule's width at this
    slot (``z0_rule_width_ohm``) — the SR-2270 §4.5 caveat as numbers.
    ``solved_mm`` and the two Z0 are the 2-D solve's (SR-3331);
    ``rule_width_mm`` is the frozen rig rule (:mod:`.chip_feed_rule`). Raises
    ``OutsideModelRange`` (a ``ValueError``) when no width in the solve's
    range gives the impedance at that slot."""
    from silkroute.analysis.analysis.impedance import solve_coplanar_width_for_z0

    from .chip_antenna import GCPW_GAP_MM, resolve_entry
    from .chip_feed_rule import rig_rule_gcpw_width
    e = resolve_entry(entry)
    z0 = float(z0_ohm if z0_ohm is not None else (e.impedance_ohm or 50.0))
    h, eps = float(geo["h_mm"]), float(geo["eps_r"])
    t_cu = float(geo.get("copper_mm", 0.035))
    solved = float(solve_coplanar_width_for_z0(z0, float(gap_mm), h, t_cu, eps))
    rule_w = float(rig_rule_gcpw_width(z0, GCPW_GAP_MM, h, t_cu, eps))
    pkg_w = float(e.package_mm.width)
    width = min(solved, pkg_w)
    return {"gap_mm": float(gap_mm), "z0_target_ohm": z0,
            "solved_mm": round(solved, 4), "width_mm": round(width, 4),
            "capped": solved > pkg_w + 1e-9, "package_width_mm": pkg_w,
            "z0_model_ohm": feed_z0_model(geo, width, gap_mm, "gcpw"),
            "rule_width_mm": round(rule_w, 4),
            "z0_rule_width_ohm": feed_z0_model(geo, rule_w, gap_mm, "gcpw")}


def _r6(*v: float) -> list:
    return [round(float(x), 6) for x in v]


def apply_coupling_geometry(geo: dict, params: dict, *, block_half_w: float) -> dict:
    """``geo`` with the plane knobs applied — the same dict when neither is
    set. On the EVB (``source == "evb"``, chip axis ``y``, the notch on the
    −x side of the chip): the notch's x edge moves to ``block side −
    ground_side_gap_mm`` on both layers, and ``ground_under_block`` adds the
    notch's footprint to the bottom layer. Idempotent for the same knobs;
    refuses a second, different application and any other geometry."""
    _fw, side_gap, under = coupling_knobs(params)
    if side_gap is None and not under:
        return geo
    want = {"ground_side_gap_mm": side_gap, "ground_under_block": int(under)}
    done = geo.get("coupling")
    if done is not None:
        if {k: done.get(k) for k in want} == want:
            return geo
        msg = f"coupling knobs {want} asked on a geometry already cut for {done}"
        raise ValueError(msg)
    chip = geo.get("chip") or {}
    if geo.get("source") != "evb" or chip.get("axis") != "y" or not geo.get("clearance"):
        msg = ("ground_side_gap_mm / ground_under_block re-cut the vendor EVB's corner notch "
               f"(source 'evb', chip axis 'y'); this geometry is {geo.get('source')!r} — on a "
               "user's board the clearance is drawn, not knobbed")
        raise ValueError(msg)
    bx0, by0, bx1, by1 = (float(v) for v in geo["board"])
    notch_y = float(geo["clearance"][3])
    side_x0 = float(chip["centre"][0]) - float(block_half_w)
    x_n = float(geo["plane_len_mm"]) if side_gap is None else side_x0 - side_gap
    if x_n < MIN_NOTCH_EDGE_MM:
        msg = (f"ground_side_gap_mm={side_gap} puts the notch edge at x={x_n:.3f} mm, "
               f"< {MIN_NOTCH_EDGE_MM} mm — no plane left beside the chip")
        raise ValueError(msg)
    ground = [_r6(bx0, by0, x_n, by1), _r6(x_n, notch_y, bx1, by1)]
    g = dict(geo)
    g["ground_top"] = [list(r) for r in ground]
    g["ground_bottom"] = ([list(r) for r in ground]
                          + ([_r6(x_n, by0, bx1, notch_y)] if under else []))
    g["coupling"] = {**want, "notch_edge_x_mm": round(x_n, 6),
                     "side_gap_mm": round(side_x0 - x_n, 6)}
    notes = list(geo.get("assumptions") or [])
    label = str(geo.get("label", ""))
    if side_gap is not None:
        notes.append(f"ground_side_gap_mm={side_gap:g}: the notch's x edge re-cut to "
                     f"{x_n:.3f} mm (EVB {float(geo['plane_len_mm']):g}), both layers")
        if x_n > float(geo["clearance"][0]) + 1e-9:
            notes.append("ground_side_gap_mm puts copper INSIDE the catalog ground_clearance_mm "
                         "— a vendor-rule violation drawn on purpose")
        label += f" side gap {side_gap:g} mm"
    if under:
        notes.append("ground_under_block=1: the bottom layer's corner under the chip "
                     "is ground (the EVB clears both layers)")
        label += " ground under block"
    g["assumptions"], g["label"] = notes, label
    return g


def coupling_layout(geo: dict, params: dict, width_mm: float, width_from: str,
                    gap_mm: float | None, feed_kind: str) -> dict:
    """The layout's coupling entries: where the feed width came from, the
    model Z0 of the line as drawn, and the plane knobs as applied."""
    c = geo.get("coupling") or {}
    return {"feed_width_from": width_from,
            "feed_z0_model_ohm": feed_z0_model(geo, width_mm, gap_mm, feed_kind),
            "ground_side_gap_mm": c.get("ground_side_gap_mm"),
            "ground_under_block": int(c.get("ground_under_block") or 0),
            "notch_edge_x_mm": c.get("notch_edge_x_mm")}


def coupling_record(lay: dict) -> dict:
    """What a solve's ``params`` carry for the coupling knobs (SR-2363): the
    width knob only when it was one (``None`` = the rule, like
    ``gcpw_gap_mm``), the side gap or ``None``, the under-block flag. A
    pre-SR-2363 layout reads back as the rig."""
    knob = lay.get("feed_width_from") == "knob"
    return {"feed_width_mm": float(lay["feed_width_mm"]) if knob else None,
            "ground_side_gap_mm": lay.get("ground_side_gap_mm"),
            "ground_under_block": int(lay.get("ground_under_block") or 0)}

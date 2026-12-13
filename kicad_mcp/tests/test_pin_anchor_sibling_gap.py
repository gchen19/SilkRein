"""SR-915 — pin_anchor's sibling spread must clear PIN TIPS, not just bodies.

The old fixed 7.62 mm center-to-center pitch equals Device:R's tip-to-tip span,
so two squeezed same-column siblings ended with their facing pin tips EXACTLY
coincident. Touching pin ends are an electrical contact in both netlist frames;
when the facing pins carry different nets the emit MERGES them (tps59124:
R3.2/GND landed on R1.1/TRIP1 → TRIP1 swallowed by GND, R1 shorted end-to-end,
spec partition 25 → emit 24). Only the auto-select tier reddened because the
default combo never runs pin_anchor.

Toy fixture (isolated concern, per the corpus discipline): one >=3-pin IC with
two pull-up-shaped resistors on adjacent signal pins whose OUTER nets differ —
the minimal shape that merges when the tips touch. Asserted BOTH ways:

* geometric: no two DIFFERENT parts' pin tips coincide after the snap;
* electrical: the in-process netlist still equals the spec partition.
"""
from __future__ import annotations

import contextlib

from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.verification import netlist as N
from kicad_mcp.authoring.sch.geometry import pin_world_position

# Two signal resistors on ADJACENT IC pins (1, 2) so their anchor points start
# 2.54 mm apart and the sibling squeeze must fire. R_a's outer net is a plain
# label net (SETA), R_b's outer net is GND — the cross-net facing-tip shape.
_TOY = {
    "name": "pin_anchor_sibling_gap_toy",
    "parts": [
        {"ref": "U1", "value": "TOY4",
         "symbol": "Connector_Generic:Conn_01x04", "footprint": "SOT-23-4"},
        {"ref": "R1", "value": "75k", "symbol": "Device:R", "footprint": "0402"},
        {"ref": "R2", "value": "75k", "symbol": "Device:R", "footprint": "0402"},
        {"ref": "C1", "value": "1uF", "symbol": "Device:C", "footprint": "0402"},
    ],
    "nets": [
        {"name": "TRIPA", "nodes": [["U1", "1"], ["R1", "1"]]},
        {"name": "TRIPB", "nodes": [["U1", "2"], ["R2", "1"]]},
        {"name": "SETA", "nodes": [["R1", "2"], ["C1", "1"]]},
        {"name": "GND", "nodes": [["R2", "2"], ["U1", "3"], ["C1", "2"]]},
        {"name": "OUT", "nodes": [["U1", "4"]]},
    ],
}


def _tip_index(run):
    """{(ref, pad): world tip} for every emitted pad of every part."""
    tips = {}
    for ref, part in run.parts.items():
        if ref.startswith("#") or not getattr(part, "symbol", None):
            continue
        pads = run.catalog.pin_numbers(part.symbol)
        for pad in pads:
            with contextlib.suppress(Exception):
                tips[(ref, pad)] = pin_world_position(part, pad, run.catalog)
    return tips


def _cross_part_coincidences(tips, eps=1e-3):
    hits = []
    items = list(tips.items())
    for i, ((ra, pa), (xa, ya)) in enumerate(items):
        for (rb, pb), (xb, yb) in items[i + 1:]:
            if ra == rb:
                continue
            if abs(xa - xb) < eps and abs(ya - yb) < eps:
                hits.append(((ra, pa), (rb, pb)))
    return hits


def test_pin_anchor_siblings_keep_tips_apart():
    run = _run_once(_TOY, pin_anchor=True)
    tips = _tip_index(run)
    assert len(tips) >= 8, "toy did not emit the expected pads"
    hits = _cross_part_coincidences(tips)
    assert not hits, (
        "pin_anchor sibling spread left cross-part pin tips coincident "
        f"(the SR-915 merge shape): {hits}")


def test_pin_anchor_toy_netlist_matches_spec():
    run = _run_once(_TOY, pin_anchor=True)
    ip = N.emitted_netlist_inprocess(run, _TOY)
    ok, diff = N.compare(ip, N.spec_netlist(_TOY))
    assert ok, f"toy netlist != spec partition under pin_anchor\n{diff}"


def test_negctl_old_pitch_would_merge():
    """Negative control: the gate must be ABLE to fail. At the OLD fixed pitch
    (7.62 == Device:R tip-to-tip) two stacked vertical resistors' facing tips
    coincide — reconstruct that arithmetic and assert the detector sees it."""
    tips = {("R1", "1"): (10.0, 20.0), ("R1", "2"): (10.0, 27.62),
            ("R2", "1"): (10.0, 12.38), ("R2", "2"): (10.0, 20.0)}
    hits = _cross_part_coincidences(tips)
    assert hits == [(("R1", "1"), ("R2", "2"))]

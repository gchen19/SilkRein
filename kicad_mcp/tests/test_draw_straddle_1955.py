"""SR-1955 — a pose whose OWN parts stack pad on pad is declined, not shipped.

``drop_mm`` is the distance from the node to a shunt's pad MIDPOINT (SR-1859).
Two shunts off one node with ``drop_mm: 0`` straddle the run and land pad on
pad; the occupancy self-check only ever compared the pose's parts with
FOREIGN geometry, so the stack was invisible, and the SR-1814 pilot spec
``vme_wren_power_supply_2_sheet`` shipped GND, MGT_0V85 and its feedback node
as one net with ``ok: True``. The gate: the stacking entry declines, naming
both pads and both nets; the same entry with the default drop still poses;
and a declined entry ships a netlist-exact sheet.
"""
from __future__ import annotations

import json
from pathlib import Path

from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.verification import netlist as N

_FX = Path(__file__).parent / "datasets" / "draw_corpus" / "shunt_pair_straddle_declines_1955"


def _run(spec):
    diag = Diagnostics()
    res = _run_once(spec, diag=diag)
    recs = [r for r in diag.records if r.component == "user_pose" and r.subject == "draw[0]"]
    return res, recs


def _spec():
    return json.loads((_FX / "spec.json").read_text())


def test_two_straddling_shunts_decline_naming_both_pads_and_nets():
    res, recs = _run(_spec())
    assert [r.decision for r in recs] == ["declined"], [(r.decision, r.rationale) for r in recs]
    why = recs[0].rationale
    assert "lands on posed pad" in why and "would merge" in why, why
    assert "R1.1" in why and "R2.2" in why, why
    assert "GND" in why and "VDD" in why, why
    # a declined entry emits nothing: the two parts are not stacked on the sheet
    tips = {(ref, pad): tuple(round(v, 2)
                              for v in pin_world_position(res.parts[ref], pad, res.catalog)[:2])
            for ref in ("R1", "R2") for pad in ("1", "2")}
    assert tips[("R1", "1")] != tips[("R2", "2")], tips


def test_default_drop_still_poses_the_pair():
    """The non-vacuous half: the same entry with ``drop_mm`` left to its default
    (half the span — near pad on the run) is a legitimate pose and still poses."""
    spec = _spec()
    for sub in spec["draw"][0]["chain"][1]["branch"]:
        sub[0].pop("drop_mm")
    res, recs = _run(spec)
    assert [r.decision for r in recs] == ["posed"], [(r.decision, r.rationale) for r in recs]
    r1 = {p: pin_world_position(res.parts["R1"], p, res.catalog)[:2] for p in ("1", "2")}
    r2 = {p: pin_world_position(res.parts["R2"], p, res.catalog)[:2] for p in ("1", "2")}
    # the two MID pads meet on the node row; the GND and VDD pads are 2 spans apart
    assert tuple(round(v, 2) for v in r1["2"]) == tuple(round(v, 2) for v in r2["1"])
    assert abs(r1["1"][1] - r2["2"][1]) > 7.0


def test_declined_stack_ships_a_netlist_exact_sheet(tmp_path):
    spec = _spec()
    res, recs = _run(spec)
    assert recs and recs[0].decision == "declined"
    nl, meta = N.emitted_netlist_kicadcli(res, tmp_path, "straddle_1955", with_pro=True)
    assert meta["raw_net_count"] > 0, meta
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, json.dumps(diff, indent=1)

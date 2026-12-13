"""Detect/emit for the ``cross_coupled_pair`` motif (SR-1251, lane 3 of SR-1237).

The motif is the one that PLACES a discrete pair: two matched transistors whose
outputs feed each other's inputs, drawn as two stacked strips with the partner
MIRRORED. SR-1237 measured why the drawing surface alone could not get there —
its ``to`` + ``jog_mm`` verbs wire all six of the flasher's signal nets and
still ship the cross-coupling crossing in every one of 144 jog variants,
because vocabulary cannot move a transistor.

What is pinned here: the fingerprint (and the three shapes that must NOT trip
it — tied bases, a complementary stack, asymmetric halves), the claim rule
(every claimed net wired in full, or decline), the stacked/mirrored geometry,
and the anchor search that keeps the figure off the parts it does not own.
"""
from __future__ import annotations

import copy

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.layer2_templates import TemplateContext
from kicad_mcp.authoring.sch_gd.layer2_templates.cross_coupled_pair import (
    _ROW_PITCH,
    CrossCoupledPairPrimitive,
)
from kicad_mcp.authoring.sch_gd.verification import golden

FIXTURE = "flasher_astable"


def _ctx(spec, *, diag=None):
    circuit = parse_spec(spec, strict=False)
    cat = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    parts = {p.ref: p for p in circuit.parts}

    def pw(ref, pad):
        try:
            return pin_world_position(parts[ref], pad, cat)
        except Exception:
            return None

    return TemplateContext(circuit=circuit, catalog=cat, part_at=parts,
                           pin_world=pw, symbol_of=lambda r: parts[r].symbol,
                           diag=diag)


def _spec():
    return copy.deepcopy(golden.load_spec(FIXTURE))


def _net(spec, name):
    return next(n for n in spec["nets"] if n["name"] == name)


def test_detect_fires_once_on_the_astable():
    ms = CrossCoupledPairPrimitive().detect(_ctx(_spec()))
    assert len(ms) == 1
    m = ms[0].meta
    assert (m["a"]["q"], m["b"]["q"]) == ("Q1", "Q2")
    # roles by pin TYPE + net, never by pad string
    assert m["a"]["roles"]["in_net"] == "B1"
    assert m["a"]["roles"]["out_net"] == "COL1"
    assert m["a"]["roles"]["ref_net"] == "GND"
    # the fingerprint: each half's coupler bridges to the OTHER half's base
    assert m["a"]["coupler"][0] == "C1" and m["b"]["coupler"][0] == "C2"
    # and each half's own bias resistor + load chain out to the rail
    assert m["a"]["bias"][0] == "RB1"
    assert [c[0] for c in m["a"]["chain"]] == ["RL1", "LED1"]


def test_emit_stacks_the_halves_and_mirrors_the_partner():
    ctx = _ctx(_spec())
    prim = CrossCoupledPairPrimitive()
    local = prim.emit(prim.detect(ctx)[0], ctx)
    (q1x, q1y), _r1 = local.placed_parts["Q1"]
    (q2x, q2y), _r2 = local.placed_parts["Q2"]
    # stacked one row apart — the whole point (the generic placer left them
    # ~74 mm apart on ONE row, which is what forced the crossing)
    assert abs((q2y - q1y) - _ROW_PITCH) < 1e-6, (q1y, q2y)
    assert q2x < q1x
    # the partner is MIRRORED so its base faces the outside run
    assert local.placed_mirror == {"Q2": "y"}
    # every part of both halves is placed by the motif
    assert set(local.placed_parts) == {"Q1", "Q2", "C1", "C2", "RB1", "RB2",
                                       "RL1", "RL2", "LED1", "LED2"}


def test_claims_every_signal_net_and_wires_it_in_full():
    spec = _spec()
    ctx = _ctx(spec)
    prim = CrossCoupledPairPrimitive()
    local = prim.emit(prim.detect(ctx)[0], ctx)
    assert set(local.handled_nets) == {"B1", "B2", "COL1", "COL2",
                                       "LEDK1", "LEDK2"}
    # the SR-1149 rule: a claimed net is drawn in FULL. Every member pin of every
    # claimed net must be an endpoint of one of the motif's own wires.
    ends = {(round(p[0], 2), round(p[1], 2))
            for w in local.wires for p in (w.a, w.b)}
    parts = dict(ctx.part_at)
    for name in local.handled_nets:
        for ref, pad in _net(spec, name)["nodes"]:
            xy, rot = local.placed_parts[ref]
            import dataclasses
            trial = dataclasses.replace(parts[ref], at_mm=xy, rotation_deg=rot,
                                        mirror=local.placed_mirror.get(ref))
            tip = pin_world_position(trial, str(pad), ctx.catalog)
            assert (round(tip[0], 2), round(tip[1], 2)) in ends, \
                f"{name}: {ref}.{pad} is claimed but no wire ends on it"


def test_power_nets_are_left_to_the_glyph_pass():
    ctx = _ctx(_spec())
    prim = CrossCoupledPairPrimitive()
    local = prim.emit(prim.detect(ctx)[0], ctx)
    assert "GND" not in local.handled_nets and "VCC" not in local.handled_nets


def test_tied_bases_do_not_fire():
    """A current mirror is a matched pair too — but its bases are TIED, and a
    tied pair has no cross-coupling. current_mirror's shape, not this one."""
    spec = _spec()
    for node in _net(spec, "B2")["nodes"]:
        _net(spec, "B1")["nodes"].append(node)
    spec["nets"] = [n for n in spec["nets"] if n["name"] != "B2"]
    ctx = _ctx(spec)
    prim = CrossCoupledPairPrimitive()
    # not vacuous: both devices still resolve as 3-terminal role-wise, so the
    # tied base net is the only thing standing in the way
    assert prim._roles(ctx, ctx.circuit, "Q1") and prim._roles(ctx, ctx.circuit, "Q2")
    assert prim.detect(ctx) == []


def test_complementary_pair_does_not_fire():
    """push_pull_output's carrier: an N-type and a P-type sharing a drive AND
    an output node. Matched-symbol is the guard that keeps the two apart."""
    spec = copy.deepcopy(golden.load_spec("push_pull_output"))
    ctx = _ctx(spec)
    prim = CrossCoupledPairPrimitive()
    # not vacuous: both devices resolve role-wise on that fixture too
    assert prim._roles(ctx, ctx.circuit, "Q1") and prim._roles(ctx, ctx.circuit, "Q2")
    assert prim.detect(ctx) == []


def test_asymmetric_halves_decline_loudly():
    """One half with a 2-part load chain and the other with 1 is not a mirrored
    pair; the motif says so rather than drawing halves that do not match."""
    spec = _spec()
    # drop LED2 and put RL2's far pad straight on VCC
    spec["parts"] = [p for p in spec["parts"] if p["ref"] != "LED2"]
    _net(spec, "VCC")["nodes"] = [n for n in _net(spec, "VCC")["nodes"]
                                  if n[0] != "LED2"] + [["RL2", "1"]]
    spec["nets"] = [n for n in spec["nets"] if n["name"] != "LEDK2"]
    diag = Diagnostics()
    assert CrossCoupledPairPrimitive().detect(_ctx(spec, diag=diag)) == []
    assert any(r.component == "cross_coupled_pair" and r.decision == "declined"
               and "load chains differ" in r.rationale for r in diag.records), \
        [(r.decision, r.rationale) for r in diag.records]


def test_a_node_with_an_extra_member_declines_rather_than_claiming_it():
    """The claim rule up front: a base node carrying a pin the figure does not
    wire would be claimed-but-half-drawn, so the motif declines the whole pair
    instead (SR-1149)."""
    spec = _spec()
    spec["parts"].append({"ref": "C3", "symbol": "Device:C", "value": "1n",
                          "footprint": "Capacitor_SMD:C_0402_1005Metric"})
    _net(spec, "B1")["nodes"].append(["C3", "1"])
    _net(spec, "GND")["nodes"].append(["C3", "2"])
    diag = Diagnostics()
    assert CrossCoupledPairPrimitive().detect(_ctx(spec, diag=diag)) == []
    assert any(r.component == "cross_coupled_pair" and r.decision == "declined"
               and "outside the figure" in r.rationale for r in diag.records), \
        [(r.decision, r.rationale) for r in diag.records]


def test_the_figure_lands_clear_of_a_part_it_does_not_own():
    """The anchor is SEARCHED, not assumed. J1 sits inside the natural spot on
    this fixture — MEASURED: its GND pin landed on the top strip's base node
    and the SR-271 fuse gate had to give that net back to labels."""
    ctx = _ctx(_spec())
    prim = CrossCoupledPairPrimitive()
    m = prim.detect(ctx)[0]
    local = prim.emit(m, ctx)
    seed_y = ctx.part_at["Q1"].at_mm[1]
    assert local.placed_parts["Q1"][0][1] != seed_y, \
        "the figure should have moved off J1"
    # and where it landed, no foreign pin sits on one of its wires
    j1 = ctx.part_at["J1"]
    tips = [pin_world_position(j1, str(p), ctx.catalog)
            for p in ctx.catalog.pin_numbers(j1.symbol)]
    for w in local.wires:
        for tx, ty in tips:
            on_x = min(w.a[0], w.b[0]) - 1e-6 <= tx <= max(w.a[0], w.b[0]) + 1e-6
            on_y = min(w.a[1], w.b[1]) - 1e-6 <= ty <= max(w.a[1], w.b[1]) + 1e-6
            assert not (on_x and on_y), f"J1 pin {(tx, ty)} sits on {w.a}->{w.b}"


def test_production_emit_is_netlist_exact():
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.verification import netlist as NL

    spec = _spec()
    res = _run_once(spec)
    ok, diff = NL.compare(NL.emitted_netlist_inprocess(res, spec),
                          NL.spec_netlist(spec))
    assert ok, diff
    # and every signal net ships as a DRAWING, not a name
    for name in ("B1", "B2", "COL1", "COL2", "LEDK1", "LEDK2"):
        assert res.net_render[name] == "template", (name, res.net_render[name])

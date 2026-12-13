"""SR-2130 — the in-process netlist must connect pins whose tips COINCIDE.

``pin_anchor`` on ``tps7h4012`` abuts C7.1 directly on U1.6 (both LDOCAP) with
no wire between them. KiCad's netlister bonds coincident pins — kicad-cli
reports the partition intact. The in-process tier (``emitted_netlist_inprocess``)
only joined pins through wire endpoints, labels and power symbols, so it read
LDOCAP as split in two.

Until SR-2114 that blind spot was hidden: the floating-pin repair (which has the
same blind spot) "repaired" C7.1 with a zero-length wire onto U1.6, and that
wire's endpoint bridged the two pins in the in-process tier. SR-2114 stopped
writing zero-length wires; the bridge went with it, the SR-770 netlist floor in
``Lever.accept`` measured a phantom split and declined ``pin_anchor_fb``, and
the registry pick flipped from the recorded
``{connection_aware_orient, fb_divider, pin_anchor, port_labels}`` to
``{decap_anchor, fb_divider}`` (the slow registry row
``test_registry_selects_recorded_combo[tps7h4012]``).

These rows are the fast lock on the cause; the registry row is the slow one.
"""
from __future__ import annotations

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch_gd import registry_frames as RF
from kicad_mcp.authoring.sch_gd import registry_levers as RL
from kicad_mcp.authoring.sch_gd.selection import _spec_key
from kicad_mcp.authoring.sch_gd.verification import netlist as NL
from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec

FX = "tps7h4012"
CAND = {"connection_aware_orient": True, "pin_anchor": True}
CHOSEN = {"connection_aware_orient": True}


def _build(combo):
    spec = load_spec(FX)
    circuit = parse_spec(spec, strict=False)
    return spec, circuit, RF._cached_build(spec, circuit, combo, _spec_key(spec))


def test_premise_pins_abut_with_no_wire_between_them():
    """The carrier shape: U1.6 and C7.1 share a tip, and nothing else (no wire
    endpoint, label or power symbol) sits on that point. If this stops holding
    the rows below no longer exercise pin-to-pin coincidence — re-point them."""
    _, _, b = _build(CAND)
    res = b[1]
    u = pin_world_position(res.parts["U1"], "6", res.catalog)
    c = pin_world_position(res.parts["C7"], "1", res.catalog)
    assert NL._q(u) == NL._q(c)
    q = NL._q(u)
    g = res.geometry
    assert not any(NL._q(w.a) == q or NL._q(w.b) == q for w in g.wires)
    assert not any(NL._q(lg.at) == q for lg in g.labels)
    assert not any(NL._q(ps.at) == q for ps in g.power_symbols)


def test_inprocess_netlist_joins_coincident_pins():
    """Red on main @f37818e7: spec_only [[C7.1, U1.6]], emit_only [[U1.6], [C7.1]]."""
    spec, _, b = _build(CAND)
    ok, diff = NL.compare(NL.emitted_netlist_inprocess(b[1], spec),
                          NL.spec_netlist(spec))
    assert ok, diff


def test_pin_anchor_fb_is_not_declined_by_a_phantom_split():
    """The selection-level consequence: the SR-770 floor no longer declines the
    pin_anchor candidate (lex (0,0,3,20) vs the incumbent's (1,0,3,19))."""
    spec, circuit, cand = _build(CAND)
    _, _, chosen = _build(CHOSEN)
    ctx = RL._Ctx(spec, circuit, {p.ref: p for p in circuit.parts})
    lever = next(lv for lv in RL.LEVERS if lv.name == "pin_anchor_fb")
    assert lever.accept(ctx, cand, chosen)


def test_different_net_coincident_pins_read_as_a_short():
    """Negative control: the new join is by coincidence, not by net — so two
    DIFFERENT-net pins on one point merge (a real short, as KiCad would wire it).
    Synthetic: move C7.1's tip onto a different-net pin by relocating C7, on a
    sheet stripped of wires, labels and power symbols — so the ONLY thing that
    can join the two pins is their coincidence (a wire endpoint at the target
    would merge them on main too, and the control would not discriminate)."""
    from dataclasses import replace
    from types import SimpleNamespace

    spec, _, b = _build(CAND)
    res = b[1]
    # U1.6 is LDOCAP; pick a pin on another net to collide with.
    nets = NL.spec_netlist(spec)
    ldocap = next(n for n, pins in nets.items() if ("U1", "6") in pins)
    other_net, other_pins = next(
        (n, pins) for n, pins in nets.items()
        if n != ldocap and any(r == "U1" for r, _ in pins))
    other = min(p for p in other_pins if p[0] == "U1")
    target = pin_world_position(res.parts["U1"], other[1], res.catalog)
    here = pin_world_position(res.parts["C7"], "1", res.catalog)
    part = res.parts["C7"]
    moved = replace(part, at_mm=(part.at_mm[0] + target[0] - here[0],
                                 part.at_mm[1] + target[1] - here[1]))

    shim = SimpleNamespace(
        geometry=SimpleNamespace(wires=(), labels=(), power_symbols=()),
        catalog=res.catalog, parts={**res.parts, "C7": moved})

    assert NL._q(pin_world_position(moved, "1", res.catalog)) == NL._q(target)
    nl = NL.emitted_netlist_inprocess(shim, spec)
    merged = [pins for pins in nl.values()
              if ("C7", "1") in pins and other in pins]
    assert merged, (other_net, nl)

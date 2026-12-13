"""Detect/emit + arbitration for the compensation_network motif (SR-405).

The Primitive recognizes a regulator's **type-II loop compensation** — a series
``Rc`` from the ``COMP``/``ITH``/``VC`` pin into a dangling node that terminates
in ``Cc`` to ground — and poses it as a column under the COMP pin.

The load-bearing tests here are the **arbitration** ones. This shape is
structurally identical to ``rc_lowpass``, and the collision is measured, not
hypothetical: routing ``ctx.symbol_of`` through ``_lib_id`` (the "cheap fix"
SR-407 weighs) wakes ``rc_lowpass`` on this corpus and it takes 5 of the 6 COMP
networks. So the suite asserts, in both directions, that:

  * ``compensation_network`` claims every real COMP network and nothing else;
  * ``rc_lowpass`` declines COMP networks and still claims genuine anti-alias RCs;
  * neither result depends on **registration order** — SR-405 is explicit that the
    order-dependent "fix" used for the ``rc_lowpass``/``opamp_sallen_key``
    coupling must not be repeated here.

Ships OPT-IN / selector-gated (rank-17 lever), like ``fb_divider``:
it repositions parts inside an already-solved layout.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch_gd.verification import golden

# Every genuine type-II network in the corpus, measured: 5 across 3 fixtures
# (plus the motif's own toy). (comp_net, rc_ref, cc_ref)
EXPECTED: dict[str, list[tuple[str, str, str]]] = {
    "tps61088":  [("COMP", "R3", "C6")],
    "tps7h4012": [("COMP", "R3", "C8")],
    "tps65263":  [("COMP1", "R7", "C14"),
                  ("COMP2", "R8", "C15"),
                  ("COMP3", "R9", "C16")],
    "compensation_network": [("COMP", "R1", "C1")],
}

#: Fixtures with a COMP-role net that must NOT produce a match, and why.
DECLINED = {
    # SR-405's table lists tps546c23 as an instance, but it measurably is not one:
    # its COMP net holds only U1.37 and R2, and R2's far end is GND directly —
    # there is no capacitor anywhere on the path. A resistor from COMP to ground
    # is neither type I nor type II and there is nothing to pose.
    "tps546c23": "COMP -> R2 -> GND, no capacitor on the path",
}


def _prim():
    from kicad_mcp.authoring.sch_gd.layer2_templates.compensation_network import (
        CompensationNetworkPrimitive)
    return CompensationNetworkPrimitive()


def _rc_lowpass():
    from kicad_mcp.authoring.sch_gd.layer2_templates.rc_lowpass import (
        RcLowpassPrimitive)
    return RcLowpassPrimitive()


def _spec_ctx(fixture: str, *, on: bool = True):
    """Spec-only TemplateContext — the recognizer reads connectivity only, so the
    detect tests stay in the fast tier instead of cold-building the buck fixtures."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import TemplateContext

    spec = golden.load_spec(fixture)
    circuit = parse_spec(spec, strict=False)
    parts = {p.ref: p for p in circuit.parts}
    return TemplateContext(
        circuit=circuit, catalog=None, part_at=parts,
        pin_world=lambda r, p: None,
        symbol_of=lambda r: parts[r].symbol if r in parts else None,
        use_compensation_network=on,
    )


def _placed_ctx(fixture: str):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import TemplateContext
    from kicad_mcp.authoring.sch.geometry import pin_world_position

    spec = golden.load_spec(fixture)
    res = cached_run_once(spec, None)
    parts, catalog = res.parts, res.catalog

    def pin_world(ref, pad):
        p = parts.get(ref)
        if p is None:
            return None
        try:
            return pin_world_position(p, pad, catalog)
        except Exception:
            return None

    return TemplateContext(
        circuit=parse_spec(spec, strict=False), catalog=catalog, part_at=parts,
        pin_world=pin_world,
        symbol_of=lambda r: parts[r].symbol if r in parts else None,
        use_compensation_network=True,
    )


# ---------------------------------------------------------------------------
# detect
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fx", sorted(EXPECTED))
def test_detect_fires_on_every_corpus_instance(fx):
    got = sorted((m.meta["comp_net"], m.meta["rc_ref"], m.meta["cc_ref"])
                 for m in _prim().detect(_spec_ctx(fx)))
    assert got == sorted(EXPECTED[fx]), f"{fx}: COMP network instances drifted"


@pytest.mark.parametrize("fx", sorted(DECLINED))
def test_declines_comp_nets_that_are_not_networks(fx):
    assert _prim().detect(_spec_ctx(fx)) == [], f"{fx}: {DECLINED[fx]}"


def test_off_by_default():
    """Selector-gated: with the lever off the motif is inert, which is what makes
    every non-accepting fixture byte-identical."""
    for fx in EXPECTED:
        assert _prim().detect(_spec_ctx(fx, on=False)) == []


def test_no_false_trigger_anywhere_in_the_corpus():
    """The strongest available FP bar: every other fixture must be silent."""
    prim = _prim()
    offenders: dict[str, list] = {}
    for d in sorted(golden.CORPUS.iterdir()):
        if not d.is_dir() or not (d / "spec.json").exists() or d.name in EXPECTED:
            continue
        ms = prim.detect(_spec_ctx(d.name))
        if ms:
            offenders[d.name] = [m.meta["comp_net"] for m in ms]
    assert offenders == {}, f"compensation_network false-triggered: {offenders}"


def test_internally_compensated_parts_never_fire():
    """The primary negative case: parts with no COMP pin at all. SR-405 requires
    these stay byte-identical, which the empty detect guarantees."""
    for fx in ("lmr33630", "lt8640", "lt8640s", "adp5052",
               "tps546c25", "tps59124", "max38641"):
        assert _prim().detect(_spec_ctx(fx)) == [], f"{fx} has no COMP pin"


def test_dangling_mid_node_is_the_discriminator():
    """degree(mid) == 2 is the structural test. Break it — hang one more pin on
    the internal node — and the match must disappear even though every net name
    still says COMP."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import TemplateContext

    spec = golden.load_spec("compensation_network")
    assert _prim().detect(_spec_ctx("compensation_network"))  # baseline fires

    for net in spec["nets"]:
        if net["name"] == "COMP_RC":
            # SR-582: use a pad NOT already on another net (U1.3 is VIN's, and
            # parse_spec now refuses a pad declared on two nets). U1.5 is a
            # free SOIC-8 pad — same degree-3 mid node, no short.
            net["nodes"] = net["nodes"] + [["U1", "5"]]   # now degree 3
    circuit = parse_spec(spec, strict=False)
    parts = {p.ref: p for p in circuit.parts}
    ctx = TemplateContext(
        circuit=circuit, catalog=None, part_at=parts,
        pin_world=lambda r, p: None,
        symbol_of=lambda r: parts[r].symbol if r in parts else None,
        use_compensation_network=True)
    assert _prim().detect(ctx) == [], (
        "a degree-3 mid node is an rc_lowpass, not a compensation network")


# ---------------------------------------------------------------------------
# arbitration vs rc_lowpass — the reason this motif exists before SR-407 step 4
# ---------------------------------------------------------------------------

def test_the_two_motifs_are_disjoint_on_the_toy_fixture():
    """The toy carries BOTH shapes: a real COMP network (R1/C1) and a genuine
    anti-alias RC on the sense path (R2/C2). Each motif must take exactly its own."""
    comp_refs = {r for m in _prim().detect(_spec_ctx("compensation_network"))
                 for r in m.member_refs}
    rc_refs = {r for m in _rc_lowpass().detect(_spec_ctx("compensation_network"))
               for r in m.member_refs}
    assert comp_refs == {"R1", "C1"}, comp_refs
    assert rc_refs == {"R2", "C2"}, rc_refs
    assert not (comp_refs & rc_refs), "the two motifs claimed the same parts"


@pytest.mark.parametrize("fx", sorted(EXPECTED))
def test_rc_lowpass_declines_every_corpus_comp_network(fx):
    """The reciprocal guard, on the real fixtures. This must hold even though
    rc_lowpass is currently symbol-gated and largely inert on these boards — the
    guard is what keeps it true after SR-407 step 4 widens the seam."""
    claimed = {r for m in _rc_lowpass().detect(_spec_ctx(fx)) for r in m.member_refs}
    comp_parts = {p for _n, r, c in EXPECTED[fx] for p in (r, c)}
    overlap = claimed & comp_parts
    assert not overlap, f"{fx}: rc_lowpass claimed COMP parts {sorted(overlap)}"


def test_arbitration_does_not_depend_on_registration_order():
    """SR-405: 'Do not repeat the registration-order fix.' Both recognizers are pure
    functions of the context, so running them in either order must give identical
    results — asserted rather than assumed, because order-dependence is exactly
    how the rc_lowpass/opamp_sallen_key coupling went wrong."""
    ctx_a = _spec_ctx("compensation_network")
    ctx_b = _spec_ctx("compensation_network")

    comp_first = sorted(sorted(m.member_refs) for m in _prim().detect(ctx_a))
    rc_second = sorted(sorted(m.member_refs) for m in _rc_lowpass().detect(ctx_a))

    rc_first = sorted(sorted(m.member_refs) for m in _rc_lowpass().detect(ctx_b))
    comp_second = sorted(sorted(m.member_refs) for m in _prim().detect(ctx_b))

    assert comp_first == comp_second, "compensation_network is order-dependent"
    assert rc_second == rc_first, "rc_lowpass is order-dependent"


def test_rc_lowpass_still_claims_a_genuine_antialias_rc():
    """The guard must not be bought by gutting rc_lowpass: its own fixture, whose
    mid node has a downstream consumer, still matches."""
    claimed = {r for m in _rc_lowpass().detect(_spec_ctx("rc_lowpass"))
               for r in m.member_refs}
    assert claimed == {"R1", "C1"}, claimed


# ---------------------------------------------------------------------------
# emit
# ---------------------------------------------------------------------------

def test_emit_draws_a_column_and_claims_only_its_own_nets():
    ctx = _placed_ctx("compensation_network")
    matches = _prim().detect(ctx)
    assert len(matches) == 1
    layout = _prim().emit(matches[0], ctx)

    assert set(layout.placed_parts) == {"R1", "C1"}
    # A column: the two bodies share an axis, and Cc is FURTHER FROM THE TAP than
    # Rc along it. The invariant is the ORDER (tap -> Rc -> Cc), not an absolute
    # downward direction: the corridor search (SR-419) may run the column upward
    # when the downward corridor is occupied, and it prefers down precisely so
    # that stays the common case. Asserting "cy > ry" would forbid the fallback
    # that clears the lethal.
    (rx, ry), _ = layout.placed_parts["R1"]
    (cx, cy), _ = layout.placed_parts["C1"]
    assert rx == cx or ry == cy, "Rc and Cc must share a column axis"
    anchor = ctx.pin_world(matches[0].meta["ic_ref"], matches[0].meta["ic_pad"])
    d = lambda p: abs(p[0] - anchor[0]) + abs(p[1] - anchor[1])
    assert d((cx, cy)) > d((rx, ry)), "Cc must sit beyond Rc along the column"

    # NEVER claims GND — that belongs to the power-symbol router (decoupler.py
    # precedent); claiming a rail regresses ERC power_pin_not_driven.
    assert layout.handled_nets == frozenset({"COMP", "COMP_RC"})
    assert "GND" not in layout.handled_nets


def test_emit_draws_no_degenerate_wires():
    """At a flat column pitch the facing pads coincide and the R->C wire collapses
    to zero length — harmless electrically, but it feeds the wire-hygiene and
    overlap detectors a segment with no direction."""
    ctx = _placed_ctx("compensation_network")
    layout = _prim().emit(_prim().detect(ctx)[0], ctx)
    assert layout.wires, "expected the tap + column wires"
    for w in layout.wires:
        assert w.a != w.b, f"degenerate wire at {w.a} on {w.net}"

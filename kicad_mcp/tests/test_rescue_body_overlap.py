"""SR-325 — rescue levers for ``power_glyph_on_body`` and ``wire_on_body``.

The SR-102 legibility-rescue ladder had a lever for four defect kinds but none for
these two LETHAL body-overlap kinds, so when the generic fallback shipped one it went
out uncorrected. This adds:

  * ``power_glyph_avoid_body_overlap`` → ``refine_power_glyphs(avoid_body_overlap=True)``
    (sibling of the pierce / destack objectives): relocate a power glyph off a FOREIGN
    body. LETHAL kind under ``detect_overlay_short`` (POWER_GLYPH_ON_BODY), counted +
    gated KIND-HONESTLY like the destack.
  * ``derake_body_ride`` → the same ``derake_uncross`` convert-to-labels machinery,
    applied to ``wire_on_body`` (a wire trunk riding a body edge). That kind is invisible
    to the boundary scorer (its 0.3 mm-inset interior test misses edge-rides), so it is
    measured off ``detect_wire_hygiene``.

Both are wired into ``registry._LEGIBILITY_RESCUE_LADDER`` under the universal
acceptance contract (strict tier drop, ``_override_holds``, netlist partition unchanged).

The tests pin the CONTRACT and the lever mechanism, not exact magnitudes (so they
survive cost-weight / placement tuning).
"""
from __future__ import annotations

import copy

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd import registry as R
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec
from kicad_mcp.authoring.sch_gd.verification.legibility_floor import (
    KIND_TIER, LEGIBILITY_KINDS, RESCUE_KINDS, tier_lex)

_PGOB = "power_glyph_on_body"
_WOB = "wire_on_body"


# --------------------------------------------------------------------------
# Enrollment / ladder wiring — pure, fast.
# --------------------------------------------------------------------------

def test_kind_enrollment():
    # Both new kinds are LETHAL-tiered so tier_lex scores them for the rescue gate...
    assert KIND_TIER[_PGOB] == "lethal"
    assert KIND_TIER[_WOB] == "lethal"
    # ...enrolled in the rescue's broader set...
    assert {_PGOB, _WOB} <= set(RESCUE_KINDS)
    # ...but deliberately NOT in the floor set (the floor baseline must stay byte-stable).
    assert _PGOB not in LEGIBILITY_KINDS
    assert _WOB not in LEGIBILITY_KINDS
    # The floor invariant still holds (every floor kind has a tier).
    assert set(LEGIBILITY_KINDS) <= set(KIND_TIER)


def test_ladder_has_both_body_overlap_rungs():
    rungs = {flag: kinds for kinds, flag in R._LEGIBILITY_RESCUE_LADDER}
    assert "power_glyph_avoid_body_overlap" in rungs
    assert rungs["power_glyph_avoid_body_overlap"] == frozenset({_PGOB})
    assert "derake_body_ride" in rungs
    assert rungs["derake_body_ride"] == frozenset({_WOB})


# --------------------------------------------------------------------------
# Lever A — power_glyph_on_body via refine_power_glyphs(avoid_body_overlap).
#
# The engine's placer HARD-avoids bodies and serialize's relocate_crossing_stubs
# fixes small overlaps, so power_glyph_on_body is not shippable through the pipeline
# on the corpus (it is a rare, out-of-corpus fallback artifact — the issue's 34-part
# board). We construct it on the descent's OWN in-memory lens (score_pool, the exact
# oracle refine_power_glyphs gates on): relocate a GND glyph onto a FOREIGN passive
# body. The base honest-cost descent (OFF) is BLIND to the body overlap (it is an
# overlay short, not in the detect_net_merge cost), so it leaves it; the lever (ON)
# folds it into the objective and clears it.
# --------------------------------------------------------------------------

def _pgob_mem(res):
    from kicad_mcp.authoring.sch.boundary_score import score_pool
    from kicad_mcp.authoring.sch.obstacle_pool_from_geometry import (
        build_pool_from_geometry)
    pool = build_pool_from_geometry(res.geometry, res.parts, res.catalog,
                                    driven_power_nets=res.driven_power_nets)
    sc = score_pool(pool, detect_net_merge=True, detect_wire_over_pin_stub=True,
                    detect_wire_body_lethal=True, detect_overlay_short=True,
                    detect_annotation_stack=True)
    return (sum(1 for v in sc.all() if v.kind.value == _PGOB), sc.lex_tuple())


def _perturb_glyph_onto_foreign_body(res, circuit):
    """Relocate a power glyph's sym_at onto a FOREIGN part body center; return the
    (net, ref) used, or None if no foreign body exists."""
    from kicad_mcp.authoring.sch.geometry import body_world_bbox
    from kicad_mcp.authoring.sch_gd._util import _lib_id
    net_refs = {n.name: {r for r, _ in n.nodes} for n in circuit.nets}
    for ps in res.geometry.power_symbols:
        for ref, part in res.parts.items():
            if ref in net_refs.get(ps.net, set()):
                continue  # not foreign to the glyph's net
            try:
                bb = body_world_bbox(part, _lib_id(part), res.catalog)
            except Exception:
                continue
            ctr = ((bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0)
            ps.sym_at = ctr
            ps.stub = [ps.at, ctr]
            return ps.net, ref
    return None


def test_lever_a_clears_power_glyph_on_body():
    """The lever clears every ``power_glyph_on_body`` the perturbation created.

    ⚠ THE TWO POST-LEVER ASSERTIONS ARE NOT BELT-AND-BRACES. **The count
    assertion guards the FRAME; the counter assertion guards the LEVER.** Do not
    "simplify" this by dropping either — each catches a sabotage the other
    misses, measured (SR-901):

      * dead perturbation (a no-op that still returns non-``None``) — caught by
        ``n0 > n_base`` alone. The pre-SR-901 ``n0 >= 1`` sailed through it.
      * lever disabled (``avoid_body_overlap=False`` in the ON arm) —
        ``n_on <= n_base`` **PASSES**, because the pierce-blind base descent
        incidentally relocates the perturbed glyphs anyway. That is exactly the
        geometry-dependent flakiness SR-399 already cleaned out of this test once.
        Only ``rep["body_after"] == n_base`` — the descent's OWN counter —
        catches it.

    So: a defect count over the scored frame can be moved by any cost-landscape
    change and cannot testify about the lever; the descent's report can. Keep
    both, and if you re-anchor this test, re-run the sabotages rather than
    trusting that it still fails when it should.
    """
    from kicad_mcp.authoring.sch_gd.layer1_geometry.power_glyph_refine import (
        refine_power_glyphs)
    spec = load_spec("indicator_not_anchored")
    circuit = parse_spec(spec, strict=False)
    res = _run_once(spec)
    # SR-901: measure the fixture's OWN standing body-overlap count BEFORE
    # perturbing. It used to be 0, so "the lever clears what the perturbation
    # made" and "the frame ends at zero" were the same assertion. SR-855 (the SR-823
    # indicator LED polarity fix) flipped D1 in the spec — re-anchoring
    # test_pierce_clear_126 and test_sch_gd_scorecard but missing THIS file,
    # which uses the same fixture — and the BARE ``_run_once`` frame this test
    # scores now carries one standing
    # ``power_symbol 'GND' overlaps body 'Device:LED' (4.71 mm2)`` that the
    # perturbation did not create and the lever is not asked to clear.
    #
    # This is a BARE-frame artifact only: the SHIPPED emit (recorded combo
    # {decap_anchor, port_labels, power_avoid_wires, power_glyph_avoid_pierce})
    # scores (0, 0, 5, 2) — no user receives it, and
    # ``test_corpus_lethal_hard_floor[indicator_not_anchored]`` is green. So the
    # right move is to anchor the control on the DELTA the lever owns, not to
    # demand a zero the fixture no longer starts near.
    n_base, _lex_base = _pgob_mem(res)
    where = _perturb_glyph_onto_foreign_body(res, circuit)
    assert where is not None, "fixture has no foreign body to perturb onto"
    n0, lex0 = _pgob_mem(res)
    # The control must stay LIVE (the SR-824 lesson: a control that stops
    # exercising its lever reads green while proving nothing). It is not enough
    # that the frame HAS an overlap — the perturbation must have ADDED one.
    assert n0 > n_base, (
        f"perturbation did not ADD a power_glyph_on_body ({n_base}->{n0} at "
        f"{where}) — the control is dead; re-anchor it on a body the glyph "
        f"placer does not already avoid")

    # OFF: the base cost descent's OBJECTIVE is blind to the body overlap — its
    # vector is pinned to (0,0,0) (power_glyph_refine.py:158).
    #
    # SR-399: this used to assert the overlap SURVIVED the OFF arm (n_off >= 1).
    # That is a geometry-dependent control, not a statement about the lever, and
    # SR-126(c)'s lateral-relocation fallback (power_glyph_refine.py:694-732,
    # default-on, a genuine +2-pierce improvement) shifts this fixture's GND glyph
    # one grid — which changes the cost landscape enough that the pierce-blind
    # descent now incidentally relocates the perturbed glyph too. Two other
    # perturbations (nearest-body, and cost-neutral move-the-body-onto-the-glyph)
    # also get cleared by the OFF arm, so the old premise was never robust — it was
    # incidentally true of the old geometry. Assert what is actually deterministic
    # and what the lever's marginal value really rests on: the base descent does
    # not COUNT the overlap.
    res_off = copy.deepcopy(res)
    rep_off = refine_power_glyphs(res_off.geometry, res_off.parts, res_off.catalog,
                                  driven_power_nets=res_off.driven_power_nets,
                                  avoid_body_overlap=False)
    assert rep_off["body_before"] == 0 and rep_off["body_after"] == 0, (
        "the base descent must not COUNT the body overlap — if it does, the "
        f"lever's marginal value is unproven ({rep_off})")

    # ON: the lever folds it into the objective and clears it, tier not raised.
    res_on = copy.deepcopy(res)
    rep = refine_power_glyphs(res_on.geometry, res_on.parts, res_on.catalog,
                              driven_power_nets=res_on.driven_power_nets,
                              avoid_body_overlap=True)
    n_on, lex_on = _pgob_mem(res_on)
    # Every overlap the perturbation ADDED is gone — the frame comes all the way
    # back to the fixture's own standing count. With ``n_base == 0`` (the pre-SR-855
    # geometry) this is the original ``n_on == 0``; it does not weaken to "fewer".
    assert n_on <= n_base, (
        f"lever did not clear the perturbation's power_glyph_on_body: "
        f"base {n_base}, perturbed {n0}, after lever {n_on}")
    assert rep["body_before"] >= 1 and rep["body_after"] == n_base, (
        f"the descent's own counter must land back on the standing "
        f"{n_base} (report {rep})")
    assert lex_on[0] <= lex0[0], f"lethal rose {lex0}->{lex_on}"
    assert lex_on[1] <= lex0[1], f"HARD rose {lex0}->{lex_on}"
    assert lex_on[2] <= lex0[2], f"SOFT rose {lex0}->{lex_on}"


def test_lever_a_off_is_byte_identical_default():
    """With avoid_body_overlap OFF (and no other objective flag), the descent is the
    pure cost descent — byte-identical to the shipped behaviour (regression safety)."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry.power_glyph_refine import (
        refine_power_glyphs)
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    spec = load_spec("indicator_not_anchored")
    base = _run_once(spec)
    r_a = copy.deepcopy(base)
    r_b = copy.deepcopy(base)
    refine_power_glyphs(r_a.geometry, r_a.parts, r_a.catalog,
                        driven_power_nets=r_a.driven_power_nets)
    refine_power_glyphs(r_b.geometry, r_b.parts, r_b.catalog,
                        driven_power_nets=r_b.driven_power_nets,
                        avoid_body_overlap=False)
    txt_a = serialize(r_a.geometry, r_a.parts, r_a.catalog,
                      driven_power_nets=r_a.driven_power_nets)
    txt_b = serialize(r_b.geometry, r_b.parts, r_b.catalog,
                      driven_power_nets=r_b.driven_power_nets)
    assert txt_a == txt_b


# --------------------------------------------------------------------------
# Lever B — wire_on_body via the derake_body_ride convert machinery.
# Real corpus carriers ship wire_on_body at the raw fallback combo {}.
# --------------------------------------------------------------------------

def _wire_on_body(res):
    import tempfile
    from pathlib import Path
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_hygiene import (
        detect_wire_hygiene)
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "m.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                          hide_placeholder_pin_numbers=True,
                          driven_power_nets=getattr(res, "driven_power_nets", None))
        return getattr(detect_wire_hygiene(out), "wire_on_body", 0)


@pytest.mark.slow
@pytest.mark.parametrize("fx", ["tlv70033", "mosfet_gate_drive"])
def test_lever_b_derake_clears_wire_on_body(fx):
    from kicad_mcp.authoring.sch_gd.verification import netlist as NL
    spec = load_spec(fx)
    base = _run_once(spec)                       # raw fallback combo {}
    base_wob = _wire_on_body(base)
    if base_wob == 0:
        pytest.skip(f"{fx} no longer ships wire_on_body at the fallback combo")
    lev = _run_once(spec, derake_body_ride=True)
    lev_wob = _wire_on_body(lev)
    assert lev_wob < base_wob, f"derake_body_ride did not drop wire_on_body: {base_wob}->{lev_wob}"
    # netlist partition preserved (the convert-to-labels contract).
    assert NL.compare(NL.emitted_netlist_inprocess(lev, spec),
                      NL.spec_netlist(spec))[0], "derake changed the netlist partition"


# --------------------------------------------------------------------------
# Rescue no-worsen contract on a body-overlap carrier (mirrors test_legibility_rescue).
# --------------------------------------------------------------------------

@pytest.mark.slow
@pytest.mark.parametrize("fx", ["tlv70033", "mosfet_gate_drive", "indicator_not_anchored"])
def test_rescue_never_worsens_body_carrier(fx):
    spec = load_spec(fx)
    circuit = parse_spec(spec, strict=False)
    combo = R.select_lever_combo_registry(spec)
    res = _run_once(spec, **combo)
    before = R._final_frame_legibility(res, circuit)
    assert before is not None
    combo2, res2 = R.rescue_levers(spec, combo, res)
    after = R._final_frame_legibility(res2, circuit)
    assert after is not None
    assert tier_lex(after) <= tier_lex(before), (
        f"{fx}: rescue worsened tier {tier_lex(before)} -> {tier_lex(after)}")
    if combo2 != combo:
        assert set(combo).issubset(combo2), "rescue must only ADD lever flags"
        assert tier_lex(after) < tier_lex(before), "combo changed without strict tier drop"
        assert R._netlist_preserved(res2, spec), "rescued build changed netlist partition"

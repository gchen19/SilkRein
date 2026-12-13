"""SR-770 — the registry fold's CORRECTNESS floor: a lever candidate may never
change the netlist partition.

Every other dimension ``Lever.accept`` consults is a LEGIBILITY preference — a
lex tuple, an overlay count, a wire-on-family total. None of them can see a
candidate that draws a prettier sheet by simply not connecting something, and on
``tlv70033`` that is exactly what happened: the ``comb_planner`` candidate splits
R1.1 (the 100 k EN pull-up) off the {C1.1, R1.1, U1.1} VIN net, and every scorer
read it as an improvement (ship-frame lex ``(0,0,0,3)`` -> ``(0,0,0,1)``) because
the "defects" it cleared were the wires it deleted.

Confirmed on the AUTHORITATIVE oracle, not just the in-process harness:
``kicad-cli sch export netlist`` reports 5 nets for the ``comb_planner`` emit vs
4 for the ``connector_ic_compact`` emit, with ``R1.1`` alone in its own net.
**ERC is silent on it** (a single-pin labelled net is not an ERC error), so ERC
was never going to catch this class — the partition compare is the gate.

``rescue_levers`` has checked ``_netlist_preserved`` on its own candidates since
SR-102. The registry fold never did.
"""
from __future__ import annotations

import json

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd import registry as R
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.sch_gd.verification import netlist as NL
from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec
from tests.util.rebind import rebind_everywhere

# The SR-770 carrier: on tlv70033 this candidate splits R1.1 (the 100 k EN
# pull-up) off the {C1.1, R1.1, U1.1} VIN net, and reads BETTER to every
# legibility scorer for doing it. Still true — see the premise test below.
SPLITTING = {"comb_planner": True, "port_labels": True}
NETLIST_OK = {"connector_ic_compact": True, "port_labels": True}


def _netlist_ok(spec, combo) -> bool:
    res = cached_run_once(spec, combo)
    return NL.compare(NL.emitted_netlist_inprocess(res, spec),
                      NL.spec_netlist(spec))[0]


# --- the three-valued measurement ------------------------------------------

def test_unmeasurable_is_none_not_false():
    """``Lever.accept`` rejects only on a MEASURED partition change. If an
    unmeasurable build collapsed to ``False`` here, one harness exception would
    silently decline every lever on that fixture and re-pick it — a blind
    oracle. The rescue's ``_netlist_preserved`` keeps the opposite default
    because it only ever ADDS onto an already-shipping pick."""
    assert R._netlist_preserved_or_unknown(object(), {}) is None
    assert R._netlist_preserved(object(), {}) is False


# --- the carrier ------------------------------------------------------------

# NOT `slow` (SR-1469). These drive the auto-select sweep, which is what this
# repo's `slow` convention marks — but the whole FILE is ~19 s, and the marker
# was not a cost annotation, it was a hiding place: `slow` keeps
# a test out of every PR lane, so the only lane that ran these was the nightly
# slow tier, which was cancelled at its cap every night until SR-1393.
#
# MEASURED consequence (SR-1435): `test_the_floor_is_the_only_thing_rejecting_
# the_splitting_candidate` went red on 2026-08-20 and nobody saw it for two and
# a half weeks, because a cancelled job emits no summary — the verdicts streamed
# past unread every night.
#
# And it did not have to be that way: `ci_affected.py` maps a `registry.py`
# change onto this file, verified against `0d0f9de6` — the very commit (SR-954)
# that moved the pick and broke the sibling SR-770 gate. Unmarked, that PR's own
# smoke lane would have run these and caught it on the spot.
#
# Re-mark only on a MEASURED cost, and say the number — the FILE total, not a
# per-test one. Per-test durations here are an `emit_cache` warming artifact:
# across two runs of the same 10 tests `test_tlv70033_selects_its_netlist_
# correct_recorded_combo` read 3.06 s then 16.46 s while the floor test read
# 10.40 s then 0.79 s, because the cost lands on whichever test builds first.
# Both files together: ~30 s.
def test_comb_planner_candidate_on_tlv70033_really_splits_the_net():
    """The premise. If this ever goes green the fixture stopped carrying the
    defect and the selection test below is no longer discriminating."""
    spec = load_spec("tlv70033")
    assert not _netlist_ok(spec, {"comb_planner": True, "port_labels": True}), (
        "tlv70033's comb_planner candidate no longer splits R1.1 — re-read SR-770 "
        "before deleting this test")
    assert _netlist_ok(spec, {"connector_ic_compact": True, "port_labels": True})


def test_the_floor_is_the_only_thing_rejecting_the_splitting_candidate(monkeypatch):
    """A/B at ``Lever.accept`` — the exact decision point: every legibility gate
    in ``accept`` (improvement, the guard's whole dimension set, the SR-734 and
    SR-954 final-frame lenses) ACCEPTS the connection-deleting candidate. Only the
    floor rejects it. That is what "load-bearing, not belt-and-braces" means,
    and it is now asserted rather than inferred.

    THIS TEST USED TO GO THROUGH THE FOLD (SR-1435). It neutralised the floor and
    asserted the fold walked back into the ``comb_planner`` pick. That was a
    true statement about a fold whose argmax has since moved: `0d0f9de6` (SR-954,
    "judge the port_labels decline on the ship frame") added the soft
    final-frame lens above, which changed which candidates survive the guard and
    therefore which one the fold ends on. Since 2026-08-20 the unguarded pick is
    ``{connection_aware_orient, port_labels, connector_ic_compact}`` — netlist
    -correct, so the A/B lost its subject and the test read "premise gone".

    The premise was never gone. A measured sweep of the corpus (89 of 104
    fixtures; 15 over a 150 s budget) found ZERO fixtures whose unguarded FOLD
    reaches a splitting pick — so re-pointing this at another fixture was not
    available, and would have been the wrong repair anyway. The defect is still
    right here, one level down:

        comb_planner candidate    netlist preserved False   ship lex (0,0,0,1)
        connector_ic_compact      netlist preserved True    ship lex (0,0,0,3)

    The splitting candidate is STILL strictly better to every legibility
    scorer — the original SR-770 numbers, reproduced today. What changed is only
    that the fold no longer happens to walk into it, which is a property of the
    fold's argmax and not of the floor. Testing the claim where the claim lives
    makes this gate independent of that.
    """
    spec = load_spec("tlv70033")
    circuit = parse_spec(spec, strict=False)
    ctx = R._Ctx(spec, circuit, {p.ref: p for p in circuit.parts})
    key = R._spec_key(spec)

    # Built exactly as the fold builds them, so this is the real decision.
    cand = R._budgeted_build(spec, circuit, SPLITTING, key, None)
    chosen = R._budgeted_build(spec, circuit, NETLIST_OK, key, None)
    assert cand is not None and chosen is not None, "candidate build failed"
    lever = next(lv for lv in R.LEVERS if lv.name == "comb_planner")

    assert lever.accept(ctx, cand, chosen) is False, (
        "the floor did not reject a candidate that deletes a connection — "
        "re-read SR-770")

    rebind_everywhere(monkeypatch, R, "_netlist_preserved_or_unknown", lambda res, spec: True)
    assert lever.accept(ctx, cand, chosen) is True, (
        "premise gone: with the floor neutralised some OTHER predicate in "
        "Lever.accept now rejects the splitting candidate, so the floor is no "
        "longer the only thing standing between the fold and a deleted "
        "connection. That is good news, but this gate no longer measures SR-770 "
        "— find which predicate caught it and re-point this test at it.")


def test_tlv70033_selects_its_netlist_correct_recorded_combo():
    """End to end: with the floor in place the production pick is the recorded
    combo golden again, and what it ships is netlist-correct."""
    fx = "tlv70033"
    R._REGISTRY_COMBO_CACHE.clear()
    R._RESCUE_COMBO_CACHE.clear()
    recorded = json.loads(
        (golden.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    live = golden.select_combo(fx)
    assert live == recorded, f"live={live!r} recorded={recorded!r}"
    assert _netlist_ok(load_spec(fx), live)


@pytest.mark.parametrize("fx", ["mcu_quad_decoupling", "lm2662"])
def test_the_legitimate_comb_carriers_are_unchanged(fx):
    """The floor must reject ONLY partition-breaking candidates. These are the
    fixtures whose recorded combo genuinely carries ``comb_planner``; they stay
    netlist-clean and keep their recorded pick."""
    spec = load_spec(fx)
    recorded = json.loads(
        (golden.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    assert _netlist_ok(spec, recorded)

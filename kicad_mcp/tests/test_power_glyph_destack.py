"""SR-280 — the opt-in ``power_glyph_destack`` lever (default OFF).

``_run_once(power_glyph_destack=True)`` extends the last-actor
``refine_power_glyphs`` descent to also minimise
``inter_net_power_symbol_overlap`` — a GND glyph drawn on a foreign rail's
glyph, which reads as the two rails bonded while ERC stays silent (the glyphs
overlap in bbox, not at a shared anchor). Full lexicographic objective
``((stack, pierce), honest_cost)``; the final-serialized-frame guard in
``glue._run_once`` (measured at the TRUE shipping lens: paper="auto" +
diagnose) reverts the whole pass unless the EMITTED stack count strictly
drops under the per-tier lexicographic ratchet — the RAW (lethal, hard, soft)
tuple no worse (a HARD rise BOUGHT by the lethal drop is allowed; user
decision 2026-06-29), no OTHER lethal rising, no faithful visual short rising.

KIND-HONEST gate (the load-bearing subtlety, measured on four_sided_chip): the
stack kind is itself LETHAL under ``detect_overlay_short`` / diagnose, so a
count-level lethal gate lets the descent TRADE the stack for a different
lethal at zero net count — the first cut of this lever cleared the stack by
parking the glyph's stub across a foreign pin (``wire_through_foreign_pin``).
Both the descent gate and the emit guard therefore exclude the objective's own
kind from the lethal slot, so the gate reads "no OTHER lethal may rise".

Test vehicles are ``mcu_quad_decoupling`` and ``four_sided_chip`` — real corpus
fixtures driven under an EXPLICITLY PINNED lever combo (``_CARRIER_COMBOS``),
plus a stack-free no-win fixture pinning the wholesale-revert contract.

Why pinned and not the recorded combo golden (SR-280 fold-in, 2026-07-20): these
tests used to derive their base build from ``<fx>.combo.json``, which couples a
LEVER-MECHANISM test to whatever the SELECTOR happens to pick. Selection kept
improving out from under them — the SR-245/SR-247 serializer rework spread
mcu_quad's bridge-decap glyphs apart (4 stacks -> 0), and folding
``INTER_NET_POWER_SYMBOL_OVERLAP`` into ``OVERLAY_SHORT_KINDS`` let the selector
avoid four_sided's last stack outright — so the base went stack-free and the
control ``assert bstack > 0`` tripped on an IMPROVEMENT. Measured corpus-wide
2026-07-20: ZERO of 64 fixtures still carry a stack at their live selection
frame, so there is no "better carrier" to re-home onto; the defect only exists
under a deliberately chosen combo. Pinning states that honestly — these
fixtures exercise the LEVER, they are not a claim that production still needs
it. The production claim lives in
``test_sch_gd_power_symbol_overlap_floor`` (shipped lens, must be 0) and in
``test_shipped_emit_carries_no_stack`` below.

Contract asserted (not exact magnitudes, so it survives cost-weight tuning).
"""
from __future__ import annotations

import json
import tempfile
from collections import Counter
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.serialize import serialize, serialize_to_file
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec

_STACK = "inter_net_power_symbol_overlap"


# PINNED carrier combos — the lever's test vehicles. NOT the recorded combo
# goldens (see the module docstring): each is a combo under which the fixture
# still genuinely carries the cross-net glyph stack this lever clears, measured
# 2026-07-20. Re-measure with scratchpad probes if a rework clears these too;
# a fixture that stops carrying needs a NEW pinned combo, never a weakened
# assertion.
#   four_sided_chip      {port_labels}   -> 1 stack  (was also the selector's
#                                           pick until the SR-280 fold-in)
#   mcu_quad_decoupling  {decap_anchor}  -> 3 stacks (its recorded combo
#                                           {comb_planner, port_labels} reads 0
#                                           since the SR-245/SR-247 rework)
_CARRIER_COMBOS = {
    "four_sided_chip": {"port_labels": True},
    "mcu_quad_decoupling": {"decap_anchor": True},
}


def _combo(fx: str) -> dict:
    return json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]


def _carrier_combo(fx: str) -> dict:
    return dict(_CARRIER_COMBOS[fx])


def _measure(res, spec):
    """(lex, per-(tier,kind) Counter, stack count) of the TRUE emitted frame —
    the guard's own lens (diagnose, all detectors ON)."""
    circuit = parse_spec(spec, strict=False)
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "t.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                          hide_placeholder_pin_numbers=True,
                          driven_power_nets=res.driven_power_nets)
        d = diagnose(out, circuit)
    kinds = Counter((v.get("tier"), v.get("kind"))
                    for v in d.get("violations", []))
    stack = sum(n for (t, k), n in kinds.items() if k == _STACK)
    return tuple(d.get("lex", ())), kinds, stack


def _emit_text(res) -> str:
    """The public serialized artifact text, for byte-identity comparisons."""
    return serialize(res.geometry, res.parts, res.catalog, center_on_page=True,
                     relocate_crossing_stubs=True,
                     driven_power_nets=res.driven_power_nets)


def _visual_shorts(res, spec) -> tuple[int, int]:
    """Faithful (overlay, crossing) visual-short counts — the exact
    ``_serialized_visual`` / ``_override_holds`` lens (detect_overlay_short
    WITHOUT detect_glyph_pierce, driven-power emission)."""
    from kicad_mcp.authoring.sch.boundary_score import (
        score_schematic, visual_short_counts)
    circuit = parse_spec(spec, strict=False)
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "v.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, out,
                          driven_power_nets=res.driven_power_nets)
        sc = score_schematic(out, spec=circuit, detect_net_merge=True,
                             detect_overlay_short=True)
    return visual_short_counts(sc)


@pytest.fixture(scope="module")
def four_sided():
    spec = load_spec("four_sided_chip")
    combo = _carrier_combo("four_sided_chip")
    base = _run_once(load_spec("four_sided_chip"), **combo)
    lever = _run_once(load_spec("four_sided_chip"),
                      **{**combo, "power_glyph_destack": True})
    return spec, combo, base, lever


@pytest.fixture(scope="module")
def mcu_quad():
    spec = load_spec("mcu_quad_decoupling")
    combo = _carrier_combo("mcu_quad_decoupling")
    base = _run_once(load_spec("mcu_quad_decoupling"), **combo)
    lever = _run_once(load_spec("mcu_quad_decoupling"),
                      **{**combo, "power_glyph_destack": True})
    return spec, combo, base, lever


def test_lever_clears_stack_kind_honestly_on_four_sided_chip(four_sided):
    """(a) The lever strictly drops the emitted stack count AND no OTHER lethal
    kind rises (the wire_through_foreign_pin trade is rejected, not laundered),
    AND the raw tier tuple is lexicographically no worse — scored on the FINAL
    serialized frame.

    Ratchet form (2026-07-20): this asserted a FLAT ``HARD must not rise``,
    which contradicted both the module docstring's recorded contract ("a HARD
    rise BOUGHT by the lethal drop is allowed; user decision 2026-06-29") and
    the sibling mcu_quad test (c), which has always used the lexicographic
    form. The flat form is why this test sat deselected on main. Measured on
    the pinned carrier: (1,0,2,8) -> (0,2,1,2) — the LETHAL rail-to-rail short
    and 6 cosmetics clear, 2 HARDs arrive. That is the trade the 2026-06-29
    decision sanctioned, so the assertion is aligned with (c) rather than the
    fixture weakened. A HARD rise with NO lethal drop still fails (the tuple
    compare catches it)."""
    spec, _combo_, base, lever = four_sided
    blex, bkinds, bstack = _measure(base, spec)
    llex, lkinds, lstack = _measure(lever, spec)

    assert bstack > 0, (
        "four_sided_chip no longer carries a cross-net glyph stack under the "
        f"PINNED carrier combo {_CARRIER_COMBOS['four_sided_chip']} — re-measure "
        "and pin a combo that still carries (see the module docstring); never "
        "weaken this control")
    assert lstack < bstack, f"lever did not drop the stack: {bstack}->{lstack}"
    # Kind-honest: lethal count EXCLUDING the objective kind must not rise.
    b_lethal_excl = blex[0] - bstack
    l_lethal_excl = llex[0] - lstack
    assert l_lethal_excl <= b_lethal_excl, (
        f"lever traded the stack for another lethal: "
        f"non-stack lethals {b_lethal_excl}->{l_lethal_excl} "
        f"(base {dict(bkinds)}, lever {dict(lkinds)})")
    assert tuple(llex[:3]) <= tuple(blex[:3]), (
        f"raw tier tuple worsened: {blex}->{llex}")
    # The four_sided trap, regression-pinned: with detect_glyph_pierce ON the
    # classifier files a FOREIGN wire through a glyph body as HARD
    # wire_through_own_power_body, so the diagnose lens alone cannot see a
    # LETHAL wire_over_power_glyph the descent may have parked under a routed
    # wire. The faithful visual-short lens (the selector's monotone guard)
    # must not rise, or the rescue rung would veto the adoption anyway.
    bvis = _visual_shorts(base, spec)
    lvis = _visual_shorts(lever, spec)
    assert all(l <= b for l, b in zip(lvis, bvis)), (
        f"lever raised a faithful visual short: {bvis}->{lvis}")


def test_default_off_byte_identical_and_lever_fires(four_sided):
    """(b) Default OFF is byte-identical to the flag explicitly False (no leak
    into the default path), and the lever ON genuinely fires (emitted bytes
    differ) — the drop above is a real move, not a measurement artifact."""
    spec, combo, base, lever = four_sided
    off = _run_once(load_spec("four_sided_chip"),
                    **{**combo, "power_glyph_destack": False})
    assert _emit_text(base) == _emit_text(off), (
        "power_glyph_destack=False perturbed the default emit")
    assert _emit_text(lever) != _emit_text(base), (
        "lever ON did not change the emit — it silently no-op'd")


def test_rescue_ladder_engages_the_rung_on_a_carrying_frame(four_sided):
    """(d) SR-280 enrollment: handed a build whose final frame CARRIES the stack,
    the rescue ladder engages the destack rung — the kind is in
    LEGIBILITY_KINDS (lethal) so the ladder can SEE it, the rung is keyed on
    it, and the full adoption guard stack (strict tier drop, _override_holds,
    netlist preserved) passes, clearing the stack.

    Entry point changed 2026-07-20 (SR-280 fold-in): this used to drive
    ``select_lever_combo_registry`` and assert the rung fires on whatever
    PRODUCTION picks. Once INTER_NET_POWER_SYMBOL_OVERLAP joined
    OVERLAY_SHORT_KINDS the selector AVOIDS four_sided's stack outright
    (combo {port_labels} -> {connection_aware_orient, decap_power_hop,
    port_labels}, selection-frame stack 1 -> 0), so the rescue correctly does
    not fire and the old assertion inverted: it demanded that production still
    need repairing. Prevention beating repair is the goal, not a regression, so
    the rung's MECHANISM is now driven from the pinned carrier frame and the
    production claim is asserted separately below.

    TRAP: ``rescue_levers`` memoises on ``_spec_key(spec)`` ALONE, ignoring the
    combo passed in — a second call for the same spec returns the FIRST call's
    answer. Clear the cache or this test silently measures another arm."""
    from kicad_mcp.authoring.sch_gd import registry as reg
    from kicad_mcp.authoring.sch_gd.registry import rescue_levers

    spec, sel, base, _lever = four_sided
    _b_lex, _bk, bstack = _measure(base, spec)
    assert bstack > 0, "pinned carrier frame no longer carries a stack to rescue"
    reg._RESCUE_COMBO_CACHE.clear()
    res = base
    combo2, res2 = rescue_levers(spec, dict(sel), res)
    assert combo2.get("power_glyph_destack"), (
        f"rescue did not engage the destack rung: {sel} -> {combo2}")
    _lex, _kinds, stack = _measure(res2, spec)
    assert stack == 0, f"rescued emit still ships {stack} glyph stack(s)"


def test_shipped_emit_carries_no_stack():
    """(d2) The PRODUCTION claim, lens-honest: whatever the selector picks and
    whether or not the rescue fires, the artifact ``build_project`` ships
    carries ZERO cross-net glyph stacks. Split out of (d) 2026-07-20 so the
    production contract no longer depends on the rung being NEEDED — post
    fold-in the selector avoids the stack for four_sided and the rescue stays
    idle, which must read as success. The corpus-wide form of this is
    test_sch_gd_power_symbol_overlap_floor (shipped lens, all fixtures)."""
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec

    fx = "four_sided_chip"
    spec = load_spec(fx)
    _lex, _kinds, stack = _measure(run_on_spec(load_spec(fx)), spec)
    assert stack == 0, (
        f"{fx}: the SHIPPED artifact carries {stack} cross-net glyph stack(s) — "
        f"a visual rail-to-rail short (ERC-silent)")


def test_lever_clears_stacks_on_mcu_quad_with_tier_ratchet(mcu_quad):
    """(c) mcu_quad_decoupling (pinned carrier, ×3 stacks): the lever clears
    stacks under the
    per-tier lexicographic ratchet — the RAW emitted (lethal, hard, soft) tuple
    must be lexicographically no worse (a HARD rise BOUGHT by the lethal drop
    is allowed; user decision 2026-06-29). Historical note: this board was
    misread as placement-saturated — the descent always had the moves; the old
    A4-lens + flat hard-cap guard was reverting them (measured: (4,0,0,3) →
    (0,6,0,2) is accepted under the honest gate)."""
    spec, _combo_, base, lever = mcu_quad
    blex, _bk, bstack = _measure(base, spec)
    llex, _lk, lstack = _measure(lever, spec)
    assert bstack > 0, (
        "mcu_quad_decoupling no longer carries its glyph stacks under the "
        f"PINNED carrier combo {_CARRIER_COMBOS['mcu_quad_decoupling']} — "
        "re-measure and pin a combo that still carries (see the module "
        "docstring); never weaken this control")
    assert lstack < bstack, f"lever did not drop the stack: {bstack}->{lstack}"
    assert tuple(llex[:3]) <= tuple(blex[:3]), (
        f"raw tier tuple worsened: {blex}->{llex}")
    # Kind-honest: the lethal drop must be genuine (no other lethal traded in).
    assert llex[0] - lstack <= blex[0] - bstack, (
        f"lever traded a stack for another lethal: {blex}->{llex}")


def test_no_win_board_is_byte_identical():
    """(c2) On a board with ZERO stacks the objective cannot strictly drop, so
    the final-frame guard reverts WHOLESALE — the lever emit is byte-identical
    to the default; the pass never ships churn without clearing its objective."""
    fx = "opamp_inverter"
    combo = _combo(fx)
    spec = load_spec(fx)
    base = _run_once(load_spec(fx), **combo)
    _blex, _bk, bstack = _measure(base, spec)
    assert bstack == 0, (
        f"{fx} now carries a glyph stack ({bstack}) — pick a different "
        f"no-win fixture for this test")
    lever = _run_once(load_spec(fx), **{**combo, "power_glyph_destack": True})
    assert _emit_text(lever) == _emit_text(base), (
        "guard failed to revert wholesale on a no-win board")

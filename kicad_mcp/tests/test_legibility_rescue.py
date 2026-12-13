"""SR-102 — the legibility fallback rescue (``registry.rescue_levers``).

When the motif/lever solve ships a frame that still carries LEGIBILITY_KINDS
defects (the generic-fallback failure mode SR-102 tracks), ``_auto_select_levers``
composes the kind-matched default-OFF legibility levers onto the pick — gated on
a STRICT final-frame legibility-tier drop, the shared ``_override_holds``
electrical guard, and netlist-partition preservation. These tests pin the
contract, not specific lever outcomes:

  * a legibility-clean shipped frame is returned UNTOUCHED (no candidate built);
  * on a defect carrier the rescue can only hold or lower the tier — never raise
    it — and a changed combo implies a strictly lower tier;
  * an accepted rescue preserves the in-process netlist partition vs the spec;
  * the per-spec memo returns the same decision without a re-search.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd import registry as R
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec
from kicad_mcp.authoring.sch_gd.verification.legibility_floor import tier_lex


def _shipped(fx: str):
    spec = load_spec(fx)
    circuit = parse_spec(spec, strict=False)
    combo = R.select_lever_combo_registry(spec)
    res = _run_once(spec, **combo)
    return spec, circuit, combo, res


def test_rescue_inert_on_clean_shipped_frame():
    """A fixture whose shipped frame is legibility-clean never enters the
    ladder: same combo object semantics, same RunResult returned."""
    spec, circuit, combo, res = _shipped("crystal_rotated")
    before = R._final_frame_legibility(res, circuit)
    assert before is not None
    if tier_lex(before) != (0, 0, 0):
        pytest.skip("crystal_rotated shipped frame no longer clean — "
                    "pick another clean carrier")
    combo2, res2 = R.rescue_levers(spec, combo, res)
    assert combo2 == combo
    assert res2 is res


@pytest.mark.slow
@pytest.mark.parametrize(
    "fx", ["tlv70033", "lt3045", "crystal_load_caps",
           # the S0-rung carrier: label_over_pin_text ×4 cleared by
           # label_outward_justify on the fallback path (2026-07-14)
           "bus_with_third_consumer"])
def test_rescue_never_worsens_and_strict_on_change(fx):
    """On a defect carrier the rescue holds the no-worsen invariant; if it
    changed the combo, the final-frame tier strictly dropped and the netlist
    partition is preserved."""
    spec, circuit, combo, res = _shipped(fx)
    before = R._final_frame_legibility(res, circuit)
    assert before is not None
    combo2, res2 = R.rescue_levers(spec, combo, res)
    after = R._final_frame_legibility(res2, circuit)
    assert after is not None
    assert tier_lex(after) <= tier_lex(before), (
        f"{fx}: rescue worsened legibility {tier_lex(before)} -> {tier_lex(after)}")
    if combo2 != combo:
        assert set(combo).issubset(combo2), "rescue must only ADD lever flags"
        assert tier_lex(after) < tier_lex(before), (
            f"{fx}: combo changed without a strict tier drop")
        assert R._netlist_preserved(res2, spec), (
            f"{fx}: rescued build changed the netlist partition")


def test_rescue_memo_repeats_decision():
    """Second call for the same spec returns the memoised decision (and an
    unchanged-combo hit returns the caller's res untouched)."""
    spec, circuit, combo, res = _shipped("crystal_rotated")
    combo_a, _ = R.rescue_levers(spec, combo, res)
    combo_b, res_b = R.rescue_levers(spec, combo, res)
    assert combo_a == combo_b
    if combo_b == combo:
        assert res_b is res

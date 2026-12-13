"""SR-599 — the fb_divider motif reaches the corpus through the SR-102 rescue ladder.

The motif shipped in SR-401 with its own registry lever (rank 16), but that rung can
NEVER fire on the defect it was built for, in three independent ways:

  1. ``boundary_score`` takes ``detect_divider_floaters=False`` on the emission
     path, so the selector's production lex tuple cannot contain a
     ``divider_as_floaters`` at all — only ``corpus_render.diagnose`` opts in;
  2. ``_fb_divider_trigger`` requires ``chosen[3][0] + chosen[3][1] > 0``, but the
     defect is SOFT — so on a divider-only carrier the rung never fires;
  3. ``_fb_divider_improves`` accepts only a strict ``(lethal, HARD)`` drop, which
     a soft-only win cannot express.

The rescue ladder has none of those blind spots: it measures the FINAL shipped
frame through ``diagnose`` (divider detector ON), triggers on kind PRESENCE rather
than tier, and accepts any strict legibility tier-tuple drop. So the fix is a
kind-matched rung, not a change to the selector's scorer.

These tests pin the wiring and what the rung does on tps7h4012. They deliberately
do NOT assert the 6 measured no-ops fixture-by-fixture — that is emission detail
that may legitimately move; the contract is "never raises the tier", which
``test_legibility_rescue`` already covers corpus-wide.

SR-3133 / SR-3138: tps7h4012 was the rung's one measured win, (1,0,1) -> (0,0,0),
until SR-2845 (PR SR-2940) moved the fixture's pick to ``{connection_aware_orient,
pin_anchor}``. On that pick the rung still cleared the divider, and the ladder
turned it away at the SR-2574 guard because the posed sheet drew R4's ``100k``
across R4; the fixture shipped one ``divider_as_floaters``. SR-3138's lane
arrangement (``fb_lane``) gives the pose a sheet the guard passes, and the rung
engages again. ``test_2574_rescue_own_body_caption.py`` holds the same on
tps61235.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd import registry as R
from kicad_mcp.authoring.sch_gd.glue import _run_once, run_on_spec
from kicad_mcp.authoring.sch_gd.selection import _AUTO_LEVER_MAX_PARTS, _design_is_small
from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec
from kicad_mcp.authoring.sch_gd.verification.legibility_floor import tier_lex


def _rungs():
    return [(sorted(kinds), flag) for kinds, flag in R._LEGIBILITY_RESCUE_LADDER]


# --- the wiring -------------------------------------------------------------

def test_fb_divider_is_a_divider_keyed_rung():
    assert (["divider_as_floaters"], "fb_divider") in _rungs()


def test_fb_divider_precedes_the_restack_fallback():
    """Posing the divider on its FB pin is the principled fix; ``stack_divider_floaters``
    only re-stacks whatever floaters remain, so the motif must be tried first."""
    flags = [flag for _, flag in _rungs()]
    assert flags.index("fb_divider") < flags.index("stack_divider_floaters")


def test_the_lever_rung_still_cannot_see_the_defect():
    """Pins blind spot 1 — the reason this rescue rung has to exist. If the
    emission-path scorer ever starts detecting dividers, this test fails and the
    rescue rung should be re-examined (it may become redundant)."""
    import inspect

    from kicad_mcp.authoring.sch import boundary_score

    sig = inspect.signature(boundary_score.score_schematic)
    param = sig.parameters.get("detect_divider_floaters")
    assert param is not None, "detector parameter gone — re-read SR-599 before editing"
    assert param.default is False, (
        "the emission-path scorer now detects divider_as_floaters by default — the "
        "selector is no longer blind, so the SR-599 rescue rung may be redundant and "
        "the fb_divider LEVER gates (registry._fb_divider_trigger/_improves) should "
        "be revisited")


# --- tps7h4012: the rung engages again ----------------------------------------

#: What the PRE-rescue sheet of tps7h4012 carries in the rescue's own lens
#: (``_final_frame_legibility``): the pick ``{connection_aware_orient,
#: pin_anchor}`` draws R1/R2 as floaters (the SOFT accepted with SR-2845).
_TPS7H4012_PICK = {"annotation_over_annotation": 1, "divider_as_floaters": 1}


@pytest.mark.slow
def test_tps7h4012_rescue_adds_fb_divider():
    """The real selection, then the real ladder, with its decision records.

    Until SR-3138 the ``fb_divider`` rung was turned away here by the SR-2574
    caption guard: the pose stood the column on the SS_TR / COMP rows and the
    posed sheet drew R4's ``100k`` across R4. The lane arrangement
    (``layer2_templates/fb_lane.py``) seats the pin column's two-pin parts in
    line on their own rows — R3 with its C8 on COMP, C9 on SS_TR, R4 / C6 / C7
    at the other end of the edge — and stands the column past them, so the
    posed sheet draws no caption over its own part and the rung stands.

    How to read a red here:

    * no ``fb_divider`` in the combo and a ``caption_over_own_body`` record —
      a caption is back over its own part; find which (``own_body_captions``)
      before touching the guard.
    * no ``fb_divider`` and no such record — the rung is being lost somewhere
      else (no trigger, no tier drop, a guard, the SR-1596 floor). That is the
      SR-599 failure this file exists for; find which.
    * the counts moved — the pick or a late emit actor moved; re-measure."""
    fx = "tps7h4012"
    spec = load_spec(fx)
    circuit = parse_spec(spec, strict=False)
    R._RESCUE_COMBO_CACHE.clear()
    combo = R.select_lever_combo_registry(spec)
    res = _run_once(spec, **combo)

    before = R._final_frame_legibility(res, circuit)
    assert before == _TPS7H4012_PICK, (
        f"{fx}: the pre-rescue sheet of {combo} no longer reads as recorded; "
        "re-measure before editing")

    records: list = []
    rcombo, rres = R.rescue_levers(spec, combo, res, records=records)
    after = R._final_frame_legibility(rres, circuit)

    assert rcombo.get("fb_divider"), (
        f"the rescue no longer adds fb_divider on {fx} (combo={rcombo}); "
        f"records={records}")
    assert "divider_as_floaters" not in after, after
    assert tier_lex(after) < tier_lex(before), (before, after)


@pytest.mark.slow
@pytest.mark.parametrize("fx", ["adp5052", "tps65263", "tps59124", "lt3045"])
def test_the_declining_carriers_are_never_made_worse(fx):
    """The rung costs one build on these and must keep the incumbent. Guards the
    real risk of adding a rung: a tie that silently ships a different frame.

    SR-1084: this used to call ``select_lever_combo_registry`` DIRECTLY on all four
    fixtures, which bypasses the SR-708 size gate. Production reaches the fold
    through ``_design_is_small``, and above ``_AUTO_LEVER_MAX_PARTS`` (30) it
    ships one plain ``_run_once`` — no registry pick, no rescue. So on the two
    fixtures above the ceiling the test was driving a sweep no user can trigger,
    and it produced NO VERDICT AT ALL from 2026-08-16: adp5052 > 90 min for the
    sweep alone, tps65263 > 4 h with no completion (measured; state Rl, 7 distinct
    stacks, computing rather than blocked). Both were deselected as known-reds.

    The cost curve is SR-708's rationale, not a defect in it — 9 parts 34.5 s,
    24 parts 56.3 min, 31 parts > 4 h — so the fix is for the test to respect the
    ceiling, not to make the sweep faster. Above it the rung is UNREACHABLE, and
    the assertion that carries weight is that production still refuses to go
    there; below it the original A/B is exactly what ships."""
    spec = load_spec(fx)
    circuit = parse_spec(spec, strict=False)

    if not _design_is_small(spec):
        # The shipped path: no registry pick, no rescue. Asserting the SKIP is
        # what keeps this parameter honest — if the ceiling ever stops holding,
        # this fixture starts driving the > 4 h sweep again and the test says so
        # instead of hanging.
        res = run_on_spec(spec)
        sel = getattr(res, "lever_selection", {}) or {}
        assert sel.get("ran") is False, (
            f"{fx} is above the SR-708 ceiling "
            f"({len(spec.get('parts', []))} parts > {_AUTO_LEVER_MAX_PARTS}) but "
            f"production RAN selection: {sel}. The rescue rung is only reachable "
            f"below the ceiling; if that changed, re-measure the sweep cost "
            f"before re-enabling the A/B here.")
        return

    R._RESCUE_COMBO_CACHE.clear()
    combo = R.select_lever_combo_registry(spec)
    res = _run_once(spec, **combo)
    before = R._final_frame_legibility(res, circuit)
    assert before is not None

    _, rres = R.rescue_levers(spec, combo, res)
    after = R._final_frame_legibility(rres, circuit)
    assert after is not None
    assert tier_lex(after) <= tier_lex(before)

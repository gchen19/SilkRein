"""SR-897 — ``connection_aware_orient`` reaches its annotation win through the
SR-102 rescue ladder.

Exactly the SR-599/fb_divider shape, on a different lever. The orient lever ships
as registry rank 1, but that rung can never fire on an
``annotation_over_annotation`` carrier in two independent ways:

  1. ``registry._orient_trigger`` requires ``overlay_short > 0``, and every
     opamp fixture measures overlay 0 — so the rung is not even attempted;
  2. the lever's declared ``Improvement("overlay_short ↓")`` demands a STRICT
     overlay drop, which a build already at overlay 0 cannot express no matter
     how much else the re-orient fixes.

That is how ``opamp_differentiator`` came to carry a recorded combo golden
(``{connection_aware_orient, port_labels}``) the live selector could no longer
reproduce — the SR-742 adjudication's "fossil". The rescue ladder has neither
blind spot: it triggers on kind PRESENCE in the shipped frame and accepts any
strict legibility tier-tuple drop. So the fix is a kind-matched rung plus the
kind's enrolment in ``RESCUE_KINDS``/``KIND_TIER`` — NOT a broadening of the
selector's orient trigger, which would put an O(N²) orient build on the default
path of every fixture in the corpus.

``annotation_over_annotation`` is deliberately enrolled the SR-325 way: in
``KIND_TIER`` + ``RESCUE_KINDS`` but NOT in ``LEGIBILITY_KINDS``, so the floor
baseline / ``legibility_counts`` stay byte-stable.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd import registry as R
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec
from kicad_mcp.authoring.sch_gd.verification.legibility_floor import (
    KIND_TIER,
    LEGIBILITY_KINDS,
    RESCUE_KINDS,
    tier_lex,
)

_KIND = "annotation_over_annotation"


def _rungs():
    return [(sorted(kinds), flag) for kinds, flag in R._LEGIBILITY_RESCUE_LADDER]


# --- the wiring -------------------------------------------------------------

def test_orient_is_an_annotation_keyed_rung():
    assert ([_KIND], "connection_aware_orient") in _rungs()


def test_orient_is_the_last_rung():
    """An orient build is the most expensive candidate in the ladder — it is not
    even an ``_AUTO_LEVER_CANDIDATES`` base candidate for that reason. It must be
    paid only after every cheaper rung has already run."""
    flags = [flag for _, flag in _rungs()]
    assert flags[-1] == "connection_aware_orient"


def test_the_kind_is_enrolled_the_325_way():
    """Tiered + rescue-visible, but OUT of the floor baseline set."""
    assert KIND_TIER[_KIND] == "hard"  # #129 (was "soft")
    assert _KIND in RESCUE_KINDS
    assert _KIND not in LEGIBILITY_KINDS, (
        "enrolling the kind in LEGIBILITY_KINDS moves every floor baseline — see "
        "the SR-325 note in legibility_floor.KIND_TIER")


def test_the_lever_rung_still_cannot_see_the_defect():
    """Pins blind spot 1 — the reason this rescue rung has to exist. If the orient
    trigger ever stops gating on ``overlay_short``, this fails and the rung should
    be re-examined (it may become redundant)."""
    lever = next(lv for lv in R.LEVERS if lv.name == "connection_aware_orient")
    assert lever.improvement is not None
    assert "overlay" in lever.improvement.name, (
        "connection_aware_orient's declared improvement is no longer an "
        "overlay_short reduction — re-read SR-897 before editing this rung")


# --- the measured win -------------------------------------------------------

@pytest.mark.slow
def test_opamp_differentiator_clears_its_annotation_stack():
    """Measured: rescue-frame tier (0,0,2) -> (0,0,0); ship-frame lex
    (0,0,1,7) -> (0,0,0,6). The render un-clips Rf's ``10k`` Value text from its
    own body and un-stacks the Cvp/Cvn ``100nF`` captions
    (renders/schematic/2026-08-06/897-opamp-differentiator-orient/).

    SR-2628 (main 1b1a0a57): rescue frame (0,0,2) -> (0,0,1); the shipped sheet
    reads 0 on the ink lens."""
    fx = "opamp_differentiator"
    spec = load_spec(fx)
    circuit = parse_spec(spec, strict=False)
    R._RESCUE_COMBO_CACHE.clear()
    combo = R.select_lever_combo_registry(spec)
    res = _run_once(spec, **combo)

    before = R._final_frame_legibility(res, circuit)
    assert before is not None
    assert before.get(_KIND), (
        f"{fx} no longer ships an {_KIND} — this test's premise is gone; "
        "re-measure before deleting")

    rcombo, rres = R.rescue_levers(spec, combo, res)
    after = R._final_frame_legibility(rres, circuit)
    assert after is not None

    assert rcombo.get("connection_aware_orient") is True, (
        f"the rescue declined connection_aware_orient on {fx}; combo={rcombo}")
    assert tier_lex(after) < tier_lex(before)
    assert after.get(_KIND, 0) < before[_KIND]

    # SR-2628: since SR-2360's rail-up decap pose the rescue frame keeps ONE bbox
    # near-miss (Cvp's Value against the group caption band); the ship frame
    # lays that Value flat under the band. Assert the stack on what ships, on
    # the ink lens — the render this docstring cites.
    shipped = _shipped_kind_count(spec, rcombo, circuit)
    assert shipped == 0, (
        f"{fx}'s shipped sheet carries {shipped} {_KIND} on the ink lens")


def _shipped_kind_count(spec, combo, circuit) -> int:
    import tempfile
    from pathlib import Path

    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    from kicad_mcp.authoring.sch_gd.verification.golden import emit_shipped
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "shipped.kicad_sch"
        out.write_text(emit_shipped(spec, combo))
        d = diagnose(out, circuit, ink_overlaps=True)
    return sum(1 for v in d.get("violations", []) if v.get("kind") == _KIND)


@pytest.mark.slow
@pytest.mark.parametrize("fx", ["opamp_integrator", "opamp_inverting",
                                "opamp_summing"])
def test_the_sibling_opamps_are_never_made_worse(fx):
    """The three siblings whose SR-742 fix was a combo-only regen (their emit is
    byte-identical under both combos). The rung costs at most one build here and
    must never raise the tier — the real risk of adding a rung is a tie that
    silently ships a different frame."""
    spec = load_spec(fx)
    circuit = parse_spec(spec, strict=False)
    R._RESCUE_COMBO_CACHE.clear()
    combo = R.select_lever_combo_registry(spec)
    res = _run_once(spec, **combo)
    before = R._final_frame_legibility(res, circuit)
    assert before is not None

    _, rres = R.rescue_levers(spec, combo, res)
    after = R._final_frame_legibility(rres, circuit)
    assert after is not None
    assert tier_lex(after) <= tier_lex(before)

"""Input-order property gates (Phase 3 slice 3 — E1d / canonicalize-at-entry).

PR SR-49 E1: shuffling ``spec["parts"]`` / ``spec["nets"]`` changes the emit on
17/17 corpus fixtures — list position is the universal placement/routing
tie-break, the measured mechanism behind "the errors keep coming back."

Two tiers here:

1. FAST canonicalizer units — ``canonicalize_spec_order`` maps any list order
   of the same content to one canonical spec, never mutates the input, and
   leaves the PCB-relevant content untouched. Green now.
2. The SLOW emit-level property — shuffled spec ⇒ byte-identical emit. Holds
   since ``canonicalize_spec_order`` was wired into ``_run_once`` (slice 3,
   2026-06-10) together with the canonical-order fixes it was gated on (the
   semantic node order, the attach-aware refine gate, the registry's
   absolute-floor rescue). A failure here means an order-sensitive tie-break
   crept back in upstream of the canonicalizer.
"""

from __future__ import annotations

import random

import pytest

from kicad_mcp.authoring.sch_gd.spec_canon import canonicalize_spec_order
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)

ALL_FIXTURES = gh.list_fixtures()


def _shuffled(spec: dict, seed: int) -> dict:
    rng = random.Random(seed)
    out = dict(spec)
    out["parts"] = spec["parts"][:]
    rng.shuffle(out["parts"])
    nets = []
    for n in spec["nets"]:
        n2 = dict(n)
        if isinstance(n2.get("nodes"), list):
            n2["nodes"] = n2["nodes"][:]
            rng.shuffle(n2["nodes"])
        nets.append(n2)
    rng.shuffle(nets)
    out["nets"] = nets
    return out


# --- 1. canonicalizer units (fast, green now) --------------------------------

@pytest.mark.parametrize("fx", ALL_FIXTURES)
def test_canonicalize_is_order_invariant(fx):
    """Any shuffle of the same content canonicalizes to the same spec."""
    spec = load_spec(fx)
    canon = canonicalize_spec_order(spec)
    for seed in (1, 2, 3):
        assert canonicalize_spec_order(_shuffled(spec, seed)) == canon


def test_canonicalize_does_not_mutate_input():
    spec = load_spec("crystal_rotated")
    refs_before = [p["ref"] for p in spec["parts"]]
    canonicalize_spec_order(spec)
    assert [p["ref"] for p in spec["parts"]] == refs_before


def test_canonicalize_preserves_content():
    spec = load_spec("opamp_inverter")
    canon = canonicalize_spec_order(spec)
    assert {p["ref"] for p in canon["parts"]} == {p["ref"] for p in spec["parts"]}
    assert {n["name"] for n in canon["nets"]} == {n["name"] for n in spec["nets"]}
    for n_orig in spec["nets"]:
        match = next(n for n in canon["nets"] if n["name"] == n_orig["name"])
        assert sorted(map(tuple, match["nodes"])) == sorted(map(tuple, n_orig["nodes"]))


# --- 2. emit-level property (slow) — the slice-3 ratchet, now a HARD pass:
# canonicalize_spec_order is wired into _run_once, so a shuffled spec MUST
# emit byte-identically. A failure here means an order-tie-break crept back in.

@pytest.mark.slow
@pytest.mark.parametrize("fx", ["crystal_rotated", "four_sided_chip",
                                "signal_bus_crossing", "regulator_with_fb_and_indicator"])
def test_emit_is_input_order_invariant(fx):
    import json
    combo = json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    spec = load_spec(fx)
    from kicad_mcp.authoring.sch_gd.verification.canonical import canonicalize
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.verification.golden import _serialize
    ref = canonicalize(_serialize(_run_once(spec, **combo)))
    for seed in (1, 2):
        shuffled = _shuffled(spec, seed)
        got = canonicalize(_serialize(_run_once(shuffled, **combo)))
        assert got == ref, f"{fx}: emit differs under input shuffle (seed {seed})"

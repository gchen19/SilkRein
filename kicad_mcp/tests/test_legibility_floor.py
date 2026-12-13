"""L6 — the legibility-as-fault-handling floor gate (HARD, ratcheting).

When a motif recognizer misses (the multi-rail buck fixtures: placeholder components / incomplete
topology / out-of-scope structure), the generic fallback must stay LEGIBLE. This gate enforces a
HARD per-kind no-regression contract on the legibility-defect surface (``LEGIBILITY_KINDS``) of each
enrolled fixture's shipped (auto-selected-combo) emit: a build may never get LESS legible than the
ratcheted baseline. As the L1-L5 fallback work lands and a fixture improves, the baseline must be
ratcheted DOWN (a strict improvement fails the test until the baseline is lowered) so the floor
locks toward zero — never silently slack.

Baseline: ``tests/goldens/sch_gd_emit/legibility_floor_baseline.json`` (per fixture: the per-kind
counts and the total — counts ONLY, no combo). See
design/sch_gd_motif_failure_legibility_scoping_2026-06-29.md.

To RE-RECORD, run ``scripts/gen_legib_baseline.py`` — it measures every enrolled fixture through
``legibility_measure(load_spec(fx), <shipped combo>)``, the gate's OWN function, and writes the
file. Never take numbers from a lever sweep's rows (regen_goldens_from_the_gate_not_the_sweep).

FRAME (SR-878, resolved). The combo each fixture is measured at is DERIVED at test time from the
selection golden ``tests/goldens/sch_gd_emit/<fx>.combo.json`` — the combo the auto-selector ships —
never baked into the baseline. The old baked-combo scheme drifted on 22 of 33 entries and scored an
emit no user receives; that manufactured a false LETHAL ``inter_net_wire_crossing`` on
``lmr33630`` (SR-305→SR-781) and would have enshrined a false LETHAL ``wire_over_pin_stub`` on
``tps546c25``.
The coupling is now explicit: a selection regen that moves a fixture's pick moves this gate's frame
with it, and the ratchet test fails until the baseline is re-recorded at the new frame.

Cost: one fixed-combo emit per enrolled fixture. SLOW-marked — the buck fixtures have no committed
emit-cache artifact (unlike the golden corpus), so each run cold-builds them. Measured 2026-08-05:
66 tests, **7m43s serial** on a loaded box (adp5052 120s + tps65263 99s + tps546c25 65s are half of
it). Pre-caching the buck emits (enrolling them in the golden emit cache) would drop this into the
fast class.

⚠ TIER (SR-786). Until 2026-08-05 this file was in NO gate-train tier — not ``MAIN_FILES``, not the
scaffold/registry groups — so the canonical train never ran it and four reds sat undeclared on main
for weeks. It now has its own ``floor`` group in ``scripts/sch_gd_gate_train.sh`` (in ``full`` and
``fast``, plus ``sch_gd_gate_train.sh floor`` to run it alone for a default-ON lever flip). That
group MUST keep its ``-m "slow or not slow"`` override: the module-level ``slow`` marker below means
pyproject's default addopts collect ZERO of these 66 tests, and a zero-collection run reads GREEN.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

# Slow until the buck emits are disk-cached (see module docstring). Runs in the gate train.
pytestmark = pytest.mark.slow

from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec
from kicad_mcp.authoring.sch_gd.verification.legibility_floor import (
    legibility_measure, regressions)

_GOLDEN_DIR = Path(__file__).resolve().parent / "goldens/sch_gd_emit"
_BASELINE_PATH = _GOLDEN_DIR / "legibility_floor_baseline.json"
_BASELINE: dict = (json.loads(_BASELINE_PATH.read_text())
                   if _BASELINE_PATH.exists() else {})


def _shipped_combo(fx: str) -> dict:
    """The combo the auto-selector ships for ``fx`` — the floor's measurement frame,
    derived from the selection golden at test time so it can never drift from the
    shipped artifact again (SR-878)."""
    return json.loads((_GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]


@pytest.mark.skipif(not _BASELINE, reason="legibility floor baseline not generated yet")
@pytest.mark.parametrize("fx", sorted(_BASELINE))
def test_legibility_floor_no_regression(fx):
    """HARD gate (per-TIER lexicographic, user decision 2026-06-29): no enrolled fixture
    may raise its ``(lethal, hard, soft)`` tier tuple above baseline. A net-positive trade
    that removes lethal defects at the cost of a lower tier is allowed (the L2 un-rake);
    any rise not bought by a higher-tier drop fails."""
    entry = _BASELINE[fx]
    # SR-589 — ask whether the emit SUCCEEDED, not whether it produced defects. An
    # empty count dict is the correct answer for a fixture the L1-L6 work has driven
    # to zero, and the floor exists to get fixtures there; the old
    # ``counts != {} or total == 0`` sentinel called that "emit failed to
    # serialize/score" and so could never accept a perfect score.
    ok, counts = legibility_measure(load_spec(fx), _shipped_combo(fx))
    assert ok, f"{fx}: emit failed to serialize/score"
    reg = regressions(entry["counts"], counts)
    assert not reg, (
        f"{fx}: legibility REGRESSED below the fault-handling floor — {reg} "
        f"(tier: baseline→current). The generic fallback got less legible at this tier "
        f"without an offsetting higher-tier gain; fix it, do not raise the baseline.")


@pytest.mark.skipif(not _BASELINE, reason="legibility floor baseline not generated yet")
@pytest.mark.parametrize("fx", sorted(_BASELINE))
def test_legibility_floor_ratchet(fx):
    """The baseline can't go stale: if a fixture IMPROVED (its ``(lethal, hard, soft)`` tier
    tuple dropped below baseline), the baseline must be ratcheted DOWN so the floor keeps
    locking toward zero. Tier-lexicographic to match the no-regression gate — a lethal drop
    with a hard rise (net-positive trade) is still an improvement that must be re-baselined."""
    from kicad_mcp.authoring.sch_gd.verification.legibility_floor import tier_lex
    entry = _BASELINE[fx]
    ok, counts = legibility_measure(load_spec(fx), _shipped_combo(fx))
    assert ok, f"{fx}: emit failed to serialize/score"
    cur = tier_lex(counts)
    base = tier_lex(entry["counts"])
    assert cur >= base, (
        f"{fx}: legibility IMPROVED (tier {base}→{cur}) — RATCHET the baseline DOWN "
        f"(regenerate legibility_floor_baseline.json) so the floor locks at the new low. "
        f"Never leave slack in a fault-handling floor.")

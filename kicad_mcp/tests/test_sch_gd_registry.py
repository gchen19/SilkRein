"""Phase 3 gates — the declarative lever registry (THE selector since slice 6).

(C) selection lock: the registry must select the RECORDED combo golden on
every corpus fixture. Until slice 6 this gate ran a live differential against
the 8-stage cascade (combo identity, with three sanctioned correctness
divergence shapes: the absolute-floor rescue, decap_power_hop, lane_arbiter);
the cascade is deleted now, so the recorded combo goldens ARE the
selection-preserving lock — a pick change is a reviewed golden regen, never an
accident.

(D) order-independence: shuffling the order the levers are handed to the
registry yields an identical pick. This is the discriminating property the
cascade could not have (its stage order was code position); the registry
encodes stage priority as declared rank data.

Both gates run the slow auto-select path, so they are `slow`-marked (repo
convention: `pytest -m slow` / `-m ""`). A module-scoped `_run_once` memo keyed
by (spec, combo) content makes the double-selector + 8-permutation runs cost
one build per distinct candidate (same purity contract as
verification/emit_cache: post-0a `_run_once` is a pure function of its inputs,
and the selector's scorers are read-only on the shared RunResult)."""

from __future__ import annotations

import json

import pytest

from kicad_mcp.authoring.sch_gd import glue
from kicad_mcp.authoring.sch_gd import registry as reg
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.sch_gd.verification.invariants import (
    load_spec,
    order_independence,
)
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)
from tests._tps61235_assets import tps61235_symbol  # noqa: F401  (autouse)
from tests._warm_selection import warm

ALL_FIXTURES = golden.list_fixtures()

# (D) permutation gate subset: the lever-rich fixtures where ordering bugs
# would actually bite (multi-stage combos / every override family represented).
ORDER_FIXTURES = [
    "signal_bus_crossing",          # orient + pin_anchor + coupled_mirror
    "mcu_quad_decoupling",          # comb_planner + pin_anchor + port_labels
    "regulator_with_fb_and_indicator",  # fb-divider + decap_anchor
    "i2c_bidir_ports",              # align_decaps + port_labels (lethal-carrying)
]


@pytest.fixture(scope="module", autouse=True)
def _shared_run_memo():
    """Memoize glue._run_once for this module so the cascade, the registry, and
    the (D) permutations share builds. Pure-function contract per Phase 0a;
    consumers here are read-only scorers (emit_cache's exact reasoning).

    ⚠ Combo key MUST be json-dumped, not ``tuple(sorted(combo.items()))`` (SR-439):
    replacing ``glue._run_once`` intercepts glue's own RE-ENTRANT calls, and the
    orient gate's greedy-drop loop (``_gate_connection_aware_orient``) re-enters
    with a dict-valued ``_orient_overrides=`` kwarg and ``diag=None``. A tuple
    key containing that dict is unhashable, so ``k in memo`` raised TypeError —
    which the selector's broad ``except Exception: continue`` (``_fold`` / the
    candidate sweep / the floor rescue) swallowed as "candidate build failed",
    silently dropping every orient candidate whose full proposal needs the
    greedy drop and changing the PICK (four_sided_chip on the SR-280 fold-in
    branch: {port_labels} under the memo vs the production
    {connection_aware_orient, decap_power_hop, port_labels}). The production
    caches (emit_cache, registry._BUILD_CACHE) keep the tuple key safely — they
    wrap at the call site and only ever see bool-valued lever combos."""
    orig = glue._run_once
    memo: dict = {}

    def memo_run_once(spec, *, diag=None, **combo):
        if diag is not None:           # diag runs must stay fresh
            return orig(spec, diag=diag, **combo)
        k = (json.dumps(spec, sort_keys=True, default=str),
             json.dumps(combo, sort_keys=True, default=str))
        if k not in memo:
            memo[k] = orig(spec, **combo)
        return memo[k]

    memo_run_once._orig = orig          # for _no_run_memo (see below)
    glue._run_once = memo_run_once
    try:
        yield
    finally:
        glue._run_once = orig


@pytest.fixture
def _no_run_memo():
    """Run ONE test against the pristine ``glue._run_once``, bypassing the
    module memo above.

    Measured 2026-07-20 (SR-280 fold-in): the memo is NOT transparent to the
    selector. On four_sided_chip the memoised sweep picks {port_labels} while
    the unmemoised sweep — and ``run_on_spec``, and ``check_selection_golden``,
    which is what WRITES the combo goldens — picks {connection_aware_orient,
    decap_power_hop, port_labels}. The divergence is not explained by the
    fixture's stated premise: replaying all 32 distinct _run_once calls the
    sweep makes shows every one is byte-pure, _run_once does not mutate the
    spec it is handed, and deep-copying the memo's return value does not close
    the gap.

    Root cause since identified: the SR-439 unhashable-key ``TypeError`` noted on
    the memo fixture above — swallowed as "candidate build failed", it dropped
    orient candidates, which is this exact four_sided_chip signature. The
    post-SR-439 json-keyed memo was re-measured on 2026-08-22 (SR-940): memoised
    and plain sweeps pick the IDENTICAL combo on four_sided_chip,
    signal_bus_crossing, opamp_inverter, tlv70033, mcu_decoupling_congestion
    and tps59124, fresh process per arm.

    The bypass stays anyway: six fixtures are not the corpus, and the selection
    LOCK must observe production rather than the harness — a gate that measures
    a code path no user runs can only lock in the wrong answer. Re-adopting the
    memo here is SR-940's option 2 and would want a transparency sentinel.
    Speed-sensitive tests keep the memo."""
    patched = glue._run_once
    glue._run_once = getattr(patched, "_orig", patched)
    try:
        yield
    finally:
        glue._run_once = patched


# ---------------------------------------------------------------------------
# fast structural guards (no builds)
# ---------------------------------------------------------------------------

def test_lever_ranks_and_names_unique():
    """Rank is the load-bearing ordering datum — a duplicate rank would make the
    fold's sort unstable across permutations (silent (D) breakage)."""
    ranks = [lv.rank for lv in reg.LEVERS]
    names = [lv.name for lv in reg.LEVERS]
    assert len(set(ranks)) == len(ranks), f"duplicate ranks: {ranks}"
    assert len(set(names)) == len(names), f"duplicate names: {names}"


def test_no_selector_escape_hatch():
    """Slice 6: the cascade + its KICAD_MCP_SCH_GD_SELECTOR escape are deleted —
    the registry is the only selector. Locks the deletion (a re-introduced
    dispatch would silently fork selection again)."""
    assert not hasattr(reg, "registry_enabled")
    import kicad_mcp.authoring.sch_gd.selection as sel
    assert not hasattr(sel, "_select_lever_combo")


def test_order_independence_harness_detects_sensitivity():
    """Negative control: the (D) harness itself must go red on a selector that
    actually depends on hand-in order (else a green corpus proves nothing)."""
    res = order_independence(
        "crystal_rotated",
        lambda spec, order: {"first": order[0]},
        candidate_order=[lv.name for lv in reg.LEVERS],
        n_perms=6,
    )
    assert not res.ok, "harness failed to detect an order-sensitive selector"


# ---------------------------------------------------------------------------
# (C) selection lock — production pick == recorded combo golden, full corpus
# ---------------------------------------------------------------------------

@pytest.mark.slow
@pytest.mark.parametrize("fx", ALL_FIXTURES)
def test_registry_selects_recorded_combo(fx, _no_run_memo):
    """The selection-preserving lock, post-cascade (slice 6): the PRODUCTION
    pick must equal the fixture's RECORDED combo golden. Until the cascade's
    deletion this gate ran a live differential against it (combo identity +
    three sanctioned correctness divergence shapes — the absolute-floor rescue,
    decap_power_hop, lane_arbiter — all reviewed and baked into the goldens). A
    divergence now means selection behavior CHANGED: either an intended,
    reviewed win (regenerate the golden via SCH_GD_UPDATE_GOLDENS with renders
    + measurements, per the E2×E5 anti-Goodhart discipline) or a regression
    (fix the selector).

    ⚠ FRAME (SR-742): compare ``golden.select_combo`` — the recorder's OWN frame —
    NOT ``select_lever_combo_registry``. SR-630 moved the recorded combo golden to
    the POST-rescue combo (the registry pick is PRE-rescue, and ``rescue_levers``
    can COMPOSE a kind-matched legibility lever onto it, so re-emitting under the
    pre-rescue combo produces a different sheet from the one the selector
    shipped). This gate was never updated, so on every fixture whose rescue
    actually fires it asserted two different frames against each other and was
    red BY CONSTRUCTION — ``wheatstone_bridge_rail`` failed from the commit that
    enrolled it (3f622e3a, whose subject is literally "record the POST-rescue
    combo"), never having passed once. Same class as the two emit frames
    (``feedback_sch_gd_two_emit_frames``): a lock that measures a frame no user
    receives can only lock in the wrong answer. Where the rescue is inert the two
    frames coincide, which is why the other 88 fixtures stayed green and hid it."""
    recorded = json.loads(
        (golden.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    warm(fx, load_spec(fx))     # SR-3573: time only; no record, no warm-up
    live = golden.select_combo(fx)
    assert live == recorded, (
        f"{fx}: production selection is {live!r} but the recorded combo golden "
        f"is {recorded!r} — selection changed; review + regen deliberately or fix")


def test_pre_and_post_rescue_frames_really_differ(_no_run_memo):
    """Negative control for the frame the (C) lock reads (SR-742).

    The lock above is only meaningful because the PRE-rescue registry pick and
    the POST-rescue production combo are genuinely different objects on this
    corpus. If they ever coincided everywhere, the lock would pass under either
    frame and the SR-742 defect (asserting one against a golden recorded in the
    other) would be undetectable — exactly how it hid for the 88 fixtures whose
    rescue is inert. So pin one fixture where the rescue demonstrably COMPOSES a
    lever: ``wheatstone_bridge_rail``'s golden was recorded post-rescue by
    3f622e3a and carries ``label_outward_justify`` that the registry never picks.

    A failure here is not automatically a bug — it means the rescue went inert on
    this fixture, and the (C) lock has lost its only corpus-wide guard against
    silently sliding back to the pre-rescue frame. Re-point it at another
    rescue-active fixture rather than deleting it."""
    fx = "wheatstone_bridge_rail"
    pre = reg.select_lever_combo_registry(load_spec(fx))
    post = golden.select_combo(fx)
    assert pre != post, (
        f"{fx}: rescue no longer composes onto the registry pick ({pre!r}) — "
        "re-point this control at a fixture whose rescue still fires")
    assert set(pre) < set(post), (
        f"{fx}: expected the rescue to ADD levers to {pre!r}, got {post!r}")


# ---------------------------------------------------------------------------
# (D) order-independence — permutations of the lever hand-in order
# ---------------------------------------------------------------------------

@pytest.mark.slow
@pytest.mark.parametrize("fx", ORDER_FIXTURES)
def test_registry_order_independent(fx):
    res = order_independence(
        fx,
        lambda spec, order: reg.select_lever_combo_registry(spec, levers=list(order)),
        candidate_order=list(reg.LEVERS),
        n_perms=8,
    )
    assert res.ok, f"{fx}: permuted lever order changed selection: {res.selections}"

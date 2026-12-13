"""Phase-0 invariant toolkit (B-F) for the sch_gd streamline (task 0b).

These are the REUSABLE helpers the later phases call (per the verification
ladder). Each is a thin, well-typed function over already-available sch_gd
surfaces; the phases wire them into pytest, they don't reinvent them.

  (B) lex_non_regression   — Phase 1/3/4/5: a re-baseline is legitimate only if
                             new_lex <= old_lex componentwise.
  (C) differential_run     — Phase 3: cascade vs registry, new lex-equal-or-better
                             (NOT identical, NOT strict-dominate — the registry is
                             MEANT to win on diff_pair/regulator).
  (D) order_independence   — Phase 3: shuffle lever-eval order, identical selection.
                             FAILS on today's cascade (that's the discriminator),
                             PASSES on a correct registry.
  (E) cross_consumer_lethal— Phase 4: _serialized_lex().lethal ==
                             score_schematic().lethal == new_scorer().lethal.
                             EXPECTED RED today (diff_pair 3-vs-0); goes green
                             when Phase 4 lands. DO NOT "fix" it in Phase 0.
  (F) score_equivalence    — Phase 5: incremental_score(spec) == full_score(spec)
                             AND identical selection (for the output-PRESERVING
                             sub-features; the complexity budget uses (B) instead).

Lex convention throughout: a 4-tuple ``(lethal, hard, soft, cosmetic)`` where
SMALLER is better, lexicographically (lethal dominates). This matches
``BoundaryScore.lex_tuple()`` and ``_serialized_lex``.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

from .golden import PKG_ROOT

Lex = tuple[int, int, int, int]

# the hand-authored corpus lives in the repo's test tree (golden.PKG_ROOT, SR-3090)
CORPUS = PKG_ROOT / "tests" / "datasets" / "hand_authored_references"


def load_spec(fixture: str) -> dict:
    return json.loads((CORPUS / fixture / "spec.json").read_text())


# ---------------------------------------------------------------------------
# (B) lex non-regression
# ---------------------------------------------------------------------------

def lex_le(new: Sequence[int], old: Sequence[int]) -> bool:
    """Componentwise <= over (lethal, hard, soft, cosmetic). True iff EVERY
    component of ``new`` is <= the matching component of ``old`` — the strict
    "no tier got worse" reading the handoff specifies for a legitimate
    re-baseline (a soft win that adds a lethal is NOT lex_le)."""
    return all(n <= o for n, o in zip(new, old))


def lex_lt(new: Sequence[int], old: Sequence[int]) -> bool:
    """Lexicographic strict-better (the selection objective): the first
    differing tier is smaller in ``new``."""
    return tuple(new) < tuple(old)


def lex_non_regression(old_lex: Sequence[int], new_lex: Sequence[int]) -> bool:
    """(B) A re-baseline is legitimate ONLY if ``new_lex`` is equal-or-better
    componentwise. Returns True when no tier regressed. Phases assert this and,
    on True-with-strict-improvement, require the improvement be documented."""
    return lex_le(new_lex, old_lex)


# ---------------------------------------------------------------------------
# scoring adapters (single-sourced so every helper reads the same surfaces)
# ---------------------------------------------------------------------------

def serialized_lex(spec: dict, combo: Optional[dict] = None) -> Optional[Lex]:
    """``_serialized_lex`` of the fixed-combo emit — the selector's lethal/HARD
    signal (production scorer over the serialized artifact, net-merge +
    wire-over-pin-stub + wire-body-lethal opted in)."""
    from silkroute.parts.authoring.pcb.spec_parse import parse_spec
    from silkroute.schematic.authoring.sch_gd.glue import _serialized_lex

    from .emit_cache import cached_run_once
    res = cached_run_once(spec, combo)
    circuit = parse_spec(spec, strict=False)
    lt = _serialized_lex(res, circuit)
    return tuple(lt) if lt is not None else None


#: SR-2840 (decision 2026-11-24, "lens-only"): what the surfaces that READ a finished
#: sheet add to ``score_schematic``'s defaults — ``shipped_lex`` /
#: ``score_schematic_lex`` here, i.e. the corpus floors. Never passed by a scorer
#: call that decides what to emit (the ship guards, ``glue._ship_frame_lex_cost``,
#: ``registry_frames``, ``label_justify_guard`` and the selector's
#: ``_serialized_lex`` all keep the bare defaults), so emission is byte-identical
#: and the lens reports without re-ranking. The MCP ``score_schematic`` report
#: stays on the bare production frame too: ``refine_region`` gates on that frame
#: and its reported lex must re-score through the report
#: (``schematic_inspect._lens_kwargs``).
READER_LENS_KWARGS: dict = {"own_pin_tip_ends_clear_of_name": True}


def shipped_lex(spec: dict, combo: dict | None = None) -> Lex | None:
    """Lex of the sheet a user receives for ``spec`` under ``combo`` — the golden
    emit (``golden.emit_shipped``: the shipped build serialized under the SHIP
    frame) — scored with the same canonical ``score_schematic`` defaults
    ``serialized_lex`` uses.

    SR-628: the corpus lethal/HARD floor asserts on THIS, not on ``serialized_lex``.
    The two frames measurably diverge wherever a final-emit fix is load-bearing
    (tps65263 reads (0,3,..) on the selector frame vs (0,1,..) in the artifact —
    both its ``label_over_annotation`` HARDs are cleared by the final-emit
    settings), and a gate that measures something other than the shipped artifact
    is not asserting its thing. ``serialized_lex`` (the SELECTOR's cheap
    score-frame signal) deliberately stays on the legacy frame — see
    ``scoring._serialized_lex``'s docstring for why the split exists.

    SR-2368: this used to re-assemble the ship frame by hand — its own
    ``serialize_to_file`` call over the RAW ``cached_run_once`` build — and so
    missed ``selection.ship_build`` (SR-2124's member-body repair, SR-2209's label
    flip) and every ship-only serialize rung added after SR-1710 (SR-2003, SR-2077,
    SR-2167, SR-2314, ``net_intent``). Measured on main 87bf13a9, its
    production lex differed from the shipped sheet's on 29 of 101 fixtures (17
    on ``ship_build`` alone). It now scores the golden's own text, so the two
    cannot drift.

    SR-2840: read through ``READER_LENS_KWARGS`` — a wire that ends on a pin's own
    tip is not charged for the name's keepout overhang. That is a property of how
    this floor READS the finished sheet; the scorer calls inside emission keep the
    bare defaults, so the text scored here is unchanged.

    The emit cache hands back a private deep copy (SR-896), so the ship frame's
    in-place geometry moves never poison the memo."""
    import tempfile

    from silkroute.parts.authoring.pcb.spec_parse import parse_spec
    from silkroute.schematic.authoring.sch.boundary_score import score_schematic

    from .golden import emit_shipped
    circuit = parse_spec(spec, strict=False)
    try:
        text = emit_shipped(spec, combo)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "shipped.kicad_sch"
            out.write_text(text)
            return tuple(score_schematic(out, spec=circuit,
                                         **READER_LENS_KWARGS).lex_tuple())
    except Exception:
        return None


def score_schematic_lex(spec: dict, combo: Optional[dict] = None,
                        **score_kwargs) -> Optional[Lex]:
    """``boundary_score.score_schematic`` of the fixed-combo emit, with its
    DEFAULT detector flags. Post-Phase-4 those defaults ARE the canonical lethal
    surface (net_merge / wire_over_pin_stub / wire_body_lethal all ON), so this
    bare-scorer consumer now AGREES with ``_serialized_lex`` on every fixture —
    it is the (E) agreement check's other consumer, and historically disagreed
    with ``_serialized_lex`` on diff_pair (3-vs-0 lethal) before unification.

    SR-2840: like ``shipped_lex`` it reads through ``READER_LENS_KWARGS`` (SOFT
    only — the lethal the (E) check compares cannot move); a caller's own
    ``score_kwargs`` win."""
    import tempfile

    from silkroute.parts.authoring.pcb.spec_parse import parse_spec
    from silkroute.schematic.authoring.sch.boundary_score import score_schematic
    from silkroute.schematic.authoring.sch_gd.serialize import serialize_to_file

    from .emit_cache import cached_run_once
    res = cached_run_once(spec, combo)
    circuit = parse_spec(spec, strict=False)
    try:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "cand.kicad_sch"
            serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                              driven_power_nets=getattr(res, "driven_power_nets", None))
            return tuple(score_schematic(
                out, spec=circuit, **{**READER_LENS_KWARGS, **score_kwargs}).lex_tuple())
    except Exception:
        return None


def select_combo(spec: dict) -> dict:
    # Slice 6: the registry is THE selector (the cascade is deleted).
    from silkroute.schematic.authoring.sch_gd.registry import select_lever_combo_registry
    return dict(select_lever_combo_registry(spec))


# ---------------------------------------------------------------------------
# (C) differential parallel-run (Phase 3: cascade vs registry)
# ---------------------------------------------------------------------------

@dataclass
class DifferentialResult:
    fixture: str
    old_lex: Lex
    new_lex: Lex
    old_combo: dict
    new_combo: dict
    ok: bool          # new is lex-equal-or-better (never regressed)
    strict_win: bool  # new strictly beats old (must be a reviewed, intended win)


def differential_run(
    fixture: str,
    old_select: Callable[[dict], dict],
    new_select: Callable[[dict], dict],
    lex_of: Callable[[dict, dict], Lex],
) -> DifferentialResult:
    """(C) Run BOTH selectors on ``fixture``; assert the NEW combo is
    lex-equal-or-better (componentwise) — NOT identical and NOT required to
    strict-dominate. ``old_select``/``new_select`` map spec->combo;
    ``lex_of(spec, combo)`` scores a combo (use ``serialized_lex``).

    The ONLY intended strict wins are the lane arbiter's two fixtures
    (``regulator_with_fb_and_indicator`` / ``mosfet_gate_drive``, Phase-3
    slice 5); anywhere else a strict win is a RED flag, not a feature
    (kickoff E2×E5 — Phase 3 is selection-preserving). A regression fails.
    Slice 1's gate is stronger still: combo IDENTITY on the whole corpus
    (tests/test_sch_gd_registry.py)."""
    spec = load_spec(fixture)
    oc, nc = old_select(spec), new_select(spec)
    ol, nl = lex_of(spec, oc), lex_of(spec, nc)
    ok = lex_le(nl, ol)
    return DifferentialResult(fixture, ol, nl, oc, nc, ok, lex_lt(nl, ol))


# ---------------------------------------------------------------------------
# (D) order-independence (Phase 3: shuffle lever-eval order)
# ---------------------------------------------------------------------------

@dataclass
class OrderIndependenceResult:
    fixture: str
    selections: list[dict]
    ok: bool   # all permutations selected the same combo


def order_independence(
    fixture: str,
    select_with_order: Callable[[dict, list], dict],
    candidate_order: list,
    *,
    n_perms: int = 8,
    seed: int = 0,
) -> OrderIndependenceResult:
    """(D) Shuffle the lever-evaluation order ``n_perms`` times (seeded) and
    assert the SAME combo is selected every time. ``select_with_order(spec,
    order)`` runs the selector with a given candidate ordering.

    EXPECTED to FAIL on today's order-dependent cascade (that is the
    discriminator); PASSES on a correct order-independent registry. A Phase-3
    selector that accepts a candidate-order argument plugs straight in. Until
    Phase 3 exists, call it with a shim that ignores order to confirm the
    HARNESS itself is sound, then with the real selector to watch it go red."""
    spec = load_spec(fixture)
    rng = random.Random(seed)
    sels: list[dict] = []
    base = list(candidate_order)
    for _ in range(n_perms):
        order = base[:]
        rng.shuffle(order)
        sels.append(select_with_order(spec, order))
    # canonical-compare dicts (order-insensitive)
    canon = {tuple(sorted(s.items())) for s in sels}
    return OrderIndependenceResult(fixture, sels, len(canon) == 1)


# ---------------------------------------------------------------------------
# (E) cross-consumer agreement (Phase 4: one lethal definition)
# ---------------------------------------------------------------------------

@dataclass
class CrossConsumerResult:
    fixture: str
    serialized_lethal: Optional[int]
    score_schematic_lethal: Optional[int]
    agree: bool
    detail: str


def cross_consumer_lethal(fixture: str, combo: Optional[dict] = None,
                          *, score_kwargs: Optional[dict] = None) -> CrossConsumerResult:
    """(E) Compare ``_serialized_lex().lethal`` to ``score_schematic().lethal``
    for the same emit. EXPECTED RED today on at least one fixture (the kickoff's
    diff_pair 3-vs-0): the selector opts into detectors (net_merge,
    wire_over_pin_stub, wire_body_lethal) the bare scorecard scorer does not, so
    "lethal" has two definitions. This goes green EXACTLY when Phase 4 unifies
    the surface. DO NOT "fix" it in Phase 0 — capture the disagreement as the
    Phase-4 tripwire.

    ``score_kwargs`` lets a caller align the flags (proving the disagreement is
    purely the opted-in detectors, not a deeper bug)."""
    spec = load_spec(fixture)
    slex = serialized_lex(spec, combo)
    sschem = score_schematic_lex(spec, combo, **(score_kwargs or {}))
    sl = slex[0] if slex else None
    cl = sschem[0] if sschem else None
    agree = sl == cl
    return CrossConsumerResult(
        fixture, sl, cl, agree,
        f"serialized_lex.lethal={sl} score_schematic.lethal={cl} "
        f"({'AGREE' if agree else 'DISAGREE — Phase-4 tripwire'})",
    )


# ---------------------------------------------------------------------------
# (F) score-equivalence (Phase 5: incremental == full)
# ---------------------------------------------------------------------------

@dataclass
class ScoreEquivalenceResult:
    fixture: str
    full_lex: Lex
    incr_lex: Lex
    full_combo: dict
    incr_combo: dict
    score_equal: bool
    combo_equal: bool
    ok: bool


def score_equivalence(
    fixture: str,
    full_score: Callable[[dict, dict], Lex],
    incremental_score: Callable[[dict, dict], Lex],
    full_select: Callable[[dict], dict],
    incremental_select: Callable[[dict], dict],
) -> ScoreEquivalenceResult:
    """(F) For the OUTPUT-PRESERVING Phase-5 sub-features (incremental rescoring,
    trigger-gated pruning): the incremental scorer must equal the full scorer on
    the same combo, AND the incremental selector must pick the same combo. (The
    complexity budget, which CAN drop a winning candidate, is behavior-changing
    and uses (B) lex-non-regression + a documented bound instead — not this.)"""
    spec = load_spec(fixture)
    fc, ic = full_select(spec), incremental_select(spec)
    fl, il = full_score(spec, fc), incremental_score(spec, ic)
    se = tuple(fl) == tuple(il)
    ce = fc == ic
    return ScoreEquivalenceResult(fixture, fl, il, fc, ic, se, ce, se and ce)


if __name__ == "__main__":
    # Smoke: (B) truth table + (E) on a couple of fixtures.
    assert lex_non_regression((1, 2, 3, 4), (1, 2, 3, 4))     # equal ok
    assert lex_non_regression((1, 2, 3, 4), (1, 2, 3, 3))     # cosmetic better
    assert not lex_non_regression((0, 0, 0, 0), (1, 0, 0, 0)) # lethal worse
    assert lex_lt((0, 5, 9, 9), (1, 0, 0, 0))                 # lethal dominates
    print("(B) lex truth table OK")

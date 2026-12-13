"""Oracle-driven placement search (the user's ask: the fanout doesn't check for wire-on-wire
problems to find an optimal placement). Two pieces:

  * ``score_placement`` — score a built geom on its WIRE-placement defects (crossings, wire-through-
    body / -foreign-pin / -own-power-body) IN MEMORY: serialize + run the production ``diagnose``
    detector pass (pure Python, no kicad-cli), so a candidate costs ~a diagnose, not a full measure.
  * ``best_strategy`` — given a build callback that takes a ``strategy`` dict, run each candidate
    strategy, score it, and return the lowest-scoring one (ties broken toward the earliest = the
    current default), so the placer PICKS its layout instead of hard-coding one.

This generalises the hand-found divider-deepest tuning: feed the strategies as candidates and the
oracle reproduces the best automatically.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from kicad_mcp.authoring.sch_gd.serialize import serialize

# Weights for the wire-placement defects the user cares about (lower score = cleaner wiring).
# Lethal connection-class defects dominate; the own-power-body graze is a soft tiebreaker.
_WIRE_WEIGHTS = {
    "inter_net_wire_crossing": 1.0,
    "wire_through_body": 2.0,
    "wire_through_foreign_pin": 2.0,
    "wire_through_own_power_body": 0.25,
}
_SER_KW = dict(paper="A4", center_on_page=True, relocate_crossing_stubs=True, horizontal_fields=True)


# Legibility term: a small per-glyph clutter cost on power symbols + net labels. A staircase-fanned
# decap group draws N rail markers + N GND glyphs; the parallel comb draws ONE of each + by-name pin
# markers — so the comb scores LOWER on clutter even though wire-score can't see the de-staircase.
# Weight is sub-unit so it only tips otherwise-close candidates (it never overrides a real crossing).
_GLYPH_CLUTTER_W = 0.4


_TIERS = ("lethal", "hard", "soft", "cosmetic")


def _netlist_broken(geom, parts, cat, netlist_spec):
    """1 if the built geometry's emitted netlist does NOT match ``netlist_spec`` (the raw spec dict),
    else 0. Pure in-process union-find (no kicad-cli) via ``emitted_netlist_inprocess`` — the same
    coincidence-based connectivity the gate's netlist tier uses. This is the signal the GEOMETRIC lex
    is BLIND to: a routed leg that touches a foreign-net wire bonds the two nets (a SHORT) without
    adding any geometric crossing/through-body defect, so the lex alone would happily pick the broken
    board (issue: ``route_vconf`` legs short on dense edges). Gating on it makes the search genuinely
    improvement-or-no-op against the REAL gate, not just the geometric subset."""
    from types import SimpleNamespace
    from kicad_mcp.authoring.sch_gd.verification.netlist import (
        emitted_netlist_inprocess, spec_netlist, compare,
    )
    run = SimpleNamespace(geometry=geom, catalog=cat, parts=parts)
    try:
        emitted = emitted_netlist_inprocess(run, netlist_spec)
        ok, _diff = compare(emitted, spec_netlist(netlist_spec))
    except Exception:
        return 1                                          # un-scorable ⇒ treat as broken (never pick)
    return 0 if ok else 1


def score_placement(geom, parts, cat, diag_spec, *, netlist_spec=None, glyph_clutter_w=_GLYPH_CLUTTER_W,
                    exempt=None):
    """Score a built ``geom`` for the oracle (lower is better) + the diag dict. The score is a
    ``(netlist_broken, lex, clutter)`` TRIPLE compared lexicographically:

      * ``netlist_broken`` = 0 if the emitted netlist matches ``netlist_spec`` (the raw spec dict),
        else 1 — the DOMINANT term, so a candidate that SHORTS or splits a net can never beat a
        netlist-whole one regardless of how clean its geometry looks. The geometric lex below is blind
        to net-merge (a leg touching foreign copper bonds nets with no geometric defect), so without
        this term the search is NOT improvement-or-no-op against the real gate. ``None`` ⇒ no netlist
        gate (term pinned to 0; the legacy behaviour for standalone scoring).
      * ``lex`` = the PRODUCTION lex ``(lethal, hard, soft, cosmetic)`` defect counts from the same
        ``diagnose`` pass the gate uses (run IN MEMORY — pure Python, no kicad-cli). Comparing on the
        real lex GUARANTEES the search never picks a layout the gate scores worse.
      * ``clutter`` = a small glyph-clutter tiebreaker (``glyph_clutter_w × (power_symbols + labels)``)
        — the staircase fan draws N rail markers + N GND glyphs, the parallel comb draws ONE of each,
        so when two layouts TIE on the production lex the comb (fewer glyphs) wins. It only ever breaks
        ties, never overrides a real defect.

    ``exempt`` (optional) = a predicate ``violation -> bool``; a violation it accepts is dropped from
    the RANKING lex (not from the reported ``diag``). This encodes a DELIBERATE, user-endorsed motif
    cost — e.g. a co-pin decap BANK's ``critical_attach_far`` (the caps sit a bus-length off the pin to
    draw as one clean comb; the proximity term is a PCB-layout-intent heuristic the user has chosen to
    trade for schematic legibility). Scoped + explicit so the search can pick the bank without globally
    weakening the gate; the unexempted lex is still what the cluster REPORTS.

    ``diag_spec`` = ``parse_spec(spec)``. Returns ``((netlist_broken, lex_tuple, clutter), diag)``."""
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    txt = serialize(geom, parts, cat, **_SER_KW)
    fd, path = tempfile.mkstemp(suffix=".kicad_sch")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(txt)
        diag = diagnose(Path(path), diag_spec)
    finally:
        os.unlink(path)
    counts = {t: 0 for t in _TIERS}
    for v in diag["violations"]:
        if v.get("tier") in counts and not (exempt and exempt(v)):
            counts[v["tier"]] += 1
    lex = tuple(counts[t] for t in _TIERS)
    clutter = glyph_clutter_w * (len(geom.power_symbols) + len(geom.labels))
    nl_broken = _netlist_broken(geom, parts, cat, netlist_spec) if netlist_spec is not None else 0
    return (nl_broken, lex, clutter), diag


def _score_str(score):
    nl_broken, lex, clutter = score
    return f"{'BROKEN ' if nl_broken else ''}lex={lex} clutter={clutter:.1f}"


def best_strategy(build, strategies, diag_spec, *, netlist_spec=None, label=lambda s: str(s), log=None,
                  exempt=None):
    """Run ``build(strategy)`` (returns (geom, parts, cat)) for each candidate strategy, score it,
    and return ``(best_strategy, best_geom, best_parts, results)``. ``results`` is a list of
    ``(strategy, score)`` in input order. The FIRST strategy should be the current default, so an
    equal-scoring search is a no-op (ties keep the earlier = default). ``netlist_spec`` (the raw spec
    dict) gates out netlist-broken candidates as the dominant score term — pass it so the search is
    improvement-or-no-op against the REAL gate, not just the geometric lex. ``exempt`` (optional) =
    ``(strategy, geom, parts, cat) -> (violation -> bool)`` predicate factory, letting a candidate drop
    a deliberate, user-endorsed cost (the decap-bank ``critical_attach_far``) from its RANKING lex."""
    results, best = [], None
    for i, strat in enumerate(strategies):
        geom, parts, cat = build(strat)
        ex = exempt(strat, geom, parts, cat) if exempt else None
        score, _ = score_placement(geom, parts, cat, diag_spec, netlist_spec=netlist_spec, exempt=ex)
        results.append((strat, score))
        if log:
            log(f"    [{label(strat)}] {_score_str(score)}")
        if best is None or score < best[3]:               # tuple compare; ties keep the earlier (default)
            best = (strat, geom, parts, score)
    return best[0], best[1], best[2], results

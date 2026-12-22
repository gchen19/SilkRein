"""SR-1866 / SR-1944 — the score-gated last actor behind ``label_outward_justify``.

Outward justification (on by default for posed specs since SR-1866) makes a
left-facing pin's label read away from the part instead of back over its pin
name. On the 31 saved arm-E specs that cleared 101 HARDs (labels inside bodies
and over pin text). But it moves label TEXT, and the power-glyph placers
upstream never treat labels as obstacles, so on a few sheets a neighbouring
pin's rail glyph now sits on the flipped text: LETHAL ``power_glyph_on_label``.
That was 6 new on the same 31 specs, and SR-1944's 5-part repro.

This pass runs on the FINAL artifact. It scores the emitted sheet with the
production scorer, takes every ``power_glyph_on_label`` whose label is one the
lever flipped (``justify == "right"``), reverts just those labels to the default
justify, re-serializes, and keeps the result only if the lex tuple strictly
improves. A reverted label is back where it was before SR-1866 (a HARD at worst)
instead of a LETHAL. Every other flipped label keeps the fix. The pass is
rotation- and justify-only and last-actor, so nothing upstream moves.
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from ..sch.uuids import deterministic_uuid

_MAX_ROUNDS = 3


def _flipped(lab) -> bool:
    """A pin label the lever justified outward. Template PORT labels carry their own
    ``justify="right"`` on every build (Scope D) and are not this pass's to undo."""
    return (getattr(lab, "justify", "") or "") == "right" and not getattr(lab, "is_port", False)


def lever_on(spec, levers) -> bool:
    """``label_outward_justify`` as ``_run_once`` resolves it (SR-1866 AUTO).

    ``None`` (the default) means ON for a POSED spec (one with ``draw`` entries) and
    OFF otherwise; an explicit True/False from the caller or a selector candidate
    wins. A left-facing pin's label is emitted at rotation 180, and KiCad takes a
    horizontal label's text direction from justify, not rotation, so under the
    old default its text ran back across the pin name. No routine-corpus spec
    carries ``draw``, so the committed goldens are byte-identical.
    """
    v = (levers or {}).get("label_outward_justify")
    return bool((spec or {}).get("draw")) if v is None else bool(v)


def _offenders(sc, geometry) -> list[int]:
    from ..sch.boundary_score import ViolationKind
    by_uuid = {deterministic_uuid(f"label/{i}/{lab.net}"): i
               for i, lab in enumerate(geometry.labels) if _flipped(lab)}
    out = []
    for v in sc.all():
        if v.kind is ViolationKind.POWER_GLYPH_ON_LABEL:
            out += [by_uuid[u] for u in v.items if u in by_uuid]
    return sorted(set(out))


def guard_flipped_labels(geometry, out: Path, spec, reserialize: Callable[[], None],
                         diag=None) -> list[str]:
    """Revert flipped labels a foreign rail glyph lands on; see the module
    docstring. Returns the nets of the reverted labels (empty ⇒ file untouched)."""
    from ..sch.boundary_score import score_schematic

    if not any(_flipped(lab) for lab in geometry.labels):
        return []
    before = score_schematic(out, spec=spec)
    reverted: list[str] = []
    for _ in range(_MAX_ROUNDS):
        idx = _offenders(before, geometry)
        if not idx:
            break
        saved = {i: geometry.labels[i].justify for i in idx}
        for i in idx:
            geometry.labels[i].justify = ""
        reserialize()
        after = score_schematic(out, spec=spec)
        if after.lex_tuple() < before.lex_tuple():
            reverted += [geometry.labels[i].net for i in idx]
            before = after
            continue
        for i, j in saved.items():            # no strict gain: put the flip back
            geometry.labels[i].justify = j
        reserialize()
        break
    if diag is not None and reverted:
        diag.record(component="label_justify_guard", subject="(sheet)",
                    decision="reverted", rule="power_glyph_on_label",
                    rationale=f"kept {sorted(reverted)} at default justify — a "
                              f"foreign rail glyph sits on the outward text")
    return reverted


def _lethal(out: Path, spec) -> int:
    from ..sch.boundary_score import score_schematic
    return len(score_schematic(out, spec=spec).lethal)


def ship_outward(build: Callable, serialize: Callable, out: Path, spec, levers,
                 diag=None):
    """The posed-build ship path under the SR-1866 AUTO default.

    ``build(levers) -> RunResult`` and ``serialize(res)`` are the bridge's own steps.
    Builds with outward justification, runs :func:`guard_flipped_labels`, and then
    applies a LETHAL veto: if the result carries more LETHALs than the same spec
    built with the lever OFF, ship the OFF build instead. Outward text also steers
    the upstream slide/refine passes (justify-aware footprints), and on a few
    sheets those move an UNflipped label under a rail glyph, which the per-label
    revert cannot reach (SR-1944). The veto guarantees that the default never adds a
    misleading-connectivity defect; it runs only when the ON build has a LETHAL.
    Returns the shipped RunResult.
    """
    res = build(levers)
    serialize(res)
    guard_flipped_labels(res.geometry, out, spec, lambda: serialize(res), diag=diag)
    if "label_outward_justify" in (levers or {}):
        return res                       # the caller chose; no veto
    n_on = _lethal(out, spec)
    if not n_on:
        return res
    off = build({**(levers or {}), "label_outward_justify": False})
    serialize(off)
    if _lethal(out, spec) < n_on:
        if diag is not None:
            diag.record(component="label_justify_guard", subject="(sheet)",
                        decision="vetoed", rule="lethal_veto",
                        rationale="outward labels raised LETHAL vs the "
                                  "lever-off build; shipped lever-off")
        return off
    serialize(res)
    return res

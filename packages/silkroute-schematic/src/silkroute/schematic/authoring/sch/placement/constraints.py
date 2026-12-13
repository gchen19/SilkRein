"""Per-part placement_hint + purpose → soft/hard constraint lists.

Phase 4c-text-1 R22. Each :class:`~kicad_mcp.authoring.sch.placement_hint.PlacementConstraint`
is bucketed by whether it's a *soft* cue (becomes an extra attractive
edge in the FR loop) or a *hard* cue (clamped post-K-series in
``hint_apply``):

- Soft: ``near``, ``within`` *without* a pad number.
- Hard: every ``HARD_CONSTRAINT_KIND`` (``adjacent_to``, ``top_edge``,
  ``bottom_edge``, ``avoid_left``, ``avoid_right``) plus ``within`` *with*
  a pad number — pad presence anchors the part to that pad's world
  coordinate, not just an attractive pull.

Decision #6: the parser runs on two channels per part — the explicit
``placement_hint`` field at full weight, and the prose ``purpose``
field at half weight. ``purpose``-derived cues are softer because the
field is meant for human-readable annotation, not layout authority.
"""
from __future__ import annotations

from typing import Optional

from silkroute.core.authoring.pcb.spec_model import PartSpec
from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for
from silkroute.parts.authoring.sch.symbol_catalog import SymbolCatalog

from ..placement_hint import (
    HARD_CONSTRAINT_KINDS,
    PlacementConstraint,
    parse_placement_hint,
)


def pads_per_ref_index(
    refs: list[str],
    parts_by_ref: dict[str, PartSpec],
    catalog: SymbolCatalog,
) -> dict[str, set[str]]:
    """Return ``ref -> {pad_number, …}`` for every ref.

    Failed catalog lookups produce an empty set so the parser silently
    drops constraints referencing unknown pads.
    """
    out: dict[str, set[str]] = {}
    for ref in refs:
        part = parts_by_ref[ref]
        lib = part.symbol or default_symbol_for(part.ref, part.footprint)
        try:
            out[ref] = set(catalog.pin_numbers(lib))
        except Exception:
            out[ref] = set()
    return out


def _is_hard(c: PlacementConstraint) -> bool:
    """A constraint is hard if it's an unambiguous clamp kind or
    a pad-anchored ``within``. Pad-less ``within`` stays soft."""
    if c.kind in HARD_CONSTRAINT_KINDS:
        return True
    return c.kind == "within" and c.pad_num is not None


def parse_constraints(
    refs: list[str],
    parts_by_ref: dict[str, PartSpec],
    catalog: SymbolCatalog,
    *,
    pads_per_ref: Optional[dict[str, set[str]]] = None,
) -> tuple[
    dict[str, list[PlacementConstraint]],
    dict[str, list[PlacementConstraint]],
    dict[str, set[str]],
]:
    """Return ``(soft_by_ref, hard_by_ref, pads_per_ref)``.

    ``pads_per_ref`` may be supplied if the caller already has it (e.g.
    when downstream stages also need it); otherwise it's computed here.
    Returned in the tuple for downstream reuse so we never resolve pad
    numbers twice.
    """
    ref_set = set(refs)
    if pads_per_ref is None:
        pads_per_ref = pads_per_ref_index(refs, parts_by_ref, catalog)

    soft: dict[str, list[PlacementConstraint]] = {r: [] for r in refs}
    hard: dict[str, list[PlacementConstraint]] = {r: [] for r in refs}

    for ref in refs:
        part = parts_by_ref[ref]
        cs: list[PlacementConstraint] = []
        cs.extend(parse_placement_hint(
            part.placement_hint, ref_set, pads_per_ref, weight_scale=1.0,
        ))
        cs.extend(parse_placement_hint(
            part.purpose, ref_set, pads_per_ref, weight_scale=0.5,
        ))
        for c in cs:
            (hard if _is_hard(c) else soft)[ref].append(c)

    return soft, hard, pads_per_ref

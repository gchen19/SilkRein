"""SR-717 — a SEPARATED multi-unit part must be visible to everything that reserves
space, at its true extent.

SR-658 stopped ``ltm4644``'s four units being emitted coincident (which fused all
nine power rails) by giving each unit a world offset. But nothing downstream was
told the part had grown: ``catalog.body_bbox`` is whole-symbol and unit-BLIND, so
``body_world_bbox`` reported the part ending where UNIT 1 ends while unit 4 sat
+101.6 mm further right. Placement, the keepout passes and the label/annotation
placers all reserved that stale box, and other parts' glyphs were placed on top of
units 2..4 — 5 of the 7 residual HARDs.

Three gates here, matching the three seams the fix touches. The end-to-end
assertion (ltm4644 at lethal/HARD (0, 0)) lives in
``test_sch_gd_corpus_lethal_floor.py``, which this change un-deselects.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch.geometry import (
    body_world_bbox,
    unit_body_world_bboxes,
    unit_world_offsets,
)
from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
from kicad_mcp.authoring.sch_gd.verification.golden import load_spec


def _separated_part():
    """The corpus's separated multi-unit part + its lib id, or skip."""
    from kicad_mcp.authoring.pcb_writer import default_symbol_for
    res = cached_run_once(load_spec("ltm4644"))
    for ref, p in res.parts.items():
        lib = p.symbol or default_symbol_for(p.ref, p.footprint)
        offs = unit_world_offsets(p, res.catalog)
        if any(dx or dy for dx, dy in offs.values()):
            return res, ref, p, lib, offs
    pytest.skip("no separated multi-unit part in the corpus")


def test_body_bbox_spans_every_emitted_unit():
    """The reported box must reach the LAST unit, not stop at the first."""
    res, _ref, part, lib, offs = _separated_part()
    x0, _y0, x1, _y1 = body_world_bbox(part, lib, res.catalog)
    lx0, _, lx1, _ = res.catalog.body_bbox(lib)
    one_unit_wide = lx1 - lx0
    max_off = max(dx for dx, _ in offs.values())
    assert max_off > 0, "fixture no longer separates its units"
    # Width must cover one unit PLUS the furthest unit's offset. Before SR-717 it
    # was exactly one_unit_wide — the part looked ~101.6 mm narrower than it is.
    assert x1 - x0 == pytest.approx(one_unit_wide + max_off, abs=0.01)


def test_per_unit_boxes_are_returned_for_a_separated_part():
    """Callers that EXEMPT the part's own body need the units split: exempting the
    union would let the part's own caption land on its own siblings, which the
    scorer (which sees one body per unit in the emitted file) reads as
    ``annotation_over_foreign_body``."""
    res, _ref, part, lib, offs = _separated_part()
    boxes = unit_body_world_bboxes(part, lib, res.catalog)
    assert set(boxes) == set(offs), "one box per emitted unit"
    assert len(boxes) > 1
    # Each unit's box is the body shifted by that unit's offset, and their union
    # is exactly what body_world_bbox reports.
    ux0 = min(b[0] for b in boxes.values())
    ux1 = max(b[2] for b in boxes.values())
    bx0, _, bx1, _ = body_world_bbox(part, lib, res.catalog)
    assert (ux0, ux1) == pytest.approx((bx0, bx1), abs=0.01)


@pytest.mark.parametrize("fixture", ["opamp_noninverting", "lm2662"])
def test_unseparated_parts_report_no_per_unit_boxes(fixture):
    """``{}`` for everything that is NOT separated — including the coincident
    op-amp gate+supply-unit pattern, whose units are MEANT to share an anchor. That
    empty return is what keeps every caller's existing single-box path (and so the
    emitted bytes) unchanged for the rest of the corpus."""
    from kicad_mcp.authoring.pcb_writer import default_symbol_for
    res = cached_run_once(load_spec(fixture))
    for ref, p in res.parts.items():
        lib = p.symbol or default_symbol_for(p.ref, p.footprint)
        assert unit_body_world_bboxes(p, lib, res.catalog) == {}, ref


def test_column_bus_span_test_rejects_a_span_with_something_in_it():
    """``collinear_power_runs(span_is_clear=…)`` must only ever WIDEN the run when
    the span is genuinely empty. The strict 2.54 mm gap was a proxy for that; the
    callback replaces the proxy, so it has to reject an occupied span itself —
    the actor's accept gate cannot catch it (it compares the endpoint-only
    in-process netlist partition, blind to a pin met by a segment's INTERIOR)."""
    from kicad_mcp.authoring.sch_gd.ir import PowerSym
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_cleanup import (
        collinear_power_runs,
    )
    syms = [PowerSym(net="GND", at=(10.0, y)) for y in (0.0, 5.08, 10.16)]
    # Default (proxy) behaviour: 5.08 > 2.6 ⇒ three singletons ⇒ no runs.
    assert collinear_power_runs(syms) == []
    # A callback that proves the spans empty joins them into one run...
    joined = collinear_power_runs(syms, span_is_clear=lambda a, b: True)
    assert [len(r[2]) for r in joined] == [3]
    # ...and one that reports the span occupied must NOT.
    assert collinear_power_runs(syms, span_is_clear=lambda a, b: False) == []
    # A raising callback is treated as "not clear" (never as permission).
    def _boom(a, b):
        raise RuntimeError("nope")
    assert collinear_power_runs(syms, span_is_clear=_boom) == []

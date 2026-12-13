"""SR-3657 — the selector counts a wire-over-glyph short once per wire RUN.

KiCad writes one ``(wire …)`` per straight segment, and the scorer reports
``WIRE_OVER_POWER_GLYPH`` per (glyph, segment). On ``indicator_not_anchored``
the ``{decap_anchor}`` candidate's EN wire turns a corner inside the GND
PWR_FLAG's box, so that one short read as two. Once SR-3649 repaired the
baseline's detached flag (``{}``: 2 -> 1), the monotone guard in
``_pick_best_lever_run`` refused ``{decap_anchor}`` and the fold took
``connection_aware_orient`` as an overlay "reduction" — the selection moved
to a worse sheet. These tests pin the count and the guard outcome.
"""
from __future__ import annotations

from types import SimpleNamespace

from silkroute.schematic.authoring.sch_gd.overlay_runs import (
    overlay_count_by_run,
    wire_endpoints,
)

from kicad_mcp.authoring.sch.boundary_score_model import ViolationKind

_OV = ViolationKind.WIRE_OVER_POWER_GLYPH
_BODY = ViolationKind.POWER_GLYPH_ON_BODY
_KINDS = (_OV, _BODY)


def _v(kind, *items):
    return SimpleNamespace(kind=kind, items=items)


def _k(x, y):
    return (round(x * 100), round(y * 100))


# EN wire bending at (137.16, 111.76) inside the flag's box, as the sheet has it,
# plus an unrelated wire elsewhere.
_WIRES = {
    "seg-a": (_k(138.43, 111.76), _k(137.16, 111.76)),
    "seg-b": (_k(137.16, 111.76), _k(137.16, 121.92)),
    "other": (_k(120.0, 100.0), _k(120.0, 110.0)),
}

# The flag's glyph box holds the bend at (137.16, 111.76); "gnd" holds nothing.
_BOXES = {"flag": (134.6, 110.5, 137.5, 114.3)}


def _IN(glyph, p):
    box = _BOXES.get(glyph)
    return box is not None and box[0] <= p[0] / 100 <= box[2] and box[1] <= p[1] / 100 <= box[3]


def test_bent_wire_across_one_glyph_is_one_short():
    vs = [_v(_OV, "flag", "seg-a/0"), _v(_OV, "flag", "seg-b/0")]
    assert overlay_count_by_run(vs, _KINDS, _WIRES, _IN) == 1


def test_item_order_does_not_matter():
    vs = [_v(_OV, "seg-a/0", "flag"), _v(_OV, "flag", "seg-b/0")]
    assert overlay_count_by_run(vs, _KINDS, _WIRES, _IN) == 1


def test_two_separate_wires_across_one_glyph_stay_two():
    vs = [_v(_OV, "flag", "seg-a/0"), _v(_OV, "flag", "other/0")]
    assert overlay_count_by_run(vs, _KINDS, _WIRES, _IN) == 2


def test_one_wire_across_two_glyphs_stays_two():
    vs = [_v(_OV, "flag", "seg-a/0"), _v(_OV, "gnd", "seg-b/0")]
    assert overlay_count_by_run(vs, _KINDS, _WIRES, _IN) == 2


def test_wires_joined_away_from_the_glyph_stay_two():
    """max38641's shape: two collinear wires both cross a GND glyph and share
    an endpoint 25 mm away. Two conductors over the glyph, not one bend."""
    wires = {"a": (_k(138.43, 109.22), _k(166.37, 109.22)),
             "b": (_k(166.37, 109.22), _k(125.73, 109.22))}
    boxes = {"gnd": (139.7, 107.9, 142.2, 110.5)}

    def inside(g, p):
        x0, y0, x1, y1 = boxes[g]
        return x0 <= p[0] / 100 <= x1 and y0 <= p[1] / 100 <= y1

    vs = [_v(_OV, "gnd", "a/0"), _v(_OV, "gnd", "b/0")]
    assert overlay_count_by_run(vs, _KINDS, wires, inside) == 2


def test_other_overlay_kinds_and_foreign_kinds():
    vs = [_v(_BODY, "flag", "U1"), _v(_BODY, "flag", "U2"),
          _v(ViolationKind.INTER_NET_WIRE_CROSSING, "seg-a/0", "other/0")]
    assert overlay_count_by_run(vs, _KINDS, _WIRES, _IN) == 2


def test_unknown_wire_counts_per_violation():
    """A wire the endpoint map does not know is never merged."""
    vs = [_v(_OV, "flag", "ghost/0"), _v(_OV, "flag", "ghost2/0")]
    assert overlay_count_by_run(vs, _KINDS, _WIRES, _IN) == 2


def test_wire_endpoints_reads_the_sheet():
    from silkroute.core import sexpr
    tree = sexpr.loads(
        '(kicad_sch (wire (pts (xy 138.4300 111.7600) (xy 137.1600 111.7600))'
        ' (stroke (width 0) (type default)) (uuid "u1")))')
    assert wire_endpoints(tree) == {"u1": (_k(138.43, 111.76), _k(137.16, 111.76))}


def test_indicator_not_anchored_candidates_compare_like_for_like():
    """The real fixture: ``{decap_anchor}`` ties the repaired ``{}`` baseline on
    overlay, so the base pick is ``{decap_anchor}`` again, and orient is no
    strict overlay reduction against it."""
    from silkroute.schematic.authoring.sch_gd import selection as S
    from silkroute.schematic.authoring.sch_gd.registry_levers import _metrics
    from silkroute.schematic.authoring.sch_gd.verification.golden import load_spec

    from kicad_mcp.authoring.pcb_writer import parse_spec

    spec = load_spec("indicator_not_anchored")
    circuit = parse_spec(spec, strict=False)
    runs = [S._build_candidate(spec, circuit, c) for c in S._AUTO_LEVER_CANDIDATES]
    by = {tuple(sorted(t[0])): t for t in runs if t is not None}
    base, decap = by[()], by[("decap_anchor",)]
    assert decap[5] == 1 <= base[5]
    assert S._pick_best_lever_run([t for t in runs if t is not None])[0] == {
        "decap_anchor": True}
    orient = S._build_candidate(spec, circuit, {"connection_aware_orient": True})
    ctx = SimpleNamespace(circuit=circuit)
    assert not _metrics(orient, ctx)[0] < _metrics(decap, ctx)[0]

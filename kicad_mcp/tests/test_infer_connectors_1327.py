"""SR-1327 — an un-annotated J-prefixed header is a CONNECTOR, not an ordinary part.

SR-1230 taught the placer to infer **decouples** from the netlist, so a spec that
never says "this is a bypass cap" still gets its caps snapped to the right pin.
Connectors got no such inference: classification was explicit-only (`part.edge`,
`role == "edge_connector"`, `placement_prefs.edge_connectors`, or
`role == "connector"`), so a spec that says none of those had its headers packed
into the interior like any passive.

Measured on the SR-1312 TLV757P walkthrough: `place_board` reported
``connectors: []`` on a board carrying `J1` and `J2`, both `PinHeader_1x02`, and
put J1 **9.15 mm inside a 19 x 34 mm board** — a 2-pin header nothing can be
plugged into, whose wires have to cross the board.

The predicate is not new. `silk_label_pins="connectors"` already classified a
connector as *"J-prefix ref OR role == connector"*; the placer had only the
second half. SR-1327 single-sources it as `silk_labels.is_connector_class`.

⚠ The inference deliberately does NOT synthesize a hard edge anchor. That path
pins to a NAMED edge, and `_resolve_constraints` refuses a named edge without an
explicit outline:

    ValueError: placement constraint for 'J1': edge='left' needs an explicit
    board outline (set board.size_mm or board.outline_polygon)

An un-annotated spec is exactly the auto-outline case, so inferring there would
raise on the very boards this exists to help. It feeds the placer's connector
ARRANGEMENT instead, which runs before the outline is fixed.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig, place_board
from kicad_mcp.authoring.pcb.silk_labels import is_connector_class
from kicad_mcp.authoring.pcb.spec_parse import parse_spec


def _spec():
    """The walkthrough's shape: an LDO, its caps, and two un-annotated headers.
    Nothing here says 'connector' — that is the point."""
    return {
        "board": {"layers": 2},
        "parts": [
            {"ref": "U1", "value": "TLV757P", "footprint": "SOT-23-5"},
            {"ref": "C1", "value": "1u", "footprint": "0603"},
            {"ref": "C2", "value": "1u", "footprint": "0603"},
            {"ref": "C3", "value": "100n", "footprint": "0603"},
            {"ref": "R1", "value": "100k", "footprint": "0603"},
            {"ref": "J1", "value": "IN", "footprint": "PinHeader_1x02"},
            {"ref": "J2", "value": "OUT", "footprint": "PinHeader_1x02"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["J1", "1"], ["U1", "1"], ["C1", "1"],
                                      ["C3", "1"]]},
            {"name": "VOUT", "nodes": [["U1", "5"], ["C2", "1"], ["R1", "1"],
                                       ["J2", "1"]]},
            {"name": "EN", "nodes": [["U1", "3"], ["R1", "2"]]},
            {"name": "GND", "nodes": [["U1", "2"], ["C1", "2"], ["C2", "2"],
                                      ["C3", "2"], ["J1", "2"], ["J2", "2"]]},
        ],
    }


def _place(infer: bool):
    cfg = replace(BoardPlacerConfig(), infer_connectors=infer)
    return place_board(parse_spec(_spec()), config=cfg)


def _edge_gap(pl, ref: str) -> float:
    x0, y0, x1, y1 = pl.outline_bbox
    x, y = pl.positions[ref]
    return min(x - x0, x1 - x, y - y0, y1 - y)


# --- the predicate -----------------------------------------------------------

class _P:
    def __init__(self, ref, role=None):
        self.ref, self.role = ref, role


@pytest.mark.parametrize(("part", "expected"), [
    (_P("J1"), True),            # the un-annotated header — the whole issue
    (_P("J12"), True),
    (_P("X9", "connector"), True),   # explicit role, any ref
    (_P("C1"), False),
    (_P("U1"), False),
    (_P("Q1"), False),
    # ⚠ NOT J-class: `_ref_prefix("JP1")` is "JP", so a jumper does not match.
    # That is the EXISTING `silk_label_pins="connectors"` rule, asserted here
    # rather than quietly widened — this predicate is shared with the silk
    # labeller, so broadening it is its own decision with its own blast radius.
    (_P("JP1"), False),
])
def test_the_connector_predicate_is_the_one_silk_labels_already_used(part,
                                                                    expected):
    """Single-sourced, so the placer and the silk labeller cannot drift into
    disagreeing about what a connector is — which is how this bug existed."""
    assert is_connector_class(part) is expected


# --- the placement it buys ---------------------------------------------------

def test_an_unannotated_header_is_not_classified_today():
    """The defect, pinned. Without the inference the report is empty even though
    the board carries two headers."""
    assert _place(False).report["connectors"] == []


def test_inferring_classifies_both_headers():
    pl = _place(True)
    assert sorted(pl.report["connectors"]) == ["J1", "J2"]


def test_inferring_moves_the_headers_to_the_board_edge():
    """The claim with teeth: not "it is labelled a connector" but "you can plug
    into it". With the inference both headers sit ON an edge, neither is further
    from one than it was, and they are closer than the IC — which is the part
    that legitimately wants to be interior.

    SR-1804 re-baselined the "than it was" half. This used to demand a strict
    improvement for BOTH headers, which held only because the un-inferred board
    was padded out by each header's phantom courtyard (J2 4.60 mm inside). With
    the real box that board is tighter and J2 happens to land on its right edge
    already (2.04 mm = the header's own half-width, i.e. flush), so the strict
    claim is now J1's alone (4.08 -> 2.04 mm)."""
    off, on = _place(False), _place(True)
    for ref in ("J1", "J2"):
        assert _edge_gap(on, ref) <= _edge_gap(off, ref) + 1e-9, (
            f"{ref}: {_edge_gap(off, ref):.2f} -> {_edge_gap(on, ref):.2f} mm")
        # on the edge: pin 1 is half a header-width (≈2.04 mm) from the outline
        assert _edge_gap(on, ref) < 2.1, f"{ref}: {_edge_gap(on, ref):.2f} mm"
    assert _edge_gap(on, "J1") < _edge_gap(off, "J1") - 1.0, (
        f"J1: {_edge_gap(off, 'J1'):.2f} -> {_edge_gap(on, 'J1'):.2f} mm")
    assert max(_edge_gap(on, r) for r in ("J1", "J2")) < _edge_gap(on, "U1"), (
        "a connector must sit nearer the edge than the IC")


# --- and explicit annotation still wins --------------------------------------

def test_an_explicit_edge_still_pins_and_still_needs_no_inference():
    """`part.edge` is a hard anchor and is unchanged by this — it works with the
    flag OFF, which is what makes the inference additive rather than a
    replacement."""
    spec = _spec()
    spec["board"]["size_mm"] = [30.0, 30.0]      # a named edge needs an outline
    for p in spec["parts"]:
        if p["ref"] == "J1":
            p["edge"] = "right"
    pl = place_board(parse_spec(spec),
                     config=replace(BoardPlacerConfig(), infer_connectors=False))
    x0, _y0, x1, _y1 = pl.outline_bbox
    x, _y = pl.positions["J1"]
    assert (x1 - x) < (x - x0), "explicit edge='right' must pin to the right"


def test_the_inference_does_not_synthesize_a_hard_edge_anchor():
    """The design constraint that shaped this fix, asserted so it cannot be
    'simplified' back.

    `_edge_connector_constraints` pins to a NAMED edge, and that raises without
    an explicit outline. An un-annotated spec is precisely the auto-outline
    case, so routing the inference through there would raise on every board it
    is meant to help. This spec has no `size_mm`; placing it with the inference
    ON must simply work.
    """
    pl = _place(True)                     # no size_mm anywhere in _spec()
    assert pl.outline_bbox is not None
    assert sorted(pl.report["connectors"]) == ["J1", "J2"]


def test_the_default_is_off_so_no_existing_board_moves():
    """Every board with a J-prefixed part would re-place. That is a placement
    change, not a report change, so it ships behind a flag until the corpus
    blast radius is measured."""
    assert BoardPlacerConfig().infer_connectors is False

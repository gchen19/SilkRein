"""SR-2141 / SR-2120 / SR-2115: no two placement envelopes overlap on a placed board.

The envelope (pads ∪ drawn body + ``COURTYARD_CLEARANCE_MM``) is the courtyard
the catalog emitter draws once SR-2085 lands, so an overlap here is a KiCad
``courtyards_overlap`` error. Two boards shipped them: tps59124 (8 pairs,
0.14–0.30 mm, the frozen commutation cluster and FB divider spaced to pad
clearance) and ams1117 (C1 0.65 mm inside the SOT-223 body envelope, the SR-84
lateral tuck)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project, recipe_stamps
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.placement_check import check_placement
from kicad_mcp.authoring.pcb.placer_envelope_guard import resolve_envelope_overlaps
from kicad_mcp.authoring.pcb_writer import parse_spec

_TESTS = Path(__file__).parent
_CORPUS = _TESTS / "datasets/hand_authored_references"
_LIB = _TESTS.parent / "../packages/silkroute-layout/src/silkroute/layout/authoring/recipes/library"


def _build(name: str, tmp_path, monkeypatch) -> tuple[dict, dict]:
    # The half-bridge auto-enables the KRT route_feedback loop; it moves nothing
    # on this board (SR-2141's trace) and the envelopes are a placement property.
    monkeypatch.setattr(recipe_stamps, "_maybe_route_feedback", lambda *a, **k: None)
    spec = json.loads((_CORPUS / name / "spec.json").read_text())
    lib = json.loads((_LIB / f"{name}.json").read_text())
    r = build_project(spec, tmp_path / name, project_name=name, place_board=True,
                      layout_recipes=[lib], schematic=False)
    return spec, r


@pytest.mark.parametrize("name", ["tps59124", "ams1117"])
def test_shipped_board_has_no_envelope_overlap(name, tmp_path, monkeypatch):
    spec, r = _build(name, tmp_path, monkeypatch)
    cp = check_placement(r["files"]["pcb"], spec=spec, run_drc=False)
    assert cp["counts"]["courtyard_overlaps"] == 0, cp["courtyard_overlaps"]
    assert cp["counts"]["pad_conflicts"] == 0, cp["pad_conflicts"]


def _two_parts(fp_a="0603", fp_b="0603"):
    spec = {"parts": [{"ref": "R1", "footprint": fp_a, "value": "1k"},
                      {"ref": "R2", "footprint": fp_b, "value": "1k"},
                      {"ref": "R3", "footprint": fp_b, "value": "1k"}],
            "nets": [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]},
                     {"name": "B", "nodes": [["R1", "2"], ["R3", "1"]]},
                     {"name": "C", "nodes": [["R2", "2"], ["R3", "2"]]}]}
    c = parse_spec(spec, strict=False)
    return c.parts, {p.ref: p for p in c.parts}


def _env(by_ref, positions, ref):
    return geom.courtyard_rect_world(by_ref[ref], at=positions[ref], rot_deg=0.0)


def test_clean_board_is_untouched():
    parts, by_ref = _two_parts()
    positions = {"R1": (0.0, 0.0), "R2": (5.0, 0.0), "R3": (10.0, 0.0)}
    before = dict(positions)
    assert resolve_envelope_overlaps(parts, by_ref, positions, {},
                                     pinned=frozenset()) == []
    assert positions == before


def test_overlap_is_cleared_by_the_smallest_slide():
    parts, by_ref = _two_parts()
    positions = {"R1": (0.0, 0.0), "R2": (0.0, 1.2), "R3": (10.0, 0.0)}
    notes = resolve_envelope_overlaps(parts, by_ref, positions, {},
                                      pinned=frozenset({"R1"}))
    assert positions["R1"] == (0.0, 0.0)              # pinned stays put
    a, b = _env(by_ref, positions, "R1"), _env(by_ref, positions, "R2")
    assert min(a[3], b[3]) - max(a[1], b[1]) <= 1e-6  # clear on y
    assert positions["R2"][1] - 1.2 <= 0.5            # nearest pose, not a jump
    assert notes and notes[0].startswith("envelope guard slid: R2")


def test_boxed_in_member_hands_the_move_to_its_partner():
    """The SR-2141 shape: a part seated between two neighbours whose envelopes
    leave it no room; the neighbour that overlaps it moves instead."""
    parts, by_ref = _two_parts()
    w = _env(by_ref, {"R1": (0.0, 0.0)}, "R1")
    width = w[2] - w[0]
    # R2 and R3 each overlap R1 by 0.2 mm; R1 cannot fit between them.
    positions = {"R1": (0.0, 0.0), "R2": (-(width - 0.2), 0.0), "R3": (width - 0.2, 0.0)}
    outline = (-20.0, -0.5 * (w[3] - w[1]), 20.0, 0.5 * (w[3] - w[1]))  # no room on y
    notes = resolve_envelope_overlaps(parts, by_ref, positions, {},
                                      pinned=frozenset(), outline=outline)
    boxes = {r: _env(by_ref, positions, r) for r in positions}
    for a in boxes:
        for b in boxes:
            if a < b:
                assert (min(boxes[a][2], boxes[b][2]) - max(boxes[a][0], boxes[b][0]) <= 1e-6
                        or min(boxes[a][3], boxes[b][3]) - max(boxes[a][1], boxes[b][1])
                        <= 1e-6), (a, b, notes)
    assert not any(n.startswith("UNRESOLVED") for n in notes), notes

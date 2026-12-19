"""#377 — a courtyard contact under the score's area floor is still judged.

``score_board`` lists a pair in ``courtyard_overlaps`` (or, both locked, as a
``locked_overlap``) only when the envelopes overlap by more than
``OVERLAP_EPS_MM2`` = 0.01 mm². KiCad's ``courtyards_overlap`` fires from
0.01 mm of DEPTH, so two 0603 courtyards meeting 0.01 mm deep along a 0.81 mm
edge (0.0081 mm²) were a KiCad DRC error the placer called ``legal``. Found on
an agent run (``experiments/authoring_ab_1792/runs_r6/rp2040_min/E_sonnet``):
C13 at (47.4, 23.4) rot 0, C5 at (45.2, 22.0) rot 90.

The score now records those pairs as ``courtyard_contacts`` — outside every
tier, so the refine's acceptance key, and every placement, is unchanged — and
``placement_legality`` judges them with ``placement_collisions``. Two
courtyards that only TOUCH (zero depth) stay legal: the placer's own contract.
"""
from __future__ import annotations

import json

import pytest

from kicad_mcp.authoring.pcb import footprint_geom
from kicad_mcp.authoring.pcb.board_emit import build_pcb
from kicad_mcp.authoring.pcb.board_score import score_board
from kicad_mcp.authoring.pcb.outline_fit import placement_legality
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

_CAP = "Capacitor_SMD:C_0603_1608Metric"
_C13 = (47.4, 23.4)
_C5_Y = 22.0


def _spec(c5_x: float) -> dict:
    spec = {
        "board": {"layers": 2},
        "parts": [
            {"ref": "C13", "value": "100n", "footprint": _CAP,
             "pcb_at_mm": list(_C13), "pcb_rotation_deg": 0},
            {"ref": "C5", "value": "100n", "footprint": _CAP,
             "pcb_at_mm": [c5_x, _C5_Y], "pcb_rotation_deg": 90},
        ],
        "nets": [{"name": "A", "nodes": [["C13", "1"], ["C5", "1"]]},
                 {"name": "GND", "nodes": [["C13", "2"], ["C5", "2"]]}],
    }
    try:
        parse_spec(spec)
    except Exception as e:                    # KiCad footprint libraries not installed
        pytest.skip(f"library footprints not resolvable here: {e}")
    return spec


def _touch_x() -> float:
    """C5's x at which its envelope's right edge meets C13's left edge."""
    c = parse_spec(_spec(45.2))
    by = {p.ref: p for p in c.parts}
    c13 = footprint_geom.courtyard_rect_world(by["C13"], at=_C13, rot_deg=0)
    c5 = footprint_geom.courtyard_rect_world(by["C5"], at=(0.0, _C5_Y), rot_deg=90)
    return c13[0] - c5[2]


def _score(c5_x: float, locked=None):
    c = parse_spec(_spec(c5_x))
    sc = score_board(c.parts, {"C13": _C13, "C5": (c5_x, _C5_Y)}, {"C13": 0, "C5": 90},
                     (0.0, 0.0, 100.0, 100.0), nets=c.nets, locked_refs=locked)
    return c, sc


def _legality(c5_x: float, locked=None):
    c, sc = _score(c5_x, locked)
    return sc, *placement_legality(sc, outline_requested=False, parts=c.parts, nets=c.nets,
                                   locked_refs=locked or ())


def test_the_reproduction_is_not_legal_and_names_the_pair():
    sc, info, warn = _legality(45.2)
    # The score's tiers still do not list it (the floor is unchanged) ...
    assert sc.courtyard_overlaps == [] and sc.constraint_violations == []
    assert sc.courtyard_contacts == [["C13", "C5"]]
    # ... but the verdict does.
    assert info["legal"] is False
    assert info["courtyard_overlaps"] == 1
    assert info["contact_collisions"] == [{"refs": ["C13", "C5"], "kind": "courtyards_overlap"}]
    assert any("NOT LEGAL" in w and "C13/C5" in w for w in warn)


def test_the_contact_is_outside_the_acceptance_key():
    _c, near = _score(45.2)
    _c, far = _score(40.0)
    assert near.lex_tuple() == far.lex_tuple() == (0, 0, 0, 0)
    assert "courtyard_contacts" not in json.dumps(near.to_dict())


def test_touching_courtyards_stay_legal():
    sc, info, warn = _legality(_touch_x())
    assert sc.courtyard_contacts == []              # zero area: not a contact
    assert info["legal"] is True and "contact_collisions" not in info
    assert not any("NOT LEGAL" in w for w in warn)


@pytest.mark.parametrize(("depth", "legal"), [(0.0095, True), (0.0105, False)])
def test_kicads_0_01_mm_depth_is_the_line(depth, legal):
    """Just under 0.01 mm deep is a contact KiCad passes; just over is its error.
    ``outline_fit._COURTYARD_EPS_MM`` (0.00995) sits between the two."""
    x = _touch_x() + depth
    sc, info, _warn = _legality(x)
    assert sc.courtyard_contacts == [["C13", "C5"]]     # under the area floor
    assert info["legal"] is legal


def test_two_locked_parts_in_contact_are_not_legal(tmp_path):
    """The same floor hid the contact between two LOCKED parts (no
    ``locked_overlap`` note): ``build_pcb``'s placement verdict now says so."""
    spec = _spec(45.2)
    for p in spec["parts"]:
        p.pop("pcb_at_mm")
        p.pop("pcb_rotation_deg")
    pcb = tmp_path / "b.kicad_pcb"
    pcb.with_suffix(".constraints.json").write_text(json.dumps({"version": 1, "fixed": [
        {"ref": "C13", "x_mm": _C13[0], "y_mm": _C13[1], "rotation_deg": 0, "lock": True},
        {"ref": "C5", "x_mm": 45.2, "y_mm": _C5_Y, "rotation_deg": 90, "lock": True}]}))
    res = build_pcb(spec, pcb, place_board=True)
    pl = res["placement"]
    assert pl["locked_overlaps"]["total"] == 0          # the score's tier still empty
    assert pl["legal"] is False
    assert pl["contact_collisions"] == [{"refs": ["C13", "C5"], "kind": "courtyards_overlap"}]
    assert any("LOCKED" in w and "C13/C5" in w for w in res["warnings"])

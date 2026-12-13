"""SR-337 — user-facing placement intent (density, silk room, edge connectors,
keep_together).

Placement used to be decided silently: ``place_board`` / ``placement=cascade|
global`` are *algorithm* knobs, not *intent* knobs. These tests cover the new
board-level ``placement_prefs`` block + per-part ``edge`` role end to end:

  * spec plumbing + validation (unknown refs / bad enums fail loudly)
  * the silent-default density warning on build_pcb / build_project
  * density='spaced' / silk_room grow the board vs compact, no-prefs unchanged
  * edge connectors land flush to the requested (or default) Edge.Cuts boundary,
    oriented pads-outward, and are locked before the general placer runs
  * keep_together packs a group into one cluster (existing affinity, reused)
"""
from __future__ import annotations

import math
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import (
    build_pcb, parse_spec, PlacementPrefs, DENSITY_ENUM, EDGE_ENUM,
)
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_placer import (
    place_board, BoardPlacerConfig, _orient_pads_outward,
)

_MARGIN = BoardPlacerConfig().edge_anchor_inset_mm


# ---------------------------------------------------------------------------
# M1 — spec plumbing + validation
# ---------------------------------------------------------------------------

def _base_parts():
    return [
        {"ref": "J1", "value": "HDR", "footprint": "SOIC-8"},
        {"ref": "U1", "value": "MCU", "footprint": "SOIC-8", "subsystem": "mcu"},
        {"ref": "C1", "value": "100nF", "footprint": "0402", "subsystem": "mcu"},
    ]


def _base_nets():
    return [{"name": "GND", "nodes": [["U1", "5"], ["C1", "2"]]}]


def test_placement_prefs_round_trip():
    c = parse_spec({
        "parts": _base_parts(), "nets": _base_nets(),
        "placement_prefs": {
            "density": "spaced", "silk_room": True,
            "edge_connectors": ["J1"], "keep_together": [["U1", "C1"]],
        },
    })
    assert isinstance(c.placement_prefs, PlacementPrefs)
    assert c.placement_prefs.density == "spaced"
    assert c.placement_prefs.silk_room is True
    assert c.placement_prefs.edge_connectors == ["J1"]
    assert c.placement_prefs.keep_together == [["U1", "C1"]]


def test_per_part_edge_and_role():
    c = parse_spec({
        "parts": [
            {"ref": "J1", "value": "H", "footprint": "SOIC-8", "edge": "right"},
            {"ref": "J2", "value": "H", "footprint": "SOIC-8",
             "role": "edge_connector"},
        ],
        "nets": [],
    })
    assert c.parts[0].edge == "right"
    assert c.parts[1].role == "edge_connector"


def test_absent_prefs_is_none():
    c = parse_spec({"parts": _base_parts(), "nets": _base_nets()})
    assert c.placement_prefs is None
    assert all(p.edge is None for p in c.parts)


def test_enum_membership():
    assert DENSITY_ENUM == {"compact", "spaced"}
    assert EDGE_ENUM == {"left", "right", "top", "bottom"}


@pytest.mark.parametrize("block, frag", [
    ({"density": "tight"}, "DENSITY_ENUM"),
    ({"edge_connectors": ["NOPE"]}, "unknown"),
    ({"keep_together": [["U1"]]}, "2 refs"),
    ({"keep_together": [["U1", "NOPE"]]}, "unknown"),
    ({"silk_room": "yes"}, "silk_room"),
    ({"edge_connectors": "J1"}, "must be a list"),
])
def test_placement_prefs_validation(block, frag):
    with pytest.raises(ValueError, match=frag):
        parse_spec({"parts": _base_parts(), "nets": _base_nets(),
                    "placement_prefs": block})


def test_bad_per_part_edge_rejected():
    with pytest.raises(ValueError, match="EDGE_ENUM"):
        parse_spec({"parts": [{"ref": "J1", "value": "H",
                               "footprint": "SOIC-8", "edge": "north"}],
                    "nets": []})


# ---------------------------------------------------------------------------
# M2 — don't place silently
# ---------------------------------------------------------------------------

def _tiny_spec(prefs=None):
    d = {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0402"},
            {"ref": "R2", "value": "10k", "footprint": "0402"},
        ],
        "nets": [{"name": "N", "nodes": [["R1", "1"], ["R2", "1"]]}],
    }
    if prefs is not None:
        d["placement_prefs"] = prefs
    return d


def test_silent_density_default_warns():
    with tempfile.TemporaryDirectory() as d:
        r = build_pcb(_tiny_spec(), Path(d) / "a.kicad_pcb", place_board=True)
    assert "warnings" in r
    assert any("density not specified" in w for w in r["warnings"])


def test_explicit_density_no_warning():
    with tempfile.TemporaryDirectory() as d:
        r = build_pcb(_tiny_spec({"density": "compact"}),
                      Path(d) / "b.kicad_pcb", place_board=True)
    assert not any("density not specified" in w for w in r.get("warnings", []))


def test_no_place_board_no_warnings_key():
    # SR-1794: the two resistors need distinct positions — without them both
    # default to (100, 50) and the stack is (rightly) warned about.
    spec = _tiny_spec()
    spec["parts"][1]["at_mm"] = [110.0, 50.0]
    with tempfile.TemporaryDirectory() as d:
        r = build_pcb(spec, Path(d) / "c.kicad_pcb", place_board=False)
    assert "warnings" not in r


# ---------------------------------------------------------------------------
# M3 — density / silk_room courtyard inflation
# ---------------------------------------------------------------------------

def _dense_spec(prefs=None):
    d = {
        "parts": [
            {"ref": "U1", "value": "IC", "footprint": "SOIC-8"},
            {"ref": "C1", "value": "100n", "footprint": "0402"},
            {"ref": "C2", "value": "100n", "footprint": "0402"},
            {"ref": "R1", "value": "10k", "footprint": "0402"},
            {"ref": "R2", "value": "10k", "footprint": "0402"},
        ],
        "nets": [
            {"name": "VCC", "nodes": [["U1", "8"], ["C1", "1"], ["R1", "1"]]},
            {"name": "GND", "nodes": [["U1", "5"], ["C1", "2"], ["C2", "2"],
                                      ["R2", "2"]]},
            {"name": "SIG", "nodes": [["R1", "2"], ["R2", "1"], ["C2", "1"]]},
        ],
    }
    if prefs is not None:
        d["placement_prefs"] = prefs
    return d


def _board_area(spec):
    with tempfile.TemporaryDirectory() as d:
        r = build_pcb(spec, Path(d) / "x.kicad_pcb", place_board=True)
    bb = r["outline_bbox_mm"]
    return (bb["max_x"] - bb["min_x"]) * (bb["max_y"] - bb["min_y"])


def test_spaced_grows_board_vs_compact():
    compact = _board_area(_dense_spec({"density": "compact"}))
    spaced = _board_area(_dense_spec({"density": "spaced"}))
    assert spaced > compact
    assert spaced < compact * 3          # sane growth, not explosive


def test_silk_room_grows_board():
    compact = _board_area(_dense_spec({"density": "compact"}))
    silk = _board_area(_dense_spec({"density": "compact", "silk_room": True}))
    assert silk > compact


def test_no_prefs_matches_compact_bytes():
    # Absent placement_prefs must place identically to explicit compact (the
    # historical default), and be deterministic across runs.
    default = _board_area(_dense_spec())
    compact = _board_area(_dense_spec({"density": "compact"}))
    assert default == pytest.approx(compact, abs=1e-9)


# ---------------------------------------------------------------------------
# M4 — edge connectors
# ---------------------------------------------------------------------------

def _boarded(j1_extra, prefs=None, size=(100.0, 80.0)):
    parts = [
        {"ref": "J1", "value": "HDR", "footprint": "SOIC-8", **j1_extra},
        {"ref": "U1", "value": "MCU", "footprint": "SOIC-8", "subsystem": "mcu"},
        {"ref": "C1", "value": "100nF", "footprint": "0402",
         "subsystem": "mcu", "decouples": "U1.8"},
        {"ref": "R1", "value": "1k", "footprint": "0603", "subsystem": "mcu"},
    ]
    nets = [
        {"name": "D", "nodes": [["J1", "1"], ["U1", "1"]]},
        {"name": "SIG", "nodes": [["U1", "4"], ["R1", "1"]]},
    ]
    d = {"parts": parts, "nets": nets, "board": {"size_mm": list(size)}}
    if prefs is not None:
        d["placement_prefs"] = prefs
    return parse_spec(d)


def _courtyard(part, pl, ref):
    return geom.courtyard_rect_world(
        part, at=pl.positions[ref], rot_deg=pl.rotations.get(ref, 0.0))


def test_per_part_edge_right_flush_and_locked():
    spec = _boarded({"edge": "right"})
    pl = place_board(spec)
    j1 = next(p for p in spec.parts if p.ref == "J1")
    _x0, _y0, x1, _y1 = _courtyard(j1, pl, "J1")
    assert x1 == pytest.approx(100.0 - _MARGIN, abs=1e-6)
    assert "J1" in pl.report["locked_anchors"]
    assert pl.score.lex_tuple()[0] == 0


def test_edge_connectors_pref_defaults_left():
    spec = _boarded({}, prefs={"edge_connectors": ["J1"]})
    pl = place_board(spec)
    j1 = next(p for p in spec.parts if p.ref == "J1")
    x0, _y0, _x1, _y1 = _courtyard(j1, pl, "J1")
    assert x0 == pytest.approx(_MARGIN, abs=1e-6)
    assert "J1" in pl.report["locked_anchors"]


def test_role_edge_connector_defaults_left():
    spec = _boarded({"role": "edge_connector"})
    pl = place_board(spec)
    j1 = next(p for p in spec.parts if p.ref == "J1")
    x0, _y0, _x1, _y1 = _courtyard(j1, pl, "J1")
    assert x0 == pytest.approx(_MARGIN, abs=1e-6)


@pytest.mark.parametrize("edge", ["left", "right", "top", "bottom"])
def test_edge_connector_bbox_touches_edge(edge):
    spec = _boarded({"edge": edge})
    pl = place_board(spec)
    j1 = next(p for p in spec.parts if p.ref == "J1")
    x0, y0, x1, y1 = _courtyard(j1, pl, "J1")
    W, H = 100.0, 80.0
    touch = {
        "left": x0 == pytest.approx(_MARGIN, abs=1e-6),
        "right": x1 == pytest.approx(W - _MARGIN, abs=1e-6),
        "top": y0 == pytest.approx(_MARGIN, abs=1e-6),
        "bottom": y1 == pytest.approx(H - _MARGIN, abs=1e-6),
    }[edge]
    assert touch


def test_pads_outward_orientation_long_axis_parallel():
    # SOIC-8 pad array is wider than tall (pads run along x). A vertical edge
    # (left/right) rotates it 90 so the long axis is parallel to the edge; a
    # horizontal edge (top/bottom) keeps it horizontal.
    part = next(p for p in _boarded({"edge": "left"}).parts if p.ref == "J1")
    for edge in ("left", "right"):
        r = _orient_pads_outward(part, edge)
        x0, y0, x1, y1 = geom.courtyard_rect_world(part, at=(0, 0), rot_deg=r)
        assert (y1 - y0) >= (x1 - x0), (edge, r)
    for edge in ("top", "bottom"):
        r = _orient_pads_outward(part, edge)
        x0, y0, x1, y1 = geom.courtyard_rect_world(part, at=(0, 0), rot_deg=r)
        assert (x1 - x0) >= (y1 - y0), (edge, r)


def test_edge_connector_requires_outline():
    spec = parse_spec({"parts": [{"ref": "J1", "value": "H",
                                  "footprint": "SOIC-8", "edge": "left"}],
                       "nets": []})
    with pytest.raises(ValueError, match="explicit board outline"):
        place_board(spec)


def test_sidecar_wins_over_synth_edge():
    from kicad_mcp.constraints import Constraint, Constraints, SCHEMA_VERSION
    spec = _boarded({"edge": "right"})   # synth would pin J1 to the right edge
    user = Constraints(version=SCHEMA_VERSION, path=Path("m.constraints.json"),
                       fixed={"J1": Constraint(ref="J1", x_mm=20.0, y_mm=20.0,
                                               lock=True)})
    pl = place_board(spec, constraints=user)
    assert pl.positions["J1"] == pytest.approx((20.0, 20.0))


# ---------------------------------------------------------------------------
# M5 — keep_together
# ---------------------------------------------------------------------------

def _kt_spec(prefs=None):
    parts = [
        {"ref": "U1", "value": "MCU", "footprint": "SOIC-8", "subsystem": "mcu"},
        {"ref": "R1", "value": "1k", "footprint": "0603", "subsystem": "mcu"},
        {"ref": "U2", "value": "PWR", "footprint": "SOIC-8", "subsystem": "pwr"},
        {"ref": "R2", "value": "1k", "footprint": "0603", "subsystem": "pwr"},
        {"ref": "T1", "value": "x", "footprint": "0805"},
    ]
    nets = [
        {"name": "A", "nodes": [["U1", "1"], ["R1", "1"]]},
        {"name": "B", "nodes": [["U2", "1"], ["R2", "1"]]},
        {"name": "C", "nodes": [["U1", "4"], ["U2", "4"]]},
    ]
    d = {"parts": parts, "nets": nets}
    if prefs is not None:
        d["placement_prefs"] = prefs
    return parse_spec(d)


def _dist(pl, a, b):
    (ax, ay), (bx, by) = pl.positions[a], pl.positions[b]
    return math.hypot(ax - bx, ay - by)


def test_keep_together_pulls_part_into_cluster():
    base = place_board(_kt_spec())
    kt = place_board(_kt_spec({"keep_together": [["U1", "T1"]]}))
    assert _dist(kt, "U1", "T1") <= _dist(base, "U1", "T1")
    assert _dist(kt, "U1", "T1") < 15.0


def test_keep_together_is_deterministic():
    a = place_board(_kt_spec({"keep_together": [["U1", "T1"]]}))
    b = place_board(_kt_spec({"keep_together": [["U1", "T1"]]}))
    assert a.positions == b.positions


def test_no_prefs_placement_stable():
    a = place_board(_kt_spec())
    b = place_board(_kt_spec())
    assert a.positions == b.positions
    assert a.rotations == b.rotations
    assert a.score.lex_tuple() == b.score.lex_tuple()

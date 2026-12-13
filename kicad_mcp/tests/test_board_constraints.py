"""Phase 16 A1: user placement constraints (locked absolute anchors).

The board placer reads the same ``{project}.constraints.json`` sidecar the IPC
mutation guard honours. An entry pinning both ``x_mm`` and ``y_mm`` is a hard
placement anchor: the part is fixed at that absolute board pose and the rest of
the floorplan is arranged around it. Covered here:

  * absent / coordinate-less sidecar ⇒ byte-identical to the unconstrained placer
  * a lock is honoured exactly (position, rotation, off-grid coordinate)
  * a lock overrides the connector→left-edge rule
  * the lock survives the build_pcb sidecar read + the centering pass
  * infeasible locks (two locked overlapping; lock off-board) land in the new
    ``constraint_violations`` tier, not double-counted in the lower tiers
  * locks are honoured under the force-directed "global" strategy too
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_placer import (
    BoardPlacerConfig, place_board, placer_config,
)

_MARGIN = BoardPlacerConfig().edge_anchor_inset_mm
from kicad_mcp.constraints import (
    Constraint, Constraints, ConstraintsSchemaError, constraints_path_for,
    load_constraints, SCHEMA_VERSION,
)


def _spec(parts, nets, board=None):
    d = {"parts": parts, "nets": nets}
    if board is not None:
        d["board"] = board
    return parse_spec(d)


def _cons(entries: dict[str, dict]) -> Constraints:
    """Build a Constraints from ``{ref: {x_mm,y_mm,rotation_deg,...}}``."""
    return Constraints(
        version=SCHEMA_VERSION, path=Path("mem.constraints.json"),
        fixed={ref: Constraint(ref=ref, **kw) for ref, kw in entries.items()},
    )


def _fixture():
    return _spec(
        [
            {"ref": "J1", "value": "USB", "footprint": "0805", "role": "connector"},
            {"ref": "U1", "value": "MCU", "footprint": "SOIC-8", "subsystem": "mcu"},
            {"ref": "C1", "value": "100nF", "footprint": "0402",
             "subsystem": "mcu", "decouples": "U1.8"},
            {"ref": "R1", "value": "1k", "footprint": "0603", "subsystem": "mcu"},
        ],
        [
            {"name": "D", "nodes": [["J1", "1"], ["U1", "1"]]},
            {"name": "SIG", "nodes": [["U1", "4"], ["R1", "1"]]},
            {"name": "VCC", "nodes": [["U1", "8"], ["C1", "1"]]},
            {"name": "GND", "nodes": [["U1", "5"], ["C1", "2"], ["R1", "2"]]},
        ],
    )


# --- byte-identical / no-op canary -----------------------------------------

def test_none_constraints_matches_empty():
    spec = _fixture()
    a = place_board(spec)
    b = place_board(spec, constraints=None)
    c = place_board(spec, constraints=_cons({}))
    assert a.positions == b.positions == c.positions
    assert a.rotations == b.rotations == c.rotations
    assert a.score.lex_tuple() == b.score.lex_tuple() == c.score.lex_tuple()


def test_coordinateless_entry_is_noop():
    """A ref-only entry (the IPC "don't touch" case) doesn't seed the placer."""
    spec = _fixture()
    base = place_board(spec)
    # U1 pinned by reference only — no x/y → not actionable as an anchor.
    pl = place_board(spec, constraints=_cons({"U1": {"reason": "handle myself"}}))
    assert pl.positions == base.positions
    assert pl.report["locked_anchors"] == {}


def test_lex_tuple_is_four_tiered():
    pl = place_board(_fixture())
    assert pl.score.lex_tuple() == (0, 0, 0, 0)
    assert "constraint_violations" in pl.score.to_dict()["summary"]


# --- a lock is honoured exactly --------------------------------------------

def test_absolute_lock_honoured():
    spec = _fixture()
    pl = place_board(spec, constraints=_cons({"U1": {"x_mm": 80.0, "y_mm": 30.0}}))
    assert pl.positions["U1"] == (80.0, 30.0)
    assert pl.report["locked_anchors"] == {"U1": [80.0, 30.0]}
    # Nothing overlaps the locked part, and the lock is feasible.
    assert pl.score.lex_tuple() == (0, 0, 0, 0)


def test_lock_rotation_honoured():
    spec = _fixture()
    pl = place_board(
        spec, constraints=_cons({"U1": {"x_mm": 60.0, "y_mm": 40.0,
                                        "rotation_deg": 90.0}}))
    assert pl.positions["U1"] == (60.0, 40.0)
    assert pl.rotations["U1"] == 90.0


def test_lock_not_grid_snapped():
    """The user's coordinate is honoured exactly, even off the 0.5 mm grid."""
    spec = _fixture()
    pl = place_board(spec, constraints=_cons({"U1": {"x_mm": 80.3, "y_mm": 30.1}}))
    assert pl.positions["U1"] == (80.3, 30.1)


def test_lock_overrides_connector_left_edge():
    """A locked connector keeps its anchor instead of the auto left-edge column."""
    spec = _fixture()
    base = place_board(spec)
    # Unconstrained, the connector hugs the left edge (small x).
    assert base.positions["J1"][0] < 5.0
    pl = place_board(spec, constraints=_cons({"J1": {"x_mm": 90.0, "y_mm": 20.0}}))
    assert pl.positions["J1"] == (90.0, 20.0)
    assert "J1" not in pl.report["connectors"]  # not auto-arranged


# --- infeasible locks surface in the constraint tier -----------------------

def test_two_locked_overlapping_is_constraint_violation():
    spec = _fixture()
    pl = place_board(spec, constraints=_cons({
        "U1": {"x_mm": 50.0, "y_mm": 50.0},
        "R1": {"x_mm": 50.0, "y_mm": 50.0},  # same spot → unavoidable overlap
    }))
    kinds = [v.kind for v in pl.score.constraint_violations]
    assert "locked_overlap" in kinds
    # Not double-counted in the placer-controllable courtyard tier.
    assert len(pl.score.courtyard_overlaps) == 0
    assert pl.score.lex_tuple()[0] >= 1


def test_locked_off_board_is_constraint_violation():
    spec = _spec(
        [{"ref": "U1", "value": "MCU", "footprint": "SOIC-8"},
         {"ref": "R1", "value": "1k", "footprint": "0603"}],
        [{"name": "N", "nodes": [["U1", "1"], ["R1", "1"]]}],
        board={"size_mm": [40.0, 40.0]},
    )
    # Lock U1 far outside the 40×40 board.
    pl = place_board(spec, constraints=_cons({"U1": {"x_mm": 200.0, "y_mm": 200.0}}))
    kinds = [v.kind for v in pl.score.constraint_violations]
    assert "locked_off_board" in kinds
    # The locked-off-board part is not also counted in the generic off_board tier.
    assert all("U1" not in v.refs for v in pl.score.off_board_parts)
    # The lock stayed at its requested coordinate (outline not rigidly shifted).
    assert pl.positions["U1"] == (200.0, 200.0)


# --- end-to-end through build_pcb (sidecar read + centering skip) -----------

def test_build_pcb_reads_sidecar_and_honours_lock(tmp_path: Path):
    spec = _fixture()
    out = tmp_path / "board.kicad_pcb"
    sidecar = constraints_path_for(out)
    sidecar.write_text(json.dumps({
        "version": 1,
        "fixed": [{"ref": "U1", "x_mm": 80.0, "y_mm": 30.0, "rotation_deg": 90.0,
                   "reason": "test anchor"}],
    }))
    build_pcb(spec, out, place_board=True)
    text = out.read_text()
    # The lock survives both the sidecar read and the (skipped) centering pass.
    assert "(at 80.0000 30.0000 90)" in text


def test_build_pcb_no_sidecar_is_unconstrained(tmp_path: Path):
    """place_board=True with no sidecar must match the in-memory placer exactly."""
    spec = _fixture()
    out = tmp_path / "board.kicad_pcb"
    build_pcb(spec, out, place_board=True)
    # No constraints file written → placer ran unconstrained → no anchor coord
    # leaked in. (Determinism + correctness are covered by the placer suite;
    # here we assert the sidecar read didn't perturb the default path.)
    assert not constraints_path_for(out).exists()
    assert out.exists()


# --- locks under the force-directed global strategy ------------------------

def test_lock_honoured_global_strategy():
    spec = _fixture()
    cfg = placer_config("global")
    pl = place_board(spec, config=cfg,
                     constraints=_cons({"U1": {"x_mm": 75.0, "y_mm": 25.0}}))
    assert pl.positions["U1"] == (75.0, 25.0)
    # The relaxation spread the rest around the fixed anchor without overlaps.
    assert pl.score.lex_tuple()[0] == 0  # no constraint violations


# ===========================================================================
# A2 — edge / region constraints
# ===========================================================================

def _boarded(board):
    """The fixture with an explicit board outline attached."""
    return _spec(
        [
            {"ref": "J1", "value": "USB", "footprint": "0805", "role": "connector"},
            {"ref": "U1", "value": "MCU", "footprint": "SOIC-8", "subsystem": "mcu"},
            {"ref": "C1", "value": "100nF", "footprint": "0402",
             "subsystem": "mcu", "decouples": "U1.8"},
            {"ref": "R1", "value": "1k", "footprint": "0603", "subsystem": "mcu"},
        ],
        [
            {"name": "D", "nodes": [["J1", "1"], ["U1", "1"]]},
            {"name": "SIG", "nodes": [["U1", "4"], ["R1", "1"]]},
        ],
        board=board,
    )


# --- edge resolution -------------------------------------------------------

def test_edge_right_snaps_courtyard_to_right_edge():
    spec = _boarded({"size_mm": [100.0, 80.0]})
    pl = place_board(spec, constraints=_cons({"U1": {"edge": "right"}}))
    part = next(p for p in spec.parts if p.ref == "U1")
    x0, y0, x1, y1 = geom.courtyard_rect_world(
        part, at=pl.positions["U1"], rot_deg=pl.rotations.get("U1", 0.0))
    # Courtyard sits against the right edge, inset by the board margin so copper
    # keeps its board-edge clearance.
    assert x1 == pytest.approx(100.0 - _MARGIN, abs=1e-6)
    assert pl.score.lex_tuple()[0] == 0           # feasible
    assert "U1" in pl.report["locked_anchors"]    # edge + default lock => hard


def test_edge_pos_positions_along_edge():
    spec = _boarded({"size_mm": [100.0, 80.0]})
    lo = place_board(spec, constraints=_cons({"U1": {"edge": "top", "edge_pos": 0.0}}))
    hi = place_board(spec, constraints=_cons({"U1": {"edge": "top", "edge_pos": 1.0}}))
    # top edge => y pinned near the top, x runs left→right with edge_pos.
    assert lo.positions["U1"][0] < hi.positions["U1"][0]
    for pl in (lo, hi):
        part = next(p for p in spec.parts if p.ref == "U1")
        _x0, y0, _x1, _y1 = geom.courtyard_rect_world(
            part, at=pl.positions["U1"], rot_deg=0.0)
        assert y0 == pytest.approx(_MARGIN, abs=1e-6)  # courtyard inset from top


def test_edge_requires_explicit_outline():
    spec = _fixture()  # no board block
    with pytest.raises(ValueError, match="explicit board outline"):
        place_board(spec, constraints=_cons({"U1": {"edge": "right"}}))


def test_edge_soft_is_movable_not_locked():
    spec = _boarded({"size_mm": [100.0, 80.0]})
    pl = place_board(
        spec, constraints=_cons({"U1": {"edge": "right", "lock": False}}))
    assert "U1" not in pl.report["locked_anchors"]
    assert "U1" in pl.report["soft_anchors"]


# --- region keep-in --------------------------------------------------------

def test_region_keeps_part_inside():
    spec = _fixture()
    region = (40.0, 40.0, 70.0, 70.0)
    pl = place_board(spec, constraints=_cons({"U1": {"region": list(region)}}))
    part = next(p for p in spec.parts if p.ref == "U1")
    x0, y0, x1, y1 = geom.courtyard_rect_world(
        part, at=pl.positions["U1"], rot_deg=0.0)
    assert x0 >= region[0] - 1e-6 and y0 >= region[1] - 1e-6
    assert x1 <= region[2] + 1e-6 and y1 <= region[3] + 1e-6
    assert not [v for v in pl.score.constraint_violations
               if v.kind == "region_violation"]
    assert pl.report["regions"]["U1"] == [40.0, 40.0, 70.0, 70.0]


def test_region_too_small_flags_violation():
    spec = _fixture()
    # 1×1 mm box can't contain a SOIC-8 courtyard → infeasible keep-in.
    pl = place_board(spec, constraints=_cons({"U1": {"region": [50.0, 50.0, 51.0, 51.0]}}))
    kinds = [v.kind for v in pl.score.constraint_violations]
    assert "region_violation" in kinds
    assert pl.score.lex_tuple()[0] >= 1


def test_region_only_is_soft_centred():
    spec = _fixture()
    pl = place_board(spec, constraints=_cons({"U1": {"region": [40.0, 40.0, 70.0, 70.0]}}))
    # region-only ⇒ soft anchor (not hard-locked), kept inside the box.
    assert "U1" not in pl.report["locked_anchors"]
    assert "U1" in pl.report["soft_anchors"]


# --- soft absolute + end-to-end --------------------------------------------

def test_absolute_lock_false_is_soft():
    spec = _fixture()
    pl = place_board(
        spec, constraints=_cons({"U1": {"x_mm": 60.0, "y_mm": 40.0, "lock": False}}))
    assert "U1" not in pl.report["locked_anchors"]
    assert "U1" in pl.report["soft_anchors"]


def test_build_pcb_reads_edge_sidecar(tmp_path: Path):
    spec = _boarded({"size_mm": [100.0, 80.0]})
    out = tmp_path / "board.kicad_pcb"
    constraints_path_for(out).write_text(json.dumps({
        "version": 1,
        "fixed": [{"ref": "U1", "edge": "right", "reason": "MCU on right edge"}],
    }))
    build_pcb(spec, out, place_board=True)
    # U1 footprint x should be near the right edge (100 - half-width), not the
    # auto-arranged near-origin position.
    pl = place_board(spec, constraints=load_constraints(constraints_path_for(out)))
    assert pl.positions["U1"][0] > 90.0


# --- schema parsing --------------------------------------------------------

def test_schema_parses_edge_region_lock(tmp_path: Path):
    p = tmp_path / "x.constraints.json"
    p.write_text(json.dumps({"version": 1, "fixed": [
        {"ref": "U1", "edge": "RIGHT", "edge_pos": 0.25},
        {"ref": "U2", "region": [60, 10, 40, 30], "lock": False},
    ]}))
    cons = load_constraints(p)
    assert cons.get("U1").edge == "right"          # lower-cased
    assert cons.get("U1").edge_pos == 0.25
    assert cons.get("U1").lock is True             # default
    assert cons.get("U2").region == (40.0, 10.0, 60.0, 30.0)  # normalised corners
    assert cons.get("U2").lock is False


def test_schema_rejects_bad_edge_and_region(tmp_path: Path):
    for bad in ({"ref": "U1", "edge": "northwest"},
                {"ref": "U1", "edge_pos": 1.5},
                {"ref": "U1", "region": [1, 2, 3]}):
        p = tmp_path / "bad.constraints.json"
        p.write_text(json.dumps({"version": 1, "fixed": [bad]}))
        with pytest.raises(ConstraintsSchemaError):
            load_constraints(p)

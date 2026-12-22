"""Tolerance-aware placement-constraint enforcement.

Upgrades the legacy "fixed ref refuses ALL mutations" behavior: a move that
keeps the ref within its recorded ``xy_tolerance_mm`` / ``rot_tolerance_deg``
is now ALLOWED; only out-of-tolerance moves refuse. Default (zero-tolerance)
refs still refuse any nonzero move — the original "don't touch" contract.

All offline / CI-safe: the pure-function tests need no board, and the IPC
checks stop at a stubbed board connection, so an open KiCad is never touched.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from kicad_mcp.constraints import (
    Constraint, Constraints, check_within_tolerance, refuse_if_fixed,
)


@pytest.fixture(autouse=True)
def _no_live_board(monkeypatch):
    """A mutation that passes the constraint gate must stop at "no board", never
    reach a KiCad that happens to be open: these tests used to move, rotate or
    re-layer J1 on whatever board the PCB Editor held (#421)."""
    from silkroute.core import ipc as core_ipc
    monkeypatch.setattr(core_ipc, "_get_board_for_mutation", lambda batched: (
        None, {"ok": False, "reason": "no board in this test"}))


def _c(path: Path, **fixed_kwargs) -> Constraints:
    ref = fixed_kwargs.get("ref", "J1")
    return Constraints(version=1, path=path,
                       fixed={ref: Constraint(**fixed_kwargs)})


# --- check_within_tolerance: XY ------------------------------------------

def test_xy_within_tolerance_ok():
    c = Constraint(ref="J1", x_mm=10.0, y_mm=15.0, xy_tolerance_mm=0.5)
    ok, why = check_within_tolerance(c, new_x_mm=10.3, new_y_mm=15.0)
    assert ok is True
    assert why == ""


def test_xy_exactly_at_tolerance_ok():
    c = Constraint(ref="J1", x_mm=10.0, y_mm=15.0, xy_tolerance_mm=0.5)
    ok, why = check_within_tolerance(c, new_x_mm=10.5, new_y_mm=15.0)
    assert ok is True


def test_xy_beyond_tolerance_refused_with_overage():
    c = Constraint(ref="J1", x_mm=10.0, y_mm=15.0, xy_tolerance_mm=0.5)
    ok, why = check_within_tolerance(c, new_x_mm=12.0, new_y_mm=15.0)
    assert ok is False
    # distance 2.0mm, tolerance 0.5mm, overage 1.5mm
    assert "2" in why and "0.5" in why
    assert "1.5" in why  # overage quoted


def test_xy_euclidean_diagonal():
    c = Constraint(ref="J1", x_mm=0.0, y_mm=0.0, xy_tolerance_mm=5.0)
    # 3-4-5 triangle: distance 5.0 == tolerance → ok
    ok, _ = check_within_tolerance(c, new_x_mm=3.0, new_y_mm=4.0)
    assert ok is True
    # nudge past it
    ok2, _ = check_within_tolerance(c, new_x_mm=3.0, new_y_mm=4.1)
    assert ok2 is False


def test_xy_zero_tolerance_refuses_any_move():
    """Back-compat: default xy_tolerance_mm == 0.0 refuses any nonzero move."""
    c = Constraint(ref="J1", x_mm=10.0, y_mm=15.0)  # tol defaults to 0.0
    ok, why = check_within_tolerance(c, new_x_mm=10.0001, new_y_mm=15.0)
    assert ok is False
    assert why != ""


def test_xy_zero_tolerance_exact_same_position_ok():
    c = Constraint(ref="J1", x_mm=10.0, y_mm=15.0)
    ok, _ = check_within_tolerance(c, new_x_mm=10.0, new_y_mm=15.0)
    assert ok is True


def test_xy_missing_one_proposed_coord_holds_pinned():
    """A missing proposed coordinate means 'no change on that axis' (keeps the
    pinned value), so only the supplied axis contributes distance."""
    c = Constraint(ref="J1", x_mm=10.0, y_mm=15.0, xy_tolerance_mm=0.5)
    ok, _ = check_within_tolerance(c, new_x_mm=10.4)  # y unspecified → 15.0
    assert ok is True
    ok2, _ = check_within_tolerance(c, new_x_mm=10.9)
    assert ok2 is False


def test_xy_unconstrained_when_constraint_omits_pose():
    """Omitted pinned x/y → that axis is unconstrained, any pose passes."""
    c = Constraint(ref="J1", rotation_deg=90.0)  # no x_mm/y_mm
    ok, _ = check_within_tolerance(c, new_x_mm=999.0, new_y_mm=-999.0)
    assert ok is True


# --- check_within_tolerance: rotation ------------------------------------

def test_rotation_within_tolerance_ok():
    c = Constraint(ref="J1", rotation_deg=90.0, rot_tolerance_deg=5.0)
    ok, _ = check_within_tolerance(c, new_rotation_deg=93.0)
    assert ok is True


def test_rotation_beyond_tolerance_refused():
    c = Constraint(ref="J1", rotation_deg=90.0, rot_tolerance_deg=5.0)
    ok, why = check_within_tolerance(c, new_rotation_deg=100.0)
    assert ok is False
    assert "10" in why and "5" in why


def test_rotation_wraparound_359_to_1_is_2deg():
    """359°→1° is a 2° turn, not 358° — must pass a 5° tolerance."""
    c = Constraint(ref="J1", rotation_deg=359.0, rot_tolerance_deg=5.0)
    ok, _ = check_within_tolerance(c, new_rotation_deg=1.0)
    assert ok is True
    # and a genuine 10° turn off 359 → 9° still inside? 359→9 = 10° > 5 → refuse
    ok2, _ = check_within_tolerance(c, new_rotation_deg=9.0)
    assert ok2 is False


def test_rotation_wraparound_negative():
    c = Constraint(ref="J1", rotation_deg=5.0, rot_tolerance_deg=10.0)
    ok, _ = check_within_tolerance(c, new_rotation_deg=-3.0)  # delta 8°
    assert ok is True


def test_rotation_zero_tolerance_refuses_any_turn():
    c = Constraint(ref="J1", rotation_deg=90.0)  # rot_tolerance_deg 0.0
    ok, _ = check_within_tolerance(c, new_rotation_deg=90.5)
    assert ok is False
    ok2, _ = check_within_tolerance(c, new_rotation_deg=90.0)
    assert ok2 is True


# --- check_within_tolerance: layer ---------------------------------------

def test_layer_change_always_refused():
    c = Constraint(ref="J1", layer="F.Cu")
    ok, why = check_within_tolerance(c, new_layer="B.Cu")
    assert ok is False
    assert "F.Cu" in why and "B.Cu" in why


def test_layer_same_layer_ok():
    c = Constraint(ref="J1", layer="F.Cu")
    ok, _ = check_within_tolerance(c, new_layer="F.Cu")
    assert ok is True


def test_layer_unconstrained_when_constraint_omits_layer():
    c = Constraint(ref="J1", x_mm=1.0, y_mm=1.0)  # no layer pin
    ok, _ = check_within_tolerance(c, new_layer="B.Cu")
    assert ok is True


# --- refuse_if_fixed: tolerance-aware ------------------------------------

def test_refuse_if_fixed_allows_within_tolerance_move(tmp_path: Path):
    c = _c(tmp_path / "c.json", ref="J1", x_mm=10.0, y_mm=15.0,
           xy_tolerance_mm=0.5, reason="chassis")
    assert refuse_if_fixed(c, "J1", op="move", new_x_mm=10.3, new_y_mm=15.0) is None


def test_refuse_if_fixed_refuses_beyond_tolerance_with_overage(tmp_path: Path):
    c = _c(tmp_path / "c.json", ref="J1", x_mm=10.0, y_mm=15.0,
           xy_tolerance_mm=0.5, reason="chassis")
    r = refuse_if_fixed(c, "J1", op="move", new_x_mm=12.0, new_y_mm=15.0)
    assert r is not None
    assert r["ok"] is False
    assert r["fixed_ref"] == "J1"
    assert "chassis" in r["reason"]
    # overage detail threaded into reason
    assert "xy_tolerance_mm" in r["reason"]
    assert "1.5" in r["reason"]
    assert "force=True" in r["reason"]


def test_refuse_if_fixed_zero_tolerance_refuses_any_move(tmp_path: Path):
    """Back-compat: a zero-tolerance pinned ref refuses any nonzero move."""
    c = _c(tmp_path / "c.json", ref="J1", x_mm=10.0, y_mm=15.0, reason="frozen")
    r = refuse_if_fixed(c, "J1", op="move", new_x_mm=10.001, new_y_mm=15.0)
    assert r is not None and r["ok"] is False
    # exact-same position is allowed
    assert refuse_if_fixed(c, "J1", op="move", new_x_mm=10.0, new_y_mm=15.0) is None


def test_refuse_if_fixed_no_pose_refuses_outright(tmp_path: Path):
    """Legacy call shape (no proposed pose) still refuses unconditionally —
    keeps pose-less 'don't touch' entries untouchable."""
    c = _c(tmp_path / "c.json", ref="J1", reason="hands off")
    r = refuse_if_fixed(c, "J1", op="move")
    assert r is not None and r["ok"] is False


def test_refuse_if_fixed_poseless_constraint_refuses_even_with_pose(tmp_path: Path):
    """A ref pinned with no pose fields refuses even when a pose is proposed —
    there's no tolerance to evaluate against."""
    c = _c(tmp_path / "c.json", ref="J1", reason="hands off")
    r = refuse_if_fixed(c, "J1", op="move", new_x_mm=10.0, new_y_mm=15.0)
    assert r is not None and r["ok"] is False


def test_refuse_if_fixed_rotation_within_tolerance_allowed(tmp_path: Path):
    c = _c(tmp_path / "c.json", ref="J1", rotation_deg=90.0, rot_tolerance_deg=5.0)
    assert refuse_if_fixed(c, "J1", op="rotate", new_rotation_deg=93.0) is None


def test_refuse_if_fixed_rotation_beyond_tolerance_refused(tmp_path: Path):
    c = _c(tmp_path / "c.json", ref="J1", rotation_deg=90.0, rot_tolerance_deg=5.0)
    r = refuse_if_fixed(c, "J1", op="rotate", new_rotation_deg=110.0)
    assert r is not None and r["ok"] is False
    assert "rot_tolerance_deg" in r["reason"]


def test_refuse_if_fixed_layer_change_always_refused(tmp_path: Path):
    c = _c(tmp_path / "c.json", ref="J1", layer="F.Cu", reason="top-only")
    r = refuse_if_fixed(c, "J1", op="set_layer", new_layer="B.Cu")
    assert r is not None and r["ok"] is False


def test_refuse_if_fixed_layer_same_allowed(tmp_path: Path):
    c = _c(tmp_path / "c.json", ref="J1", layer="F.Cu")
    assert refuse_if_fixed(c, "J1", op="set_layer", new_layer="F.Cu") is None


def test_refuse_if_fixed_force_bypasses_out_of_tolerance(tmp_path: Path):
    c = _c(tmp_path / "c.json", ref="J1", x_mm=10.0, y_mm=15.0,
           xy_tolerance_mm=0.5, reason="chassis")
    assert refuse_if_fixed(c, "J1", op="move", new_x_mm=999.0, new_y_mm=999.0,
                           force=True) is None


def test_refuse_if_fixed_unfixed_ref_noop(tmp_path: Path):
    c = _c(tmp_path / "c.json", ref="J1", x_mm=10.0, y_mm=15.0)
    assert refuse_if_fixed(c, "R99", op="move", new_x_mm=0.0, new_y_mm=0.0) is None


# --- IPC integration (offline; short-circuits before kipy) ---------------

def _write_sidecar(path: Path, entry: dict) -> str:
    path.write_text(json.dumps({"version": 1, "fixed": [entry]}))
    return str(path)


def test_ipc_move_out_of_tolerance_refuses_before_kipy(tmp_path: Path):
    """An out-of-tolerance move must refuse before kipy is touched (proven by
    the structured fixed_ref refusal rather than a board/connection error)."""
    p = _write_sidecar(tmp_path / "c.json", {
        "ref": "J1", "x_mm": 10.0, "y_mm": 15.0,
        "xy_tolerance_mm": 0.5, "reason": "chassis cutout",
    })
    from kicad_mcp import ipc
    res = ipc.move_footprint("J1", 12.0, 15.0, constraints_path=p)
    assert res["ok"] is False
    assert res["fixed_ref"] == "J1"
    assert "chassis cutout" in res["constraint_reason"]
    assert "xy_tolerance_mm" in res["reason"]


def test_ipc_move_in_tolerance_proceeds_past_constraint(tmp_path: Path):
    """An in-tolerance move must NOT be a constraint refusal — it yields to
    kipy (which then errors with 'no board open', anything but a fixed_ref
    refusal). That proves the tolerance gate let it through."""
    p = _write_sidecar(tmp_path / "c.json", {
        "ref": "J1", "x_mm": 10.0, "y_mm": 15.0,
        "xy_tolerance_mm": 1.0, "reason": "chassis cutout",
    })
    from kicad_mcp import ipc
    res = ipc.move_footprint("J1", 10.3, 15.0, constraints_path=p)
    assert res.get("fixed_ref") is None
    assert res.get("ok") is not True  # falls through to kipy/board error


def test_ipc_rotate_in_tolerance_proceeds_past_constraint(tmp_path: Path):
    p = _write_sidecar(tmp_path / "c.json", {
        "ref": "J1", "rotation_deg": 90.0, "rot_tolerance_deg": 5.0,
        "reason": "keyed connector",
    })
    from kicad_mcp import ipc
    res = ipc.rotate_footprint("J1", 3.0, constraints_path=p)  # 3° turn ≤ 5°
    assert res.get("fixed_ref") is None
    assert res.get("ok") is not True


def test_ipc_rotate_out_of_tolerance_refuses_before_kipy(tmp_path: Path):
    p = _write_sidecar(tmp_path / "c.json", {
        "ref": "J1", "rotation_deg": 90.0, "rot_tolerance_deg": 5.0,
        "reason": "keyed connector",
    })
    from kicad_mcp import ipc
    res = ipc.rotate_footprint("J1", 20.0, constraints_path=p)  # 20° > 5°
    assert res["ok"] is False
    assert res["fixed_ref"] == "J1"
    assert "rot_tolerance_deg" in res["reason"]


def test_ipc_set_layer_change_refuses_before_kipy(tmp_path: Path):
    p = _write_sidecar(tmp_path / "c.json", {
        "ref": "J1", "layer": "F.Cu", "reason": "top-only part",
    })
    from kicad_mcp import ipc
    res = ipc.set_footprint_layer("J1", "B.Cu", constraints_path=p)
    assert res["ok"] is False
    assert res["fixed_ref"] == "J1"


def test_ipc_move_force_bypasses_tolerance(tmp_path: Path):
    p = _write_sidecar(tmp_path / "c.json", {
        "ref": "J1", "x_mm": 10.0, "y_mm": 15.0,
        "xy_tolerance_mm": 0.1, "reason": "chassis",
    })
    from kicad_mcp import ipc
    res = ipc.move_footprint("J1", 999.0, 999.0, constraints_path=p, force=True)
    assert res.get("fixed_ref") is None
    assert res.get("ok") is not True

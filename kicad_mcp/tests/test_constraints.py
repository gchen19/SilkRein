"""Placement constraints sidecar tests.

Exercises the loader schema + refusal helper offline. IPC-side integration
(where kipy actually sees a fixed ref and refuses the move) is covered
implicitly by the IPC mutation tests when they run with a live board;
here we pin down the pure-Python contract.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.constraints import (
    Constraint, Constraints, ConstraintsSchemaError,
    constraints_path_for, load_constraints, refuse_if_fixed,
)


REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _no_live_board(monkeypatch):
    """A mutation let past the constraint gate (``force=True``) must stop at
    "no board", never reach a KiCad that happens to be open: with a PCB Editor
    open, test_ipc_move_force_bypasses_constraint_check moved J1 to (10, 20)
    on whatever board it held (#424; test_constraints_tolerance.py had the
    same hole, #421)."""
    from silkroute.core import ipc as core_ipc
    monkeypatch.setattr(core_ipc, "_get_board_for_mutation", lambda batched: (
        None, {"ok": False, "reason": "no board in this test"}))


# --- loader schema ---------------------------------------------------------

def test_load_constraints_solar_charger_example():
    """The sidecar example shipped with solar_charger parses cleanly and
    pins the 4 chassis-mated connectors."""
    p = REPO / "solar_charger" / "solar_charger.constraints.json"
    c = load_constraints(p)
    assert c.version == 1
    assert set(c.refs()) == {"J1", "J2", "J5", "J6"}
    assert c.is_fixed("J1")
    assert not c.is_fixed("R1")
    j1 = c.get("J1")
    assert j1 is not None
    assert "USB-C" in j1.reason


def test_load_constraints_missing_file_returns_empty(tmp_path: Path):
    """Non-existent file → empty Constraints (not an error). Lets callers
    pass the path unconditionally without checking existence first."""
    c = load_constraints(tmp_path / "nonexistent.constraints.json")
    assert c.version == 1
    assert c.fixed == {}
    assert not c.is_fixed("J1")


def test_load_constraints_rejects_forward_incompat_version(tmp_path: Path):
    """Version newer than what we understand must raise — silently ignoring
    a future schema means newer constraints get dropped on the floor."""
    p = tmp_path / "future.constraints.json"
    p.write_text(json.dumps({"version": 99, "fixed": []}))
    with pytest.raises(ConstraintsSchemaError, match="version 99"):
        load_constraints(p)


def test_load_constraints_rejects_missing_ref(tmp_path: Path):
    p = tmp_path / "bad.constraints.json"
    p.write_text(json.dumps({
        "version": 1,
        "fixed": [{"x_mm": 10.0, "y_mm": 20.0}],  # no ref
    }))
    with pytest.raises(ConstraintsSchemaError, match="missing required 'ref'"):
        load_constraints(p)


def test_load_constraints_rejects_duplicate_refs(tmp_path: Path):
    p = tmp_path / "dup.constraints.json"
    p.write_text(json.dumps({
        "version": 1,
        "fixed": [
            {"ref": "J1", "reason": "first"},
            {"ref": "J1", "reason": "second"},
        ],
    }))
    with pytest.raises(ConstraintsSchemaError, match="duplicate constraint"):
        load_constraints(p)


def test_load_constraints_rejects_invalid_json(tmp_path: Path):
    p = tmp_path / "bad.constraints.json"
    p.write_text("{this is not json")
    with pytest.raises(ConstraintsSchemaError, match="invalid JSON"):
        load_constraints(p)


def test_load_constraints_pulls_optional_fields(tmp_path: Path):
    """xy_tolerance_mm / rot_tolerance_deg / layer / rotation_deg are all
    optional — defaults must round-trip cleanly."""
    p = tmp_path / "full.constraints.json"
    p.write_text(json.dumps({
        "version": 1,
        "fixed": [{
            "ref": "J1", "x_mm": 10.5, "y_mm": 15.25,
            "rotation_deg": 90.0, "layer": "F.Cu",
            "xy_tolerance_mm": 0.1, "rot_tolerance_deg": 0.5,
            "reason": "chassis",
        }],
    }))
    c = load_constraints(p)
    entry = c.get("J1")
    assert entry is not None
    assert entry.x_mm == 10.5
    assert entry.y_mm == 15.25
    assert entry.rotation_deg == 90.0
    assert entry.layer == "F.Cu"
    assert entry.xy_tolerance_mm == 0.1
    assert entry.rot_tolerance_deg == 0.5


# --- refusal helper --------------------------------------------------------

def test_refuse_if_fixed_with_no_constraints_is_noop():
    assert refuse_if_fixed(None, "J1", op="move") is None


def test_refuse_if_fixed_on_unfixed_ref_is_noop(tmp_path: Path):
    c = Constraints(version=1, path=tmp_path / "c.json",
                    fixed={"J1": Constraint(ref="J1")})
    assert refuse_if_fixed(c, "R99", op="move") is None


def test_refuse_if_fixed_on_fixed_ref_returns_structured_refusal(tmp_path: Path):
    c = Constraints(version=1, path=tmp_path / "c.json",
                    fixed={"J1": Constraint(ref="J1", reason="chassis USB")})
    refusal = refuse_if_fixed(c, "J1", op="move")
    assert refusal is not None
    assert refusal["ok"] is False
    assert "J1" in refusal["reason"]
    assert "chassis USB" in refusal["reason"]
    assert "force=True" in refusal["reason"]
    assert refusal["fixed_ref"] == "J1"
    assert refusal["constraint_reason"] == "chassis USB"


def test_refuse_if_fixed_with_force_is_noop(tmp_path: Path):
    c = Constraints(version=1, path=tmp_path / "c.json",
                    fixed={"J1": Constraint(ref="J1", reason="chassis")})
    assert refuse_if_fixed(c, "J1", op="move", force=True) is None


# --- path helper -----------------------------------------------------------

def test_constraints_path_for_kicad_pro():
    p = constraints_path_for("/tmp/foo/bar.kicad_pro")
    assert p == Path("/tmp/foo/bar.constraints.json")


def test_constraints_path_for_kicad_pcb():
    p = constraints_path_for("/tmp/foo/bar.kicad_pcb")
    assert p == Path("/tmp/foo/bar.constraints.json")


def test_constraints_path_for_bare_stem():
    p = constraints_path_for("/tmp/proj/mything")
    assert p == Path("/tmp/proj/mything.constraints.json")


# --- IPC integration surface (offline smoke) ------------------------------

def test_ipc_move_refuses_fixed_without_kipy(tmp_path: Path):
    """IPC entry point's constraint check happens BEFORE kipy is imported.
    Verify the refusal path short-circuits without needing a live board."""
    p = tmp_path / "c.json"
    p.write_text(json.dumps({
        "version": 1,
        "fixed": [{"ref": "J1", "reason": "test"}],
    }))
    from kicad_mcp import ipc
    # No board open — but the constraint check should fire before we get
    # anywhere near kipy.
    res = ipc.move_footprint("J1", 10.0, 20.0, constraints_path=str(p))
    assert res["ok"] is False
    assert res["fixed_ref"] == "J1"
    assert "test" in res["constraint_reason"]


def test_ipc_move_force_bypasses_constraint_check(tmp_path: Path):
    """force=True should let the call through to kipy — it'll fail for
    "no board open" instead of the constraint refusal, which proves the
    constraint short-circuit yielded."""
    p = tmp_path / "c.json"
    p.write_text(json.dumps({
        "version": 1,
        "fixed": [{"ref": "J1", "reason": "test"}],
    }))
    from kicad_mcp import ipc
    res = ipc.move_footprint("J1", 10.0, 20.0, constraints_path=str(p), force=True)
    # Should NOT be a constraint refusal.
    assert res.get("fixed_ref") is None
    # Should instead be a connection / kipy error — anything but OK.
    assert res.get("ok") is not True


# --- find_footprints(fixed=...) filter -------------------------------------

def test_find_footprints_fixed_requires_constraints_path():
    """Offline assertion: fixed=True without a sidecar path returns a
    structured refusal before kipy is touched."""
    from kicad_mcp.queries import find_footprints
    res = find_footprints(fixed=True)
    assert res["ok"] is False
    assert "constraints_path" in res["reason"]


def test_find_footprints_fixed_reports_schema_error(tmp_path: Path):
    """Bad sidecar surfaces as a clean refusal (not a crash), before kipy."""
    from kicad_mcp.queries import find_footprints
    bad = tmp_path / "bad.constraints.json"
    bad.write_text('{"not": "valid schema"}')
    res = find_footprints(fixed=True, constraints_path=str(bad))
    assert res["ok"] is False
    assert "constraints file invalid" in res["reason"]

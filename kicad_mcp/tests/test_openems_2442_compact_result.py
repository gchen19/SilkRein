"""Issue SR-2442 — ``openems_synthesize_ifa``'s result outgrew the agent (58 KB
pretty-printed on round 3 A; the client persisted it, the agent's reader
refused it) and ``openems_antenna_gate`` had no default port, so the agent
guessed one 5 mm up the feed and refused at −9.94 dB a board whose own port
read −14.68 dB.

Now: the MCP result is the compact view by default (``full_record`` first,
≤ 20 KB pretty-printed on the A record), the whole record is on disk, the
emitted board carries its port as ``Antenna_Port_*`` footprint properties,
and the gate reads the port off the board (or the sidecar beside a board
emitted before this) when none is given. The A record and board are the
fixture (``tests/fixtures/openems_2442``, tree ``d17ed179``). No openEMS
solve runs.
"""
from __future__ import annotations

import copy
import json
import math
import shutil
from pathlib import Path

import numpy as np
import pytest

import kicad_mcp.openems.antenna_gate as ag
import kicad_mcp.openems.ifa as ifa_facade
import kicad_mcp.openems.ifa_tune as _IFA
import kicad_mcp.openems.server as srv
from kicad_mcp.analysis.antenna_substrate import footprint_declarations
from kicad_mcp.openems.antenna_gate import antenna_gate
from kicad_mcp.openems.ifa_geometry import emit_ifa_board, ifa_result_path_for
from kicad_mcp.openems.ifa_result_view import (
    COMPACT_BYTES_BAR,
    PORT_PROPERTY_KEYS,
    compact_ifa_result,
    port_from_board,
    port_offset_mm,
)
from kicad_mcp.openems.ifa_tune import tune_ifa
from tests.test_openems_2415_lumped_match import TUNE, _fake
from tests.test_openems_ifa import _dims, _layout
from tests.util.rebind import rebind_everywhere

HERE = Path(__file__).resolve().parent
FIX = HERE / "fixtures" / "openems_2442"
A_RECORD = FIX / "ble_ifa.ifa_result.json"
A_BOARD = FIX / "ble_ifa.kicad_pcb"
EXAMPLES = HERE.parents[1] / "evals" / "examples"
A_PORT = {"at": [5.7838, 10.0], "width_mm": 2.949273, "axis": "x"}
BLE = [2.400e9, 2.4835e9]
F0 = 2.44175e9


def _pretty_bytes(d) -> int:
    return len(json.dumps(d, indent=2, default=str))


def _a_result() -> dict:
    return json.loads(A_RECORD.read_text())["result"]


# --- the compact view on the recorded A result -------------------------------

def test_the_a_record_is_the_issue_s_size_and_compacts_under_the_bar():
    full = _a_result()
    assert full["solves"] == 7 and len(full["lumped_match"]["candidates"]) == 2
    assert _pretty_bytes(full) > 50_000                      # the issue's 58 KB
    c = compact_ifa_result(full, full_record=str(A_RECORD))
    assert _pretty_bytes(c) <= COMPACT_BYTES_BAR, _pretty_bytes(c)
    assert list(c)[:2] == ["full_record", "detail"]
    assert c["full_record"] == str(A_RECORD) and c["detail"] == "compact"


def test_the_compact_view_keeps_what_the_next_call_is_made_on():
    full = _a_result()
    c = compact_ifa_result(full, full_record="x")
    for k in ("ok", "converged", "stop_reason", "dims", "best_pick", "coverage",
              "match", "solver_time", "board", "mesh_bias", "polish"):
        assert c[k] == full[k], k
    assert c["board"]["port"] == A_PORT
    assert c["best"]["control"] == full["best"]["control"]       # every check, verbatim
    res = c["best"]["resonance"]
    for k in ("f_res_hz", "s11_at_f0_db", "r_at_res_ohm", "x_at_res_ohm",
              "bw_10db_hz", "band_10db_hz", "z_at_f0_ohm", "detuning_pct",
              "f_res_from", "passive_ok"):
        assert res[k] == full["best"]["resonance"][k], k
    lm = c["lumped_match"]
    assert lm["elements"] == full["lumped_match"]["elements"]
    assert lm["residual"] == "band" and lm["ok"] is True
    assert lm["bare"]["worst_db"] == -14.68 and lm["matched"]["worst_db"] == -21.21
    assert lm["n_candidates"] == 2
    assert lm["candidates"][0]["elements"] == ["7.5nH", "5.1pF"]
    assert (c["best"]["metrics"]["radiation_efficiency"]
            == full["best"]["metrics"]["radiation_efficiency"])
    assert c["best"]["loss_model"]["loss_tangent"] == 0.02
    assert c["best"]["engine_health"]["verdict"] == "decayed"
    assert len(c["history"]) == 7
    assert [h["knob"] for h in c["history"]] == [h["knob"] for h in full["history"]]
    kept = [h for h in c["history"] if h["kept"]]
    assert len(kept) == 1 and kept[0]["sim_path"] == full["best"]["sim_path"]


def test_the_bulk_is_named_as_in_the_record_not_silently_dropped():
    full = _a_result()
    c = compact_ifa_result(full, full_record="x")
    assert c["best"]["e_plane"] == "in full_record"
    assert c["best"]["h_plane"] == "in full_record"
    assert c["best"]["layout"] == "in full_record"
    assert c["best"]["resonance"]["band_trace"] == "in full_record"
    assert "candidates" not in c["best"]["resonance"]
    assert c["best"]["resonance"]["n_candidates"] == len(full["best"]["resonance"]["candidates"])
    assert c["best"]["resonance"]["coverage"] == "= coverage"
    assert all("candidates" not in h and "track_hz" not in h for h in c["history"])
    assert all("sim_path" not in h for h in c["history"] if not h["kept"])
    assert "arm_steps" not in c and "height_steps" not in c and "tap_steps" not in c
    assert c["steps"]["arm"]["n"] == len(full["arm_steps"])
    assert c["steps"]["arm"]["last"] == full["arm_steps"][-1]["detail"]
    assert c["steps"]["height"]["n"] == 1 and c["steps"]["tap"]["n"] == 0
    assert c["sim_dirs"]["n_removed"] == len(full["sim_dirs"]["removed"])
    assert "removed" not in c["sim_dirs"]
    # the full record is untouched
    assert "band_trace" in full["best"]["resonance"]


@pytest.mark.parametrize(
    "record", sorted(EXAMPLES.glob("antenna_ifa_*/*/workdir/*.ifa_result.json")),
    ids=lambda p: f"{p.parents[2].name}/{p.name}")
def test_every_promoted_eval_record_compacts_under_the_bar(record):
    full = json.loads(record.read_text())["result"]
    c = compact_ifa_result(full, full_record=str(record))
    assert _pretty_bytes(c) <= COMPACT_BYTES_BAR, (record, _pretty_bytes(c))
    assert c["board"]["port"]["at"] == full["board"]["port"]["at"]
    assert c["best"]["control"] == full["best"]["control"]


def test_the_2415_synthetic_rig_compacts_under_the_bar(monkeypatch):
    """The issue's bar on the SR-2415 rig: tune_ifa with B's sweep on every
    solve (two L-section candidates), the full record's size beside it."""
    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", _fake(calls=[]))
    t = tune_ifa(**TUNE)
    assert t["ok"] and len(t["lumped_match"]["candidates"]) == 2
    c = compact_ifa_result(t, full_record="x")
    assert _pretty_bytes(c) <= COMPACT_BYTES_BAR, _pretty_bytes(c)
    assert c["lumped_match"]["elements"] == t["lumped_match"]["elements"]


# --- through the MCP tool, tune_ifa recorded -----------------------------------

@pytest.fixture
def a_tune(monkeypatch):
    """``tune_ifa`` returns the A record (board / retention / cost stripped:
    the tool recomputes them), so the MCP seam is measured on the real thing."""
    base = _a_result()
    for k in ("board", "sim_dirs", "solver_time", "result_file"):
        base.pop(k, None)
    calls: list[dict] = []

    def fake_tune(**kw):
        calls.append(kw)
        return copy.deepcopy(base)

    monkeypatch.setattr(ifa_facade, "tune_ifa", fake_tune)
    monkeypatch.setattr(srv.OpenEMSBackend, "available",
                        lambda self: {"available": True})
    return calls


def test_the_mcp_result_is_compact_by_default_and_names_the_record_first(tmp_path, a_tune):
    out = tmp_path / "ble_ifa.kicad_pcb"
    r = srv.openems_synthesize_ifa(f0_hz=F0, band_hz=BLE, s11_max_db=-10.0,
                                   out_pcb=str(out), sim_dir=str(tmp_path / "sim"))
    assert r["ok"]
    size = _pretty_bytes(r)
    assert size <= COMPACT_BYTES_BAR, size
    assert next(iter(r)) == "full_record"
    side = ifa_result_path_for(out)
    assert r["full_record"] == r["result_file"] == str(side)
    assert r["board"]["port"]["at"] == A_PORT["at"] and r["board"]["path"] == str(out)
    # the record on disk is the FULL result, the view is derived from it
    doc = json.loads(side.read_text())
    assert _pretty_bytes(doc["result"]) > 50_000
    assert "band_trace" in doc["result"]["best"]["resonance"]
    assert doc["result"]["best"]["e_plane"]["theta_deg"]
    assert doc["result"]["board"]["port"]["at"] == A_PORT["at"]
    assert "detail" not in doc["result"]           # the record is not a view


def test_detail_full_returns_everything_inline(tmp_path, a_tune):
    out = tmp_path / "ble_ifa.kicad_pcb"
    r = srv.openems_synthesize_ifa(f0_hz=F0, out_pcb=str(out), detail="full")
    assert r["ok"] and r["detail"] == "full" and next(iter(r)) == "full_record"
    assert _pretty_bytes(r) > 50_000
    assert "band_trace" in r["best"]["resonance"] and "e_plane" in r["best"]
    assert r["arm_steps"] and r["sim_dirs"]["removed"] == []    # dirs never existed


def test_without_a_board_the_record_goes_under_sim_dir(tmp_path, a_tune):
    sim = tmp_path / "sim"
    r = srv.openems_synthesize_ifa(f0_hz=F0, sim_dir=str(sim))
    assert r["ok"] and "result_file" not in r
    assert r["full_record"] == str(sim / "ifa_result.json")
    doc = json.loads((sim / "ifa_result.json").read_text())
    assert doc["pcb"] is None and "e_plane" in doc["result"]["best"]
    assert not r.get("warnings")


def test_with_neither_the_compact_view_says_the_record_was_not_written(a_tune):
    r = srv.openems_synthesize_ifa(f0_hz=F0)
    assert r["ok"] and r["full_record"] is None
    assert any("not written anywhere" in w for w in r["warnings"])
    assert r["best"]["e_plane"] == "in full_record"


def test_an_unknown_detail_is_refused_before_any_solve(a_tune):
    r = srv.openems_synthesize_ifa(f0_hz=F0, detail="verbose")
    assert r["ok"] is False and "detail" in r["error"] and a_tune == []


# --- the board carries its port ---------------------------------------------------

def _result():
    d = _dims()
    return {"dims": d, "layout": _layout(d),
            "setup": {"eps_r": 4.4, "h_mm": 0.8, "f0_hz": 2.45e9},
            "loss_model": {"loss_tangent": 0.02}}


def test_the_emitted_board_carries_its_port_as_footprint_properties(tmp_path):
    board = emit_ifa_board(_result(), tmp_path / "ifa.kicad_pcb")
    props = footprint_declarations(board["path"])["AE1"]["properties"]
    assert set(PORT_PROPERTY_KEYS) <= set(props)
    x, y = board["port"]["at"]
    assert props["Antenna_Port_At_mm"] == f"{x:g} {y:g}"
    assert float(props["Antenna_Port_Width_mm"]) == board["port"]["width_mm"]
    assert props["Antenna_Port_Axis"] == "x" and props["Antenna_Port_Z0_Ohm"] == "50"
    found = port_from_board(board["path"], "AE1")
    assert found["source"] == "board"
    assert found["port"] == board["port"]
    assert port_from_board(board["path"], "AE2") is None


def test_a_board_from_before_2442_is_read_from_its_sidecar(tmp_path):
    """The A board (tree d17ed179) has no port properties; its record beside
    it does, and the board's SHA-256 still matches the record's."""
    pcb = tmp_path / "ble_ifa.kicad_pcb"
    shutil.copy(A_BOARD, pcb)
    assert "Antenna_Port" not in pcb.read_text()
    assert port_from_board(pcb, "AE1") is None             # no sidecar yet
    shutil.copy(A_RECORD, ifa_result_path_for(pcb))
    found = port_from_board(pcb, "AE1")
    assert found["source"] == "sidecar" and found["port"] == A_PORT
    assert found["sidecar"] == str(ifa_result_path_for(pcb))
    # an edited board no longer matches: the stale record is named, not used
    pcb.write_text(pcb.read_text() + "\n")
    stale = port_from_board(pcb, "AE1")
    assert stale["port"] is None and "pcb_sha256" in stale["note"]


# --- the gate ---------------------------------------------------------------------

def _rlc_sim(port, *, f_res=2.455e9, r=48.0, q=7.0):
    f = np.linspace(0.55 * F0, 1.45 * F0, 701)
    x = r * q * (f / f_res - f_res / f)
    return {"ok": True,
            "z_in_freq_ohm": {"freq_hz": f.tolist(), "re": [r] * len(f),
                              "im": x.tolist()},
            "engine_health": {"parsed": True, "healthy": True, "verdict": "decayed"},
            "mesh": {"estimated_cells": 1}, "warnings": [], "sim_path": None,
            "loss_model": {"lossless": False, "loss_tangent": 0.02,
                           "dielectric_model": "constant_kappa",
                           "copper_conductivity_s_per_m": 5.8e7},
            "timestep_budget": {}, "port_used": port}


@pytest.fixture
def gate_solve(monkeypatch):
    """The gate's solve replaced by a matched series-RLC at the port it is
    handed; records the port each call solved at."""
    ports: list[dict] = []

    def fake(pcb_path, port, knobs, **kw):
        ports.append(dict(port))
        return _rlc_sim(port), ag.mesh_cell_report(F0, knobs["resolution_mm"])

    monkeypatch.setattr(ag, "_solve_within_budget", fake)
    return ports


def test_rules_only_reports_the_board_s_port_without_needing_one(tmp_path):
    board = emit_ifa_board(_result(), tmp_path / "ifa.kicad_pcb")
    r = antenna_gate(board["path"], antenna_ref="AE1", f0_hz=2.45e9,
                     rules_only=True, write_verdict=False)
    assert r["ok"] and r["stage"] == "rules"
    assert r["board_port"] == {"port": board["port"], "source": "board"}


def test_the_gate_defaults_to_the_board_s_port_and_records_the_source(tmp_path, gate_solve):
    board = emit_ifa_board(_result(), tmp_path / "ifa.kicad_pcb")
    r = antenna_gate(board["path"], antenna_ref="AE1", f0_hz=2.45e9, band_hz=BLE,
                     s11_max_db=-10.0, write_verdict=True)
    assert r["ok"] and r["stage"] == "verdict", r.get("error")
    assert r["port"] == board["port"] and r["port_source"] == "board"
    assert gate_solve == [board["port"]]
    assert "port_offset_mm" not in r
    assert r["passed"] is True, r["reasons"]
    # the verdict sidecar carries where the port came from
    rec = json.loads(Path(r["verdict_path"]).read_text())
    entry = rec["antennas"]["AE1"]
    assert entry["port_source"] == "board" and entry["port"] == board["port"]
    assert entry["board_port"]["source"] == "board"


def test_the_a_board_gates_at_its_recorded_port_with_no_port_given(tmp_path, gate_solve):
    pcb = tmp_path / "ble_ifa.kicad_pcb"
    shutil.copy(A_BOARD, pcb)
    shutil.copy(A_RECORD, ifa_result_path_for(pcb))
    r = antenna_gate(pcb, antenna_ref="AE1", f0_hz=F0, band_hz=BLE,
                     s11_max_db=-10.0, write_verdict=False)
    assert r["ok"], r.get("error")
    assert r["port_source"] == "sidecar" and r["port"] == A_PORT
    assert gate_solve == [A_PORT]


def test_the_round_3_guess_is_flagged_with_its_offset(tmp_path, gate_solve):
    """The agent's call: ``at [5.7838, 15]`` on a board solved at y = 10 —
    5 mm up a 2.95 mm feed, more than one width, so it is a warning with
    the offset, never silent."""
    pcb = tmp_path / "ble_ifa.kicad_pcb"
    shutil.copy(A_BOARD, pcb)
    shutil.copy(A_RECORD, ifa_result_path_for(pcb))
    guessed = {"at": [5.7838, 15.0], "width_mm": 2.949273, "axis": "x"}
    r = antenna_gate(pcb, antenna_ref="AE1", f0_hz=F0, band_hz=BLE,
                     port=guessed, write_verdict=False)
    assert r["ok"] and r["port_source"] == "caller"
    assert r["port_offset_mm"] == 5.0 == port_offset_mm(guessed, A_PORT)
    assert gate_solve == [guessed]                      # the caller's port IS solved
    flagged = [w for w in r["warnings"] if "5.0 mm from the port the board was solved at" in w]
    assert flagged and "SR-2442" not in flagged[0] and "sidecar" in flagged[0]
    assert r["passed"] is True                          # a warning, not a refusal


def test_an_explicit_port_within_a_feed_width_is_not_flagged(tmp_path, gate_solve):
    board = emit_ifa_board(_result(), tmp_path / "ifa.kicad_pcb")
    port = dict(board["port"])
    port["at"] = [port["at"][0] + 0.2, port["at"][1]]
    r = antenna_gate(board["path"], antenna_ref="AE1", f0_hz=2.45e9, port=port,
                     write_verdict=False)
    assert r["ok"] and r["port_source"] == "caller"
    assert math.isclose(r["port_offset_mm"], 0.2)
    assert not [w for w in r["warnings"] if "port" in w and "solved at" in w]


def test_a_board_with_no_port_keeps_the_refusal_and_says_where_one_would_be(tmp_path):
    pcb = tmp_path / "bare.kicad_pcb"
    pcb.write_text("(kicad_pcb (version 20241229))\n")
    r = antenna_gate(pcb, antenna_ref="E1", f0_hz=F0, write_verdict=False)
    assert r["ok"] is False and r["board_port"] is None
    assert "a one-port feed site is required" in r["error"]
    assert "SR-2442" not in r["error"] and "Antenna_Port_" in r["error"]


def test_a_stale_sidecar_is_named_in_the_refusal(tmp_path):
    pcb = tmp_path / "ble_ifa.kicad_pcb"
    shutil.copy(A_BOARD, pcb)
    shutil.copy(A_RECORD, ifa_result_path_for(pcb))
    pcb.write_text(pcb.read_text() + "\n")
    r = antenna_gate(pcb, antenna_ref="AE1", f0_hz=F0, write_verdict=False)
    assert r["ok"] is False and r["board_port"]["port"] is None
    assert "pcb_sha256" in r["error"]


def test_the_mcp_gate_tool_accepts_no_port(tmp_path, gate_solve):
    """The MCP seam: ``port`` stays optional and the default reaches the
    library unchanged."""
    board = emit_ifa_board(_result(), tmp_path / "ifa.kicad_pcb")
    r = srv.openems_antenna_gate(board["path"], "AE1", 2.45e9, band_hz=BLE,
                                 write_verdict=False)
    assert r["ok"] and r["port_source"] == "board" and r["port"] == board["port"]

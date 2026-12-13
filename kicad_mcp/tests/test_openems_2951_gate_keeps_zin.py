"""Issue SR-2951 — the gate keeps the Z(f) it graded, beside the board.

Round 8 D's refused match could be re-graded on the gate's own sweep only
because its solve directory had not been cleaned yet. The gate now writes the
driven port's sweep to ``<board>.antenna_zin.json`` — not into the tool
result or the verdict sidecar, which an agent reads whole.
"""
from __future__ import annotations

import json

import numpy as np

from kicad_mcp.openems import antenna_gate as ag
from kicad_mcp.openems import run as run_mod
from tests.test_antenna_gate import BLE, F0, _fake_pcb, _series, _sweep_result
from tests.util.rebind import rebind_everywhere

_PORT = {"at": [1.0, 1.0], "width_mm": 0.5, "axis": "x"}


def _gate(monkeypatch, pcb, z_of, **kw):
    sim = _sweep_result(z_of, F0)
    rebind_everywhere(monkeypatch, run_mod, "simulate_ports", lambda *a, **k: sim)
    return sim, ag.antenna_gate(pcb, antenna_ref="E1", f0_hz=F0, band_hz=BLE,
                                port=_PORT, **kw)


def test_the_gate_records_the_sweep_it_graded(monkeypatch, tmp_path):
    pcb = _fake_pcb(tmp_path)
    sim, r = _gate(monkeypatch, pcb, _series(F0, 42.0))
    zf = sim["z_in_freq_ohm"]
    assert r["zin_path"] == str(ag.zin_path_for(pcb))
    got = ag.load_zin_sweep(pcb, "E1")
    assert got["stale"] is False and got["z0_ohm"] == 50.0
    assert np.allclose(got["freq_hz"], zf["freq_hz"], atol=0.1)
    assert np.allclose(got["z"], np.asarray(zf["re"]) + 1j * np.asarray(zf["im"]),
                       atol=1e-4)
    # The verdict sidecar names the file and does not carry the sweep.
    side = json.loads(ag.verdict_path_for(pcb).read_text())["antennas"]["E1"]
    assert side["zin_path"] == r["zin_path"]
    for rec in (r, side):
        assert not any(isinstance(v, list) and len(v) >= len(zf["freq_hz"])
                       for v in rec.values())


def test_an_edited_board_reads_as_stale_and_a_second_antenna_is_kept(
        monkeypatch, tmp_path):
    pcb = _fake_pcb(tmp_path)
    _gate(monkeypatch, pcb, _series(F0, 42.0))
    ag.write_zin_sidecar(pcb, "E2", {"freq_hz": [1.0, 2.0], "re": [3.0, 4.0],
                                     "im": [5.0, 6.0]}, z0=50.0)
    assert ag.load_zin_sweep(pcb, "E1") is not None
    assert list(ag.load_zin_sweep(pcb, "E2")["z"]) == [3 + 5j, 4 + 6j]
    pcb.write_text(pcb.read_text() + "\n")
    assert ag.load_zin_sweep(pcb, "E1")["stale"] is True


def test_no_record_without_write_verdict(monkeypatch, tmp_path):
    pcb = _fake_pcb(tmp_path)
    _, r = _gate(monkeypatch, pcb, _series(F0, 42.0), write_verdict=False)
    assert "zin_path" not in r
    assert ag.load_zin_sweep(pcb, "E1") is None

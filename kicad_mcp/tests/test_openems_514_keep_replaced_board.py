"""#514 — a worse ``openems_synthesize_ifa`` result overwrote a better board at
the same path, and the only way back was to solve it again (round 10 B, about
18 minutes). The replaced board is now kept, with its project and sidecars, as
``<stem>.replaced-<n>.*``. No solver: ``tune_ifa`` is a stub whose height and
coverage change from call to call.
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest

import kicad_mcp.openems.ifa as ifa_facade
import kicad_mcp.openems.server as srv
from kicad_mcp.openems.antenna_gate import (
    load_zin_sweep,
    verdict_path_for,
    zin_path_for,
)
from kicad_mcp.openems.ifa_result_view import port_from_board
from tests.test_openems_ifa import _dims, _layout


def _sha(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _snapshot(folder: Path, stem: str) -> dict[str, bytes]:
    return {p.name[len(stem):]: p.read_bytes() for p in folder.iterdir()
            if p.name.startswith(stem + ".") and ".replaced-" not in p.name[len(stem):]}


@pytest.fixture
def synth(tmp_path, monkeypatch):
    """``synth(covered, height)`` runs one stubbed synthesis to ``wifi5.kicad_pcb``."""
    state: dict = {}

    def fake_tune(**kw):
        d = _dims(height_mm=state["height"])
        cov = {"covered_frac": state["covered"]}
        return {"ok": True, "converged": False, "coverage": cov, "dims": d,
                "best": {"dims": d, "layout": _layout(d),
                         "setup": {"eps_r": 4.4, "h_mm": 0.8, "f0_hz": 5.5e9},
                         "resonance": {"f_res_hz": 5.5e9, "coverage": cov}},
                "history": [{"iter": 0}]}
    monkeypatch.setattr(ifa_facade, "tune_ifa", fake_tune)
    monkeypatch.setattr(srv.OpenEMSBackend, "available", lambda self: {"available": True})
    out = tmp_path / "wifi5.kicad_pcb"
    out.with_suffix(".kicad_pro").write_text('{"meta": {"version": 3}}\n')

    def run(covered: float, height: float, **kw) -> dict:
        state.update(covered=covered, height=height)
        return srv.openems_synthesize_ifa(f0_hz=5.5e9, out_pcb=str(out), **kw)
    run.out = out
    return run


def test_the_first_board_comes_back_without_a_solve(tmp_path, synth):
    first = synth(0.888, 4.0)
    assert "replaced_board" not in first                 # nothing was there
    verdict_path_for(synth.out).write_text(json.dumps(
        {"schema": 1, "antennas": {"AE1": {"pcb_sha256": _sha(synth.out)}}}))
    zin_path_for(synth.out).write_text(json.dumps({"schema": 1, "antennas": {"AE1": {
        "pcb_sha256": _sha(synth.out), "freq_hz": [5.5e9], "re": [50.0], "im": [0.0]}}}))
    before = _snapshot(tmp_path, "wifi5")
    assert set(before) == {".kicad_pcb", ".kicad_pro", ".ifa_result.json",
                           ".antenna_verdict.json", ".antenna_zin.json"}

    second = synth(0.60, 5.0)                            # worse, same path
    assert second["ok"] and "error" not in second["board"]
    assert synth.out.read_bytes() != before[".kicad_pcb"]
    kept = second["replaced_board"]
    assert kept["path"] == str(tmp_path / "wifi5.replaced-1.kicad_pcb")
    assert {Path(f).name[len("wifi5.replaced-1"):]: Path(f).read_bytes()
            for f in kept["files"]} == before            # the whole set, byte for byte

    # The kept set stands on its own: project beside it, record and verdict keyed to it.
    pcb = Path(kept["path"])
    assert pcb.with_suffix(".kicad_pro").is_file()
    doc = json.loads(pcb.with_name(pcb.stem + ".ifa_result.json").read_text())
    assert doc["pcb_sha256"] == _sha(pcb)
    assert doc["result"]["coverage"]["covered_frac"] == 0.888
    assert load_zin_sweep(pcb, "AE1")["stale"] is False
    assert port_from_board(pcb, "AE1")["port"]["at"] == first["board"]["port"]["at"]
    # The new board's own record says what it replaced.
    new = json.loads(Path(second["full_record"]).read_text())
    assert new["result"]["replaced_board"] == kept

    # ``restore``, as written: copy the kept set back.
    for f in kept["files"]:
        shutil.copy2(f, tmp_path / Path(f).name.replace(".replaced-1", ""))
    assert _snapshot(tmp_path, "wifi5") == before


def test_later_calls_never_overwrite_an_earlier_copy(tmp_path, synth):
    shas = []
    for i, height in enumerate((4.0, 5.0, 6.0, 7.0)):
        r = synth(0.9 - i / 10, height)
        if i:
            assert Path(r["replaced_board"]["path"]).name == f"wifi5.replaced-{i}.kicad_pcb"
        shas.append(_sha(synth.out))
    assert len(set(shas)) == 4
    assert [_sha(tmp_path / f"wifi5.replaced-{n}.kicad_pcb") for n in (1, 2, 3)] == shas[:3]


def test_a_number_any_file_of_the_set_uses_is_skipped(tmp_path, synth):
    synth(0.888, 4.0)
    orphan = tmp_path / "wifi5.replaced-1.ifa_result.json"
    orphan.write_text("mine")
    r = synth(0.60, 5.0)
    assert Path(r["replaced_board"]["path"]).name == "wifi5.replaced-2.kicad_pcb"
    assert orphan.read_text() == "mine"


def test_a_board_that_cannot_be_kept_is_not_replaced(tmp_path, synth, monkeypatch):
    synth(0.888, 4.0)
    before = _snapshot(tmp_path, "wifi5")

    def full(*a, **kw):
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
    monkeypatch.setattr("silkroute.em.openems.ifa_keep.shutil.copy2", full)
    r = synth(0.60, 5.0, detail="full")
    assert "No space left" in r["board"]["error"] and "not written" in r["board"]["error"]
    assert "replaced_board" not in r
    assert _snapshot(tmp_path, "wifi5") == before        # board and record both
    assert not list(tmp_path.glob("*.replaced-*"))       # no half-kept set
    assert r["coverage"]["covered_frac"] == 0.60         # the tune is still returned


def test_a_failed_tune_touches_nothing(tmp_path, synth, monkeypatch):
    synth(0.888, 4.0)
    before = sorted(p.name for p in tmp_path.iterdir())
    monkeypatch.setattr(ifa_facade, "tune_ifa", lambda **kw: {"ok": False, "error": "no"})
    assert synth(0.60, 5.0)["ok"] is False
    assert sorted(p.name for p in tmp_path.iterdir()) == before

"""Issue SR-2199 — ``openems_synthesize_ifa`` wrote the board and the raw sim
dirs and nothing else: every ``result_*.json`` in the eval was transcribed
from the MCP response by the agent, and each solve left 100–200 MB of nf2ff
on disk with no knob to keep only the best (3.2 GB for 56 solves).

Now: ``history[*].sim_path`` names each solve's directory; ``keep_sim_dirs``
(``best`` | ``all`` | ``none``, default ``best``) is applied by the MCP tool
and reported in ``sim_dirs``; with ``out_pcb`` the whole result is written
beside the board as ``<stem>.ifa_result.json`` keyed by the board's SHA-256.
No solver: ``tune_ifa`` is replaced by a recorder.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import kicad_mcp.openems.ifa as ifa_facade
import kicad_mcp.openems.server as srv
from kicad_mcp.openems.ifa_geometry import (
    IFA_RESULT_SCHEMA,
    SIM_DIR_POLICIES,
    ifa_result_path_for,
    prune_sim_dirs,
)
from kicad_mcp.openems.ifa_tune import tune_ifa
from tests.test_openems_ifa import _dims, _fake_antenna, _layout


def _solve_dir(root: Path, name: str, mb: int) -> str:
    d = root / name
    d.mkdir()
    (d / "nf2ff.h5").write_bytes(b"\x00" * (mb * 1024))     # KB stands in for MB
    (d / "openEMS.log").write_text("ok\n")
    return str(d)


@pytest.fixture
def tune(tmp_path, monkeypatch):
    """A recorded ``tune_ifa`` whose result carries three solve dirs on disk,
    the second being ``best``'s."""
    dirs = [_solve_dir(tmp_path, f"sim_i{i}", mb) for i, mb in enumerate((150, 180, 120))]
    d = _dims()
    best = {"dims": d, "layout": _layout(d),
            "setup": {"eps_r": 4.4, "h_mm": 0.8, "f0_hz": 2.45e9},
            "resonance": {"f_res_hz": 2.45e9, "detuning_pct": 0.0,
                          "s11_at_f0_db": -22.0},
            "sim_path": dirs[1]}
    calls: list[dict] = []

    def fake_tune(**kw):
        calls.append(kw)
        return {"ok": True, "converged": True, "best": best, "dims": d,
                "history": [{"iter": i, "sim_path": p} for i, p in enumerate(dirs)]}

    monkeypatch.setattr(ifa_facade, "tune_ifa", fake_tune)
    monkeypatch.setattr(srv.OpenEMSBackend, "available",
                        lambda self: {"available": True})
    return {"dirs": dirs, "calls": calls, "best": best}


def test_the_result_is_written_beside_the_board(tmp_path, tune):
    out = tmp_path / "ifa.kicad_pcb"
    r = srv.openems_synthesize_ifa(f0_hz=2.45e9, out_pcb=str(out))
    assert r["ok"] and r["board"]["path"] == str(out)
    side = ifa_result_path_for(out)
    assert side == tmp_path / "ifa.ifa_result.json"
    assert r["result_file"] == str(side) and side.exists()
    doc = json.loads(side.read_text())
    assert doc["schema"] == IFA_RESULT_SCHEMA
    assert doc["pcb"] == str(out)
    assert doc["pcb_sha256"] == hashlib.sha256(out.read_bytes()).hexdigest()
    assert doc["result"]["best"]["resonance"]["s11_at_f0_db"] == -22.0
    assert doc["result"]["board"]["path"] == str(out)
    # The sidecar records the retention that was applied, not the state
    # before it.
    assert doc["result"]["sim_dirs"]["policy"] == "best"
    assert doc["result"]["sim_dirs"]["removed"] == [tune["dirs"][0], tune["dirs"][2]]


def test_best_is_the_default_and_keeps_only_the_best_solve(tmp_path, tune):
    r = srv.openems_synthesize_ifa(f0_hz=2.45e9)
    assert "result_file" not in r                        # no out_pcb, no sidecar
    sd = r["sim_dirs"]
    assert sd["policy"] == "best" and sd["best"] == tune["dirs"][1]
    assert sd["kept"] == [tune["dirs"][1]]
    # SR-2442: the compact default counts the removed directories (they are
    # gone); the full view lists them.
    assert sd["n_removed"] == 2 and "removed" not in sd
    assert sd["freed_bytes"] == (150 + 120) * 1024 + 2 * len("ok\n")
    full = srv.openems_synthesize_ifa(f0_hz=2.45e9, detail="full")
    assert full["sim_dirs"]["removed"] == []             # already pruned above
    assert Path(tune["dirs"][1]).is_dir()
    assert not Path(tune["dirs"][0]).exists() and not Path(tune["dirs"][2]).exists()


def test_all_keeps_everything_and_none_removes_everything(tune):
    # SR-2442: the removed list is the full record's; the compact view counts.
    r = srv.openems_synthesize_ifa(f0_hz=2.45e9, keep_sim_dirs="all", detail="full")
    assert r["sim_dirs"]["removed"] == [] and r["sim_dirs"]["kept"] == tune["dirs"]
    assert all(Path(p).is_dir() for p in tune["dirs"])
    r = srv.openems_synthesize_ifa(f0_hz=2.45e9, keep_sim_dirs="none", detail="full")
    assert r["sim_dirs"]["kept"] == [] and r["sim_dirs"]["removed"] == tune["dirs"]
    assert not any(Path(p).exists() for p in tune["dirs"])


def test_an_unknown_policy_is_refused_before_any_solve(tune):
    r = srv.openems_synthesize_ifa(f0_hz=2.45e9, keep_sim_dirs="some")
    assert r["ok"] is False and "keep_sim_dirs" in r["error"]
    assert tune["calls"] == []
    assert SIM_DIR_POLICIES == ("best", "all", "none")
    with pytest.raises(ValueError):
        prune_sim_dirs({"history": []}, "some")


def test_directories_the_workdir_owner_already_removed_are_not_counted(tmp_path):
    """Without ``sim_dir`` the solver removes each directory as it goes;
    pruning then finds nothing and says so rather than inventing bytes."""
    gone = str(tmp_path / "never_there")
    r = prune_sim_dirs({"history": [{"sim_path": gone}], "best": {"sim_path": gone}})
    assert r == {"policy": "best", "best": gone, "kept": [], "removed": [],
                 "freed_bytes": 0}


def test_history_rows_carry_each_solve_s_directory(monkeypatch):
    _fake_antenna(monkeypatch, r_ref_ohm=120.0, c_mm_hz=5.85e10, tap_pull=6.0)
    t = tune_ifa(f0_hz=868e6, max_iter=4, tol_pct=1.0, height_mm=5.0)
    assert t["ok"]
    assert all("sim_path" in h for h in t["history"])

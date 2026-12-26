"""#717: the antenna gate graded the laminate the board file declares and said nothing
of the fab's, or of its tolerances. No solver: the sweeps are made up."""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from silkrein.core.analysis.board_stackup import resolve_board_stackup
from silkrein.core.analysis.tline import SolderMask
from silkrein.core.authoring.board_spec_fabs import get_fab_profile
from silkrein.core.authoring.fab_stackup_catalog import (
    CATALOG_PATH,
    CatalogError,
    check_catalog,
    get_stackup,
)
from silkrein.em.openems import antenna_gate as ag
from silkrein.em.openems import gate_corners, gate_stackup
from silkrein.em.openems import run as run_mod
from silkrein.em.openems.export import export_to_csxcad
from silkrein.em.openems.gate_stackup import fab_laminate, offered, with_stackup
from silkrein.em.openems.ifa_geometry import emit_ifa_board

from tests._csx_recorder import install
from tests.test_antenna_gate import BLE, F0, _parallel, _series, _sweep_result
from tests.test_fdtd_solder_mask_3305 import _ifa_result
from tests.util.rebind import rebind_everywhere

JLC = {"fab_profile": "jlcpcb_2layer"}
LOSS = {"copper_conductivity_s_per_m": 5.8e7, "loss_tangent": 0.02}


@pytest.fixture
def board(tmp_path) -> Path:
    """An emitted inverted-F on 0.8 mm of εr 4.4, 0.87 mm with its copper: PR 654's."""
    pcb = Path(emit_ifa_board(_ifa_result(SolderMask(0.01524, 3.8, 0.03048)),
                              tmp_path / "ifa.kicad_pcb")["path"])
    text = pcb.read_text()
    assert "(thickness 0.8)" in text and "(epsilon_r 4.4)" in text and "0.87" in text
    if "loss_tangent" not in text:
        pcb.write_text(text.replace("(epsilon_r 4.4)", "(epsilon_r 4.4) (loss_tangent 0.02)"))
    (tmp_path / "ifa.kicad_pro").write_text("{}")
    return pcb


@pytest.fixture
def solve(monkeypatch):
    """``simulate_ports`` replaced: a good sweep, or ``state["by_core"][mm]``'s."""
    state = {"by_core": {}, "seen": []}

    def simulate(pcb, _ports, **kw):
        core = _core(pcb)
        state["seen"].append((Path(pcb), core, kw["sim_dir"]))
        got = state["by_core"].get(core[0])
        if isinstance(got, dict):
            return got
        out = _sweep_result(got or _series(F0, 45.0, q=0.2), F0)
        out["loss_model"] = dict(LOSS)
        return out

    rebind_everywhere(monkeypatch, run_mod, "simulate_ports", simulate)
    return state


def _core(pcb) -> tuple[float, float, float]:
    (d,) = [ly for ly in resolve_board_stackup(pcb).layers if ly.kind == "dielectric"]
    return d.thickness_mm, d.eps_r, d.loss_tangent


def _gate(pcb, **kw):
    return ag.antenna_gate(pcb, **{"antenna_ref": "AE1", "f0_hz": F0, "band_hz": BLE,
                                   "port": {"at": [6.0, 15.0], "width_mm": 1.5, "axis": "x"},
                                   **kw})


# --- which laminate -----------------------------------------------------------------

def test_the_default_is_the_board_files_laminate_and_says_so(board, solve):
    r = _gate(board)
    assert r["passed"] is True, r["reasons"]
    assert solve["seen"][0][0] == board and r["corners"] is None
    assert r["stackup"]["source"] == "board"
    (core,) = [ly for ly in r["stackup"]["layers"] if "epsilon_r" in ly]
    assert (core["thickness_mm"], core["epsilon_r"]) == (0.8, 4.4)
    assert gate_corners.NO_CORNERS in r["caveats"]
    assert not board.with_name("ifa.antenna_stackups").exists()


def test_a_fab_profile_grades_the_laminate_the_fab_builds(board, solve):
    before = board.read_bytes()
    r = _gate(board, stackup="jlcpcb")
    (solved, core, _dir), = solve["seen"]
    assert core == (0.73, 4.5, 0.02)          # what PR 654 found the order would be
    assert solved != board and board.read_bytes() == before
    s = r["stackup"]
    assert (s["source"], s["fab_profile"]) == ("fab_profile", "jlcpcb_2layer")
    assert (s["finished_thickness_mm"], s["thickness_tolerance_mm"]) == (0.8, 0.1)
    assert s["solved_board"] == str(solved)
    assert urlsplit(s["source_url"]).hostname == "jlcpcb.com"
    assert [(d["field"], d["board"], d["catalog"]) for d in s["differs_from_board_file"]] == [
        ("thickness_mm", 0.8, 0.73), ("epsilon_r", 4.4, 4.5)]
    assert any("not on the laminate the board file declares" in w for w in r["warnings"])
    # the derived core height and the unpublished loss are named as such
    assert {a["field"] for a in s["not_published"]} == {"thickness_mm", "loss_tangent"}
    # the verdict is recorded for the board, not for the copy
    assert r["pcb_sha256"] == ag.pcb_sha256(board)
    assert ag.verdict_path_for(board).exists() and not ag.verdict_path_for(solved).exists()


def test_the_static_rules_see_the_fabs_laminate(board):
    """The antenna was drawn for 0.8 mm of laminate; a 1.6 mm build is another antenna."""
    fits = _gate(board, rules_only=True, stackup=JLC)
    assert fits["rules"]["antenna_reference_substrate"]["status"] == "pass"
    other = _gate(board, rules_only=True, stackup={**JLC, "finished_thickness_mm": 1.6})
    assert other["stackup"]["entry"] == "JLC-2L-1.6"
    assert other["rules"]["antenna_reference_substrate"]["status"] == "fail"


def test_the_exporter_reads_the_fabs_laminate(board, monkeypatch):
    install(monkeypatch)
    path, _ = gate_stackup.solved_board(board, fab_laminate(board, JLC))
    old, new = (export_to_csxcad(p, draw_pads=True) for p in (board, path))
    assert old.dielectrics[0] == pytest.approx((4.4, 0.035, 0.835))
    assert new.dielectrics[0] == pytest.approx((4.5, 0.035, 0.765))
    assert new.summary["solder_mask"]["modelled"] is True          # the board's mask stays
    assert new.summary["pads_drawn"] == old.summary["pads_drawn"]
    assert new.metal_edges_x == old.metal_edges_x


@pytest.mark.parametrize("ask, says", [
    ("jlcpcb_4layer", "no published 2-layer stackup"),
    ("flex_2layer", "no published 2-layer stackup"),
    ("oshpark_2layer", "pass finished_thickness_mm"),
    ({**JLC, "finished_thickness_mm": 0.87}, "no build 0.87 mm"),
    ({**JLC, "entry": "JLC04161H-7628"}, "no stackup 'JLC04161H-7628'"),
    ({**JLC, "epsilon_r_tolerance": -0.1}, "epsilon_r_tolerance"),
    ({**JLC, "thickness": 0.8}, "stackup must be"),
    ({"entry": "JLC-2L-1.6"}, "stackup must be"),
    ("nofab", "not known"),
])
def test_what_the_fab_does_not_publish_is_refused(board, solve, ask, says):
    with pytest.raises(ValueError, match=says):
        _gate(board, stackup=ask)
    assert solve["seen"] == []


@pytest.mark.parametrize("mm, says", [(0.9, "between two of"), (1.4, "not one of"),
                                      (3.0, "not one of")])
def test_a_thickness_between_two_builds_is_the_callers_to_settle(board, mm, says):
    board.write_text(board.read_text().replace("(general (thickness 0.87))",
                                               f"(general (thickness {mm}))"))
    with pytest.raises(ValueError, match=says):
        fab_laminate(board, JLC)
    assert fab_laminate(board, {**JLC, "finished_thickness_mm": 1.0}).layers()[1] \
        .thickness_mm == 0.93


def test_the_tolerance_follows_the_finished_thickness():
    """The page: 10 % from 1.0 mm, 0.1 mm under it."""
    tol = {e.finished_thickness_mm: e.thickness_tolerance_mm
           for e in offered(get_fab_profile("jlcpcb_2layer"), 2)}
    assert tol == {0.4: 0.1, 0.6: 0.1, 0.8: 0.1, 1.0: 0.1, 1.2: 0.12, 1.6: 0.16, 2.0: 0.2}
    four = offered(get_fab_profile("jlcpcb_4layer"), 4)
    assert [e.name for e in four] == list(
        get_fab_profile("jlcpcb_4layer").offered_stackups[4])      # nothing derived there


def test_a_published_loss_tangent_wins_over_the_boards_and_an_assumed_one_does_not():
    six = gate_stackup.FabLaminate("oshpark_6layer", get_stackup("OSHPark-6L-FR408HR"), 0.1,
                                   board_loss_tangent=0.03)
    pre = [ly for ly in six.layers() if ly.kind == "dielectric"]
    assert pre[0].loss_tangent < 0.02
    two = gate_stackup.FabLaminate("jlcpcb_2layer", get_stackup("JLC-2L-1.6"), 0.16,
                                   board_loss_tangent=0.03)
    assert two.layers()[1].loss_tangent == 0.03


# --- writing it into the board --------------------------------------------------------

LAYERS = gate_stackup.FabLaminate("jlcpcb_2layer", get_stackup("JLC-2L-1.6"), 0.16).layers()


LAYER_TABLE = '(general (thickness 1)) (layers (0 "F.Cu" signal) (2 "B.Cu" signal)) '
STACKED = (LAYER_TABLE + """(setup (stackup (layer "F.SilkS" (type "a ) b"))
 (layer "F.Mask" (thickness 0.02) (epsilon_r 3.3))
 (layer "F.Cu" (type "copper") (thickness 0.07))
 (layer "dielectric 1" (type "core") (thickness 0.4) (epsilon_r 4))
 (layer "dielectric 2" (type "core") (thickness 0.4) (epsilon_r 4))
 (layer "B.Cu" (type "copper") (thickness 0.07))
 (copper_finish "None")) (pad_to_mask_clearance 0))""")


@pytest.mark.parametrize("head", [
    LAYER_TABLE, LAYER_TABLE + "(setup (pad_to_mask_clearance 0))", STACKED])
def test_only_the_laminate_changes(tmp_path, head):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(with_stackup(f'(kicad_pcb (version 20241229) {head} (net 0 ""))\n', LAYERS))
    text, st = pcb.read_text(), resolve_board_stackup(pcb)
    assert st.source == "board" and st.board_thickness_mm == 1.6
    assert [(ly.name, ly.thickness_mm) for ly in st.layers] == [
        ("F.Cu", 0.035), ("dielectric 1", 1.53), ("B.Cu", 0.035)]
    assert text.count("(stackup") == 1 and '(net 0 "")' in text
    if "F.Mask" in head:
        assert '(type "a ) b")' in text and "(copper_finish" in text
        assert st.layers[0].mask is not None and st.layers[0].mask.eps_r == 3.3
    assert ("pad_to_mask_clearance" in text) == ("pad_to_mask_clearance" in head)


# --- the corners -----------------------------------------------------------------------

def test_the_corners_are_the_published_ends(board, solve):
    r = _gate(board, rules_only=True, stackup=JLC, corners=True)
    c = r["corners"]
    assert solve["seen"] == [] and r["passed"] is None
    assert (c["status"], c["passed"]) == ("not_run", None) and "rules_only" in c["not_run_because"]
    assert [(k["name"], _core(k["board"])) for k in c["cases"]] == [
        ("thin", (0.63, 4.5, 0.02)), ("thick", (0.83, 4.5, 0.02))]
    assert {k["status"] for k in c["cases"]} == {"not_run"}
    assert c["epsilon_r_tolerance"] is None and "publishes no" in c["epsilon_r_tolerance_basis"]
    assert all(Path(k["board"]).with_suffix(".kicad_pro").exists() for k in c["cases"])
    assert any("no verdict at the tolerance corner thin, thick" in w for w in r["warnings"])


def test_a_stated_permittivity_tolerance_makes_four(board):
    lam = fab_laminate(board, {**JLC, "epsilon_r_tolerance": 0.2})
    assert {n: (ly[1].thickness_mm, ly[1].epsilon_r) for n, ly in lam.corners()} == {
        "thin_low_er": (0.63, 4.3), "thin_high_er": (0.63, 4.7),
        "thick_low_er": (0.83, 4.3), "thick_high_er": (0.83, 4.7)}


def test_a_tolerance_per_ply_is_used_as_published():
    """OSH Park states one for each layer; the board's own is their sum with the mask's."""
    entry = get_stackup("OSHPark-2L")
    lam = gate_stackup.FabLaminate("oshpark_2layer", entry, entry.thickness_tolerance_mm)
    thin, thick = (ly[1].thickness_mm for _n, ly in lam.corners())
    assert (thin, thick) == (pytest.approx(1.524 - 0.1524), pytest.approx(1.524 + 0.1524))
    four = get_stackup("JLC04161H-3313")
    thin = dict(gate_stackup.FabLaminate("x", four, 0.16).corners())["thin"]
    lost = sum(a.thickness_mm - b.thickness_mm
               for a, b in zip(four.to_layers(), thin, strict=True))
    assert lost == pytest.approx(0.16, abs=2e-4)
    assert [a.thickness_mm for a in thin if a.kind == "copper"] == [
        a.thickness_mm for a in four.to_layers() if a.kind == "copper"]


def test_every_corner_is_solved_and_graded(board, solve, tmp_path):
    r = _gate(board, stackup=JLC, corners=True, sim_dir=str(tmp_path / "sim"))
    assert [core[0] for _p, core, _d in solve["seen"]] == [0.73, 0.63, 0.83]
    assert [Path(d).name for _p, _c, d in solve["seen"]] == ["sim", "corner_thin", "corner_thick"]
    c = r["corners"]
    assert (r["passed"], c["passed"], c["status"]) == (True, True, "solved")
    assert all(k["s11"]["in_band_max_db"] < -6 for k in c["cases"])
    assert gate_corners.NO_CORNERS not in r["caveats"]
    assert not any("tolerance corner" in w for w in r["warnings"])


def _fab(board, **kw):
    out = ag.check_antenna_verdicts(board, [{"ref": "AE1", "f0_hz": F0, "band_hz": BLE, **kw}])
    return out, out["antennas"][0]


def test_a_failing_corner_is_said_and_the_fab_package_repeats_it(board, solve):
    solve["by_core"][0.63] = _parallel(2.787e9, 99.0)
    r = _gate(board, stackup=JLC, corners=True)
    assert (r["passed"], r["refused_on"], r["reasons"]) == (True, None, [])   # the nominal's
    assert r["corners"]["passed"] is False and r["corners"]["status"] == "solved"
    assert [(k["passed"], k["refused_on"]) for k in r["corners"]["cases"]] == [
        (False, "antenna"), (True, None)]
    (said,) = (w for w in r["warnings"] if "FAILED" in w)
    assert said.startswith("tolerance corner thin FAILED, 3.46 dB over the |S11| limit: ")
    assert "-2.54 dB" in said and "-6.0 dB bar" in said          # its figure and the limit
    assert "the nominal laminate's, which reads -25.55 dB" in said
    assert r["s11"]["in_band_max_db"] == -25.55                  # the nominal's stays
    assert [k["over_limit_db"] for k in r["corners"]["cases"]] == [3.46, None]
    out, row = _fab(board)
    assert row["status"] == "passed" and out["ok"] is True and out["errors"] == []
    assert said in row["warnings"]
    assert any("not on the laminate the board file declares" in w for w in out["warnings"])


def test_a_corner_that_was_not_graded_is_not_a_pass(board, solve):
    solve["by_core"][0.63] = {"ok": False, "error": "cells"}
    r = _gate(board, stackup=JLC, corners=True)
    assert (r["corners"]["status"], r["corners"]["passed"]) == ("partial", None)
    assert r["corners"]["cases"][0]["error"] == "cells"
    solve["by_core"][0.63] = _sweep_result(_series(F0, 45.0, q=0.2), F0, healthy=False,
                                           health_verdict="under_integrated")
    r = _gate(board, stackup=JLC, corners=True)
    assert r["corners"]["passed"] is None
    assert r["corners"]["cases"][0]["refused_on"] == "rig"
    assert any("no verdict at the tolerance corner thin" in w for w in r["warnings"])


def test_the_nominal_verdict_is_recorded_before_the_corners(board, solve, monkeypatch):
    """They take hours: a run stopped in one must not lose the verdict it had."""
    def stopped(*_a, **_k):
        raise KeyboardInterrupt

    monkeypatch.setattr(gate_corners, "solve", stopped)
    with pytest.raises(KeyboardInterrupt):
        _gate(board, stackup=JLC, corners=True)
    row = _fab(board)[1]
    assert row["status"] == "passed"
    assert any("no verdict at the tolerance corner thin, thick" in w for w in row["warnings"])


def test_corners_are_not_solved_behind_a_refusal(board, solve):
    solve["by_core"][0.73] = _parallel(2.787e9, 99.0)
    r = _gate(board, stackup=JLC, corners=True)
    assert r["passed"] is False and len(solve["seen"]) == 1
    assert r["corners"]["status"] == "not_run"
    assert "did not pass" in r["corners"]["not_run_because"]


def test_corners_need_a_fabs_tolerances(board, solve):
    with pytest.raises(ValueError, match="corners need a fab's tolerances"):
        _gate(board, corners=True)
    assert solve["seen"] == []


# --- the recorded verdict ---------------------------------------------------------------

def test_a_verdict_on_the_fabs_loss_is_not_stale(board, solve):
    """The board declares none, so the solve used the catalog's 0.02."""
    board.write_text(board.read_text().replace(" (loss_tangent 0.02)", ""))
    assert _gate(board, stackup=JLC)["stackup"]["loss_tangent"] == 0.02
    assert _fab(board)[1]["status"] == "passed"
    # one graded lossless although the laminate has a loss still is
    path = ag.verdict_path_for(board)
    doc = json.loads(path.read_text())
    doc["antennas"]["AE1"]["loss_model"]["loss_tangent"] = None
    path.write_text(json.dumps(doc))
    assert _fab(board)[1]["status"] == "stale"


def test_the_tool_passes_both_and_returns_a_refusal(board, solve):
    from silkrein.em.openems.server import openems_antenna_gate
    args = {"antenna_ref": "AE1", "f0_hz": F0, "band_hz": BLE, "rules_only": True}
    r = openems_antenna_gate(str(board), stackup="jlcpcb", corners=True, **args)
    assert r["stackup"]["fab_profile"] == "jlcpcb_2layer" and len(r["corners"]["cases"]) == 2
    json.dumps(r)
    bad = openems_antenna_gate(str(board), corners=True, **args)
    assert bad["ok"] is False and "stackup=" in bad["error"]


def test_a_catalog_tolerance_must_be_a_number():
    doc = json.loads(CATALOG_PATH.read_text())
    ply = doc["stackups"][0]["rows"][1]["plies"][0]
    ply["epsilon_r_tolerance"] = 0.2
    check_catalog(doc)
    ply["epsilon_r_tolerance"] = "5 %"
    with pytest.raises(CatalogError, match="epsilon_r_tolerance"):
        check_catalog(doc)

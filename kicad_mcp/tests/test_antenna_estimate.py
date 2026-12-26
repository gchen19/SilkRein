"""The estimate before the full antenna solve: geometry, closed form, decision, worker.

Everything here is hermetic. The field engines are stood in for by a fake worker
python that answers with a known circuit, so what is graded is this module's
reading of a sweep and its handling of an engine that is missing, hangs or dies.
One test at the bottom runs EMerge, where ``SILKREIN_EMERGE_PYTHON`` names one.
"""
from __future__ import annotations

import ast
import importlib.util
import json
import math
import re
import stat
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from silkrein.core import inflight
from silkrein.em.openems import antenna_estimate as est
from silkrein.em.openems.antenna_gate import verdict_path_for

C_MM = 299_792_458e3
F0 = 2.45e9
BAND = [2.4e9, 2.4835e9]
_REPO = Path(__file__).resolve().parents[2]
_FIXTURES = Path(__file__).resolve().parent / "fixtures"
_IFA = _FIXTURES / "openems_2442" / "ble_ifa.kicad_pcb"
_DOC = _REPO / "design" / "antenna_estimate_bench_2026-12-22.md"


def _poly(layer: str, x0: float, y0: float, x1: float, y1: float) -> str:
    return (f'(gr_poly (pts (xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1})) '
            f'(stroke (width 0) (type solid)) (fill yes) (layer "{layer}"))')


def _board(tmp_path: Path, copper: list, w: float = 70.0, h: float = 20.0,
           eps: float = 1.0) -> Path:
    edge = [(0, 0, w, 0), (w, 0, w, h), (w, h, 0, h), (0, h, 0, 0)]
    lines = "\n".join(
        f'(gr_line (start {a} {b}) (end {c} {d}) (stroke (width 0.1) (type solid)) '
        '(layer "Edge.Cuts"))' for a, b, c, d in edge)
    path = tmp_path / "b.kicad_pcb"
    path.write_text(f"""(kicad_pcb (version 20241229) (generator "t") (general (thickness 0.87))
(paper "A4") (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
(setup (stackup (layer "F.Cu" (type "copper") (thickness 0.035))
(layer "dielectric 1" (type "core") (thickness 0.8) (epsilon_r {eps}) (loss_tangent 0.0))
(layer "B.Cu" (type "copper") (thickness 0.035)))) (net 0 "")
{chr(10).join(copper)}
{lines}
)
""")
    return path


DIPOLE = [_poly("F.Cu", 5, 9.5, 34.5, 10.5), _poly("F.Cu", 35.5, 9.5, 65, 10.5)]
GAP_PORT = {"at": [35.0, 10.0], "gap_mm": 1.0, "width_mm": 1.0, "direction": "x"}
#: A 3 mm line over 40 x 20 mm of ground, running 26 mm past its edge.
MONOPOLE = [_poly("B.Cu", 0, 0, 40, 20), _poly("F.Cu", 10, 8, 66, 11)]
FEED = {"at": [12.0, 9.5], "width_mm": 3.0, "axis": "y"}


# --- geometry ------------------------------------------------------------------


def test_a_keyholed_fill_becomes_an_outline_with_its_holes():
    # a 10 x 10 island with a 2 x 2 and a 1 x 1 hole, each reached along a slit
    ring = [(0, 0), (10, 0), (10, 10), (0, 10), (0, 6), (2, 6), (2, 8), (4, 8), (4, 6), (4, 4.5),
            (4, 6), (2, 6), (0, 6)]
    simple = [(0, 0), (10, 0), (10, 10), (0, 10), (0, 5), (3, 5), (3, 7), (5, 7), (5, 5), (3, 5),
              (0, 5)]
    (poly,) = est.split_keyholes(simple)
    assert abs(est._area(poly["outer"])) == pytest.approx(100.0)
    assert [abs(est._area(h)) for h in poly["holes"]] == [pytest.approx(4.0)]
    (spur,) = est.split_keyholes(ring)               # a slit to nowhere adds no copper
    assert [abs(est._area(h)) for h in spur["holes"]] == [pytest.approx(4.0)]


def test_the_model_holds_the_boards_copper_and_nothing_else():
    port = {"at": [5.7838, 10.0], "width_mm": 2.949273, "axis": "x"}
    m = est.board_model(_IFA, port, f0_hz=F0)
    by_name = {ly["name"]: ly for ly in m["layers"]}
    assert by_name["F.Cu"]["z_mm"] - by_name["B.Cu"]["z_mm"] == pytest.approx(1.6)
    (ground,) = by_name["B.Cu"]["base"]
    assert abs(est._area(ground["outer"])) == pytest.approx(35.0 * 20.0)
    (via,) = m["vias"]                                # the short, sheet to sheet
    assert via["z_mm"] == [by_name["B.Cu"]["z_mm"], by_name["F.Cu"]["z_mm"]]
    (slab,) = m["dielectrics"]
    assert (slab["eps_r"], slab["tan_delta"], slab["z_mm"]) == (4.4, 0.02, via["z_mm"])
    assert m["port"]["v_mm"][2] == pytest.approx(1.6)
    assert m["port"]["origin_mm"][:2] == pytest.approx([5.7838 - 2.949273 / 2, 10.0])


def test_bodies_reach_the_model_through_the_boards_own_spec():
    port = {"at": [5.7838, 10.0], "width_mm": 2.949273, "axis": "x"}
    m = est.board_model(_IFA, port, f0_hz=F0, bodies=[
        {"shape": "housing", "material": {"eps_r": 3.0, "tan_delta": 0.01}, "wall_mm": 2.0},
        {"shape": "cylinder", "material": "metal", "center_mm": [10, 5], "diameter_mm": 8,
         "z_ref": "bottom", "z_mm": [-5, -1]}])
    walls, (can,) = m["bodies"][:6], m["bodies"][6:]
    assert {(b["eps_r"], round(b["tan_delta"], 4)) for b in walls} == {(3.0, 0.01)}
    assert can["metal"] and can["diameter_mm"] == 8 and can["z_mm"] == [-5.0, -1.0]
    with pytest.raises(ValueError, match="materiel"):
        est.board_model(_IFA, port, f0_hz=F0, bodies=[{"shape": "box", "materiel": "abs"}])


# --- the closed form -----------------------------------------------------------


def test_a_dipole_is_a_half_wave_and_a_monopole_a_quarter_wave(tmp_path):
    r = est.antenna_estimate(_board(tmp_path, DIPOLE), F0, port=GAP_PORT, engine="closed_form")
    assert r["resonance_kind"] == "half wave"
    assert r["f_dip_hz"] == pytest.approx(C_MM / 2 / 60.0, rel=0.01)
    pcb = _board(tmp_path, MONOPOLE)
    r = est.antenna_estimate(pcb, F0, port=FEED, engine="closed_form")
    assert r["resonance_kind"] == "quarter wave"
    assert r["f_dip_hz"] == pytest.approx(C_MM / 4 / 26.0, rel=0.02)
    assert r["decision"] == est.TOO_CLOSE and r["s11_at_f0_db"] is None


def test_laminate_lowers_the_closed_form_by_its_effective_permittivity(tmp_path):
    f = [est.antenna_estimate(_board(tmp_path, DIPOLE, eps=e), F0, port=GAP_PORT,
                              engine="closed_form")["f_dip_hz"] for e in (1.0, 4.4)]
    assert f[0] / f[1] == pytest.approx(math.sqrt(math.sqrt((4.4 + 1) / 2)), rel=1e-6)


def test_a_flex_film_is_a_class_of_its_own(tmp_path):
    pcb = _board(tmp_path, DIPOLE, eps=3.3)
    pcb.write_text(pcb.read_text().replace("(thickness 0.8)", "(thickness 0.05)"))
    r = est.antenna_estimate(pcb, F0, port=GAP_PORT, engine="closed_form")
    assert (r["structure_class"], r["expected_error"]["n"]) == ("gap_fed+film", 0)


def test_a_fold_counts_at_its_full_length(tmp_path):
    fold = [_poly("B.Cu", 0, 0, 40, 20), _poly("F.Cu", 10, 8, 55, 11),
            _poly("F.Cu", 52, 11, 55, 19)]
    r = est.antenna_estimate(_board(tmp_path, fold), 3e9, port=FEED, engine="closed_form")
    # 12 mm to the inside corner, 8 up, and across the 3 mm width to the far corner
    assert r["copper_length_mm"] == pytest.approx(12 + 8 + 3 * (math.sqrt(2) - 1), abs=0.3)


# --- refusals ------------------------------------------------------------------


@pytest.mark.parametrize(("change", "words"), [
    ({"f0_hz": 2.45}, "f0_hz must be in Hz"),
    ({"f0_hz": None}, "f0_hz must be a finite number"),
    ({"band_hz": []}, "band_hz must be"),
    ({"band_hz": 2.45e9}, "band_hz must be"),
    ({"band_hz": [2.4e9, None]}, "band_hz must be a finite number"),
    ({"s11_max_db": float("-inf")}, "s11_max_db must be a finite number"),
    ({"engine": []}, "engine must be"),
    ({"antenna_ref": None}, "antenna_ref must be"),
    ({"pcb_path": None}, "no board"),
    ({"pcb_path": str(_DOC)}, "must name a .kicad_pcb"),
    ({"port": [12.0, 9.5]}, "port must be a dict"),
    ({"port": {**FEED, "at": [12.0]}}, "at must be [x, y]"),
    ({"port": {**FEED, "width_mm": float("nan")}}, "width_mm must be a finite number"),
    ({"port": {**FEED, "z0": 0}}, "z0 must be > 0"),
    ({"port": {**FEED, "axis": "z"}}, "axis must be 'x' or 'y'"),
    ({"port": {**FEED, "width_mm": 30.0}}, "wider than the copper"),
    ({"port": {**FEED, "signal_layer": "B.Cu", "ref_layer": "F.Cu"}}, "look swapped"),
    ({"band_hz": [2.4835e9, 2.4e9]}, "band_hz must be"),
    ({"band_hz": [1.0e9, 2.4e9]}, "band_hz must be"),
    ({"s11_max_db": 10.0}, "must be negative"),
    ({"engine": "hfss"}, "engine must be"),
    ({"timeout_s": 0}, "timeout_s"),
    ({"pcb_path": "nowhere.kicad_pcb"}, "no board"),
    ({"port": {**FEED, "widht": 1}}, "unknown ['widht']"),
    ({"port": {"at": [12.0, 9.5]}}, "missing ['width_mm']"),
    ({"port": {**FEED, "at": [12.0, 2.0]}}, "no copper on F.Cu"),
    ({"port": {**FEED, "at": [60.0, 9.5]}}, "no copper on B.Cu"),
    ({"port": {**GAP_PORT, "at": [20.0, 15.0]}}, "one side of the gap"),
    ({"port": {**FEED, "signal_layer": "In1.Cu"}}, "not a copper layer"),
    ({"bodies": [{"shape": "housing", "material": "abs"}]}, "cannot see bodies"),
])
def test_bad_input_is_refused_by_name(tmp_path, change, words):
    kw = {"pcb_path": _board(tmp_path, MONOPOLE), "f0_hz": F0, "port": FEED,
          "engine": "closed_form", **change}
    r = est.antenna_estimate(**kw)
    assert r["ok"] is False and words in r["error"]


def test_a_board_without_a_port_says_what_to_pass(tmp_path):
    r = est.antenna_estimate(_board(tmp_path, MONOPOLE), F0, engine="closed_form")
    assert not r["ok"] and "carries no port for 'AE1'" in r["error"] and "gap_mm" in r["error"]


def test_a_chip_antennas_pads_are_not_a_radiator(tmp_path):
    pads = [_poly("B.Cu", 0, 0, 40, 20), _poly("F.Cu", 10, 8, 42, 11)]    # 2 mm past the ground
    r = est.antenna_estimate(_board(tmp_path, pads), F0, port=FEED, engine="closed_form")
    assert not r["ok"] and "openems_chip_antenna_check" in r["error"]


def test_a_catalog_chip_is_refused_by_name_however_long_its_line(tmp_path):
    chip = """(footprint "Antenna:x" (layer "F.Cu") (at 66 9.5)
(property "Reference" "AE1" (at 0 0) (layer "F.Fab"))
(property "Value" "W3006" (at 0 0) (layer "F.Fab")))"""
    r = est.antenna_estimate(_board(tmp_path, [*MONOPOLE, chip]), F0, port=FEED)
    assert not r["ok"] and "W3006" in r["error"] and "openems_chip_antenna_check" in r["error"]
    r = est.antenna_estimate(_board(tmp_path, [*MONOPOLE, chip]), F0, "AE2", port=FEED,
                             engine="closed_form")                    # another antenna's
    assert r["ok"]


def test_match_parts_of_another_antenna_are_not_dropped_in_silence():
    pcb = _FIXTURES / "openems_2624" / "wifi5_matched.kicad_pcb"
    port = {"at": [3.4102, 15.0], "width_mm": 1.82689, "axis": "x"}
    r = est.antenna_estimate(pcb, 5.5e9, port=port, engine="closed_form")
    assert r["match"] == "board" and not any("match parts" in w for w in r["warnings"])
    r = est.antenna_estimate(pcb, 5.5e9, "E1", port=port, engine="closed_form")
    assert r["match"] == "none" and any("['AE1']" in w for w in r["warnings"])


def test_a_loop_has_no_closed_form(tmp_path):
    loop = [*DIPOLE, _poly("F.Cu", 5, 5, 6, 10), _poly("F.Cu", 64, 5, 65, 10),
            _poly("F.Cu", 5, 5, 65, 6)]
    r = est.antenna_estimate(_board(tmp_path, loop), F0, port=GAP_PORT, engine="closed_form")
    assert not r["ok"] and "one piece of copper" in r["error"]


def test_a_class_is_no_wider_than_the_boards_behind_it():
    trace, gap = {"axis": "x"}, {"gap_mm": 1.0}
    assert [est.structure_class(f, trace) for f in (433e6, 915e6, 2.4e9, 24e9)] == [
        "trace_below_600mhz", "trace_sub_ghz", "trace", "trace_above_7ghz"]
    assert est.structure_class(2.4e9, gap, open_arm=False) == "loop_or_slot"
    assert est.structure_class(2.4e9, trace, open_arm=False) == "over_ground"
    assert est.structure_class(2.4e9, gap, film=True) == "gap_fed+film"

    def body(kind: str, eps: float = 3.0) -> dict:
        return {"material": {"kind": kind, "eps_r": eps}}
    assert est.structure_class(2.4e9, trace, [body("pec"), body("dielectric")]) == (
        "trace+dielectric+metal")
    assert est.structure_class(2.4e9, trace, [body("dielectric", 39.2)]) == "trace+tissue"
    for name in ("trace_below_600mhz", "trace_above_7ghz", "loop_or_slot", "over_ground",
                 "trace+tissue", "trace+film", "gap_fed+film"):
        assert all(name not in table for table in est.BENCH.values())


# --- the decision ----------------------------------------------------------------


def _request(bar=-10.0, band=BAND):
    return {"f0_hz": F0, "band_hz": band, "bar_db": bar, "z0": 50.0}


def _series(f, f_res, r, q):
    return r * (1 + 1j * q * (f / f_res - f_res / f))


@pytest.mark.parametrize(("f_res", "q", "error", "decision"), [
    (2.44e9, 3.0, {"n": 3, "f_pct": 1.0, "s11_db": 1.0}, est.CLEAR_PASS),
    (3.20e9, 8.0, {"n": 3, "f_pct": 1.0, "s11_db": 1.0}, est.CLEAR_FAIL),
    (2.55e9, 8.0, {"n": 3, "f_pct": 3.0, "s11_db": 1.0}, est.TOO_CLOSE),
    (2.44e9, 3.0, {"n": 3, "f_pct": 9.0, "s11_db": 1.0}, est.TOO_CLOSE),
    (2.44e9, 3.0, None, est.TOO_CLOSE),
])
def test_only_a_result_outside_the_engines_error_is_called(f_res, q, error, decision):
    f = np.linspace(1.5e9, 3.4e9, 801)
    d = est.decide(f, _series(f, f_res, 50.0, q), [], _request(), error)
    assert d["decision"] == decision


def test_the_decision_is_the_worst_edge_under_the_guarded_shift():
    # series RLC, R = 50: |S11| = x / sqrt(4 + x^2) with x = Q (f/f0 - f0/f)
    f, q, f_res = np.linspace(1.5e9, 3.4e9, 4001), 3.0, 2.44e9
    d = est.decide(f, _series(f, f_res, 50.0, q), [], _request(),
                   {"n": 1, "f_pct": 2.0, "s11_db": 0.0})
    moved = [f_res * (1 + s * est.GUARD * 0.02) for s in (-1, 1)]
    x = max(abs(q * (e / m - m / e)) for e in BAND for m in moved)
    assert d["worst_in_band_db_range"][1] == pytest.approx(
        20 * math.log10(x / math.hypot(2, x)), abs=0.1)


def test_a_band_narrower_than_the_sweeps_step_is_still_graded():
    f0, band = 1.57542e9, [1.5744e9, 1.5764e9]                       # GNSS L1, 2 MHz
    f = np.linspace(0.6 * f0, 1.4 * f0, 176)                         # 7 MHz apart
    z = _series(f, 1.70e9, 50.0, 3.0)
    req = {"f0_hz": f0, "band_hz": band, "bar_db": -10.0, "z0": 50.0}
    r = est._reading({"freq_hz": f, "re": z.real, "im": z.imag, "efficiency": {}}, [], req,
                     {"n": 3, "f_pct": 1.0, "s11_db": 1.0})
    x = 3.0 * (band[0] / 1.70e9 - 1.70e9 / band[0])
    assert r["worst_in_band_db"] == pytest.approx(
        20 * math.log10(abs(x) / math.hypot(2, x)), abs=0.05)
    assert r["covered_frac"] == 1.0 and r["worst_in_band_db_range"] is not None


# --- the worker process -----------------------------------------------------------

FAKE = '''
import json, sys, time
mode = {mode!r}
if mode == "hang":
    time.sleep(60)
if mode == "die":
    print("Segmentation fault, sort of"); sys.exit(7)
spec = json.load(open(sys.argv[1]))
lo, hi, f0 = (spec["sweep"][k] for k in ("f_min_hz", "f_max_hz", "f0_hz"))
f = [lo + (hi - lo) * k / 400 for k in range(401)]
s = []
for x in f:
    z = 40 * (1 + 3j * (x / 2.5e9 - 2.5e9 / x))
    s.append((z - 50) / (z + 50))
json.dump({{"ok": True, "engine": "fake", "freq_hz": f, "s11_re": [v.real for v in s],
           "s11_im": [v.imag for v in s], "tets": 5, "points": 13, "rss_gb": 0.1,
           "farfield": {{"radiation_efficiency": 0.9, "total_efficiency": 0.8}}}},
          open(sys.argv[2], "w"))
'''


def _fake_python(tmp_path: Path, monkeypatch, mode: str) -> None:
    code, exe = tmp_path / "fake.py", tmp_path / "python"
    code.write_text(FAKE.format(mode=mode))
    exe.write_text(f'#!/bin/sh\nshift\n[ "$1" = "-c" ] && exit 0\nshift\n'
                   f'exec "{sys.executable}" "{code}" "$@"\n')
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv(est.EMERGE_ENV, str(exe))


def test_a_sweep_is_read_into_the_figures_the_gate_reads(tmp_path, monkeypatch):
    _fake_python(tmp_path, monkeypatch, "solve")
    monkeypatch.setitem(est.BENCH["emerge"], "trace", {"n": 3, "f_pct": 0.5, "s11_db": 0.5})
    r = est.antenna_estimate(str(_IFA), F0, band_hz=BAND)
    assert r["ok"] and r["engine"] == "emerge" and r["engines_passed_over"] == {}
    z = 40 * (1 + 3j * (F0 / 2.5e9 - 2.5e9 / F0))
    assert r["z_at_f0_ohm"] == pytest.approx([z.real, z.imag], abs=0.2)
    assert r["s11_at_f0_db"] == pytest.approx(20 * math.log10(abs((z - 50) / (z + 50))), abs=0.05)
    assert r["f_dip_hz"] == pytest.approx(2.5e9, rel=0.003)
    assert r["efficiency"]["radiation_efficiency"] == 0.9
    assert (r["structure_class"], r["expected_error"]["n"]) == ("trace", 3)
    assert r["decision"] == est.CLEAR_PASS and r["covered_frac"] == 1.0
    json.dumps(r)
    assert not verdict_path_for(_IFA).exists() and r["is_verdict"] is False


def test_a_hung_engine_is_stopped_and_a_dead_one_reported(tmp_path, monkeypatch):
    _fake_python(tmp_path, monkeypatch, "hang")
    t0 = time.monotonic()
    r = est.antenna_estimate(str(_IFA), F0, engine="emerge", timeout_s=1.0)
    assert (r["ok"], r["refused"]) == (False, "timeout") and time.monotonic() - t0 < 10
    _fake_python(tmp_path, monkeypatch, "die")
    r = est.antenna_estimate(str(_IFA), F0, engine="emerge")
    assert r["refused"] == "crashed" and "7" in r["error"] and "sort of" in r["error"]


def test_the_figures_are_of_the_matched_antenna_and_bare_is_without(tmp_path, monkeypatch):
    # the fake antenna is 40 (1 + 3j x) at 2.5 GHz; the board's match is a series L
    _fake_python(tmp_path, monkeypatch, "solve")
    henry = 2.0e-9
    series = {"role": "series", "kind": "L", "value_si": henry}
    monkeypatch.setattr("silkrein.em.openems.ifa_lumped_match.board_match_findings", lambda *_a: {
        "network": {"elements": [series]}, "warnings": [], "problems": []})
    r = est.antenna_estimate(str(_IFA), F0, band_hz=BAND)
    f = np.linspace(1.5e9, 3.4e9, 200001)
    x = 120 * (f / 2.5e9 - 2.5e9 / f) + 2 * np.pi * f * henry
    z = 40 + 1j * x
    assert r["f_dip_hz"] == pytest.approx(f[np.argmin(abs((z - 50) / (z + 50)))], rel=0.003)
    assert r["bare"]["f_dip_hz"] == pytest.approx(2.5e9, rel=0.003)
    assert r["match"] == "board"


def test_a_cancelled_call_stops_its_engine(tmp_path, monkeypatch):
    _fake_python(tmp_path, monkeypatch, "hang")
    with inflight.begin("antenna_estimate") as token:
        timer = threading.Timer(1.0, token.cancel)
        timer.start()
        t0 = time.monotonic()
        r = est.antenna_estimate(str(_IFA), F0, engine="emerge", timeout_s=50.0)
        timer.join()
    assert (r["ok"], r["refused"]) == (False, "cancelled") and time.monotonic() - t0 < 20


def test_an_unhealthy_quick_run_is_refused_not_graded():
    base = {"ok": True, "health": "ringing"}
    assert "did not decay" in est._quick_sweep({**base, "healthy": False})["error"]
    r = est._quick_sweep({**base, "healthy": False, "dropped": ["via"]})
    assert "['via']" in r["error"] and r["refused"] == "unhealthy_run"
    assert est._quick_sweep({"ok": False, "error": "no port"}) == {"ok": False, "error": "no port"}


def test_the_quick_solve_child_finds_the_packages(tmp_path, monkeypatch):
    """A plain ``pip install -e kicad_mcp`` has them on the parent's path only."""
    monkeypatch.delenv("PYTHONPATH", raising=False)
    ctx = {"port": {}, "f0_hz": F0, "bodies": [], "band_hz": BAND, "bar_db": -10.0,
           "quick": {}, "pcb": tmp_path / "missing.kicad_pcb", "timeout_s": 60}
    r = est._openems_quick(ctx)
    assert not r["ok"] and "No module named 'silkrein" not in r["error"], r["error"]


def test_the_quick_solve_is_stopped_at_its_timeout(tmp_path, monkeypatch):
    # a child that outlasts any timeout: the real one ends at once where openEMS is missing
    exe = tmp_path / "python"
    exe.write_text("#!/bin/sh\nexec sleep 60\n")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(sys, "executable", str(exe))
    monkeypatch.setitem(est.ENGINES, "openems_quick",
                        (lambda: {"available": True, "why": None}, est._openems_quick))
    r = est.antenna_estimate(str(_IFA), F0, engine="openems_quick", timeout_s=0.2)
    assert (r["ok"], r["refused"]) == (False, "timeout") and "closed_form" in r["error"]


def test_a_routed_board_is_thinned_to_what_the_antenna_sees():
    pads = [{"outer": [(x, y), (x + .5, y), (x + .5, y + .5), (x, y + .5)], "holes": []}
            for x in range(2, 32, 2) for y in range(2, 10, 2)]
    ground = {"outer": [(0, 0), (40, 0), (40, 20), (0, 20)], "holes": []}
    arm = {"outer": [(10, 15), (12, 15), (12, 45), (10, 45)], "holes": []}
    stub = {"outer": [(11, 14), (15, 14), (15, 15.2), (11, 15.2)], "holes": []}   # on the feed
    model = {"layers": [
        {"name": "B.Cu", "z_mm": 0.0, "base": [ground], "carve": [], "top": []},
        {"name": "F.Cu", "z_mm": 1.6, "base": [], "carve": [], "top": [*pads, arm, stub]}],
        "vias": [{"at": [x / 2, 19.0], "r_mm": 0.15, "z_mm": [0, 1.6]} for x in range(20, 60)],
        "port": {"at": [11.0, 16.0]}}
    thin, note = est.thin_model(model, F0)
    assert thin["layers"][1]["top"] == [arm, stub] and note.startswith("60 pads and tracks")
    at = [v["at"][0] for v in thin["vias"]]
    assert {10.0, 10.5, 11.0, 11.5, 12.0} <= set(at)            # every via on the arm
    far = sorted(x for x in at if x > 12)
    assert np.diff(far).min() >= C_MM / F0 / 60 and len(far) >= 7
    assert est._is_routed(model) and "trace+routed" not in est.BENCH["emerge"]
    assert est.structure_class(F0, model["port"], [], routed=True) == "trace+routed"
    few = {**model, "layers": [model["layers"][0], {**model["layers"][1], "top": pads[:5]}]}
    assert est.thin_model(few, F0) == (few, None)


def test_a_missing_package_is_named_and_auto_moves_on(monkeypatch):
    monkeypatch.setenv(est.EMERGE_ENV, sys.executable)
    r = est.antenna_estimate(str(_IFA), F0, engine="emerge")
    assert not r["ok"] and "has no EMerge" in r["error"]
    monkeypatch.delenv(est.EMERGE_ENV)
    monkeypatch.setattr(est, "EMERGE_HOME", Path("nowhere"))
    monkeypatch.setitem(est.ENGINES, "openems_quick",
                        (lambda: {"available": False, "why": "no bindings"}, None))
    r = est.antenna_estimate(str(_IFA), F0)
    assert r["engine"] == "closed_form"
    assert "provision_emerge.py" in r["engines_passed_over"]["emerge"]
    assert r["engines_passed_over"]["openems_quick"] == "no bindings"


def test_the_worker_stands_alone_and_pins_its_solver():
    src = Path(est.__file__).with_name("emerge_worker.py").read_text()
    names = {a.name.partition(".")[0] for n in ast.walk(ast.parse(src))
             if isinstance(n, ast.Import) for a in n.names}
    names |= {n.module.partition(".")[0] for n in ast.walk(ast.parse(src))
              if isinstance(n, ast.ImportFrom)}
    assert names - set(sys.stdlib_module_names) == {"emerge", "numpy"}
    assert "set_solver(em.solvers.Pardiso)" in src
    assert "emerge" not in Path(est.__file__).read_text().split('"""', 2)[2].split("import ")[1]


# --- the committed errors -----------------------------------------------------------


def test_the_errors_a_decision_leans_on_are_the_documented_ones():
    (block,) = re.findall(r"```json\n(.*?)```", _DOC.read_text(), re.DOTALL)
    assert json.loads(block) == est.BENCH
    assert est.BENCH["emerge"]["trace"]["n"] >= 3
    # one board gives no class a smaller error than three do (#775)
    for classes in est.BENCH.values():
        for name in (n for n in classes if n.startswith("trace")):
            assert all(classes[name][k] >= classes["trace"][k] for k in ("f_pct", "s11_db")
                       if classes[name][k] is not None), name


def test_the_915_mhz_reference_is_the_mesh_ladder_not_the_tuners_record():
    spec = importlib.util.spec_from_file_location(
        "antenna_estimate_bench", _REPO / "kicad_mcp/scripts/antenna_estimate_bench.py")
    bench = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bench)
    ref = bench.reference("lora", [])
    assert ref["bare_hz"] == pytest.approx(906.03e6, abs=0.05e6)
    assert ref["bare_kind"] == "im_z_series_crossing"
    assert ref["f_dip_hz"] == pytest.approx(965.6e6, abs=0.1e6)
    assert ref["worst_in_band_db"] == pytest.approx(-2.4, abs=0.05)


@pytest.mark.openems
@pytest.mark.skipif(not est.emerge_status()["available"], reason="no EMerge on this machine")
def test_emerge_finds_a_strip_dipole_where_theory_has_it(tmp_path):
    # 60 mm of 1 mm strip in air is a wire of radius w/4; by the moment method its reactance
    # is zero at 0.471 wavelengths, 2.354 GHz
    r = est.antenna_estimate(_board(tmp_path, DIPOLE), 2.4e9, port={**GAP_PORT, "z0": 73.0},
                             engine="emerge")
    assert r["ok"], r
    assert r["f_dip_hz"] == pytest.approx(0.471 * C_MM / 60.0, rel=0.025)
    # lossless, so 1.0; with the absorber a quarter wavelength out it read 0.95
    assert r["efficiency"]["radiation_efficiency"] == pytest.approx(1.0, abs=0.03)

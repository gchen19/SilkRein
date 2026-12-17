"""Issue SR-3157 — edge-coupled bandpass FDTD gate (+ fast fixture pins).

The coupled-line field anchor of the distributed-element synthesis:
``make_edge_coupled_bandpass.py`` emits a 3rd-order 0.5 dB Chebyshev
parallel-coupled bandpass at 2.4 GHz **through the product code path**
(``synthesize_distributed_element`` → ``emit_microstrip_board``), and the
solver-tier test grades the FDTD passband — centre, 3 dB bandwidth, in-band
return loss — against the design. The synthesis' own ``verification`` block is
a quasi-TEM cascade of the same sections and cannot see an open end; this is
the test that does. Fast tier pins the committed fixture to the emitter (byte
determinism) and the recorded expectations to a fresh synthesis run.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest

from tests.conftest import requires_openems_bindings

REPO = Path(__file__).resolve().parents[2]
EX = REPO / "kicad_mcp" / "examples" / "phase_7c_openems"
BOARD = EX / "edge_coupled_bandpass.kicad_pcb"
EXPECTED = EX / "expected_edge_coupled_bandpass.json"

requires_openems = requires_openems_bindings


@pytest.fixture(scope="module")
def expected():
    return json.loads(EXPECTED.read_text())


def _fresh_result(expected):
    from kicad_mcp.authoring.distributed_elements import (
        synthesize_distributed_element,
    )
    return synthesize_distributed_element({
        "kind": "edge_coupled_bandpass", **expected["inputs"]})


def _make_module():
    spec = importlib.util.spec_from_file_location(
        "make_edge_coupled_bandpass", EX / "make_edge_coupled_bandpass.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _cells_across(lines, lo: float, hi: float) -> list[float]:
    """The mesh cells between ``lo`` and ``hi`` (both must be on a line)."""
    arr = np.asarray(sorted(lines), dtype=float)
    assert np.min(np.abs(arr - lo)) < 1e-6 and np.min(np.abs(arr - hi)) < 1e-6
    inside = arr[(arr > lo - 1e-6) & (arr < hi + 1e-6)]
    return [float(v) for v in np.diff(inside)]


def read_passband(freq_hz, il_db, rl_db, f0_hz: float, core: float) -> dict:
    """Passband figures off a swept curve (``il_db`` / ``rl_db`` positive dB).

    The passband is where the insertion loss is within 3 dB of its minimum
    (searched over 0.6-1.4 f0, edges interpolated); the centre is the midpoint
    of its two edges; the in-band figures are taken over the central ``core``
    fraction of it."""
    f, il, rl = (np.asarray(v, dtype=float) for v in (freq_hz, il_db, rl_db))
    idx = np.where((f > 0.6 * f0_hz) & (f < 1.4 * f0_hz))[0]
    best = idx[int(np.argmin(il[idx]))]
    lim = il[best] + 3.0
    j = k = best
    while j > idx[0] and il[j - 1] <= lim:
        j -= 1
    while k < idx[-1] and il[k + 1] <= lim:
        k += 1

    def edge(a, b):
        return f[a] + (lim - il[a]) * (f[b] - f[a]) / (il[b] - il[a])

    lo, hi = edge(j, j - 1), edge(k, k + 1)
    centre, half = 0.5 * (lo + hi), 0.5 * (hi - lo) * core
    inner = (f >= centre - half) & (f <= centre + half)
    return {
        "centre_hz": float(centre),
        "centre_err_pct": float(100.0 * (centre / f0_hz - 1.0)),
        "bw3_frac": float((hi - lo) / f0_hz),
        "min_il_db": float(il[best]),
        "core_min_return_loss_db": float(rl[inner].min()),
        "core_ripple_db": float(il[inner].max() - il[inner].min()),
    }


def grade_passband(read: dict, criteria: dict) -> list[str]:
    """What of ``read`` misses ``criteria`` (empty when it passes)."""
    lo, hi = criteria["bw3_frac_range"]
    misses = []
    if abs(read["centre_err_pct"]) > criteria["centre_within_pct"]:
        misses.append(f"centre {read['centre_hz'] / 1e9:.4f} GHz is "
                      f"{read['centre_err_pct']:+.2f} % off f0 (allowed "
                      f"{criteria['centre_within_pct']} %)")
    if not lo <= read["bw3_frac"] <= hi:
        misses.append(f"3 dB bandwidth {read['bw3_frac']:.4f} outside "
                      f"{lo}..{hi}")
    if read["core_min_return_loss_db"] < criteria["core_min_return_loss_db"]:
        misses.append(f"in-band return loss {read['core_min_return_loss_db']:.2f}"
                      f" dB under {criteria['core_min_return_loss_db']} dB")
    if read["min_il_db"] > criteria["max_min_il_db"]:
        misses.append(f"minimum insertion loss {read['min_il_db']:.2f} dB over "
                      f"{criteria['max_min_il_db']} dB")
    return misses


# --- fast tier ------------------------------------------------------------------

def test_fixture_is_byte_deterministic(tmp_path: Path, expected):
    """Committed board == what the product emitter produces from the recorded
    inputs right now."""
    from kicad_mcp.authoring.distributed_elements import emit_microstrip_board

    out = tmp_path / "regen.kicad_pcb"
    emit_microstrip_board(_fresh_result(expected), out)
    assert out.read_text() == BOARD.read_text()


def test_expected_matches_fresh_synthesis(expected):
    r = _fresh_result(expected)
    assert r["ok"] is True
    assert len(r["sections"]) == len(expected["synthesized"]["sections"]) == 4
    for got, want in zip(r["sections"], expected["synthesized"]["sections"],
                         strict=True):
        for key, value in want.items():
            assert got[key] == pytest.approx(value, rel=1e-6), key
    mod = _make_module()
    assert expected["inputs"] == mod.INPUTS
    assert expected["rig"] == mod.RIG
    assert expected["pass_criteria"] == mod.PASS
    assert expected["measured"] == mod.MEASURED
    assert expected["rig_mesh"] == mod.RIG_MESH


def test_the_rig_asks_for_five_cells_across_the_coupled_gap(expected):
    """SR-3317: the rig's kept y lines, with the strip edges that fall inside
    it, cut each 0.444 mm gap into five — and they are the lines the helper
    derives from the board being solved, not numbers left over from an older
    one. No mesher here; ``test_the_rig_mesh_has_five_cells_across_the_gap``
    reads the finished mesh."""
    mod = _make_module()
    assert mod.GAP_CELLS == 5
    rig = expected["rig"]
    assert rig["mesh_keep"] == {"y": mod.GAP_LINES_Y}

    geometry = _fresh_result(expected)["geometry"]
    ports = expected["fdtd_ports"]
    gap = min(s["gap_mm"] for s in expected["synthesized"]["sections"])
    assert gap == pytest.approx(0.444)
    assert mod.coupled_gap_lines_y(geometry, ports, gap) == mod.GAP_LINES_Y
    # three cells is what the strip edges alone give (the rig before SR-3317)
    assert mod.coupled_gap_lines_y(geometry, ports, gap, cells=3) == []

    dy = ports[0]["at"][1] - geometry["ports"][0]["at"][1]
    edges = {round(t["start"][1] + sign * t["width"] / 2.0 + dy, 6)
             for t in geometry["traces"] for sign in (-1.0, 1.0)}
    gaps = mod.section_gaps_y(geometry, ports)
    narrow = [g for g in gaps if g[1] - g[0] == pytest.approx(gap, abs=1e-6)]
    assert narrow == [gaps[0], gaps[-1]]
    for lo, hi in narrow:
        cells = _cells_across(edges | set(mod.GAP_LINES_Y), lo, hi)
        assert len(cells) == mod.GAP_CELLS
        assert max(cells) <= gap / 4.0 + 1e-6
        # the mesher's floor must leave the smallest of them alone
        assert rig["min_gap_mm"] < min(cells) - 1e-6


def test_ports_sit_on_the_feed_ends(expected):
    p1, p2 = (p["at"] for p in expected["fdtd_ports"])
    board = expected["board"]
    # 5 mm of plan margin inside the pour, 0.5 mm of outline outside it (SR-3330)
    assert p1[0] == pytest.approx(5.5)
    assert p2[0] == pytest.approx(board["l_mm"] - 5.5, abs=1e-3)
    assert p1[1] > p2[1] > 0                       # the staircase steps down
    assert p1[1] < board["w_mm"]


def test_each_section_is_shortened_by_its_open_end(expected):
    """The drawn section is the quarter wave less the open end's ΔL, and the
    fixture's ΔL is a few percent of it — the size of the centre-frequency
    error the correction removes."""
    for sec in expected["synthesized"]["sections"]:
        dl = sec["open_end_correction_mm"]
        assert sec["length_mm"] == pytest.approx(
            sec["electrical_length_mm"] - dl, abs=2e-4)
        assert 0.03 < dl / sec["electrical_length_mm"] < 0.04


def test_the_criteria_separate_the_two_measured_boards(expected):
    """The recorded FDTD readings of this rig, through the grader: the emitted
    board passes every criterion, and the same filter without the open-end ΔL
    fails on its centre — by more than a point. The live reading is the solver
    tier's; this holds the criteria to what was measured when they were set."""
    crit = expected["pass_criteria"]
    f0 = expected["inputs"]["frequency_hz"]

    def as_read(rec):
        return {**rec, "centre_hz": f0 * (1.0 + rec["centre_err_pct"] / 100.0)}

    assert grade_passband(as_read(expected["measured"]["emitted"]), crit) == []
    misses = grade_passband(
        as_read(expected["measured"]["without_open_end_correction"]), crit)
    assert len(misses) == 1 and "centre" in misses[0]
    off = abs(expected["measured"]["without_open_end_correction"]["centre_err_pct"])
    assert off - crit["centre_within_pct"] > 1.0
    assert crit["centre_within_pct"] - abs(
        expected["measured"]["emitted"]["centre_err_pct"]) > 1.0


def test_reader_on_the_synthesis_own_cascade(expected):
    """The reader, on a curve whose answer is known: the module's cascade of
    the emitted sections reads the centre and bandwidth its ``verification``
    block reports — and with every section drawn at its full quarter wave (the
    copper before SR-3157, each open end adding ΔL) it reads about ΔL / length
    lower, the shift the two FDTD solves show (-5.68 % → -2.52 % on the SR-3414
    mesher, with three cells across the gap and with five; -5.96 % → -2.81 %
    before it)."""
    from kicad_mcp.authoring import distributed_elements as de

    r = _fresh_result(expected)
    f0 = expected["inputs"]["frequency_hz"]
    core = expected["pass_criteria"]["core_fraction"]
    f = np.linspace(0.04e9, 4.0e9, 3961)

    def cascade(extra_dl: float) -> dict:
        mats = []
        for s in r["sections"]:
            length = (s["length_mm"]
                      + (1.0 + extra_dl) * s["open_end_correction_mm"])
            beta_l = 2.0 * np.pi * f / de._C0_MM * length
            mats.append(de._coupled_section_abcd(
                s["achieved_z0e_ohm"], s["achieved_z0o_ohm"],
                beta_l * np.sqrt(s["eps_eff_even"]),
                beta_l * np.sqrt(s["eps_eff_odd"])))
        s11, s21 = de._s_from_abcd(*de._chain(mats), 50.0, 50.0)
        return read_passband(f, de._il_db(s21), de._rl_db(s11), f0, core)

    # this cascade is on the static eps_eff, so it is held to the
    # quasi-static block (the top-level one is dispersive since SR-3393)
    v = r["verification"]["quasi_static"]
    as_designed = cascade(0.0)
    assert as_designed["centre_err_pct"] == pytest.approx(
        v["passband_centre_err_pct"], abs=0.05)
    assert as_designed["bw3_frac"] == pytest.approx(
        v["achieved_fractional_bw_3db"], abs=2e-3)
    assert grade_passband(
        as_designed, {**expected["pass_criteria"],
                      "core_min_return_loss_db": 0.0}) == []

    uncompensated = cascade(1.0)
    shift = as_designed["centre_err_pct"] - uncompensated["centre_err_pct"]
    measured = expected["measured"]
    fdtd_shift = (measured["emitted"]["centre_err_pct"]
                  - measured["without_open_end_correction"]["centre_err_pct"])
    assert 3.0 < shift < 3.6                       # ΔL / length: 3.2-3.4 %
    assert fdtd_shift == pytest.approx(shift, abs=0.3)


def test_the_health_check_passes_the_runs_this_rig_has_made():
    """SR-3352: the gate asks ``run_health_misses`` before it reads a passband.
    This rig's energy never reaches the end criterion (it rings near -10 dB
    to the timestep cap), so the check must accept a flat ``ringing`` tail —
    as on the three solves of 2026-12-07/08 (ground pour 0.5 mm in; outline
    0.5 mm out; the fixture) — and still refuse a run whose energy climbs the
    way the stub notch's did."""
    from tests._fdtd_gate_health import run_health_misses

    def result(tail: float, verdict: str, s11: float, s21: float) -> dict:
        return {"s_db": {"S11": [s11], "S21": [s21]},
                "engine_health": {"parsed": True, "verdict": verdict,
                                  "healthy": True if verdict == "ringing" else None,
                                  "tail_slope_db": tail, "last_timestep": 159000}}

    assert run_health_misses(result(0.13, "ringing", 0.067, -0.418)) == []
    assert run_health_misses(result(-0.07, "ringing", 0.060, -0.395)) == []
    assert run_health_misses(result(0.17, "ringing", 0.059, -0.405)) == []
    assert run_health_misses(result(30.0, "rising", 0.060, -0.395))
    assert run_health_misses(result(None, "undersampled", 0.060, -0.395))


def test_stackup_resolves():
    from kicad_mcp.analysis.impedance import parse_stackup
    su = parse_stackup(BOARD)
    assert [layer.kind for layer in su] == ["copper", "dielectric", "copper"]
    assert su[1].thickness_mm == pytest.approx(1.53)


@requires_openems
def test_bandpass_meshes():
    from kicad_mcp.openems.export import export_to_csxcad
    model = export_to_csxcad(BOARD)
    assert set(model.layer_z_mm) >= {"F.Cu", "B.Cu"}
    # PEC copper is a 35 um slab in this rig, not a sheet (SR-1613, SR-1822).
    assert model.copper_sheet_z_mm == {}


@requires_openems
def test_the_rig_mesh_has_five_cells_across_the_gap(expected):
    """Setup only, no solve (SR-3317): on the mesh the gate solves — after the
    mesher's merges, its floor, the smoother and the port fix — each 0.444 mm
    gap is five cells, none wider than a quarter of it, every metal edge is
    still on a line, and the wider gaps of the middle sections have at least
    as many. Three cells (the rig until SR-3317) read the return loss 0.2 dB
    lower; SR-3392 found three too few once the laminate is resolved."""
    from kicad_mcp.openems import run_ports as rp

    mod = _make_module()
    rig = expected["rig"]
    w = expected["synthesized"]["feed_width_mm"]
    ports = [{"at": p["at"], "width_mm": w, "axis": "y",
              "signal_layer": "F.Cu", "ref_layer": "B.Cu"}
             for p in expected["fdtd_ports"]]
    prep = rp._prepare_sim(
        BOARD, ports, signal_layer="F.Cu", ref_layer="B.Cu", driven_port=0,
        f_max_hz=rig["f_max_hz"], lambda_frac=rig["lambda_frac"],
        resolution_mm=None, air_margin_mm=5.0, boundary=rig["boundary"],
        end_criteria=1e-4, nr_timesteps=rig["nr_timesteps"],
        mesh_override=None, mesh_keep=rig["mesh_keep"],
        min_gap_mm=rig["min_gap_mm"], max_cells=12_000_000, region_mm=None,
        draw_pads=False, stitch_crop_nets=None)
    assert prep["ok"], prep
    assert prep["mesh_summary"]["edges_off_line"]["count"] == 0
    y = prep["model"].csx.GetGrid().GetLines("y")

    sections = expected["synthesized"]["sections"]
    gaps = mod.section_gaps_y(_fresh_result(expected)["geometry"],
                              expected["fdtd_ports"])
    narrow = min(s["gap_mm"] for s in sections)
    counts = []
    for sec, (lo, hi) in zip(sections, gaps, strict=True):
        assert hi - lo == pytest.approx(sec["gap_mm"], abs=1e-6)
        cells = _cells_across(y, lo, hi)
        counts.append(len(cells))
        if sec["gap_mm"] == narrow:
            assert len(cells) == mod.GAP_CELLS == 5, (lo, hi, cells)
            assert max(cells) <= narrow / 4.0 + 1e-6, cells
            assert min(cells) >= rig["min_gap_mm"], cells
        else:
            assert len(cells) >= mod.GAP_CELLS, (lo, hi, cells)
    assert counts[0] == counts[-1] == 5
    summary = prep["mesh_summary"]
    assert {"cells": summary["estimated_cells"],
            "lines": summary["lines"]} == expected["rig_mesh"]


# --- solver tier --------------------------------------------------------------

@pytest.mark.openems
@requires_openems
def test_edge_coupled_bandpass_fdtd_passband(expected):
    """STUDY GATE (issue SR-3157): the FDTD passband of the emitted filter sits
    where the design put it — centre within ``centre_within_pct`` of f0, 3 dB
    bandwidth inside ``bw3_frac_range``, in-band return loss and minimum
    insertion loss inside their floors.

    Every criterion was set AFTER the solves, from what this rig read; the
    table and the reasoning are beside ``PASS`` in
    ``make_edge_coupled_bandpass.py``. In short: the emitted board reads its
    centre at 2.3325 GHz (-2.81 %), and the same filter with its sections at
    the full quarter wave (no open-end ΔL, the copper before SR-3157) reads
    2.2569 GHz (-5.96 %), which FAILS the 4 % criterion — so this test goes red
    if the open-end correction is removed. The 2.81 % is not the open ends: the
    correction moved the centre by the 3.4 % that ΔL / length predicts, part of
    what is left is this 0.71 mm mesh (a 0.5 mm mesh reads 0.5 % higher), and
    the rest is unattributed (SR-3317).

    The rig draws PEC copper as a 35 um slab, one cell thick — not a sheet — so
    it carries the copper thickness the pair model assumes (SR-3160 is about the
    thin-strip formula; nothing here is attributed to it). It draws each strip
    with FLAT ends, as the synthesis sizes it — and since SR-3315 so does KiCad:
    the board squares every strip end (``test_distributed_flat_ends_3315.py``
    holds that against kicad-cli's gerber), and re-emitted that way it read
    2.3324 GHz (-2.82 %), the figures of the plain-segment board to 0.01 %.
    SR-3343 set each width step back from its junction by the gap beside it
    (no piece's corner closer to its neighbour than a solved gap): 2.3322 GHz
    (-2.82 %), 0.1174, 8.32 dB, 0.39 dB — the reading of the board before it.

    SR-3414: every reading above came off a mesh whose lines had been averaged
    off 16 of the board's 47 metal edges (the 0.444 mm gaps solved 0.4995 mm
    wide). With every edge on a line — same rig, same cells — the emitted board
    reads 2.3396 GHz (-2.52 %), 0.1174, 8.99 dB, 0.25 dB, and the filter
    without the open-end ΔL 2.2638 GHz (-5.68 %), still failing on its centre
    alone. The windows are the ones set before; the table is in the make
    script.

    SR-3317: the rig puts five cells across each 0.444 mm gap (it had three):
    2.3394 GHz (-2.52 %), 0.1176, 9.20 dB, 0.25 dB, and without the open-end
    ΔL 2.2636 GHz (-5.68 %), 0.1138, 9.37 dB. The centre did not move and the
    windows were not tightened (the make script says why).

    SR-3160: the feeds and the open-end ΔL are read at the eps_eff that carries
    the copper thickness (feeds 0.04 mm longer, sections 1 um shorter, same
    426 300 cells): 2.3395 GHz (-2.52 %), 0.1176, 9.24 dB, 0.25 dB.

    SR-3317, second decision (2026-12-11): the in-band return-loss floor is 8 dB
    (was 6), which that reading clears by 1.24 dB. Nothing else moved: centre
    4 %, bandwidth 0.105-0.13, insertion loss 1 dB.

    #103: simulate_ports' default z box is at least 6 mm of air each side
    (this board had 15.3 mm above and 3.06 mm below): 629 300 cells, and
    -2.54 %, 0.1186, 9.32 dB, 0.26 dB on 2026-12-14. Nothing else moved.

    Cost: 629 300 cells (426 300 before #103), 166 100 timesteps (14.4 ns;
    dt 0.087 ps, set by the copper slab), 8 min wall at load 20. The engine's
    energy criterion never fires on this board, so the run always goes to the
    timestep cap; the window study is in the make script."""
    from kicad_mcp.openems.run_ports import simulate_ports

    f0 = expected["inputs"]["frequency_hz"]
    crit = expected["pass_criteria"]
    rig = expected["rig"]
    w = expected["synthesized"]["feed_width_mm"]
    ports = [{"at": p["at"], "width_mm": w, "axis": "y",
              "signal_layer": "F.Cu", "ref_layer": "B.Cu"}
             for p in expected["fdtd_ports"]]

    r = simulate_ports(BOARD, ports, driven_port=0, **rig)
    assert r["ok"], r.get("error")
    f = np.asarray(r["freq_hz"])
    s21 = np.asarray(r["s_db"]["S21"])
    s11 = np.asarray(r["s_db"]["S11"])

    # Rig health, before any reading (SR-3352): the product's trust rule — an
    # energy tail of 18 dB or more fails whatever the spectrum shows.
    # ``max S <= +0.5 dB`` alone passed a stub-notch run whose energy had
    # climbed 41 dB.
    from tests._fdtd_gate_health import health_record, run_health_misses

    unhealthy = run_health_misses(r)
    assert not unhealthy, f"not a run to grade: {unhealthy}"
    # A passive 2-port cannot gain.
    assert float(s21.max()) <= 0.5 and float(s11.max()) <= 0.5, (
        f"non-passive S-params (max S21 {s21.max():.1f} dB, max S11 "
        f"{s11.max():.1f} dB) — rig failure, not physics")

    read = read_passband(f, -s21, -s11, f0, crit["core_fraction"])
    # shown by ``pytest -rA``: the reading and the run it came from
    print("BANDPASS_RUN " + json.dumps({**read, **health_record(r)}))
    misses = grade_passband(read, crit)
    assert not misses, f"{misses} (read: {read})"

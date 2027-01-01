"""The published antennas rebuilt for #1085: their drawings, and how a sweep is read and judged.

The solves are recorded in design/antenna_published_1085/; nothing here runs a solver."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest
from silkrein.em.openems.antenna_kit_geometry import draw

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "antenna_published_bench.py"
_spec = importlib.util.spec_from_file_location("antenna_published_bench", SCRIPT)
bench = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench)
DOC = bench.read_measured()
CASES = [(a, c) for a, e in DOC["antennas"].items() for c in e["cases"]]


def _box(shapes: list) -> tuple:
    boxes = [s.box for s in shapes]
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


@pytest.mark.parametrize(("antenna", "case"), CASES)
def test_every_published_drawing_can_be_built(antenna: str, case: str) -> None:
    entry = DOC["antennas"][antenna]
    drawn = draw(bench.drawing(entry, entry["cases"][case]), sum(entry["band_hz"]) / 2)
    assert drawn.of("radiator")
    assert drawn.substrate["eps_r"] == 4.5


def test_dn023_is_drawn_to_its_table() -> None:
    """Table 1 of SWRA228C: 43 mm wide, 20 mm high, on 45 x 31 mm of ground."""
    entry = DOC["antennas"]["dn023"]
    for length in (11.0, 1.0):
        d = draw(bench.drawing(entry, {"values": {"L6": length}}), 866.5e6)
        antenna = [s for s in d.shapes if s.role in ("radiator", "pad")]
        x0, y0, x1, y1 = _box(antenna)
        assert (x1 - x0, y1 - y0) == pytest.approx((43.0, 20.0))
        tip = max((s for s in d.of("radiator")), key=lambda s: s.box[2]).box
        assert (tip[2] - tip[0], tip[3] - tip[1]) == pytest.approx((1.0, length))
    gx0, gy0, gx1, gy1 = _box(d.of("ground", "B.Cu"))
    assert (gx1 - gx0, gy1 - gy0) == pytest.approx((45.0, 31.0))
    assert y0 == pytest.approx(gy1)


def test_the_cc2430db_antenna_is_drawn_to_its_table() -> None:
    """Table 1-1 of SWRU120D: the arm L1 25.58 mm long, its lower edge H1 5.70 mm over ground."""
    entry = DOC["antennas"]["cc2430db"]
    d = draw(bench.drawing(entry, entry["cases"]["as built"]), 2.44175e9)
    g = _box(d.of("ground", "B.Cu"))[3]
    arm = max((s for s in d.of("radiator")), key=lambda s: s.box[2]).box
    assert arm[2] - arm[0] == pytest.approx(25.58, abs=0.03)
    assert arm[1] - g == pytest.approx(5.70, abs=0.04)
    assert arm[3] - arm[1] == pytest.approx(1.21, abs=0.01)


def _resonator(f: np.ndarray, f0: float, q: float, r: float) -> np.ndarray:
    z = r * (1 + 1j * q * (f / f0 - f0 / f))
    return (z - 50) / (z + 50)


def test_a_coarse_sweep_reads_like_a_fine_one() -> None:
    fine, coarse = np.linspace(700e6, 1000e6, 2001), np.linspace(700e6, 1000e6, 22)
    got = [bench.figures(f, _resonator(f, 861e6, 12.0, 48.0)) for f in (fine, coarse)]
    assert got[0]["dip_mhz"] == pytest.approx(861.0, abs=0.2)
    assert got[1]["dip_mhz"] == pytest.approx(got[0]["dip_mhz"], abs=1.0)
    for key in ("edges_-10_mhz", "edges_-6_mhz"):
        assert got[1][key] == pytest.approx(got[0][key], abs=1.0)


def test_an_edge_the_sweep_does_not_reach_is_none() -> None:
    f = np.linspace(850e6, 1000e6, 301)
    lo, hi = bench.figures(f, _resonator(f, 861e6, 5.0, 50.0))["edges_-10_mhz"]
    assert lo is None
    assert hi is not None


@pytest.mark.parametrize(("dip", "verdict"), [
    (1029.9, "agrees"), (970.1, "agrees"), (1030.1, "close"), (940.1, "close"),
    (1060.1, "does not agree"), (939.9, "does not agree")])
def test_the_rule_is_applied_as_written(dip: float, verdict: str) -> None:
    measured = {"dip_mhz": 1000.0, "edges_-10_mhz": [950.0, 1050.0]}
    got = bench.compare(measured, {"dip_mhz": dip, "edges_-10_mhz": [900.0, 1029.0]}, DOC["rule"])
    assert got["dip"] == verdict
    assert got["width_ok"]
    assert not bench.compare(measured, {"dip_mhz": dip, "edges_-10_mhz": [900.0, 1031.0]},
                             DOC["rule"])["width_ok"]
    assert not bench.compare(measured, {"dip_mhz": dip, "edges_-10_mhz": [None, 1031.0]},
                             DOC["rule"])["width_ok"]


def test_the_trend_is_a_slope() -> None:
    assert bench.trend([(1, 911.0), (3, 899.0), (9, 863.0)]) == pytest.approx(-6.0)


def _log(*, step: int = 4000, tail: str = "5e-17 (-42.70dB)", said: str = "") -> str:
    return (f"{said}Excitation signal length is: 1000 timesteps (1e-09s)\n"
            "[@ 1m] Timestep:   1242 || Speed: 9 MC/s || Energy: ~9e-13 (- 0.00dB)\n"
            "[@ 2m] Timestep:   2484 || Speed: 9 MC/s || Energy: ~5e-15 (-22.00dB)\n"
            f"[@ 3m] Timestep:   {step} || Speed: 9 MC/s || Energy: ~{tail}\n")


def _record(at: Path, *, passive: bool = True) -> None:
    """The port signals of 25 ohm and 5 nH in series, or of 25 ohm that turn negative."""
    t = np.linspace(0, 40e-9, 40001)
    i = np.exp(-(((t - 6e-9) / 0.6e-9) ** 2)) * np.cos(2 * np.pi * 866.5e6 * t)
    turn = 25 / (2 * np.pi * 1.1e9) ** 2 * np.gradient(np.gradient(i, t), t)
    u = 25 * i + (5e-9 * np.gradient(i, t) if passive else turn)
    for name, v in (("port_ut_1", u), ("port_it_1", -i)):
        np.savetxt(at / name, np.column_stack([t, v]), header="t v", comments="% ")
    (at / "openems_engine.log").write_text(_log())


def test_a_stopped_run_is_read_from_its_port_record(tmp_path: Path) -> None:
    entry = DOC["antennas"]["dn023"]
    _record(tmp_path)
    got = bench.by_record(tmp_path, entry)
    k = int(np.argmin(abs(got["freq_hz"] - 866.5e6)))
    z = 50 * (1 + got["s11"][k]) / (1 - got["s11"][k])
    assert z == pytest.approx(25 + 27.2j, abs=0.2)
    assert got["health"] == {"stopped_at_step": 4000, "final_energy_db": -42.7,
                             "verdict": "ringing", "healthy": True, "dropped_primitives": []}
    # a resistance that turns negative over 1.1 GHz gives power back: the gate would refuse it
    _record(tmp_path, passive=False)
    assert "passive port" in bench.by_record(tmp_path, entry)["error"]


@pytest.mark.parametrize(("log", "why"), [
    (_log(said="Warning: Unused primitive (type: Box) detected in property: metal_ANT!\n"),
     "left out"),
    (_log(step=2700), "nothing was measured"),                # under three lengths of the pulse
    (_log(tail="9e-13 (- 0.00dB)"), "peak"),
    ("", "unparsed")])
def test_a_stopped_run_the_gate_would_refuse_is_refused(tmp_path: Path, log: str, why: str) -> None:
    _record(tmp_path)
    (tmp_path / "openems_engine.log").write_text(log)
    got = bench.by_record(tmp_path, DOC["antennas"]["dn023"])
    assert not got["ok"]
    assert why in got["error"]


@pytest.mark.parametrize("keep", [False, True])
def test_the_gate_does_not_work_in_the_boards_directory(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, keep: bool) -> None:
    """The gate empties its directory before it starts, so a board in it is lost."""
    seen = {}

    def gate(board: Path, entry: dict, work: str, **_: object) -> dict:
        seen.update(board=board.exists(), apart=Path(work) not in (board.parent, *board.parents),
                    kept=(tmp_path / "keep") in Path(work).parents)
        return {"ok": True, "freq_hz": np.linspace(7e8, 1e9, 31), "solver": "none",
                "s11": np.full(31, 0.5 + 0j)}

    monkeypatch.setattr(bench, "by_openems", gate)
    more = ["--keep", str(tmp_path / "keep")] if keep else []
    assert bench.main(["--rows", str(tmp_path / "rows.jsonl"), "solve", "--antenna", "dn023",
                       "--engine", "openems", "--cases", "L6=9", *more]) == 0
    assert seen == {"board": True, "apart": True, "kept": keep}


def test_the_recorded_rows_give_the_verdicts_the_page_states() -> None:
    """design/antenna_published_1085_2026-12-30.md, "Result": what failed is held as well."""
    rows = [json.loads(line) for line in (bench.HOME / "predicted.jsonl").read_text().splitlines()]
    judged = {(r["antenna"], r["case"]): r for r in rows
              if bench.judged(r, DOC["antennas"][r["antenna"]])}
    got = {at: bench.compare(DOC["antennas"][at[0]]["cases"][at[1]], r, DOC["rule"])
           for at, r in judged.items()}
    assert {at: (c["dip"], c["width_ok"]) for at, c in got.items()} == {
        **{("dn023", f"L6={mm}"): ("agrees", False) for mm in (11, 9, 3, 1)},
        ("cc2430db", "as built"): ("close", True)}
    cases = DOC["antennas"]["dn023"]["cases"]
    mm = {c: v["values"]["L6"] for c, v in cases.items()}
    solved = bench.trend([(mm[c], judged["dn023", c]["dip_mhz"]) for c in cases])
    measured = bench.trend([(mm[c], cases[c]["dip_mhz"]) for c in cases])
    assert 100 * (solved / measured - 1) == pytest.approx(-35, abs=1)


def test_the_report_prints_every_row_and_judges_five(capsys: pytest.CaptureFixture) -> None:
    rows = [json.loads(line) for line in (bench.HOME / "predicted.jsonl").read_text().splitlines()]
    assert bench.main(["report"]) == 0
    out = capsys.readouterr().out
    late = out[out.index("\ncc2430db_feed_point"):]
    assert out.count(" dip ") + out.count("REFUSED") == len(rows)
    assert out.count("REFUSED") == sum("error" in r for r in rows)
    assert out.count("JUDGED") == 5
    assert "JUDGED" not in late
    assert "not judged" in late
    assert out.count("rung down to -33 dB, JUDGED") == 1
    assert "openems baseline: -4.03 MHz a mm, measured -6.15 (-35 %)" in out


@pytest.mark.parametrize(("sweep", "why"), [
    ({"rig_reasons": ["over 0 dB"]}, "over 0 dB"), (None, "no impedance sweep"),
    ({"rig_reasons": [], "freq_hz": np.array([1e9]), "z": np.array([50 + 0j])}, None)])
def test_a_run_the_gate_voids_gives_no_figures(
        monkeypatch: pytest.MonkeyPatch, sweep: dict | None, why: str | None) -> None:
    from silkrein.em.openems import antenna_gate, server
    monkeypatch.setattr(server, "openems_antenna_gate", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(antenna_gate, "load_zin_sweep", lambda *a: sweep)
    got = bench.by_openems(Path("b.kicad_pcb"), DOC["antennas"]["dn023"], "work")
    assert got["ok"] is (why is None)
    assert why is None or why in got["error"]


@pytest.mark.parametrize(("more", "why"), [
    (["--eps-r", "3"], "--label"), (["--bare"], "--label"), (["--ring-down-db", "-32"], "--label"),
    (["--cable-mm", "250"], "--label"), (["--cable-mm", "250", "--label", "x"], "keeps no sweep"),
    (["--cases", "L6=99"], "no case"), (["--keep", "KEPT"], "would empty")])
def test_a_solve_that_could_not_be_used_does_not_start(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture,
        more: list[str], why: str) -> None:
    kept = tmp_path / "dn023_L6_9_baseline"
    kept.mkdir()
    (kept / "port_ut_1").write_text("two hours of work")
    monkeypatch.setattr(bench, "by_openems", lambda *a, **k: pytest.fail("a solve was started"))
    more = [str(tmp_path) if m == "KEPT" else m for m in more]
    rows = tmp_path / "rows.jsonl"
    assert bench.main(["--rows", str(rows), "solve", "--antenna", "dn023", "--engine", "openems",
                       "--cases", "L6=9", *more]) == 2
    assert why in capsys.readouterr().err
    assert not rows.exists()


@pytest.mark.parametrize(("engine", "more", "changed"), [
    ("openems", [], None),
    ("openems", ["--eps-r", "3"], {"eps_r": 3.0}), ("openems", ["--bare"], {"bare": True}),
    ("openems", ["--ring-down-db", "-32"], {"ring_down_db": -32.0}),
    ("emerge", ["--cable-mm", "250"], {"cable_mm": 250.0})])
def test_a_row_says_what_was_solved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                    engine: str, more: list[str], changed: dict | None) -> None:
    drawn, solved = {}, {}
    real = bench.construct_antenna
    done = {"ok": True, "freq_hz": np.linspace(7e8, 1e9, 31), "s11": np.full(31, 0.5 + 0j)}
    monkeypatch.setattr(bench, "construct_antenna",
                        lambda *a, **k: (drawn.update(k["drawing"]), real(*a, **k))[1])
    monkeypatch.setattr(bench, "by_openems", lambda *a, **k: (solved.update(k), done)[1])
    monkeypatch.setattr(bench, "by_emerge",
                        lambda b, p, e, bodies: (solved.update(bodies=bodies), done)[1])
    rows = tmp_path / "not" / "there" / "rows.jsonl"          # made before the solve, not after
    label = ["--label", "study"] if more else []
    assert bench.main(["--rows", str(rows), "solve", "--antenna", "dn023", "--engine", engine,
                       "--cases", "L6=9", *more, *label]) == 0
    assert json.loads(rows.read_text()).get("settings") == changed
    changed = changed or {}
    assert drawn["substrate"]["eps_r"] == changed.get("eps_r", 4.5)
    assert (drawn["substrate"]["coverlay"] is None) is changed.get("bare", False)
    assert bool(solved["bodies"]) is ("cable_mm" in changed)
    if engine == "openems":
        assert solved["end_criteria"] == pytest.approx(
            10 ** (changed.get("ring_down_db", -50.0) / 10))


def test_a_refused_solve_leaves_a_row_that_says_so(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bench, "by_openems", lambda *a, **k: {"ok": False, "error": "over 0 dB"})
    rows = tmp_path / "rows.jsonl"
    assert bench.main(["--rows", str(rows), "solve", "--antenna", "dn023", "--engine", "openems",
                       "--cases", "L6=9"]) == 1
    assert json.loads(rows.read_text())["error"] == "over 0 dB"


def test_a_stopped_study_is_recovered_as_what_it_was(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def stopped(board: Path, entry: dict, work: str, **_: object) -> dict:
        Path(work).mkdir()
        _record(Path(work))
        raise KeyboardInterrupt

    monkeypatch.setattr(bench, "by_openems", stopped)
    rows, kept = tmp_path / "rows.jsonl", tmp_path / "keep"
    with pytest.raises(KeyboardInterrupt):
        bench.main(["--rows", str(rows), "solve", "--antenna", "dn023", "--engine", "openems",
                    "--cases", "L6=9", "--eps-r", "3", "--label", "eps3", "--keep", str(kept)])

    def recover(case: str, label: str) -> int:
        return bench.main(["--rows", str(rows), "recover", "--antenna", "dn023", "--case", case,
                           "--label", label, "--sim-dir", str(kept / "dn023_L6_9_eps3")])

    assert recover("L6=9", "baseline") == 2                   # it would read as a judged row
    assert recover("L6=11", "eps3") == 2
    assert recover("L6=99", "eps3") == 2
    assert not rows.read_text()
    assert recover("L6=9", "eps3") == 0
    row = json.loads(rows.read_text())
    assert (row["label"], row["settings"]) == ("eps3", {"eps_r": 3.0})
    assert "provenance" not in row
    _record(kept / "dn023_L6_9_eps3", passive=False)
    assert recover("L6=9", "eps3") == 1
    assert len(rows.read_text().splitlines()) == 1


def test_a_record_without_a_note_says_who_named_it(tmp_path: Path) -> None:
    rows, kept = tmp_path / "rows.jsonl", tmp_path / "sim"
    kept.mkdir()
    _record(kept)
    assert bench.main(["--rows", str(rows), "recover", "--antenna", "dn023", "--case", "L6=9",
                       "--label", "baseline", "--sim-dir", str(kept)]) == 0
    assert json.loads(rows.read_text())["provenance"] == "command line"


def test_every_recorded_row_stopped_early_says_so() -> None:
    rows = [r for r in map(json.loads, (bench.HOME / "predicted.jsonl").read_text().splitlines())
            if r["engine"] == bench.JUDGED]
    short = [r for r in rows if (r.get("settings") or {}).get("ring_down_db") == -32.0]
    assert len(short) == 5
    # What reads as cut off and is not marked: the two the job's time limit stopped.
    assert [(r["antenna"], r["case"], r["provenance"]) for r in rows if r not in short
            and r["health"]["final_energy_db"] > -49] == [
        ("dn023", "L6=9", "command line"), ("cc2430db", "as built", "command line")]


def test_every_recorded_cable_can_be_drawn_again() -> None:
    rows = [json.loads(line) for line in (bench.HOME / "predicted.jsonl").read_text().splitlines()]
    with_cable = {r["antenna"] for r in rows if "cable" in r["label"]}
    assert with_cable == {"dn023", "cc2430db", "cc2430db_feed_point"}
    for name in with_cable:
        assert bench.cable(DOC["antennas"][name], {"at": [20.0, 30.0]}, 200.0)[0]["name"] == "cable"

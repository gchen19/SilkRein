"""``analyze.py`` on synthetic Touchstone data, passing and failing.

    python -m pytest experiments/antenna_hw_validation_644/test_analyze.py

The measurement is simulated forward: an antenna at the gate's port plane, 5 mm of
line to the calibration plane, and a lossy, mismatched cable and launch in front of
both the antennas and the standards. The line and the standards in that model are
built here from circuit theory, not with ``analyze.py``'s functions.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pytest

import analyze

F = np.arange(1.3e9, 3.6e9 + 1, 2e6)
F_RES = {"A": 2.44e9, "B": 2.59e9, "C": 2.75e9}
SESSIONS = (1, 2, 3)
BETA = 2 * np.pi * F * np.sqrt(3.36) / 299792458.0
ALPHA = 0.85 * F / 2.44e9
W = 2j * np.pi * F


def antenna(f_res: float, q: float = 8.0) -> np.ndarray:
    """A resonator matched at ``f_res``: -10 dB over about 8 %."""
    z = 1.05 + 1j * q * (F / f_res - f_res / F)
    return (z - 1) / (z + 1)


def line(length_m: float) -> np.ndarray:
    """ABCD matrix of a 50 ohm line, one per frequency."""
    g = (ALPHA + 1j * BETA) * length_m
    return np.array([[np.cosh(g), 50 * np.sinh(g)], [np.sinh(g) / 50, np.cosh(g)]])


def shunt_c(c: float) -> np.ndarray:
    one = np.ones_like(W)
    return np.array([[one, 0 * W], [W * c, one]])


def through(chain: list, z_load: np.ndarray) -> np.ndarray:
    """Reflection in 50 ohm of ``z_load`` behind a chain of two-ports."""
    v, i = z_load.astype(complex), np.ones_like(W)
    for m in reversed(chain):
        v, i = m[0, 0] * v + m[0, 1] * i, m[1, 0] * v + m[1, 1] * i
    return (v - 50 * i) / (v + 50 * i)


def impedance(gamma: np.ndarray) -> np.ndarray:
    return 50 * (1 + gamma) / (1 - gamma)


def write_s1p(path: Path, s: np.ndarray, form: str = "RI", f: np.ndarray = F) -> None:
    a, b = {"RI": (s.real, s.imag), "MA": (np.abs(s), np.degrees(np.angle(s))),
            "DB": (20 * np.log10(np.abs(s)), np.degrees(np.angle(s)))}[form]
    rows = [f"{x / 1e6:.6f} {p:.9f} {q:.9f}" for x, p, q in zip(f, a, b, strict=True)]
    path.write_text("\n".join([f"! synthetic {path.name}", f"# MHz S {form} R 50", *rows]) + "\n")


def campaign(data: Path, f_res: dict = F_RES, *, noise: float = 5e-4, form: str = "RI",
             units: int = 3, sessions=SESSIONS, drift: float = 0.0) -> None:
    rng = np.random.default_rng(644)
    data.mkdir(exist_ok=True)

    def save(name, chain, z):
        s = through(chain, z)
        s = s + noise * (rng.normal(size=F.size) + 1j * rng.normal(size=F.size))
        write_s1p(data / f"{name}.s1p", s, form)

    for n in sessions:
        front = [line(0.004 * n), shunt_c(0.25e-12), line(0.0015), shunt_c(0.15e-12)]
        to_cal = [*front, line(5e-3)]
        open_z = 1 / (1j * np.tan(BETA * 0.31e-3) / 50)
        std = {"OPEN": open_z, "SHORT": W * 0.10e-9, "LOAD": 50 + W * 0.35e-9}
        for k, z in std.items():
            save(f"S{n}_CAL-{k}", to_cal, z)
        for d, f0 in f_res.items():
            for u in range(1, units + 1):
                shift = 1 + 0.004 * (u - 2) + 0.001 * (n - 2)
                save(f"S{n}_{d}-{u:02d}", front, impedance(antenna(f0 * shift)))
        moved = [line(drift), *to_cal] if drift else to_cal
        for k in ("OPEN", "LOAD"):
            save(f"S{n}_CHK-{k}", moved, std[k])
    rows = [f"{d}-{u:02d},yes,0.2," for d in "ABC" for u in range(1, units + 1)]
    (data / "units.csv").write_text("\n".join(["unit,visual_ok,dc_ohm,note", *rows]) + "\n")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A frozen experiment whose predictions are the synthetic antennas."""
    root = tmp_path / "exp"
    root.mkdir()
    designs = {}
    for d, name in analyze.DESIGNS.items():
        got = analyze.read_sweep(F, antenna(F_RES[d]))
        row = {"resonance_hz": got["f_res_hz"], "in_band_max_db": got["worst_db"],
               "bandwidth_hz": got["bw_hz"], "passed": got["worst_db"] <= -10}
        designs[name] = {**row, "as_ordered": row}
    (root / "predictions.json").write_text(json.dumps({"designs": designs}))
    (root / "board.kicad_pcb").write_text("a board\n")
    files = {n: analyze.sha256(root / n) for n in ("predictions.json", "board.kicad_pcb")}
    (root / "frozen.json").write_text(json.dumps({"files": files}))
    assert [v["passed"] for v in designs.values()] == [True, False, False]
    return root


def run(root: Path, data: Path) -> tuple[int, str]:
    code = analyze.main([str(data), "--root", str(root)])
    results = root / "RESULTS.md"
    return code, results.read_text() if results.exists() else ""


# --- a campaign that agrees ---------------------------------------------------

@pytest.mark.parametrize("form", ["RI", "MA", "DB"])
def test_agreement_is_supported(root, tmp_path, form):
    campaign(tmp_path / "m", form=form)
    code, text = run(root, tmp_path / "m")
    assert code == 0
    assert "**SUPPORTED**" in text
    for unit in ("A-01", "B-02", "C-03"):
        assert f"| {unit} | 3 |" in text
    assert text.count("_A-01.s1p | yes") == 3


def test_reference_plane_shift_recovers_the_antenna(root, tmp_path):
    campaign(tmp_path / "m", noise=1e-7)
    sweeps, _, problems = analyze.load(tmp_path / "m")
    assert not problems
    box, session = analyze.session_box(sweeps, 1, 1.0)
    assert session["valid"]
    f, m = sweeps["S1_C-02"]
    got = analyze.at_port_plane(f, analyze.at_cal_plane(box, m))
    want = antenna(F_RES["C"] * 0.999)[(F >= 1.8e9) & (F <= 3.4e9)]
    assert np.max(np.abs(got - want)) < 2e-3
    assert np.max(np.abs(m - want)) > 0.3          # the raw trace is nowhere near it


# --- campaigns that do not ----------------------------------------------------

def test_shifted_resonance_is_not_supported(root, tmp_path):
    campaign(tmp_path / "m", {"A": 2.44e9, "B": 2.59e9 * 1.06, "C": 2.75e9 * 1.06})
    code, text = run(root, tmp_path / "m")
    assert code == 1
    assert "**NOT SUPPORTED**" in text
    assert "3 of 3" in text                         # the verdicts are right; the error is not
    assert "+6." in text


def test_wrong_verdict_is_not_supported(root, tmp_path):
    # B lands 2.7 % low: inside the resonance limit, but now it covers the band.
    campaign(tmp_path / "m", {**F_RES, "B": 2.48e9})
    code, text = run(root, tmp_path / "m")
    assert code == 1
    assert "| gate verdict right on all three designs | 2 of 3 | 3 of 3 | no |" in text


def test_no_dip_is_an_infinite_miss_not_a_dropped_unit(root, tmp_path):
    campaign(tmp_path / "m")
    result = {}
    for flat in (("A",), ("A", "B")):
        for d in flat:
            for n in SESSIONS:
                for u in (1, 2, 3):
                    s = through([line(0.004 * n), shunt_c(0.25e-12), line(0.0015), shunt_c(0.15e-12)],
                                impedance(np.full(F.size, 0.9 - 0.001 * u - 0.01 * "ABC".index(d) + 0.1j)))
                    write_s1p(tmp_path / "m" / f"S{n}_{d}-{u:02d}.s1p", s)
        result[len(flat)] = run(root, tmp_path / "m")
    assert result[1][0] == result[2][0] == 1
    assert "no dip" in result[1][1]
    assert "| median absolute resonance error, all primary units | no dip % |" in result[2][1]


# --- data sets that cannot be graded ------------------------------------------

def test_missing_connection_is_incomplete(root, tmp_path):
    campaign(tmp_path / "m")
    (tmp_path / "m" / "S2_B-03.s1p").unlink()
    code, text = run(root, tmp_path / "m")
    assert code == 2
    assert "S2_B-03.s1p" in text


def test_missing_unit_is_incomplete(root, tmp_path):
    campaign(tmp_path / "m")
    for p in (tmp_path / "m").glob("S*_C-03.s1p"):
        p.unlink()
    table = tmp_path / "m" / "units.csv"
    table.write_text(table.read_text().replace("C-03,yes,0.2,\n", ""))
    code, text = run(root, tmp_path / "m")
    assert code == 2
    assert "design C: 2 valid units, 3 needed" in text


@pytest.mark.parametrize(("damage", "why"), [
    (lambda t: t.replace("# MHz S RI R 50", "# MHz S RI R 75"), "not 50"),
    (lambda t: t.replace("# MHz S RI R 50", "# MHz Z RI R 50"), "option line"),
    (lambda t: t.replace("# MHz S RI R 50\n", ""), "before an option line"),
    (lambda t: "\n".join(t.splitlines()[:600]) + "\n", "does not cover"),
    (lambda t: t[:20000] + " garbage\n", "not numeric"),
    (lambda t: t[:t.rindex(" ")] + "\n", "three finite numbers"),
    (lambda t: t.replace("\n2000.000000 ", "\n1000.000000 "), "do not increase"),
    (lambda t: t.replace("\n2000.000000 ", "\n2000.000000 nan "), "three finite numbers"),
    (lambda t: "\n".join(t.splitlines()[:300] + t.splitlines()[310:]) + "\n", "step above"),
    (lambda t: "", "no data"),
])
def test_malformed_file_is_incomplete_and_named(root, tmp_path, damage, why):
    campaign(tmp_path / "m")
    path = tmp_path / "m" / "S1_A-02.s1p"
    path.write_text(damage(path.read_text()))
    code, text = run(root, tmp_path / "m")
    assert code == 2
    assert "S1_A-02.s1p: " in text
    assert why in text


def test_copied_and_misnamed_files_are_caught(root, tmp_path):
    campaign(tmp_path / "m")
    shutil.copy(tmp_path / "m" / "S1_A-01.s1p", tmp_path / "m" / "S1_A-02.s1p")
    write_s1p(tmp_path / "m" / "a tuned board.s1p", antenna(2.44e9))
    code, text = run(root, tmp_path / "m")
    assert code == 2
    assert "S1_A-02.s1p: the same data as S1_A-01.s1p" in text
    assert "a tuned board.s1p: not a file name" in text


def test_drifted_session_is_replaced_by_the_next_and_still_reported(root, tmp_path):
    campaign(tmp_path / "m")
    campaign(tmp_path / "m", sessions=(2,), drift=0.004)
    code, text = run(root, tmp_path / "m")
    assert code == 2
    assert "2 valid sessions, 3 needed" in text
    campaign(tmp_path / "m", sessions=(4,))
    code, text = run(root, tmp_path / "m")
    assert code == 0
    assert "S2_A-01.s1p | no |" in text
    assert "S4_A-01.s1p | yes |" in text


def test_swapped_standards_do_not_calibrate(root, tmp_path):
    campaign(tmp_path / "m")
    a, b = (tmp_path / "m" / f"S3_CAL-{k}.s1p" for k in ("OPEN", "SHORT"))
    x, y = a.read_text(), b.read_text()
    a.write_text(y)
    b.write_text(x)
    assert run(root, tmp_path / "m")[0] == 2


def test_defective_unit_is_replaced_by_the_spare_and_reported(root, tmp_path):
    campaign(tmp_path / "m", units=4)
    table = tmp_path / "m" / "units.csv"
    table.write_text(table.read_text().replace("A-02,yes,0.2,", "A-02,yes,5000,open joint at J1"))
    code, text = run(root, tmp_path / "m")
    assert code == 0
    assert "| A-02 | yes | 5000 | **no** | open joint at J1 |" in text
    assert "S1_A-04.s1p | yes |" in text
    assert "S1_A-02.s1p | no |" in text


# --- the freeze ---------------------------------------------------------------

@pytest.mark.parametrize("name", ["predictions.json", "board.kicad_pcb"])
def test_refuses_when_a_frozen_file_changed(root, tmp_path, capsys, name):
    campaign(tmp_path / "m")
    (root / name).write_text((root / name).read_text() + " ")
    code, text = run(root, tmp_path / "m")
    assert code == 3
    assert not text
    assert f"{name}: changed" in capsys.readouterr().err
    assert analyze.main(["--check", "--root", str(root)]) == 3
    (root / name).unlink()
    assert run(root, tmp_path / "m")[0] == 3


def test_check_alone_reads_no_data(root, capsys):
    assert analyze.main(["--check", "--root", str(root)]) == 0
    assert capsys.readouterr().out.startswith("ok")


# --- the resonance rule -------------------------------------------------------

def test_ripple_on_the_flank_is_not_a_dip():
    s = 20 * np.log10(np.abs(antenna(2.75e9)))
    ripple = s + 0.6 * np.sin(2 * np.pi * F / 30e6)
    assert abs(analyze.resonance(F, ripple) - 2.75e9) < 12e6


RAW = sorted((analyze.HERE / "predictions" / "raw").glob("*.json"))


@pytest.mark.skipif(not RAW, reason="no gate run recorded yet")
@pytest.mark.parametrize("path", RAW, ids=lambda p: p.stem)
def test_reads_the_gates_own_sweep_as_the_gate_did(path):
    run_ = json.loads(path.read_text())
    z, v = run_["zin"]["antennas"]["AE1"], run_["verdict"]
    f = np.array(z["freq_hz"])
    zin = np.array(z["re"]) + 1j * np.array(z["im"])
    keep = (f >= analyze.WINDOW_HZ[0]) & (f <= analyze.WINDOW_HZ[1])
    got = analyze.read_sweep(f[keep], ((zin - 50) / (zin + 50))[keep])
    assert v["resonance"]["kind"] == "s11_minimum"
    assert got["f_res_hz"] == pytest.approx(v["resonance"]["f_hz"], abs=1.0)
    assert got["worst_db"] == pytest.approx(v["s11"]["in_band_max_db"], abs=0.006)
    # What is graded on a measured board is the band; the gate also has static rules
    # and a +-5 % resonance window, which a nominal run must not be the one to trip.
    if path.stem.endswith("__nominal"):
        assert (got["worst_db"] <= -10) == v["passed"]

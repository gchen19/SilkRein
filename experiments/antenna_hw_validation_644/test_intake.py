"""``intake.py`` with a simulated operator, careful and careless.

    python -m pytest experiments/antenna_hw_validation_644/test_intake.py
"""
from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path

import analyze
import intake
import numpy as np
import pytest
from test_analyze import F, antenna, campaign, write_s1p
from test_analyze import root as root  # noqa: PLC0414 - a fixture

ANSWERS = {"date": "2027-01-10", "warm_up_min": "45", "radios_off": "yes", "fixture_marks": "yes"}


class Bench:
    """Answers the prompts and exports ``source/<file asked for>`` under a name the VNA made up."""

    def __init__(self, source: Path, inbox: Path, slips: dict | None = None):
        self.source, self.inbox, self.slips = source, inbox, dict(slips or {})
        self.typed = self.count = 0
        self.stem = ""
        self.pigtail = "P1"
        inbox.mkdir(exist_ok=True)

    def export(self, stem: str, name: str = "") -> None:
        self.count += 1
        shutil.copyfile(self.source / f"{stem}.s1p", self.inbox / (name or f"VNA_{self.count:04d}.S1P"))

    def __call__(self, prompt: str) -> str:
        assert self.count < 60, f"stuck at {self.stem}"
        if "type what you connected" in prompt:
            right = prompt.partition("(")[2].rpartition(")")[0]
            return self.slips.pop(("type", right), right)
        if "file this sweep as the result" in prompt:
            return "yes"
        if "export it" in prompt:
            slip = self.slips.pop(("export", self.stem), None)
            if slip:
                return slip(self) or ""
            self.export(self.stem)
            return ""
        key = next(k for k, q in intake.ASK.items() if prompt.startswith(q))
        return self.pigtail if key == "pigtail" else ANSWERS.get(key, "x")


@pytest.fixture
def lab(tmp_path, monkeypatch):
    """``(bench, data folder, function that runs a session)``."""
    source, data = tmp_path / "truth", tmp_path / "m"
    campaign(source)
    f, s = analyze.read_s1p(source / "S1_A-01.s1p")
    assert f.size
    write_s1p(source / "S1_A-01_touch.s1p", antenna(2.43e9))
    for n in (1, 2, 3):
        write_s1p(source / f"S{n}_CAL-THRU.s1p", 0.5 * antenna(2.0e9 + n * 1e7))
    data.mkdir()
    shutil.copy(source / "units.csv", data)
    bench = Bench(source, tmp_path / "inbox")
    real = intake.file_one

    def spy(stem, *rest):
        bench.stem = stem
        real(stem, *rest)
    monkeypatch.setattr(intake, "file_one", spy)
    monkeypatch.setattr("builtins.input", bench)

    def go(n: int = 1) -> int:
        bench.pigtail = f"P{n}"
        return intake.main(["--data", str(data), "session", str(n), "--inbox", str(bench.inbox)])
    return bench, data, go


def test_order_is_the_protocols():
    text = (analyze.HERE / "PROTOCOL.md").read_text()
    for n, order in intake.ORDER.items():
        assert f"| S{n} | {order} |" in text


def test_whole_campaign_reaches_the_analysis_unchanged(lab, root):
    bench, data, go = lab
    assert [go(n) for n in (1, 2, 3)] == [0, 0, 0]
    for path in data.glob("*.s1p"):
        assert path.read_bytes() == (bench.source / path.name).read_bytes()
    assert analyze.main([str(data), "--root", str(root)]) == 0
    rows = list(csv.DictReader((data / "log" / "S1.csv").open()))
    assert len(rows) == 16
    assert rows[0]["exported_as"] == "VNA_0001.S1P"
    assert rows[4]["file"] == "S1_A-02.s1p"
    assert rows[4]["sha256"] == analyze.sha256(data / "S1_A-02.s1p")


def test_nothing_is_said_about_the_result(lab, capsys):
    lab[2]()
    said = capsys.readouterr().out.lower()
    assert "filed as" in said
    for word in ("ghz", "db", "resonance", "dip", "pass", "predict"):
        assert word not in said


def test_wrong_board_is_not_filed(lab, capsys):
    bench, data, go = lab
    bench.slips[("type", "A-02")] = "A-03"
    assert go() == 0
    assert "not the board for this step" in capsys.readouterr().out
    assert (data / "S1_A-02.s1p").read_bytes() == (bench.source / "S1_A-02.s1p").read_bytes()


def save(bench, s, f=F):
    bench.count += 1
    write_s1p(bench.inbox / f"VNA_{bench.count:04d}.s1p", s, f=f)


SLIPS = {
    "nothing exported": ("S1_A-02", lambda b: None, "found 0"),
    "two exported": ("S1_A-02", lambda b: [b.export("S1_A-02"), b.export("S1_A-03")] and "", "found 2"),
    "stale sweep": ("S1_C-03", lambda b: b.export("S1_A-02"), "still the sweep of S1_A-02"),
    "wrong socket": ("S1_CAL-LOAD", lambda b: b.export("S1_CHK-OPEN"), "not look like the LOAD"),
    "open as short": ("S1_CAL-SHORT", lambda b: b.export("S1_CHK-OPEN"), "look alike"),
    "load as open": ("S1_CAL-OPEN", lambda b: b.export("S1_CAL-LOAD"), "not look like an OPEN"),
    "settings changed": ("S1_A-02", lambda b: save(b, antenna(2.4e9)[::2], F[::2]), "frequency points"),
    "short sweep": ("S1_A-02", lambda b: save(b, antenna(2.4e9)[:900], F[:900]), "does not cover"),
}


@pytest.mark.parametrize("slip", SLIPS)
def test_slip_is_refused_and_the_step_repeated(lab, capsys, slip):
    bench, data, go = lab
    stem, act, says = SLIPS[slip]
    bench.slips[("export", stem)] = act
    assert go() == 0
    assert says in capsys.readouterr().out
    assert (data / f"{stem}.s1p").read_bytes() == (bench.source / f"{stem}.s1p").read_bytes()


def test_export_over_an_old_name_counts(lab):
    bench, data, go = lab
    bench.slips[("export", "S1_CAL-OPEN")] = lambda b: b.export("S1_CAL-OPEN", "same.s1p")
    bench.slips[("export", "S1_CAL-SHORT")] = lambda b: b.export("S1_CAL-SHORT", "same.s1p")
    assert go() == 0
    assert (data / "S1_CAL-SHORT.s1p").read_bytes() == (bench.source / "S1_CAL-SHORT.s1p").read_bytes()


@pytest.mark.parametrize("note", ["r plug not flat", "r", "R", "r: loose", "r+loose"])
def test_bad_joint_is_kept_and_reconnected_once(lab, note):
    bench, data, go = lab
    bench.slips[("export", "S1_B-02")] = lambda b: [save(b, antenna(2.3e9))] and note
    assert go() == 0
    assert (data / "S1_B-02_reject1.s1p").is_file()
    assert (data / "S1_B-02.s1p").read_bytes() == (bench.source / "S1_B-02.s1p").read_bytes()


def test_radio_spike_warns_but_is_filed(lab, capsys):
    bench, _, go = lab
    s = antenna(2.45e9).copy()
    s[570] += 0.2
    bench.slips[("export", "S1_A-02")] = lambda b: save(b, s)
    assert go() == 0
    assert capsys.readouterr().out.count("has a spike") == 1


def splice(b):
    """An export taken while the sweep was at row 700: the rest is still the last board."""
    old, new = (analyze.read_s1p(b.source / f"S1_{u}.s1p") for u in ("A-02", "C-03"))
    write_s1p(b.inbox / "half.s1p", np.where(np.arange(old[0].size) < 700, new[1], old[1]), f=old[0])


def test_half_a_new_sweep_is_refused(lab, capsys):
    bench, data, go = lab
    # the splice is on the analysis window's points, so file the board before it that way too
    f, s = analyze.read_s1p(bench.source / "S1_A-02.s1p")
    for path in bench.source.glob("S1_*.s1p"):
        g, t = analyze.read_s1p(path)
        write_s1p(path, t, f=g)
    write_s1p(bench.source / "S1_A-02.s1p", s, f=f)
    bench.slips[("export", "S1_C-03")] = splice
    assert go() == 0
    assert "still the sweep of S1_A-02" in capsys.readouterr().out
    assert (data / "S1_C-03.s1p").read_bytes() == (bench.source / "S1_C-03.s1p").read_bytes()


def test_ordinary_noise_gives_no_warning(lab, capsys):
    bench, _, go = lab
    rng = np.random.default_rng(3)
    for path in bench.source.glob("S1_*.s1p"):
        f, s = analyze.read_s1p(path)
        write_s1p(path, s + 0.007 * (rng.normal(size=f.size) + 1j * rng.normal(size=f.size)), f=f)
    assert go() == 0
    assert "warning" not in capsys.readouterr().out


def test_swapped_calibration_says_how_to_go_on(lab):
    bench, _, go = lab
    bench.slips[("export", "S1_CAL-OPEN")] = lambda b: b.export("S1_CAL-SHORT")
    bench.slips[("export", "S1_CAL-SHORT")] = lambda b: b.export("S1_CAL-OPEN")
    said = []
    bench.slips[("export", "S1_CHK-OPEN")] = lambda b: said.append(intake.problem(
        bench.source / "S1_CHK-OPEN.s1p", "S1_CHK-OPEN", lab[1])[0]) or (_ for _ in ()).throw(SystemExit)
    with pytest.raises(SystemExit):
        go()
    assert "those two were swapped" in said[0]


def test_failed_end_check_is_told_without_a_result(lab, capsys):
    bench, data, go = lab
    campaign(bench.source, drift=4e-3)
    write_s1p(bench.source / "S1_A-01_touch.s1p", antenna(2.43e9))
    assert go() == 0
    assert "check FAILED" in capsys.readouterr().out
    assert intake.main(["--data", str(data), "status"]) == 0
    assert "check FAILED" in capsys.readouterr().out
    assert not list(data.rglob("RESULTS.md"))


def test_a_replacement_session_is_listed(lab, capsys):
    bench, data, go = lab
    for path in bench.source.glob("S1_*.s1p"):
        if "touch" not in path.name:
            f, s = analyze.read_s1p(path)
            write_s1p(path.with_name(path.name.replace("S1_", "S4_")), s, f=f)
    assert go(4) == 0
    capsys.readouterr()
    intake.main(["--data", str(data), "status"])
    assert "session 4: 15 of 15 filed; its end check held" in capsys.readouterr().out


def test_no_return_to_an_old_session(lab):
    bench, data, go = lab
    bench.slips[("type", "C-01")] = "quit"
    with pytest.raises(SystemExit):
        go()
    log = data / "log" / "S1.csv"
    log.write_text(log.read_text().replace(log.read_text().splitlines()[-1][:10], "2026-01-01"))
    with pytest.raises(SystemExit, match="was interrupted"):
        go()


@pytest.mark.parametrize("row", ["A-01,y,0.2,", "A-1,yes,0.2,", "A-01,no,OL,", "A-01,yes,,", "A-02,yes,0.2,"])
def test_units_typo_is_reported_not_swapped(lab, row):
    table = lab[1] / "units.csv"
    table.write_text(table.read_text().replace("A-01,yes,0.2,", row) + "A-04,yes,0.2,\n")
    with pytest.raises(SystemExit, match="correct units.csv first"):
        lab[2]()


def test_stop_and_go_on(lab, capsys):
    bench, data, go = lab
    bench.slips[("type", "C-01")] = "quit"
    with pytest.raises(SystemExit):
        go()
    done = len(list(data.glob("*.s1p")))
    assert 0 < done < 16
    intake.main(["--data", str(data), "status"])
    assert "next S1_C-01" in capsys.readouterr().out
    assert go() == 0
    assert bench.count == 16


@pytest.mark.parametrize(("key", "value"), [("warm_up_min", "10"), ("warm_up_min", "ages"), ("radios_off", "no"),
                                            ("fixture_marks", "no")])
def test_session_does_not_start_on_a_bad_bench(lab, monkeypatch, key, value):
    monkeypatch.setitem(ANSWERS, key, value)
    with pytest.raises(SystemExit, match="not started"):
        lab[2]()
    assert not (lab[1] / "log").exists()


def test_pigtail_is_not_used_twice(lab):
    bench, data, go = lab
    go(1)
    (data / "log" / "S1.json").write_text(json.dumps({"pigtail": "P2"}))
    with pytest.raises(SystemExit, match="used before"):
        go(2)


def test_spare_takes_the_place_of_a_bad_board(tmp_path):
    table = tmp_path / "units.csv"
    rows = [f"{d}-0{u},{'no' if (d, u) == ('A', 1) else 'yes'},{5 if (d, u) == ('C', 3) else 0.2}," for d in "ABC" for u in range(1, 6)]
    table.write_text("\n".join(["unit,visual_ok,dc_ohm,note", *rows]) + "\n")
    swaps = intake.primary_swaps(table)
    assert swaps == {"A-01": "A-04", "C-03": "C-04"}
    stems = [s for s, *_ in intake.steps(1, swaps)]
    assert stems[4:15] == ["S1_A-02", "S1_C-04", "S1_A-03", "S1_C-01", "S1_B-02", "S1_A-04", "S1_A-04_touch",
                           "S1_B-01", "S1_B-03", "S1_C-02", "S1_CHK-OPEN"]
    assert all(analyze.NAME.fullmatch(f"{s}.s1p") for s in stems)


# --- the rehearsal -----------------------------------------------------------------------------

def bench_run(folder: Path, dips: dict | None = None, lift: dict | None = None) -> int:
    folder.mkdir()
    rng = np.random.default_rng(1)
    for i, n in enumerate([*intake.REPEATS, *intake.TESTS]):
        s = antenna((dips or {}).get(n, 2.45e9 + 1e6 * (i % 3))) + (lift or {}).get(n, 0)
        write_s1p(folder / f"{n}.s1p", s + 5e-4 * rng.normal(size=F.size))
    return intake.rehearse(folder)


def test_rehearsal_steady_bench_is_ready(tmp_path, capsys):
    assert bench_run(tmp_path / "r") == 0
    assert "\nREADY" in capsys.readouterr().out


@pytest.mark.parametrize("name", ["R3", *intake.TESTS])
def test_rehearsal_finds_the_condition_that_moves_the_antenna(tmp_path, capsys, name):
    assert bench_run(tmp_path / "r", {name: 2.45e9 * 1.01}) == 1
    text = capsys.readouterr().out
    assert "NOT READY" in text
    assert [line.split()[0] for line in text.splitlines() if "TOO MUCH" in line] == [name]


def test_rehearsal_sees_a_level_change_without_a_shift(tmp_path):
    assert bench_run(tmp_path / "r", lift={"PERSON": 0.08}) == 1


def test_rehearsal_needs_every_file_and_no_copies(tmp_path):
    folder = tmp_path / "r"
    bench_run(folder)
    shutil.copy(folder / "R1.s1p", folder / "HOLD.s1p")
    assert intake.rehearse(folder) == 2
    (folder / "END.s1p").unlink()
    assert intake.rehearse(folder) == 2

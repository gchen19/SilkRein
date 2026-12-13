"""SR-2108 — the per-PR judge pass: compose_pairs.py seals the side assignment and makes identical
controls; judge_report.py unseals it and tallies head vs base, failing when a control drew a
preference.
No KiCad, no API: PNGs are synthetic and ballots are written by hand.
"""

import importlib.util
import json
from pathlib import Path

import pytest
from PIL import Image

HARNESS = Path(__file__).resolve().parents[2] / "experiments" / "authoring_ab_1792" / "harness"


def load_module(name):
    spec = importlib.util.spec_from_file_location(name + "_2108", HARNESS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


compose_pairs, judge_report, judge_api = (
    load_module(n) for n in ("compose_pairs", "judge_report", "judge_api")
)


@pytest.fixture
def arms(tmp_path):
    for arm, colour in (("base", "red"), ("head", "blue")):
        d = tmp_path / arm
        d.mkdir()
        for fx in ("ams1117", "adp5052", "bias_string"):
            Image.new("RGB", (300, 200), colour).save(d / f"{fx}.png")
    return tmp_path


def test_compose_seals_sides_and_makes_identical_controls(arms):
    out = arms / "pairs"
    compose_pairs.main(
        [
            str(out),
            "--modality",
            "schematic",
            "--no-salience-floor",  # SR-3584: solid-colour stand-ins have no visible difference
            "--controls",
            "2",
            "--seed",
            "7",
            f"base={arms / 'base'}",
            f"head={arms / 'head'}",
        ]
    )
    key = json.loads((out / "key.json").read_text())
    manifest = json.loads((out / "batch1" / "manifest.json").read_text())
    assert len(key) == 5 and set(manifest) == set(key)
    assert sum(k["control"] for k in key.values()) == 2
    assert all(k["left"] == k["right"] for k in key.values() if k["control"])
    scored = [k for k in key.values() if not k["control"]]
    assert sorted(k["fixture"] for k in scored) == ["adp5052", "ams1117", "bias_string"]
    for pid, k in key.items():
        im = Image.open(out / "batch1" / f"{pid}.png").convert("RGB")
        _x0, x1 = judge_api.find_divider(im)
        left, right = im.getpixel((100, 150)), im.getpixel((x1 + 100, 150))
        colour = {"base": (255, 0, 0), "head": (0, 0, 255)}
        assert (left, right) == (colour[k["left"]], colour[k["right"]])
        # the mirrored image has the sides swapped
        m = Image.open(out / "batch1" / f"{pid}_m.png").convert("RGB")
        assert (m.getpixel((100, 150)), m.getpixel((x1 + 100, 150))) == (right, left)
    # both sides appear on both sides across the batch: the side is not the arm
    assert {k["left"] for k in scored} == {"base", "head"} or len(scored) < 2


def write_ballots(out, votes_by_judge):
    d = out / "batch1" / "judges"
    d.mkdir(parents=True, exist_ok=True)
    for j, votes in votes_by_judge.items():
        (d / f"{j}.json").write_text(json.dumps(votes))
        (d / f"{j}.reasons.json").write_text(
            json.dumps({p: f"{j} says {v}" for p, v in votes.items()})
        )


def test_report_tallies_head_vs_base_in_the_original_frame_and_flags_controls(arms, capsys):
    out = arms / "pairs"
    compose_pairs.main(
        [
            str(out),
            "--modality",
            "schematic",
            "--no-salience-floor",
            "--controls",
            "1",
            "--seed",
            "3",
            f"base={arms / 'base'}",
            f"head={arms / 'head'}",
        ]
    )
    key = json.loads((out / "key.json").read_text())
    head_side = {
        p: "LEFT" if k["left"] == "head" else "RIGHT" for p, k in key.items() if not k["control"]
    }
    flip = {"LEFT": "RIGHT", "RIGHT": "LEFT", "TIE": "TIE"}
    control = next(p for p, k in key.items() if k["control"])
    # j1 and the mirrored j2 both prefer head on every scored pair; j3 says TIE; controls all TIE
    votes = {
        "j1": {**head_side, control: "TIE"},
        "j2_mirrored": {**{p: flip[s] for p, s in head_side.items()}, control: "TIE"},
        "j3": dict.fromkeys(key, "TIE"),
    }
    write_ballots(out, votes)
    assert judge_report.main([str(out), "--head", "head"]) == 0
    text = capsys.readouterr().out
    assert "head wins 3, ties 0, base wins 0" in text
    assert "panel false preferences 0" in text
    # now a control draws a panel preference: the report fails
    votes["j1"][control] = "LEFT"
    votes["j2_mirrored"][control] = "RIGHT"  # the same side, seen mirrored
    write_ballots(out, votes)
    assert judge_report.main([str(out), "--head", "head"]) == 1
    text = capsys.readouterr().out
    assert "panel false preferences 1" in text and "j1 1, j2 1, j3 0" in text


def test_report_pools_runs_into_a_vote_split(arms, capsys):
    out = arms / "pairs"
    compose_pairs.main(
        [
            str(out),
            "--modality",
            "schematic",
            "--no-salience-floor",
            "--controls",
            "0",
            "--seed",
            "3",
            f"base={arms / 'base'}",
            f"head={arms / 'head'}",
        ]
    )
    key = json.loads((out / "key.json").read_text())
    head_side = {p: "LEFT" if k["left"] == "head" else "RIGHT" for p, k in key.items()}
    base_side = {p: {"LEFT": "RIGHT", "RIGHT": "LEFT"}[s] for p, s in head_side.items()}
    for i, votes in enumerate((head_side, head_side, base_side)):
        run = arms / f"run{i}"
        (run / "batch1").mkdir(parents=True)
        (run / "batch1" / "j1.json").write_text(json.dumps(votes))
    assert (
        judge_report.main(
            [str(out), "--head", "head", "--runs", *(str(arms / f"run{i}") for i in range(3))]
        )
        == 0
    )
    text = capsys.readouterr().out
    assert "head wins 3" in text and "3 ballots per judge per pair" in text

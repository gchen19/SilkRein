"""SR-2139 — anchor_breakdown.py reads the human anchor ballot against the judges' both-orders
votes and counts agree / tie-move / flip per judge, skipping the identical controls. Synthetic
ballots, no API, no KiCad."""

import importlib.util
import json
from pathlib import Path

HARNESS = Path(__file__).resolve().parents[2] / "experiments/authoring_ab_1792/harness"


def load(name):
    spec = importlib.util.spec_from_file_location(name, HARNESS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def write(d, name, obj):
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(json.dumps(obj))


def test_tallies_agree_tie_move_flip_and_skips_controls(tmp_path, monkeypatch):
    anchor = tmp_path / "anchor_human"
    write(
        anchor,
        "kit.json",
        {
            "order": ["p1", "p2", "p3", "c1"],
            "modality": {"p1": "schematic", "p2": "pcb", "p3": "pcb", "c1": "pcb"},
            "why": {
                "disagree_opus_vs_haiku": ["p1", "p2"],
                "panel_tie": ["p3"],
                "identical_controls": ["c1"],
            },
        },
    )
    write(
        anchor / "batch1", "j_human.json", {"p1": "LEFT", "p2": "TIE", "p3": "RIGHT", "c1": "TIE"}
    )
    write(anchor / "batch1", "j_human.reasons.json", {"p1": "clear", "p2": "both bad"})
    panel = tmp_path / "panel"
    # j1 (opus) in both orders: p1 LEFT (agree), p2 LEFT (tie-move), p3 LEFT (flip), c1 LEFT
    # (a control false preference — must not be tallied)
    write(panel / "batch1", "j1.json", {"p1": "LEFT", "p2": "LEFT", "p3": "LEFT", "c1": "LEFT"})
    write(
        panel / "batch1",
        "j1_mirrored.json",
        {"p1": "RIGHT", "p2": "RIGHT", "p3": "RIGHT", "c1": "RIGHT"},
    )
    monkeypatch.chdir(tmp_path)
    mod = load("anchor_breakdown")
    rows, tallies = mod.breakdown(str(anchor), str(panel))

    assert [r[2] for r in rows] == ["p1", "p2", "p3", "c1"]
    by_pair = {r[2]: r for r in rows}
    assert by_pair["p1"][4] == {"opus": "LEFT", "panel": "LEFT"}
    assert by_pair["p1"][5] == "clear" and by_pair["p3"][5] == ""
    assert by_pair["c1"][0] == "identical_controls"
    assert dict(tallies[("opus", "all")]) == {"agree": 1, "tie-move": 1, "flip": 1}
    assert dict(tallies[("opus", "schematic")]) == {"agree": 1}
    assert dict(tallies[("opus", "pcb")]) == {"tie-move": 1, "flip": 1}
    assert ("opus", "control") not in tallies and sum(tallies[("opus", "all")].values()) == 3


def test_main_prints_one_row_per_pair_and_a_tally_table(tmp_path, monkeypatch, capsys):
    anchor = tmp_path / "anchor_human"
    write(
        anchor,
        "kit.json",
        {"order": ["p1"], "modality": {"p1": "schematic"}, "why": {"agreed_sample": ["p1"]}},
    )
    write(anchor / "batch1", "j_human.json", {"p1": "TIE"})
    panel = tmp_path / "panel"
    write(panel / "batch1", "j3.json", {"p1": "TIE"})
    write(panel / "batch1", "j3_mirrored.json", {"p1": "TIE"})
    monkeypatch.chdir(tmp_path)
    load("anchor_breakdown").main([str(anchor), str(panel)])
    out = capsys.readouterr().out
    assert "| agreed_sample | schematic | p1 | **TIE** | TIE | TIE |" in out
    assert "| fable | all | 1 | 0 | 0 | 1 |" in out

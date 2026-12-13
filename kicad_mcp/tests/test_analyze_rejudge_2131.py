"""SR-2131 — analyze_rejudge.py reads a round's in-session ballots and its D1 re-judge and counts
agreement, TIE moves, flips and changed finals (veto kept) in the original frame. Synthetic
round, no API, no KiCad."""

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


def test_counts_agreement_tie_moves_flips_and_finals(tmp_path, monkeypatch, capsys):
    j = tmp_path / "judging/rx"
    key = {
        "p1": {
            "circuit": "c",
            "modality": "schematic",
            "left": "A",
            "right": "E",
            "control": False,
        },
        "p2": {"circuit": "c", "modality": "pcb", "left": "E", "right": "A", "control": False},
        "p3": {"circuit": "c", "modality": "pcb", "left": "A", "right": "E", "control": False},
        "p4": {"circuit": "c", "modality": "pcb", "left": "A", "right": "A", "control": True},
    }
    write(j, "key.json", key)
    rows = [
        dict(key[p], pair=p, final=f, veto=v)
        for p, f, v in (("p1", "A", None), ("p2", "A", None), ("p3", "A", "A"))
    ]
    write(j, "verdicts.json", rows)
    # in-session: A on every real pair, nothing on the control (j2 saw the mirror)
    write(j, "j1.json", {"p1": "LEFT", "p2": "RIGHT", "p3": "LEFT", "p4": "TIE"})
    write(j, "j2_mirrored.json", {"p1": "RIGHT", "p2": "LEFT", "p3": "RIGHT", "p4": "TIE"})
    write(j, "j3.json", {"p1": "LEFT", "p2": "RIGHT", "p3": "LEFT", "p4": "TIE"})
    # D1: p1 agrees (A), p2 flips to E (every judge, both orders), p3 the judges say E but the
    # veto keeps A,
    # p4 Sonnet prefers the LEFT side in both orders (a false preference; position bias)
    std = {
        "j1": {"p1": "LEFT", "p2": "LEFT", "p3": "RIGHT", "p4": "TIE"},
        "j2_mirrored": {"p1": "RIGHT", "p2": "RIGHT", "p3": "LEFT", "p4": "LEFT"},
        "j3": {"p1": "LEFT", "p2": "LEFT", "p3": "RIGHT", "p4": "TIE"},
    }
    mir = {
        "j1_mirrored": {"p1": "RIGHT", "p2": "RIGHT", "p3": "LEFT", "p4": "TIE"},
        "j2": {"p1": "LEFT", "p2": "LEFT", "p3": "RIGHT", "p4": "LEFT"},
        "j3_mirrored": {"p1": "RIGHT", "p2": "RIGHT", "p3": "LEFT", "p4": "TIE"},
    }
    for run, ballots in (("d1_std", std), ("d1_mir", mir)):
        for judge, b in ballots.items():
            write(tmp_path / f"judging/rx_api/{run}/batch1", f"{judge}.json", b)
            write(
                tmp_path / f"judging/rx_api/{run}/batch1",
                "api_run.json",
                {"ballots": [{"pair": p, "usd": 0.01, "judge": judge} for p in b]},
            )
    for run in ("ctrl_std", "ctrl_mir"):
        for judge in ("j1", "j2", "j3"):
            write(tmp_path / f"judging/rx_api/{run}/batch1", f"{judge}.json", {"p4": "TIE"})
    monkeypatch.chdir(tmp_path)
    assert load("analyze_rejudge").main(["rx"]) == 0
    out = capsys.readouterr().out
    assert "3 real pairs, 1 jittered controls, 1 identical controls" in out
    assert "agree 1, one side TIE 0, flips 2" in out  # p2 and p3 flip at the panel
    assert (
        "1 of 3 changed" in out and "- p2 [c pcb E vs A]: recorded A -> D1 E" in out
    )  # p3's veto holds
    assert (
        "| j2 sonnet | 3/4 | 2/2 ballots | 0/2 ballots |" in out
    )  # p4 LEFT both orders = inconsistent
    assert "| rx | 3 | 1 | 0 | 2 | 1 |" in out

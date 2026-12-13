"""SR-2547 — the second engineer ballot is what its pre-registration says; its scorer counts right.

No answer exists when this is written: the answers used here are SYNTHETIC, built in tmp_path from
the judge's own verdicts or from a constant, marked `"synthetic": true`, and never committed.
"""

import collections
import importlib.util
import io
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
EXP = REPO / "experiments/human_anchor_2547"


def _load(name):
    sys.path.insert(0, str(EXP))
    spec = importlib.util.spec_from_file_location(name, EXP / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


L = _load("anchor_lib")
SEL = _load("select_pairs")
BUILD = _load("build_ballot")
SCORE = _load("score_ballot")
PAIRS = json.loads((EXP / "pairs.json").read_text())
KEY = json.loads((EXP / "sealed/key.json").read_text())
BY_ID = {p["id"]: p for p in PAIRS["pairs"]}


def test_pair_list_is_what_the_rule_selects():
    assert SEL.select() == PAIRS


def test_pair_list_covers_the_issue():
    n = collections.Counter(p["class"] for p in PAIRS["pairs"])
    assert n == {"fabclean_2L": 6, "fabclean_4L": 2, "nearclean_4L": 4,
                 "planted_seen": 4, "planted_missed": 4, "control": 2}
    assert sum(p["layers"] == 4 for p in PAIRS["pairs"]) >= 6
    for p in PAIRS["pairs"]:
        if p["class"].startswith("fabclean"):
            for s in p["sides"].values():
                fab = (s["drc_errors"], s["unconnected"], s["netlist_exact"])
                assert fab == (0, 0, True), p["id"]
        if p["class"] == "planted_seen":
            assert p["panel_at_registration"] == "clean"
        if p["class"] == "planted_missed":
            assert p["panel_at_registration"] == "TIE"
    for p in PAIRS["pairs"]:
        for s in p["sides"].values():
            if "arm" in s:
                assert (REPO / s["arm"] / f"{p['circuit']}.kicad_pcb").exists(), s["arm"]


def test_key_is_the_seeded_one_and_planted_sides_are_balanced():
    assert BUILD.make_key(PAIRS) == KEY
    assert sorted(k["pair"] for k in KEY.values()) == sorted(BY_ID)
    planted = [k for k in KEY.values() if BY_ID[k["pair"]]["class"].startswith("planted")]
    assert sum(k["A"] == "clean" for k in planted) == len(planted) // 2 == 4
    for k in KEY.values():
        sides = set(BY_ID[k["pair"]]["sides"])
        assert {k["A"], k["B"]} == sides
        assert (k["A"] == k["B"]) == (BY_ID[k["pair"]]["class"] == "control")


def test_every_registered_judge_verdict_is_found_again():
    for p in PAIRS["pairs"]:
        votes = L.judge_votes(p)
        if p["judge"] is None:
            assert votes is None
        else:
            assert votes["panel"] == p["panel_at_registration"], p["id"]
            assert all(len(b) == 2 for b in votes["ballots"].values())


def _page():
    def side(pid, s):
        return {"panels": [{"name": n, "label": n, "src": f"img/{pid}_{s}_{i}.png", "w": 9, "h": 9}
                           for i, n in enumerate(("FRONT VIEW", "F.Cu", "In1.Cu", "B.Cu"), 1)]}
    data = {"ballot_id": PAIRS["ballot_id"], "build": "0" * 12, "answers_name": BUILD.ANSWERS_NAME,
            "pairs": [{"id": pid, "a": side(pid, "a"), "b": side(pid, "b")} for pid in KEY]}
    return BUILD.page(data, BUILD.criteria())


def test_page_names_no_board():
    html = _page()
    assert BUILD.leaks(html) == []
    for k in KEY.values():                      # nothing from the key or the pair list is there
        assert k["pair"] not in html
    assert "sealed" not in html and "key.json" not in html
    for remote in ("http://", "https://", "<script src", "<link"):
        assert remote not in html
    assert "Priorities, in order:" in html and "/*" not in html.split("<script>")[0]
    for leak in ("runs_r7/daq_node/E_opus", "decap_far__20mm", "claude-opus-5-5",
                 "the clean board", "round 7"):
        assert BUILD.leaks(leak), leak


def test_exact_binomial_interval():
    lo, hi = L.clopper_pearson(6, 13)
    assert (round(lo, 3), round(hi, 3)) == (0.192, 0.749)
    assert L.clopper_pearson(0, 10)[0] == 0.0 and round(L.clopper_pearson(0, 10)[1], 4) == 0.3085
    assert L.clopper_pearson(10, 10)[1] == 1.0 and round(L.clopper_pearson(10, 10)[0], 4) == 0.6915
    assert L.clopper_pearson(0, 0) == (0.0, 1.0)


def _synthetic(tmp_path, vote):
    """A SYNTHETIC answers file: `vote(ballot pair id, key entry, pair)` -> A | B | TIE | None."""
    answers = {}
    for pid, k in KEY.items():
        v = vote(pid, k, BY_ID[k["pair"]])
        if v:
            answers[pid] = {"vote": v, "reason": "synthetic", "seconds": 10}
    f = tmp_path / "SYNTHETIC_answers.json"
    f.write_text(json.dumps({"schema": "silkroute.human_ballot.v1", "ballot_id": PAIRS["ballot_id"],
                             "synthetic": True, "answers": answers}))
    return f


def _run(f):
    ans, rows = SCORE.load(f, EXP / "sealed/key.json", L.NATURAL_BALLOTS, L.PLANTED_BALLOTS)
    buf = io.StringIO()
    SCORE.report(ans, rows, out=lambda s="": buf.write(s + "\n"))
    return rows, buf.getvalue()


def test_scorer_on_a_synthetic_ballot_that_copies_the_panel(tmp_path):
    def vote(pid, k, pair):
        if pair["judge"] is None:
            return "TIE"
        panel = L.judge_votes(pair)["panel"]
        return "TIE" if panel == "TIE" else "A" if k["A"] == panel else "B"
    _, text = _run(_synthetic(tmp_path, vote))
    assert text.startswith("# SYNTHETIC — NOT A RESULT")
    assert "| ALL (controls excluded) | 19 | 19 / 0 / 0 |" in text
    assert "19/19 = 1.00 [0.82, 1.00]" in text
    assert ("| first anchor (SR-2139), 13 PCB pairs | 13 | 6 / 6 / 1 | 5 / 7 / 1 | 6 / 6 / 1 "
            "| 7 / 5 / 1 | 6/13 = 0.46 [0.19, 0.75] |") in text
    assert "| pooled, first + ALL | 32 | 25 / 6 / 1 |" in text
    assert "| panel saw it (stack_v1) | 4 | 4 / 0 / 0 | 4/4 = 1.00" in text
    assert "| panel tied (stack_v1) | 4 | 0 / 4 / 0 | 0/4 = 0.00" in text
    assert "no judge ballots (left out of agreement, counted nowhere): p" in text
    assert "0 preference on 2 answered identical pairs" in text


def test_scorer_on_a_synthetic_ballot_that_always_answers_a(tmp_path):
    _, text = _run(_synthetic(tmp_path, lambda pid, k, pair: "A"))
    # the balanced key: answering A everywhere "detects" exactly half the planted defects
    assert "| all planted | 8 | 4 / 0 / 4 | 4/8 = 0.50 [0.16, 0.84] |" in text
    assert "2 preference on 2 answered identical pairs" in text


def test_scorer_reports_missing_answers_and_refuses_synthetic_by_default(tmp_path):
    first = next(iter(KEY))
    f = _synthetic(tmp_path, lambda pid, k, pair: None if pid == first else "TIE")
    _, text = _run(f)
    assert "21 of 22 pairs answered" in text and f"unanswered: {first}" in text
    with pytest.raises(SystemExit, match="synthetic"):
        SCORE.main([str(f)])
    assert SCORE.main([str(f), "--allow-synthetic"]) == 0

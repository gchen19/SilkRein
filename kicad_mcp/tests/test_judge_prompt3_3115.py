"""SR-3115 — the proposed PCB judge wording is measured as registered: the prompt that was sent is the
committed one, the batch is the engineer ballot's pairs on the images the current-prompt ballots
were bought on, and the scorer reads the committed ballots from the repo alone."""

import contextlib
import hashlib
import importlib.util
import io
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
AB = REPO / "experiments/authoring_ab_1792"
EXP = AB / "judging/prompt3_3115"
ANCHOR = REPO / "experiments/human_anchor_2547"
sys.path.insert(0, str(AB / "harness"))


def _load(name):
    spec = importlib.util.spec_from_file_location(f"prompt3_3115_{name}", EXP / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _runs():
    return sorted(EXP.glob("ballots/*/*/batch1/api_run.json"))


def test_the_proposed_prompt_is_the_registered_one_and_describes_the_stack():
    import judge_api
    import pcb_stimulus
    run = _load("run_judge")
    text = (EXP / "prompts/judge_pcb.md").read_text()
    sent = text.partition(judge_api.FILE_OUTPUT_CLAUSE)[0].rstrip()
    assert hashlib.sha256(sent.encode()).hexdigest() == run.PROPOSED_SHA256
    assert run.PROPOSED_SHA256 in (EXP / "PREREGISTRATION.md").read_text()
    pcb_stimulus.check_prompt(sent)
    for words in ("a ground pour counts for what it does", "set by an enclosure you are not shown",
                  "a decoupling cap on the back of the board under its IC is as good as",
                  "a measurement (emissions, power-network impedance) would have to settle"):
        assert words in sent
    assert "A ground pour is not a merit in itself" not in sent


def test_every_ballot_was_bought_under_the_prompt_its_directory_says():
    run = _load("run_judge")
    runs = _runs()
    assert runs
    for f in runs:
        log = json.loads(f.read_text())
        proposed = f.relative_to(EXP).parts[1] == "proposed"
        for r in log["runs"]:
            assert (r["system_sha256"]["pcb"] == run.PROPOSED_SHA256) == proposed, f
            assert r["effort"] == "high" and r["design"] == "pair"
            assert not r["tiles"] and not r["targeted"]
            assert r["stimulus_kind"] == {"pcb": "pcb_stack_v1"}


def test_the_batch_is_the_ballots_twenty_pairs_and_four_identical_controls():
    key = json.loads((EXP / "pairs/proposed/key.json").read_text())
    ballot = json.loads((ANCHOR / "pairs.json").read_text())["pairs"]
    real = {k["fixture"]: k for k in key.values() if not k["control"]}
    assert set(real) == {p["id"] for p in ballot if p["class"] != "control"} and len(real) == 20
    for p in ballot:
        if p["class"] != "control":
            assert {real[p["id"]]["left"], real[p["id"]]["right"]} == set(p["sides"])
    controls = [k for k in key.values() if k["control"]]
    assert len(controls) == 4 and all(k["left"] == k["right"] for k in controls)
    for name in ("batch1/manifest.json", "fable_order.json"):
        assert sorted(json.loads((EXP / "pairs/proposed" / name).read_text())) == sorted(key)


def test_no_image_and_no_secret_is_committed_with_the_ballots():
    for f in EXP.rglob("*"):
        assert f.suffix != ".png", f
        if f.is_file() and f.suffix in (".json", ".md", ".txt", ".py", ".log"):
            assert "sk-ant-" not in f.read_text(), f


def test_the_scorer_runs_from_the_repo_and_no_run_billed_over_its_bound():
    score = _load("score_3115")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        assert score.main([]) == 0
    out = buf.getvalue()
    assert "## The panel under the proposed prompt" in out and "- rule: **" in out
    billed = sum(b["usd"] for f in _runs() for b in json.loads(f.read_text())["ballots"])
    bound = sum(r["worst_case_usd"] for f in _runs() for r in json.loads(f.read_text())["runs"])
    assert 0 < billed <= bound

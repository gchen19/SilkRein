"""Offline test of the leak check, grading and statistics on made-up sessions (#643).

No model call, no KiCad; the adjudicator part needs bubblewrap and the mounted tools. Run it after any change: ``python harness/selftest.py``.
"""
from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
import tempfile
from pathlib import Path

import adjudicate
import grade
import stats
from leak_check import scan

HERE = Path(__file__).resolve().parent


def _line(kind: str, **kw) -> str:
    return json.dumps({"type": "assistant", "message": {"content": [{"type": kind, **kw}]}})


def leaks(tmp: Path) -> None:
    t = tmp / "t.jsonl"
    call = _line("tool_use", id="1", name="WebFetch", input={"url": "https://example.com/lm317.pdf"})
    cases = {
        "clean": ([call, _line("tool_result", tool_use_id="1", content="LM317 datasheet")], False, False),
        "result shows upstream": ([call, _line("tool_result", tool_use_id="1", content=[
            {"type": "text", "text": "github.com/acme/Volt-Widget"}])], True, False),
        "only the agent says it": ([_line("text", text="This looks like the Volt-Widget")], False, True),
        "part of a longer word": ([_line("text", text="myVolt-Widgets2")], False, False),
        "this repository": ([call, _line("tool_result", tool_use_id="1", content="gchen19/SilkRein")], True, False),
        "the tool's own name": ([call, _line("tool_result", tool_use_id="1", content="SilkRein 0.1.0")], False, False),
    }
    for name, (lines, void, recognised) in cases.items():
        t.write_text("\n".join(lines))
        r = scan(t, ["Volt-Widget"])
        assert (r["void"], r["recognised"]) == (void, recognised), (name, r)


def pipeline(tmp: Path) -> None:
    """32 defects, silkrein catching 20 and the others 8: the whole chain says SUPPORTED."""
    rng, runs = random.Random(3), tmp / "runs"
    fault = dict.fromkeys(("location", "mechanism", "limit", "proof", "accept", "reject"), "x")
    boards = {f"b{b}": {"leak_terms": ["zzz"], "defects": {
        f"d{d}": {**fault, "half": "calculation" if d < 2 else "reading"} for d in range(4)}} for b in range(8)}
    rows = [{"board": b, "variant": v, "arm": a, "rep": 0} for b in boards for v in boards[b]["defects"]
            for a in stats.ARMS]
    want = {}
    for i, r in enumerate(rows):
        r["session"] = f"s{i}"
        (runs / r["session"]).mkdir(parents=True)
        d = int(r["variant"][1])
        want[r["session"]] = d < 3 if r["arm"] == "silkrein" else d == 0
        (runs / r["session"] / "result.json").write_text(json.dumps({"verdict": "SHIP", "findings": [
            {"rank": 1, "location": "U1", "problem": "SilkRein check_ampacity_tool says so", "evidence": "e",
             "severity": "major", "confidence": "low"}]}))
    rng.shuffle(rows)
    (tmp / "schedule.json").write_text(json.dumps({"sessions": rows}))
    (tmp / "key.json").write_text(json.dumps({"boards": boards}))
    (tmp / "leaks.json").write_text(json.dumps({r["session"]: {"void": False} for r in rows}))

    def cli(*args: str) -> None:
        subprocess.run([sys.executable, str(HERE / "grade.py"), *args], check=True, cwd=tmp, stdout=subprocess.DEVNULL)

    cli("pack", "--runs", "runs", "--schedule", "schedule.json", "--key", "key.json", "--sealed", "sealed", "--out", "pack")
    text = (tmp / "pack/items.json").read_text()
    assert "SilkRein" not in text and "check_ampacity" not in text and "silkrein" not in text, "arm name survived"
    sealed = json.loads((tmp / "sealed/map.json").read_text())
    for j, model in enumerate(grade.JUDGE_MODELS):
        votes = {i: {"findings": [{"rank": 1, "match": "full" if want[m["session"]] else "none", "why": ""}]}
                 for i, m in sealed.items()}
        if j:  # the second judge flips one row, which must reach the ballot and stay unresolved
            first = min(votes)
            votes[first]["findings"][0]["match"] = "location_only" if want[sealed[first]["session"]] else "full"
        (tmp / f"pack/judge_{model}.json").write_text(json.dumps(votes))
    cli("ballot", "--pack", "pack", "--sealed", "sealed", "--out", "ballot.json")
    ballot = json.loads((tmp / "ballot.json").read_text())
    assert first in {r["id"] for r in ballot}
    assert len(ballot) == 1 + round(0.2 * 95)
    assert "arm" not in ballot[0] and "session" not in ballot[0]
    common = ("--pack", "pack", "--sealed", "sealed", "--leaks", "leaks.json", "--key", "key.json", "--out", "scores.json")
    cli("scores", *common)
    s = json.loads((tmp / "scores.json").read_text())
    assert s["unresolved"] == [first] and sum(map(len, s["catches_all"].values())) == 31
    for r in ballot:
        r["your_verdict"] = "caught" if want[sealed[r["id"]]["session"]] else "missed"
    (tmp / "human.json").write_text(json.dumps(ballot))
    cli("scores", *common, "--human", "human.json")
    s = json.loads((tmp / "scores.json").read_text())
    d = stats.decide(s["catches_all"], s["catches_calc"], s["false_per_clean"])
    assert not s["unresolved"] and d["verdict"] == "SUPPORTED" and abs(d["all"]["effect"] - 0.5) < 1e-9, d
    noisy = {**s["false_per_clean"], "silkrein": 0.6}
    assert stats.decide(s["catches_all"], s["catches_calc"], noisy)["verdict"] == "NOT SUPPORTED"
    # A void run removes that defect for every arm.
    leaks_ = {r["session"]: {"void": r["session"] == rows[0]["session"]} for r in rows}
    (tmp / "leaks.json").write_text(json.dumps(leaks_))
    cli("scores", *common, "--human", "human.json")
    s = json.loads((tmp / "scores.json").read_text())
    assert sum(map(len, s["catches_all"].values())) == 31
    assert sum(map(len, s["sensitivity_void_is_miss"].values())) == 32


FAKE_CLI = """#!/usr/bin/python3
import json, os, pathlib, sys
assert os.environ["ANTHROPIC_API_KEY"] == "dummy" and pathlib.Path("board.kicad_pro").is_file()
if pathlib.Path("BROKEN").exists():
    sys.exit("no answer")
rows = json.load(open("../claims.json"))
print(json.dumps({"type": "result", "total_cost_usd": 0.5, "structured_output": {"rulings": [
    {"id": r["id"], "ruling": r["problem"], "evidence": "e"} for r in rows]}}))
"""


def adjudication(tmp: Path) -> None:
    """The adjudicator batch in the real sandbox with a fake CLI: counting, a failure, a split."""
    fake = tmp / "claude"
    fake.write_text(FAKE_CLI)
    fake.chmod(0o755)
    (tmp / "key").write_text("dummy")
    for d in ("pack", "sealed", "adj"):
        (tmp / d).mkdir()
    items, smap = [], {}
    for i, (board, arm, ruling) in enumerate((("b0", "silkrein", "false"), ("b0", "bare", "real"), ("b1", "happy", "false"))):
        f = {"location": "U1", "evidence": "e", "confidence": "low"}
        items.append({"id": f"i{i}", "board": board, "findings": [
            {**f, "rank": 1, "severity": "major", "problem": ruling}, {**f, "rank": 2, "severity": "minor", "problem": "false"}]})
        smap[f"i{i}"] = {"arm": arm, "variant": "clean", "session": f"s{i}"}
        (tmp / "fx" / board / "clean").mkdir(parents=True, exist_ok=True)
        (tmp / "fx" / board / "clean/board.kicad_pro").write_text("{}")
    (tmp / "pack/items.json").write_text(json.dumps(items))
    (tmp / "sealed/map.json").write_text(json.dumps(smap))
    a = argparse.Namespace(pack=tmp / "pack", sealed=tmp / "sealed", fixtures=tmp / "fx", out=tmp / "adj",
                           key_file=tmp / "key", max_usd=9.0, usd_each=2.0, human=None, clean=tmp / "clean.json")
    adjudicate.CONFIG = {**adjudicate.CONFIG, "claude_binary": str(fake)}
    broken = tmp / "fx/b1/clean/BROKEN"
    for a.judge in adjudicate.JUDGE_MODELS:
        broken.touch()
        adjudicate.run(a)
        assert not (a.out / f"b1_{a.judge}.json").exists(), "a failed attempt must not look like a ruling"
        broken.unlink()
        adjudicate.run(a)
    second = a.out / f"b1_{a.judge}.json"
    second.write_text(second.read_text().replace('"false"', '"real"'))
    adjudicate.tally(a)
    out = json.loads(a.clean.read_text())
    assert out["false_per_clean"] == {"bare": 0.0, "silkrein": 1.0, "happy": 0.0}, out
    assert out["boards_with_a_real_fault"] == ["b0"] and len(out["findings"]) == 3
    split = json.loads((a.out / "ballot_clean.json").read_text())
    assert [r["id"] for r in split] == ["i2-1"] and "arm" not in split[0]
    a.human = tmp / "human.json"
    a.human.write_text(json.dumps({"i2-1": "false"}))
    adjudicate.tally(a)
    assert json.loads(a.clean.read_text())["false_per_clean"]["happy"] == 1.0


def rules() -> None:
    zero = dict.fromkeys(stats.ARMS, 0.0)
    same = {f"b{b}": {f"d{d}": {"bare": 1, "silkrein": 1, "happy": 0} for d in range(4)} for b in range(8)}
    assert stats.decide(same, same, zero)["verdict"] == "NOT SUPPORTED"
    calc = {b: {"d0": {"bare": 0, "silkrein": 1, "happy": 0}, "d1": {"bare": 0, "silkrein": 1, "happy": 0}} for b in same}
    small = {b: {**calc[b], **{d: {"bare": 1, "silkrein": 0, "happy": 0} for d in ("d2", "d3")}} for b in same}
    assert stats.decide(small, calc, zero)["verdict"].startswith("NARROW")
    # A large gain on one board only: the effect clears 20 points, the interval does not clear 0.
    one = {b: {d: {"bare": 0, "silkrein": int(b in ("b0", "b1")), "happy": 0} for d in ("d0", "d1", "d2", "d3")} for b in same}
    v = stats.verdict(one, zero)
    assert v["effect"] == 0.25 and v["ci95"][0] == 0 and not v["holds"], v


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as t:
        leaks(Path(t))
        pipeline(Path(t))
    with tempfile.TemporaryDirectory() as t:
        adjudication(Path(t))
    rules()
    print("selftest passed")

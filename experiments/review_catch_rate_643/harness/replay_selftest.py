"""Offline test of ``tool_replay.py`` on made-up replies: no sandbox, no sealed file, no model (#643)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from tool_replay import (
    calls_for,
    check_plan,
    findings,
    fixture,
    grade,
    judge_rule,
    matches,
    refuse_held_out,
    report,
    tree_mounts,
)

HERE = Path(__file__).resolve().parent
RULE = {"check": "a", "where": {"ref": "^U1$"}, "why": {"volts": [4.5, 5.5]}}
PLAN = {"common": [{"id": "a", "tool": "old", "args": {"x": 1}}], "boards": {"b1": {
    "calls": [{"id": "a", "tool": "new", "args": {"x": 2}, "by_variant": {"v1": {"y": 3}}}],
    "faults": {"v1": {"rules": [RULE]}, "v2": {"rules": [RULE]}, "v3": {"rules": []}, "v4": {"rules": [RULE]}}}}}


def reply(*rows: dict, **kw) -> dict:
    return {"a": {"reply": json.dumps({"violations": list(rows)}), "is_error": False, **kw}}


def refuses(fn, *args: object) -> None:
    try:
        fn(*args)
    except SystemExit:
        return
    raise AssertionError(f"{fn.__name__} accepted {args}")


def test_findings() -> None:
    data = {"nets": [{"net": "A", "ok": False}, {"net": "B", "ok": True}], "warnings": ["a note"],
            "findings": [{"ref": "R1", "severity": "ok"}, {"ref": "R2", "severity": "error"}],
            "in": {"deep": [{"ref": "R3", "ok": False}], "floating": [{"target": "U1"}]}}
    rows = [{"path": "nets", "where": {"ok": "False"}}, {"path": "in.deep", "where": {"ok": "False"}}]
    got = findings({"reply": json.dumps(data)}, rows)
    assert [next(iter(f.values())) for f in got] == ["R2", "U1", "A", "R3"], got
    for bad in ({"missing": True}, {"is_error": True, "reply": "x"}, {"reply": "not json"}, {"reply": '{"error": "e"}'}):
        assert findings(bad, []) is None, bad


def test_mechanism() -> None:
    """The right place with another reason is not a flag."""
    right, wrong = {"ref": "U1", "volts": 5.0}, {"ref": "U1", "volts": 3.3}
    assert judge_rule(RULE, [], [right]) == ("flagged", [right])
    assert judge_rule(RULE, [], [wrong]) == ("place only", [wrong]), "wrong reason"
    assert judge_rule(RULE, [], [{"ref": "U1"}])[0] == "place only", "no reason"
    assert judge_rule(RULE, [wrong], [wrong, right]) == ("flagged", [right])
    assert judge_rule(RULE, [wrong], [wrong]) == ("missed", [])
    assert judge_rule(RULE, [right], [right])[0] == "clean too"
    assert not matches({"volts": True}, {"volts": [0, 2]}) and not matches({"volts": None}, {"volts": "x"})
    assert matches({"ref": "U1", "note": "Pulled UP"}, {"*": "(?i)pulled up"})
    assert not matches({"ref": "U1", "suggested_fix": "pulled up"}, {"*": "pulled up"})


def test_grade() -> None:
    u1, u2 = {"ref": "U1", "volts": 5.0}, {"ref": "U2", "volts": 5.0}
    runs = {"clean": reply(u2), "v1": reply(u1, u2), "v2": reply(u2), "v3": reply(u2), "v4": reply(is_error=True)}
    g = grade(PLAN, {"b1": runs})
    assert g["faults"] == {"b1v1": "flagged", "b1v2": "missed", "b1v3": "no check", "b1v4": "ERROR"}, g
    assert g["clean_total"] == 1 and g["calls_without_an_answer"] == ["b1v4:a"]
    assert g["also_fires_on_another_variant"] == ["b1v2", "b1v4"], "v1's reply matches the rule of v2 and v4"
    assert g["matched"] == {"b1v1": {"status": "flagged", "check": "a", "findings": [u1]}}, g["matched"]
    near = grade(PLAN, {"b1": {**runs, "v2": reply(u2, {"ref": "U1", "volts": 1})}})
    assert near["faults"]["b1v2"] == "place only" and near["flagged"] == 1 and "b1v2" in near["matched"]
    noisy = grade(PLAN, {"b1": {**runs, "clean": reply(u1, u2)}})
    assert noisy["faults"]["b1v1"] == "clean too" and noisy["flagged"] == 0
    text = report({"pinned": noisy, "tree": g})
    assert "gained: b1v1" in text and "lost: none" in text and "U1" not in text


def test_guards() -> None:
    for b in ("b2", "b3", "b5", "b8"):
        refuses(refuse_held_out, ["b1", b])
        refuses(fixture, b, "v1")
    check_plan(PLAN)
    for key in ("../b2/v1", "v1/../../b2/v1", "/b2/v1", "v1\n", "v", "v11"):
        refuses(fixture, "b1", key)
        refuses(check_plan, {"boards": {"b1": {"faults": {key: {"rules": []}}}}})
    refuses(check_plan, {"boards": {"b2": {"faults": {"v1": {"rules": []}}}}})
    refuses(check_plan, {"boards": {"b1": {"edits": [{"files": "../*/x"}], "faults": {}}}})
    refuses(check_plan, {"boards": {"b1": {"faults": {"v1": {"rules": [{"check": "a", "where": {"ref": "U1"}}]}}}}})
    assert calls_for(PLAN, "b1", "v1") == [{"id": "a", "tool": "new", "args": {"x": 2, "y": 3}}]
    with tempfile.TemporaryDirectory() as t:
        tree = Path(t)
        refuses(tree_mounts, tree)
        for d in ("packages", "kicad_mcp"):
            (tree / d).mkdir()
        assert set(tree_mounts(tree).values()) == {"/opt/silkrein/packages", "/opt/silkrein/kicad_mcp"}


def test_command_line() -> None:
    """The plan of the review: a variant key that names a held-out board copies and runs nothing."""
    with tempfile.TemporaryDirectory() as t:
        home, f = Path(t), Path(t) / "plan.json"
        f.write_text(json.dumps({"common": [], "boards": {"b1": {"calls": [], "faults": {"../b2/v1": {"rules": []}}}}}))
        for extra, said in ((["--out", str(home / "r.json")], "not a variant name"),
                            (["--out", str(HERE / "r.json")], "out of the repository")):
            r = subprocess.run([sys.executable, str(HERE / "tool_replay.py"), "--plan", str(f), *extra], check=False,
                               capture_output=True, text=True, env={**os.environ, "REVIEW_EVAL_HOME": t})
            assert r.returncode and said in r.stderr, r
        assert [p.name for p in home.iterdir()] == ["plan.json"]


if __name__ == "__main__":
    test_findings()
    test_mechanism()
    test_grade()
    test_guards()
    test_command_line()
    print("replay selftest passed")

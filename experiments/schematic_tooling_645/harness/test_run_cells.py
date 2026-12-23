"""The spending limit of run_cells.py, with a fake agent. No model is called."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_cells as R

FAKE = """mkdir -p "$2/_headless"; n=$(basename "$2"); sleep 0.3
case $n in dies*) exit 1;; esac
echo '{"type":"result","subtype":"success","total_cost_usd":'${n#c}'}' > "$2/_headless/transcript.jsonl"
"""


def go(tmp_path, monkeypatch, cells, limit):
    work = tmp_path / "work"
    for c in cells:
        for arm in "PA":
            (work / "arms" / f"{arm}_opus" / c[0]).mkdir(parents=True, exist_ok=True)
    fake, todo = tmp_path / "fake.sh", tmp_path / "cells.json"
    fake.write_text(FAKE)
    todo.write_text(json.dumps([{"caller": "opus", "fixture": f, "model": "m", "cap": cap} for f, cap in cells]))
    monkeypatch.setattr(R, "LAUNCH", fake)
    monkeypatch.setattr(R, "boxed", lambda work, out, cmd: cmd)
    monkeypatch.setattr(sys, "argv", ["run_cells.py", str(work), str(todo), str(limit), "no-key"])
    R.main()
    return [json.loads(x) for x in (work / "cells.jsonl").read_text().splitlines()]


def test_limit_counts_what_runs_and_what_was_spent(tmp_path, monkeypatch, capsys):
    rows = go(tmp_path, monkeypatch, [("c2.0", 3), ("c1.5", 3), ("c1.0", 3)], 11)
    assert {r["fixture"] for r in rows} == {"c2.0", "c1.5"}          # 4 + 3 spent, 6 more would pass 11
    assert sum(r["usd"] for r in rows) == 7
    assert "NOT STARTED opus c1.0" in capsys.readouterr().out


def test_an_arm_without_a_result_is_charged_its_cap(tmp_path, monkeypatch):
    rows = go(tmp_path, monkeypatch, [("dies", 2)], 10)
    assert [(r["usd"], r["cost_known"], r["exit"]) for r in rows] == [(2, False, 1)] * 2


def test_nothing_is_started_twice(tmp_path, monkeypatch):
    assert len(go(tmp_path, monkeypatch, [("c1.0", 2)], 10)) == 2
    assert len(go(tmp_path, monkeypatch, [("c1.0", 2)], 10)) == 2     # logged: skipped
    (tmp_path / "work/cells.jsonl").write_text("")
    with pytest.raises(SystemExit, match="not rerun"):                # started, not logged: refused
        go(tmp_path, monkeypatch, [("c1.0", 2)], 10)

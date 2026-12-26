"""#903 — recorded MCP tool calls still answer the way their callers rely on.

``tests/util/tool_replay.py`` says what is called, what is kept, and how to re-record
``goldens/tool_replay/`` after a change that is meant.
"""
from __future__ import annotations

import copy
import json

import pytest

from tests.util import tool_replay as tr


@pytest.mark.parametrize("board", tr.CALLS)
def test_the_recorded_calls_answer_as_before(board, tmp_path):
    want = json.loads(tr.golden(board).read_text(encoding="utf-8"))
    found = tr.problems(want, tr.replay(board, tmp_path))
    assert not found, (
        "a caller of these tools would notice:\n  " + "\n  ".join(found[:60])
        + "\nIf it is meant, run `.venv/bin/python -m tests.util.tool_replay` from kicad_mcp/ "
          "and read the diff.")


@pytest.mark.parametrize("board", tr.CALLS)
def test_only_the_refusals_are_recorded_as_refused(board):
    """A call that is refused for its own bad arguments would hold nothing."""
    calls = json.loads(tr.golden(board).read_text(encoding="utf-8"))
    not_ok = {c for c, d in calls.items() if d["outcome"] != "ok"}
    assert not_ok == {"refuses_unknown_argument", "refuses_missing_board"}


RESULT = {"ok": True, "status": "clean", "margin_mv": 1.5, "note": None,
          "nets": {"VCC_3V3": {"within_budget": True}},
          "findings": [{"ref": "R1", "code": 3, "severity": "error"}],
          "rails": [{"ok": True}, {"ok": True}], "message": "All good."}


def _after(change) -> list[str]:
    now = copy.deepcopy(RESULT)
    change(now)
    return tr.problems({"call": tr.digest(RESULT)}, {"call": tr.digest(now)})


@pytest.mark.parametrize(("change", "said"), [
    (lambda r: r.pop("margin_mv"), "call.margin_mv: field gone"),
    (lambda r: r.update(margin_mv="1.5 mV"), "call.margin_mv: was number, is string"),
    (lambda r: r.update(margin_mv=None), "call.margin_mv: was number, is null"),
    (lambda r: r["findings"][0].pop("code"), "call.findings[].code: field gone"),
    (lambda r: r.update(status="findings"), "call.status: was 'clean', is 'findings'"),
    (lambda r: r["findings"].append({"ref": "R2", "code": 3}), "call.findings#: was 1, is 2"),
    (lambda r: r["nets"]["VCC_3V3"].update(within_budget=False),
     "call.nets.VCC_3V3.within_budget: was True, is False"),
    (lambda r: r.update(ok=False), "call: was ok, is refused"),
    (lambda r: r["findings"][0].update(severity="warning"),
     "call.findings[].severity: was {'error': 1}, is {'warning': 1}"),
    (lambda r: r["rails"][1].update(ok=False),
     "call.rails[].ok: was {'true': 2}, is {'true': 1, 'false': 1}"),
])
def test_what_a_caller_would_notice_is_a_problem(change, said):
    assert said in _after(change)


@pytest.mark.parametrize("change", [
    lambda r: r.update(margin_mv=7),
    lambda r: r.update(message="Reworded."),
    lambda r: r.update(unlock={"call": "verify"}),
    lambda r: r["findings"][0].update(why="new"),
    lambda r: r["rails"].append({"ok": True}),
])
def test_a_figure_a_message_and_a_new_field_are_not(change):
    assert _after(change) == []


def test_a_call_that_is_gone_or_not_recorded_is_a_problem():
    one = {"call": tr.digest(RESULT)}
    assert tr.problems(one, {}) == ["call: not called any more"]
    assert tr.problems({}, one) == ["call: not recorded yet"]

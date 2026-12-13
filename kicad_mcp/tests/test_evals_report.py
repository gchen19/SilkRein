"""Unit tests for ``evals/report.py`` — coverage (SR-527) + ratchet (SR-529).

Synthetic scenario rubrics, transcripts, scorecards and floors; no agent runs,
no network, no kicad-cli. The two behaviors worth protecting:

* **The coverage denominator is honest.** The IPC group is excluded *by name*
  and the exclusion is stated in the output; a live tool missing from the group
  map is reported rather than silently dropped.
* **A regression is not a failure, and one sample is not proof.** A layer that
  has never passed failing again is a known-red; a layer with a recorded floor
  failing is a regression — and a single sub-floor run is reported as
  ``REGRESSION (1 sample)`` and left unconfirmed until a second run agrees.

One live test asserts the tracked ``evals/tool_groups.json`` still partitions
the real server surface exactly, which is what keeps the report's denominator
from rotting as tools are added.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "evals"))

import report  # noqa: E402 — evals/ is not a package; imported off sys.path


# --- fixtures ----------------------------------------------------------------
TOOLS = ["build_project", "render_schematic", "find_parts", "autoroute",
         "quote_board", "ipc_move_footprint", "board_summary"]

GROUPS = {
    "schema": 1,
    "groups": {
        "authoring": {"label": "Authoring",
                      "tools": ["build_project", "render_schematic"]},
        "sourcing": {"label": "Sourcing", "tools": ["find_parts"]},
        "routing": {"label": "Routing", "tools": ["autoroute"]},
        "fab": {"label": "Fab", "tools": ["quote_board"]},
        "interactive_ipc": {
            "label": "Interactive IPC", "excluded": True,
            "exclusion_reason": "needs a board open in KiCad's PCB Editor",
            "tools": ["ipc_move_footprint", "board_summary"]},
    },
}


def _scenarios(tmp_path: Path) -> Path:
    d = tmp_path / "scenarios"
    d.mkdir()
    (d / "a.json").write_text(json.dumps({
        "id": "alpha",
        "prompt": "build a thing and render_schematic it",  # prose, not a rubric
        "rubric": {"process": {"must_call": ["build_project"],
                               "render_after_build": True},
                   "electrical": {"max_erc_errors": 0}},
    }))
    (d / "b.json").write_text(json.dumps({
        "id": "beta",
        "rubric": {"process": {
            "must_call": ["build_project", "render_schematic"],
            "ordered_before": [{"first": ["find_parts", "not_a_tool"],
                                "then": "build_project"}]}},
    }))
    return d


def _run(root: Path, scenario: str, label: str, *, layers: dict,
         model: str = "sonnet", rev: str = "abc1234",
         tools_called: list[str] | None = None) -> Path:
    run = root / scenario / label
    run.mkdir(parents=True)
    (run / "scorecard.json").write_text(json.dumps({
        "scenario": scenario,
        "layers": {k: {"pass": v} for k, v in layers.items()},
        "pass": all(layers.values()),
    }))
    (run / "meta.json").write_text(json.dumps({
        "scenario": scenario, "model": model, "repo_rev": rev,
        "started_utc": "_".join(label.split("_")[:2]),
        "agent_result": {"num_turns": 7, "total_cost_usd": 1.5},
        "pass": all(layers.values()),
    }))
    lines = [json.dumps({"type": "system"})]
    for name in tools_called or []:
        lines.append(json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": f"mcp__kicad__{name}", "input": {}}]}}))
    (run / "transcript.jsonl").write_text("\n".join(lines) + "\n")
    return run


FLOORS = {
    "schema": 1,
    "floors": {"alpha": {"layers": {
        "L0_process": {"verdict": "pass", "rev": "old1111",
                       "run": "20260101_000000Z_sonnet_old1111"},
        "L1_electrical": {"verdict": "pass", "rev": "old1111",
                          "run": "20260101_000000Z_sonnet_old1111"},
    }}},
}


# --- coverage ----------------------------------------------------------------
def test_ipc_group_is_excluded_by_name_and_said_out_loud(tmp_path, capsys):
    cov = report.coverage(TOOLS, GROUPS, named={"build_project": {"alpha"}},
                          called={}, executed={})
    assert cov["live_tools"] == 7
    assert cov["excluded_tools"] == 2
    assert cov["denominator"] == 5
    assert [e["group"] for e in cov["excluded_groups"]] == ["interactive_ipc"]
    assert e_tools(cov) == ["board_summary", "ipc_move_footprint"]

    report.print_coverage(cov, sources={"scenarios": 2, "runs": 1,
                                        "call_logs": 0})
    out = capsys.readouterr().out
    assert "EXCLUDED from the denominator by name" in out
    assert "interactive_ipc" in out
    assert "board_summary" in out          # named, not just counted
    assert "needs a board open" in out     # the reason travels with the number
    assert "148" not in out                # no stray hard-coded denominator


def e_tools(cov: dict) -> list[str]:
    return cov["excluded_groups"][0]["tools"]


def test_excluded_tools_never_enter_any_numerator(tmp_path):
    """Even if an excluded tool somehow gets called, it must not inflate the
    coverage fraction — the denominator dropped it, so the numerator must too."""
    cov = report.coverage(TOOLS, GROUPS,
                          named={"board_summary": {"alpha"}},
                          called={"ipc_move_footprint": {"r1"}}, executed={})
    assert cov["named"] == [] and cov["called"] == []
    assert cov["denominator"] == 5


def test_ungrouped_live_tool_is_reported_not_dropped(capsys):
    tools = TOOLS + ["brand_new_tool"]
    cov = report.coverage(tools, GROUPS, named={}, called={}, executed={})
    assert cov["ungrouped"] == ["brand_new_tool"]
    assert cov["denominator"] == 6  # counted, not silently excluded
    report.print_coverage(cov, sources={"scenarios": 0, "runs": 0,
                                        "call_logs": 0})
    assert "brand_new_tool" in capsys.readouterr().out


def test_stale_group_entry_is_reported(capsys):
    groups = json.loads(json.dumps(GROUPS))
    groups["groups"]["fab"]["tools"].append("removed_tool")
    cov = report.coverage(TOOLS, groups, named={}, called={}, executed={})
    assert cov["stale_map_entries"] == ["removed_tool"]
    report.print_coverage(cov, sources={"scenarios": 0, "runs": 0,
                                        "call_logs": 0})
    assert "no longer exist on the server" in capsys.readouterr().out


def test_rubric_tools_matches_only_real_tool_names(tmp_path):
    named = report.rubric_tools(_scenarios(tmp_path), set(TOOLS))
    assert named["build_project"] == {"alpha", "beta"}
    assert named["render_schematic"] == {"beta"}   # prose in alpha's prompt
    assert named["find_parts"] == {"beta"}         # found nested in a list
    assert "not_a_tool" not in named
    assert "quote_board" not in named


def test_transcript_and_call_log_are_separate_evidence(tmp_path):
    runs_root = tmp_path / "runs"
    run = _run(runs_root, "alpha", "20260201_000000Z_sonnet_abc1234",
               layers={"L0_process": True},
               tools_called=["build_project", "autoroute", "Read"])
    called = report.transcript_tools([run])
    assert set(called) >= {"build_project", "autoroute"}

    log = tmp_path / "calls.jsonl"
    log.write_text("\n".join(json.dumps({"tool": t, "ok": True})
                             for t in ["build_project", "quote_board"]) + "\n")
    executed = report.call_log_tools([log])
    assert set(executed) == {"build_project", "quote_board"}

    cov = report.coverage(TOOLS, GROUPS, named={}, called=called,
                          executed=executed)
    # quote_board only ever ran on the server (an interactive session), and
    # autoroute only ever appears in a transcript. Both count, separately.
    assert cov["called"] == ["autoroute", "build_project"]
    assert cov["executed"] == ["build_project", "quote_board"]
    assert cov["uncovered"] == ["find_parts", "render_schematic"]


# --- run loading -------------------------------------------------------------
def test_find_runs_spans_examples_and_local_runs(tmp_path):
    ex, rn = tmp_path / "examples", tmp_path / "runs"
    _run(ex, "alpha", "20260101_000000Z_sonnet_old1111", layers={"a": True})
    _run(rn, "alpha", "20260202_000000Z_opus_abc1234", layers={"a": False})
    found = report.find_runs([ex, rn])
    assert len(found) == 2
    loaded = [report.load_run(p) for p in found]
    assert [r["tracked"] for r in loaded] == [True, False]
    assert loaded[0]["layers"] == {"a": "pass"}
    assert loaded[1]["pass"] is False


def test_trend_prints_every_run(tmp_path, capsys):
    ex = tmp_path / "examples"
    _run(ex, "alpha", "20260101_000000Z_sonnet_old1111",
         layers={"L0_process": True, "L1_electrical": True})
    _run(ex, "alpha", "20260202_000000Z_opus_abc1234",
         layers={"L0_process": True, "L1_electrical": False}, model="opus")
    runs = [report.load_run(p) for p in report.find_runs([ex])]
    report.print_trend(runs)
    out = capsys.readouterr().out
    assert "20260101_000000Z" in out and "20260202_000000Z" in out
    assert "PASS" in out and "FAIL" in out
    assert "$1.50" in out                       # cost travels with the verdict
    assert "L1_electrical=P" in out and "L1_electrical=F" in out
    assert "alpha x opus" in out and "alpha x sonnet" in out


# --- ratchet -----------------------------------------------------------------
def test_no_regression_when_every_floor_is_met(tmp_path):
    ex = tmp_path / "examples"
    _run(ex, "alpha", "20260202_000000Z_sonnet_abc1234",
         layers={"L0_process": True, "L1_electrical": True})
    runs = [report.load_run(p) for p in report.find_runs([ex])]
    res = report.check_floors(runs, FLOORS)
    assert res["confirmed"] == [] and res["unconfirmed"] == []
    assert res["floors_checked"] == 2


def test_single_sub_floor_run_is_one_unconfirmed_sample(tmp_path, capsys):
    ex = tmp_path / "examples"
    _run(ex, "alpha", "20260202_000000Z_sonnet_abc1234",
         layers={"L0_process": True, "L1_electrical": False})
    runs = [report.load_run(p) for p in report.find_runs([ex])]
    res = report.check_floors(runs, FLOORS)
    assert res["confirmed"] == []
    assert len(res["unconfirmed"]) == 1
    finding = res["unconfirmed"][0]
    assert finding["layer"] == "L1_electrical"
    assert finding["floor"] == "pass" and finding["floor_rev"] == "old1111"
    assert len(finding["samples"]) == 1

    report.print_ratchet(res, runs)
    out = capsys.readouterr().out
    assert "REGRESSION (1 sample)" in out
    assert "UNCONFIRMED" in out
    assert "evidence, not proof" in out


def test_second_sub_floor_run_confirms_the_regression(tmp_path, capsys):
    ex = tmp_path / "examples"
    _run(ex, "alpha", "20260202_000000Z_sonnet_abc1234",
         layers={"L0_process": True, "L1_electrical": False})
    _run(ex, "alpha", "20260203_000000Z_opus_abc1234", model="opus",
         layers={"L0_process": True, "L1_electrical": False})
    runs = [report.load_run(p) for p in report.find_runs([ex])]
    res = report.check_floors(runs, FLOORS)
    assert res["unconfirmed"] == []
    assert len(res["confirmed"]) == 1
    assert len(res["confirmed"][0]["samples"]) == 2

    report.print_ratchet(res, runs)
    out = capsys.readouterr().out
    assert "REGRESSION (2 samples) — CONFIRMED" in out


def test_a_layer_that_never_passed_is_not_a_regression(tmp_path):
    """A plain FAIL on an unfloored layer is a known-red, not a regression —
    that distinction is the whole point of the ratchet."""
    ex = tmp_path / "examples"
    _run(ex, "alpha", "20260202_000000Z_sonnet_abc1234",
         layers={"L0_process": True, "L1_electrical": True,
                 "L4_legibility": False})
    runs = [report.load_run(p) for p in report.find_runs([ex])]
    res = report.check_floors(runs, FLOORS)
    assert res["confirmed"] == [] and res["unconfirmed"] == []


def test_a_layer_that_disappeared_counts_as_below_floor(tmp_path):
    """Deleting a graded layer from a rubric would otherwise be a silent way to
    stop failing it."""
    ex = tmp_path / "examples"
    _run(ex, "alpha", "20260202_000000Z_sonnet_abc1234",
         layers={"L0_process": True})
    runs = [report.load_run(p) for p in report.find_runs([ex])]
    res = report.check_floors(runs, FLOORS)
    assert len(res["unconfirmed"]) == 1
    assert res["unconfirmed"][0]["samples"][0]["verdict"] == "absent"


def test_passing_unfloored_layer_is_a_raise_candidate_only(tmp_path):
    ex = tmp_path / "examples"
    _run(ex, "alpha", "20260202_000000Z_sonnet_abc1234",
         layers={"L0_process": True, "L1_electrical": True, "tht": True})
    runs = [report.load_run(p) for p in report.find_runs([ex])]
    res = report.check_floors(runs, FLOORS)
    assert [c["layer"] for c in res["raise_candidates"]] == ["tht"]


def test_propose_floors_never_writes(tmp_path):
    ex = tmp_path / "examples"
    _run(ex, "alpha", "20260202_000000Z_sonnet_abc1234",
         layers={"L0_process": True, "L1_electrical": True, "tht": True})
    runs = [report.load_run(p) for p in report.find_runs([ex])]
    before = report.FLOORS_FILE.read_text()
    proposed = report.propose_floors(runs, FLOORS)
    assert proposed["floors"]["alpha"]["layers"]["tht"]["verdict"] == "pass"
    # Existing floors keep their original provenance rev, not the new run's.
    assert proposed["floors"]["alpha"]["layers"]["L0_process"]["rev"] == "old1111"
    assert report.FLOORS_FILE.read_text() == before
    assert FLOORS["floors"]["alpha"]["layers"].get("tht") is None


# --- exit codes --------------------------------------------------------------
@pytest.mark.parametrize("layers,expected_rc", [
    ({"L0_process": True, "L1_electrical": True}, 0),
    ({"L0_process": True, "L1_electrical": False}, 3),   # 1 sample, unconfirmed
])
def test_ratchet_exit_codes(tmp_path, monkeypatch, layers, expected_rc, capsys):
    ex = tmp_path / "examples"
    _run(ex, "alpha", "20260202_000000Z_sonnet_abc1234", layers=layers)
    floors_file = tmp_path / "floors.json"
    floors_file.write_text(json.dumps(FLOORS))
    monkeypatch.setattr(report, "FLOORS_FILE", floors_file)
    monkeypatch.setattr(sys, "argv", [
        "report.py", "--ratchet", "--examples-dir", str(ex),
        "--runs-dir", str(tmp_path / "nonexistent")])
    assert report.main() == expected_rc
    capsys.readouterr()


def test_confirmed_regression_exits_one(tmp_path, monkeypatch, capsys):
    ex = tmp_path / "examples"
    _run(ex, "alpha", "20260202_000000Z_sonnet_abc1234",
         layers={"L0_process": True, "L1_electrical": False})
    _run(ex, "alpha", "20260203_000000Z_opus_abc1234", model="opus",
         layers={"L0_process": True, "L1_electrical": False})
    floors_file = tmp_path / "floors.json"
    floors_file.write_text(json.dumps(FLOORS))
    monkeypatch.setattr(report, "FLOORS_FILE", floors_file)
    monkeypatch.setattr(sys, "argv", [
        "report.py", "--ratchet", "--examples-dir", str(ex),
        "--runs-dir", str(tmp_path / "nonexistent")])
    assert report.main() == 1
    capsys.readouterr()


# --- the tracked artifacts must stay in sync with reality --------------------
def test_tracked_group_map_partitions_the_live_tool_surface():
    """``tool_groups.json`` must cover every live tool exactly once.

    This is the drift guard: a new tool that nobody classifies would otherwise
    quietly land in ``(ungrouped)``, and a renamed one would leave a stale
    entry that inflates a group's size.

    Delegates to ``report.partition_drift`` — the SAME function the always-run
    CI canary calls (``report.py --check-tool-groups``), so the two can never
    disagree about what "in sync" means. The failure message names the offending
    tools instead of diffing two 163-element sorted lists (SR-719).
    """
    drift = report.partition_drift()
    assert not any(drift.values()), "\n" + report.format_partition_drift(drift)


# --- the drift guard itself (SR-719) ------------------------------------------
# These run on synthetic input, so they pin the DETECTION and the MESSAGE
# without importing the live server. The four incidents in SR-719 were all "the
# author never learned what was missing" — the message is the deliverable here,
# not just the boolean.

def test_partition_drift_detects_the_644_shape():
    """SR-644: three thermal tools added, tool_groups.json never updated."""
    drift = report.partition_drift(
        ["analyze_thermal_tool", "extract_chip_thermal_data_tool",
         "rank_thermal_via_arrays_tool"],
        {"groups": {"thermal": {"tools": ["analyze_thermal_tool"]}}})
    assert drift["unmapped"] == ["extract_chip_thermal_data_tool",
                                 "rank_thermal_via_arrays_tool"]
    assert drift["stale"] == [] and drift["duplicates"] == []


def test_partition_drift_detects_stale_and_duplicate_entries():
    drift = report.partition_drift(
        ["a"], {"groups": {"g1": {"tools": ["a", "gone"]},
                           "g2": {"tools": ["a"]}}})
    assert drift["stale"] == ["gone"]
    assert drift["duplicates"] == [("a", "g1", "g2")]


def test_partition_drift_is_empty_when_in_sync():
    drift = report.partition_drift(
        ["a", "b"], {"groups": {"g1": {"tools": ["a"]}, "g2": {"tools": ["b"]}}})
    assert not any(drift.values())
    assert "partitions the live surface" in report.format_partition_drift(drift)


def test_drift_message_is_paste_ready():
    """The whole point of SR-719 option 3: name the tools and emit the JSON to
    paste, so the fix is mechanical rather than an investigation."""
    msg = report.format_partition_drift(report.partition_drift(
        ["newly_added_tool"], {"groups": {"g": {"tools": []}}}))
    assert "newly_added_tool" in msg
    assert '"tools": [' in msg              # a JSON fragment, not prose
    assert "tool_groups.json" in msg        # says WHERE to paste it
    # and it must be valid JSON once wrapped in an object
    assert json.loads("{" + msg.split("\n", 1)[1] + "}") == {
        "tools": ["newly_added_tool"]}


def test_tracked_floors_reference_runs_that_exist():
    floors = json.loads(report.FLOORS_FILE.read_text())
    runs = {p.name for p in report.find_runs([report.EVALS_DIR / "examples"])}
    for scenario, spec in floors["floors"].items():
        for layer, floor in spec["layers"].items():
            assert floor["verdict"] in report._RANK, (scenario, layer)
            assert floor["run"] in runs, (scenario, layer, floor["run"])


def test_ipc_exclusion_is_the_17_tools_the_decision_names():
    """SR-528 excluded exactly the tools that need a board open in the PCB
    editor: the mutating ``ipc_*`` family plus the four kipy-backed query
    tools. ``ipc_check`` / ``ipc_batch_status`` answer headless, so they stay
    in the denominator."""
    groups = report.load_groups()
    ipc = groups["groups"]["interactive_ipc"]
    assert ipc["excluded"] is True and ipc["exclusion_issue"] == 528
    assert len(ipc["tools"]) == 17
    assert {"find_footprints", "describe_net", "describe_region",
            "board_summary"} <= set(ipc["tools"])
    assert "ipc_check" not in ipc["tools"]
    assert "ipc_batch_status" not in ipc["tools"]

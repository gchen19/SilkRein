"""#498 — ask a running ``build_project`` what it is doing.

The owner's decision: no default time limit; a stop is reported with its reason; and a
caller can ask a running build for its stage, its counts, its best result so far and the
files already on disk. What these hold:

* the record (``silkrein.core.build_status``): stages, counts, one file replaced
  atomically, silent when nothing is recording, never in the way of a build;
* a status whose process is gone reads ``dead``, one that cannot be checked says so;
* through the MCP tools: a build answers while it runs, a killed first build leaves the
  board and project files and a status that reads ``dead``, a rebuild that is refused
  leaves the last good bundle;
* ``lever_selection.stopped_early``: the search's own trial limits are reported, on a
  memoised answer too.
"""
from __future__ import annotations

import inspect
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from silkrein.core import build_status, inflight
from silkrein.schematic.authoring.sch_gd import open_lanes, search_stops, work_bound

_TREE = Path(__file__).resolve().parents[1]
_RC = Path(__file__).parent / "data" / "build_latency_3260" / "rc_filter_masked.json"
_G0 = Path(__file__).parent / "data" / "build_budget_498" / "g0_node.json"
_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli")


@pytest.fixture(autouse=True)
def _own_registry(monkeypatch):
    monkeypatch.setattr(build_status, "_RECORDS", [])


def _only(out_dir, name="p") -> dict:
    (view,) = build_status.status(out_dir, name)
    return view


def _on_disk(out_dir, name="p") -> dict:
    return json.loads(build_status.status_path(out_dir, name).read_text())


# -- the record ---------------------------------------------------------------------

def test_nothing_recording_nothing_happens(tmp_path):
    build_status.enter("schematic")
    build_status.doing("x")
    build_status.count("lever_candidates", 1, 2, "builds")
    build_status.best({}, (0, 0, 0, 0))
    build_status.sheet("a", 1, 2)
    build_status.note(board_first="written")
    with build_status.stage_held("board_first"):
        pass
    assert build_status.status() == [] and build_status.status(tmp_path) == []


def test_a_running_record_says_stage_counts_best_and_files(tmp_path, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(build_status, "_clock", lambda: now[0])
    (tmp_path / "p.kicad_sch").write_text("old")
    (tmp_path / "other.kicad_sch").write_text("another project")
    with build_status.recording(tmp_path, "p"):
        now[0] = 1002.0
        build_status.enter("schematic_search")
        build_status.count("lever_candidates", 12, 180, "candidate builds")
        build_status.doing("offering lever pin_anchor")
        build_status.best({"pin_anchor": True}, (0, 1, 17, 12), cost=177.06)
        (tmp_path / "p.kicad_pcb").write_text("new")
        now[0] = 1042.0
        view = _only(tmp_path)
        assert (view["state"], view["stage"]) == ("running", "schematic_search")
        assert view["process_alive"] is True
        assert (view["seconds_in_stage"], view["seconds_total"]) == (40.0, 42.0)
        assert view["last_update_seconds_ago"] == 40.0
        assert view["counts"]["lever_candidates"] == {
            "count": 12, "limit": 180, "unit": "candidate builds"}
        assert view["best_so_far"] == {"levers": {"pin_anchor": True}, "lethal": 0, "hard": 1,
                                       "soft": 17, "cosmetic": 12, "legibility_cost": 177.1,
                                       "ship_checked": False}
        assert view["files_on_disk"] == {"p.kicad_pcb": {"written_by_this_build": True},
                                         "p.kicad_sch": {"written_by_this_build": False}}
        assert view["stages_done"] == [{"stage": "reading_spec", "seconds": 2.0}]
        assert "12 of at most 180 candidate builds" in view["summary"]
    view = _only(tmp_path)
    assert view["state"] == "finished" and "stage" not in view
    now[0] = 9999.0
    assert _only(tmp_path)["seconds_total"] == 42.0          # an ended build's clock stops


def test_a_new_sheet_starts_its_own_counts(tmp_path):
    with build_status.recording(tmp_path, "p"):
        build_status.count("lever_candidates", 40, 180, "candidate builds")
        build_status.best({}, (0, 0, 0, 0))
        build_status.sheet("mcu", 2, 3)
        view = _only(tmp_path)
        assert view["sheet"] == {"name": "mcu", "number": 2, "of": 3}
        assert view["counts"] == {} and view["best_so_far"] is None


def test_a_held_stage_keeps_the_stages_entered_inside_it_out(tmp_path):
    with build_status.recording(tmp_path, "p"):
        with build_status.stage_held("board_first"):
            build_status.enter("board")
            assert _only(tmp_path)["stage"] == "board_first"
        build_status.enter("schematic")
        assert [s["stage"] for s in _only(tmp_path)["stages_done"]] == [
            "reading_spec", "board_first"]


def test_an_exception_is_recorded_and_raised(tmp_path):
    boom = RuntimeError("no such symbol")
    with pytest.raises(RuntimeError), build_status.recording(tmp_path, "p"):
        raise boom
    view = _only(tmp_path)
    assert view["state"] == "failed" and view["reason"] == "RuntimeError: no such symbol"


def test_the_file_is_replaced_whole_and_not_on_every_call(tmp_path, monkeypatch):
    replaced = []
    real = os.replace
    monkeypatch.setattr(build_status.os, "replace",
                        lambda a, b: (json.loads(Path(a).read_text()), replaced.append(b),
                                      real(a, b)))
    with build_status.recording(tmp_path, "p"):
        build_status.enter("schematic_search")
        for i in range(500):
            build_status.count("lever_candidates", i, 1000, "candidate builds")
        assert 1 <= len(replaced) <= 3
    assert _on_disk(tmp_path)["counts"]["lever_candidates"]["count"] == 499
    assert [p.name for p in tmp_path.iterdir()] == ["p.kicad_mcp.build_status.json"]


def test_a_build_refused_on_its_spec_leaves_no_file(tmp_path):
    """The same process still answers; a refusal that wrote nothing keeps writing nothing."""
    with build_status.recording(tmp_path, "p") as rec:
        assert _only(tmp_path)["stage"] == "reading_spec"
        rec.change(state="refused", reason="unknown lever")
    assert not list(tmp_path.iterdir())
    assert _only(tmp_path)["state"] == "refused"


def test_a_build_its_client_gave_up_on_says_so(tmp_path):
    with inflight.begin("build_project") as token, build_status.recording(tmp_path, "p"):
        build_status.enter("schematic_search")
        assert "client_cancelled" not in _only(tmp_path)
        token.cancel()
        assert _only(tmp_path)["client_cancelled"] is True
    assert "client_cancelled" not in _only(tmp_path)       # it has ended


def test_a_status_that_cannot_be_written_never_stops_a_build(tmp_path, monkeypatch):
    with build_status.recording(tmp_path / "not_there", "p"):
        build_status.enter("schematic")
        assert _only(tmp_path / "not_there")["stage"] == "schematic"     # still answers
    assert not (tmp_path / "not_there").exists()

    def _full(*_a):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(build_status.os, "replace", _full)
    with build_status.recording(tmp_path, "p"):
        build_status.enter("schematic")


def test_an_older_build_of_the_project_does_not_write_over_a_newer_one(tmp_path):
    old = build_status.recording(tmp_path, "p")
    old.__enter__()
    build_status._RECORDS[0].data["started_at"] -= 5
    with build_status.recording(tmp_path, "p"):
        build_status.enter("schematic_search")
        build_status._RECORDS[0].enter("board")
        assert _on_disk(tmp_path)["stage"] == "schematic_search"
        assert [v["stage"] for v in build_status.status(tmp_path)] == [
            "schematic_search", "board"]                      # both are said to run
    old.__exit__(None, None, None)


# -- dead or alive --------------------------------------------------------------------

def _left_running(tmp_path, monkeypatch, **process) -> dict:
    """The view of a "running" file this process has no record of."""
    with build_status.recording(tmp_path, "p"):
        build_status.enter("schematic_search")
        data = _on_disk(tmp_path)
    data["process"].update(process)
    build_status.status_path(tmp_path, "p").write_text(json.dumps(data))
    monkeypatch.setattr(build_status, "_RECORDS", [])
    return _only(tmp_path)


def test_a_file_whose_process_is_gone_reads_dead(tmp_path, monkeypatch):
    proc = subprocess.Popen([sys.executable, "-c", "pass"], stdin=subprocess.DEVNULL)
    proc.wait()
    view = _left_running(tmp_path, monkeypatch, pid=proc.pid)
    assert view["state"] == "dead" and view["process_alive"] is False
    assert view["stage"] == "schematic_search"                # where it died


def test_a_reused_pid_is_not_taken_for_the_build(tmp_path, monkeypatch):
    view = _left_running(tmp_path, monkeypatch, started="another start time")
    assert view["state"] == "dead"


def test_a_live_process_reads_running_from_its_file(tmp_path, monkeypatch):
    view = _left_running(tmp_path, monkeypatch)
    assert view["state"] == "running" and view["process_alive"] is True


def test_a_file_from_another_machine_is_not_judged(tmp_path, monkeypatch):
    view = _left_running(tmp_path, monkeypatch, machine="elsewhere")
    assert view["state"] == "running" and view["process_alive"] is None


def test_a_damaged_file_is_no_build(tmp_path):
    build_status.status_path(tmp_path, "p").write_text("{")
    assert build_status.status(tmp_path) == []


# -- the MCP tools ----------------------------------------------------------------------

def _rc() -> dict:
    return json.loads(_RC.read_text())["spec"]


def test_the_tool_has_no_default_budget_and_keeps_its_signature():
    from kicad_mcp.tools import authoring
    params = inspect.signature(authoring.build_project).parameters
    assert params["build_budget_seconds"].default is None
    assert list(params)[:3] == ["spec", "out_dir", "project_name"]
    from silkrein.authoring.authoring.project_builder import build_project
    assert inspect.signature(build_project).parameters["build_budget_seconds"].default is None


def test_the_status_tool_says_when_there_is_nothing(tmp_path):
    from kicad_mcp.tools import authoring
    got = authoring.build_status(str(tmp_path))
    assert got["ok"] and got["builds"] == [] and "no build on record" in got["note"]


@_kicad
def test_a_build_answers_while_it_runs(tmp_path):
    from kicad_mcp.tools import authoring
    result: dict = {}
    job = threading.Thread(target=lambda: result.update(
        authoring.build_project(_rc(), str(tmp_path / "rc"), project_name="rc",
                                sheet_layout="search")))     # #366: the stages of the search
    job.start()
    seen: dict = {}
    while job.is_alive():
        for b in authoring.build_status(str(tmp_path / "rc"), "rc")["builds"]:
            if b["state"] == "running":
                seen[b["stage"]] = b
        time.sleep(0.02)
    job.join()
    assert result["ok"] and "build_budget" not in result
    # A stage of the schematic work, seen while it ran. Which one depends on the
    # process: the lever pick is memoised per spec, so when another test in this
    # worker has built this spec there is no ``schematic_search`` stage and no
    # candidate count (hosted CI, shard 12/20), only the rescue and the write.
    during = [s for s in ("schematic_search", "schematic_rescue") if s in seen]
    assert during, sorted(seen)
    files = seen[during[0]]["files_on_disk"]
    assert files["rc.kicad_pcb"]["written_by_this_build"]       # the board came first
    assert files["rc.kicad_pro"]["written_by_this_build"]
    assert "rc.kicad_sch" not in files
    (done,) = authoring.build_status(str(tmp_path / "rc"))["builds"]
    assert done["state"] == "finished" and done["board_first"] == "written"
    if "schematic_search" in seen:
        assert done["counts"]["lever_candidates"]["count"] >= 1
    assert "rc.kicad_sch" in done["files_on_disk"]


@_kicad
def test_a_refused_first_build_names_the_files_it_left(tmp_path, monkeypatch):
    """A schematic refusal used to leave nothing. The board-first files are there now,
    and the refusal says so."""
    from silkrein.authoring.authoring import rule_sheet_stage
    from silkrein.core.sch_build_error import SchematicBuildError

    from kicad_mcp.tools import authoring

    def _refuse(*_a, **_k):
        raise SchematicBuildError("net_split", "opens a net")
    monkeypatch.setattr(rule_sheet_stage, "_emit_schematic_single", _refuse)
    kw = {"project_name": "rc", "sheet_layout": "search"}    # #366: only the search refuses
    got = authoring.build_project(_rc(), str(tmp_path), **kw)
    assert got["refused"] and Path(got["files"]["pcb"]).is_file(), got
    (view,) = authoring.build_status(str(tmp_path))["builds"]
    assert view["state"] == "refused" and view["reason"] == "opens a net"
    # ... and a rebuild leaves the bundle that is there until its own board is ready
    before = (tmp_path / "rc.kicad_pcb").stat().st_mtime_ns
    again = authoring.build_project(_rc(), str(tmp_path), **kw)
    assert again["refused"] and not again["files"].get("pcb")
    assert (tmp_path / "rc.kicad_pcb").stat().st_mtime_ns == before


@_kicad
def test_the_board_first_write_changes_no_file(tmp_path):
    from silkrein.authoring.authoring.project_builder import build_project
    build_project(_rc(), tmp_path / "plain", project_name="rc")
    build_project(_rc(), tmp_path / "first", project_name="rc", board_first=True)
    for ext in ("kicad_sch", "kicad_pcb", "kicad_pro"):
        assert ((tmp_path / "plain" / f"rc.{ext}").read_bytes()
                == (tmp_path / "first" / f"rc.{ext}").read_bytes()), ext


_CHILD = """
import json, sys
from kicad_mcp.tools import authoring
authoring.build_project(json.load(open(sys.argv[1])), sys.argv[2], project_name="g0",
                        sheet_layout="search")
"""


@_kicad
@pytest.mark.skipif(sys.platform == "win32", reason="SIGKILL")
def test_a_killed_first_build_leaves_its_board_and_reads_dead(tmp_path):
    """The issue's first run: cut off after minutes, nothing on disk, nothing to ask."""
    out = tmp_path / "g0"
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(
        filter(None, [str(_TREE), os.environ.get("PYTHONPATH")]))}
    with subprocess.Popen([sys.executable, "-W", "ignore", "-c", _CHILD, str(_G0), str(out)],
                          env=env, cwd=str(_TREE), stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
        try:
            view: dict = {}
            deadline = time.monotonic() + 240
            while view.get("stage") != "schematic_search":
                assert proc.poll() is None and time.monotonic() < deadline, view
                time.sleep(0.2)
                view = next(iter(build_status.status(out, "g0")), {})
            assert view["state"] == "running" and view["process_alive"] is True
        finally:
            proc.send_signal(signal.SIGKILL)
    view = _only(out, "g0")
    assert view["state"] == "dead" and view["stage"] == "schematic_search"
    assert view["files_on_disk"]["g0.kicad_pcb"]["written_by_this_build"]
    assert view["files_on_disk"]["g0.kicad_pro"]["written_by_this_build"]
    assert (out / "g0.kicad_pcb").read_text().rstrip().endswith(")")


# -- a stop is reported --------------------------------------------------------------------

def test_a_trial_limit_is_a_reported_stop():
    with search_stops.collecting() as got:
        assert not search_stops.at_limit("open_lanes", 31, 32, "lane shifts tried")
        assert got == {}
        assert search_stops.at_limit("open_lanes", 32, 32, "lane shifts tried")
    assert list(got.values()) == [{"stage": "open_lanes", "reason": "trial_limit", "count": 32,
                                   "limit": 32, "unit": "lane shifts tried"}]
    assert search_stops.at_limit("open_lanes", 32, 32, "x")       # nobody listening: no error


def test_a_selection_lists_what_it_left_untried_and_nothing_otherwise():
    class _Res:
        def __init__(self):
            self.lever_selection = {"ran": True}

    @search_stops.reported
    def select(stop):
        if stop:
            search_stops.note("ship_guard", "trial_limit", count=4, limit=4)
        return _Res()
    assert select(False).lever_selection == {"ran": True}
    assert select(True).lever_selection["stopped_early"] == [
        {"stage": "ship_guard", "reason": "trial_limit", "count": 4, "limit": 4}]


def test_a_memoised_lane_search_still_says_it_stopped(monkeypatch):
    """The second bare build of a spec in one process is answered by the memo."""
    monkeypatch.setattr(open_lanes, "_AFTER_RESCUE", {})
    monkeypatch.setattr(open_lanes, "_SEARCH_STOPS", {})
    spec = _rc()

    @open_lanes._keeping_stops
    def _search(_spec, _circuit, combo, _stop):
        search_stops.at_limit("open_lanes", 32, 32, "lane shifts tried")
        return dict(combo)
    monkeypatch.setattr(open_lanes, "search", _search)
    for _ in range(2):
        with search_stops.collecting() as got:
            open_lanes.after_rescue(spec, {}, None)
        assert ("open_lanes", "trial_limit") in got


def test_a_candidate_that_does_not_build_is_counted(monkeypatch):
    from silkrein.schematic.authoring.sch_gd import registry_frames

    def _broken(*_a):
        raise RuntimeError
    monkeypatch.setattr(registry_frames, "_build_candidate", _broken)
    with work_bound.sweeping() as sweep, pytest.raises(RuntimeError):
        registry_frames._bounded_build({}, None, {}, None)
    assert sweep.failed == 1

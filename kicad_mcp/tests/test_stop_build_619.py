"""#619 — tell a running ``build_project`` to finish with the best sheet it has.

What these hold:

* the request (``silkrein.core.build_stop``): it reaches a build of this process and one
  of another, only the build it names obeys it, and it leaves no file behind;
* the search stops at the checks a deadline uses, whoever asked first is named, and a
  build nobody asks to stop is untouched;
* through the MCP tools: a stop once a pick exists writes a complete project with a clean
  ERC, sooner than the whole search; a stop before the first pick is a refusal that
  leaves the board files and no sheet; a cut-short pick is kept nowhere.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from silkrein.core import build_status, build_stop
from silkrein.core.sch_build_error import SchematicBuildError
from silkrein.schematic.authoring.sch_gd import (
    build_deadline,
    glue,
    registry_rescue,
    registry_select,
    search_stops,
    stopped_rescue,
)
from silkrein.schematic.authoring.sch_gd.verification import golden

_TREE = Path(__file__).resolve().parents[1]
_RC = Path(__file__).parent / "data" / "build_latency_3260" / "rc_filter_masked.json"
_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli")


@pytest.fixture(autouse=True)
def _own_registry(monkeypatch):
    monkeypatch.setattr(build_status, "_RECORDS", [])


def _unbuilt(spec: dict, value: str) -> dict:
    """``spec`` with a resistor value no other test uses: the lever pick is memoised per
    spec, and a spec built before in this process has no search to stop."""
    next(p for p in spec["parts"] if p["ref"].startswith("R"))["value"] = value
    return spec


def _spec(value: str) -> dict:
    return _unbuilt(json.loads(_RC.read_text())["spec"], value)


def _request_file(out_dir, name="p") -> Path:
    return build_stop.request_path(build_status.status_path(out_dir, name))


# -- the request --------------------------------------------------------------------

def test_nothing_running_is_said_and_nothing_is_written(tmp_path):
    assert build_stop.asked() is False and build_stop.seconds_since() is None
    got = build_stop.request(tmp_path)
    assert got["ok"] is False and "no running build" in got["reason"]
    with build_status.recording(tmp_path, "p"):
        build_status.enter("schematic_search")
    assert build_stop.request(tmp_path)["ok"] is False                 # it has ended
    assert not _request_file(tmp_path).exists()


def test_a_build_of_this_process_is_asked_through_its_record(tmp_path):
    with build_status.recording(tmp_path, "p") as rec, build_stop.listening(rec):
        build_status.enter("schematic_search")
        assert build_stop.asked() is False
        got = build_stop.request(tmp_path)
        assert got["ok"] and got["asked"][0]["how"] == "in_process", got
        first = rec.data["stop"]
        assert build_stop.asked() is True
        build_stop.request(tmp_path, "p")                              # twice is once
        assert rec.data["stop"] == first
        assert not _request_file(tmp_path).exists()
        (view,) = build_status.status(tmp_path)
        assert view["stop"]["requested_in_stage"] == "schematic_search"
        assert "asked to stop" in view["summary"]


def test_two_projects_need_a_name(tmp_path):
    with build_status.recording(tmp_path, "a") as a, build_status.recording(tmp_path, "b") as b:
        got = build_stop.request(tmp_path)
        assert got["ok"] is False and got["projects"] == ["a", "b"]
        assert build_stop.request(tmp_path, "b")["ok"]
        assert a.data["stop"] is None and b.data["stop"]


def test_another_process_is_asked_through_a_file(tmp_path, monkeypatch):
    """The asking side has no record of the build, only its status file."""
    with build_status.recording(tmp_path, "p") as rec, build_stop.listening(rec):
        build_status.enter("schematic_search")
        with monkeypatch.context() as other:
            other.setattr(build_status, "_RECORDS", [])
            got = build_stop.request(tmp_path)
        assert got["asked"][0]["how"] == "request_file", got
        assert got["asked"][0]["process_alive"] is True
        assert rec.data["stop"] is None                                 # not read yet
        assert build_stop.asked() is True and rec.data["stop"]
        on_disk = json.loads(build_status.status_path(tmp_path, "p").read_text())
        assert on_disk["stop"]                                          # and it says so
    assert not _request_file(tmp_path).exists()


def test_a_request_for_an_earlier_build_is_not_obeyed(tmp_path, monkeypatch):
    with build_status.recording(tmp_path, "p"):
        build_status.enter("schematic_search")
        with monkeypatch.context() as other:
            other.setattr(build_status, "_RECORDS", [])
            assert build_stop.request(tmp_path)["ok"]
    assert _request_file(tmp_path).exists()                # that build died before reading it
    with build_status.recording(tmp_path, "p") as rec, build_stop.listening(rec):
        build_status.enter("schematic_search")
        assert build_stop.asked() is False
    assert not _request_file(tmp_path).exists()


def test_a_dead_build_is_not_asked(tmp_path, monkeypatch):
    with build_status.recording(tmp_path, "p"):
        build_status.enter("schematic_search")
        data = json.loads(build_status.status_path(tmp_path, "p").read_text())
    data["process"]["started"] = "another start time"
    build_status.status_path(tmp_path, "p").write_text(json.dumps(data))
    monkeypatch.setattr(build_status, "_RECORDS", [])
    assert build_stop.request(tmp_path)["ok"] is False


# -- the search's exit ----------------------------------------------------------------

def test_a_deadline_nobody_brings_forward_changes_nothing():
    with build_deadline.deadline(None, lambda: False) as d:
        assert not build_deadline.stop("lever_candidates")
        assert not build_deadline.interrupted("lever_search")
        build_deadline.refuse_without_pick()
        assert not build_deadline.cut_short() and build_deadline.selection_verdict() == {}
        assert build_deadline.report(d) is None


def test_a_request_is_the_same_exit_and_is_named():
    told = [False]
    with build_deadline.deadline(3600, lambda: told[0]), search_stops.collecting() as got:
        assert not build_deadline.stop("lever_candidates")
        told[0] = True
        assert build_deadline.cut_short() is False              # no check has read it yet
        assert build_deadline.interrupted("lever_search")
        assert build_deadline.cut_short() and build_deadline.requested()
        assert build_deadline.stop("legibility_rescue")
        assert build_deadline.selection_verdict() == {"reason": "stop_requested"}
    assert [r["stage"] for r in got.values()] == ["lever_search", "legibility_rescue"]
    assert {r["reason"] for r in got.values()} == {"stop_requested"}


def test_a_deadline_that_passed_first_keeps_its_name(monkeypatch):
    now, told = [0.0], [False]
    monkeypatch.setattr(build_deadline, "_clock", lambda: now[0])
    with build_deadline.deadline(10, lambda: told[0]):
        now[0] = 11
        assert build_deadline.stop("lever_candidates")
        told[0] = True
        assert build_deadline.stop("open_lanes") and not build_deadline.requested()
        assert build_deadline.selection_verdict()["reason"] == "deadline"
        build_deadline.refuse_without_pick()                    # the clock never refuses


def test_only_a_build_without_a_sheet_is_refused():
    with build_deadline.deadline(None, lambda: True):
        build_deadline.stop("lever_candidates")
        with pytest.raises(SchematicBuildError) as exc:
            build_deadline.refuse_without_pick()
        assert exc.value.code == "stopped_on_request"
        build_deadline.picked()                                 # an earlier sheet is done
        build_deadline.refuse_without_pick()


# -- the sheet that is written ----------------------------------------------------------

def test_only_a_request_buys_the_last_repair():
    """A clock that ran out grants no build; a caller's request grants the plain ladder,
    and the search stays cut short while it runs."""
    seen: list = []

    def rescue():
        seen.append((build_deadline.stop("legibility_rescue"), build_deadline.cut_short()))
    with build_deadline.deadline(1e-9):
        assert build_deadline.stop("lever_candidates")
        assert stopped_rescue.rescue_kwargs({})["max_builds"] == 0
        stopped_rescue.finish(rescue, {})
    with build_deadline.deadline(None, lambda: True), search_stops.collecting() as got:
        assert build_deadline.stop("lever_candidates")
        assert stopped_rescue.rescue_kwargs({})["max_builds"] > 0
        stopped_rescue.finish(rescue, {"rescue_truncated": True})
        assert build_deadline.stop("open_lanes")                  # only inside the repair
    assert seen == [(True, True), (False, True)]
    assert ("legibility_rescue", "stop_requested") in got


def test_the_guard_falls_back_to_the_repaired_build_only_after_a_request(monkeypatch):
    monkeypatch.setattr(glue, "_run_once", lambda *_a, **_k: "bare")

    def rescued(_spec, _combo, _res, _diag, _kwargs):
        return {"derake_body_ride": True}, "repaired"
    assert list(stopped_rescue.incumbents({}, {"a": True}, {}, rescued)) == [{"a": True}, {}]
    with build_deadline.deadline(None, lambda: True):
        build_deadline.stop("lever_candidates")
        assert list(stopped_rescue.incumbents({}, {"a": True}, {}, rescued)) == [
            {"a": True}, {"derake_body_ride": True}, {}]


# -- the MCP tools ----------------------------------------------------------------------

def _build(spec, out: Path, monkeypatch=None, *, stop_when=None) -> tuple[dict, float]:
    """One MCP build in a thread, asked to stop at the first check where
    ``stop_when(record)`` holds. The check runs in the build's own thread, so the moment
    does not depend on how fast the box is."""
    from silkrein.server.tools.build_control import stop_build

    from kicad_mcp.tools import authoring
    if stop_when is not None:
        real = build_stop.asked

        def asked():
            rec = build_status.open_record()
            if rec.data["stop"] is None and stop_when(rec):
                assert stop_build(str(out))["ok"]
            return real()
        monkeypatch.setattr(build_stop, "asked", asked)
    got: dict = {}
    t0 = time.monotonic()
    job = threading.Thread(target=lambda: got.update(
        authoring.build_project(spec, str(out), project_name="rc",
                                sheet_layout="search")))
    job.start()
    job.join()
    return got, time.monotonic() - t0


def _erc_errors(sch: Path) -> list:
    report = sch.with_suffix(".erc.json")
    subprocess.run(["kicad-cli", "sch", "erc", "--format", "json", "-o", str(report), str(sch)],
                   check=True, capture_output=True, stdin=subprocess.DEVNULL)
    return [v for s in json.loads(report.read_text())["sheets"] for v in s["violations"]
            if v["severity"] == "error"]


@_kicad
def test_a_stop_once_a_pick_exists_writes_a_complete_project_sooner(tmp_path, monkeypatch):
    # an LDO whose levers are all offered after the first pick (the RC filter has none)
    spec = _unbuilt(golden.load_spec("tlv70033"), "6k19")
    with monkeypatch.context() as m:
        got, stopped_s = _build(spec, tmp_path / "cut", m,
                                stop_when=lambda rec: rec.data["best_so_far"])
    assert got["ok"] is True, got
    did = got["stopped_on_request"]
    assert did["search_cut_short"] is True and did["stage"] == "schematic_search", did
    sel = got["lever_selection"]
    assert sel["reason"] == "stop_requested", sel
    assert any(r["reason"] == "stop_requested" for r in sel["stopped_early"]), sel
    assert any("stopped on request" in w for w in got["warnings"])
    assert got["netlist_partition"]["ok"] is True
    for ext in ("kicad_pro", "kicad_pcb", "kicad_sch"):
        assert (tmp_path / "cut" / f"rc.{ext}").is_file(), ext
    assert _erc_errors(tmp_path / "cut" / "rc.kicad_sch") == []
    (view,) = build_status.status(tmp_path / "cut")
    assert view["state"] == "finished" and view["stop"]["search_cut_short"] is True, view
    # kept nowhere: not memoised, not recorded for reuse
    kept = json.dumps([str(k) for k in (*registry_select._REGISTRY_COMBO_CACHE,
                                        *registry_rescue._RESCUE_COMBO_CACHE)])
    assert "6k19" not in kept
    assert "stop request" in got["schematic_reuse"]["reason"]
    assert not list((tmp_path / "cut").glob("*.reuse.json"))
    done = view["counts"]["lever_candidates"]["count"]

    # ... so the same spec is searched in full by the next build, which takes longer
    full, full_s = _build(spec, tmp_path / "full")
    assert "stopped_on_request" not in full
    assert full["lever_selection"]["reason"] == "selected", full["lever_selection"]
    (whole,) = build_status.status(tmp_path / "full")
    assert "stop" not in whole
    assert done < whole["counts"]["lever_candidates"]["count"]
    # the candidates both built are memoised for the second, and still it is the slower
    assert stopped_s < full_s


@_kicad
def test_a_stop_before_the_first_pick_is_a_refusal_with_the_board_on_disk(tmp_path,
                                                                          monkeypatch):
    got, _ = _build(_spec("6k28"), tmp_path, monkeypatch,
                    stop_when=lambda rec: rec.data["stage"] == "schematic_search")
    assert got["ok"] is False and got["refused"] is True, got
    assert got["error"]["code"] == "stopped_on_request", got
    assert Path(got["files"]["pcb"]).is_file() and Path(got["files"]["pro"]).is_file()
    assert not list(tmp_path.glob("*.kicad_sch*"))
    (view,) = build_status.status(tmp_path)
    assert view["state"] == "refused" and "stopped on request" in view["reason"], view
    assert view["stop"]["requested_in_stage"] == "schematic_search"


@_kicad
def test_a_stop_with_no_search_left_is_a_complete_build(tmp_path, monkeypatch):
    """A rebuild whose sheet is on record searches nothing."""
    from silkrein.authoring.authoring import project_builder
    from silkrein.server.tools.build_control import stop_build

    from kicad_mcp.tools import authoring
    spec = _spec("6k34")
    real = project_builder._emit_kept_board

    def late(*args, **kwargs):
        rec = build_status.open_record()
        if rec is not None and not rec.held:            # not the board-first write
            assert stop_build(str(tmp_path))["ok"]
        return real(*args, **kwargs)
    monkeypatch.setattr(project_builder, "_emit_kept_board", late)
    got = authoring.build_project(spec, str(tmp_path), project_name="rc", sheet_layout="search")
    assert got["ok"] and got["stopped_on_request"]["search_cut_short"] is False, got
    assert got["lever_selection"]["reason"] == "selected"
    assert any("complete build" in w for w in got["warnings"])


_CHILD = """
import json, sys
from kicad_mcp.tools import authoring
res = authoring.build_project(json.load(open(sys.argv[1])), sys.argv[2], project_name="g0",
                              sheet_layout="search")
print("RESULT " + json.dumps({k: res.get(k) for k in ("ok", "stopped_on_request")}))
"""


@_kicad
@pytest.mark.slow
def test_a_build_of_another_process_stops_on_the_issues_board(tmp_path):
    """The 15-part board that takes 15 min and more: asked from here once it has a pick, the
    server process that builds it writes a complete project."""
    from silkrein.server.tools.build_control import stop_build
    g0 = Path(__file__).parent / "data" / "build_budget_498" / "g0_node.json"
    out = tmp_path / "g0"
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(
        filter(None, [str(_TREE), os.environ.get("PYTHONPATH")]))}
    with subprocess.Popen([sys.executable, "-W", "ignore", "-c", _CHILD, str(g0), str(out)],
                          env=env, cwd=str(_TREE), stdin=subprocess.DEVNULL, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        try:
            view: dict = {}
            while not view.get("best_so_far"):
                assert proc.poll() is None, view
                time.sleep(0.5)
                view = next(iter(build_status.status(out, "g0")), {})
            asked = stop_build(str(out))
            assert asked["asked"][0]["how"] == "request_file", asked
            text, _ = proc.communicate(timeout=300)
        finally:
            proc.kill()
    got = json.loads(text.split("RESULT ")[1])
    assert got["ok"] and got["stopped_on_request"]["search_cut_short"] is True, got
    assert _erc_errors(out / "g0.kicad_sch") == []
    # what the search held at that point ships 5 HARD; the last repair clears them
    from kicad_mcp.tools import authoring
    lex = authoring.score_schematic(str(out / "g0.kicad_sch"), lens="eyeball")["lex"]
    assert lex[:2] == [0, 0], lex
    assert not list(out.glob("*stop_request*"))

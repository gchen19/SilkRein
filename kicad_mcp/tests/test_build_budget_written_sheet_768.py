"""#768 — the passes over the sheet that is written honour ``build_budget_seconds``.

A sheet above the selector's size gate is built once, with no search to stop, and the
passes that follow it (``trunk_destrike``, and the one-global-label promotion each of its
trials runs) score the whole sheet per trial. Nothing there read the build's deadline: a
56-part root sheet of a hierarchy took 70 s to build and 285 s in those passes, so a
150 s budget ran 390 s with ``search_cut_short: false``.

What these hold:

* inside ``build_deadline.writing()`` the two stages stop once the clock has passed, and
  the deadline names them; outside it, with no deadline, or for any other stage, the
  work bound reads no clock (a frame the search judges or memoises never depends on it);
* a destrike that starts after the deadline reads nothing, and one whose read the clock
  cut keeps nothing;
* a hierarchy built with a budget that is already spent scores no promotion choice, and
  still ships every sheet with one global label per promoted net, KiCad's netlist of it
  unchanged, and records none of it for reuse;
* the result names the longest stretch that ran with no deadline check, and a refusal
  of a budgeted build carries the same ``build_budget`` block (a sheet whose passes the
  clock cut can be one a strict gate refuses: complex_hierarchy at 120 s is).
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.authoring.authoring import build_budget
from silkrein.authoring.authoring.emit_scans import EmitBlockRefusal
from silkrein.authoring.authoring.project_builder import build_project
from silkrein.schematic.authoring.sch import one_global_label
from silkrein.schematic.authoring.sch_gd import build_deadline, trunk_destrike, work_bound

DS = Path(__file__).parent / "datasets" / "cross_sheet"
_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli")


@pytest.fixture
def clock(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(build_deadline, "_clock", lambda: now[0])
    return now


# -- the work bound and the clock ------------------------------------------------

def test_without_a_deadline_the_work_bound_reads_no_clock(monkeypatch):
    def no_clock():
        pytest.fail("the work bound read a clock with no deadline open")
    monkeypatch.setattr(build_deadline, "_clock", no_clock)
    with work_bound.stage("one_global_label"), build_deadline.writing():
        assert work_bound.take("one_global_label") is True
        assert work_bound.spent("one_global_label") is False
        assert work_bound.cut("one_global_label") is False


@pytest.mark.parametrize("name", sorted(work_bound.CLOCKED))
def test_a_clocked_stage_stops_at_the_deadline_on_the_written_sheet(clock, name):
    with build_deadline.deadline(10) as d, work_bound.stage(name):
        with build_deadline.writing():
            assert work_bound.take(name) is True
            clock[0] = 9.0
            assert work_bound.take(name) is True and not d.stopped
            clock[0] = 10.0
            assert work_bound.take(name) is False
            assert work_bound.spent(name) is True
            assert list(work_bound.each(name, "abc")) == []
        assert d.stopped == [name] and d.why == build_deadline.DEADLINE
        assert build_deadline.cut_short()


def test_outside_the_written_sheet_the_clock_ends_no_stage(clock):
    """A candidate build, a guard's lens or a probe may be kept in a memo that outlives
    the build: none of them may depend on when it was built."""
    with build_deadline.deadline(10) as d, work_bound.stage("one_global_label"):
        clock[0] = 500.0
        assert work_bound.take("one_global_label") is True
        assert work_bound.spent("one_global_label") is False
        assert d.stopped == []


def test_a_stage_that_is_not_clocked_keeps_its_count_past_the_deadline(clock):
    assert "glyph_off_label" not in work_bound.CLOCKED
    with build_deadline.deadline(10) as d, work_bound.stage("glyph_off_label"), \
            build_deadline.writing():
        clock[0] = 500.0
        assert work_bound.take("glyph_off_label") is True
        assert d.stopped == []


def test_a_stop_request_with_no_budget_reads_no_clock_here(monkeypatch):
    def no_clock():
        pytest.fail("an untimed deadline read the clock")
    with build_deadline.deadline(None, lambda: False):
        monkeypatch.setattr(build_deadline, "_clock", no_clock)
        with work_bound.stage("trunk_destrike"), build_deadline.writing():
            assert work_bound.take("trunk_destrike") is True


def test_the_deadline_names_its_longest_stretch_without_a_check(clock):
    with build_deadline.deadline(100) as d:
        assert build_deadline.unchecked(d) is None
        for number, name in build_deadline.sheets(["small", "root"]):
            clock[0] += 3.0
            build_deadline.stop("lever_candidates")
            if number == 2:
                clock[0] += 70.0                       # one build of a large sheet
                with build_deadline.writing():
                    build_deadline.overdue("trunk_destrike")
            assert d.sheet == name
        assert build_deadline.unchecked(d) == {
            "seconds": 70.0, "ended_at": "trunk_destrike", "sheet": "root"}
        clock[0] += 90.0                               # and nothing asks again
        assert build_deadline.unchecked(d) == {
            "seconds": 90.0, "ended_at": "the end of the build", "sheet": "root"}
    assert build_deadline.unchecked(None) is None


# -- the destrike ----------------------------------------------------------------

def _struck_sheet(monkeypatch, reads: list):
    """A geometry with one striking net, and a ``_Sheet`` whose reads are counted."""
    geometry = SimpleNamespace(labels=[object()], wires=[SimpleNamespace(net="SIG")],
                               label_last_resort={}, lanes_tried=False)
    net = SimpleNamespace(name="SIG", nodes=[("U1", "1"), ("U2", "1")])
    monkeypatch.setattr(trunk_destrike, "_convertible", lambda *_a: {"SIG": net})
    monkeypatch.setattr(trunk_destrike, "strikes_by_net", lambda _g: {"SIG": 2})
    monkeypatch.setattr(trunk_destrike, "_pin_tips",
                        lambda *_a: [((0.0, 0.0), (1.0, 0.0)), ((5.0, 0.0), (1.0, 0.0))])
    monkeypatch.setattr(trunk_destrike, "_convert", lambda *_a: reads.append("convert"))
    monkeypatch.setattr(trunk_destrike, "_record_last_resort", lambda *_a, **_k: None)
    monkeypatch.setattr(trunk_destrike._Sheet, "partition", lambda _s: "same")
    return geometry


def test_a_destrike_that_starts_after_the_deadline_reads_nothing(monkeypatch, clock):
    reads: list = []
    geometry = _struck_sheet(monkeypatch, reads)
    monkeypatch.setattr(trunk_destrike._Sheet, "read", lambda _s: reads.append("read"))
    with build_deadline.deadline(10) as d, build_deadline.writing():
        clock[0] = 11.0
        assert trunk_destrike.destrike_trunks(geometry, {}, None, None, {}) == []
    assert reads == [] and d.stopped == ["trunk_destrike"]


def test_a_destrike_read_the_clock_cut_keeps_no_conversion(monkeypatch, clock):
    """The read after a conversion is what the keep rule judges; when the clock ran out
    inside it (its promotion took first choices), the conversion is put back."""
    reads: list = []
    geometry = _struck_sheet(monkeypatch, reads)
    wires = list(geometry.wires)

    def read(_sheet):
        reads.append("read")
        if len([r for r in reads if r == "read"]) == 2:
            clock[0] = 11.0                             # the deadline passes in this read
            return ((0, 0, 0, 0), (0, 0, 0, 0), 0)      # better on every count
        return ((0, 1, 0, 0), (0, 1, 0, 0), 2)

    monkeypatch.setattr(trunk_destrike._Sheet, "read", read)
    with build_deadline.deadline(10) as d, build_deadline.writing():
        assert trunk_destrike.destrike_trunks(geometry, {}, None, None, {}) == []
    assert reads == ["read", "convert", "read"]
    assert geometry.wires == wires and d.stopped == ["trunk_destrike"]


def test_the_same_read_is_kept_with_time_left(monkeypatch, clock):
    reads: list = []
    geometry = _struck_sheet(monkeypatch, reads)
    results = iter([((0, 1, 0, 0), (0, 1, 0, 0), 2), ((0, 0, 0, 0), (0, 0, 0, 0), 0)])
    monkeypatch.setattr(trunk_destrike._Sheet, "read", lambda _s: next(results))
    with build_deadline.deadline(10) as d, build_deadline.writing():
        assert trunk_destrike.destrike_trunks(geometry, {}, None, None, {}) == ["SIG"]
    assert d.stopped == []


# -- the build -------------------------------------------------------------------

def _globals(sch: Path) -> dict[str, int]:
    out: dict[str, int] = {}
    for name in re.findall(r'^\t\(global_label "([^"]+)"', sch.read_text(), re.MULTILINE):
        out[name] = out.get(name, 0) + 1
    return out


@_kicad
def test_a_hierarchy_whose_budget_is_spent_scores_no_promotion_choice(tmp_path, monkeypatch):
    """The reproduction, at the size of a test: the budget is gone before the first sheet
    is drawn, so every pass over a written sheet runs after the deadline. Before #768 the
    promotion scored the choices of every net on every sheet, and the destrike read the
    sheet once per striking net."""
    spec = json.loads((DS / "mixed_local_and_global.spec.json").read_text())
    scored: list = []
    lex = one_global_label._lex
    monkeypatch.setattr(one_global_label, "_lex",
                        lambda *a, **k: (scored.append(1), lex(*a, **k))[1])
    res = build_project(spec, str(tmp_path), project_name="p", build_budget_seconds=1e-6)
    blk = res["build_budget"]
    assert blk["search_cut_short"] is True
    assert {"trunk_destrike", "one_global_label"} <= set(blk["stopped"])
    assert scored == [], f"{len(scored)} promotion choices were scored after the deadline"
    assert blk["longest_unchecked"]["sheet"] in {s["name"] for s in res["sub_sheets"]}
    promoted = 0
    for sub in res["sub_sheets"]:
        report = sub["one_global_label"]
        assert report["guard"] == "passed" and report["promoted"] == report["clock_cut"]
        marks = _globals(Path(sub["path"]))
        assert all(marks.get(n) == 1 for n in report["promoted"]), (sub["name"], marks)
        promoted += len(report["promoted"])
    assert promoted, "the fixture no longer promotes a sheet-local net"
    assert res["netlist_partition"]["ok"] is True
    assert "cut the search short" in str([s.get("schematic_reuse") for s in res["sub_sheets"]])


def test_an_overrun_names_the_longest_stretch_without_a_check(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(build_budget, "_clock", lambda: now[0])
    monkeypatch.setattr(build_deadline, "_clock", lambda: now[0])
    scope = build_budget.BudgetScope(100)
    with build_budget.search_deadline(scope):
        for _number, _name in build_deadline.sheets(["root"]):
            now[0] = 180.0
            with build_deadline.writing():
                assert build_deadline.overdue("one_global_label") is True
    out = build_budget.stamp(scope, {"warnings": []})
    assert out["build_budget"]["within"] is False
    assert out["build_budget"]["longest_unchecked"] == {
        "seconds": 180.0, "ended_at": "one_global_label", "sheet": "root"}
    said = out["warnings"][-1]
    assert "180 s" in said and "sheet 'root'" in said and "one_global_label" in said


def test_a_refusal_of_a_budgeted_build_carries_the_budget_block(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(build_budget, "_clock", lambda: now[0])
    monkeypatch.setattr(build_deadline, "_clock", lambda: now[0])
    scope = build_budget.BudgetScope(100)
    with pytest.raises(EmitBlockRefusal) as got, build_budget.search_deadline(scope), \
            build_budget.naming_files_left(scope, None):
        now[0] = 70.0
        with build_deadline.writing():
            assert build_deadline.overdue("trunk_destrike") is True
        raise EmitBlockRefusal("refused", gate="strict_wire_on_pin", stage="wire_on_pin",
                               items=[])
    blk = got.value.as_result()["build_budget"]
    assert blk["stopped"] == ["trunk_destrike"] and blk["search_cut_short"] is True
    assert blk["seconds"] == 100.0 and blk["elapsed_seconds"] == 70.0


def test_a_refusal_with_no_budget_carries_none():
    scope = build_budget.BudgetScope(None)
    with pytest.raises(EmitBlockRefusal) as got, build_budget.naming_files_left(scope, None):
        raise EmitBlockRefusal("refused", gate="g", stage="s", items=[])
    assert got.value.build_budget is None and "build_budget" not in got.value.as_result()

"""#908 — KRT 0.25's closing records are the run's tally.

A ``JSON_SUMMARY`` grades one pass. KRT 0.25 also grades the board it ships and
prints that as ``JSON_REGRADE``; ``JSON_LAPS_PUT_BACK`` names the summaries of
laps it undid, and ``JSON_SHIPPED_RULES`` the floor the run ended at. Upstream
0.25 stamps the plane finalize's one-net sub-run ``reconciliation-subset``.

Two real runs of the UFBGA-81 board (``datasets/bga_2549``) are recorded in
``datasets/krt_regrade_908``, cut to the lines the readers parse and without
the bulky summary keys no reader uses:

* ``…_657b8f1a_…``: the fork on 0.25.0, as ``diagnose_routability`` runs it;
* ``…_upstream_…``: 0.25.0 without the fork's changes, ``--max-ripup 3
  --escalation off``. Its finalize ripped PD12 and routed it again.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from silkrein.route.autorouter.routability_regrade import shipped_stats

from kicad_mcp.autorouter import routability as r
from kicad_mcp.autorouter.routability import diagnose_routability
from kicad_mcp.autorouter.routability_finalize import credit_finalize_closed
from tests.conftest import require_krt
from tests.test_diagnose_census_2572 import _fake_krt, ufbga81_board  # noqa: F401 — fixture

DATA = Path(__file__).parent / "datasets/krt_regrade_908"
FORK = (DATA / "ufbga81_krt_v0.25.0_657b8f1a_stdout.txt").read_text()
UPSTREAM = (DATA / "ufbga81_krt_v0.25.0_upstream_stdout.txt").read_text()
FORK_OPEN = {"+3V3", "PA1", "PB0", "PD1", "PD3"}


def _records(stdout: str, prefix: str) -> list[dict]:
    return [json.loads(line[len(prefix):]) for line in stdout.splitlines()
            if line.startswith(prefix)]


def _without(stdout: str, *prefixes: str) -> str:
    return "\n".join(ln for ln in stdout.splitlines() if not ln.startswith(prefixes))


def _line(**summary) -> str:
    return "JSON_SUMMARY: " + json.dumps(summary)


def _open(summary: dict) -> set[str]:
    return r._summary_net_names(summary, failed_only=True)


MAIN = _line(scope="run", successful=3, failed=1, routed_single=["A", "B", "C"],
             failed_single=["D"], failed_multipoint=[], min_clearance_used=0.2)
BANNER = "Plane finalize (#562): repairing 1 zone net(s) in-run: GND"


def _lap(routed: list[str], failed: list[str]) -> str:
    return _line(scope="reconciliation-subset", successful=len(routed), failed=len(failed),
                 routed_single=routed, failed_single=failed, failed_multipoint=[])


def _regrade(routed: list[str], failed: list[str], **more) -> str:
    return "JSON_REGRADE: " + json.dumps({
        "board": "file", "graded_nets": len(routed) + len(failed),
        "routed_single": routed, "failed_single": failed, "open_single": [],
        "failed_multipoint": [], "successful": len(routed), "failed": len(failed),
        "recovered": [], **more})


# --- a sub-run stamped 'reconciliation-subset' is never the whole run --------------

@pytest.mark.parametrize(("routed", "failed", "want_routed", "want_open"), [
    (["A"], [], {"A", "B", "C"}, {"D"}),          # ripped, and routed again
    ([], ["A"], {"B", "C"}, {"A", "D"}),          # ripped, and left open
    (["GND"], [], {"A", "B", "C", "GND"}, {"D"}),   # a net the main pass never named
])
def test_a_finalize_sub_run_stamped_subset_keeps_the_run(routed, failed, want_routed, want_open):
    s = r._reconciled_summary("\n".join([MAIN, BANNER, _lap(routed, failed)]))
    assert set(s["routed_single"]) == want_routed
    assert _open(s) == want_open
    assert s["min_clearance_used"] == 0.2


def test_a_lap_over_other_nets_keeps_the_run():
    """The same stamp on a lap after the finalize: it retried a net an earlier
    lap had ripped, so none of its nets are open in the tally."""
    s = r._reconciled_summary("\n".join([
        MAIN, "Final reconciliation: retrying 1 incomplete net(s): D",
        _lap(["D"], []), _lap(["B"], [])]))
    assert set(s["routed_single"]) == {"A", "B", "C", "D"} and not _open(s)


def test_the_recorded_upstream_run_is_not_read_as_one_net():
    """Read without the closing records, the main pass's nets must still be
    there. This came back as 1 net routed; KRT says 18."""
    s = _without(UPSTREAM, "JSON_REGRADE:", "JSON_SHIPPED_RULES:")
    scopes = [x["scope"] for x in _records(s, "JSON_SUMMARY: ")]
    assert scopes == ["run"] + ["reconciliation-subset"] * 3
    got = credit_finalize_closed(r._reconciled_summary(s), s)
    truth = _records(UPSTREAM, "JSON_REGRADE: ")[0]
    assert set(got["routed_single"]) == set(truth["routed_single"])
    assert _open(got) == set(truth["failed_single"])
    assert (got["successful"], got["failed"]) == (18, 14)


# --- JSON_REGRADE is the tally ------------------------------------------------------

@pytest.mark.parametrize("stdout", [FORK, UPSTREAM])
def test_the_tally_is_krts_own_final_count(stdout):
    s = credit_finalize_closed(r._reconciled_summary(stdout), stdout)
    m = _records(stdout, "JSON_SUMMARY_MIN: ")[0]
    assert (s["successful"], s["failed"]) == (m["routed"], m["failed"])
    assert len(s["routed_single"]) == len(set(s["routed_single"])) == m["routed"]
    assert _open(s) == set(m["failed_single"]) | set(m["open_single"])
    assert not set(s["routed_single"]) & _open(s)
    assert s["regrade"]["graded_nets"] == 32


def test_without_the_record_the_fold_still_names_every_net():
    """A run stopped early prints no re-grade; its laps are folded as before."""
    s = r._reconciled_summary(_without(FORK, "JSON_REGRADE:"))
    assert "regrade" not in s
    assert _open(s) == FORK_OPEN and len(set(s["routed_single"]) | _open(s)) == 32


def test_an_open_pad_of_a_net_krt_calls_failed_is_still_counted():
    """+3V3 has 16 of its 17 pads connected. The re-grade lists it under
    ``failed_single`` and leaves its pads out (67 of 67). The pad counts are
    what the placer scores, so the open pad must be in them, by name too."""
    rec = _records(FORK, "JSON_REGRADE: ")[0]
    assert rec["multipoint_pads_connected"] == rec["multipoint_pads_total"] == 67
    assert rec["pad_pairs"]["+3V3"] == {"total": 16, "connected": 15, "copper": True}
    s = r._reconciled_summary(FORK)
    assert (s["multipoint_pads_connected"], s["multipoint_pads_total"]) == (83, 84)
    pads = {m["net_name"]: [p["pad_number"] for p in m["failed_pads"]]
            for m in s["failed_multipoint"]}
    assert pads["+3V3"] == ["D3"]


def test_an_old_pad_list_is_not_kept():
    """The first pass left one pad of N open; the shipped board has two open."""
    main = _line(scope="run", successful=1, failed=1, routed_single=["A"], failed_single=[],
                 failed_multipoint=[{"net_name": "N", "failed_pads": [{"pad_number": "1"}]}],
                 multipoint_pads_total=5, multipoint_pads_connected=4)
    pairs = {"N": {"total": 4, "connected": 2, "copper": True}}
    s = r._reconciled_summary(main + "\n" + _regrade(
        ["A"], ["N"], pad_pairs=pairs, multipoint_pads_total=0, multipoint_pads_connected=0))
    assert s["failed_multipoint"] == [] and _open(s) == {"N"}
    assert (s["multipoint_pads_connected"], s["multipoint_pads_total"]) == (3, 5)


def test_a_net_broken_after_the_last_summary_is_open():
    s = r._reconciled_summary("\n".join([
        "  B: Already fully connected", MAIN, _lap(["D"], []),
        _regrade(["A", "D"], ["B", "C"], unowned_broken=["B"])]))
    assert set(s["routed_single"]) == {"A", "D"} and _open(s) == {"B", "C"}
    assert s["already_connected"] == []
    assert s["regrade"]["unowned_broken"] == ["B"]


def test_the_rescue_block_survives_the_regrade():
    """A net connected only below the board's rules is routed for KRT and a
    failure for us; the re-grade must not hide which nets those are."""
    main = MAIN[:-1] + ', "rescue": {"recovered": ["C"]}}'
    s = r._reconciled_summary(main + "\n" + _regrade(["A", "B", "C"], ["D"]))
    assert r._sub_rule_rescued(s) == ["C"]


def test_the_finalize_credit_does_not_overrule_the_regrade():
    """The finalize closed GND and the oracle agreed, then a later lap cut it."""
    main = _line(scope="run", successful=1, failed=2, routed_single=["A"],
                 failed_single=["C"], failed_multipoint=[{"net_name": "GND", "failed_pads": []}])
    before = [main, "Plane finalize (#562): repairing 1 zone net(s) in-run: GND",
              'JSON_ORACLE: {"available": true, "remaining": 0, "remaining_links": []}',
              "Final reconciliation: retrying 1 incomplete/custody net(s): C", _lap(["C"], [])]

    def read(*tail):
        stdout = "\n".join([*before, *tail])
        return credit_finalize_closed(r._reconciled_summary(stdout), stdout)

    assert read()["finalize_closed"] == ["GND"]
    cut = read(_regrade(["A", "C"], ["GND"]))
    assert _open(cut) == {"GND"} and "finalize_closed" not in cut
    assert (cut["successful"], cut["failed"]) == (2, 1)
    # Closed and still closed: named as before, and counted once.
    kept = read(_regrade(["A", "C", "GND"], [], recovered=["C", "GND"]))
    assert kept["finalize_closed"] == ["GND"]
    assert (kept["successful"], kept["failed"]) == (3, 0)
    assert kept["routed_single"].count("GND") == 1


def test_a_regrade_counts_only_after_the_last_summary():
    """One that a summary follows belongs to an earlier run in the same log,
    e.g. the route a plane script ran before it printed its own summary."""
    s = r._reconciled_summary("\n".join([MAIN, _regrade(["A"], ["B", "C", "D"]), MAIN]))
    assert set(s["routed_single"]) == {"A", "B", "C"} and "regrade" not in s
    planes = {"total_routes": 3, "min_clearance_used": 0.15}
    assert r._reconciled_summary("\n".join([
        MAIN, _regrade(["A"], ["B", "C", "D"]), _line(**planes)])) == planes


@pytest.mark.parametrize("line", ['JSON_REGRADE: {"routed_single": ["A"', "JSON_REGRADE: {}",
                                  "JSON_REGRADE: null"])
def test_a_cut_regrade_line_leaves_the_fold(line):
    stdout = "\n".join([MAIN, _lap(["D"], [])])
    assert r._reconciled_summary(stdout + "\n" + line) == r._reconciled_summary(stdout)


# --- laps KRT undid -----------------------------------------------------------------

def _put_back(n: int) -> str:
    return "JSON_LAPS_PUT_BACK: " + json.dumps({"summaries": n})


def test_an_undone_lap_is_not_read():
    laps = [MAIN, _lap(["D"], []), _lap([], ["A", "B"])]
    s = r._reconciled_summary("\n".join([*laps, _put_back(1)]))
    assert set(s["routed_single"]) == {"A", "B", "C", "D"} and not _open(s)
    s = r._reconciled_summary("\n".join([*laps, _put_back(2)]))
    assert s == r._reconciled_summary(MAIN)
    # ...and a rescue below the board's rules in an undone lap did not ship.
    rescued = _lap(["D"], [])[:-1] + ', "rescue": {"recovered": ["D"]}}'
    s = r._reconciled_summary("\n".join([MAIN, rescued, _put_back(1), _regrade(["A"], [])]))
    assert r._sub_rule_rescued(s) == []


def test_a_cut_summary_line_is_one_of_the_counted():
    s = r._reconciled_summary("\n".join([
        MAIN, _lap(["D"], []), 'JSON_SUMMARY: {"scope": "reconc', _put_back(1)]))
    assert "D" in s["routed_single"]


@pytest.mark.parametrize("line", ["JSON_LAPS_PUT_BACK: {}", 'JSON_LAPS_PUT_BACK: {"summ',
                                  _put_back(0)])
def test_a_put_back_line_that_names_none_drops_none(line):
    stdout = "\n".join([MAIN, _lap(["D"], [])])
    assert r._reconciled_summary(stdout + "\n" + line) == r._reconciled_summary(stdout)


# --- the floor the run ended at -----------------------------------------------------

def test_the_shipped_floor_replaces_the_first_summarys():
    main = MAIN[:-1] + (', "design_rules": {"count": 0, "held_open": {"D": 1}, '
                        '"via_rules": "old", "narrowed": []}}')
    rules = {"min_clearance_used": 0.15, "design_rules": {"count": 2, "narrowed": ["row"]}}

    def read(**more):
        return r._reconciled_summary(
            main + "\nJSON_SHIPPED_RULES: " + json.dumps({**rules, **more}))

    s = read(step_rules={"hole_rules": "new"})
    assert s["min_clearance_used"] == 0.15
    assert s["design_rules"] == {"count": 2, "narrowed": ["row"], "held_open": {"D": 1},
                                 "hole_rules": "new"}
    # Not graded on the shipped copper: the pass's own grade is the newest there is.
    assert read()["design_rules"]["via_rules"] == "old"


def test_other_scripts_summaries_take_no_route_records():
    stitch = 'STITCH_SUMMARY: {"vias": 5}'
    s = r._reconciled_summary("\n".join([stitch, _regrade(["A"], []), _put_back(1)]),
                              prefix="STITCH_SUMMARY:")
    assert s == {"vias": 5}


# --- the probe, and KRT's own reading --------------------------------------------------

def test_diagnose_reports_the_shipped_board(ufbga81_board, tmp_path, monkeypatch):  # noqa: F811
    _fake_krt(monkeypatch, tmp_path, FORK)
    out = diagnose_routability(ufbga81_board)
    assert out["ok"] is True and out["census"]["complete"] is True
    assert {f["net"] for f in out["failed"]} == FORK_OPEN
    got = out["summary"]
    assert (got["nets_routed"], got["nets_failed"]) == (27, 5)
    assert (got["pads_connected"], got["pads_total"]) == (83, 84)
    pads = {f["net"]: [p["pad"] for p in f["failed_pads"]] for f in out["failed"]}
    assert pads["+3V3"] == ["D3"]


@pytest.mark.krt
@pytest.mark.parametrize("undone", [0, 1, 3])
@pytest.mark.parametrize("graded", [True, False])
def test_our_reading_is_the_installed_krts(installed_merge, undone, graded):
    """The same log through KRT's ``merge_route_summaries``. The records are
    KRT's format, so a KRT that changes one goes red here."""
    stdout = FORK
    if undone:
        stdout = re.sub(r"^JSON_SHIPPED_RULES", _put_back(undone) + r"\n\g<0>", stdout,
                        count=1, flags=re.MULTILINE)
    if not graded:
        stdout = _without(stdout, "JSON_REGRADE:")
    ours, krt = r._reconciled_summary(stdout), installed_merge(stdout)
    assert ours["min_clearance_used"] == krt["min_clearance_used"]
    drop = {"held_open"}                     # per pass: ours is the first pass's
    assert ({k: v for k, v in ours["design_rules"].items() if k not in drop}
            == {k: v for k, v in krt["design_rules"].items() if k not in drop})
    if graded:
        for key in ("routed_single", "failed_single", "open_single", "successful", "failed"):
            assert ours[key] == krt[key], key
        for key in ("blockers", "boxed_in"):
            assert ({json.dumps(e, sort_keys=True) for e in ours[key]}
                    >= {json.dumps(e, sort_keys=True) for e in krt[key]}), key
    else:       # KRT then reports its last pass only; what that pass says is ours too
        assert set(krt["failed_single"]) <= _open(ours)


@pytest.fixture
def installed_merge():
    import importlib.util
    require_krt()
    route_py = r._resolve_script(r._find_krt_dir(), "route.py")
    path = route_py.parent / "route_summary.py"
    if r.KiCadRoutingToolsBackend().version.startswith("0.22"):
        pytest.skip("KRT 0.22 prints no closing records")
    spec = importlib.util.spec_from_file_location("_krt_route_summary_908", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.merge_route_summaries


def _gate(verdict: str) -> str:
    return "JSON_IMPROVEMENT_GATE: " + json.dumps({"lost": ["A"], "verdict": verdict})


def test_a_rejected_run_says_the_input_board_ships():
    """KRT put the input board back; the tally is the attempt's, and says so."""
    out = r._reconciled_summary("\n".join([MAIN, _gate("reject")]))
    assert out["routed_single"] == ["A", "B", "C"]
    assert out["shipped"] == "input board"
    assert "rejected" in out["shipped_note"]
    # an accepted run, and a gate line of an earlier run in the same log, say nothing
    assert "shipped" not in r._reconciled_summary("\n".join([MAIN, _gate("accept")]))
    assert "shipped" not in r._reconciled_summary("\n".join([MAIN, _gate("reject"), MAIN]))


def test_the_stats_of_a_rejected_run_name_no_routed_net():
    """An agent reads ``routed_single`` as copper on the board that it got."""
    stats = shipped_stats(r._reconciled_summary("\n".join([MAIN, _gate("reject")])))
    assert stats["routed_single"] == []
    assert stats["attempt_routed_single"] == ["A", "B", "C"]
    assert shipped_stats(r._reconciled_summary(MAIN)) == shipped_stats(None) == {}


def test_a_rescue_inside_the_finalize_is_kept():
    """A net the finalize's sub-run connected only below the board's rules."""
    sub = _line(scope="nested", successful=1, failed=0, routed_single=["A"],
                failed_single=[], failed_multipoint=[], rescue={"recovered": ["A"]})
    out = r._reconciled_summary("\n".join([MAIN, BANNER, sub]))
    assert out["rescue"]["recovered"] == ["A"]
    assert "A" in r._sub_rule_rescued(out)

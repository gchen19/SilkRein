"""#980 — what KRT 0.25.1's plan of the nets together changes for its callers.

KRT 0.25.1 finds the routes of a run's nets together before its main pass. Four
things here relied on that pass being the first to lay copper:

* a run with a net order (or a bend price) of the caller's: the plan weighs neither;
* the short fallback run of :func:`engines.route_krt`: the plan alone can outlast it;
* :func:`krt_progress`, which read minutes of planning as the setup;
* ``sub_rule_rescued``: the plan narrows a boxed net as the rescue does, and KRT's
  ``rescue`` block does not name that net.

The probe's own switch is pinned in ``test_diagnose_routability``.
"""
from __future__ import annotations

import io
import json
import re
import sys

import pytest
from silkrein.route import intent_krt as ik
from silkrein.route.autorouter import engines
from silkrein.route.autorouter import routability_summary as rs
from silkrein.route.autorouter.krt_run import (
    _Watcher,
    describe_progress,
    krt_progress,
    run_streamed,
)
from silkrein.route.autorouter.routability import KiCadRoutingToolsBackend
from silkrein.route.intent import validate_intent

from kicad_mcp.authoring.pcb import toys
from tests.conftest import require_krt

# Lines of a rp2040_min run, in KRT 0.25.1's own words.
SETUP = "Building base obstacle map...\n"
ROUNDS = """\
  plan round 1: 85 route(s) found, 6568 shared cell(s), 52 route(s) on shared ground, 5.7 s
  plan round 15: 8 route(s) found, 98 shared cell(s), 8 route(s) on shared ground, 59.6 s
  plan placing 550: 3 + 2 wait, 1 left, 198.9 s
"""
PLANNED = """\
  plan placed: 6 waited, 8 placings, 4 left ['+3V3', '+1V1', 'GPIO7', 'GPIO15'], 223.9 s
Plan: 49 of 53 net(s) routed by a plan made of them together (15 round(s), 166 via(s), 226.5 s)
Plan: 34 of 34 supply pad(s) with no via given one by the same plan
Plan: 0 of 2 net(s) the plan left with no route of their own routed first (1 turn(s), 8.5 s)
"""
MAIN = """\
[1/55] Routing USB_CONN_DM (id=18)
  Routed by the plan (7 segment(s), 0 via(s))
[2/55 (1 failed)] Routing GPIO8 (id=35)
"""


# --- progress -----------------------------------------------------------------

@pytest.mark.parametrize("line", ROUNDS.splitlines())
def test_a_run_cut_in_the_plan_says_it_is_planning(line):
    p = krt_progress(SETUP + line + "\n")
    assert p["phase"] == "planning" and p["single_ended"]["total"] is None
    assert "phase planning, plan of the nets together not finished" in describe_progress(p)


def test_the_round_the_plan_is_in_is_reported():
    p = krt_progress(SETUP + ROUNDS)
    assert p["plan"] == {"round": 15, "planned": None, "nets": None}
    assert "not finished (round 15)" in describe_progress(p)


def test_the_main_pass_after_the_plan_reads_as_before():
    p = krt_progress(SETUP + ROUNDS + PLANNED)
    assert p["phase"] == "planning"
    assert p["plan"] == {"round": 15, "planned": 49, "nets": 53}
    # "Plan gives way" comes after the main pass and does not lead back to the plan
    p = krt_progress(SETUP + ROUNDS + PLANNED + MAIN + "Multi-point Phase 3: Routing 2 tap\n"
                     "  Plan gives way to +1V1: 1 gap(s) joined (2 -> 1 part(s))\n")
    assert p["phase"] == "multipoint_taps"
    assert p["single_ended"] == {"attempted": 2, "total": 55, "failed": 1, "last_net": "GPIO8"}
    said = describe_progress(p)
    assert "plan of the nets together 49/53 nets, main pass 2/55 nets (1 failed)" in said


def test_a_run_without_a_plan_says_nothing_of_one():
    p = krt_progress(SETUP + MAIN)
    assert p["phase"] == "single_ended" and p["plan"] is None
    assert "plan" not in describe_progress(p)


def test_a_stop_read_as_the_plan_ends_is_a_main_pass_stop():
    log = SETUP + ROUNDS + PLANNED + "CHECKPOINT STOP (KICAD_STOP_FILE): /x.stop exists\n"
    assert krt_progress(log)["checkpoint_stop"] == {"before": "the next main-pass net"}


def test_a_plan_the_stop_ended_says_so():
    cut = ("Plan: ended by the stop file after 151.0 s; "
           "the nets it has no route for were not all asked\n")
    p = krt_progress(SETUP + ROUNDS + cut + PLANNED)
    assert p["plan"] == {"round": 15, "cut": True, "planned": 49, "nets": 53}
    assert "plan of the nets together cut short by the stop, 49/53 nets" in describe_progress(p)


# --- the time a second run is kept --------------------------------------------

#: A run that plans for ``PLAN_S`` (its first line ends round 1), then a quick main pass.
_PLANS = """\
import sys, time
time.sleep(float(sys.argv[1]))
print("  plan round 1: 85 route(s) found, 6568 shared cell(s), "
      f"52 route(s) on shared ground, {sys.argv[1]} s")
print("[1/2] Routing A (id=1)")
print("Multi-point Phase 3: Routing 141 tap connections")
time.sleep(30)
"""


def test_the_plan_does_not_count_as_main_pass(tmp_path):
    """The second run is made without the plan, so the time kept back for it is that of
    the main pass alone; counted in, a 2 s plan would keep the deadline at 4 s."""
    (tmp_path / "stub.py").write_text(_PLANS)
    out = tmp_path / "b.kicad_pcb"
    out.write_text("(kicad_pcb unrouted)")
    run = run_streamed([sys.executable, str(tmp_path / "stub.py"), "2.0"], pcb_out=out,
                       cwd=str(tmp_path), timeout_s=4.0,
                       extend_budget={"total_s": 6.0, "keep_min_s": 1.0, "keep_mult": 3.0})
    assert run.main_pass_s < 1.0 and run.extended_to_s is not None and run.budget_s > 4.0


@pytest.mark.parametrize("line, stopped_at", [
    ("  plan round 1: 2 route(s) found, 9 shared cell(s), 0 route(s) on shared ground, 0.0 s", 2.0),
    ("[1/2] Routing A (id=1)", 3.0)])
def test_a_run_still_planning_is_stopped_sooner(tmp_path, line, stopped_at):
    """It has its planned routes left to lay: twice the grace of a run in its main pass."""
    (tmp_path / "stub.py").write_text(
        "import os, sys, time\nprint(sys.argv[1], flush=True)\n"
        "while not os.path.exists(os.environ['KICAD_STOP_FILE']): time.sleep(0.05)\n")
    out = tmp_path / "b.kicad_pcb"
    out.write_text("(kicad_pcb unrouted)")
    run = run_streamed([sys.executable, str(tmp_path / "stub.py"), line], pcb_out=out,
                       cwd=str(tmp_path), timeout_s=4.0, stop_after_s=3.0)
    assert stopped_at <= run.stop_requested_s < stopped_at + 0.9 and not run.timed_out
    assert run.stop_due_s == stopped_at             # the due time reported is the one used


def test_a_plan_of_no_time_is_over_at_the_first_net(tmp_path):
    """A plan that rounds to 0.0 s: the main pass after it is not planning, and not taken for it."""
    watch = _Watcher(tmp_path / "log", tmp_path / "b.kicad_pcb", tmp_path / "c", 0.25,
                     tmp_path / "stop", stop_at_s=30.0, budget_s=40.0)
    watch.scan(io.StringIO("  plan round 1: 2 route(s) found, 0 shared cell(s), 0.0 s\n"))
    assert watch._plan_lead() == 10.0
    watch.scan(io.StringIO("[1/2] Routing A (id=1)\n"))
    assert watch.plan_s == 0.0 and watch._plan_lead() == 0.0
    watch.t0 -= 5.0                                 # five seconds of main pass later
    watch.scan(io.StringIO("[2/2] Routing B (id=2)\n"))
    assert watch.plan_s == 0.0


# --- the nets the plan narrows ------------------------------------------------

FIRST = ("  Routed first at grid 0.025: BOXED (16 segs, 0 vias, track 0.15/0.25)\n"
         "  Routed first at grid 0.025: A net (3) (4 segs, 1 vias, track 0.15)\n")


def _summary(**kw) -> str:
    return "JSON_SUMMARY: " + json.dumps(
        {"routed_single": ["A", "BOXED"], "failed_single": [], **kw}) + "\n"


def test_nets_routed_first_at_finer_sizes_count_as_rescued():
    s = rs._reconciled_summary(FIRST + _summary())
    assert rs._sub_rule_rescued(s) == ["A net (3)", "BOXED"]
    # named once when the rescue took the net up as well, and the rescue's own stay first
    s = rs._reconciled_summary(FIRST + _summary(rescue={"recovered": ["Z", "BOXED"]}))
    assert rs._sub_rule_rescued(s) == ["Z", "BOXED", "A net (3)"]


def test_a_net_routed_first_at_the_runs_own_grid_is_not_rescued():
    """KRT asks these nets at the run's own grid and sizes before the finer ones."""
    cmd = "CMD: python route.py in.kicad_pcb --verbose --grid-step 0.05 --max-ripup 8\n"
    own = "  Routed first at grid 0.05: SIG (3 segs, 0 vias, track 0.25)\n"
    s = rs._reconciled_summary(cmd + own + FIRST + _summary())
    assert rs._sub_rule_rescued(s) == ["A net (3)", "BOXED"]
    assert "plan_routed_first" not in rs._reconciled_summary(cmd + own + _summary())


def test_a_log_without_such_a_net_gives_the_same_summary():
    s = rs._reconciled_summary(PLANNED + _summary())
    assert "plan_routed_first" not in s and rs._sub_rule_rescued(s) == []


# --- runs with the plan off ---------------------------------------------------

def _args(intent: dict, speaks=lambda flag: True) -> dict:
    with ik.intent_krt_active(ik.compile_intent_krt(validate_intent(intent)[0])[0]):
        return ik.krt_route_args("/nowhere/r.kicad_pcb", None, speaks)


def test_a_net_order_turns_the_plan_off_and_a_price_does_not():
    bends = {"objective": {"bends": 4.0}}
    ordered = _args({"net_order": ["A"], **bends})
    assert ordered["env"] == {ik.DIRECT_FIRST_ENV: "0", ik.PLAN_TOGETHER_ENV: "0"}
    assert "turn_cost=4000" in ordered["applied"]
    # the plan weighs a via's price; a corner's it does not, and the report says so
    assert _args({"objective": {"vias": 4.0}})["env"] == _args(bends)["env"] == {}
    assert _args(bends)["applied"] == ["turn_cost=4000" + ik.TURN_COST_REACH]


def test_the_fallback_run_does_not_plan():
    assert engines.KRT_FALLBACK_ENV["KICAD_PLAN_TOGETHER"] == "0"


# --- real KRT -----------------------------------------------------------------

def _smd(ref: str, x: float, y: float, net: int, name: str) -> str:
    return (f'\t(footprint "T:P" (layer "F.Cu") (uuid "{ref}") (at {x} {y})\n'
            f'\t\t(property "Reference" "{ref}" (at 0 0 0) (layer "F.SilkS"))\n'
            f'\t\t(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu" "F.Mask")'
            f' (net {net} "{name}") (uuid "{ref}p")))\n')


def _crossing(path):
    """Nets A and B cross in the middle of the board: the first one routed keeps its layer
    when nothing may be ripped up."""
    path.write_text(
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6))\n'
        '\t(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))\n'
        '\t(net 0 "")\n\t(net 1 "A")\n\t(net 2 "B")\n'
        + _smd("P1", 3, 15, 1, "A") + _smd("P2", 27, 15, 1, "A")
        + _smd("P3", 15, 3, 2, "B") + _smd("P4", 15, 27, 2, "B")
        + '\t(gr_rect (start 0 0) (end 30 30) (stroke (width 0.05) (type solid))'
          ' (layer "Edge.Cuts") (uuid "edge"))\n)\n')
    return path


def _via_nets(pcb) -> set[str]:
    blocks = re.findall(r"\(via\b.*?\(net ([^)]*)\)", pcb.read_text(), re.DOTALL)
    return {{"1": "A", "2": "B"}.get(b.split()[0], b.strip('"')) for b in blocks}


@pytest.mark.krt
@pytest.mark.parametrize("order", [["A", "B"], ["B", "A"]])
def test_real_krt_routes_the_first_net_of_the_order_first(tmp_path, order):
    require_krt()
    pcb = _crossing(tmp_path / "in.kicad_pcb")
    compiled = ik.compile_intent_krt(validate_intent({"net_order": order})[0])[0]
    with ik.intent_krt_active(compiled):
        res = KiCadRoutingToolsBackend().route_pcb(pcb, tmp_path / "out.kicad_pcb",
                                                   options={"max_ripup": 0}, timeout_s=120)
    assert res.ok and res.stats["failed_single"] == []
    assert _via_nets(tmp_path / "out.kicad_pcb") == {order[1]}


@pytest.mark.krt
def test_real_krt_names_the_net_it_closed_below_the_asked_sizes(tmp_path):
    """The T8 toy at a class clearance its boxed pin can leave at: KRT closes the net at
    0.15 mm for a track of 0.25 mm, by the rescue or by the plan."""
    require_krt()
    pcb = toys.build_toy("boxed_pad", tmp_path).pcb
    pro = pcb.with_suffix(".kicad_pro")
    doc = json.loads(pro.read_text())
    doc["net_settings"]["classes"][0]["clearance"] = 0.15
    doc["board"]["design_settings"]["rules"]["min_copper_edge_clearance"] = 0.2
    pro.write_text(json.dumps(doc))
    res = KiCadRoutingToolsBackend().route_pcb(
        pcb, tmp_path / "out.kicad_pcb", options=dict(toys.TOYS["boxed_pad"].diag_kw),
        timeout_s=120)
    assert res.ok and res.stats["failed_single"] == []
    assert res.stats["sub_rule_rescued"] == ["BOXED"]

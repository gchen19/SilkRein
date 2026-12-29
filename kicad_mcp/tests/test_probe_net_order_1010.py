"""#1010 — ``diagnose_routability(check_stability=True)`` compares two net orders only
when there are two.

Measured on KRT 0.25.2 with the ladder board below (net A crosses B, C and D on the one
layer that may be routed, nothing ripped up): with KRT's plan of all nets on, both orders
lay the same copper; with it off, B, C and D fail under ``inside_out`` and nothing fails
under ``mps``. So the probes run without the plan. And KRT's ``inside_out`` sorts a ball
grid's nets only: on a board without one it is the board's own order, which can be the
order ``mps`` gives too. Two such probes agree on everything and show nothing.
"""
from __future__ import annotations

import subprocess

import pytest
from silkrein.route.autorouter import routability_diagnose as rd
from silkrein.route.autorouter.krt_run import main_pass_order

from tests.conftest import require_krt
from tests.test_krt_plan_together_980 import _smd

_NO_B_SIDE = (
    '\t(zone (net 0) (net_name "") (layer "B.Cu") (uuid "ko") (name "one_sided")'
    ' (hatch edge 0.5) (connect_pads (clearance 0)) (min_thickness 0.25)'
    ' (keepout (tracks not_allowed) (vias not_allowed) (pads allowed)'
    ' (copperpour allowed) (footprints allowed))'
    ' (fill (thermal_gap 0.5) (thermal_bridge_width 0.5))'
    ' (polygon (pts (xy 0 0) (xy 30 0) (xy 30 20) (xy 0 20))))\n')


def _ladder(path, rungs: str = "BCD"):
    """A runs across the board, each rung crosses it, and there is one layer. A is the
    board's first net, and the one with the most crossings, which ``mps`` takes last."""
    parts = _smd("P1", 1, 10, 1, "A") + _smd("P2", 29, 10, 1, "A")
    for n, (net, x) in enumerate(zip(rungs, (8, 15, 22), strict=False), 2):
        parts += _smd(f"T{n}", x, 3, n, net) + _smd(f"U{n}", x, 17, n, net)
    path.write_text(
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6))\n'
        '\t(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))\n\t(net 0 "")\n'
        + "".join(f'\t(net {n} "{net}")\n' for n, net in enumerate("A" + rungs, 1)) + parts
        + '\t(gr_rect (start 0 0) (end 30 20) (stroke (width 0.05) (type solid))'
          ' (layer "Edge.Cuts") (uuid "edge"))\n' + _NO_B_SIDE + ")\n")
    return path


# --- without KRT --------------------------------------------------------------

def test_the_order_is_read_up_to_the_reconciliation():
    log = ("[1/3] Routing B (id=2)\n  [1/2] Routing MST edge\n"
           "[2/3 (1 failed)] Routing /sheet/A (id=1)\n"
           "[3/4 (1 failed) (1 ripped)] Routing B (id=2)\n"
           "Final reconciliation: retrying 1 net(s)\n[1/1] Routing /sheet/A (id=1)\n")
    assert main_pass_order(log) == ["B", "/sheet/A", "B"]
    assert main_pass_order("nothing routed\n") == []


class _Failed:
    def __init__(self, net):
        self.net, self.stable = net, None


def _run(order, *failed):
    return {"net_order": order, "failed": [_Failed(n) for n in failed], "elapsed_s": 1.0}


def test_two_probes_in_one_order_are_no_evidence():
    ours, theirs = _run(["A", "B"], "B"), _run(["A", "B"], "B")
    block = rd._stability(ours["failed"], ours, theirs, "mps", "inside_out")
    assert ours["failed"][0].stable is None
    assert block["checked"] is False and "same order under mps and inside_out" in block["reason"]
    assert "failed_both" not in block


def test_two_probes_in_two_orders_are():
    ours, theirs = _run(["A", "B", "C"], "B", "C"), _run(["B", "A", "C"], "C")
    block = rd._stability(ours["failed"], ours, theirs, "mps", "inside_out")
    assert [f.stable for f in ours["failed"]] == [False, True]
    assert block["checked"] is True and block["failed_both"] == ["C"]


# --- real KRT -----------------------------------------------------------------

@pytest.mark.krt
def test_real_krt_a_failure_of_the_net_order_is_not_stable(tmp_path):
    """Red with the plan on: it routes all four nets under either order."""
    require_krt()
    out = rd.diagnose_routability(_ladder(tmp_path / "ladder.kicad_pcb"), max_ripup=0,
                                  ordering="inside_out", check_stability=True)
    assert out["ok"], out
    assert {f["net"]: f["stable"] for f in out["failed"]} == dict.fromkeys("BCD", False)
    assert out["stability"]["checked"] is True and out["stability"]["failed_both"] == []


@pytest.mark.krt
@pytest.mark.parametrize("plan, same_copper", [("0", False), ("1", True)])
def test_real_krt_the_plan_hides_the_net_order(tmp_path, monkeypatch, plan, same_copper):
    """The reason for the switch. When the plan starts to weigh the order, this says so."""
    require_krt()
    pcb, real, laid = _ladder(tmp_path / "ladder.kicad_pcb"), subprocess.run, []

    def run(cmd, **kw):
        kw["env"] = {**kw["env"], "KICAD_PLAN_TOGETHER": plan}
        proc = real(cmd, **kw)
        with open(cmd[3]) as fh:
            laid.append(fh.read().count("(segment"))
        return proc

    monkeypatch.setattr(rd.subprocess, "run", run)
    failed = [[f["net"] for f in rd.diagnose_routability(pcb, max_ripup=0, ordering=o)["failed"]]
              for o in ("mps", "inside_out")]
    assert (failed[0] == failed[1] and laid[0] == laid[1]) is same_copper


@pytest.mark.krt
def test_real_krt_one_net_has_one_order(tmp_path):
    require_krt()
    pcb = _ladder(tmp_path / "one.kicad_pcb", rungs="")
    out = rd.diagnose_routability(pcb, max_ripup=0, check_stability=True)
    assert out["ok"], out
    assert out["stability"]["checked"] is False and "same order" in out["stability"]["reason"]

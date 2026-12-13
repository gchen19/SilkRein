"""SR-3416 — a pin wire hygiene's redraw takes off its net is back on the net when the stage ends.

``wire_cleanup.reroute_dirty_hops`` redraws a dirty run between its two ends. A
run does not end on a pin its wire goes in AND out of, so the end-to-end redraw
leaves that pin off the net. SR-3391 gave the function ``keep_own_pins`` (redraw
stretch by stretch between the own pins) for the lock re-pose repair, where
nothing runs afterwards.

Wire hygiene still redraws end to end, and SR-3416 measured why it should:

* ``_repair_floating_pins`` runs at the end of the hygiene stage and joins the
  pin to its net again, by a wire, or by a net label when no wire is clear;
* with ``keep_own_pins=True`` in hygiene 4 corpus sheets move
  (instrumentation_amp, opamp_difference, opamp_inverter, timer_555_pwm), two
  gain a cosmetic defect (a same-net wire crossing, a power glyph on its flag)
  and a blind judge (Opus, both orders, 4 identical controls clean) preferred
  the end-to-end sheets 3 to 0 with 1 tie.

What is pinned here is the half that was only assumed: on the builds where
hygiene does drop a pin, the stage ends with that pin joined to its net again.
On four of the five builds below that is by wire. On timer_555_pwm it is by
name: CV was wired U1.5 -> J1.4 -> C2.1, the redraw dropped J1.4, no wire back
was clear and CV ships on two labels. That one is recorded as it is, not as
wanted; ``keep_own_pins`` does not undo it (the sheet it gives carries the
same labels).
"""
from __future__ import annotations

import json

import pytest

from kicad_mcp.authoring.sch_gd import glue
from kicad_mcp.authoring.sch_gd.layer1_geometry import wire_cleanup
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from tests.test_rebuild_spec_pose_3278 import _with
from tests.test_reroute_keeps_own_pins_3391 import _connected_pins


def _joined_by_name(geometry, net, pins, pin_tips) -> bool:
    """Every wire-joined group of ``net``'s pins carries a ``net`` label, on a
    pin tip or on one of its wires."""
    points = {k: pin_tips[k] for k in pins if k in pin_tips}
    points.update({("label", str(i)): g.at
                   for i, g in enumerate(geometry.labels) if g.net == net})
    groups = _connected_pins([w for w in geometry.wires if w.net == net], points)
    at_label = {(round(g.at[0], 2), round(g.at[1], 2)) for g in geometry.labels if g.net == net}
    return all(any(k[0] == "label" or (round(points[k][0], 2), round(points[k][1], 2)) in at_label
                   for k in grp)
               for grp in groups if any(k[0] != "label" for k in grp))


def _pin_groups(geometry, net_pins, pin_tips) -> dict[str, int]:
    """Per wired net: into how many groups its wires join its pins."""
    out = {}
    for net, pins in net_pins.items():
        wires = [w for w in geometry.wires if w.net == net]
        if wires:
            out[net] = len(_connected_pins(
                wires, {k: pin_tips[k] for k in pins if k in pin_tips}))
    return out


@pytest.fixture
def hygiene(monkeypatch):
    """One record per hygiene stage that ran: the ``keep_own_pins`` its redraw
    asked for, the nets the redraw split, those not joined by wire at stage end
    (``by_name``) and those of them not joined by labels either (``open``)."""
    stages: list[dict] = []
    real_reroute = wire_cleanup.reroute_dirty_hops
    real_stage = glue._stage_wire_hygiene
    cur: dict = {}

    def reroute(geometry, **kw):
        before = _pin_groups(geometry, kw["net_pins"], kw["pin_tips"])
        n = real_reroute(geometry, **kw)
        after = _pin_groups(geometry, kw["net_pins"], kw["pin_tips"])
        cur.update(keep_own_pins=kw.get("keep_own_pins", False), before=before,
                   split=sorted(net for net in before if after.get(net, 0) > before[net]),
                   args=(geometry, kw["net_pins"], kw["pin_tips"]))
        return n

    def stage(*a, **kw):
        cur.clear()
        out = real_stage(*a, **kw)
        if cur:
            geometry, net_pins, pin_tips = cur["args"]
            end = _pin_groups(geometry, net_pins, pin_tips)
            unwired = [net for net in cur["split"] if end.get(net, 0) > cur["before"][net]]
            stages.append({"keep_own_pins": cur["keep_own_pins"], "split": cur["split"],
                           "by_name": unwired,
                           "open": [net for net in unwired if not _joined_by_name(
                               geometry, net, net_pins[net], pin_tips)]})
        return out

    monkeypatch.setattr(wire_cleanup, "reroute_dirty_hops", reroute)
    monkeypatch.setattr(glue, "_stage_wire_hygiene", stage)
    return stages


def _ne555():
    # ``_run_once`` itself, not the memoized ``emit_shipped``: the spies must see the build.
    return glue._run_once(_with(U1={"rotation_deg": 90}), decap_anchor=True)


def _corpus(fx):
    combo = json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    return glue._run_once(gh.load_spec(fx), **combo)


def test_the_ne555_redraw_drops_r1_2_and_the_stage_wires_it_back(hygiene):
    """The issue's build: DIS is drawn U1.7 -> R1.2 -> R2.1 through R1.2."""
    _ne555()
    assert [s["split"] for s in hygiene] == [["DIS"]], (
        "hygiene no longer drops R1.2 here; this test needs another fixture")
    assert [s["by_name"] for s in hygiene] == [[]]


@pytest.mark.parametrize("fx, by_name", [
    ("instrumentation_amp", []), ("opamp_difference", []), ("opamp_inverter", []),
    ("timer_555_pwm", ["CV"]),   # J1.4: no clear wire back, joined by label
])
def test_the_four_corpus_sheets_end_the_stage_connected(hygiene, fx, by_name):
    """The sheets ``keep_own_pins`` would move: each drops a pin in the redraw."""
    _corpus(fx)
    assert any(s["split"] for s in hygiene), f"{fx}: hygiene dropped no pin"
    assert [s["open"] for s in hygiene if s["open"]] == []
    assert sorted(net for s in hygiene for net in s["by_name"]) == by_name


def test_hygiene_redraws_end_to_end(hygiene):
    """The decision, pinned: turning ``keep_own_pins`` on in hygiene moves 4
    goldens the judge liked less. Re-judge before changing this."""
    _ne555()
    assert [s["keep_own_pins"] for s in hygiene] == [False]

"""SR-3039 — the fanout re-plan widens its rip set and re-orders failing balls first.

On ``bga216_stm32f429_sdram`` with In3 / In4 typed ``power`` (only F.Cu + B.Cu
carry escapes, the planner B.Cu alone) KRT's ``bga_fanout`` drops six signal
via-in-pad balls and SR-3013's re-plan recovered three: main @ a0c3b823 escapes
97 of 100 and drops M2 (SD_NWE), N6 (SD_A7) and N9 (SD_DQ5). Two things held
it back, both measured on the stage's own inputs:

* the rip set was the eight neighbours of a dropped ball, and the escapes that
  box in M2 / N9 include balls two pitches away (SR-3014's hand plan re-lays
  SD_A5 at K3 and VCAP_1 at L11);
* the order search was ``itertools.permutations`` cut at 120, which only ever
  permutes the last five balls of an 18-ball block. With the rip set widened
  to two pitches it escaped nothing.

Laying the block again with the balls that found no escape moved to the front,
and widening the ring 1 -> 2 -> 3 pitches until a block is complete, escapes
all six at three pitches in three orders.
"""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.autorouter import fanout_repair, fanout_stage
from kicad_mcp.autorouter.plane_layers import segments_by_layer

from .conftest import requires_krt
from .test_bga_fixtures_2549 import _spec, _stock_libraries
from .test_fanout_block_order_3013 import _drc_errors
from .test_fanout_stage_2551 import _has_cli

FX = "bga216_stm32f429_sdram"
PITCH = 1.0


def _ball(num: str, x: float, y: float = 0.0):
    return SimpleNamespace(num=num, net=f"N_{num}", local_at=(x, y))


class _FakePlanner:
    """Stands in for :class:`fanout_repair.Planner`: ``escape(order, ripped)``
    decides which balls of ``order`` get an escape."""

    def __init__(self, ripped: set[str], escape, log: list):
        self.ripped, self.escape, self.log = ripped, escape, log
        self.pitch = PITCH
        self.arr = {"box": (-10.0, -10.0, 10.0, 10.0)}

    def via(self, b) -> dict:
        return {"net": b.net}

    def run(self, order: list, new_vias: list) -> dict:
        nums = [b.num for b in order]
        self.log.append((frozenset(self.ripped), tuple(nums)))
        return {n: [] for n in self.escape(nums, self.ripped)}


def test_the_ring_widens_until_the_dropped_ball_escapes():
    """D is boxed in by the escapes of A (one pitch away) and B (two): ripping
    A alone is not enough, ripping both is. SR-3013 stopped at the first ring."""
    d, a, b, c = _ball("D", 0), _ball("A", 1), _ball("B", 2), _ball("C", 3.5)
    log: list = []

    def escape(order, ripped):
        if {"A", "B"} <= ripped:
            return order
        return [n for n in order if n != "D"]

    got, ripped = fanout_repair.repair(lambda r: _FakePlanner(r, escape, log), [d], [a, b, c],
                                       {})
    # main @ a0c3b823: ({}, []) — only A was ever ripped
    assert set(got) == {"D", "A", "B"} and ripped == ["A", "B"]
    # C, beyond three pitches, is never taken up
    assert all("C" not in r for r, _ in log)


def test_a_complete_ring_stops_the_widening():
    d, a, b = _ball("D", 0), _ball("A", 1), _ball("B", 2)
    log: list = []
    got, ripped = fanout_repair.repair(
        lambda r: _FakePlanner(r, lambda o, rp: o if rp else [n for n in o if n != "D"], log),
        [d], [a, b], {})
    assert set(got) == {"D", "A"} and ripped == ["A"]
    assert {r for r, _ in log} == {frozenset(), frozenset({"A"})}


def test_failing_first_finds_the_order_the_permutations_never_reach(monkeypatch):
    """Eight balls; the dropped one escapes only when laid first, and the
    fewest-exits order puts it last. The first 120 permutations move only the
    last five places, so SR-3013's search never lays it first."""
    d = _ball("D", 0)
    ripped = [_ball(f"R{i}", (i % 3) - 1, 1 if i < 3 else -1 if i < 6 else 0)
              for i in range(7)]
    monkeypatch.setattr(fanout_repair, "_exits",
                        lambda ball, *a: 9 if ball.num == "D" else int(ball.num[1:]))

    def escape(order, rp):
        return order if order[0] == "D" else [n for n in order if n != "D"]

    log: list = []
    planner = _FakePlanner({b.num for b in ripped}, escape, log)
    got = fanout_repair.plan_block(planner, [d], ripped, {}, [], permute=False)
    assert got is not None and set(got) == {"D", *(b.num for b in ripped)}
    assert [o[0] for _, o in log] == ["R0", "D"]
    assert all(o[0] != "D" for o in fanout_repair._orders([d, *ripped], {}, planner.arr, PITCH))


def test_neighbours_by_ring():
    d = _ball("D", 0)
    vip = [_ball("A", 1, 1), _ball("B", 2, -1), _ball("C", 3, 0), _ball("E", 4, 0)]
    assert [b.num for b in fanout_repair._neighbours([d], vip, PITCH)] == ["A"]
    assert [b.num for b in fanout_repair._neighbours([d], vip, PITCH, 2)] == ["A", "B"]
    assert [b.num for b in fanout_repair._neighbours([d], vip, PITCH, 3)] == ["A", "B", "C"]


@pytest.mark.skipif(not _stock_libraries(),
                    reason="KiCad stock symbol / footprint libraries not installed")
@pytest.mark.skipif(not _has_cli(), reason="kicad-cli not on PATH")
@requires_krt
def test_bga216_on_two_signal_layers_escapes_all_but_the_reset_ball_drc_clean(tmp_path):
    """KRT 0.26 lays the crystal's two lines before the balls are led out, and OSC_OUT
    passes J1 (NRST), an outer ball, at 0.12 mm: no via fits there. It was 100 of 100 on
    0.25, but the board routed from there had 25 open connections, and has 1 now (#1373)."""
    out = tmp_path / "build"
    res = pb.build_project(_spec(FX), out, project_name=FX, schematic=False,
                           generate_pours=True, pour_power_planes=True, pour_thermal=False)
    assert res["ok"], res.get("error")
    built = Path(res["files"]["pcb"])
    text = built.read_text()
    for ly in ("In3.Cu", "In4.Cu"):
        text, n = re.subn(rf'(\(\d+ "{re.escape(ly)}" )signal\)', r"\1power)", text)
        assert n == 1, ly
    pcb = built.with_name("declared.kicad_pcb")
    pcb.write_text(text)
    fanout_stage.stage_design_rules(pcb, rules_from=built, exts=(".kicad_pro", ".kicad_dru"))

    fanned = tmp_path / "fan" / pcb.name
    r = fanout_stage.public(fanout_stage.fanout_board(pcb, fanned, allow_via_in_pad=True,
                                                      timeout_s=600))
    assert r["ok"] is True, r
    (part,) = [p for p in r["parts"] if p["kind"] == "area_array"]
    dropped = sorted(x["pad"] for x in part["rows"] if not x["escaped"])
    # main @ a0c3b823: 97 of 100, dropped M2 (SD_NWE), N6 (SD_A7), N9 (SD_DQ5)
    assert (part["escaped"], part["balls_to_escape"], dropped) == (99, 100, ["J1"]), \
        (dropped, part.get("repair"))
    assert part["repair"]["kept"] is True
    assert {"M2", "N6", "N9"} <= set(part["repair"]["escaped"])
    assert set(segments_by_layer(fanned)) == {"F.Cu", "B.Cu"}, segments_by_layer(fanned)
    assert r["drc_errors_by_type"] == {}, r["drc_errors_by_type"]
    errors = _drc_errors(fanned, tmp_path)
    assert errors == [], [(e["type"], e["description"]) for e in errors]

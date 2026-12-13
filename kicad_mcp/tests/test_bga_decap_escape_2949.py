"""SR-2949 — the pitch-first back-side decoupler plan is escape-aware.

Before: ``board.backside_decoupler_plan: "pitch_first"`` packed the caps near
the balls, across the B.Cu tracks KRT's fanout escapes on (KRT does not see a
two-pad ``C*`` part, and the fanout's oracle then refuses the track). On
fixture b the fanout kept 85 / 100 escapes against 93, and the routed board was
17 open against main's 3. Now each pose carries the escape lanes it blocks
(``decap_underside_lanes``), a pitch-first candidate blocks none, the fill
prefers a pose that blocks fewer, and the plans are compared on them.

Bench: ``design/router_bench/2026-11-26-2949-escape-aware-pitch-first.md``.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb import decap_underside as du
from kicad_mcp.authoring.pcb import decap_underside_assign as da
from kicad_mcp.authoring.pcb.bga_escape import Ball
from kicad_mcp.authoring.pcb.decap_underside_lanes import Lane, blocked_by

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_bga_decap_pitch_2947 import IN_PITCH, _build, _ctx, stock


def _land(net, at, size=(0.5, 0.5), rnd=False):
    return Ball("C1.1", at, size, rnd, net)


def test_a_lane_is_blocked_by_a_foreign_pad_on_it_not_beside_it():
    lane = Lane("E5", "SIG", (0.0, 0.0), (0.0, -3.0), keep_mm=0.25)
    assert blocked_by([_land("GND", (0.0, -1.5))], [lane]) == {"E5"}
    # 0.25 (half the pad) + 0.3 off the centre line: clear of a 0.25 keep
    assert blocked_by([_land("GND", (0.55, -1.5))], [lane]) == frozenset()
    # just inside the keep
    assert blocked_by([_land("GND", (0.45, -1.5))], [lane]) == {"E5"}
    # past the lane's end (the field edge), however close in x
    assert blocked_by([_land("GND", (0.0, -3.6))], [lane]) == frozenset()
    # a pad of the lane's own net never blocks it
    assert blocked_by([_land("SIG", (0.0, -1.5))], [lane]) == frozenset()
    # a round land measures from its rim
    assert blocked_by([_land("GND", (0.5, -1.5), (0.6, 0.6), True)], [lane]) == {"E5"}
    assert blocked_by([_land("GND", (0.5, -1.5), (0.2, 0.2), True)], [lane]) == frozenset()


def _plans(name):
    ctx, inferred, circuit = _ctx(name)
    ctx.ball_of.update(da.respread(ctx, set(inferred)))
    legacy = da._with_lanes(ctx, da._greedy(ctx, sorted(ctx.wanted, key=du._natural), {}))
    got = da.plan(circuit, ctx.wanted, gap_mm=0.05, far_mm=3.0, movable=set(inferred))
    return legacy, got


@stock
@pytest.mark.parametrize("name", sorted(IN_PITCH))
def test_pitch_first_blocks_fewer_escape_lanes_than_ref_order(name):
    """On every SR-2549 fixture the plan kept blocks no more modelled escape
    lanes than the ref-order plan, and fewer on a and b (a 5 -> 0, b 29 -> 20;
    c keeps the ref-order plan, 7), places as many caps, and puts at least as
    many supply pads in pitch."""
    legacy, got = _plans(name)
    assert len(got.blocked) <= len(legacy.blocked), (sorted(got.blocked), sorted(legacy.blocked))
    if name != "ufbga81_stm32u073_hdi":
        assert len(got.blocked) < len(legacy.blocked), sorted(got.blocked)
    assert len(got.poses) >= len(legacy.poses)
    n_in = sum(du._supply_in_pitch(p) for p in got.poses.values())
    assert n_in >= sum(du._supply_in_pitch(p) for p in legacy.poses.values())
    # every seeded (searched) cap blocks nothing; the union is the poses' own
    assert got.blocked == {b for p in got.poses.values() for b in p.crosses}


@stock
def test_the_report_names_the_lanes_a_cap_blocks(tmp_path):
    """Fixture c: the plan kept still blocks lanes (no clear pose beats the
    ref-order one there); the report names them per cap and in total. The
    default plan's report has neither (byte-identical to main)."""
    under = _build("ufbga81_stm32u073_hdi", tmp_path / "pf")["placement"]["decouplers_under"]
    per = {r: row["crosses_escape_of"] for r, row in under["placed_refs"].items()
           if "crosses_escape_of" in row}
    assert per and sorted({b for v in per.values() for b in v}) == sorted(
        under["escape_lanes_blocked"]), (per, under.get("escape_lanes_blocked"))
    dflt = _build("ufbga81_stm32u073_hdi", tmp_path / "ref", plan=None)["placement"][
        "decouplers_under"]
    assert "escape_lanes_blocked" not in dflt
    assert not any("crosses_escape_of" in row for row in dflt["placed_refs"].values())

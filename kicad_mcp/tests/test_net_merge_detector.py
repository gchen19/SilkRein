"""Net-merge LETHAL detector (boundary_score._detect_lethal_net_merge).

The ERC-aware signal that makes the cluster autoplacer's accept gate
reject merge-producing layouts: a single wire component colored by >=2
distinct net identities is KiCad's ``multiple_net_names`` short. Opt-in
(``detect_net_merge=True``); default-off keeps all other scoring
byte-identical. PWR_FLAGs are net-agnostic and must not contribute a
net color (the opamp_inverter false-positive that motivated the
``lib_id`` carry on Obstacle).
"""
from kicad_mcp.authoring.sch.boundary_score import score_pool, ViolationKind
from kicad_mcp.authoring.sch.obstacle_pool import (
    ObstaclePool,
    make_power_symbol_obstacle,
    make_wire_obstacle,
)


def _bb(x: float, y: float) -> dict:
    return {0: (x - 1.0, y - 1.0, x + 1.0, y + 1.0)}


def _merges(score) -> int:
    return sum(1 for v in score.lethal if v.kind == ViolationKind.NET_MERGE)


def _two_rail_pool() -> ObstaclePool:
    # Two collinear wires sharing the vertex (10, 10); a GND rail anchors
    # the left end, a VCC rail the right end — one bonded component, two
    # nets => a multiple_net_names short.
    pool = ObstaclePool()
    pool.add(make_wire_obstacle("w1", "", (5.0, 10.0), (10.0, 10.0)))
    pool.add(make_wire_obstacle("w2", "", (10.0, 10.0), (15.0, 10.0)))
    pool.add(make_power_symbol_obstacle(
        "g", "GND", (5.0, 10.0), 0, _bb(5.0, 10.0), lib_id="power:GND"))
    pool.add(make_power_symbol_obstacle(
        "v", "VCC", (15.0, 10.0), 0, _bb(15.0, 10.0), lib_id="power:VCC"))
    return pool


def test_two_rails_on_one_component_is_a_merge() -> None:
    assert _merges(score_pool(_two_rail_pool(), detect_net_merge=True)) == 1


def test_detector_is_opt_in() -> None:
    # Default-off: the same shorted pool scores zero net-merge LETHALs,
    # so existing callers (solar regression, the full suite) are
    # unchanged until they opt in.
    assert _merges(score_pool(_two_rail_pool())) == 0


def test_pwr_flag_does_not_name_a_net() -> None:
    # A GND-referenced PWR_FLAG dropped on a V+ wire is NOT a merge — the
    # flag adopts the V+ net by position; its "GND" name is a stale
    # reference, not a net identity. (opamp_inverter regression.)
    pool = ObstaclePool()
    pool.add(make_wire_obstacle("w1", "", (5.0, 10.0), (10.0, 10.0)))
    pool.add(make_power_symbol_obstacle(
        "v", "V+", (5.0, 10.0), 0, _bb(5.0, 10.0), lib_id="power:V+"))
    pool.add(make_power_symbol_obstacle(
        "f", "GND", (10.0, 10.0), 0, _bb(10.0, 10.0),
        lib_id="power:PWR_FLAG"))
    assert _merges(score_pool(pool, detect_net_merge=True)) == 0


def test_same_net_twice_is_not_a_merge() -> None:
    # Two GND rails on one component (the normal many-GND-symbols case)
    # is a single net — no merge.
    pool = ObstaclePool()
    pool.add(make_wire_obstacle("w1", "", (5.0, 10.0), (10.0, 10.0)))
    pool.add(make_wire_obstacle("w2", "", (10.0, 10.0), (15.0, 10.0)))
    pool.add(make_power_symbol_obstacle(
        "g1", "GND", (5.0, 10.0), 0, _bb(5.0, 10.0), lib_id="power:GND"))
    pool.add(make_power_symbol_obstacle(
        "g2", "GND", (15.0, 10.0), 0, _bb(15.0, 10.0), lib_id="power:GND"))
    assert _merges(score_pool(pool, detect_net_merge=True)) == 0


# --- SR-249: pin-tip coloring (detect_net_merge_pins) --------------------------
#
# Two WIRE-rendered nets (no label / power glyph anywhere on them) bonded on a
# shared vertex are a real netlister fuse (measured on kicad-cli 10.0.0), yet
# the label/glyph coloring above can't see them. The opt-in pin coloring reads
# each wire endpoint AT a pin tip as that pin's SPEC net.

from kicad_mcp.authoring.sch.obstacle_pool import make_pin_tip_obstacle


def _two_hop_pool() -> ObstaclePool:
    # Net A: pin P1.1 (5,10) -> pin U1.1 (10,10); net B: pin P1.2 (10,10)…
    # both hops share the vertex (10, 10) — one bonded component.
    pool = ObstaclePool()
    pool.add(make_wire_obstacle("w1", "", (5.0, 10.0), (10.0, 10.0)))
    pool.add(make_wire_obstacle("w2", "", (10.0, 10.0), (15.0, 10.0)))
    pool.add(make_pin_tip_obstacle("p1", "P1", "1", (5.0, 10.0)))
    pool.add(make_pin_tip_obstacle("p2", "U1", "2", (15.0, 10.0)))
    return pool


_PIN_NETS = {"P1.1": "SIG_A", "U1.2": "SIG_B"}


def test_pin_colored_vertex_fuse_is_a_merge() -> None:
    got = score_pool(_two_hop_pool(), detect_net_merge=True,
                     detect_net_merge_pins=True, pin_nets=_PIN_NETS)
    assert _merges(got) == 1


def test_pin_coloring_is_opt_in() -> None:
    # Without the flag the label-less fuse is invisible — the pre-SR-249
    # surface, byte-identical for every existing caller.
    got = score_pool(_two_hop_pool(), detect_net_merge=True,
                     pin_nets=_PIN_NETS)
    assert _merges(got) == 0


def test_pin_colored_same_net_chain_is_not_a_merge() -> None:
    # A label-less multi-pin net chaining its own pins with bare wire —
    # every endpoint colors the component with the SAME net.
    got = score_pool(_two_hop_pool(), detect_net_merge=True,
                     detect_net_merge_pins=True,
                     pin_nets={"P1.1": "VDD", "U1.2": "VDD"})
    assert _merges(got) == 0

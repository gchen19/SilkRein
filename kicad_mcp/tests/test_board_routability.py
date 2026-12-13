"""Phase 15: route-free routability proxies.

Fast unit tests for ``authoring/pcb/routability.py`` — the candidate proxy
terms whose job is to *predict the routed outcome* before any is promoted into
the placer objective. These tests pin the filtering + aggregation logic (the
parts that actually have bugs: same-part / same-net exclusion, channel
thresholds, congestion monotonicity). The proxy-vs-oracle *correlation* study
is a slow ``@pytest.mark.freerouting`` matter handled by the scratch harness +
the Phase 15 design note, not here.
"""
from __future__ import annotations

import math

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb import routability as rb


def _spec(parts, nets):
    return parse_spec({"parts": parts, "nets": nets})


def _brute_min_cross_net_gap(parts, positions, rotations, net_of):
    """Independent brute-force min cross-net pad gap, for cross-checking."""
    pads = []
    for p in parts:
        for num, (x, y) in geom.pad_world_positions(
                p, at=positions[p.ref], rot_deg=rotations[p.ref]).items():
            pads.append((p.ref, x, y, net_of.get((p.ref, num))))
    best = math.inf
    for i in range(len(pads)):
        for j in range(i + 1, len(pads)):
            ra, xa, ya, na = pads[i]
            rbf, xb, yb, nb = pads[j]
            if ra == rbf:
                continue
            if na is not None and na == nb:
                continue
            best = min(best, math.hypot(xa - xb, ya - yb))
    return best


# --- pad-gap family ---------------------------------------------------------

def test_pad_net_map_tags_every_node():
    spec = _spec(
        [{"ref": "R1", "value": "1k", "footprint": "0603"},
         {"ref": "R2", "value": "1k", "footprint": "0603"}],
        [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]},
         {"name": "B", "nodes": [["R1", "2"]]}],
    )
    m = rb.pad_net_map(spec.nets)
    assert m[("R1", "1")] == "A"
    assert m[("R2", "1")] == "A"
    assert m[("R1", "2")] == "B"
    assert ("R2", "2") not in m  # unconnected pad carries no net


def test_min_cross_net_gap_matches_brute_force():
    # Two resistors, every pad on its own net → all pairs are cross-net.
    spec = _spec(
        [{"ref": "R1", "value": "1k", "footprint": "0603"},
         {"ref": "R2", "value": "1k", "footprint": "0603"}],
        [{"name": "A", "nodes": [["R1", "1"]]},
         {"name": "B", "nodes": [["R1", "2"]]},
         {"name": "C", "nodes": [["R2", "1"]]},
         {"name": "D", "nodes": [["R2", "2"]]}],
    )
    positions = {"R1": (0.0, 0.0), "R2": (3.0, 0.0)}
    rotations = {"R1": 0.0, "R2": 0.0}
    net_of = rb.pad_net_map(spec.nets)
    want = _brute_min_cross_net_gap(spec.parts, positions, rotations, net_of)
    got = rb.min_cross_net_pad_gap(spec.parts, positions, rotations, spec.nets)
    assert got == math.inf or abs(got - want) < 1e-9
    assert math.isfinite(got)


def test_same_net_pads_need_no_channel():
    # Both resistors entirely on net A → no cross-net pair → min gap is inf.
    spec = _spec(
        [{"ref": "R1", "value": "1k", "footprint": "0603"},
         {"ref": "R2", "value": "1k", "footprint": "0603"}],
        [{"name": "A", "nodes": [["R1", "1"], ["R1", "2"], ["R2", "1"], ["R2", "2"]]}],
    )
    positions = {"R1": (0.0, 0.0), "R2": (0.6, 0.0)}  # very close, but same net
    rotations = {"R1": 0.0, "R2": 0.0}
    assert rb.min_cross_net_pad_gap(spec.parts, positions, rotations, spec.nets) == math.inf


def test_pad_gap_stats_counts_and_deficits():
    spec = _spec(
        [{"ref": "R1", "value": "1k", "footprint": "0603"},
         {"ref": "R2", "value": "1k", "footprint": "0603"}],
        [{"name": "A", "nodes": [["R1", "1"]]},
         {"name": "B", "nodes": [["R1", "2"]]},
         {"name": "C", "nodes": [["R2", "1"]]},
         {"name": "D", "nodes": [["R2", "2"]]}],
    )
    positions = {"R1": (0.0, 0.0), "R2": (3.0, 0.0)}
    rotations = {"R1": 0.0, "R2": 0.0}
    # Channel below the min gap → nothing flagged.
    tight = rb.pad_gap_stats(spec.parts, positions, rotations, spec.nets,
                             channel_mm=0.1)
    assert tight["pairs_below"] == 0
    assert tight["deficit_sum"] == 0.0
    # Channel above every cross-net gap → all 4 cross-net pairs flagged, and the
    # deficit sum equals Σ(channel - gap) over exactly those pairs.
    big = 100.0
    wide = rb.pad_gap_stats(spec.parts, positions, rotations, spec.nets,
                            channel_mm=big)
    assert wide["pairs_below"] == 4  # 2 pads × 2 pads, all cross-net
    assert wide["deficit_sum"] > 0.0
    assert wide["deficit_max"] <= big


# --- net crossing estimate --------------------------------------------------

def test_net_crossing_overlap_detected_and_cleared():
    # Two 2-pad nets. Place so their pad bboxes overlap, then pull apart.
    spec = _spec(
        [{"ref": "R1", "value": "1k", "footprint": "0603"},
         {"ref": "R2", "value": "1k", "footprint": "0603"},
         {"ref": "R3", "value": "1k", "footprint": "0603"},
         {"ref": "R4", "value": "1k", "footprint": "0603"}],
        [{"name": "N1", "nodes": [["R1", "1"], ["R2", "1"]]},
         {"name": "N2", "nodes": [["R3", "1"], ["R4", "1"]]}],
    )
    rot = {r: 0.0 for r in ("R1", "R2", "R3", "R4")}
    # Each net's pad bbox is a real 2D rectangle. N1 ≈ [0,10]×[0,10],
    # N2 ≈ [5,15]×[5,15] → they overlap in the [5,10]² corner.
    overlap = {"R1": (0, 0), "R2": (10, 10), "R3": (5, 5), "R4": (15, 15)}
    est = rb.net_crossing_estimate(spec.parts, overlap, rot, spec.nets)
    assert est["overlap_pairs"] == 1
    assert est["overlap_area"] > 0.0
    # Pull N2 far below → bboxes disjoint in y → no crossing candidate.
    apart = {"R1": (0, 0), "R2": (10, 10), "R3": (5, 50), "R4": (15, 60)}
    est2 = rb.net_crossing_estimate(spec.parts, apart, rot, spec.nets)
    assert est2["overlap_pairs"] == 0


# --- RUDY congestion --------------------------------------------------------

def test_rudy_zero_without_multipad_nets():
    spec = _spec(
        [{"ref": "R1", "value": "1k", "footprint": "0603"}],
        [{"name": "A", "nodes": [["R1", "1"]]}],  # single pad → no span
    )
    out = rb.rudy(spec.parts, {"R1": (0, 0)}, {"R1": 0.0}, spec.nets,
                  (-5, -5, 5, 5))
    assert out["peak"] == 0.0 and out["mean"] == 0.0 and out["overflow"] == 0.0


def test_rudy_rises_as_net_compacts():
    spec = _spec(
        [{"ref": "R1", "value": "1k", "footprint": "0603"},
         {"ref": "R2", "value": "1k", "footprint": "0603"}],
        [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]}],
    )
    rot = {"R1": 0.0, "R2": 0.0}
    outline = (-2, -2, 30, 6)
    spread = rb.rudy(spec.parts, {"R1": (0, 0), "R2": (25, 0)}, rot, spec.nets, outline)
    tight = rb.rudy(spec.parts, {"R1": (0, 0), "R2": (4, 0)}, rot, spec.nets, outline)
    # A shorter net concentrates the same wire demand into fewer, hotter bins.
    assert tight["peak"] > spread["peak"]


# --- pin-escape congestion --------------------------------------------------

def test_escape_blocked_counts_crowded_pads():
    spec = _spec(
        [{"ref": "R1", "value": "1k", "footprint": "0603"},
         {"ref": "R2", "value": "1k", "footprint": "0603"}],
        [{"name": "A", "nodes": [["R1", "1"]]},
         {"name": "B", "nodes": [["R1", "2"]]},
         {"name": "C", "nodes": [["R2", "1"]]},
         {"name": "D", "nodes": [["R2", "2"]]}],
    )
    rot = {"R1": 0.0, "R2": 0.0}
    near = rb.pin_escape_congestion(spec.parts, {"R1": (0, 0), "R2": (1.0, 0)},
                                    rot, spec.nets, channel_mm=2.0)
    far = rb.pin_escape_congestion(spec.parts, {"R1": (0, 0), "R2": (50, 0)},
                                   rot, spec.nets, channel_mm=2.0)
    assert near["blocked"] > 0
    assert far["blocked"] == 0
    assert far["mean_nearest"] > near["mean_nearest"]


# --- the validated objective (slice 2) --------------------------------------

def test_escape_deficit_saturates_above_target():
    spec = _spec(
        [{"ref": "R1", "value": "1k", "footprint": "0603"},
         {"ref": "R2", "value": "1k", "footprint": "0603"}],
        [{"name": "A", "nodes": [["R1", "1"]]},
         {"name": "B", "nodes": [["R1", "2"]]},
         {"name": "C", "nodes": [["R2", "1"]]},
         {"name": "D", "nodes": [["R2", "2"]]}],
    )
    rot = {"R1": 0.0, "R2": 0.0}
    # Crowded → positive deficit; spread well past target → saturates to 0.
    near = rb.escape_deficit(spec.parts, {"R1": (0, 0), "R2": (1.0, 0)}, rot,
                             spec.nets, target_mm=2.0)
    far = rb.escape_deficit(spec.parts, {"R1": (0, 0), "R2": (50, 0)}, rot,
                            spec.nets, target_mm=2.0)
    assert near > 0.0
    assert far == 0.0  # every pad has ≥ target_mm of foreign clearance


def test_escape_deficit_monotone_in_compaction():
    spec = _spec(
        [{"ref": "R1", "value": "1k", "footprint": "0603"},
         {"ref": "R2", "value": "1k", "footprint": "0603"}],
        [{"name": "A", "nodes": [["R1", "1"]]},
         {"name": "C", "nodes": [["R2", "1"]]},
         {"name": "D", "nodes": [["R1", "2"], ["R2", "2"]]}],
    )
    rot = {"R1": 0.0, "R2": 0.0}
    tight = rb.escape_deficit(spec.parts, {"R1": (0, 0), "R2": (1.5, 0)}, rot,
                              spec.nets, target_mm=3.0)
    loose = rb.escape_deficit(spec.parts, {"R1": (0, 0), "R2": (2.5, 0)}, rot,
                              spec.nets, target_mm=3.0)
    assert tight > loose  # tighter board → larger deficit


def test_routability_cost_combines_escape_and_demoted_hpwl():
    from kicad_mcp.authoring.pcb.board_score import board_hpwl
    spec = _spec(
        [{"ref": "R1", "value": "1k", "footprint": "0603"},
         {"ref": "R2", "value": "1k", "footprint": "0603"}],
        [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]},
         {"name": "B", "nodes": [["R1", "2"], ["R2", "2"]]}],
    )
    pos = {"R1": (0, 0), "R2": (4, 0)}
    rot = {"R1": 0.0, "R2": 0.0}
    cost = rb.routability_cost(spec.parts, pos, rot, spec.nets,
                               target_mm=2.0, w_route=1.0, w_len=0.25)
    expect = (rb.escape_deficit(spec.parts, pos, rot, spec.nets, target_mm=2.0)
              + 0.25 * board_hpwl(spec.parts, pos, rot, spec.nets))
    assert abs(cost - expect) < 1e-9


# --- aggregate feature vector -----------------------------------------------

def test_routability_features_has_all_terms_and_is_finite_on_real_placement():
    from kicad_mcp.authoring.pcb.board_placer import place_board
    raw = {
        "parts": [
            {"ref": "J1", "value": "PWR", "footprint": "0805", "role": "connector"},
            {"ref": "U1", "value": "MCU", "footprint": "SOIC-8", "subsystem": "mcu"},
            {"ref": "C1", "value": "100n", "footprint": "0402",
             "subsystem": "mcu", "decouples": "U1.8"},
            {"ref": "R1", "value": "1k", "footprint": "0603", "subsystem": "led"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["J1", "1"], ["U1", "1"]]},
            {"name": "GND", "nodes": [["J1", "2"], ["U1", "5"], ["C1", "2"]]},
            {"name": "VDD", "nodes": [["U1", "8"], ["C1", "1"]]},
            {"name": "GP", "nodes": [["U1", "4"], ["R1", "1"]]},
        ],
    }
    spec = parse_spec(raw)
    pl = place_board(spec)
    feats = rb.routability_features(
        spec.parts, pl.positions, pl.rotations, spec.nets, pl.outline_bbox,
        channel_mm=0.5)
    expected = {
        "hpwl", "area", "gap_min", "gap_pairs_below", "gap_deficit_sum",
        "gap_deficit_max", "cross_overlap_pairs", "cross_overlap_area",
        "rudy_peak", "rudy_mean", "rudy_p95", "rudy_overflow",
        "escape_blocked", "escape_mean_nearest",
    }
    assert set(feats) == expected
    # Every term except possibly-inf mins must be finite & non-negative.
    for k, v in feats.items():
        assert v >= 0.0
        if k not in ("gap_min", "escape_mean_nearest"):
            assert math.isfinite(v), k

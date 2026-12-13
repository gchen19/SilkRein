"""SR-2609 — a barrier graph with a CYCLE: the T-junction floorplan.

SR-2596's region tree refused three mutually bridged domains by name. This file
holds the layout that replaced the refusal and the refusal that remains:

* **the 3-cycle plans** — mains↔SELV transformer, SELV↔patient isolator AND a
  mains↔patient supply, three pairs at three different creepages (5 / 4 /
  8 mm): two barrier arms off the hub's strip and a third arm, rotated 90°,
  between the two siblings, each at ITS pair's creepage, every ruled pair's
  region gap measured after the cut;
* **it places and passes KiCad's isolation gate** — real ``place_board`` under
  the plan, real ``kicad-cli pcb drc`` against the built board's own per-pair
  ``iso_*`` rules, with the un-floorplanned control failing the same gate;
* **what generalises** — a ring of four WITH a chord through the hub (a fan of
  two 3-cycles) plans; a **chordless** ring of four or five refuses by name;
* **the MCP seam** — ``plan_isolation_layout`` on the 3-cycle spec.

The two-domain golden and every region-tree output are held by
``test_isolation_partition_2596``, unchanged. No Freerouting anywhere.
"""
from __future__ import annotations

import copy
import json

import pytest

from kicad_mcp.authoring.isolation_layout import (
    IsolationFloorplanError,
    check_corridor_clear,
)
from kicad_mcp.authoring.isolation_partition import barrier_side_domains
from kicad_mcp.authoring.isolation_rules import derive_isolation_rules
from kicad_mcp.authoring.pcb.footprint_geom import (
    courtyard_rect_world,
    pad_rect_world,
    pad_world_positions,
    rect_gap,
)
from kicad_mcp.autorouter.isolation_dsn import check_routed_isolation
from kicad_mcp.cli import KiCadCli

from .test_isolation_partition_2596 import (
    _HALVES,
    _assert_separated,
    _barrier,
    _build_placed,
    _call,
    _corridor,
    _medical_spec,
    _pair,
    _part,
    _place,
    _plan,
)


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


# --- fixtures ---------------------------------------------------------------


def _triangle_spec(board=(80.0, 60.0)):
    """Mains / SELV / patient, ALL THREE pairs bridged: T1 the mains↔SELV
    supply (2 MOOP, 5 mm), U2 the SELV↔patient isolator (1 MOPP, 4 mm), T2 a
    mains↔patient medical supply (2 MOPP, 8 mm). Three barriers, three pairs,
    three different creepages — the barrier graph is a 3-cycle."""
    spec = _medical_spec(board)
    spec["isolation"]["pairs"] = [_pair("MAINS", "SELV", "2xMOOP"),
                                  _pair("SELV", "PATIENT", "1xMOPP"),
                                  _pair("MAINS", "PATIENT", "2xMOPP")]
    for p in spec["parts"]:
        if p["ref"] == "U2":
            p["isolation_rating"]["insulation"] = "1xMOPP"
    spec["parts"].append(_barrier("T2", "transformer", "2xMOPP"))
    extra = {"MAINS_F": ["T2", "1"], "MAINS_N": ["T2", "4"],
             "PAT_5V": ["T2", "8"], "PAT_GND": ["T2", "5"]}
    for n in spec["nets"]:
        if n["name"] in extra:
            n["nodes"].append(extra[n["name"]])
    return spec


def _ring_spec(n_domains, chord=False, board=(110.0, 80.0)):
    """A ring of ``n_domains`` domains, each pair of neighbours bridged by its
    own DIP-8 barrier; ``chord`` adds a barrier from domain A to domain C."""
    names = [chr(ord("A") + i) for i in range(n_domains)]
    links = [(names[i], names[(i + 1) % n_domains]) for i in range(n_domains)]
    if chord:
        links.append((names[0], names[2]))
    parts = [_part(f"R{d}", d) for d in names]
    nets = {d: [[f"R{d}", "1"]] for d in names}
    for i, (a, b) in enumerate(links, start=1):
        parts.append(_barrier(f"U{i}", "optocoupler", "1xMOOP"))
        nets[a].append([f"U{i}", "1"])
        nets[b].append([f"U{i}", "8"])
    pairs = {frozenset(link) for link in links}
    return {"parts": parts,
            "nets": [{"name": f"N_{d}", "nodes": nodes} for d, nodes in nets.items()],
            "isolation": {"pairs": [_pair(*sorted(p), "1xMOOP")
                                    for p in sorted(pairs, key=sorted)]},
            "board": {"size_mm": list(board), "layers": 2}}


def _pads_in_own_regions(circuit, plan):
    """Every barrier's pads of each declared side lie at or inside the region
    of the domain those pads belong to — checked from the footprint."""
    ruleset = derive_isolation_rules(circuit)
    by_ref = {p.ref: p for p in circuit.parts}
    for ref, pose in plan.barrier_poses.items():
        part = by_ref[ref]
        at, rot = (pose["x_mm"], pose["y_mm"]), pose["rotation_deg"]
        centres = pad_world_positions(part, at=at, rot_deg=rot)
        for side, doms in zip(_HALVES, barrier_side_domains(circuit, ruleset, part),
                              strict=True):
            [dom] = doms
            rx0, ry0, rx1, ry1 = plan.domain_regions[dom]
            for pad in side:
                x0, y0, x1, y1 = pad_rect_world(part.footprint, pad, centres[pad], rot)
                assert (x0 >= rx0 - 1e-6 and x1 <= rx1 + 1e-6
                        and y0 >= ry0 - 1e-6 and y1 <= ry1 + 1e-6), (ref, pad, dom)


# --- 1. the 3-cycle plans as a T-junction ------------------------------------


@pytest.mark.parametrize("board,kw", [((80.0, 60.0), {}),
                                      ((60.0, 80.0), {"axis": "y"})])
def test_a_three_cycle_plans_with_a_corridor_per_pair_meeting_at_a_t(board, kw):
    """Three regions, three barrier corridors — one per pair, each exactly that
    pair's creepage (5, 4 and 8 mm on one board), each carrying ITS barrier.
    Two arms run along the stacking axis off the hub's strip; the third runs
    across it, between the two siblings, and is the only one of the three not
    collinear with the others."""
    circuit, plan = _plan(_triangle_spec(board), **kw)
    ruleset = derive_isolation_rules(circuit)
    assert sorted(r.creepage_mm for r in ruleset.rules) == [4.0, 5.0, 8.0]
    assert len(plan.domain_regions) == 3 and len(plan.corridors) == 3
    width = {frozenset((r.domain_a, r.domain_b)): r.creepage_mm for r in ruleset.rules}
    for c in plan.corridors:
        assert c.kind == "barrier"
        assert c.width_mm == pytest.approx(width[frozenset(c.domains)])
    assert {c.barrier_refs for c in plan.corridors} == {("T1",), ("T2",), ("U2",)}
    assert _corridor(plan, "MAINS", "SELV").barrier_refs == ("T1",)
    assert _corridor(plan, "MAINS", "PATIENT").barrier_refs == ("T2",)
    assert _corridor(plan, "SELV", "PATIENT").barrier_refs == ("U2",)

    [arm] = plan.tree["junction_pairs"]
    hub = plan.tree["root"]
    assert sorted(plan.tree["children"][hub]) == sorted(arm)
    across = _corridor(plan, *arm)
    stacking = "x" if not kw else "y"
    assert across.axis != stacking
    assert {c.axis for c in plan.corridors if c is not across} == {stacking}

    # The junction: the hub's strip ends where the three regions meet, and the
    # cross arm starts there.
    [j] = plan.tree["junctions"]
    assert j["domains"][0] == hub and sorted(j["domains"][1:]) == sorted(arm)
    k = 0 if stacking == "x" else 1
    assert plan.domain_regions[hub][k + 2] == pytest.approx(j["point_mm"][k])
    assert across.rect_mm[k] == pytest.approx(j["point_mm"][k])
    # Measured, not assumed: every pair's region gap is at least its creepage.
    _assert_separated(plan, ruleset)
    for key, need in width.items():
        a, b = sorted(key)
        assert rect_gap(plan.domain_regions[a], plan.domain_regions[b]) >= need - 1e-6


def test_the_cross_arm_barrier_is_turned_90_and_sits_where_its_regions_face():
    """The third barrier's pads face across the cross arm (rotation differs by
    90° from the hub-side barriers), every barrier's pads land in their own
    domain's region, and the cross-arm barrier sits on the facing stretch —
    clear of the junction square and of the other barriers' courtyards."""
    for spec, kw in ((_triangle_spec(), {}),
                     (_triangle_spec((60.0, 80.0)), {"axis": "y"})):
        circuit, plan = _plan(spec, **kw)
        [arm] = plan.tree["junction_pairs"]
        across = _corridor(plan, *arm)
        [ref] = across.barrier_refs
        others = [r for r in plan.barrier_poses if r != ref]
        rot = plan.barrier_poses[ref]["rotation_deg"]
        for o in others:
            assert (plan.barrier_poses[o]["rotation_deg"] - rot) % 180 == 90
        _pads_in_own_regions(circuit, plan)
        by_ref = {p.ref: p for p in circuit.parts}
        court = {r: courtyard_rect_world(by_ref[r], at=(p["x_mm"], p["y_mm"]),
                                         rot_deg=p["rotation_deg"])
                 for r, p in plan.barrier_poses.items()}
        for o in others:
            assert rect_gap(court[ref], court[o]) > 0, (ref, o)
        [j] = plan.tree["junctions"]
        lo, hi = j["facing_mm"]
        k = 0 if not kw else 1
        assert court[ref][k] >= lo - 0.5 and court[ref][k + 2] <= hi + 1e-6
        assert plan.barrier_poses[ref]["pad_side_gap_mm"] >= across.width_mm


# --- 2. placed, and KiCad's verdict -----------------------------------------


_PLACED = {
    "triangle": (_triangle_spec, {}),
    "triangle_y": (lambda: _triangle_spec((60.0, 80.0)), {"axis": "y"}),
    "fan4": (lambda: _ring_spec(4, chord=True), {}),
}


@pytest.mark.parametrize("case", sorted(_PLACED))
def test_the_placer_honours_the_junction_plan(case):
    make, kw = _PLACED[case]
    circuit, plan, placement = _place(make(), **kw)
    verdict = check_corridor_clear(plan, circuit, placement)
    assert verdict["ok"], verdict["intruders"]
    assert verdict["checked"] == len(circuit.parts)
    by_ref = {p.ref: p for p in circuit.parts}
    for ref, dom in plan.part_domain.items():
        x0, y0, x1, y1 = courtyard_rect_world(
            by_ref[ref], at=placement.positions[ref],
            rot_deg=placement.rotations.get(ref))
        rx0, ry0, rx1, ry1 = plan.domain_regions[dom]
        assert (x0 >= rx0 - 1e-6 and x1 <= rx1 + 1e-6
                and y0 >= ry0 - 1e-6 and y1 <= ry1 + 1e-6), (ref, dom)
    for ref, pose in plan.barrier_poses.items():
        assert placement.positions[ref] == pytest.approx((pose["x_mm"], pose["y_mm"]))
        assert placement.rotations[ref] == pose["rotation_deg"]


@pytest.mark.parametrize("case", sorted(_PLACED))
def test_the_placed_junction_board_passes_the_isolation_drc_gate(case, cli, tmp_path):
    """SR-2609 acceptance: ``kicad-cli pcb drc`` against the built board's own
    per-pair ``iso_*`` rules, NO ``certified_barriers`` exemption — every
    barrier, the cross-arm one included, spans its corridor with its own
    copper."""
    make, kw = _PLACED[case]
    spec = make()
    circuit, _, placement = _place(spec, **kw)
    pcb = _build_placed(spec, placement, tmp_path, f"iso_{case}")
    gate = check_routed_isolation(pcb, cli=cli, report_path=tmp_path / "gate.json")
    pairs = len(derive_isolation_rules(circuit).rules)
    assert gate["checked"] is True
    assert len(gate["rule_names"]) == 2 * pairs
    assert gate["ok"] is True, gate["violations"]
    assert gate["counts"]["violations"] == 0
    assert gate["counts"]["barrier_internal"] == 0


def test_the_gate_can_see_the_triangle_without_the_floorplan(cli, tmp_path):
    """The control: the same 3-cycle spec placed with no regions fails the same
    gate, so the green above is the floorplan's doing."""
    spec = _triangle_spec()
    _, _, placement = _place(spec, constrained=False)
    pcb = _build_placed(spec, placement, tmp_path, "iso_tri_control")
    gate = check_routed_isolation(pcb, cli=cli, report_path=tmp_path / "gate.json")
    assert gate["checked"] is True and gate["ok"] is False
    assert gate["counts"]["violations"] > 0


# --- 3. what generalises, and what refuses ------------------------------------


def test_a_ring_of_four_with_a_chord_is_a_fan_of_two_t_junctions():
    """A–B–C–D–A plus A–C: rooted at A (or C), the other three are siblings and
    both left-out barriers join side-by-side leaves. Five barriers, five
    corridors, each at its pair's creepage."""
    circuit, plan = _plan(_ring_spec(4, chord=True))
    assert len(plan.tree["junction_pairs"]) == 2
    assert len(plan.tree["junctions"]) == 2
    assert len([c for c in plan.corridors if c.kind == "barrier"]) == 5
    assert sorted(plan.barrier_poses) == ["U1", "U2", "U3", "U4", "U5"]
    _pads_in_own_regions(circuit, plan)
    _assert_separated(plan, derive_isolation_rules(circuit))


@pytest.mark.parametrize("n_domains", [4, 5])
def test_a_chordless_ring_refuses_by_name(n_domains):
    """A–B–C–D(–E)–A with no chord: two siblings of a tree are two steps apart
    and the left-out barrier always joins the two ends of a path three or more
    long, so no T draws it. Refused, naming the ring — never a dropped
    barrier corridor."""
    with pytest.raises(IsolationFloorplanError, match="has a cycle") as exc:
        _plan(_ring_spec(n_domains))
    err = exc.value
    assert err.detail["reason"] == "barrier_graph_cycle"
    assert err.detail["junction"] == "no_t_layout"
    [ring] = err.detail["chordless_rings"]
    assert sorted(ring) == [chr(ord("A") + i) for i in range(n_domains)]
    assert "chordless ring" in str(err) and "T-junction" in str(err)


def test_a_three_cycle_on_a_board_too_small_refuses_with_slots():
    """The outline refusal survives the junction: one slot per corridor,
    the cross arm's included."""
    with pytest.raises(IsolationFloorplanError, match="does not fit") as exc:
        _plan(_triangle_spec((22.0, 22.0)))
    err = exc.value
    assert sorted(p.name for p in err.proposals) == [
        "iso_creepage_slot_MAINS_PATIENT", "iso_creepage_slot_MAINS_SELV",
        "iso_creepage_slot_PATIENT_SELV"]
    for p in err.proposals:
        x0, y0, x1, y1 = p.rect_mm
        assert 0.0 <= x0 < x1 <= 22.0 and 0.0 <= y0 < y1 <= 22.0
        assert p.achievable_creepage_mm < p.required_creepage_mm


def test_a_cross_arm_barrier_narrower_than_its_pair_refuses():
    """The cross-arm barrier is held to its own pair's creepage like the
    others: an SOIC-8 (3.85 mm between pad rows) cannot span the 4 mm
    SELV/patient arm."""
    spec = _triangle_spec()
    for p in spec["parts"]:
        if p["ref"] == "U2":
            p["footprint"] = "SOIC-8"
    with pytest.raises(IsolationFloorplanError,
                       match="cannot span the creepage their own pair") as exc:
        _plan(spec)
    assert list(exc.value.detail["barriers"]) == ["U2"]


# --- 4. the MCP seam ----------------------------------------------------------


def test_the_tool_plans_the_three_cycle_and_writes_the_sidecar(tmp_path):
    spec = _triangle_spec()
    sidecar = tmp_path / "tri.constraints.json"
    res = _call("plan_isolation_layout",
                {"spec": copy.deepcopy(spec), "constraints_out": str(sidecar)})
    _, plan = _plan(spec)
    assert res["ok"] is True, res
    assert res["plan"] == json.loads(json.dumps(plan.as_dict()))
    assert res["plan"]["counts"]["corridors"] == 3
    assert len(res["plan"]["tree"]["junctions"]) == 1
    for ref in ("T1", "T2", "U2"):
        assert res["constraints"][ref]["lock"] is True
    assert sidecar.is_file()

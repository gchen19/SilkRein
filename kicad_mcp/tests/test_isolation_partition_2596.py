"""SR-2596 — the isolation floorplan for three or more net-owning domains.

Lifts the DEFERRED slice of SR-751. Five concerns, kept apart:

* **the two-domain plan did not move** — byte comparison against a golden made
  on the tree before this landed;
* **the region tree** — one region per domain, one corridor per boundary, each
  at ITS pair's derived creepage (the placement twin of the SR-702 collapse), the
  highest-creepage unbridged pair kept non-adjacent when the outline allows;
* **the placed board passes the isolation DRC gate** — real ``place_board``,
  real ``kicad-cli pcb drc`` against the board's own per-pair ``iso_*`` rules,
  with an un-floorplanned control proving the gate can see;
* **the refusals** — too small (slot proposal per corridor), a barrier narrower
  than its own pair's creepage, a barrier on three domains (a barrier graph
  with a cycle plans since SR-2609 — ``test_isolation_junction_2609``);
* **the MCP seam** — ``plan_isolation_layout`` → sidecar → ``place_board``.

No Freerouting anywhere: the routing acceptance is the pre-route gate on the
placed board (SR-2596). The second SR-751 DEFERRED slice — a barrier whose own pads
pre-violate the rule under Freerouting — is out of scope and still deferred.
"""
from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project, parse_spec
from kicad_mcp.authoring.isolation_layout import (
    IsolationFloorplanError,
    check_corridor_clear,
    plan_isolation_regions,
)
from kicad_mcp.authoring.isolation_partition import (
    MultiDomainFloorplan,
    barrier_side_domains,
)
from kicad_mcp.authoring.isolation_rules import derive_isolation_rules
from kicad_mcp.authoring.pcb.footprint_geom import (
    courtyard_rect_world,
    pad_rect_world,
    pad_world_positions,
    rect_gap,
)
from kicad_mcp.autorouter.dsn_si import augment_dsn_text
from kicad_mcp.autorouter.isolation_dsn import (
    check_routed_isolation,
    isolation_class_rules,
    parse_dsn_class_clearances,
    verify_isolation_dsn,
)
from kicad_mcp.cli import KiCadCli

from ._isolation_two_domain_snapshot import snapshot

GOLDEN = Path(__file__).parent / "goldens" / "isolation_two_domain_2596.json"

# A through-hole wide body: pad rows 10.16 mm apart, 8.56 mm of bare board
# between them — enough to span a 2xMOPP (8 mm) corridor with its own copper.
DIP8 = "Package_DIP:DIP-8_W10.16mm"
_HALVES = [["1", "2", "3", "4"], ["5", "6", "7", "8"]]


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


# --- fixtures ---------------------------------------------------------------


def _part(ref, domain, footprint="0603"):
    return {"ref": ref, "value": "10k", "footprint": footprint,
            "isolation_domain": domain}


def _barrier(ref, kind, insulation, footprint=DIP8, **rating):
    return {"ref": ref, "value": kind, "footprint": footprint,
            "isolation_rating": {"type": kind, "insulation": insulation,
                                 "working_voltage_v": 250,
                                 "sides": copy.deepcopy(_HALVES), **rating}}


def _pair(a, b, insulation):
    return {"domain_a": a, "domain_b": b, "working_voltage_v": 250,
            "working_voltage_basis": "rms", "insulation": insulation}


def _medical_spec(board=(90.0, 40.0), mains_selv="2xMOOP",
                  mains_patient=True):
    """Mains / SELV / patient. Two barriers: T1 is the mains↔SELV supply, U2 the
    SELV↔patient isolator. The patient pair is 2 MOPP (8 mm); mains↔SELV is
    2 MOOP (5 mm), so the two barrier corridors genuinely differ. Mains↔patient
    is declared (2 MOPP) and bridged by nothing."""
    spec = {
        "parts": [
            _part("R1", "MAINS"), _part("C1", "MAINS", "0805"),
            _part("F1", "MAINS", "1206"),
            _part("R2", "SELV"), _part("C2", "SELV"),
            _part("U3", "SELV", "SOIC-8"),
            _part("R3", "PATIENT"), _part("C3", "PATIENT"),
            _part("U4", "PATIENT", "SOIC-8"),
            _barrier("T1", "transformer", mains_selv),
            _barrier("U2", "digital_isolator", "2xMOPP"),
        ],
        "nets": [
            {"name": "MAINS_L", "nodes": [["F1", "1"], ["R1", "1"]]},
            {"name": "MAINS_F", "nodes": [["F1", "2"], ["C1", "1"], ["T1", "1"]]},
            {"name": "MAINS_N", "nodes": [["R1", "2"], ["C1", "2"], ["T1", "4"]]},
            {"name": "SELV_5V", "nodes": [["T1", "8"], ["R2", "1"], ["C2", "1"],
                                          ["U3", "8"], ["U2", "1"]]},
            {"name": "SELV_GND", "nodes": [["T1", "5"], ["C2", "2"],
                                           ["U3", "4"], ["U2", "4"]]},
            {"name": "SELV_TX", "nodes": [["U3", "1"], ["R2", "2"], ["U2", "2"]]},
            {"name": "PAT_5V", "nodes": [["U2", "8"], ["R3", "1"], ["C3", "1"],
                                         ["U4", "8"]]},
            {"name": "PAT_GND", "nodes": [["U2", "5"], ["C3", "2"], ["U4", "4"]]},
            {"name": "PAT_RX", "nodes": [["U2", "7"], ["R3", "2"], ["U4", "1"]]},
        ],
        "isolation": {"pairs": [_pair("MAINS", "SELV", mains_selv),
                                _pair("SELV", "PATIENT", "2xMOPP")]},
        "board": {"size_mm": list(board), "layers": 2},
    }
    if mains_patient:
        spec["isolation"]["pairs"].append(_pair("MAINS", "PATIENT", "2xMOPP"))
    return spec


def _four_domain_spec(board=(90.0, 60.0)):
    """A SELV hub with the mains supply and TWO isolated patient channels — the
    barrier graph is a star, which no chain can lay out."""
    spec = _medical_spec(board)
    spec["parts"] += [_part("R4", "PATIENT_B"), _part("U5", "PATIENT_B", "SOIC-8"),
                      _barrier("U6", "digital_isolator", "2xMOPP")]
    spec["nets"] += [
        {"name": "PATB_5V", "nodes": [["U6", "8"], ["R4", "1"], ["U5", "8"]]},
        {"name": "PATB_GND", "nodes": [["U6", "5"], ["U5", "4"]]},
        {"name": "PATB_RX", "nodes": [["U6", "7"], ["R4", "2"], ["U5", "1"]]},
    ]
    for n in spec["nets"]:
        if n["name"] == "SELV_5V":
            n["nodes"].append(["U6", "1"])
        if n["name"] == "SELV_GND":
            n["nodes"].append(["U6", "4"])
    spec["isolation"]["pairs"] += [_pair(d, "PATIENT_B", "2xMOPP")
                                   for d in ("SELV", "MAINS", "PATIENT")]
    return spec


def _plan(spec, **kw):
    circuit = parse_spec(spec, strict=False)
    return circuit, plan_isolation_regions(
        circuit, derive_isolation_rules(circuit), **kw)


def _corridor(plan, a, b):
    [c] = [c for c in plan.corridors if set(c.domains) == {a, b}]
    return c


def _assert_separated(plan, ruleset):
    """Every pair with a rule: its two regions are at least its creepage apart."""
    for r in ruleset.rules:
        gap = rect_gap(plan.domain_regions[r.domain_a],
                       plan.domain_regions[r.domain_b])
        assert gap >= r.creepage_mm - 1e-6, (r.domain_a, r.domain_b, gap)


# --- 1. the two-domain plan did not move ------------------------------------


def test_the_two_domain_plan_is_byte_identical_to_before_2596():
    """The golden was written by ``_isolation_two_domain_snapshot`` on
    ``origin/main`` a729c616 — a tree with no ``isolation_partition`` module at
    all. Sixteen shapes: every insulation level on both axes, a margin, an
    explicit ``board_rect``, a certified-but-short barrier, and both
    refusals with their proposals.

    Regenerated once by SR-2657 with the same harness on its own tree: the
    static ``SOIC-8`` (U1) courtyard grew to cover its 4.9 mm body (y half
    2.455 -> 2.70), which moves U1's region rows by 0.245 mm a side. That is the
    whole diff; the plan's structure, corridors and refusals did not change."""
    assert snapshot() == GOLDEN.read_text()


def test_a_two_domain_plan_never_enters_the_partitioner(monkeypatch):
    import kicad_mcp.authoring.isolation_partition as part

    calls = []
    monkeypatch.setattr(part, "plan_multi_domain_regions",
                        lambda *a, **k: calls.append(a))
    assert json.loads(snapshot())["2xMOPP/x"]["plan"]["corridor"]["width_mm"] == 8.0
    assert calls == []


# --- 2. the region tree ------------------------------------------------------


def test_mains_selv_patient_is_a_chain_with_a_corridor_per_pair():
    """One region per domain; each barrier corridor is as wide as ITS pair's
    derived creepage — 5 mm and 8 mm on one board, not 8 and 8."""
    circuit, plan = _plan(_medical_spec())
    assert isinstance(plan, MultiDomainFloorplan)
    assert plan.tree["root"] == "MAINS"
    assert plan.tree["children"] == {"MAINS": ["SELV"], "PATIENT": [],
                                     "SELV": ["PATIENT"]}
    ms, sp = _corridor(plan, "MAINS", "SELV"), _corridor(plan, "SELV", "PATIENT")
    assert (ms.kind, ms.width_mm, ms.barrier_refs) == ("barrier", 5.0, ("T1",))
    assert (sp.kind, sp.width_mm, sp.barrier_refs) == ("barrier", 8.0, ("U2",))
    assert len(plan.corridors) == 2
    # The regions are in chain order along x and the corridors sit between.
    m, s, p = (plan.domain_regions[d] for d in ("MAINS", "SELV", "PATIENT"))
    assert m[2] == pytest.approx(ms.lo) and s[0] == pytest.approx(ms.hi)
    assert s[2] == pytest.approx(sp.lo) and p[0] == pytest.approx(sp.hi)
    # Each ordinary part is confined to its own domain's region.
    assert plan.regions["F1"] == m and plan.regions["U3"] == s
    assert plan.regions["U4"] == p
    _assert_separated(plan, derive_isolation_rules(circuit))
    # The singular ``corridor`` a two-domain reader looks at is a real one.
    assert plan.corridor is sp


def test_the_highest_creepage_unbridged_pair_is_not_adjacent():
    """SR-2596: mains↔patient is 8 mm with no barrier between them. The chain
    puts the whole SELV strip between the two; the T (SELV as the hub, mains
    and patient side by side) would spend 8 mm of board on a boundary nothing
    crosses, so it is only chosen when the chain does not fit."""
    circuit, plan = _plan(_medical_spec())
    assert plan.tree["unbridged_pairs"] == []
    assert not [c for c in plan.corridors if c.kind == "separation"]
    gap = rect_gap(plan.domain_regions["MAINS"], plan.domain_regions["PATIENT"])
    selv = plan.domain_regions["SELV"]
    assert gap == pytest.approx(5.0 + (selv[2] - selv[0]) + 8.0)

    # 30 mm of x cannot hold the chain; 80 mm of y can hold the T.
    circuit, tee = _plan(_medical_spec(board=(30.0, 80.0)))
    assert tee.tree["root"] == "SELV"
    assert set(tee.tree["children"]["SELV"]) == {"MAINS", "PATIENT"}
    [sep] = [c for c in tee.corridors if c.kind == "separation"]
    assert set(sep.domains) == {"MAINS", "PATIENT"} and sep.width_mm == 8.0
    assert sep.axis == "y" and sep.barrier_refs == ()
    _assert_separated(tee, derive_isolation_rules(circuit))


@pytest.mark.parametrize("insulation,expected_mm", [
    ("1xMOOP", 2.5), ("2xMOOP", 5.0), ("1xMOPP", 4.0)])
def test_each_corridor_tracks_its_own_pairs_creepage(insulation, expected_mm):
    """The placement twin of the SR-702 trap: change ONE pair's insulation and
    only that pair's corridor moves. A planner that sized every boundary to
    the board's worst pair would pass every separation check and be wrong."""
    _, plan = _plan(_medical_spec(mains_selv=insulation))
    assert _corridor(plan, "MAINS", "SELV").width_mm == pytest.approx(expected_mm)
    assert _corridor(plan, "MAINS", "SELV").creepage_mm == pytest.approx(expected_mm)
    assert _corridor(plan, "SELV", "PATIENT").width_mm == pytest.approx(8.0)
    assert "NOT hand-read" in _corridor(plan, "MAINS", "SELV").provenance


def test_a_barrier_is_pinned_by_its_copper_facing_its_own_domains():
    """Each barrier's pose puts the pads of each declared side at or inside the
    region of the domain those pads belong to — the property the pad-to-pad
    gate measures. Checked from the footprint, not from the pose's own
    bookkeeping."""
    for spec, kw in ((_medical_spec(), {}),
                     (_medical_spec(board=(30.0, 80.0)), {}),        # T: 180°
                     (_medical_spec(board=(40.0, 90.0)), {"axis": "y"})):
        circuit, plan = _plan(spec, **kw)
        ruleset = derive_isolation_rules(circuit)
        by_ref = {p.ref: p for p in circuit.parts}
        assert sorted(plan.barrier_poses) == ["T1", "U2"]
        for ref, pose in plan.barrier_poses.items():
            part = by_ref[ref]
            at, rot = (pose["x_mm"], pose["y_mm"]), pose["rotation_deg"]
            centres = pad_world_positions(part, at=at, rot_deg=rot)
            side_doms = barrier_side_domains(circuit, ruleset, part)
            assert sorted(d for s in side_doms for d in s) == sorted(pose["domains"])
            for side, doms in zip(_HALVES, side_doms, strict=True):
                [dom] = doms
                rx0, ry0, rx1, ry1 = plan.domain_regions[dom]
                for pad in side:
                    x0, y0, x1, y1 = pad_rect_world(part.footprint, pad,
                                                    centres[pad], rot)
                    assert (x0 >= rx0 - 1e-6 and x1 <= rx1 + 1e-6
                            and y0 >= ry0 - 1e-6 and y1 <= ry1 + 1e-6), (ref, pad, dom)
            assert pose["pad_side_gap_mm"] == pytest.approx(8.56)
        cons = plan.to_constraints().fixed
        assert cons["T1"].lock is True and cons["T1"].rotation_deg is not None
        assert cons["R1"].lock is False and cons["R1"].x_mm is None


def test_a_non_adjacent_pair_widens_the_strip_between_not_a_barrier_corridor():
    """A | B | C with 2.5 mm barrier corridors and an 8 mm A↔C requirement, on
    the narrowest board that fits: B is one 0603, so the two corridors plus
    B's own demand fall short of 8 mm. B's strip widens to make up the
    difference; the barrier corridors stay at 2.5 mm, because a barrier has to
    span them."""
    def spec(width):
        return {
            "parts": [_part("R1", "A"), _part("R2", "B"), _part("R3", "C"),
                      _barrier("U1", "optocoupler", "1xMOOP", "SOIC-8"),
                      _barrier("U2", "optocoupler", "1xMOOP", "SOIC-8")],
            "nets": [{"name": "A1", "nodes": [["R1", "1"], ["U1", "1"]]},
                     {"name": "B1", "nodes": [["U1", "8"], ["R2", "1"], ["U2", "1"]]},
                     {"name": "C1", "nodes": [["U2", "8"], ["R3", "1"]]}],
            "isolation": {"pairs": [_pair("A", "B", "1xMOOP"),
                                    _pair("B", "C", "1xMOOP"),
                                    _pair("A", "C", "2xMOPP")]},
            "board": {"size_mm": [width, 14.0], "layers": 2}}

    narrowest = None
    for tenths in range(300, 60, -5):
        try:
            circuit, plan = _plan(spec(tenths / 10.0))
        except IsolationFloorplanError:
            break
        if plan.tree["children"] != {"A": ["B"], "B": ["C"], "C": []}:
            break                              # the T took over: stop
        narrowest = (circuit, plan)
    assert narrowest is not None
    circuit, plan = narrowest
    assert _corridor(plan, "A", "B").width_mm == pytest.approx(2.5)
    assert _corridor(plan, "B", "C").width_mm == pytest.approx(2.5)
    b = plan.domain_regions["B"]
    assert b[2] - b[0] >= 3.0 - 1e-6            # 8 - 2.5 - 2.5
    _assert_separated(plan, derive_isolation_rules(circuit))


def test_an_undeclared_pair_that_ends_up_abutting_is_said_out_loud():
    """With no mains↔patient pair declared there is nothing to separate them
    by. The chain is still preferred (it keeps them apart for free); when only
    the T fits, the two regions share a boundary with no corridor and the plan
    says so rather than inventing a requirement or staying silent."""
    _, chain = _plan(_medical_spec(mains_patient=False))
    assert chain.tree["root"] == "MAINS" and not chain.warnings
    _, tee = _plan(_medical_spec(board=(30.0, 80.0), mains_patient=False))
    assert tee.tree["root"] == "SELV"
    assert any("NO corridor" in w and "MAINS" in w and "PATIENT" in w
               for w in tee.warnings)


# --- 3. four domains ---------------------------------------------------------


def test_four_domains_with_a_hub_plan_as_a_tree():
    """SELV bridges to mains and to two patient channels: a star. Every barrier
    gets the corridor of its own pair and every one of the six declared pairs
    is separated by at least its creepage."""
    circuit, plan = _plan(_four_domain_spec())
    ruleset = derive_isolation_rules(circuit)
    assert len(ruleset.rules) == 6
    assert sorted(plan.tree["barrier_pairs"]) == [
        ["MAINS", "SELV"], ["PATIENT", "SELV"], ["PATIENT_B", "SELV"]]
    assert {frozenset(c.domains): c.barrier_refs
            for c in plan.corridors if c.kind == "barrier"} == {
        frozenset(("MAINS", "SELV")): ("T1",),
        frozenset(("SELV", "PATIENT")): ("U2",),
        frozenset(("SELV", "PATIENT_B")): ("U6",)}
    [sep] = [c for c in plan.corridors if c.kind == "separation"]
    assert set(sep.domains) == {"PATIENT", "PATIENT_B"} and sep.width_mm == 8.0
    assert len(plan.domain_regions) == 4
    _assert_separated(plan, ruleset)


def test_a_barrier_graph_with_a_cycle_plans_as_a_t_junction_since_2609():
    """A fourth barrier between the two patient channels closes a loop
    SELV–PATIENT–PATIENT_B. SR-2596 refused it by name; SR-2609 draws it as a
    T-junction — the two patient channels side by side beyond SELV, U7 across
    the corridor between them — and every barrier still gets the corridor of
    its own pair. The refusal that remains (a chordless ring of four) is in
    ``test_isolation_junction_2609``."""
    spec = _four_domain_spec()
    spec["parts"].append(_barrier("U7", "digital_isolator", "2xMOPP"))
    for n in spec["nets"]:
        if n["name"] == "PAT_5V":
            n["nodes"].append(["U7", "1"])
        if n["name"] == "PATB_5V":
            n["nodes"].append(["U7", "8"])
    circuit, plan = _plan(spec)
    assert plan.tree["junction_pairs"] == [["PATIENT", "PATIENT_B"]]
    assert {frozenset(c.domains): c.barrier_refs
            for c in plan.corridors if c.kind == "barrier"} == {
        frozenset(("MAINS", "SELV")): ("T1",),
        frozenset(("SELV", "PATIENT")): ("U2",),
        frozenset(("SELV", "PATIENT_B")): ("U6",),
        frozenset(("PATIENT", "PATIENT_B")): ("U7",)}
    assert sorted(plan.barrier_poses) == ["T1", "U2", "U6", "U7"]
    _assert_separated(plan, derive_isolation_rules(circuit))


def test_a_barrier_on_three_domains_refuses_by_name():
    spec = _medical_spec()
    for n in spec["nets"]:                     # T1's secondary half: SELV + PATIENT
        if n["name"] == "PAT_5V":
            n["nodes"].append(["T1", "6"])
    with pytest.raises(IsolationFloorplanError,
                       match="cannot straddle two corridors") as exc:
        _plan(spec)
    assert exc.value.detail["barrier"] == "T1"


# --- 4. the outline refusals --------------------------------------------------


def test_a_board_too_small_refuses_with_a_slot_per_corridor():
    """Not a shrunk corridor — a refusal carrying the remedy, one slot per
    boundary, each stating what the outline can actually give that pair."""
    with pytest.raises(IsolationFloorplanError) as exc:
        _plan(_medical_spec(board=(30.0, 30.0)))
    err = exc.value
    assert "does not fit" in str(err) and "short by" in str(err)
    assert err.detail["corridor_mm"] == {"MAINS/PATIENT": 8.0, "MAINS/SELV": 5.0,
                                         "PATIENT/SELV": 8.0}
    assert err.detail["shortfall_mm"] > 0
    assert 0.0 < err.detail["corridor_scale"] < 1.0
    assert sorted(p.name for p in err.proposals) == [
        "iso_creepage_slot_MAINS_SELV", "iso_creepage_slot_PATIENT_SELV"]
    for p in err.proposals:
        assert p.width_mm >= 1.0 and p.shortfall_mm > 0
        assert p.achievable_creepage_mm < p.required_creepage_mm
        assert p.credited_creepage_mm is None      # KiCad measures; we do not
        x0, y0, x1, y1 = p.rect_mm
        assert 0.0 <= x0 < x1 <= 30.0 and 0.0 <= y0 < y1 <= 30.0
        assert "NOT hand-read" in p.provenance
    assert {p.required_creepage_mm for p in err.proposals} == {5.0, 8.0}
    assert err.as_dict()["proposals"][0]["rect_mm"]


def test_an_outline_that_fits_the_other_way_says_so():
    with pytest.raises(IsolationFloorplanError) as exc:
        _plan(_medical_spec(board=(14.0, 90.0)))
    assert exc.value.detail["other_axis_fits"] is True
    assert "pass axis='y'" in str(exc.value)
    _, plan = _plan(_medical_spec(board=(14.0, 90.0)), axis="y")
    assert plan.axis == "y" and len(plan.domain_regions) == 3


def test_a_barrier_narrower_than_its_own_pairs_creepage_refuses():
    """The requirement a barrier is held to is the creepage of the pair IT
    bridges: an SOIC-8 (3.85 mm between its pad rows) is fine across the
    2.5 mm mains↔SELV corridor and refused across the 8 mm patient one — the
    same package, two verdicts, on one board."""
    spec = _medical_spec(mains_selv="1xMOOP")
    for p in spec["parts"]:
        if p["ref"] in ("T1", "U2"):
            p["footprint"] = "SOIC-8"
    with pytest.raises(IsolationFloorplanError) as exc:
        _plan(spec)
    err = exc.value
    assert "cannot span the creepage their own pair requires" in str(err)
    assert list(err.detail["barriers"]) == ["U2"]
    assert err.detail["corridor_mm"] == {"U2": 8.0}
    [slot] = err.proposals
    assert slot.name == "iso_creepage_slot_U2" and slot.required_creepage_mm == 8.0
    # …and a CERTIFIED figure covering the pair plans, with the warning that
    # the pads now sit inside the corridor and the slot that would fix it.
    for p in spec["parts"]:
        if p["ref"] == "U2":
            p["isolation_rating"]["creepage_mm"] = 8.0
    _, plan = _plan(spec)
    assert any("U2 declares a CERTIFIED 8 mm" in w for w in plan.warnings)
    assert not any("T1" in w for w in plan.warnings)
    assert [p.name for p in plan.proposals] == ["iso_creepage_slot_U2"]


def test_no_outline_still_refuses_rather_than_inventing_one():
    spec = _medical_spec()
    spec.pop("board")
    with pytest.raises(IsolationFloorplanError, match="explicit board outline"):
        _plan(spec)


# --- 5. the placed board, and KiCad's verdict on it ---------------------------


def _place(spec, constrained=True, **kw):
    from kicad_mcp.authoring.pcb.board_placer import place_board
    circuit, plan = _plan(spec, **kw)
    placement = place_board(
        circuit, constraints=plan.to_constraints() if constrained else None)
    return circuit, plan, placement


def _build_placed(spec, placement, out_dir, name):
    placed = dict(spec)
    placed["parts"] = [
        {**p, "pcb_at_mm": list(placement.positions[p["ref"]]),
         "pcb_rotation_deg": placement.rotations.get(p["ref"], 0.0)}
        for p in spec["parts"]]
    res = build_project(placed, out_dir / name, project_name=name,
                        strict_footprints=False, schematic=False)
    return Path(res["files"]["pcb"])


_PLACED_CASES = {
    "chain": (_medical_spec, {}),
    "tee": (lambda: _medical_spec(board=(30.0, 80.0)), {}),        # T1 at 180°
    "star_y": (lambda: _four_domain_spec(board=(60.0, 90.0)), {"axis": "y"}),
}


@pytest.mark.parametrize("case", sorted(_PLACED_CASES))
def test_the_placer_honours_the_region_tree(case):
    """Real ``place_board`` under the plan's constraints: every corridor is
    free of everything but its own barriers, every part's courtyard is inside
    its domain's region, and each barrier sits at exactly its pinned pose."""
    make, kw = _PLACED_CASES[case]
    circuit, plan, placement = _place(make(), **kw)
    verdict = check_corridor_clear(plan, circuit, placement)
    assert verdict["ok"], verdict["intruders"]
    assert verdict["checked"] == len(circuit.parts)
    assert len(verdict["corridors"]) == len(plan.corridors)
    by_ref = {p.ref: p for p in circuit.parts}
    for ref, dom in plan.part_domain.items():
        x0, y0, x1, y1 = courtyard_rect_world(
            by_ref[ref], at=placement.positions[ref],
            rot_deg=placement.rotations.get(ref))
        rx0, ry0, rx1, ry1 = plan.domain_regions[dom]
        assert (x0 >= rx0 - 1e-6 and x1 <= rx1 + 1e-6
                and y0 >= ry0 - 1e-6 and y1 <= ry1 + 1e-6), (ref, dom)
    for ref, pose in plan.barrier_poses.items():
        assert placement.positions[ref] == pytest.approx(
            (pose["x_mm"], pose["y_mm"]))
        assert placement.rotations[ref] == pose["rotation_deg"]


def test_a_part_in_a_corridor_is_named_with_the_corridor_it_is_in():
    circuit, plan, placement = _place(_medical_spec())
    c = _corridor(plan, "SELV", "PATIENT")
    positions = dict(placement.positions)
    positions["R3"] = (c.centre, 5.0)
    verdict = check_corridor_clear(plan, circuit, positions=positions,
                                   rotations=dict(placement.rotations))
    assert not verdict["ok"]
    [hit] = verdict["intruders"]
    assert hit["ref"] == "R3" and set(hit["corridor_domains"]) == {"SELV", "PATIENT"}


@pytest.mark.parametrize("case", sorted(_PLACED_CASES))
def test_the_placed_board_passes_the_isolation_drc_gate(case, cli, tmp_path):
    """SR-2596 acceptance. ``kicad-cli pcb drc`` against the built board's own
    ``.kicad_dru``: every declared pair has its ``iso_clearance_*`` and
    ``iso_creepage_*`` rule, and no pad of one domain is within the pair's
    distance of a pad of the other — with NO ``certified_barriers`` exemption,
    because each barrier spans its corridor with its own copper."""
    make, kw = _PLACED_CASES[case]
    spec = make()
    circuit, _, placement = _place(spec, **kw)
    pcb = _build_placed(spec, placement, tmp_path, f"iso_{case}")
    gate = check_routed_isolation(pcb, cli=cli,
                                  report_path=tmp_path / "gate.json")
    pairs = len(derive_isolation_rules(circuit).rules)
    assert gate["checked"] is True
    assert len(gate["rule_names"]) == 2 * pairs
    assert gate["ok"] is True, gate["violations"]
    assert gate["counts"]["violations"] == 0
    assert gate["counts"]["barrier_internal"] == 0


def test_the_gate_can_see_the_same_board_without_the_floorplan(cli, tmp_path):
    """The control. The same spec placed by the default cascade — no regions —
    fails the same gate on every one of the three pairs, so the green above is
    the floorplan's doing and not a gate that reports nothing."""
    spec = _medical_spec()
    _, _, placement = _place(spec, constrained=False)
    pcb = _build_placed(spec, placement, tmp_path, "iso_control")
    gate = check_routed_isolation(pcb, cli=cli,
                                  report_path=tmp_path / "gate.json")
    assert gate["checked"] is True and gate["ok"] is False
    by_rule = gate["counts"]["by_rule"]
    for pair in ("MAINS_PATIENT", "MAINS_SELV", "PATIENT_SELV"):
        assert by_rule[f"iso_clearance_{pair}"] > 0, by_rule


# --- 6. the router's per-pair rules, confirmed on three pairs -----------------

_DSN = """(pcb "toy.dsn"
  (parser (string_quote ")(space_in_quoted_tokens on)(host_cad "KiCad"))
  (resolution um 10)
  (unit um)
  (structure
    (layer F.Cu (type signal))
    (layer B.Cu (type signal))
    (via "Via[0-1]_600:300_um")
    (rule (width 250) (clearance 200))
  )
  (network
    (class kicad_default "" %s
      (rule (width 250) (clearance 200))
    )
  )
  (wiring
  )
)
"""


def test_three_pairs_reach_the_dsn_as_three_class_class_rules():
    """SR-2596: "confirm with three domains rather than assume". The medical
    fixture's three pairs — two of them at the SAME 8 mm — leave
    ``isolation_class_rules`` as three ``class_class`` rules keyed by pair, the
    5 mm one still 5 mm, and the read-back verifier accepts the DSN."""
    circuit = parse_spec(_medical_spec(), strict=False)
    ruleset = derive_isolation_rules(circuit)
    rules = isolation_class_rules(ruleset)
    assert len(rules) == 3
    nets = sorted(ruleset.net_netclass)
    out = augment_dsn_text(_DSN % " ".join(nets), isolation_rules=rules)
    cc = parse_dsn_class_clearances(out)
    assert cc == {("ISO_MAINS", "ISO_PATIENT"): pytest.approx(8.0),
                  ("ISO_MAINS", "ISO_SELV"): pytest.approx(5.0),
                  ("ISO_PATIENT", "ISO_SELV"): pytest.approx(8.0)}
    verify_isolation_dsn(out, rules)


# --- 7. the MCP seam ----------------------------------------------------------


def _call(name, args):
    import kicad_mcp.server as server
    return asyncio.run(server.mcp._tool_manager.call_tool(name, args))


def test_the_tool_returns_the_library_plan_and_writes_the_sidecar(tmp_path):
    spec = _medical_spec()
    sidecar = tmp_path / "med.constraints.json"
    res = _call("plan_isolation_layout",
                {"spec": spec, "constraints_out": str(sidecar)})
    _, plan = _plan(spec)
    assert res["ok"] is True
    assert res["plan"] == json.loads(json.dumps(plan.as_dict()))
    assert res["plan"]["counts"]["corridors"] == 2
    assert res["constraints"]["T1"]["lock"] is True
    assert res["constraints"]["T1"]["rotation_deg"] == 0.0
    assert "rotation_deg" not in res["constraints"]["R1"]
    assert res["constraints_path"] == str(sidecar)

    # The sidecar is the file ``place_board`` reads — round-trip it through
    # the loader the placer uses, then through the placer's own MCP tool.
    from kicad_mcp.constraints import load_constraints
    loaded = load_constraints(sidecar).fixed
    want = plan.to_constraints().fixed
    assert sorted(loaded) == sorted(want)
    for ref, c in want.items():
        got = loaded[ref]
        assert got.region == pytest.approx(c.region)
        assert (got.x_mm, got.y_mm, got.rotation_deg, got.lock) == (
            c.x_mm, c.y_mm, c.rotation_deg, c.lock)

    placed = _call("place_board", {"spec": spec,
                                   "out_path": str(tmp_path / "med.kicad_pcb")})
    assert placed["ok"] is True, placed
    assert placed["legality"]["legal"] is True
    assert placed["board_score"]["summary"]["constraint_violations"] == 0
    # The barriers arrived as HARD anchors at the planned pose, and every part
    # (barriers included) as a keep-in region.
    locked = placed["report"]["locked_anchors"]
    assert sorted(locked) == ["T1", "U2"]
    for ref, pose in plan.barrier_poses.items():
        assert locked[ref] == pytest.approx((pose["x_mm"], pose["y_mm"]), abs=1e-3)
    assert sorted(placed["report"]["regions"]) == sorted(want)


def test_the_tool_refuses_a_small_board_with_the_proposals(tmp_path):
    res = _call("plan_isolation_layout",
                {"spec": _medical_spec(), "board_size_mm": [30.0, 30.0],
                 "constraints_out": str(tmp_path / "x.constraints.json")})
    assert res["ok"] is False and "does not fit" in res["error"]
    assert len(res["proposals"]) == 2
    assert not (tmp_path / "x.constraints.json").exists()


def test_the_two_domain_tool_output_carries_no_new_constraint_keys():
    from ._isolation_two_domain_snapshot import two_domain_spec
    res = _call("plan_isolation_layout", {"spec": two_domain_spec()})
    assert res["ok"] is True and "corridors" not in res["plan"]
    assert set(res) == {"ok", "standard", "plan", "constraints"}
    for entry in res["constraints"].values():
        assert set(entry) == {"region", "x_mm", "y_mm", "reason"}


def test_the_tool_description_fits_and_names_the_new_argument():
    import kicad_mcp.server as server
    tool = {t.name: t for t in asyncio.run(server.mcp.list_tools())}[
        "plan_isolation_layout"]
    assert set(tool.inputSchema["properties"]) == {
        "spec", "standard", "axis", "board_size_mm", "constraints_out"}
    assert "Three or more" in tool.description

"""SR-1015 — power-flow anchors: derive the upstream→downstream structure from the
CIRCUIT, not from a datasheet figure.

The ``datasheet_ref`` figure-anchor path supplies the which-IC-edge / which-end-
is-upstream structure to 1 of 29 library recipes and SR-1011 measured it firing on
**0** (``intent_ref`` preempts it). The circuit carries the same information on
every board, so ``pcb/power_flow.py`` derives it and ``pack_order="power_flow"``
feeds it to the placer — the cascade's shelf sequence *is* the global
arrangement on these single-cluster boards, and the same rank orders the
force-directed grid seed.

Every test here is written so its BAD arm fails: the no-flow no-op is checked
against real coordinates (not just a flag), the win tests are paired with a
REVERSED-rank sabotage arm, and the T4/T6 toy canaries assert the analytic
answer, not the objective the lever optimises.
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb import toys
from kicad_mcp.authoring.pcb.board_placer import (
    PACK_ORDERS,
    BoardPlacerConfig,
    _pack_sort_key,
    place_board,
)
from kicad_mcp.authoring.pcb.force_directed import _grid_init
from kicad_mcp.authoring.pcb.power_flow import (
    classify_rail_role,
    power_flow,
    power_flow_rank,
)
from kicad_mcp.authoring.pcb_writer import parse_spec

CORPUS = Path(__file__).parent / "datasets/hand_authored_references"
# SR-1230: the free baseline is the plain cascade; with inferred decoupling on,
# the bare board is competitive with the recipe — that is the lever's point, not this test's
PLAIN = BoardPlacerConfig(infer_decouples=False)
PF = BoardPlacerConfig(pack_order="power_flow", infer_decouples=False)


def _circ(name: str):
    return parse_spec(json.loads((CORPUS / name / "spec.json").read_text()),
                      strict=False)


def _hpwl(pl) -> float:
    return pl.score.to_dict()["summary"]["hpwl"]


# --- 1. the derivation ------------------------------------------------------

@pytest.mark.parametrize(("name", "role"), [
    ("VIN", "source"), ("PVIN3", "source"), ("VBUS", "source"),
    ("VBAT", "source"), ("IN1", "source"), ("VDD", "source"), ("VCC", "source"),
    ("VOUT", "sink"), ("VOUT2", "sink"), ("OUT", "sink"), ("SYS", "sink"),
    ("+3V3", "sink"), ("1V8", "sink"),
    ("SW", "other"), ("FB", "other"), ("GND", "other"), ("BOOT", "other"),
])
def test_rail_roles(name, role):
    assert classify_rail_role(name) == role


def test_vin_family_suppresses_the_generic_supply_fallback():
    """An LMR33630 names both VIN (the board input) and VCC (the IC's internal
    bias rail). Treating VCC as an input would drag its bypass cap to the input
    edge, so the primary-input family must suppress the VDD/VCC fallback."""
    pf = power_flow(_circ("lmr33630"))
    assert pf.ok
    assert set(pf.source_rails) == {"VIN"}
    assert set(pf.sink_rails) == {"VOUT"}


def test_rank_runs_input_to_output_through_the_ic():
    """The electrical reading of the rank: the input cap is upstream of the IC,
    the IC upstream of the inductor, the inductor upstream of the output caps."""
    pf = power_flow(_circ("lmr33630"))
    r = pf.rank
    assert r["C1"] < r["U1"] < r["L1"] < r["C5"]        # Cin < IC < L < Cout
    assert all(0.0 <= v <= 1.0 for v in r.values())


def test_ground_is_excluded_from_the_hop_graph():
    """GND touches nearly every part; leaving it in the graph would put every
    part 2 hops from every rail and flatten the rank to a constant."""
    r = power_flow_rank(_circ("lmr33630"))
    assert len({round(v, 6) for v in r.values()}) > 1


def test_no_derivable_flow_reports_why():
    """A pure decoupling board has no input rail. The lever must say so rather
    than invent an ordering."""
    pf = power_flow(_circ("mcu_decoupling_congestion"))
    assert not pf.ok
    assert pf.rank == {}
    assert "source" in pf.reason


def test_derivation_reads_no_recipe_and_no_figure():
    """The acceptance bar: anchors derived with no recipe/figure input. The
    module must not import the recipe or datasheet-placement machinery."""
    src = (Path(__file__).parents[1] / "kicad_mcp/authoring/pcb/power_flow.py"
           ).read_text()
    for banned in ("recipes", "datasheet_placement", "intent_ref", "datasheet_ref"):
        assert f"import {banned}" not in src and f"from ..{banned}" not in src


# --- 2. the knob's contract -------------------------------------------------

def test_key_is_declared_and_default_is_still_height():
    assert "power_flow" in PACK_ORDERS
    assert BoardPlacerConfig().pack_order == "height"


def test_default_path_never_computes_the_flow():
    """Default builds must not even carry the report block — that is the cheap
    proof the default path is untouched."""
    assert "power_flow" not in place_board(_circ("lmr33630")).report


def test_the_anchors_are_reported_when_engaged():
    rep = place_board(_circ("lmr33630"), config=PF).report["power_flow"]
    assert rep["ok"] and rep["source_rails"] == ["VIN"] and rep["sink_rails"] == ["VOUT"]
    assert rep["n_ranked"] == len(_circ("lmr33630").parts)


def test_a_board_with_no_flow_places_identically_to_the_default():
    """Not just ``ok=False`` — the *coordinates* must be unchanged, because the
    fallback to "height" is what makes the lever safe to expose at all."""
    circ = _circ("mcu_decoupling_congestion")
    a, b = place_board(circ, config=PLAIN), place_board(circ, config=PF)
    assert a.positions == b.positions
    assert a.rotations == b.rotations
    assert b.report["power_flow"]["ok"] is False


def test_empty_rank_falls_back_to_the_height_key():
    """The unit form of the same contract, at the sort key."""
    half = {"A": (1.0, 5.0), "B": (4.0, 2.0), "C": (3.0, 5.0)}
    assert (sorted(half, key=_pack_sort_key("power_flow", half, {}, {}))
            == sorted(half, key=_pack_sort_key("height", half, {})))


def test_the_key_sorts_ascending_by_rank():
    """The shelf pack fills left→right, so upstream must sort FIRST — the one
    key in the family that is not descending."""
    half = {"A": (1.0, 1.0), "B": (1.0, 9.0), "C": (1.0, 5.0)}
    rank = {"A": 0.9, "B": 0.5, "C": 0.1}
    assert sorted(half, key=_pack_sort_key("power_flow", half, {}, rank)) == ["C", "B", "A"]


def test_height_breaks_ties_within_one_flow_depth():
    half = {"A": (1.0, 1.0), "B": (1.0, 9.0)}
    rank = {"A": 0.5, "B": 0.5}
    assert sorted(half, key=_pack_sort_key("power_flow", half, {}, rank)) == ["B", "A"]


def test_grid_init_seeds_the_fd_relaxation_in_flow_order():
    """Slice 2: the same rank orders the force-directed seed, so one knob means
    one thing on both placement strategies."""
    circ = _circ("lmr33630")
    interior = [p for p in circ.parts if p.role != "connector"]
    half = {p.ref: (1.0, 1.0) for p in circ.parts}
    rank = power_flow_rank(circ)
    seeded = _grid_init(interior, half, 1.0, rank)
    plain = _grid_init(interior, half, 1.0)
    assert seeded != plain
    # the most-upstream part is seeded in the first grid cell
    first = min(seeded, key=lambda r: (seeded[r][1], seeded[r][0]))
    assert rank[first] == min(rank[p.ref] for p in interior)


# --- 3. what it buys, and the sabotage arm ----------------------------------

_WIN_BOARDS = ["lmr33630", "tps59124", "tps546c23", "adp5052", "tps65263",
               "max38641", "tlv70033", "tps7h4012", "ams1117"]


@pytest.mark.parametrize("name", _WIN_BOARDS)
def test_flow_order_shortens_the_board_and_keeps_every_tier_clean(name):
    """Measured 2026-08-23: −10 % … −52 % HPWL on 21 of 24 corpus+gallery
    boards, 3 exact ties (the no-flow boards), zero losses, all hard tiers
    clean. ⚠ HPWL is not routability — the FR arm is UNRUN (SR-1015), which is
    why the default stays "height"."""
    circ = _circ(name)
    base, flow = place_board(circ, config=PLAIN), place_board(circ, config=PF)
    assert _hpwl(flow) < _hpwl(base), f"{name}: {_hpwl(base)} -> {_hpwl(flow)}"
    assert flow.score.to_dict()["lex_tuple"] == [0, 0, 0, 0]


def test_reversing_the_flow_is_worse_than_following_it():
    """The anti-vacuity arm. If the win came from "any non-height sequence"
    rather than from the flow DIRECTION, the reversed-rank board would score the
    same. It must not."""
    circ = _circ("lmr33630")
    rank = power_flow_rank(circ)
    reversed_circ = circ            # same circuit; sabotage the ranks instead

    fwd = place_board(reversed_circ, config=PF)
    # rebuild the placement with the rank inverted by flipping the rail roles:
    # sinks become sources by renaming, which is the smallest honest sabotage.
    swapped = replace(circ, nets=[
        replace(n, name={"VIN": "VOUT", "VOUT": "VIN"}.get(n.name, n.name))
        for n in circ.nets])
    rev = place_board(swapped, config=PF)
    assert power_flow_rank(swapped)["C1"] > rank["C1"]      # the sabotage bit
    assert _hpwl(fwd) < _hpwl(rev), (_hpwl(fwd), _hpwl(rev))


# --- 4. toy canaries (the analytic answers) ---------------------------------

@pytest.fixture(scope="module")
def t4(tmp_path_factory):
    work = tmp_path_factory.mktemp("pf_t4")
    return (toys.build_toy("which_edge", work / "h"),
            toys.build_toy("which_edge", work / "pf",
                           build_kw={"placer": PF}))


def test_t4_which_edge_keeps_its_known_answer_and_faces_the_input(t4):
    """T4's analytic answer: U1's VIN pad must be nearer J1 (the input header)
    than its VOUT pad is. The kickoff names T4 as SR-1015's validation target.
    Flow order more than halves the VIN→J1 distance (15.04 → 6.21 mm)."""
    base, flow = (toys.known_answer(b) for b in t4)
    assert base["ok"] and flow["ok"]
    assert flow["detail"]["vin_to_j1"] < base["detail"]["vin_to_j1"]
    assert flow["detail"]["vin_to_j1"] < flow["detail"]["vout_to_j1"]


def test_t4_sabotage_still_rejected_under_the_lever(tmp_path):
    """A gate whose bad arm passes is vacuous: the 180°-flipped IC must still
    fail T4's known answer with the lever on."""
    b = toys.build_toy("which_edge", tmp_path, arm="ic_flipped",
                       build_kw={"placer": PF})
    assert toys.known_answer(b)["ok"] is False


def test_t6_chain_pack_recovers_the_chain_order(tmp_path):
    """T6's known answer is a chain laid out IN ORDER; the ledger records it
    False (the height key packs the chain as a size-sorted column). The derived
    rank is exactly monotone R1…R6 and cuts ``chain_hpwl`` 54.58 → 33.68 with
    one 0.31 mm projection inversion left from the shelf wrap — a near-miss, not
    a pass, and recorded as such."""
    circ = toys._circuit(toys.spec_chain_pack())
    rank = power_flow_rank(circ)
    assert sorted(rank, key=rank.get) == [f"R{i}" for i in range(1, 7)]

    base = toys.known_answer(toys.build_toy("chain_pack", tmp_path / "h"))
    flow = toys.known_answer(toys.build_toy("chain_pack", tmp_path / "pf",
                                            build_kw={"placer": PF}))
    assert flow["detail"]["chain_hpwl"] < base["detail"]["chain_hpwl"]
    inversions = lambda d: sum(  # noqa: E731
        1 for i in range(5) if d["projection"][i] >= d["projection"][i + 1])
    assert inversions(flow["detail"]) < inversions(base["detail"])


@pytest.mark.parametrize("name", sorted(toys.TOYS))
def test_no_toy_loses_its_known_answer_or_a_hard_tier(name, tmp_path):
    """The ledger's route-free half must not regress under the lever. (HPWL is
    NOT asserted here: the recipe-bearing toys pay +5…10 % HPWL for the global
    order, which is a real cost and is recorded in the PR, not hidden.)"""
    ledger = toys.load_ledger()["boards"][name]["route_free"]
    m = toys.route_free_metrics(
        toys.build_toy(name, tmp_path, build_kw={"placer": PF}))
    assert m["known_ok"] or not ledger["known_ok"], name
    # No hard tier may get WORSE than the ledger. (T10 `adjacent_pin_companions`
    # is a bare tight pack — its ledger records 5 scorer courtyard overlaps by
    # design, SR-1222 — so "== [0, 0, 0, 0]" is not the invariant; "no worse" is.)
    assert m["lex"] <= ledger["lex"], (name, m["lex"], ledger["lex"])


# --- 5. the agent-facing seam -----------------------------------------------

def test_placer_config_exposes_the_key_without_moving_the_default():
    from kicad_mcp.authoring.pcb.board_placer import placer_config
    assert placer_config() is None                      # still the historical path
    cfg = placer_config(pack_order="power_flow")
    assert cfg is not None and cfg.pack_order == "power_flow"
    assert cfg.global_place is False                    # cascade, not FD
    g = placer_config("global", pack_order="power_flow")
    assert g.global_place and g.pack_order == "power_flow"
    with pytest.raises(ValueError, match="pack_order"):
        placer_config(pack_order="nonsense")

"""SR-751 (Layer 4 of SR-747) — isolation spacing feeds FORWARD into routing/placement.

Three concerns, kept apart, mirroring the three things SR-751 asks for:

* **the router** — domain-pair clearances as Specctra ``class_class`` rules,
  and the read-back that proves they are in the file the router will open. The
  SR-702 collapse (per-pair rules becoming one global widest clearance) gets its
  own named test, because it is the failure that looks most like success.
* **the placer** — a two-domain partition with a barrier corridor whose width
  is the *derived* creepage. The corridor-tracks-its-input test is the one that
  distinguishes this from a hardcode.
* **the refusal** — a board that cannot meet spacing must fail loudly with the
  slot proposal attached, and the slot's creepage credit must be measured by
  ``kicad-cli``, never asserted by us (SR-750's oracle discipline, SR-769's lesson).

The DSN-level tests are pure text work and run everywhere. The ones that need
real ``kicad-cli`` sit behind the same capability probe SR-750 built, so a CLI
that does not enforce creepage xfails loudly instead of reporting a green that
means nothing.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project, parse_spec
from kicad_mcp.authoring.isolation_layout import (
    MIN_SLOT_WIDTH_MM,
    IsolationFloorplanError,
    check_corridor_clear,
    emit_creepage_slots,
    plan_isolation_regions,
)
from kicad_mcp.authoring.isolation_rules import derive_isolation_rules
from kicad_mcp.autorouter.dsn_si import augment_dsn_text
from kicad_mcp.autorouter.isolation_dsn import (
    IsolationDsnError,
    certified_barriers_from_spec,
    check_routed_isolation,
    isolation_class_rules,
    isolation_rule_names,
    isolation_rules_from_project,
    parse_dsn_class_clearances,
    parse_dsn_class_nets,
    probe_creepage_enforced,
    router_clearance_mm,
    verify_isolation_dsn,
)
from kicad_mcp.cli import KiCadCli


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


# --- fixtures ---------------------------------------------------------------


def _two_domain_spec(insulation="2xMOPP", working_voltage_v=250,
                     board_size_mm=(60.0, 40.0)):
    """MAINS and SELV joined only by an optocoupler — SR-750's ``_opto_spec``
    with a board so the floorplan has an outline to partition."""
    spec = {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0603",
             "isolation_domain": "MAINS"},
            {"ref": "R2", "value": "10k", "footprint": "0603",
             "isolation_domain": "SELV"},
            {"ref": "U1", "value": "TLP785", "footprint": "SOIC-8",
             "isolation_rating": {
                 "type": "optocoupler", "insulation": "2xMOPP",
                 "working_voltage_v": working_voltage_v,
                 # A real 2xMOPP opto states its certified external creepage;
                 # SR-748 put the field here so the floorplan can trust the
                 # datasheet instead of guessing from a footprint outline.
                 "creepage_mm": 8.0,
                 "sides": [["1", "2"], ["3", "4"]]}},
        ],
        "nets": [
            {"name": "MAINS_L", "nodes": [["R1", "1"], ["U1", "1"]]},
            {"name": "MAINS_N", "nodes": [["R1", "2"], ["U1", "2"]]},
            {"name": "SELV_OUT", "nodes": [["U1", "3"], ["R2", "1"]]},
            {"name": "SELV_GND", "nodes": [["U1", "4"], ["R2", "2"]]},
        ],
        "isolation": {"pairs": [{
            "domain_a": "MAINS", "domain_b": "SELV",
            "working_voltage_v": working_voltage_v,
            "working_voltage_basis": "rms", "insulation": insulation}]},
    }
    if board_size_mm:
        spec["board"] = {"size_mm": list(board_size_mm), "layers": 2}
    return spec


def _three_domain_spec():
    """MAINS / SELV / PATIENT, two barriers. The SR-702 subject: two pairs at two
    DIFFERENT insulation levels, so the derived distances genuinely differ and a
    collapse to one global clearance is detectable."""
    return {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0603", "isolation_domain": "MAINS"},
            {"ref": "R2", "value": "10k", "footprint": "0603", "isolation_domain": "SELV"},
            {"ref": "R3", "value": "10k", "footprint": "0603", "isolation_domain": "PATIENT"},
            {"ref": "U1", "value": "TLP785", "footprint": "SOIC-8", "isolation_rating": {
                "type": "optocoupler", "insulation": "2xMOPP",
                "working_voltage_v": 250, "sides": [["1", "2"], ["3", "4"]]}},
            {"ref": "U2", "value": "TLP785", "footprint": "SOIC-8", "isolation_rating": {
                "type": "optocoupler", "insulation": "2xMOPP",
                "working_voltage_v": 250, "sides": [["1", "2"], ["3", "4"]]}},
        ],
        "nets": [
            {"name": "MAINS_L", "nodes": [["R1", "1"], ["U1", "1"]]},
            {"name": "MAINS_N", "nodes": [["R1", "2"], ["U1", "2"]]},
            {"name": "SELV_OUT", "nodes": [["U1", "3"], ["R2", "1"], ["U2", "1"]]},
            {"name": "SELV_GND", "nodes": [["U1", "4"], ["R2", "2"], ["U2", "2"]]},
            {"name": "PAT_OUT", "nodes": [["U2", "3"], ["R3", "1"]]},
            {"name": "PAT_GND", "nodes": [["U2", "4"], ["R3", "2"]]},
        ],
        "isolation": {"pairs": [
            # 1xMOOP: 2.5 mm creepage / 2.0 clearance
            {"domain_a": "MAINS", "domain_b": "SELV", "working_voltage_v": 250,
             "working_voltage_basis": "rms", "insulation": "1xMOOP"},
            # 2xMOPP: 8.0 mm creepage / 5.0 clearance — deliberately different
            {"domain_a": "SELV", "domain_b": "PATIENT",
             "working_voltage_v": 250, "working_voltage_basis": "rms",
             "insulation": "2xMOPP"},
        ]},
    }


def _ruleset(spec):
    return derive_isolation_rules(parse_spec(spec, strict=False))


def _refs(hit):
    """Footprint refs named by a gate hit's items."""
    import re
    return {m.group(1) for it in hit["items"]
            for m in [re.search(r"\bof (\S+) on\b", it["description"])] if m}


def _placed_board(spec, tmp_path, name):
    """Build the bundle at the ISOLATION FLOORPLAN's placement.

    The default cascade packs both domains together, so an un-floorplanned
    board is drowning in genuine cross-domain violations and proves nothing
    about the barrier-terminal case. This is the placement SR-751 exists to
    produce."""
    from kicad_mcp.authoring.pcb.board_placer import place_board
    circuit = parse_spec(spec, strict=False)
    plan = plan_isolation_regions(circuit, _ruleset(spec))
    placement = place_board(circuit, constraints=plan.to_constraints())
    placed = dict(spec)
    placed["parts"] = [
        {**p, "pcb_at_mm": list(placement.positions[p["ref"]]),
         "pcb_rotation_deg": placement.rotations.get(p["ref"], 0.0)}
        if p["ref"] in placement.positions else p for p in spec["parts"]]
    res = build_project(placed, tmp_path / name, project_name=name,
                        strict_footprints=False)
    return Path(res["files"]["pcb"])


_MINIMAL_DSN = """(pcb "toy.dsn"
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
    (class kicad_default "" MAINS_L MAINS_N SELV_OUT SELV_GND
      (rule (width 250) (clearance 200))
    )
  )
  (wiring
  )
)
"""


# --- 1. the router: per-pair class_class rules in the DSN -------------------


def test_the_derived_pair_becomes_a_class_class_rule_in_the_dsn():
    """SR-751 acceptance 1, the inspection half. Not "the code path ran" — the
    rule is parsed back out of the DSN text the router would be handed."""
    rules = isolation_class_rules(_ruleset(_two_domain_spec()))
    assert len(rules) == 1
    out = augment_dsn_text(_MINIMAL_DSN, isolation_rules=rules)

    cc = parse_dsn_class_clearances(out)
    assert cc == {("ISO_MAINS", "ISO_SELV"): pytest.approx(8.0)}
    nets = parse_dsn_class_nets(out)
    assert nets["ISO_MAINS"] == ["MAINS_L", "MAINS_N"]
    assert nets["ISO_SELV"] == ["SELV_GND", "SELV_OUT"]
    # …and the nets left the default class, or Freerouting keeps them in the
    # default clearance class and never consults the class_class (measured).
    assert not set(nets["kicad_default"]) & {"MAINS_L", "SELV_OUT"}


def test_the_router_is_held_to_creepage_not_just_clearance():
    """A router held only to the (smaller) clearance produces a board that
    fails its own creepage rule, because on a bare board the surface path IS
    the air path. 2xMOPP is 8 mm creepage / 5 mm clearance; the DSN must carry
    8, not 5."""
    rule = _ruleset(_two_domain_spec()).rules[0]
    assert (rule.creepage_mm, rule.clearance_mm) == (8.0, 5.0)
    assert router_clearance_mm(rule.clearance_mm, rule.creepage_mm) == 8.0
    # A planned slot buys creepage, never clearance — so the credit can never
    # take the router below the air-gap requirement.
    assert router_clearance_mm(5.0, 8.0, slot_credit_mm=10.0) == 5.0


def test_two_pairs_keep_two_distinct_clearances_the_702_trap():
    """SR-702, named. A class-to-class rule that collapses into one global widest
    clearance routes legally, passes every board-level check, and demonstrates
    nothing about per-pair enforcement. The DSN must carry BOTH numbers."""
    rules = isolation_class_rules(_ruleset(_three_domain_spec()))
    assert len(rules) == 2
    out = augment_dsn_text(_MINIMAL_DSN.replace(
        "MAINS_L MAINS_N SELV_OUT SELV_GND",
        "MAINS_L MAINS_N SELV_OUT SELV_GND PAT_OUT PAT_GND"),
        isolation_rules=rules)

    cc = parse_dsn_class_clearances(out)
    assert cc[("ISO_MAINS", "ISO_SELV")] == pytest.approx(2.5)      # 1xMOOP
    assert cc[("ISO_PATIENT", "ISO_SELV")] == pytest.approx(8.0)    # 2xMOPP
    assert len(set(cc.values())) == 2, "collapsed to one global clearance (SR-702)"


def test_verify_refuses_a_collapsed_dsn():
    """The assertion itself has to fail on the bad input, or it is decoration.
    Hand-collapse both pairs to the widest value and the verifier must refuse."""
    rules = isolation_class_rules(_ruleset(_three_domain_spec()))
    out = augment_dsn_text(_MINIMAL_DSN.replace(
        "MAINS_L MAINS_N SELV_OUT SELV_GND",
        "MAINS_L MAINS_N SELV_OUT SELV_GND PAT_OUT PAT_GND"),
        isolation_rules=rules)
    collapsed = out.replace("(clearance 2500)", "(clearance 8000)")
    with pytest.raises(IsolationDsnError, match="collapsed into a single"):
        verify_isolation_dsn(collapsed, rules)


def test_verify_refuses_a_dropped_pair_and_a_stranded_net():
    rules = isolation_class_rules(_ruleset(_two_domain_spec()))
    out = augment_dsn_text(_MINIMAL_DSN, isolation_rules=rules)
    assert verify_isolation_dsn(out, rules)["verified"] is True

    dropped = out.replace("(class_class", "(xx_class_class")
    with pytest.raises(IsolationDsnError, match="no class_class rule"):
        verify_isolation_dsn(dropped, rules)

    # A net that never left kicad_default is in two classes ⇒ the router keeps
    # the default clearance and the injected rule is inert.
    stranded = out.replace("(class kicad_default \"\"",
                           "(class kicad_default \"\" MAINS_L")
    with pytest.raises(IsolationDsnError, match="belongs to exactly one"):
        verify_isolation_dsn(stranded, rules)


def test_no_isolation_rules_leaves_the_dsn_byte_identical():
    """The project's default-off contract. A board with no domains must route
    exactly as it did before this feature existed."""
    assert augment_dsn_text(_MINIMAL_DSN) == _MINIMAL_DSN
    assert augment_dsn_text(_MINIMAL_DSN, isolation_rules=[]) == _MINIMAL_DSN
    assert isolation_class_rules(_ruleset(
        {"parts": [{"ref": "R1", "value": "10k", "footprint": "0603"}],
         "nets": [{"name": "N", "nodes": [["R1", "1"]]}]})) == []


def test_a_net_claimed_by_two_class_families_refuses():
    """A Specctra net belongs to exactly one class, so a net that is both
    isolation-tagged and impedance-controlled cannot carry both rules. Picking
    a winner silently is the SR-544 defect — in either direction."""
    rules = isolation_class_rules(_ruleset(_two_domain_spec()))
    with pytest.raises(ValueError, match="claimed by BOTH"):
        augment_dsn_text(_MINIMAL_DSN, isolation_rules=rules,
                         impedance_widths=[{"net": "MAINS_L",
                                            "width_mm": 0.9}])


# --- 2. the router: intent survives the round trip through disk --------------


def test_a_built_bundle_hands_its_isolation_rules_back_to_the_router(tmp_path):
    """``autoroute`` is given a bare ``.kicad_pcb``. The safety spacing has to
    be recoverable from what the project persisted, or the router silently gets
    nothing — the SR-547 shape. Reads the .kicad_dru + .kicad_pro back off disk."""
    res = build_project(_two_domain_spec(), tmp_path, project_name="iso",
                        strict_footprints=False,
                        sheet_layout="search")            # #366: the spec's net names
    pcb = Path(res["files"]["pcb"])
    assert isolation_rule_names(pcb) == ["iso_clearance_MAINS_SELV",
                                         "iso_creepage_MAINS_SELV"]
    recovered = isolation_rules_from_project(pcb)
    assert len(recovered) == 1
    r = recovered[0]
    assert {r.class_a, r.class_b} == {"ISO_MAINS", "ISO_SELV"}
    assert r.router_clearance_mm == pytest.approx(8.0)
    assert set(r.nets_a) | set(r.nets_b) == {
        "MAINS_L", "MAINS_N", "SELV_OUT", "SELV_GND"}


def test_a_board_without_isolation_recovers_nothing(tmp_path):
    res = build_project(
        {"parts": [{"ref": "R1", "value": "10k", "footprint": "0603"},
                   {"ref": "R2", "value": "10k", "footprint": "0603"}],
         "nets": [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]}]},
        tmp_path, project_name="plain", strict_footprints=False)
    assert isolation_rules_from_project(Path(res["files"]["pcb"])) == []


def test_augment_dsn_file_verifies_what_it_wrote(tmp_path):
    """The verification reads the BYTES ON DISK. Trusting the in-memory value
    would only test the code path that produced it — which is exactly what SR-544
    did before it shipped a 116 Ohm antenna feed."""
    from kicad_mcp.autorouter.dsn import augment_dsn_file
    dsn = tmp_path / "toy.dsn"
    dsn.write_text(_MINIMAL_DSN)
    rules = isolation_class_rules(_ruleset(_two_domain_spec()))
    out = augment_dsn_file(dsn, isolation_rules=rules)
    assert out["changed"] is True
    assert out["isolation"]["verified"] is True
    assert out["isolation"]["distinct_clearances_mm"] == [8.0]
    assert "(class_class (classes ISO_MAINS ISO_SELV)" in dsn.read_text()


# --- 3. the placer: two regions, a corridor, a straddling barrier -----------


def test_two_domains_partition_into_two_regions_with_a_corridor():
    """SR-751 acceptance 2. Regions are disjoint, the corridor sits between them,
    and the barrier is pinned across it."""
    spec = _two_domain_spec()
    plan = plan_isolation_regions(parse_spec(spec, strict=False),
                                  _ruleset(spec))
    c = plan.corridor
    assert c is not None and c.domains == ("MAINS", "SELV")
    a = plan.domain_regions["MAINS"]
    b = plan.domain_regions["SELV"]
    assert a[2] <= c.lo and b[0] >= c.hi          # regions flank the corridor
    assert c.hi - c.lo == pytest.approx(c.width_mm)
    assert plan.barrier_refs == ["U1"]
    # Each ordinary part is confined to its own domain's region.
    assert plan.regions["R1"] == a and plan.regions["R2"] == b
    # The barrier's region is centred on the corridor: it can only straddle.
    bx0, _, bx1, _ = plan.regions["U1"]
    assert (bx0 + bx1) / 2 == pytest.approx(c.centre)


@pytest.mark.parametrize("insulation,expected_corridor_mm", [
    ("1xMOOP", 2.5), ("2xMOOP", 5.0), ("1xMOPP", 4.0), ("2xMOPP", 8.0),
])
def test_the_corridor_width_tracks_the_derived_creepage_not_a_constant(
        insulation, expected_corridor_mm):
    """The test that distinguishes this from a hardcode: change the declared
    insulation level and the corridor moves with the 60601-1 row."""
    spec = _two_domain_spec(insulation=insulation)
    plan = plan_isolation_regions(parse_spec(spec, strict=False),
                                  _ruleset(spec))
    assert plan.corridor.width_mm == pytest.approx(expected_corridor_mm)
    assert plan.corridor.creepage_mm == pytest.approx(expected_corridor_mm)
    # …and the provenance rides along, because these are app-note numbers.
    assert "NOT hand-read" in plan.corridor.provenance


def test_the_corridor_is_free_of_copper_after_a_real_placement():
    """The corridor is only real if the placer honours it. Runs the actual
    ``place_board`` cascade under the plan's region constraints and checks no
    non-barrier courtyard lands in the corridor."""
    from kicad_mcp.authoring.pcb.board_placer import place_board

    spec = _two_domain_spec()
    circuit = parse_spec(spec, strict=False)
    plan = plan_isolation_regions(circuit, _ruleset(spec))
    placement = place_board(circuit, constraints=plan.to_constraints())
    verdict = check_corridor_clear(plan, circuit, placement)
    assert verdict["ok"], verdict["intruders"]
    assert verdict["checked"] >= 2
    # The barrier really is in the corridor — a corridor nothing crosses is
    # just a gap, and the opto is what makes it a barrier.
    ux, _ = placement.positions["U1"]
    assert plan.corridor.lo - 5 <= ux <= plan.corridor.hi + 5


def test_a_single_domain_spec_refuses_by_name():
    """One net-owning domain is nothing to partition. (Three or more used to
    refuse here as SR-751 DEFERRED; since SR-2596 they plan as a region tree —
    see ``test_isolation_partition_2596``.)"""
    spec = _two_domain_spec()
    # SELV keeps its nets (tagged directly) but loses its only part: the
    # domain exists, and owns nothing to place.
    spec["parts"] = [p for p in spec["parts"] if p["ref"] != "R2"]
    for n in spec["nets"]:
        n["nodes"] = [nd for nd in n["nodes"] if nd[0] != "R2"]
        if n["name"].startswith("SELV"):
            n["isolation_domain"] = "SELV"
    with pytest.raises(IsolationFloorplanError, match="at least two"):
        plan_isolation_regions(parse_spec(spec, strict=False), _ruleset(spec))


def test_three_domains_are_no_longer_refused_for_being_three():
    """The SR-751 fixture's barriers are SOIC-8 optos with both declared sides on
    ONE pad row (0.67 mm apart), so it still refuses — but now for the honest
    reason, per pair: each barrier cannot span its own pair's creepage."""
    spec = _three_domain_spec()
    spec["board"] = {"size_mm": [80.0, 40.0], "layers": 2}
    with pytest.raises(IsolationFloorplanError) as exc:
        plan_isolation_regions(parse_spec(spec, strict=False), _ruleset(spec))
    assert "exactly two" not in str(exc.value)
    assert exc.value.detail["corridor_mm"] == {"U1": 2.5, "U2": 8.0}


def test_no_outline_refuses_rather_than_inventing_one():
    """An inferred outline grows to fit anything, which would make the
    infeasible case undetectable — and detecting it is the point."""
    spec = _two_domain_spec(board_size_mm=None)
    with pytest.raises(IsolationFloorplanError, match="explicit board outline"):
        plan_isolation_regions(parse_spec(spec, strict=False), _ruleset(spec))


def test_functional_insulation_imposes_no_corridor():
    spec = _two_domain_spec(insulation="functional")
    plan = plan_isolation_regions(parse_spec(spec, strict=False),
                                  _ruleset(spec))
    assert plan.corridor is None
    assert any("no corridor is required" in w for w in plan.warnings)
    assert check_corridor_clear(plan, parse_spec(spec, strict=False))["ok"]


# --- 4. the refusal: a board that cannot meet spacing, with the proposal -----


def test_a_board_too_small_fails_loudly_with_a_slot_proposal():
    """SR-751 acceptance 3. Not a warning, not a shrunk corridor — a refusal
    carrying the remedy. A floorplan that quietly narrows the corridor to
    whatever fits is the SR-544 defect wearing a geometry costume."""
    spec = _two_domain_spec(board_size_mm=(9.0, 20.0))   # 8 mm corridor alone
    with pytest.raises(IsolationFloorplanError) as exc:
        plan_isolation_regions(parse_spec(spec, strict=False), _ruleset(spec))

    err = exc.value
    assert "does not fit" in str(err) and "short by" in str(err)
    assert err.detail["corridor_mm"] == 8.0
    assert err.detail["shortfall_mm"] > 0
    assert len(err.proposals) == 1
    p = err.proposals[0]
    assert p.width_mm >= MIN_SLOT_WIDTH_MM
    assert p.required_creepage_mm == 8.0
    assert p.shortfall_mm > 0
    # We do NOT claim what the slot buys — KiCad computes surface paths, we
    # don't. The number stays None until a DRC run fills it in.
    assert p.credited_creepage_mm is None
    assert "NOT hand-read" in p.provenance
    # The refusal is machine-readable, so an agent can act on it.
    assert err.as_dict()["proposals"][0]["rect_mm"]


def test_a_barrier_narrower_than_its_creepage_refuses_with_a_slot_under_it():
    """A package narrower than the required creepage has no placement that puts
    its two pad sides far enough apart. That is a part-selection verdict, and a
    slot under the package is the textbook remedy — so it is what gets
    proposed. The measurement is the gap between the DECLARED pad sides, which
    is what KiCad's creepage engine will measure on the emitted board."""
    spec = _two_domain_spec()
    # Drop the certified figure so the measured pad-side gap governs, and put
    # the barrier in a package whose sides are nowhere near 8 mm apart.
    spec["parts"][2]["isolation_rating"].pop("creepage_mm")
    spec["parts"][2]["footprint"] = "SOIC-8"     # ~5 mm side-to-side, needs 8
    with pytest.raises(IsolationFloorplanError) as exc:
        plan_isolation_regions(parse_spec(spec, strict=False), _ruleset(spec))
    err = exc.value
    assert "cannot span the 8 mm creepage" in str(err)
    assert err.proposals[0].name == "iso_creepage_slot_U1"
    assert err.proposals[0].required_creepage_mm == 8.0


def test_emit_creepage_slots_never_touches_the_input_board(tmp_path):
    """A slot changes the mechanical outline, the panelisation and the assembly
    cost. Nothing on the plan/route path calls this; applying a proposal is a
    deliberate act and the original board survives it."""
    res = build_project(_two_domain_spec(), tmp_path, project_name="iso",
                        strict_footprints=False)
    pcb = Path(res["files"]["pcb"])
    before = pcb.read_text()
    spec = _two_domain_spec(board_size_mm=(9.0, 20.0))
    try:
        plan_isolation_regions(parse_spec(spec, strict=False), _ruleset(spec))
    except IsolationFloorplanError as exc:
        proposals = exc.proposals
    out = emit_creepage_slots(pcb, proposals, tmp_path / "slotted.kicad_pcb")
    assert pcb.read_text() == before
    slotted = Path(out["pcb_out"]).read_text()
    assert slotted.count('(layer "Edge.Cuts")') > before.count(
        '(layer "Edge.Cuts")')
    assert "creepage credit is NOT computed here" in out["note"]
    # The sidecars ride along so a DRC on the slotted board reads real rules.
    assert Path(out["pcb_out"]).with_suffix(".kicad_dru").exists()


# --- 5. the oracle: real kicad-cli, behind the SR-769 capability probe ---------


@pytest.fixture(scope="module")
def creepage_capable(cli: KiCadCli, tmp_path_factory) -> bool:
    """SR-769: never assume the CLI enforces the constraint you write rules for.
    SR-750 measured a kicad-cli that silently did not enforce a keepout flag and
    turned a whole file green while proving nothing."""
    return probe_creepage_enforced(
        cli=cli, workdir=tmp_path_factory.mktemp("creepage_probe"))


def test_the_capability_is_probed_not_assumed(creepage_capable, cli):
    assert creepage_capable in (True, False)
    if not creepage_capable:
        pytest.skip(f"kicad-cli at {cli.binary} does not enforce creepage")


def test_the_routed_gate_catches_a_board_that_violates_its_own_rules(
        cli: KiCadCli, tmp_path, creepage_capable):
    """The check SR-544 never got. ``build_project``'s default cascade puts the
    opto's own pads 0.67 mm apart, which is wildly non-compliant for 2xMOPP —
    so the gate on that board must come back NOT ok, by rule name."""
    res = build_project(_two_domain_spec(board_size_mm=None), tmp_path,
                        project_name="iso", strict_footprints=False)
    gate = check_routed_isolation(Path(res["files"]["pcb"]), cli=cli,
                                  report_path=tmp_path / "gate.json")
    assert gate["checked"] is True
    assert gate["ok"] is False
    assert gate["counts"]["violations"] > 0
    assert any(h["rule"] == "iso_clearance_MAINS_SELV"
               for h in gate["violations"])
    if creepage_capable:
        assert any(h["rule"] == "iso_creepage_MAINS_SELV"
                   for h in gate["violations"])


def test_a_certified_barriers_own_terminals_are_exempt_but_reported(
        cli: KiCadCli, tmp_path, creepage_capable):
    """The one exemption, and the reason it has to exist.

    A netclass-conditioned rule necessarily also fires between a barrier
    component's OWN two terminals — an SOIC-8 opto puts its pad rows 1.94 mm
    apart, so a 2.5 mm rule flags the package itself. That distance is governed
    by the component's certification, not by board copper. Measured on a real
    Freerouting run (SR-751): all six of this board's isolation violations are
    U1-internal, and with the certified figure declared the gate passes with
    them recorded rather than dropped."""
    # 1xMOOP (2.5 mm) on a floorplanned board: with the regions honoured, the
    # ONLY isolation violations left are U1's own two terminals. That is the
    # whole point — the floorplan removes the board-copper failures and leaves
    # exactly the class the exemption is for.
    spec = _two_domain_spec(insulation="1xMOOP")
    pcb = _placed_board(spec, tmp_path, "iso")
    certified = certified_barriers_from_spec(parse_spec(spec, strict=False))
    assert certified == {"U1": 8.0}

    strict = check_routed_isolation(pcb, cli=cli, report_path=tmp_path / "s.json")
    assert strict["ok"] is False and strict["counts"]["violations"] > 0
    assert {r for h in strict["violations"] for r in _refs(h)} == {"U1"}

    lenient = check_routed_isolation(pcb, cli=cli,
                                     report_path=tmp_path / "l.json",
                                     certified_barriers=certified)
    assert lenient["ok"] is True
    assert lenient["counts"]["violations"] == 0
    assert lenient["counts"]["barrier_internal"] == strict["counts"]["violations"]
    # Recorded, not dropped — with the reason and the certified figure on it.
    for h in lenient["barrier_internal"]:
        assert h["exempt_ref"] == "U1"
        assert h["certified_creepage_mm"] == 8.0
        assert "component-certification" in h["exempt_reason"]


def test_the_exemption_is_not_a_loophole(cli: KiCadCli, tmp_path):
    """Three guards: only refs the caller passed, only when the certified
    figure covers the rule, only when EVERY item belongs to that one part."""
    pcb = _placed_board(_two_domain_spec(insulation="1xMOOP"), tmp_path, "iso")
    # (a) an under-covering certificate does not exempt: the rule asks 2.5 mm.
    weak = check_routed_isolation(pcb, cli=cli, report_path=tmp_path / "w.json",
                                  certified_barriers={"U1": 1.0})
    assert weak["ok"] is False
    # (b) a ref the caller did not list is never exempted.
    other = check_routed_isolation(pcb, cli=cli, report_path=tmp_path / "o.json",
                                   certified_barriers={"R1": 99.0})
    assert other["ok"] is False


def test_the_gate_asserts_nothing_on_a_board_with_no_isolation_rules(
        cli: KiCadCli, tmp_path):
    res = build_project(
        {"parts": [{"ref": "R1", "value": "10k", "footprint": "0603"},
                   {"ref": "R2", "value": "10k", "footprint": "0603"}],
         "nets": [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]}]},
        tmp_path, project_name="plain", strict_footprints=False)
    gate = check_routed_isolation(Path(res["files"]["pcb"]), cli=cli)
    assert gate == {"ok": True, "checked": False, "violations": [],
                    "rule_names": [], "counts": {"violations": 0},
                    "reason": "board has no iso_* rules in its .kicad_dru"}


def test_an_emitted_slot_is_credited_by_kicads_own_creepage_engine(
        cli: KiCadCli, tmp_path, creepage_capable):
    """propose → emit → ASK KICAD. We never compute a surface path; the whole
    SR-750 design rests on KiCad doing it. This closes the loop on real 10.0.0:
    a 2 mm gap that fails an 8 mm creepage rule passes once the proposed slot
    is cut, while the through-air clearance — which a slot does nothing for —
    correctly still fails."""
    if not creepage_capable:
        pytest.xfail("kicad-cli does not enforce creepage on this box (SR-769)")

    from kicad_mcp.authoring.isolation_layout import CreepageSlotProposal
    pcb = tmp_path / "gap.kicad_pcb"
    pcb.write_text(
        '(kicad_pcb\n\t(version 20241229)\n\t(generator "kicad_mcp")\n'
        "\t(general (thickness 1.6))\n\t(paper \"A4\")\n"
        '\t(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))\n'
        '\t(net 0 "")\n\t(net 1 "MAINS_L")\n\t(net 2 "SELV_OUT")\n'
        '\t(gr_rect (start 88 38) (end 132 72) (stroke (width 0.1) '
        '(type solid)) (layer "Edge.Cuts"))\n'
        '\t(segment (start 95 50) (end 125 50) (width 0.5) (layer "F.Cu") (net 1))\n'
        '\t(segment (start 95 52) (end 125 52) (width 0.5) (layer "F.Cu") (net 2))\n)\n')
    ruleset = _ruleset(_two_domain_spec(board_size_mm=None))
    from kicad_mcp.authoring.isolation_rules import (
        isolation_netclass_patch,
        render_isolation_dru,
    )
    pcb.with_suffix(".kicad_dru").write_text(render_isolation_dru(ruleset))
    default = {"name": "Default", "clearance": 0.2, "track_width": 0.25,
               "via_diameter": 0.6, "via_drill": 0.3}
    ns, _ = isolation_netclass_patch(
        {"meta": {"version": 4}, "classes": [default],
         "netclass_patterns": [], "netclass_assignments": None,
         "net_colors": None}, ruleset)
    pcb.with_suffix(".kicad_pro").write_text(json.dumps({
        "meta": {"filename": "gap.kicad_pro", "version": 3},
        "board": {"design_settings": {}}, "boards": [],
        "libraries": {"pinned_footprint_libs": [], "pinned_symbol_libs": []},
        "net_settings": ns,
        "sheets": [["00000000-0000-0000-0000-000000000001", "Root"]],
        "schematic": {"legacy_lib_dir": "", "legacy_lib_list": []},
        "text_variables": {}}, indent=2) + "\n")

    before = check_routed_isolation(pcb, cli=cli,
                                    report_path=tmp_path / "b.json")
    assert not before["ok"]
    assert {h["type"] for h in before["violations"]} >= {"clearance", "creepage"}

    slot = CreepageSlotProposal(
        name="iso_creepage_slot", rect_mm=(91.0, 50.8, 129.5, 51.2),
        width_mm=0.4, reason="test", required_creepage_mm=8.0,
        achievable_creepage_mm=1.5)
    out = emit_creepage_slots(pcb, [slot], tmp_path / "slotted.kicad_pcb")
    after = check_routed_isolation(Path(out["pcb_out"]), cli=cli,
                                   report_path=tmp_path / "a.json")
    types = {h["type"] for h in after["violations"]}
    assert "creepage" not in types, "the slot was not credited"
    assert "clearance" in types, "a slot must not affect the through-air path"

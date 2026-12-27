"""SR-750 (Layer 3 of SR-747) — spacing tables → netclass-conditioned .kicad_dru,
plus the SR-749 gate placement that puts the Layer-2 checker on the build path.

Three concerns, kept apart:

* **the table engine** — golden rows, the interpolation policies, and the
  refusals that keep an unsourced input from becoming an invented distance;
* **the emit** — domains realized as net classes, rules realized as
  ``.kicad_dru`` blocks, and the SR-544-class guard that proves both reached the
  bundle;
* **the oracle** — a toy board measured by real ``kicad-cli pcb drc``. That one
  runs behind an explicit capability probe: SR-769 burned this repo by trusting a
  CLI that silently did not enforce the constraint being tested, so the probe
  is asserted first and the enforcement tests ``xfail`` on a blind CLI rather
  than reporting a green that means nothing.
"""
from __future__ import annotations

import json
from itertools import pairwise
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project, parse_spec
from kicad_mcp.authoring.isolation_rules import (
    IEC_60601_1,
    SpacingRow,
    SpacingStandard,
    SpacingTable,
    SpacingTableError,
    derive_isolation_rules,
    domain_netclass,
    isolation_dru_rules,
    isolation_netclass_patch,
    render_isolation_dru,
    required_spacing,
    verify_isolation_emitted,
)
from kicad_mcp.cli import KiCadCli


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


# --- fixtures ---------------------------------------------------------------


def _opto_spec(insulation="2xMOPP", working_voltage_v=250, bridge=False,
               barrier_voltage_v=None, **pair_extra):
    """MAINS side and SELV side joined only by an optocoupler.

    ``bridge=True`` swaps the opto's LED-side return onto the SELV return net —
    a plain galvanic bridge, the SR-749 fatal error.
    """
    parts = [
        {"ref": "R1", "value": "10k", "footprint": "0603",
         "isolation_domain": "MAINS"},
        {"ref": "R2", "value": "10k", "footprint": "0603",
         "isolation_domain": "SELV"},
        {"ref": "U1", "value": "TLP785", "footprint": "SOIC-8",
         "isolation_rating": {
             "type": "optocoupler", "insulation": "2xMOPP",
             "working_voltage_v": barrier_voltage_v or working_voltage_v,
             "sides": [["1", "2"], ["3", "4"]]}},
    ]
    nets = [
        {"name": "MAINS_L", "nodes": [["R1", "1"], ["U1", "1"]]},
        {"name": "MAINS_N", "nodes": [["R1", "2"], ["U1", "2"]]},
        {"name": "SELV_OUT", "nodes": [["U1", "3"], ["R2", "1"]]},
        {"name": "SELV_GND", "nodes": [["U1", "4"], ["R2", "2"]]},
    ]
    if bridge:
        # R3 straddles the barrier with no isolation_rating of its own.
        parts.append({"ref": "R3", "value": "0R", "footprint": "0603"})
        nets.append({"name": "LEAK",
                     "nodes": [["R3", "1"]]})
        nets[0]["nodes"].append(["R3", "1"])
        nets[3]["nodes"].append(["R3", "2"])
        nets.pop()
    pair = {"domain_a": "MAINS", "domain_b": "SELV",
            "working_voltage_v": working_voltage_v,
            "working_voltage_basis": "rms",
            "insulation": insulation}
    pair.update(pair_extra)
    return {"parts": parts, "nets": nets, "isolation": {"pairs": [pair]}}


def _plain_spec():
    """No isolation intent at all — the byte-identity canary's subject."""
    return {"parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603"},
        {"ref": "R2", "value": "10k", "footprint": "0603"}],
        "nets": [{"name": "VIN", "nodes": [["R1", "1"]]},
                 {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"]]},
                 {"name": "GND", "nodes": [["R2", "2"]]}]}


# --- 1. golden table rows ---------------------------------------------------


# (insulation, working voltage, expected creepage mm, expected clearance mm)
#
# PROVENANCE — read this before changing a number.
#
# These are the mains-band (working voltage <= 250 V r.m.s., pollution degree 2,
# material group IIIb, uncredited coating) rows of the IEC 60601-1 3rd ed.
# §8.9 spacing tables: the MOPP rows from Table 12 ("minimum creepage distances
# and air clearances providing means of patient protection"), the MOOP rows
# from the IEC 60950-1 spacing that 60601-1 §8.9 adopts for operator
# protection.
#
# ⚠ HONESTY NOTE: the IEC documents are paywalled and these values were NOT
# hand-read from them. Each row is reproduced identically by two independent
# vendor application notes:
#   * Mean Well, "The Difference between MOPP and MOOP in IEC 60601-1 3rd" —
#     gives creepage/clearance PAIRS: 1xMOOP 2.5/2.0, 2xMOOP 5.0/4.0,
#     1xMOPP 4.0/2.5, 2xMOPP 8.0/5.0 mm.
#   * Advanced Energy, "Methods of Protection, MOOPs and MOPS" (E01.R00) —
#     independently corroborates the CREEPAGE column at 240 VAC working
#     voltage (2.5 / 5.0 / 4.0 / 8.0 mm) but states no clearance column.
# So: creepage is doubly corroborated, clearance singly. Anyone with the IEC
# document should re-read Table 12 and either tighten the ``source`` strings in
# ``isolation_rules.py`` or correct the numbers here. This test exists to make
# a silent drift impossible, not to certify the values.
_GOLDEN_60601_ROWS = [
    ("1xMOOP", 250.0, 2.5, 2.0),
    ("2xMOOP", 250.0, 5.0, 4.0),
    ("1xMOPP", 250.0, 4.0, 2.5),
    ("2xMOPP", 250.0, 8.0, 5.0),
]


@pytest.mark.parametrize("insulation,voltage,creepage,clearance",
                         _GOLDEN_60601_ROWS)
def test_golden_60601_mains_band_rows(insulation, voltage, creepage, clearance):
    """The four canonical mains-band rows. See _GOLDEN_60601_ROWS for the
    exact table/edition each number is attributed to and for the honesty note
    on what was and was not hand-read from the standard."""
    req = required_spacing(insulation=insulation, working_voltage_v=voltage,
                           working_voltage_basis="rms")
    assert req is not None
    assert req.creepage_mm == creepage
    assert req.clearance_mm == clearance
    assert req.standard == "iec60601-1"
    # A number with no attribution is a number we are not allowed to enforce.
    assert "IEC 60601-1" in req.row_source
    assert "NOT hand-read" in req.row_source
    # The mains band covers everything below it too — the band's upper bound is
    # inclusive and lower working voltages read the same row.
    lower = required_spacing(insulation=insulation, working_voltage_v=12.0,
                             working_voltage_basis="rms")
    assert (lower.creepage_mm, lower.clearance_mm) == (creepage, clearance)


def test_2xMOPP_is_the_famous_8mm_and_functional_asks_for_nothing():
    """The pair everyone quotes (2xMOPP mains = 8 mm creepage / 5 mm air) and
    the zero element: ``functional`` claims no safety credit, so no
    requirement is produced and no rule gets written."""
    assert required_spacing(
        insulation="2xMOPP", working_voltage_v=250).creepage_mm == 8.0
    assert required_spacing(
        insulation="functional", working_voltage_v=250) is None


def test_mopp_is_not_a_scalar_upgrade_of_moop():
    """2xMOOP creepage (5 mm) EXCEEDS 1xMOPP (4 mm) while 1xMOPP clearance
    (2.5 mm) exceeds... nothing — the two families are not one ladder. Pinning
    it here because a future 'just rank them' refactor is the obvious wrong
    simplification, and it would silently under-space a patient boundary."""
    moop2 = required_spacing(insulation="2xMOOP", working_voltage_v=250)
    mopp1 = required_spacing(insulation="1xMOPP", working_voltage_v=250)
    assert moop2.creepage_mm > mopp1.creepage_mm
    assert moop2.clearance_mm > mopp1.clearance_mm


# --- 2. refusals: an unsourced input never becomes an invented distance -----


def test_working_voltage_above_the_sourced_band_refuses():
    with pytest.raises(SpacingTableError, match="exceeds the highest sourced"):
        required_spacing(insulation="2xMOPP", working_voltage_v=400)


def test_pollution_degree_3_refuses_against_a_degree_2_table():
    """Degree 3 is MORE demanding than the row we hold. Extrapolating would
    under-space; refusing is the only safe answer."""
    with pytest.raises(SpacingTableError, match="does NOT cover"):
        required_spacing(insulation="2xMOPP", working_voltage_v=250,
                         pollution_degree=3)


def test_altitude_above_the_table_base_refuses_for_want_of_a_correction():
    """IEC 60664-1 Annex F Table F.9's identity is known; its values are not
    sourced here. Above the 2000 m base the derivation refuses rather than
    guessing a clearance multiplier."""
    with pytest.raises(SpacingTableError, match="altitude"):
        required_spacing(insulation="2xMOPP", working_voltage_v=250,
                         altitude_m=3000)
    # at/below the base, no correction is needed and none is claimed
    req = required_spacing(insulation="2xMOPP", working_voltage_v=250,
                           altitude_m=2000)
    assert req.adjustments == ()


def test_an_undeclared_voltage_basis_is_read_conventionally_but_flagged():
    """The sqrt(2) trap. A datasheet's V_IORM is a PEAK volt; the 60601-1 pair
    table is r.m.s.-indexed. Reading one as the other is a 1.41x error that
    picks the wrong row and still looks authoritative. An undeclared basis is
    read against the table's own basis — the conventional reading, and the only
    one that keeps pre-existing specs working — but it never passes silently."""
    req = required_spacing(insulation="2xMOPP", working_voltage_v=250)
    assert req.working_voltage_basis is None
    assert req.table_voltage_basis == "rms"
    assert any("UNDECLARED" in w and "sqrt(2)" in w for w in req.warnings)
    # declared and matching: clean
    clean = required_spacing(insulation="2xMOPP", working_voltage_v=250,
                             working_voltage_basis="rms")
    assert clean.warnings == ()


def test_a_peak_stated_working_voltage_refuses_against_an_rms_table():
    """Not a sqrt(2) scaling of this table — 60664-1 dimensions peak working
    voltage from a DIFFERENT table (Annex F steady-state peak clearances),
    which we do not ship. Refuse rather than convert."""
    with pytest.raises(SpacingTableError, match="stated as 'peak'"):
        required_spacing(insulation="2xMOPP", working_voltage_v=250,
                         working_voltage_basis="peak")


def test_a_barrier_stating_a_different_basis_is_converted_at_layer_2():
    """``BarrierRating.working_voltage_v >= pair.working_voltage_v`` is only
    meaningful when both are measured the same way. SR-753's extractor pulls
    V_IORM (peak) off datasheets, so the cross-basis comparison is a real
    shape, not a hypothetical. 250 V peak does not cover 250 V r.m.s. (#864)."""
    from kicad_mcp.authoring.isolation import check_isolation_topology
    spec = _opto_spec()
    spec["parts"][2]["isolation_rating"]["working_voltage_basis"] = "peak"
    result = check_isolation_topology(parse_spec(spec, strict=False))
    warn = [v for v in result["violations"]
            if v["type"] == "barrier_voltage_basis_mismatch"]
    assert len(warn) == 1
    assert warn[0]["severity"] == "warning"      # the shortfall is its own error
    assert warn[0]["bases"] == {"rating": "peak", "required": "rms"}
    assert result["ok"] is False
    assert any(v["type"] == "barrier_under_rated" and v["short_of"] == ["working_voltage_v"]
               for v in result["violations"])


def test_datasheet_isolation_fields_have_a_home_in_the_schema():
    """SR-753 extracts V_IMP / V_IOTM / V_ISO / DTI off isolator datasheets and
    had nowhere to put them. They are recorded, validated as positive, and
    deliberately NOT consumed by the shipped mains-band clearance rows (which
    already embed the OVC-II mains transient) — a table that needs an impulse
    axis now has a declared input instead of needing a schema change.

    Note what is NOT here: a check that validates the pair's MOOP/MOPP level
    against a part. No datasheet states a MOP count — it is a system-level
    determination from the manufacturer's risk file."""
    spec = _opto_spec()
    spec["parts"][2]["isolation_rating"].update({
        "impulse_voltage_v": 8000, "transient_voltage_v": 6000,
        "withstand_voltage_v": 5000, "dti_mm": 0.4})
    rating = parse_spec(spec, strict=False).parts[2].isolation_rating
    assert rating.impulse_voltage_v == 8000
    assert rating.transient_voltage_v == 6000
    assert rating.withstand_voltage_v == 5000
    assert rating.dti_mm == 0.4
    bad = _opto_spec()
    bad["parts"][2]["isolation_rating"]["dti_mm"] = -1
    with pytest.raises(ValueError, match="dti_mm"):
        parse_spec(bad, strict=False)
    typo = _opto_spec()
    typo["parts"][2]["isolation_rating"]["working_voltage_basis"] = "Vpk"
    with pytest.raises(ValueError, match="WORKING_VOLTAGE_BASIS_ENUM"):
        parse_spec(typo, strict=False)


def test_unknown_standard_refuses_and_names_what_is_registered():
    with pytest.raises(SpacingTableError, match="unknown spacing standard"):
        required_spacing(insulation="2xMOPP", working_voltage_v=250,
                         standard="iec62368-1")


def test_conservative_substitution_is_allowed_but_never_silent():
    """A IIIb row is legal for a IIIa laminate — merely generous. The
    substitution has to SAY so, or an over-specified board looks exact."""
    req = required_spacing(insulation="2xMOPP", working_voltage_v=250,
                           working_voltage_basis="rms",
                           material_group="IIIa", pollution_degree=1)
    assert req.creepage_mm == 8.0            # unreduced
    assert len(req.warnings) == 2            # one per substituted axis
    assert any("material_group" in w and "CONSERVATIVE" in w
               for w in req.warnings)
    assert any("pollution_degree" in w for w in req.warnings)


# --- 3. the engine is data-driven and standard-pluggable --------------------


def _toy_standard(key, interpolation):
    """A synthetic two-row standard. Deliberately NOT a real standard's
    numbers — it exists to exercise the interpolation policies without
    inventing values anybody might mistake for 60601-1."""
    src = f"synthetic test table ({interpolation})"
    table = SpacingTable(
        insulation="1xMOPP",
        rows=(SpacingRow(100.0, 2.0, 1.0, src),
              SpacingRow(200.0, 4.0, 2.0, src)),
        row_conditions={"pollution_degree": 2, "material_group": "IIIb"},
        interpolation=interpolation)
    return SpacingStandard(key=key, title="toy", edition="v0",
                           tables={"1xMOPP": table})


def test_next_higher_row_is_the_conservative_default():
    from kicad_mcp.authoring.isolation_rules import register_standard
    std = _toy_standard("toy-step", "next_higher_row")
    register_standard(std, replace_existing=True)
    req = required_spacing(insulation="1xMOPP", working_voltage_v=150,
                           standard="toy-step")
    # 150 V falls between the rows; the next HIGHER row governs, unrounded.
    assert (req.creepage_mm, req.clearance_mm) == (4.0, 2.0)
    assert "next-higher-row" in req.row_source


def test_linear_interpolation_rounds_up_to_the_next_tenth():
    """A table whose own note permits interpolation gets it — with the
    rounding forced UP, so the rounding itself can never land the board on the
    non-compliant side."""
    from kicad_mcp.authoring.isolation_rules import register_standard
    register_standard(_toy_standard("toy-lin", "linear_round_up"),
                      replace_existing=True)
    req = required_spacing(insulation="1xMOPP", working_voltage_v=150,
                           standard="toy-lin")
    assert (req.creepage_mm, req.clearance_mm) == (3.0, 1.5)
    # 133 V → creepage 2.66 → 2.7 (up), clearance 1.33 → 1.4 (up)
    req2 = required_spacing(insulation="1xMOPP", working_voltage_v=133,
                            standard="toy-lin")
    assert (req2.creepage_mm, req2.clearance_mm) == (2.7, 1.4)
    assert "rounded up" in req2.row_source


def test_registering_over_a_live_standard_needs_an_explicit_decision():
    from kicad_mcp.authoring.isolation_rules import register_standard
    with pytest.raises(ValueError, match="already registered"):
        register_standard(IEC_60601_1)


# --- 4. domains → net classes → .kicad_dru ---------------------------------


def test_derive_maps_domains_to_stable_netclasses_and_both_constraints():
    ruleset = derive_isolation_rules(parse_spec(_opto_spec(), strict=False))
    assert ruleset.netclasses == {"MAINS": "ISO_MAINS", "SELV": "ISO_SELV"}
    assert ruleset.net_netclass == {
        "MAINS_L": "ISO_MAINS", "MAINS_N": "ISO_MAINS",
        "SELV_OUT": "ISO_SELV", "SELV_GND": "ISO_SELV"}
    assert len(ruleset.rules) == 1
    rule = ruleset.rules[0]
    assert (rule.creepage_mm, rule.clearance_mm) == (8.0, 5.0)
    # BOTH constraints, always. They measure different paths and a board can
    # satisfy one while failing the other (a slot buys creepage, not clearance).
    dru = render_isolation_dru(ruleset)
    assert "(constraint creepage (min 8mm))" in dru
    assert "(constraint clearance (min 5mm))" in dru
    assert dru.startswith("(version 1)\n")


def test_dru_condition_is_symmetric_in_A_and_B():
    """DRC hands the two items to a rule in board order. A one-sided condition
    silently misses whenever the serialization happens to be the other way —
    measured against kicad-cli 10.0.0 with the segment order swapped."""
    ruleset = derive_isolation_rules(parse_spec(_opto_spec(), strict=False))
    for block in isolation_dru_rules(ruleset):
        assert ("(A.NetClass == 'ISO_MAINS' && B.NetClass == 'ISO_SELV') || "
                "(A.NetClass == 'ISO_SELV' && B.NetClass == 'ISO_MAINS')"
                ) in block


def test_functional_pair_writes_no_rule_but_says_why():
    ruleset = derive_isolation_rules(
        parse_spec(_opto_spec(insulation="functional"), strict=False))
    assert ruleset.rules == []
    assert ruleset.skipped[0]["reason"] == "functional_insulation"
    # the net classes still exist — domain membership is real even when no
    # safety credit is claimed
    assert ruleset.netclasses == {"MAINS": "ISO_MAINS", "SELV": "ISO_SELV"}


def test_domain_netclass_names_are_deterministic_and_prefixed():
    assert domain_netclass("MAINS") == "ISO_MAINS"
    assert domain_netclass("patient applied") == "ISO_PATIENT_APPLIED"
    with pytest.raises(ValueError):
        domain_netclass("!!")


def test_netclass_patch_supersedes_and_reports_never_silently():
    """An isolation class replaces whatever class a net was on, so the
    ``.kicad_dru`` condition binds unambiguously. The net loses its
    topology-derived width in the process — that has to be visible."""
    ruleset = derive_isolation_rules(parse_spec(_opto_spec(), strict=False))
    existing = {"meta": {"version": 4},
                "classes": [{"name": "Default", "track_width": 0.25},
                            {"name": "Power", "track_width": 0.6}],
                "netclass_patterns": [{"pattern": "MAINS_L",
                                       "netclass": "Power"}]}
    patched, superseded = isolation_netclass_patch(existing, ruleset)
    names = [c["name"] for c in patched["classes"]]
    assert "ISO_MAINS" in names and "ISO_SELV" in names
    # geometry comes from Default, NOT from the derived distance: the pair
    # spacing is a rule BETWEEN classes; on the class it would also apply
    # mains-to-mains, which no standard asks for.
    iso = next(c for c in patched["classes"] if c["name"] == "ISO_MAINS")
    assert iso["track_width"] == 0.25
    assert "clearance" not in iso
    assert superseded == ["MAINS_L (was Power)"]
    assigned = {p["pattern"]: p["netclass"] for p in patched["netclass_patterns"]}
    assert assigned["MAINS_L"] == "ISO_MAINS"


# --- 5. the SR-544-class criterion: derived intent MUST reach the bundle ------


def test_build_project_ships_the_dru_rules_and_the_netclasses(tmp_path: Path):
    """SR-750's acceptance criterion. Deriving without emitting, or emitting the
    rules without the classes they condition on, is a structured failure."""
    res = build_project(_opto_spec(), tmp_path, project_name="iso",
                        strict_footprints=False,
                        sheet_layout="search")            # #366: the spec's net names
    assert res["isolation_ok"] is True
    assert res["isolation"]["checked"] is True
    assert res["isolation"]["emitted"]["verified"] is True

    dru = Path(res["files"]["dru"]).read_text()
    assert '(rule "iso_clearance_MAINS_SELV"' in dru
    assert '(rule "iso_creepage_MAINS_SELV"' in dru
    assert "(constraint creepage (min 8mm))" in dru

    pro = json.loads(Path(res["files"]["pro"]).read_text())
    classes = {c["name"] for c in pro["net_settings"]["classes"]}
    assert {"ISO_MAINS", "ISO_SELV"} <= classes
    patterns = {p["pattern"]: p["netclass"]
                for p in pro["net_settings"]["netclass_patterns"]}
    assert patterns == {"MAINS_L": "ISO_MAINS", "MAINS_N": "ISO_MAINS",
                        "SELV_OUT": "ISO_SELV", "SELV_GND": "ISO_SELV"}


@pytest.mark.parametrize("sabotage", ["drop_rule", "drop_class", "drop_pattern",
                                      "drop_dru"])
def test_a_refactor_that_drops_the_intent_between_stages_is_caught(
        tmp_path: Path, sabotage):
    """The guard itself, driven directly. Each case is a plausible refactor
    outcome — the rules stop being written, the classes stop being emitted, a
    net loses its assignment — and each must RAISE, naming what went missing.
    Without this the whole feature can rot into a no-op that still reports
    ``ok``: exactly the SR-544 / SR-547 / SR-548 shape."""
    res = build_project(_opto_spec(), tmp_path, project_name="iso",
                        strict_footprints=False)
    ruleset = derive_isolation_rules(parse_spec(_opto_spec(), strict=False))
    dru_path = Path(res["files"]["dru"])
    pro_path = Path(res["files"]["pro"])

    if sabotage == "drop_dru":
        dru_path.unlink()
        expected = "no .kicad_dru was written"
    elif sabotage == "drop_rule":
        dru_path.write_text(
            dru_path.read_text().replace('"iso_creepage_MAINS_SELV"', '"x"'))
        expected = "iso_creepage_MAINS_SELV"
    else:
        pro = json.loads(pro_path.read_text())
        ns = pro["net_settings"]
        if sabotage == "drop_class":
            ns["classes"] = [c for c in ns["classes"]
                             if c["name"] != "ISO_SELV"]
            expected = "ISO_SELV"
        else:
            ns["netclass_patterns"] = [p for p in ns["netclass_patterns"]
                                       if p["pattern"] != "MAINS_N"]
            expected = "MAINS_N"
        pro_path.write_text(json.dumps(pro))

    with pytest.raises(ValueError, match="dropped-clearance failure"):
        verify_isolation_emitted(ruleset, dru_path=dru_path, pro_path=pro_path)
    try:
        verify_isolation_emitted(ruleset, dru_path=dru_path, pro_path=pro_path)
    except ValueError as exc:
        assert expected in str(exc)


def test_unsourced_input_refuses_the_whole_build(tmp_path: Path):
    """A 400 V working voltage has no sourced row. The barrier is rated for it,
    so Layer 2 is happy — and Layer 3 still refuses, because a bundle whose
    safety rules were quietly approximated is worse than one with none."""
    with pytest.raises(SpacingTableError, match="exceeds the highest sourced"):
        build_project(_opto_spec(working_voltage_v=400), tmp_path,
                      project_name="iso", strict_footprints=False)
    assert not list(tmp_path.glob("*.kicad_pcb"))


# --- 6. the SR-749 gate carries the SR-750 derivation ---------------------------
#
# The gate's own behaviour (refuse on a bridge, verdict in the delta) lives in
# tests/test_isolation.py beside the checker it gates on. What belongs HERE is
# the Layer-3 half: that the same gate also ships the derived rule set.


def test_the_gate_ships_the_derived_rule_set_too(tmp_path: Path):
    res = build_project(_opto_spec(), tmp_path, project_name="iso",
                        strict_footprints=False)
    iso = res["isolation"]
    assert iso["ok"] is True
    assert iso["derived"]["counts"]["rules"] == 1
    assert iso["derived"]["rules"][0]["creepage_mm"] == 8.0
    assert iso["derived"]["netclasses"] == {"MAINS": "ISO_MAINS",
                                            "SELV": "ISO_SELV"}


def test_a_functional_only_pair_still_emits_its_netclasses(tmp_path: Path):
    """Domains with no safety credit claimed produce no rule — and therefore
    no ``.kicad_dru``. The net classes must still land: domain membership is
    real regardless, SR-751's router rules condition on it, and the SR-544 guard
    must not fail a build for the absence of a file it had nothing to put in."""
    res = build_project(_opto_spec(insulation="functional"), tmp_path,
                        project_name="iso", strict_footprints=False)
    assert res["files"]["dru"] is None
    assert res["isolation"]["emitted"]["verified"] is True
    pro = json.loads(Path(res["files"]["pro"]).read_text())
    classes = {c["name"] for c in pro["net_settings"]["classes"]}
    assert {"ISO_MAINS", "ISO_SELV"} <= classes


# --- 7. the byte-identity canary -------------------------------------------


def test_a_spec_without_isolation_intent_is_untouched(tmp_path: Path):
    """PR SR-757's invariant, re-verified for Layer 3: no domains ⇒ no checker
    verdict, no net classes, no ``.kicad_dru``, no ``net_settings`` key. The
    emitted bundle must be exactly what it was before this feature existed."""
    res = build_project(_plain_spec(), tmp_path, project_name="plain",
                        strict_footprints=False)
    assert res["isolation"]["checked"] is False
    assert res["isolation"]["derived"] is None
    assert res["files"]["dru"] is None
    assert not list(tmp_path.glob("*.kicad_dru"))
    pro = json.loads(Path(res["files"]["pro"]).read_text())
    assert "net_settings" not in pro


def test_derive_on_a_domain_free_spec_is_empty():
    ruleset = derive_isolation_rules(parse_spec(_plain_spec(), strict=False))
    assert ruleset.rules == [] and ruleset.netclasses == {}
    assert isolation_netclass_patch(None, ruleset) == (None, [])


# --- 8. the oracle: real kicad-cli, behind a capability probe ---------------


def _toy_board(tmp_path: Path, name: str, *, gap_mm: float,
               slot: tuple[float, float] | None = None) -> Path:
    """Two 30 mm tracks on F.Cu, one per domain, ``gap_mm`` apart centre to
    centre. ``slot`` = (x0, x1) cuts a 0.4 mm Edge.Cuts slot between them, the
    creepage-lengthening feature SR-750 says KiCad must credit natively."""
    y0, y1 = 50.0, 50.0 + gap_mm
    slot_geo = ""
    if slot is not None:
        sx0, sx1 = slot
        sy0, sy1 = (y0 + y1) / 2 - 0.2, (y0 + y1) / 2 + 0.2
        pts = [(sx0, sy0), (sx1, sy0), (sx1, sy1), (sx0, sy1), (sx0, sy0)]
        slot_geo = "".join(
            f'\t(gr_line (start {a[0]:g} {a[1]:g}) (end {b[0]:g} {b[1]:g}) '
            f'(stroke (width 0.05) (type solid)) (layer "Edge.Cuts"))\n'
            for a, b in pairwise(pts))
    pcb = tmp_path / f"{name}.kicad_pcb"
    pcb.write_text(
        "(kicad_pcb\n\t(version 20241229)\n\t(generator \"kicad_mcp\")\n"
        "\t(general (thickness 1.6))\n\t(paper \"A4\")\n"
        "\t(layers (0 \"F.Cu\" signal) (2 \"B.Cu\" signal) "
        "(25 \"Edge.Cuts\" user))\n"
        "\t(net 0 \"\")\n\t(net 1 \"MAINS_L\")\n\t(net 2 \"SELV_OUT\")\n"
        "\t(gr_rect (start 88 38) (end 132 72) (stroke (width 0.1) "
        "(type solid)) (layer \"Edge.Cuts\"))\n"
        f"{slot_geo}"
        f"\t(segment (start 95 {y0:g}) (end 125 {y0:g}) (width 0.5) "
        "(layer \"F.Cu\") (net 1))\n"
        f"\t(segment (start 95 {y1:g}) (end 125 {y1:g}) (width 0.5) "
        "(layer \"F.Cu\") (net 2))\n)\n")
    ruleset = derive_isolation_rules(parse_spec(_opto_spec(), strict=False))
    pcb.with_suffix(".kicad_dru").write_text(render_isolation_dru(ruleset))
    ns, _ = isolation_netclass_patch(
        {"meta": {"version": 4},
         "classes": [{"name": "Default", "clearance": 0.2, "track_width": 0.25,
                      "via_diameter": 0.6, "via_drill": 0.3}],
         "netclass_patterns": [], "netclass_assignments": None,
         "net_colors": None}, ruleset)
    pcb.with_suffix(".kicad_pro").write_text(json.dumps({
        "meta": {"filename": f"{name}.kicad_pro", "version": 3},
        "board": {"design_settings": {}}, "boards": [],
        "libraries": {"pinned_footprint_libs": [], "pinned_symbol_libs": []},
        "net_settings": ns,
        "sheets": [["00000000-0000-0000-0000-000000000001", "Root"]],
        "schematic": {"legacy_lib_dir": "", "legacy_lib_list": []},
        "text_variables": {}}, indent=2) + "\n")
    return pcb


def _violation_types(cli: KiCadCli, pcb: Path, tag: str) -> list[str]:
    res = cli.drc(pcb, report_path=pcb.parent / f"{tag}.json",
                  schematic_parity=False)
    return [v["type"] for v in res.report["violations"]]


@pytest.fixture(scope="module")
def creepage_capable(cli: KiCadCli, tmp_path_factory) -> bool:
    """Does THIS kicad-cli actually enforce a ``creepage`` constraint?

    SR-769: ``kicad-cli`` 10.0.0 silently does not enforce keepout
    ``vias not_allowed``, so a generator that trusted it was writing rules into
    a blind oracle and every test passed. Never assume enforcement — measure
    it, then let the tests that depend on it xfail loudly on a CLI that lacks
    it (SR-802's precedent) instead of reporting a meaningless green.
    """
    d = tmp_path_factory.mktemp("creepage_probe")
    pcb = _toy_board(d, "probe", gap_mm=2.0)
    return "creepage" in _violation_types(cli, pcb, "probe")


def test_kicad_cli_creepage_capability_is_probed_not_assumed(creepage_capable,
                                                             cli: KiCadCli):
    """Records the verdict for whoever reads the log. Not an assertion about
    the CLI — an assertion that we LOOKED."""
    assert creepage_capable in (True, False)
    if not creepage_capable:
        pytest.skip(f"kicad-cli at {cli.path} does not enforce creepage; the "
                    f"enforcement tests below xfail")


@pytest.mark.parametrize("gap_mm,expect_clearance,expect_creepage", [
    (2.0, True, True),      # far too close: both fire
    (10.0, False, False),   # 9.5 mm of copper-to-copper: clean on both
])
def test_two_domains_are_gated_by_stock_drc(cli: KiCadCli, tmp_path: Path,
                                            creepage_capable, gap_mm,
                                            expect_clearance, expect_creepage):
    """SR-750's acceptance criterion 1. The 2xMOPP pair requires 8 mm creepage /
    5 mm clearance; two tracks 2 mm apart violate both by name, and widening
    to a compliant spacing clears both. The enforcement is stock ``kicad-cli
    pcb drc`` reading OUR ``.kicad_dru`` — we write the rule, KiCad measures."""
    if not creepage_capable and expect_creepage:
        pytest.xfail("kicad-cli does not enforce creepage on this box (SR-769)")
    pcb = _toy_board(tmp_path, f"gap{gap_mm:g}", gap_mm=gap_mm)
    types = _violation_types(cli, pcb, f"drc{gap_mm:g}")
    assert ("clearance" in types) is expect_clearance
    assert ("creepage" in types) is expect_creepage


def test_a_slot_between_the_domains_is_credited_for_creepage(
        cli: KiCadCli, tmp_path: Path, creepage_capable):
    """The other half of criterion 1, and the reason we do not reimplement
    surface-path geometry: a slot lengthens the creepage path around it and
    KiCad computes that natively. The same 2 mm gap with a full-width slot
    satisfies the 8 mm creepage while the through-air clearance — which a slot
    does nothing for — still, correctly, fails."""
    if not creepage_capable:
        pytest.xfail("kicad-cli does not enforce creepage on this box (SR-769)")
    short = _toy_board(tmp_path, "slot_short", gap_mm=2.0, slot=(92.0, 128.0))
    types = _violation_types(cli, short, "slot_short")
    # a slot narrower than the tracks lengthens the path but not enough
    assert "creepage" in types and "clearance" in types

    full = _toy_board(tmp_path, "slot_full", gap_mm=2.0, slot=(91.0, 129.5))
    types = _violation_types(cli, full, "slot_full")
    assert "creepage" not in types      # credited: the detour satisfies 8 mm
    assert "clearance" in types         # air path is unchanged at 1.5 mm


def test_the_emitted_bundle_is_what_drc_actually_reads(cli: KiCadCli,
                                                       tmp_path: Path,
                                                       creepage_capable):
    """End to end on a real ``build_project`` bundle, not a hand-built board:
    the default cascade places the opto's own pads 0.67 mm apart, which is
    wildly non-compliant for 2xMOPP — and the rules we emitted say so, by
    name. Proof the whole chain (spec → net classes → .kicad_dru → DRC) is
    connected on the shipping path."""
    res = build_project(_opto_spec(), tmp_path, project_name="iso",
                        strict_footprints=False)
    drc = cli.drc(Path(res["files"]["pcb"]), report_path=tmp_path / "d.json",
                  schematic_parity=False)
    named = [v["description"] for v in drc.report["violations"]
             if v["type"] in ("clearance", "creepage")]
    assert any("iso_clearance_MAINS_SELV" in d for d in named)
    if creepage_capable:
        assert any("iso_creepage_MAINS_SELV" in d for d in named)
    else:
        pytest.xfail("kicad-cli does not enforce creepage on this box (SR-769)")

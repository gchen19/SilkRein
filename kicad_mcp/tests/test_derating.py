"""SR-764 — component derating / worst-case margin pass.

``check_pin_voltage_tolerance`` checks *interconnect* levels; nothing checked
whether each **component** runs inside its own ratings with margin. These tests
are the issue's acceptance list, one test per bullet, plus the parsing contract
that keeps a mis-declared rating from silently inverting a finding.

The load-bearing property throughout: **a part the pass cannot assess is
reported as unassessed, never as a pass.** A derating report that came back
clean because the data was missing is worse than no report, so every test that
asserts a clean result also asserts the part was actually assessed.
"""
from __future__ import annotations

import pytest

from kicad_mcp.analysis.derating import PROFILES, check_derating, parse_component_value
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.ratings import parse_part_ratings


def _spec(parts, nets):
    return {"parts": parts, "nets": nets}


def _find(rep, ref, check):
    for f in rep.findings:
        if f.ref == ref and f.check == check:
            return f
    return None


def _unassessed(rep, ref, check):
    return [f for f in rep.unassessed if f.ref == ref and f.check == check]


# --- the ratings declaration contract ---------------------------------------

def test_ratings_parse_rejects_a_nonsense_magnitude():
    """A rating that silently reads 0 or negative would make the checker report
    margin it never verified."""
    with pytest.raises(ValueError, match="must be > 0"):
        parse_part_ratings({"power_w": 0}, ref="R1", part_index=0)


def test_ratings_parse_rejects_a_non_dict_with_TypeError():
    """A wrong TYPE is a TypeError, matching the sibling ``parse_barrier_rating``
    — a caller distinguishing "you passed the wrong shape" from "your number is
    wrong" should not have to read the message to tell them apart."""
    with pytest.raises(TypeError, match="must be a dict"):
        parse_part_ratings("6.3V", ref="C1", part_index=0)


def test_ratings_parse_rejects_an_unknown_key():
    """A misspelt key must fail loudly — silently dropped, the part would be
    assessed against a rating the author believes they declared."""
    with pytest.raises(ValueError, match="unknown key"):
        parse_part_ratings({"volts": 6.3}, ref="C1", part_index=0)


def test_ratings_parse_rejects_an_unrecognised_dielectric():
    """The dielectric selects the physics (class II derates, class I does not),
    so a typo must not fall through to "not class II" ⇒ silently stable."""
    with pytest.raises(ValueError, match="not a recognised ceramic"):
        parse_part_ratings({"dielectric": "X5"}, ref="C1", part_index=0)


@pytest.mark.parametrize("text,expect", [
    ("10uF", 10e-6), ("4k7", 4700.0), ("1R5", 1.5), ("100k", 100e3),
    ("0.1", 0.1), ("2u2", 2.2e-6),
])
def test_value_parsing_covers_the_shorthand_the_corpus_uses(text, expect):
    assert parse_component_value(text) == pytest.approx(expect)


def test_a_part_number_is_not_a_magnitude():
    """An IC value must come back None so the caller reports unassessed rather
    than inventing a resistance."""
    assert parse_component_value("LMR33630") is None


# --- acceptance: the 6.3 V cap on a 5 V rail --------------------------------

_CAP_SPEC = _spec(
    [{"ref": "C1", "value": "10uF", "footprint": "0603",
      "ratings": {"voltage_v": 6.3, "dielectric": "X5R"}}],
    [{"name": "+5V", "nodes": [["C1", "1"]]},
     {"name": "GND", "nodes": [["C1", "2"]]}])


def test_derating_profile_is_what_turns_a_comfortable_pass_into_a_thin_one():
    """The issue's acceptance case, corrected to the arithmetic. 5 V on a 6.3 V
    part is 79.4 %, so an 80 % profile does NOT fail it — it passes with 0.8 %
    of its derated headroom left, and that razor-thin margin is the finding a
    review acts on. The profile is what moves the number:

    ======================  ==========  ==========  ========
    profile                 limit (V)   margin      severity
    ======================  ==========  ==========  ========
    none                    6.30        0.206       ok
    commercial-80           5.04        0.008       ok
    automotive-60           3.78        -0.323      warning
    ======================  ==========  ==========  ========

    Both passing arms must be ASSESSED — a pass here is a measurement, not an
    absence of data."""
    circuit = parse_spec(_CAP_SPEC, strict=True)

    plain = _find(check_derating(circuit, profile="none"), "C1", "voltage")
    assert plain is not None and plain.severity == "ok"
    assert plain.derated_limit == pytest.approx(6.3)
    assert plain.margin == pytest.approx(0.2063, abs=1e-3)

    com = _find(check_derating(circuit, profile="commercial-80"), "C1", "voltage")
    assert com is not None and com.severity == "ok"
    assert com.derated_limit == pytest.approx(5.04)
    assert 0 < com.margin < 0.01                     # essentially no headroom

    auto = _find(check_derating(circuit, profile="automotive-60"),
                 "C1", "voltage")
    assert auto is not None and auto.severity == "warning"
    assert auto.derated_limit == pytest.approx(3.78)
    assert auto.margin < 0
    assert "derated limit" in auto.detail


def test_over_the_RATED_voltage_is_an_error_not_a_warning():
    """Past the derated limit is a margin problem; past the rating itself is a
    part that will fail. The two must not read the same."""
    spec = _spec(
        [{"ref": "C1", "value": "10uF", "footprint": "0603",
          "ratings": {"voltage_v": 6.3, "dielectric": "X5R"}}],
        [{"name": "+12V", "nodes": [["C1", "1"]]},
         {"name": "GND", "nodes": [["C1", "2"]]}])
    f = _find(check_derating(parse_spec(spec, strict=True)), "C1", "voltage")
    assert f.severity == "error" and "over RATED" in f.detail


def test_applied_voltage_is_the_span_across_the_part_not_the_higher_rail():
    """A cap from +12 V to +5 V sees 7 V. Charging it the full 12 V would report
    a margin failure the part does not have."""
    spec = _spec(
        [{"ref": "C1", "value": "1uF", "footprint": "0603",
          "ratings": {"voltage_v": 16.0, "dielectric": "C0G"}}],
        [{"name": "+12V", "nodes": [["C1", "1"]]},
         {"name": "+5V", "nodes": [["C1", "2"]]}])
    f = _find(check_derating(parse_spec(spec, strict=True)), "C1", "voltage")
    assert f.stress == pytest.approx(7.0)


# --- acceptance: DC-bias derating -------------------------------------------

def test_class_II_ceramic_near_its_rating_is_flagged_for_dc_bias():
    """A 10 µF X5R biased to 79 % of rated volts can measure a fraction of its
    nominal value; decoupling math that ignores it is silently wrong."""
    f = _find(check_derating(parse_spec(_CAP_SPEC, strict=True)),
              "C1", "cap_dc_bias")
    assert f is not None and f.severity == "warning"
    assert f.stress == pytest.approx(5.0 / 6.3, rel=1e-3)
    assert "capacitance loss" in f.detail


def test_class_I_ceramic_is_assessed_and_never_flagged():
    """C0G/NP0 is stable under bias. It must come back OK *in findings* — not in
    unassessed, which would read as "we don't know"."""
    spec = _spec(
        [{"ref": "C1", "value": "100nF", "footprint": "0402",
          "ratings": {"voltage_v": 6.3, "dielectric": "C0G"}}],
        [{"name": "+5V", "nodes": [["C1", "1"]]},
         {"name": "GND", "nodes": [["C1", "2"]]}])
    f = _find(check_derating(parse_spec(spec, strict=True)), "C1", "cap_dc_bias")
    assert f is not None and f.severity == "ok" and "class-I" in f.detail
    assert not _unassessed(check_derating(parse_spec(spec, strict=True)),
                           "C1", "cap_dc_bias")


def test_a_cap_with_no_dielectric_is_unassessed_for_dc_bias():
    """Undeclared is not "fine": without the dielectric the bias physics is
    unknown, and the part must not be counted as a pass."""
    spec = _spec(
        [{"ref": "C1", "value": "10uF", "footprint": "0603",
          "ratings": {"voltage_v": 6.3}}],
        [{"name": "+5V", "nodes": [["C1", "1"]]},
         {"name": "GND", "nodes": [["C1", "2"]]}])
    rep = check_derating(parse_spec(spec, strict=True))
    assert _unassessed(rep, "C1", "cap_dc_bias")
    assert _find(rep, "C1", "cap_dc_bias") is None


# --- acceptance: the 1/16 W divider -----------------------------------------

def _divider(r_top_value, tol=1.0, power_w=0.0625):
    return _spec(
        [{"ref": "R1", "value": r_top_value, "footprint": "0402",
          "ratings": {"power_w": power_w, "tolerance_pct": tol}},
         {"ref": "R2", "value": r_top_value, "footprint": "0402",
          "ratings": {"power_w": power_w, "tolerance_pct": tol}}],
        [{"name": "+12V", "nodes": [["R1", "1"]]},
         {"name": "FB", "nodes": [["R1", "2"], ["R2", "1"]]},
         {"name": "GND", "nodes": [["R2", "2"]]}])


def test_a_divider_resistor_is_assessed_at_the_TAP_potential_not_zero():
    """The bug this pass exists to not have. A divider resistor sits between a
    rail and the tap, and the tap carries no rail name — so nothing infers its
    potential. Treating "one known net, one unknown" as a 0 V span reported
    **0.0 mW** for a resistor that is actually cooking, i.e. the check came back
    clean on its own headline case.

    The tap is solved from the divider itself (12 V across 1 kΩ/1 kΩ ⇒ 6 V), so
    each resistor is assessed at 6 V ⇒ 36 mW."""
    rep = check_derating(parse_spec(_divider("1k"), strict=True))
    f = _find(rep, "R1", "resistor_power")
    assert f is not None, "divider resistor was not assessed at all"
    assert f.stress == pytest.approx(0.036, rel=1e-3)
    assert f.stress > 0


def test_undersized_divider_is_flagged_and_resizing_clears_it():
    """The issue's acceptance case, both directions. 12 V across a 100 Ω/100 Ω
    1/16 W divider puts 6 V on each leg ⇒ 360 mW, past the 62.5 mW **rating**
    (an error, not just a derating warning). Going to 100 kΩ drops it to
    0.36 mW and the finding must clear — a check that only ever fires is not a
    check."""
    bad = check_derating(parse_spec(_divider("100"), strict=True))
    f = _find(bad, "R1", "resistor_power")
    assert f is not None and f.severity == "error"     # past the RATED 62.5 mW
    assert f.stress == pytest.approx(0.36, rel=1e-3)
    assert f.derated_limit == pytest.approx(0.03125)
    assert f.margin < 0
    assert bad.to_dict()["error_count"] >= 2           # both legs

    good = check_derating(parse_spec(_divider("100k"), strict=True))
    g = _find(good, "R1", "resistor_power")
    assert g is not None and g.severity == "ok" and g.margin > 0.9
    assert good.to_dict()["error_count"] == 0


def test_a_loaded_tap_is_left_unknown_rather_than_guessed():
    """The divider equation only describes an UNLOADED tap. With a third part on
    it the potential is not R_bot/(R_top+R_bot) any more, and putting a
    fabricated number into a margin report is worse than reporting unassessed."""
    spec = _spec(
        [{"ref": "R1", "value": "1k", "footprint": "0402",
          "ratings": {"power_w": 0.0625, "tolerance_pct": 1.0}},
         {"ref": "R2", "value": "1k", "footprint": "0402",
          "ratings": {"power_w": 0.0625, "tolerance_pct": 1.0}},
         {"ref": "R3", "value": "1k", "footprint": "0402",
          "ratings": {"power_w": 0.0625, "tolerance_pct": 1.0}}],
        [{"name": "+12V", "nodes": [["R1", "1"]]},
         {"name": "FB", "nodes": [["R1", "2"], ["R2", "1"], ["R3", "1"]]},
         {"name": "GND", "nodes": [["R2", "2"], ["R3", "2"]]}])
    rep = check_derating(parse_spec(spec, strict=True))
    assert _unassessed(rep, "R1", "resistor_power")
    assert _find(rep, "R1", "resistor_power") is None


def test_findings_are_sorted_worst_margin_first():
    """The report is read top-down in a design review, so the part closest to
    the edge has to be the first line."""
    d = check_derating(parse_spec(_divider("100"), strict=True)).to_dict()
    margins = [f["margin"] for f in d["findings"] if f["margin"] is not None]
    assert margins == sorted(margins)
    assert margins[0] < 0


# --- acceptance: divider tolerance stack ------------------------------------

def test_divider_tolerance_stack_is_reported_on_the_tap():
    """Two ±1 % resistors give a ~1 % worst-case ratio error — the number that
    decides whether a rail's worst case still lands in the load's window."""
    rep = check_derating(parse_spec(_divider("10k", tol=1.0), strict=True))
    f = _find(rep, "R1/R2", "divider_tolerance")
    assert f is not None
    assert f.net == "FB"
    assert f.stress == pytest.approx(1.0, abs=0.05)      # ±1 % on a 1:1 divider
    assert "worst case" in f.detail


def test_a_tighter_resistor_tolerance_narrows_the_stack():
    """The stack must track the declared tolerance, not be a constant."""
    loose = _find(check_derating(parse_spec(_divider("10k", tol=5.0),
                                            strict=True)),
                  "R1/R2", "divider_tolerance")
    tight = _find(check_derating(parse_spec(_divider("10k", tol=0.1),
                                            strict=True)),
                  "R1/R2", "divider_tolerance")
    assert loose.stress > tight.stress * 10


def test_divider_without_tolerances_is_unassessed_not_silently_clean():
    spec = _spec(
        [{"ref": "R1", "value": "10k", "footprint": "0402",
          "ratings": {"power_w": 0.0625}},
         {"ref": "R2", "value": "10k", "footprint": "0402",
          "ratings": {"power_w": 0.0625}}],
        [{"name": "+12V", "nodes": [["R1", "1"]]},
         {"name": "FB", "nodes": [["R1", "2"], ["R2", "1"]]},
         {"name": "GND", "nodes": [["R2", "2"]]}])
    rep = check_derating(parse_spec(spec, strict=True))
    assert _unassessed(rep, "R1/R2", "divider_tolerance")


# --- acceptance: nothing is silently passed ---------------------------------

def test_a_part_with_no_ratings_block_is_unassessed():
    """The headline contract. A spec with no ratings anywhere must report ZERO
    assessed parts — not zero errors — so a caller cannot read the empty
    findings list as a clean bill of health."""
    spec = _spec(
        [{"ref": "C1", "value": "10uF", "footprint": "0603"},
         {"ref": "U1", "value": "LMR33630", "footprint": "SOIC-8"}],
        [{"name": "+5V", "nodes": [["C1", "1"], ["U1", "1"]]},
         {"name": "GND", "nodes": [["C1", "2"], ["U1", "4"]]}])
    d = check_derating(parse_spec(spec, strict=True)).to_dict()
    assert d["assessed"] == 0
    assert d["unassessed_count"] == 2
    assert {u["ref"] for u in d["unassessed"]} == {"C1", "U1"}
    assert all("no ratings block" in u["detail"] for u in d["unassessed"])


def test_a_part_on_an_uninferable_rail_is_unassessed_not_passed():
    """``+VSYS`` has no inferable voltage. The part is rated, but the stress is
    unknown — that is unassessed, not a pass."""
    spec = _spec(
        [{"ref": "C1", "value": "10uF", "footprint": "0603",
          "ratings": {"voltage_v": 6.3, "dielectric": "X5R"}}],
        [{"name": "+VSYS", "nodes": [["C1", "1"]]},
         {"name": "VBAT_RAW", "nodes": [["C1", "2"]]}])
    rep = check_derating(parse_spec(spec, strict=True))
    assert _unassessed(rep, "C1", "voltage")
    assert _find(rep, "C1", "voltage") is None


# --- the MCP surface --------------------------------------------------------

def test_mcp_tool_returns_the_report_shape():
    from kicad_mcp.tools.analysis import check_derating_tool as tool
    out = tool(_divider("100"), profile="commercial-80")
    assert {"profile", "error_count", "warning_count", "assessed",
            "unassessed_count", "findings", "unassessed"} <= set(out)
    assert out["profile"] == "commercial-80"
    assert out["error_count"] >= 1


def test_mcp_tool_names_the_profiles_it_accepts():
    """An unknown profile must not silently fall back to the default — that
    would report margin against a factor the caller did not ask for."""
    from kicad_mcp.tools.analysis import check_derating_tool as tool
    out = tool(_divider("100"), profile="milspec-42")
    assert out["ok"] is False and sorted(PROFILES) == out["profiles"]

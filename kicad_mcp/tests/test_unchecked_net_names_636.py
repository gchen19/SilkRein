"""#636 — a check asked about something it did not check must not say it passed.

Each roll-up used to be ``all()`` over the nets that were found, so a net name
that matched nothing gave ``True``. Now it is ``False`` if anything checked
failed, else ``None`` if anything asked for was not checked, else ``True``; and
``not_checked`` says what and why.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from silkrein.analysis.analysis.impedance import analyze_impedance, analyze_length_match
from silkrein.analysis.analysis.pdn import (
    analyze_reference_plane_continuity,
    check_ampacity,
    check_via_ampacity,
    find_reference_plane_crossings,
)
from silkrein.analysis.analysis.rf_rules import check_rf_structure_layout
from silkrein.analysis.analysis.thermal import analyze_thermal
from silkrein.analysis.traceability.model import decide
from silkrein.route.autorouter import length_match as router
from silkrein.route.autorouter.base import AutorouterResult
from silkrein.server import design_review as dr

REPO = Path(__file__).resolve().parents[2]
BUCK = REPO / "evals/fixtures/planted_defects/buck_5v_2a/project/buck_5v.kicad_pcb"
LINE = REPO / "kicad_mcp/examples/phase_7c_openems/microstrip_50ohm.kicad_pcb"
HIER = REPO / "experiments/authoring_ab_1792/runs/afe4ch/D/afe4ch.kicad_pcb"


def _why(res: dict) -> str:
    return " | ".join(n["why"] for n in res["not_checked"])


def _board(path: Path, segments=(), pours=()) -> Path:
    """A 4-layer board: ``segments`` are ``(net, layer, y, length)``, ``pours``
    ``(net, layer)`` over the whole of it."""
    nets = {n: i for i, n in enumerate(dict.fromkeys(
        ["GND", "A", "B", "C", *(s[0] for s in segments)]), 1)}
    layers = ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")
    path.write_text("\n".join([
        '(kicad_pcb (version 20241229) (generator "x") (general (thickness 1.6))',
        "(layers " + " ".join(f'({i} "{ly}" signal)' for i, ly in enumerate(layers)) + ")",
        '(net 0 "")', *(f'(net {i} "{n}")' for n, i in nets.items()),
        *(f'(segment (start 1 {y}) (end {1 + mm} {y}) (width 0.2) (layer "{ly}") '
          f"(net {nets[n]}))" for n, ly, y, mm in segments),
        *(f'(zone (net {nets[n]}) (net_name "{n}") (layer "{ly}") (polygon (pts '
          "(xy 0 0) (xy 40 0) (xy 40 20) (xy 0 20))))" for n, ly in pours), ")"]))
    return path


def _load(source=("L1", "2"), sink=("J2", "1"), current_a=0.05) -> dict:
    return {"VOUT": {"source": {"ref": source[0], "pad": source[1]},
                     "sinks": [{"ref": sink[0], "pad": sink[1], "current_a": current_a}]}}


# --- ampacity ----------------------------------------------------------------


@pytest.mark.parametrize("check", [check_ampacity, check_via_ampacity])
@pytest.mark.parametrize(("currents", "missed"), [
    ({"vout": 20.0}, "vout"), ({"NOPE": 20.0}, "NOPE"),
    ({"/VOUT": 0.05, "NOPE": 99.0}, "NOPE"), ({}, None)])
def test_ampacity_of_a_net_not_on_the_board_is_not_a_pass(check, currents, missed):
    """20 A on ``VOUT`` failed; the same request spelled ``vout`` passed."""
    res = check(BUCK, currents)
    assert res["ok"] is True
    assert res["all_within_budget"] is None
    assert decide(res["all_within_budget"], None) == "inconclusive"
    assert [n["net"] for n in res["not_checked"]] == [missed]


def test_a_failure_beside_an_unknown_net_is_still_a_failure():
    res = check_ampacity(BUCK, {"VOUT": 20.0, "NOPE": 1.0})
    assert res["all_within_budget"] is False and res["traces_within_budget"] is False
    assert [n["net"] for n in res["not_checked"]] == ["NOPE"]


def test_the_warning_names_the_net_meant():
    res = check_ampacity(BUCK, {"vout": 1.0})
    assert any("'vout'" in w and "'VOUT'" in w for w in res["warnings"]), res["warnings"]


def test_a_checked_net_with_no_vias_still_passes():
    """``VOUT`` is on the board and has no via: nothing to fail, nothing missed."""
    for res in (check_ampacity(BUCK, {"VOUT": 0.05}), check_via_ampacity(BUCK, {"VOUT": 0.05})):
        assert res["all_within_budget"] is True and res["not_checked"] == []


def test_a_net_with_no_tracks_and_no_vias_is_not_a_via_pass(tmp_path):
    """``A`` has no copper, ``B`` is a pour with no via: 20 A read as within budget."""
    pcb = _board(tmp_path / "b.kicad_pcb", [("C", "F.Cu", 5, 20)], [("B", "F.Cu")])
    for net in ("A", "B"):
        for check in (check_via_ampacity, check_ampacity):
            res = check(pcb, {net: 20.0})
            assert res["all_within_budget"] is None and net in _why(res)
    assert check_via_ampacity(pcb, {"C": 0.05})["all_within_budget"] is True


@pytest.mark.parametrize(("check", "net", "amps"), [
    (check_ampacity, "VOUT", 20.0), (check_via_ampacity, "GND", 200.0)])
def test_a_negative_current_is_graded_on_its_magnitude(check, net, amps):
    for signed in (amps, -amps):
        assert check(BUCK, {net: signed})["all_within_budget"] is False


def test_a_net_with_no_tracks_is_not_a_trace_pass():
    """``GND`` is a pour, which this check does not grade; it read as a pass."""
    res = check_ampacity(BUCK, {"GND": 0.01}, include_vias=False)
    assert res["nets"] == [] and res["all_within_budget"] is None
    assert "no track segments" in _why(res)


def test_a_load_with_a_wrong_source_pad_is_not_a_pass():
    """Nothing was solved for the traces, and 20 A read as within budget."""
    res = check_ampacity(BUCK, loads=_load(source=("L99", "2"), current_a=20.0))
    assert res["traces_within_budget"] is None and res["all_within_budget"] is None
    assert "L99.2" in _why(res)


@pytest.mark.parametrize("check", [check_ampacity, check_via_ampacity])
def test_a_load_with_a_wrong_sink_pad_is_not_a_pass(check):
    """The solve leaves the sink out, so its current was in no conductor."""
    good = check(BUCK, loads=_load())
    assert good["all_within_budget"] is True and good["not_checked"] == []
    res = check(BUCK, loads=_load(sink=("J99", "1"), current_a=20.0))
    assert res["all_within_budget"] is None
    assert "J99.1" in _why(res)


def test_an_unusable_source_heats_the_vias_of_the_fallback():
    """An unusable source pad gives every via the full current. A negative one was taken
    as its magnitude here and as no load elsewhere: it is refused everywhere (#845)."""
    def loads(amps):
        return {"GND": _load(source=("X9", "1"), current_a=amps)["VOUT"]}
    refused = check_via_ampacity(BUCK, loads=loads(-200.0))
    assert refused["ok"] is False
    assert "loads['GND'].sinks[0].current_a = -200.0 must be above 0 A" in refused["error"]
    res = check_via_ampacity(BUCK, loads=loads(200.0))
    assert res["nets"][0]["current_model"] == "conservative_fallback"
    assert res["all_within_budget"] is False


# --- reference planes --------------------------------------------------------


@pytest.mark.parametrize(("nets", "said"), [
    (["vout"], "did you mean 'VOUT'"),
    (["NOPE"], "not found"),
    (["GND"], "unrouted"),
    ([], "no signal net requested"),
])
def test_continuity_of_a_net_it_did_not_sample_is_not_continuous(nets, said):
    res = analyze_reference_plane_continuity(BUCK, nets)
    assert res["all_continuous"] is None
    assert said in _why(res) and said in " ".join(res["warnings"])


def test_continuity_finds_a_net_without_its_leading_slash():
    """``ADC2`` read continuous; its net ``/ADC2`` has no plane under it at all."""
    res = analyze_reference_plane_continuity(HIER, ["ADC2"])
    assert res["nets"][0]["coverage"] == 0.0
    assert res["all_continuous"] is False


def test_continuity_names_an_unknown_reference_net():
    """The break it reports had no cause: the reference name was just wrong."""
    res = analyze_reference_plane_continuity(BUCK, ["VOUT"], reference_nets=("gnd",))
    assert res["all_continuous"] is False
    assert any("reference net 'gnd'" in w and "'GND'" in w for w in res["warnings"])


@pytest.mark.parametrize(("nets", "refs"), [
    (None, ("gnd",)), (None, ()), (["vout"], ("GND",)), (["VOUT", "NOPE"], ("GND",)),
    ([], ("GND",)),
])
def test_zero_crossings_of_an_unscanned_request_are_not_clean(nets, refs):
    res = find_reference_plane_crossings(BUCK, nets, reference_nets=refs)
    assert res["crossings"] == []
    assert res["no_crossings"] is None
    assert res["not_checked"] and res["warnings"]
    if refs != ("GND",):
        assert res["checked_nets"] == 0


def test_crossings_of_a_full_scan_give_a_verdict():
    res = find_reference_plane_crossings(BUCK)
    assert res["no_crossings"] is True and res["not_checked"] == []
    # a leading slash the board does not have finds the net, as in the ampacity checks
    assert find_reference_plane_crossings(BUCK, ["/VOUT"])["checked_nets"] == 1


def test_a_net_with_no_plane_beside_it_was_not_scanned(tmp_path):
    """A pour on the signal's own layer is no reference: nothing was compared."""
    signals = [("A", "F.Cu", 5, 20), ("B", "B.Cu", 8, 20)]
    pcb = _board(tmp_path / "own.kicad_pcb", signals[:1], [("GND", "F.Cu")])
    res = find_reference_plane_crossings(pcb)
    assert res["no_crossings"] is None and res["checked_nets"] == 0
    assert [n["net"] for n in res["not_checked"]] == ["A"]
    assert dr._crossings(dr.Review(sch=None, pcb=pcb))["status"] == "not_assessed"
    pcb = _board(tmp_path / "one.kicad_pcb", signals, [("GND", "In1.Cu")])
    res = find_reference_plane_crossings(pcb)
    assert res["no_crossings"] is None and res["checked_nets"] == 1
    assert [n["net"] for n in res["not_checked"]] == ["B"]
    row = dr._crossings(dr.Review(sch=None, pcb=pcb))
    assert row["status"] == "partly_assessed" and row["checked_nets"] == 1
    pcb = _board(tmp_path / "both.kicad_pcb", signals, [("GND", "In1.Cu"), ("GND", "In2.Cu")])
    res = find_reference_plane_crossings(pcb)
    assert res["no_crossings"] is True and res["checked_nets"] == 2


def test_a_track_with_no_plane_beside_it_was_not_scanned(tmp_path):
    """2 mm of ``A`` is over the plane and 20 mm is not: that was a pass."""
    segments = [("A", "F.Cu", 5, 2), ("A", "B.Cu", 5, 20), ("B", "F.Cu", 7, 2),
                ("B", "B.Cu", 7, 20), ("C", "F.Cu", 9, 20)]
    pcb = _board(tmp_path / "b.kicad_pcb", segments, [("GND", "In1.Cu")])
    res = find_reference_plane_crossings(pcb)
    assert res["no_crossings"] is None and res["checked_nets"] == 3
    assert [n["net"] for n in res["not_checked"]] == ["A", "B"] and "B.Cu" in _why(res)
    # one line, not one per net (the other says the board was never filled)
    (warning,) = [w for w in res["warnings"] if "not scanned" in w]
    assert "2 net(s) on B.Cu" in warning
    row = dr._crossings(dr.Review(sch=None, pcb=pcb))
    assert row["status"] == "partly_assessed" and "B.Cu" in row["reason"]
    assert find_reference_plane_crossings(pcb, ["C"])["no_crossings"] is True
    # A crossing found by the part that was scanned is still a finding.
    text = pcb.read_text().rstrip().removesuffix(")") + (
        '(segment (start 10 8) (end 10 10) (width 0.2) (layer "In1.Cu") (net 2)))')
    pcb.write_text(text)
    assert find_reference_plane_crossings(pcb)["no_crossings"] is False


@pytest.mark.parametrize(("name", "said"), [("GND", "is a reference net"),
                                            ("B", "is unrouted")])
def test_a_named_net_the_crossing_scan_left_out_is_said(tmp_path, name, said):
    """Two nets asked for, one scanned: ``no_crossings`` read ``True``."""
    pcb = _board(tmp_path / "b.kicad_pcb", [("A", "F.Cu", 5, 20), ("GND", "F.Cu", 8, 20)],
                 [("GND", "In1.Cu")])
    res = find_reference_plane_crossings(pcb, ["A", name])
    assert res["no_crossings"] is None and res["checked_nets"] == 1
    assert [n["net"] for n in res["not_checked"]] == [name] and said in _why(res)
    assert any(said in w for w in res["warnings"])


RF_FIXTURE = REPO / "kicad_mcp/examples/phase_7c_openems/return_path_solid.kicad_pcb"


@pytest.mark.parametrize("rule", ["reference_plane_continuity", "controlled_impedance_feed"])
@pytest.mark.parametrize(("other", "said"), [("SIGG", "did you mean 'SIG'"),
                                             ("GND", "is unrouted")])
def test_rf_rules_do_not_pass_a_list_with_a_net_not_graded(rule, other, said):
    """The rule read ``pass``, and only its own warnings named the net."""
    def run(*nets):
        return check_rf_structure_layout(RF_FIXTURE, f_max_hz=1e9, nets=list(nets),
                                         rules=(rule,), tolerance_pct=500)
    assert run("SIG")["rules"][rule]["status"] == "pass"
    res = run("SIG", other)
    assert res["rules"][rule]["status"] == "unverified"
    assert res["counts"]["rules_unverified"] == 1 and res["counts"]["rules_pass"] == 0
    assert any(repr(other) in w and said in w for w in res["warnings"])


def test_rf_rules_agree_on_a_net_named_with_a_slash():
    """Continuity found ``/SIG``; the impedance and fence rules did not."""
    def statuses(net):
        res = check_rf_structure_layout(RF_FIXTURE, f_max_hz=1e9, nets=[net])
        assert not any("not found" in w for w in res["warnings"])
        return {name: r["status"] for name, r in res["rules"].items()}
    assert statuses("/SIG") == statuses("SIG")


def test_an_rf_target_that_names_no_net_is_not_a_pass():
    """The key was dropped and ``SIG`` graded at the default target instead."""
    def run(targets):
        res = check_rf_structure_layout(RF_FIXTURE, f_max_hz=1e9, nets=["SIG"],
                                        targets=targets, tolerance_pct=500,
                                        rules=("controlled_impedance_feed",
                                               "reference_plane_continuity"))
        assert res["rules"]["reference_plane_continuity"]["status"] == "pass"
        return res["rules"]["controlled_impedance_feed"], res["warnings"]
    rule, warnings = run({"/SIG": 45.0})
    assert rule["status"] == "pass" and rule["nets"][0]["target_ohm"] == 45.0
    rule, warnings = run({"SIGG": 45.0})
    assert rule["status"] == "unverified"
    assert any(w.startswith("targets: ") and "'SIGG'" in w for w in warnings)


# --- impedance and length match ----------------------------------------------


@pytest.mark.parametrize("asked", [{"targets": {"rf": 90.0}}, {"targets": {"NOPE": 90.0}},
                                   {"coplanar_gaps": {"NOPE": 0.2}}])
def test_an_impedance_target_that_names_no_net_is_said(asked):
    """The key was dropped and ``RF`` graded at 50 ohm instead: a silent pass."""
    res = analyze_impedance(LINE, **asked)
    assert res["all_within_tolerance"] is None
    (key,) = next(iter(asked.values()))
    assert [n["net"] for n in res["not_checked"]] == [key]
    assert any(repr(key) in w for w in res["warnings"])


def test_an_impedance_target_finds_its_net_through_the_slash():
    res = analyze_impedance(LINE, targets={"/RF": 90.0})
    assert res["worst"]["target_ohm"] == 90.0
    assert res["all_within_tolerance"] is False


def test_two_targets_for_one_net_are_not_both_met():
    """``/RF`` and ``RF`` are one net: the second target replaced the first."""
    res = analyze_impedance(LINE, targets={"RF": 50.0, "/RF": 90.0})
    assert res["worst"]["target_ohm"] == 50.0 and res["all_within_tolerance"] is None
    assert [n["net"] for n in res["not_checked"]] == ["/RF"]
    assert _impedance_row({"RF": 50.0, "/RF": 90.0})["status"] == "partly_assessed"
    same = analyze_impedance(LINE, targets={"RF": 50.0, "/RF": 50.0})
    assert same["all_within_tolerance"] is True and same["not_checked"] == []


def test_a_coplanar_gap_that_was_not_used_is_said(tmp_path):
    """On an inner layer the gap was dropped and the stripline graded instead."""
    pcb = _board(tmp_path / "b.kicad_pcb", [("A", "In1.Cu", 5, 20), ("B", "In1.Cu", 8, 20)],
                 [("GND", "F.Cu"), ("GND", "In2.Cu")])
    res = analyze_impedance(pcb, coplanar_gaps={"A": 0.15}, tolerance_pct=500)
    assert res["all_within_tolerance"] is None
    assert [n["net"] for n in res["not_checked"]] == ["A"] and "stripline" in _why(res)
    # A stripline's delay does not depend on the gap: said, but still a match.
    res = analyze_length_match(pcb, {"g": ["A", "B"]}, tolerance_ps=1.0,
                               coplanar_gaps={"A": 0.15})
    assert res["all_matched"] is True
    assert any("gap of net 'A' was not used" in w for w in res["warnings"])


def test_a_target_on_an_unrouted_net_is_not_checked():
    res = analyze_impedance(BUCK, targets={"GND": 50.0})
    assert "GND" in [n["net"] for n in res["not_checked"]]


def test_a_signal_net_on_a_layer_the_stackup_lacks_is_not_checked(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(LINE.read_text().rstrip().removesuffix(")") + (
        '(net 90 "SIG") (segment (start 1 1) (end 9 1) (width 0.2) '
        '(layer "In1.Cu") (net 90)))'))
    res = analyze_impedance(pcb, tolerance_pct=500)
    assert [n["net"] for n in res["nets"]] == ["RF"]
    assert res["all_within_tolerance"] is None
    assert [n["net"] for n in res["not_checked"]] == ["SIG"]


def test_length_match_with_nothing_to_compare_says_so():
    res = analyze_length_match(BUCK, None, tolerance_mm=1.0)
    assert res["all_matched"] is None and "no group given" in _why(res)


@pytest.fixture
def two_legs(tmp_path) -> Path:
    """``A`` and ``B`` routed 20 and 22 mm, each one unbranched run (#688)."""
    return _board(tmp_path / "legs.kicad_pcb", [("A", "F.Cu", 5, 20), ("B", "F.Cu", 8, 22)])


@pytest.mark.parametrize("groups", [
    {"good": ["A", "B"], "bad": ["NOPE_P", "NOPE_N"]},
    {"good": ["A", "B"], "one": ["B"]},
    {"good": ["A", "B", "NOPE"]},
])
def test_a_group_or_member_not_measured_is_not_matched(two_legs, groups):
    res = analyze_length_match(two_legs, groups, tolerance_mm=100.0)
    assert res["all_matched"] is None
    assert {n["group"] for n in res["not_checked"]} == {[*groups][-1]}
    assert res["groups"][0]["matched"] is (True if len(groups) > 1 else None)


@pytest.mark.parametrize("twin", ["VOUT", "/VOUT"])
def test_a_net_is_not_matched_against_itself(twin):
    res = analyze_length_match(BUCK, {"g": ["VOUT", twin]}, tolerance_mm=0.1)
    assert res["all_matched"] is None and res["groups"] == []
    assert "are one net" in _why(res)


class _Router:
    """Routes ``B`` 2 mm long at a full amplitude and to length at half of it."""
    name = "mock"

    def __init__(self, *retry):
        self.retry = retry

    def available(self):
        return True, ""

    def route_pcb(self, pcb, out, nets=None, options=None, timeout_s=0):
        lines = ([("A", "F.Cu", 1, 20), ("B", "F.Cu", 3, 22)]
                 if options["meander_amplitude"] >= 1 else self.retry)
        _board(Path(out), lines)
        return AutorouterResult(ok=True, backend=self.name, pcb_out=Path(out))


def _route(tmp_path, *retry, groups):
    return router.route_length_matched(
        _board(tmp_path / "n.kicad_pcb"), backend=_Router(*retry), verify=False,
        length_match_groups=groups)


def test_the_retry_ladder_keeps_a_match_beside_an_unrouted_member(tmp_path):
    """``C`` is routed by neither run, so the matched retry reads ``None``; it was
    dropped for the first board, which is 2 mm off."""
    res = _route(tmp_path, ("A", "F.Cu", 1, 20), ("B", "F.Cu", 3, 20),
                 groups=[["A", "B", "C"]])
    assert res["amplitude_fallback_used"] is True and res["meander_amplitude_used"] == 0.5
    assert res["match_report"]["all_matched"] is None
    assert res["match_report"]["groups"][0]["length_spread_mm"] == 0.0


@pytest.mark.parametrize(("retry", "groups"), [
    ([("A", "F.Cu", 1, 20)], [["A", "B"]]),                 # nothing measured
    ([("A", "F.Cu", 1, 20), ("C", "F.Cu", 5, 20)], [["A", "B", "C"]]),    # lost B
])
def test_the_retry_ladder_refuses_a_retry_that_lost_a_net(tmp_path, retry, groups):
    res = _route(tmp_path, *retry, groups=groups)
    assert res["amplitude_fallback_used"] is False
    assert res["match_report"]["all_matched"] is False


def test_length_match_still_says_matched_and_missed(two_legs):
    pair = {"good": ["/A", "B"]}
    assert analyze_length_match(two_legs, pair, tolerance_mm=100.0)["all_matched"] is True
    res = analyze_length_match(two_legs, {"g": ["A", "B", "NOPE"]}, tolerance_mm=0.001)
    assert res["all_matched"] is False


# --- the sign-off table ------------------------------------------------------


def _impedance_row(targets: dict) -> dict:
    return dr._impedance(dr.Review(sch=None, pcb=LINE, impedance_targets=targets))


def test_design_review_does_not_pass_a_target_it_did_not_grade():
    """``NOPE`` was not mentioned and the row read ``pass``."""
    assert _impedance_row({"RF": 50.0})["status"] == "pass"
    row = _impedance_row({"RF": 50.0, "NOPE": 90.0})
    assert row["status"] == "partly_assessed" and row["not_assessed"] == ["NOPE"]
    assert "NOPE" in row["reason"]
    row = _impedance_row({"RF": 90.0, "NOPE": 90.0})
    assert row["status"] == "findings" and row["not_assessed"] == ["NOPE"]


def test_design_review_does_not_grade_a_leaf_name_at_the_default_target(tmp_path):
    """``{"RF": 90}`` found ``/sheet/RF`` by its last part, but the tool had not:
    the row reported that net against 50 ohm and passed."""
    pcb = tmp_path / "line.kicad_pcb"
    pcb.write_text(LINE.read_text().replace('"RF"', '"/sheet/RF"'))
    row = dr._impedance(dr.Review(sch=None, pcb=pcb, impedance_targets={"RF": 90.0}))
    assert row["status"] == "not_assessed"
    assert "/sheet/RF" in row["reason"]


def test_design_review_crossings_without_a_reference_net_are_not_a_pass(tmp_path):
    pcb = tmp_path / "line.kicad_pcb"
    pcb.write_text(LINE.read_text().replace('"GND"', '"0V"'))
    row = dr._crossings(dr.Review(sch=None, pcb=pcb))
    assert row["status"] == "not_assessed" and "'GND'" in row["reason"]


# --- thermal -----------------------------------------------------------------


def test_thermal_of_a_part_not_on_the_board_is_not_within_budget():
    known = {"power_w": 0.05, "theta_jc_k_w": 10}    # without it U1 is not judged (#860)
    for powers in ({"U99": 1.0}, {"U1": known, "U99": 1.0}):
        res = analyze_thermal(BUCK, powers, max_junction_c=1000.0)
        assert res["all_within_budget"] is None
        assert [n["ref"] for n in res["not_checked"]] == ["U99"]
    assert analyze_thermal(BUCK, {"U1": known},
                           max_junction_c=1000.0)["all_within_budget"] is True


# --- the lookup itself -------------------------------------------------------


def test_lookup_never_changes_case_and_suggests_instead():
    from silkrein.core.analysis.net_lookup import resolve_net, suggest_nets
    nets = ["", "VOUT", "/ADC2", "/mcu/BOOT0", "USB_DP"]
    assert resolve_net("VOUT", nets) == resolve_net("/VOUT", nets) == "VOUT"
    assert resolve_net("ADC2", nets) == "/ADC2"
    assert [resolve_net(n, nets) for n in ("vout", "BOOT0", "", "/")] == [None] * 4
    assert suggest_nets("vout", nets) == ["VOUT"]
    assert suggest_nets("BOOT0", nets) == ["/mcu/BOOT0"]
    assert suggest_nets("USB_DB", nets) == ["USB_DP"]
    assert suggest_nets("NOPE", nets) == []

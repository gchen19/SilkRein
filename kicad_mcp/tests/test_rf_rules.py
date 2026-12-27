"""Issue SR-95 — structure-relative RF layout-rule checks (analysis/rf_rules.py).

Every rule is exercised with a passing board and an injected-defect board,
using the committed openEMS study fixtures (no solver):

* A1 controlled_impedance_feed — ``microstrip_50ohm.kicad_pcb`` (the FDTD
  impedance-oracle coupon) passes at 50 Ω and fails against a 75 Ω target.
* A2 reference_plane_continuity — ``return_path_solid.kicad_pcb`` passes;
  ``return_path_slot.kicad_pcb`` (the 24 dB @ 10 GHz excess-loss defect)
  is flagged with a gap run at the slot.
* A3 stitching_fence — ``via_fence.kicad_pcb``'s λ/10 ring passes at its
  3 GHz design point and fails beyond its band; ``via_transition.kicad_pcb``
  grades layer-transition stitch vias both ways.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.analysis.rf_rules import (
    ALL_RULES,
    CITATIONS,
    check_rf_structure_layout,
    lambda_g_mm,
)

EX = Path(__file__).resolve().parents[1] / "examples" / "phase_7c_openems"

MICROSTRIP = EX / "microstrip_50ohm.kicad_pcb"      # net "RF", no vias
RP_SOLID = EX / "return_path_solid.kicad_pcb"       # net "SIG", solid B.Cu GND
RP_SLOT = EX / "return_path_slot.kicad_pcb"         # slot at x=20, w=1.0
RP_BRIDGED = EX / "return_path_bridged.kicad_pcb"   # slot + F.Cu jumper fix
VIA_FENCE = EX / "via_fence.kicad_pcb"              # 38-via λ/10 ring @ 3 GHz
VIA_TRANSITION = EX / "via_transition.kicad_pcb"    # SIG via + 4 GND stitches
STUB_NOTCH = EX / "stub_notch.kicad_pcb"            # 2.5 GHz open-stub notch

FENCE_REGION = (0.0, 0.0, 50.0, 30.0)               # make_via_fence plate


def _counts_consistent(res: dict) -> None:
    statuses = [r["status"] for r in res["rules"].values()]
    assert res["counts"]["rules_pass"] == statuses.count("pass")
    assert res["counts"]["rules_fail"] == statuses.count("fail")
    assert res["counts"]["rules_skipped"] == statuses.count("skipped")
    assert res["counts"]["rules_unverified"] == statuses.count("unverified")
    assert res["counts"]["findings"] == len(res["findings"])
    # Every rule lands in exactly one bucket. Without this, SR-745's fourth
    # status could go missing from the counts and a caller summing the three
    # old keys would silently under-count the rules that ran.
    assert (res["counts"]["rules_pass"] + res["counts"]["rules_fail"]
            + res["counts"]["rules_skipped"]
            + res["counts"]["rules_unverified"]) == len(res["rules"])


# --- A1: controlled-impedance feed -----------------------------------------


def test_impedance_feed_passes_on_50ohm_coupon():
    res = check_rf_structure_layout(MICROSTRIP, f_max_hz=10e9, nets=["RF"],
                                    rules=("controlled_impedance_feed",))
    rule = res["rules"]["controlled_impedance_feed"]
    assert rule["status"] == "pass"
    (row,) = rule["nets"]
    assert row["kind"] == "microstrip"
    # the oracle coupon is 0.33 mm: 51.8 Ω by the model (SR-3037; its recorded
    # FDTD port Z0 is 50.9 Ω, and IPC-2141A, which sized it, said 50.0 Ω)
    assert row["deviation_pct"] == pytest.approx(3.7, abs=0.2)
    assert row["target_width_mm"] == pytest.approx(0.353, abs=0.002)
    assert res["findings"] == []
    _counts_consistent(res)


def test_impedance_feed_fails_against_wrong_target():
    """Same copper, 75 Ω target — the feed is now the injected defect."""
    res = check_rf_structure_layout(MICROSTRIP, f_max_hz=10e9, nets=["RF"],
                                    targets={"RF": 75.0},
                                    rules=("controlled_impedance_feed",))
    rule = res["rules"]["controlled_impedance_feed"]
    assert rule["status"] == "fail"
    (row,) = rule["nets"]
    assert row["status"] == "fail"
    assert row["target_ohm"] == 75.0
    # 75 Ω needs a narrower trace than the routed 50 Ω width.
    assert row["target_width_mm"] < row["width_mm"]
    (finding,) = res["findings"]
    assert finding["rule"] == "controlled_impedance_feed"
    assert "75" in finding["message"]
    _counts_consistent(res)


# --- A2: reference-plane continuity -----------------------------------------


def test_continuity_passes_on_solid_plane():
    res = check_rf_structure_layout(RP_SOLID, f_max_hz=10e9, nets=["SIG"],
                                    rules=("reference_plane_continuity",))
    rule = res["rules"]["reference_plane_continuity"]
    assert rule["status"] == "pass"
    (row,) = rule["nets"]
    assert row["coverage"] == pytest.approx(1.0)
    assert row["gap_runs"] == []
    assert res["findings"] == []
    _counts_consistent(res)


def test_continuity_flags_slot_at_its_location():
    """The return-path defect board: gap run sits at the slot (x=20±0.5+ε)."""
    res = check_rf_structure_layout(RP_SLOT, f_max_hz=10e9, nets=["SIG"],
                                    rules=("reference_plane_continuity",))
    rule = res["rules"]["reference_plane_continuity"]
    assert rule["status"] == "fail"
    (row,) = rule["nets"]
    assert row["coverage"] < 1.0
    assert len(row["gap_runs"]) == 1
    gap = row["gap_runs"][0]
    for x, _y in (gap["start"], gap["end"]):
        assert 19.0 <= x <= 21.1                 # within the slot span
    (finding,) = res["findings"]
    assert finding["rule"] == "reference_plane_continuity"
    assert finding["gap_runs"] == row["gap_runs"]
    _counts_consistent(res)


def test_continuity_is_pour_coverage_not_bridge_aware():
    """Scope honesty: the bridged board still flags — the F.Cu jumper fix is
    graded by the FDTD return-path study, not by adjacent-pour coverage."""
    res = check_rf_structure_layout(RP_BRIDGED, f_max_hz=10e9, nets=["SIG"],
                                    rules=("reference_plane_continuity",))
    assert res["rules"]["reference_plane_continuity"]["status"] == "fail"


# --- A3: perimeter fence + layer-transition stitching ------------------------


def test_a_fence_checked_without_one_of_its_nets_is_unverified():
    """The missing net's layer transitions were not looked at (#636)."""
    res = check_rf_structure_layout(VIA_FENCE, f_max_hz=3e9, nets=["NOPE"],
                                    region=FENCE_REGION, rules=("stitching_fence",))
    assert res["rules"]["stitching_fence"]["status"] == "unverified"
    assert any("'NOPE'" in w for w in res["warnings"])
    _counts_consistent(res)


def test_fence_ring_passes_at_design_frequency():
    """make_via_fence's ring is λ/10 at 3 GHz (pitch/λ_g = 0.084) — the check
    must agree with the study fixture's own design point."""
    res = check_rf_structure_layout(VIA_FENCE, f_max_hz=3e9,
                                    region=FENCE_REGION,
                                    rules=("stitching_fence",))
    rule = res["rules"]["stitching_fence"]
    assert rule["status"] == "pass"
    assert rule["reference_via_count"] == 38
    assert rule["perimeter_coverage"] == pytest.approx(1.0)
    # λ_g/20 at 3 GHz, εr 4.4: c/(3e9·√4.4)/20 ≈ 2.383 mm
    assert rule["fence_threshold_mm"] == pytest.approx(2.383, abs=0.01)
    assert res["lambda_g_mm"] == pytest.approx(
        lambda_g_mm(3e9, 4.4), abs=0.01)
    assert res["findings"] == []
    _counts_consistent(res)


def test_fence_ring_fails_beyond_design_band():
    """The same 4 mm-pitch ring is NOT a wall at 15 GHz (λ_g/10 ≈ 0.95 mm)."""
    res = check_rf_structure_layout(VIA_FENCE, f_max_hz=15e9,
                                    region=FENCE_REGION,
                                    rules=("stitching_fence",))
    rule = res["rules"]["stitching_fence"]
    assert rule["status"] == "fail"
    assert rule["perimeter_coverage"] < 1.0
    assert rule["gap_runs"]
    assert any(f["rule"] == "stitching_fence" for f in res["findings"])
    _counts_consistent(res)


def test_layer_transition_stitched_within_band():
    """via_transition: SIG via at (10,5), GND stitches √2 ≈ 1.414 mm away.
    At 5 GHz λ_g/10 ≈ 2.86 mm — every transition is stitched."""
    res = check_rf_structure_layout(VIA_TRANSITION, f_max_hz=5e9,
                                    nets=["SIG"],
                                    rules=("stitching_fence",))
    rule = res["rules"]["stitching_fence"]
    (t,) = [t for t in rule["layer_transitions"]]
    assert t["at"] == [10.0, 5.0]
    assert t["nearest_ref_via_mm"] == pytest.approx(2 ** 0.5, abs=0.01)
    assert t["stitched"] is True


def test_layer_transition_unstitched_at_high_frequency():
    """At 25 GHz λ_g/10 ≈ 0.57 mm < 1.414 mm — the same stitches fail, and
    the finding names the transition site."""
    res = check_rf_structure_layout(VIA_TRANSITION, f_max_hz=25e9,
                                    nets=["SIG"],
                                    rules=("stitching_fence",))
    rule = res["rules"]["stitching_fence"]
    (t,) = [t for t in rule["layer_transitions"]]
    assert t["stitched"] is False
    assert any(f.get("at") == [10.0, 5.0] for f in res["findings"])
    _counts_consistent(res)


def test_fence_skipped_without_region_or_nets():
    res = check_rf_structure_layout(MICROSTRIP, f_max_hz=10e9)
    assert all(r["status"] == "skipped" for r in res["rules"].values())
    assert res["warnings"]
    _counts_consistent(res)


# --- whole-structure integration + surface ----------------------------------


def test_stub_notch_structure_grades_honestly():
    """The synthesized 2.5 GHz notch coupon: feed + continuity pass, and the
    fence rule honestly fails — the coupon has no stitching vias at all."""
    res = check_rf_structure_layout(STUB_NOTCH, f_max_hz=2.5e9, nets=["SIG"])
    assert res["rules"]["controlled_impedance_feed"]["status"] == "pass"
    assert res["rules"]["reference_plane_continuity"]["status"] == "pass"
    fence = res["rules"]["stitching_fence"]
    assert fence["status"] == "fail"
    assert fence["reference_via_count"] == 0
    # `rules_unverified` joined the counts in SR-745. Every net given here was
    # graded and no antenna_ref is named, so it is 0 (#636).
    assert res["counts"] == {"rules_pass": 2, "rules_fail": 1,
                             "rules_skipped": 0, "rules_unverified": 0,
                             "findings": 1}
    _counts_consistent(res)


def test_every_rule_carries_its_citation():
    res = check_rf_structure_layout(STUB_NOTCH, f_max_hz=2.5e9, nets=["SIG"])
    assert set(res["rules"]) == set(ALL_RULES)
    for name, rule in res["rules"].items():
        assert rule["cite"] == CITATIONS[name]


def test_input_validation():
    with pytest.raises(ValueError, match="f_max_hz"):
        check_rf_structure_layout(MICROSTRIP, f_max_hz=0)
    with pytest.raises(ValueError, match="unknown rules"):
        check_rf_structure_layout(MICROSTRIP, f_max_hz=1e9,
                                  rules=("controlled_impedance_feed", "bogus"))


def test_unknown_net_warns_and_skips():
    res = check_rf_structure_layout(MICROSTRIP, f_max_hz=10e9,
                                    nets=["NOT_A_NET"],
                                    rules=("controlled_impedance_feed",))
    assert res["rules"]["controlled_impedance_feed"]["status"] == "skipped"
    assert any("NOT_A_NET" in w for w in res["warnings"])
    _counts_consistent(res)


def test_mcp_tool_forwards_and_defaults_match():
    """server.check_rf_structure_layout_tool exposes the analysis defaults
    (the phase16 MCP-surface pattern) and forwards args faithfully."""
    import inspect

    from kicad_mcp import server

    core = inspect.signature(check_rf_structure_layout).parameters
    tool = inspect.signature(server.check_rf_structure_layout_tool).parameters
    for name in ("default_target_ohm", "tolerance_pct", "reference_nets",
                 "perimeter_step_mm", "sample_step_mm"):
        assert tool[name].default == core[name].default

    res = server.check_rf_structure_layout_tool(
        str(VIA_FENCE), f_max_hz=3e9, region=[0, 0, 50, 30],
        rules=["stitching_fence"])
    assert res["rules"]["stitching_fence"]["status"] == "pass"
    assert list(res["rules"]) == ["stitching_fence"]


def test_no_stackup_board_uses_overrides(tmp_path):
    """A board with no (stackup) block: A1 skips with a warning, then grades
    as microstrip when the analyze_impedance-style overrides are given."""
    pcb = tmp_path / "bare.kicad_pcb"
    pcb.write_text(
        '(kicad_pcb (version 20241229) (generator "test")\n'
        '  (layers (0 "F.Cu" signal) (31 "B.Cu" signal))\n'
        '  (net 0 "") (net 1 "RF") (net 2 "GND")\n'
        '  (segment (start 0 5) (end 20 5) (width 0.33) (layer "F.Cu") (net 1))\n'
        '  (zone (net 2) (net_name "GND") (layer "B.Cu") '
        '(polygon (pts (xy 0 0) (xy 20 0) (xy 20 10) (xy 0 10))))\n'
        ')\n')
    res = check_rf_structure_layout(pcb, f_max_hz=10e9, nets=["RF"],
                                    rules=("controlled_impedance_feed",))
    assert res["rules"]["controlled_impedance_feed"]["status"] == "skipped"
    assert any("dielectric_height_mm" in w for w in res["warnings"])

    res = check_rf_structure_layout(
        pcb, f_max_hz=10e9, nets=["RF"],
        rules=("controlled_impedance_feed",),
        dielectric_height_mm=0.2, dielectric_eps_r=4.4)
    rule = res["rules"]["controlled_impedance_feed"]
    assert rule["status"] == "pass"
    assert rule["nets"][0]["kind"] == "microstrip"
    assert res["eps_r_for_lambda"] == 4.4

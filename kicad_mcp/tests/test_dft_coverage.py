"""SR-761 — test-point / DFT coverage: report, auto-insertion, probe geometry.

One test (or pair) per acceptance bullet of the issue, plus the guard rails the
repo requires of a new check:

Bullet 1 — *"On solar_charger, the report lists covered/uncovered nets with
counts AND full lists; asserting a must-cover net dark fails the check."*
    ``test_solar_charger_counts_match_full_lists``,
    ``test_solar_charger_every_net_carries_a_reason``,
    ``test_dark_must_cover_net_fails_the_check``,
    ``test_forced_must_cover_net_dark_fails_the_check``.

Bullet 2 — *"Auto-insertion on a toy board yields DRC-clean TPs honouring the
pitch floor."*
    ``test_insertion_covers_every_dark_must_cover_net``,
    ``test_inserted_points_honour_the_pitch_floor``,
    ``test_inserted_points_clear_every_courtyard``,
    ``test_drc_no_new_violation_types`` (kicad-cli),
    ``test_insertion_is_deterministic``.

Bullet 3 — *"The same board evaluated for flying-probe vs bed-of-nails yields
different verdicts (profile-driven), not one hardcoded rule."*
    ``test_flying_probe_and_bed_of_nails_disagree_on_solar_charger``,
    ``test_verdict_follows_the_profile_numbers`` (mutate ONE profile field, the
    verdict flips — the proof that no rule is hard-coded),
    ``test_shadow_pitch_and_diameter_are_all_profile_driven``.

Guard rails — ``test_default_off_leaves_validate_against_fab_shape_unchanged``
(the opt-in canary) and ``test_zero_proposals_is_a_byte_identical_copy``.
"""
from __future__ import annotations

import copy
import dataclasses
import math
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_pcb
from kicad_mcp.authoring.board_spec import (
    TEST_PROFILES,
    get_test_profile,
    list_test_profiles,
    parse_board_spec,
    resolve_test_profile,
)
from kicad_mcp.authoring.pcb.assembly_review import validate_against_fab
from kicad_mcp.authoring.pcb.dft import (
    TestPointProposal,
    dft_coverage,
    emit_test_point,
    insert_test_points,
    net_class_of,
    plan_test_points,
    read_probe_geometry,
)
from kicad_mcp.cli import KiCadCli

REPO = Path(__file__).resolve().parents[2]
SOLAR_PCB = REPO / "solar_charger" / "solar_charger.kicad_pcb"


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


# A deliberately test-hostile toy: every net's only access is an incidental
# component pad, and the only through-hole part (J1, a TO-220 at 4.6 mm) is
# taller than a bed-of-nails fixture tolerates but shorter than a flying
# probe's reach — which is what makes the shadow check's profile split visible.
# J1 carries no net (SR-2715): TO-220 is a real drilled land since SR-2715, and a
# through-hole lead is probe-able from the solder side, so a J1 on GND / OUT
# would light those nets up and the toy would stop being test-hostile. J1 is
# here only as the tall neighbour.
TOY_SPEC = {
    "board": {"layers": 2, "size_mm": [40, 30], "origin_mm": [100, 100]},
    "parts": [
        {"ref": "U1", "value": "NE555", "footprint": "SOIC-8", "at_mm": [110, 110]},
        {"ref": "C1", "value": "100nF", "footprint": "0603", "at_mm": [120, 110]},
        {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [125, 115]},
        {"ref": "J1", "value": "HDR2", "footprint": "TO-220", "at_mm": [130, 120]},
    ],
    "nets": [
        {"name": "+3V3", "nodes": [["U1", "8"], ["C1", "1"]]},
        {"name": "GND", "nodes": [["U1", "1"], ["C1", "2"]]},
        {"name": "NRST", "nodes": [["U1", "4"], ["R1", "1"]]},
        {"name": "OUT", "nodes": [["U1", "3"], ["R1", "2"]]},
    ],
}

TOY_MUST_COVER = {"+3V3", "GND", "NRST"}


@pytest.fixture(scope="module")
def toy_pcb(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("dft") / "toy.kicad_pcb"
    build_pcb(copy.deepcopy(TOY_SPEC), out)
    return out


@pytest.fixture(scope="module")
def solar_geometry():
    if not SOLAR_PCB.exists():                      # pragma: no cover - dev tree
        pytest.skip(f"{SOLAR_PCB} not present")
    return read_probe_geometry(SOLAR_PCB)


def _splice(src: Path, dst: Path, proposals: list[TestPointProposal]) -> Path:
    """Append hand-built test pads to a board — the geometry checks need points
    the planner would (correctly) refuse to produce."""
    text = src.read_text()
    idx = text.rstrip().rfind("\n)")
    blocks = "\n".join(emit_test_point(p) for p in proposals)
    dst.write_text(text[:idx + 1] + blocks + "\n)\n")
    return dst


def _net_id(pcb: Path, name: str) -> int:
    geo = read_probe_geometry(pcb)
    return next(nid for nid, n in geo.net_names.items() if n == name)


# --------------------------------------------------------------------------
# net classification — the "must-cover" half of bullet 1
# --------------------------------------------------------------------------


@pytest.mark.parametrize(("net", "expected"), [
    ("GND", "ground"),
    ("AGND", "ground"),
    ("+3V3", "power"),
    ("VBUS", "power"),
    ("+3V0_Display", "power"),
    ("/MCU_Touch_Display_GDEY0213B74-T11/BOOT0", "boot"),
    ("/MCU_Touch_Display_GDEY0213B74-T11/MCU_RESET", "reset"),
    ("Net-(J4-~{RESET})", "reset"),
    ("NRST", "reset"),
    ("FT6336U_RST", "reset"),
    ("TPS61235P_EN_N", "enable"),
    ("Net-(U4-EN)", "enable"),
    # A switching regulator's BOOTSTRAP node is NOT a boot-mode strap. The
    # shared net_roles table reads BOOT/BST/BTST as bootstrap, which is the
    # opposite meaning — the token sets here must not collide with it.
    ("Net-(U3-BTST)", "signal"),
    ("BOOT", "signal"),
    ("DISPLAY_SPI_CLK", "signal"),
    ("unconnected-(U1-PH0-Pad5)", "placeholder"),
])
def test_net_class_of(net: str, expected: str) -> None:
    assert net_class_of(net) == expected


# --------------------------------------------------------------------------
# bullet 1 — solar_charger coverage report
# --------------------------------------------------------------------------


def test_solar_charger_counts_match_full_lists(solar_geometry) -> None:
    """Counts AND full lists, and the two agree (the repo's verbosity rule)."""
    r = dft_coverage(SOLAR_PCB, test_method="flying_probe",
                     geometry=solar_geometry)
    c = r["counts"]
    assert c["nets"] == len(r["nets"]) == c["covered"] + c["uncovered"]
    assert c["covered"] == len(r["covered"])
    assert c["uncovered"] == len(r["uncovered"])
    assert c["must_cover_uncovered"] == len(r["must_cover_uncovered"])
    assert c["must_cover"] == sum(1 for n in r["nets"] if n["must_cover"])
    assert c["skipped"] == len(r["skipped"])
    assert c["violations"] == len(r["violations"])
    # Real board, real numbers — not an empty report trivially satisfying the above.
    assert c["nets"] > 80
    assert c["must_cover"] >= 15
    assert c["probe_points"] > 500


def test_solar_charger_every_net_carries_a_reason(solar_geometry) -> None:
    """"…with the why" — per net, both directions."""
    r = dft_coverage(SOLAR_PCB, test_method="bed_of_nails",
                     geometry=solar_geometry)
    for n in r["nets"]:
        assert n["reason"], n
        if n["covered"]:
            assert n["access"], n
            assert n["reason"].startswith("probeable via ")
        else:
            assert not n["access"], n
    # The dark reasons name the PROFILE axis that rejected the candidate, not a
    # generic "not found".
    dark = [n["reason"] for n in r["nets"] if not n["covered"]]
    assert any("bed_of_nails cannot probe" in d for d in dark)
    assert any("inaccessible side" in d for d in dark)


def test_solar_charger_must_cover_classes_are_found(solar_geometry) -> None:
    r = dft_coverage(SOLAR_PCB, test_method="flying_probe",
                     geometry=solar_geometry)
    must = {n["net"]: n["net_class"] for n in r["nets"] if n["must_cover"]}
    assert must["GND"] == "ground"
    assert must["+3V0"] == "power"
    assert must["VBUS"] == "power"
    assert must["/MCU_Touch_Display_GDEY0213B74-T11/BOOT0"] == "boot"
    assert must["/MCU_Touch_Display_GDEY0213B74-T11/MCU_RESET"] == "reset"
    assert must["TPS61235P_EN_N"] == "enable"


def test_dark_must_cover_net_fails_the_check(solar_geometry) -> None:
    """Asserting a must-cover net dark fails the check — with the net named."""
    r = dft_coverage(SOLAR_PCB, test_method="bed_of_nails",
                     geometry=solar_geometry)
    assert not r["ok"]
    assert r["must_cover_uncovered"], "expected dark must-cover nets on ICT"
    dark_viol = [v for v in r["violations"] if v["rule"] == "must_cover_net_dark"]
    assert {v["net"] for v in dark_viol} == set(r["must_cover_uncovered"])
    for v in dark_viol:
        assert v["severity"] == "error"
        assert v["net"] in v["message"]
        assert v["net_class"] in v["message"]


def test_forced_must_cover_net_dark_fails_the_check(solar_geometry) -> None:
    """A caller can weight an ordinary signal net as must-cover and the check
    then fails on it — the "assert this net is probeable" surface."""
    base = dft_coverage(SOLAR_PCB, test_method="bed_of_nails",
                        geometry=solar_geometry)
    dark_signal = next(n["net"] for n in base["nets"]
                       if not n["covered"] and n["net_class"] == "signal")
    forced = dft_coverage(SOLAR_PCB, test_method="bed_of_nails",
                          must_cover_nets=[dark_signal],
                          geometry=solar_geometry)
    assert not forced["ok"]
    assert dark_signal in forced["must_cover_uncovered"]
    assert dark_signal not in base["must_cover_uncovered"]
    # …and ignoring it takes it back out of the accounting entirely.
    ignored = dft_coverage(SOLAR_PCB, test_method="bed_of_nails",
                           ignore_nets=[dark_signal], geometry=solar_geometry)
    assert dark_signal not in ignored["uncovered"]
    assert {s["net"] for s in ignored["skipped"]} >= {dark_signal}


# --------------------------------------------------------------------------
# bullet 3 — the same board, two processes, two verdicts
# --------------------------------------------------------------------------


def test_flying_probe_and_bed_of_nails_disagree_on_solar_charger(
        solar_geometry) -> None:
    fp = dft_coverage(SOLAR_PCB, test_method="flying_probe",
                      geometry=solar_geometry)
    bon = dft_coverage(SOLAR_PCB, test_method="bed_of_nails",
                       geometry=solar_geometry)
    assert fp["counts"]["covered"] > bon["counts"]["covered"]
    assert fp["counts"]["must_cover_uncovered"] == 0
    assert bon["counts"]["must_cover_uncovered"] > 0
    assert fp["must_cover_uncovered"] != bon["must_cover_uncovered"]
    # The eight TP pads are all on F.Cu, so a single-sided ICT fixture on the
    # bottom cannot use ANY of them — the flying prober uses them all.
    fp_kinds = {n["access"][0]["kind"] for n in fp["nets"] if n["covered"]}
    bon_kinds = {n["access"][0]["kind"] for n in bon["nets"] if n["covered"]}
    assert "test_pad" in fp_kinds
    assert "test_pad" not in bon_kinds
    assert "via" in fp_kinds and "via" not in bon_kinds


def test_verdict_follows_the_profile_numbers(monkeypatch, solar_geometry) -> None:
    """Mutating ONE field of the test profile flips the verdict.

    This is the "profile-driven, not one hardcoded rule" acceptance stated as an
    experiment: nothing about the code changes, only a number in
    :data:`TEST_PROFILES`, and the report moves with it.
    """
    strict = dft_coverage(SOLAR_PCB, test_method="bed_of_nails",
                          geometry=solar_geometry)
    assert strict["counts"]["must_cover_uncovered"] > 0

    relaxed_profile = dataclasses.replace(
        TEST_PROFILES["bed_of_nails"],
        can_probe_component_pad=True, can_probe_via=True,
        single_side_fixture=False)
    monkeypatch.setitem(TEST_PROFILES, "bed_of_nails", relaxed_profile)
    relaxed = dft_coverage(SOLAR_PCB, test_method="bed_of_nails",
                           geometry=solar_geometry)
    assert relaxed["counts"]["must_cover_uncovered"] == 0
    assert relaxed["counts"]["covered"] > strict["counts"]["covered"]

    # …and tightening a different field moves a different axis.
    tight_pitch = dataclasses.replace(relaxed_profile,
                                      min_test_point_pitch_mm=25.0)
    monkeypatch.setitem(TEST_PROFILES, "bed_of_nails", tight_pitch)
    tightened = dft_coverage(SOLAR_PCB, test_method="bed_of_nails",
                             geometry=solar_geometry)
    pitch_before = sum(1 for v in relaxed["violations"]
                       if v["rule"] == "test_point_pitch")
    pitch_after = sum(1 for v in tightened["violations"]
                      if v["rule"] == "test_point_pitch")
    assert pitch_after > pitch_before


def test_fab_profile_gates_which_test_methods_resolve() -> None:
    """The fab-side knob: JLCPCB's standard tiers run flying probe only."""
    from kicad_mcp.authoring.board_spec import get_fab_profile

    jlc = get_fab_profile("jlcpcb_2layer")
    generic = get_fab_profile("generic_2layer")
    assert resolve_test_profile(jlc, None).key == "flying_probe"
    assert resolve_test_profile(generic, "bed_of_nails").key == "bed_of_nails"
    with pytest.raises(ValueError, match="does not offer test method"):
        resolve_test_profile(jlc, "bed_of_nails")
    with pytest.raises(ValueError, match="not known"):
        get_test_profile("wiggle_probe")
    keys = {p["key"] for p in list_test_profiles()}
    assert keys == {"flying_probe", "bed_of_nails"}


# --------------------------------------------------------------------------
# access geometry — shadow / pitch / landing diameter, all profile-driven
# --------------------------------------------------------------------------


def test_shadow_pitch_and_diameter_are_all_profile_driven(
        monkeypatch, toy_pcb: Path, tmp_path: Path) -> None:
    nid = {n: _net_id(toy_pcb, n) for n in ("+3V3", "GND", "NRST")}

    # TP1 sits hard against J1's courtyard (a TO-220). TP2/TP3 are 1.00 mm
    # apart — above the flying floor (0.50 mm), below the ICT floor (1.27 mm) —
    # and 0.50 mm wide, above the flying landing minimum (0.40 mm) and below
    # the ICT one (0.90 mm).
    pts = [
        TestPointProposal("TP1", "OUT", _net_id(toy_pcb, "OUT"),
                          (127.0, 120.0), "F", 0.5, 0.0),
        TestPointProposal("TP2", "+3V3", nid["+3V3"], (104.0, 104.0), "F",
                          0.5, 0.0),
        TestPointProposal("TP3", "GND", nid["GND"], (105.0, 104.0), "F",
                          0.5, 0.0),
    ]
    board = _splice(toy_pcb, tmp_path / "geom.kicad_pcb", pts)

    # J1's height is ENVIRONMENT-DEPENDENT and must not be hard-coded here: the
    # emitted footprint carries a ``(model …)`` ref, so a machine with KiCad's
    # 3D model library installed measures the real TO-220 STEP (~10 mm) while a
    # machine without it falls back to the 4.6 mm package-family heuristic.
    # (Measured: this test asserted the 4.6 mm number and went red the first
    # time CI landed on the macOS runner.) Bracket whatever height the
    # environment actually produced instead — the property under test is that
    # the two profiles disagree about the SAME neighbour, not its exact size.
    j1_height = read_probe_geometry(board).parts["J1"][1]
    assert j1_height is not None, "no height for J1 — cannot bracket the shadow"
    monkeypatch.setitem(TEST_PROFILES, "bed_of_nails", dataclasses.replace(
        TEST_PROFILES["bed_of_nails"], max_neighbour_height_mm=j1_height - 0.5))
    monkeypatch.setitem(TEST_PROFILES, "flying_probe", dataclasses.replace(
        TEST_PROFILES["flying_probe"], max_neighbour_height_mm=j1_height + 0.5))

    bon = dft_coverage(board, test_method="bed_of_nails",
                       accessible_sides=["F"])
    fp = dft_coverage(board, test_method="flying_probe")

    def rules(r: dict) -> set[str]:
        return {v["rule"] for v in r["violations"]}

    assert "probe_shadow" in rules(bon)
    assert "probe_shadow" not in rules(fp)
    assert "test_point_pitch" in rules(bon)
    assert "test_point_pitch" not in rules(fp)
    assert "test_point_diameter" in rules(bon)
    assert "test_point_diameter" not in rules(fp)

    shadow = next(v for v in bon["violations"] if v["rule"] == "probe_shadow")
    assert shadow["shadowed_by"] == "J1"
    assert shadow["neighbour_height_mm"] == pytest.approx(j1_height)
    # The height SOURCE always rides along, so a heuristic is never
    # presentable as a measurement.
    assert shadow["height_source"] in ("heuristic", "step", "generated")

    pitch = next(v for v in bon["violations"] if v["rule"] == "test_point_pitch")
    assert pitch["distance_mm"] == pytest.approx(1.0)
    assert pitch["minimum_mm"] == 1.27
    assert set(pitch["nets"]) == {"+3V3", "GND"}


def test_clamshell_fixture_is_a_warning_not_a_violation(toy_pcb: Path) -> None:
    r = dft_coverage(toy_pcb, test_method="bed_of_nails",
                     accessible_sides=["F", "B"])
    assert [w["rule"] for w in r["warnings"]] == ["clamshell_fixture_implied"]


# --------------------------------------------------------------------------
# bullet 2 — auto-insertion on a toy board
# --------------------------------------------------------------------------


def test_toy_board_starts_with_every_must_cover_net_dark(toy_pcb: Path) -> None:
    r = dft_coverage(toy_pcb, test_method="bed_of_nails")
    assert not r["ok"]
    assert set(r["must_cover_uncovered"]) == TOY_MUST_COVER
    assert r["counts"]["covered"] == 0


def test_insertion_covers_every_dark_must_cover_net(toy_pcb: Path,
                                                    tmp_path: Path) -> None:
    out = tmp_path / "toy_tp.kicad_pcb"
    res = insert_test_points(toy_pcb, out, test_method="bed_of_nails")
    assert res["skipped"] == []
    assert res["inserted"] == len(TOY_MUST_COVER)
    assert {p["net"] for p in res["proposals"]} == TOY_MUST_COVER
    assert {p["ref"] for p in res["proposals"]} == {"TP1", "TP2", "TP3"}
    assert all(p["side"] == "B" for p in res["proposals"])   # ICT probes B.Cu

    after = dft_coverage(out, test_method="bed_of_nails")
    assert after["ok"], after["violations"]
    assert after["must_cover_uncovered"] == []
    assert {n["access"][0]["kind"] for n in after["nets"] if n["covered"]} == {
        "test_pad"}
    # The input board is never modified.
    assert dft_coverage(toy_pcb, test_method="bed_of_nails")["counts"][
        "must_cover_uncovered"] == len(TOY_MUST_COVER)


def test_inserted_points_honour_the_pitch_floor(toy_pcb: Path,
                                                tmp_path: Path) -> None:
    for method in ("flying_probe", "bed_of_nails"):
        out = tmp_path / f"pitch_{method}.kicad_pcb"
        res = insert_test_points(toy_pcb, out, test_method=method,
                                 nets=["+3V3", "GND", "NRST", "OUT"])
        floor = get_test_profile(method).min_test_point_pitch_mm
        assert res["pitch_floor_mm"] == floor
        assert res["centre_spacing_mm"] >= floor
        pts = [tuple(p["at_mm"]) for p in res["proposals"]]
        assert len(pts) == 4, res["skipped"]
        for i, a in enumerate(pts):
            for b in pts[i + 1:]:
                assert math.dist(a, b) >= floor - 1e-9, (method, a, b)
                assert math.dist(a, b) >= res["centre_spacing_mm"] - 1e-9
        # Re-reading the written board agrees: no pitch finding against the
        # profile the pads were placed for.
        again = dft_coverage(out, test_method=method,
                             accessible_sides=[res["side"]])
        assert not [v for v in again["violations"]
                    if v["rule"] in ("test_point_pitch", "test_point_diameter")]


def test_inserted_points_clear_courtyards_holes_and_the_outline(
        tmp_path: Path) -> None:
    """The placer's other three constraints, on a board with a mounting hole."""
    from kicad_mcp.authoring.pcb.footprint_geom import rect_gap

    spec = copy.deepcopy(TOY_SPEC)
    spec["board"]["mounting_holes"] = [{"at_mm": [136, 126], "diameter_mm": 3.2}]
    src = tmp_path / "holes.kicad_pcb"
    build_pcb(spec, src)
    out = tmp_path / "holes_tp.kicad_pcb"
    res = insert_test_points(src, out, test_method="flying_probe",
                             nets=["+3V3", "GND", "NRST", "OUT"], side="F")
    assert res["inserted"] == 4, res["skipped"]

    geo = read_probe_geometry(src)
    profile = get_test_profile("flying_probe")
    x0, y0, x1, y1 = geo.outline_bbox_mm
    radius = res["diameter_mm"] / 2.0
    for p in res["proposals"]:
        px, py = p["at_mm"]
        assert x0 + radius <= px <= x1 - radius
        assert y0 + radius <= py <= y1 - radius
        rect = (px - radius, py - radius, px + radius, py + radius)
        for ref, (bbox, _h, _s, side) in geo.parts.items():
            if side != "F":
                continue
            assert rect_gap(rect, bbox) >= profile.probe_keepout_mm - 1e-9, ref
        for hx, hy, hd in geo.hole_points:
            assert math.dist((px, py), (hx, hy)) >= radius + hd / 2.0


def test_insertion_is_deterministic(toy_pcb: Path, tmp_path: Path) -> None:
    a = tmp_path / "a.kicad_pcb"
    b = tmp_path / "b.kicad_pcb"
    ra = insert_test_points(toy_pcb, a, test_method="bed_of_nails")
    rb = insert_test_points(toy_pcb, b, test_method="bed_of_nails")
    assert ra["proposals"] == rb["proposals"]
    assert a.read_bytes() == b.read_bytes()


def test_planning_is_a_dry_run(toy_pcb: Path) -> None:
    plan = plan_test_points(toy_pcb, test_method="bed_of_nails")
    assert plan["counts"]["proposed"] == len(TOY_MUST_COVER)
    assert "out_pcb" not in plan
    assert plan["coverage_before"]["counts"]["must_cover_uncovered"] == len(
        TOY_MUST_COVER)


def test_unplaceable_net_is_skipped_with_a_reason(toy_pcb: Path,
                                                  tmp_path: Path) -> None:
    res = insert_test_points(toy_pcb, tmp_path / "x.kicad_pcb",
                             test_method="bed_of_nails",
                             nets=["+3V3", "NOT_A_NET_ON_THIS_BOARD"])
    assert res["inserted"] == 1
    assert [s["net"] for s in res["skipped"]] == ["NOT_A_NET_ON_THIS_BOARD"]
    assert "not present on the board" in res["skipped"][0]["reason"]

    # A pad far larger than the board leaves nowhere legal to stand.
    huge = insert_test_points(toy_pcb, tmp_path / "y.kicad_pcb",
                              test_method="bed_of_nails", diameter_mm=30.0)
    assert huge["inserted"] == 0
    assert len(huge["skipped"]) == len(TOY_MUST_COVER)
    assert all("clears the" in s["reason"] for s in huge["skipped"])


@pytest.mark.parametrize("method", ["flying_probe", "bed_of_nails"])
def test_drc_no_new_violation_types(cli: KiCadCli, toy_pcb: Path,
                                    tmp_path: Path, method: str) -> None:
    """kicad-cli DRC: inserted test pads add no new violation KIND.

    Same gate shape as ``test_silk_pin_labels`` — compare the sorted set of
    violation types before/after, so any test-pad-induced actionable finding
    shows up as a delta. ``lib_footprint_issues`` (the synthetic ``kicad_mcp:``
    library, which ``MountingHole`` already produces and ``project_writer``
    suppresses via ``rule_severities``) is present in BOTH, so it cannot mask a
    new kind.
    """
    out = tmp_path / f"drc_{method}.kicad_pcb"
    res = insert_test_points(toy_pcb, out, test_method=method,
                             nets=["+3V3", "GND", "NRST"])
    assert res["inserted"] == 3

    plain = cli.drc(toy_pcb, report_path=tmp_path / f"{method}_plain.json",
                    schematic_parity=False)
    # SR-1202: ``out`` is a new stem with no project; grade it under the same
    # rules as ``plain`` or the before/after type sets are not comparable.
    tapped = cli.drc(out, report_path=tmp_path / f"{method}_tp.json",
                     schematic_parity=False, rules_from=toy_pcb)
    assert plain.returncode == 0, plain.stderr
    assert tapped.returncode == 0, tapped.stderr
    assert plain.report is not None and tapped.report is not None

    before = sorted({v["type"] for v in plain.report.get("violations", [])})
    after = sorted({v["type"] for v in tapped.report.get("violations", [])})
    assert after == before, f"test points changed DRC kinds: {before} -> {after}"
    # Ratsnest grows by exactly one stub per inserted pad — nothing else moved.
    assert (len(tapped.report.get("unconnected_items", []))
            == len(plain.report.get("unconnected_items", [])) + 3)


# --------------------------------------------------------------------------
# guard rails — opt-in canary + byte identity
# --------------------------------------------------------------------------


def test_default_off_leaves_validate_against_fab_shape_unchanged(
        toy_pcb: Path) -> None:
    """A DFT check that shipped default-on would redden every existing board."""
    board = parse_board_spec({"layers": 2, "size_mm": [40, 30],
                              "fab_profile": "generic_2layer"})
    off = validate_against_fab(board, routed_pcb=toy_pcb)
    # SR-2553 added the always-present ``stackup_check``; the opt-in DFT key
    # (``test_coverage``) is what this guards, and it is still absent. #689 added
    # ``not_checked`` for a scanned board, #748 ``fab_data`` (the age of the figures),
    # #846 ``rules_checked`` (how many rules were judged).
    assert sorted(off) == ["fab_data", "not_checked", "ok", "profile", "rules_checked",
                           "stackup_check", "violations", "warnings"]
    assert off["ok"]
    assert off["violations"] == []

    on = validate_against_fab(board, routed_pcb=toy_pcb,
                              check_test_coverage=True,
                              test_method="bed_of_nails")
    assert "test_coverage" in on
    assert not on["ok"]
    assert {v["rule"] for v in on["violations"]} == {"must_cover_net_dark"}
    assert on["test_coverage"]["counts"]["must_cover_uncovered"] == len(
        TOY_MUST_COVER)


def test_check_test_coverage_without_a_board_warns_rather_than_raises() -> None:
    board = parse_board_spec({"layers": 2, "size_mm": [40, 30]})
    r = validate_against_fab(board, check_test_coverage=True)
    assert not r["ok"]                  # #850: asked for and not run is no pass
    assert [n["rule"] for n in r["not_checked"]] == ["check_test_coverage"]
    assert "test_coverage" not in r
    assert [w["rule"] for w in r["warnings"]] == ["test_coverage"]


def test_unoffered_test_method_reports_rather_than_raises(toy_pcb: Path) -> None:
    board = parse_board_spec({"layers": 2, "size_mm": [40, 30],
                              "fab_profile": "jlcpcb_2layer"})
    r = validate_against_fab(board, routed_pcb=toy_pcb,
                             check_test_coverage=True,
                             test_method="bed_of_nails")
    assert not r["ok"]
    assert [v["rule"] for v in r["violations"]] == ["test_method"]
    assert "does not offer test method" in r["violations"][0]["message"]


def test_zero_proposals_is_a_byte_identical_copy(toy_pcb: Path,
                                                 tmp_path: Path) -> None:
    """No opt-in target ⇒ no emitted block ⇒ unchanged output."""
    out = tmp_path / "noop.kicad_pcb"
    res = insert_test_points(toy_pcb, out, test_method="bed_of_nails", nets=[])
    assert res["inserted"] == 0
    assert out.read_bytes() == toy_pcb.read_bytes()


def test_build_pcb_is_untouched_by_this_feature(tmp_path: Path) -> None:
    """The emitter has no DFT knob at all: two builds of the same spec are
    byte-identical, and none of them carries a test point."""
    a = tmp_path / "a.kicad_pcb"
    b = tmp_path / "b.kicad_pcb"
    build_pcb(copy.deepcopy(TOY_SPEC), a)
    build_pcb(copy.deepcopy(TOY_SPEC), b)
    assert a.read_bytes() == b.read_bytes()
    assert b"kicad_mcp:TestPoint" not in a.read_bytes()

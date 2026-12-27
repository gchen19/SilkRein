"""#687 — a differential pair is held together, or the checks say it is not.

Before: the build wrote ``(constraint diff_pair_gap (opt …))``, which KiCad's DRC
reports nothing against; ``analyze_impedance`` graded each leg against the 50 ohm
single-ended default and read a Zdiff at whatever spacing the caller typed; and
``autoroute`` laid the two legs as ordinary nets in silence. A pair solved to
90 ohm and drawn as two unrelated tracks passed all three.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from itertools import pairwise
from pathlib import Path

import pytest
from silkrein.core.analysis.pair_coupling import measure_pair
from silkrein.core.analysis.pdn_parse import _parse_pcb, _Track
from silkrein.core.authoring.diff_pair_coupling import (
    MAX_SKEW_MM,
    MAX_UNCOUPLED_MM,
    class_pairs,
    gap_band,
    kicad_pairs,
    recorded_diff_classes,
)
from silkrein.route.autorouter.pair_notice import (
    pairs_routed_uncoupled,
    stamp_uncoupled_pairs,
)

from kicad_mcp.analysis.impedance import analyze_impedance
from kicad_mcp.authoring import build_project

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")

W, GAP = 0.138, 0.15          # the solved 90 ohm pair on jlcpcb_4layer (the issue's)
PLUS_MINUS, DP_DM = ("USB_D+", "USB_D-"), ("USB_DP", "USB_DM")


def _spec(names, *targets) -> dict:
    p, n = names
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "SOIC-8", "at_mm": [100, 50]},
            {"ref": "J1", "value": "USB", "footprint": "SOIC-8", "at_mm": [120, 50]}],
        "nets": [
            {"name": "GND", "nodes": [["U1", "2"], ["J1", "2"]]},
            {"name": p, "nodes": [["U1", "3"], ["J1", "3"]]},
            {"name": n, "nodes": [["U1", "4"], ["J1", "4"]]}],
        "board": {"layers": 4, "fab_profile": "jlcpcb_4layer", "controlled_impedance": True,
                  "origin_mm": [80, 20], "size_mm": [60, 60],
                  "impedance_targets": list(targets) or [{"pair": [p, n], "zdiff": 90}]}}


def _build(out: Path, names=PLUS_MINUS, *targets, **kw) -> tuple[dict, Path]:
    res = build_project(_spec(names, *targets), str(out), project_name="b",
                        schematic=False, place_board=False, **kw)
    return res, out / "b.kicad_pcb"


@pytest.fixture(scope="module")
def boards(tmp_path_factory) -> dict:
    return {names: _build(tmp_path_factory.mktemp("b"), names) for names in (PLUS_MINUS, DP_DM)}


def _path(net: int, *pts, width: float = W, layer: str = "F.Cu") -> str:
    return "".join(
        f'\t(segment (start {a[0]:.4f} {a[1]:.4f}) (end {b[0]:.4f} {b[1]:.4f}) '
        f'(width {width}) (layer "{layer}") (net {net}))\n' for a, b in pairwise(pts))


def _legs(pcb: Path, names) -> tuple[int, int, list, list]:
    """The net ids of the pair and each leg's two pads, U1 then J1."""
    ids = {n: int(i) for i, n in re.findall(r'\(net (\d+) "([^"]+)"\)', pcb.read_text())}
    return ids[names[0]], ids[names[1]], [(97.3, 50.635), (117.3, 50.635)], [
        (97.3, 51.905), (117.3, 51.905)]


def coupled(pcb: Path, names, gap: float = GAP) -> str:
    """The pair side by side at ``gap`` between the pads, 45-degree fan-outs."""
    p, n, (pa, pb), (na, nb) = _legs(pcb, names)
    mid, d = (pa[1] + na[1]) / 2, (gap + W) / 2
    run = mid - pa[1] - d
    return "".join(_path(net, a, (a[0] + 1, a[1]), (a[0] + 1 + run, mid + s * d),
                         (b[0] - 1 - run, mid + s * d), (b[0] - 1, b[1]), b)
                   for net, a, b, s in ((p, pa, pb, -1), (n, na, nb, 1)))


def apart(pcb: Path, names) -> str:
    """The issue's board: the legs 26 mm apart, 13.5 mm of skew."""
    p, n, (pa, pb), (na, nb) = _legs(pcb, names)
    return (_path(p, pa, (95.5, pa[1]), (95.5, 42), (115.5, 42), (115.5, pb[1]), pb)
            + _path(n, na, (96.2, na[1]), (96.2, 68), (116.2, 68), (116.2, nb[1]), nb))


def _drawn(tmp_path: Path, pcb: Path, copper: str, *, dru=None) -> Path:
    out = tmp_path / "d" / "b.kicad_pcb"
    out.parent.mkdir()
    text = pcb.read_text()
    gnd = re.search(r'\(net (\d+) "GND"\)', text)[1]
    # the plane the 90 ohm width was solved over (#861)
    plane = (f'\t(zone (net {gnd}) (net_name "GND") (layer "In1.Cu") (polygon (pts '
             "(xy 81 21) (xy 139 21) (xy 139 79) (xy 81 79))))\n")
    out.write_text(text.rstrip()[:-1] + copper + plane + ")\n")
    for ext in (".kicad_pro", ".kicad_dru"):
        shutil.copy(pcb.with_suffix(ext), out.with_suffix(ext))
    if dru is not None:
        out.with_suffix(".kicad_dru").write_text(dru)
    return out


def _pair_violations(pcb: Path) -> dict[str, list[str]]:
    """``{violation type: severities}`` of the pair checks, from kicad-cli."""
    rep = pcb.with_suffix(".json")
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(rep), str(pcb)], check=True, capture_output=True,
                   stdin=subprocess.DEVNULL, timeout=120)
    out: dict[str, list[str]] = {}
    for v in json.loads(rep.read_text())["violations"]:
        if v["type"].startswith(("diff_pair", "skew")):
            out.setdefault(v["type"], []).append(v["severity"])
    return out


GAP_V, UNCOUPLED_V, SKEW_V = ("diff_pair_gap_out_of_range",
                              "diff_pair_uncoupled_length_too_long", "skew_out_of_range")


# --- the rules, against KiCad itself -------------------------------------------

@needs_cli
def test_kicad_fails_the_issues_board_and_passes_the_coupled_one(tmp_path, boards):
    _, pcb = boards[PLUS_MINUS]
    (tmp_path / "far").mkdir()
    (tmp_path / "ok").mkdir()
    far = _pair_violations(_drawn(tmp_path / "far", pcb, apart(pcb, PLUS_MINUS)))
    assert far[UNCOUPLED_V] == ["error"] and far[SKEW_V] == ["error"]
    assert set(far[GAP_V]) == {"warning"}
    # the pad stubs of a coupled route are 1.03 mm apart: warnings, no error
    ok = _pair_violations(_drawn(tmp_path / "ok", pcb, coupled(pcb, PLUS_MINUS)))
    assert set(ok) == {GAP_V} and set(ok[GAP_V]) == {"warning"}


@needs_cli
def test_the_rule_as_it_was_reports_nothing_on_the_issues_board(tmp_path, boards):
    """What ``(opt …)`` alone is worth, so the new rules are what fails it."""
    _, pcb = boards[PLUS_MINUS]
    text = pcb.with_suffix(".kicad_dru").read_text()
    old = re.sub(r'\(rule "pair_.*?(?=\(rule |\Z)', "", text, flags=re.DOTALL)
    assert "diff_pair_gap (opt 0.15mm)" in old and "uncoupled" not in old
    assert _pair_violations(_drawn(tmp_path, pcb, apart(pcb, PLUS_MINUS), dru=old)) == {}


@needs_cli
def test_a_parallel_pair_at_twice_the_gap_is_uncoupled(tmp_path, boards):
    _, pcb = boards[PLUS_MINUS]
    got = _pair_violations(_drawn(tmp_path, pcb, coupled(pcb, PLUS_MINUS, 2 * GAP)))
    assert got[UNCOUPLED_V] == ["error"] and SKEW_V not in got


@needs_cli
def test_dp_dm_is_no_pair_to_kicad_so_only_its_skew_is_checked_and_the_build_says_so(
        tmp_path, boards):
    res, pcb = boards[DP_DM]
    got = _pair_violations(_drawn(tmp_path, pcb, apart(pcb, DP_DM)))
    assert got == {SKEW_V: ["error"]}
    assert any("does not take USB_DP / USB_DM for a differential pair" in w
               for w in res["warnings"])
    assert not any("does not take" in w for w in boards[PLUS_MINUS][0]["warnings"])


@needs_cli
def test_an_asked_for_length_match_replaces_the_default_skew(tmp_path):
    """KiCad takes the last matching rule: ``length_match=True`` (0.1 mm) must win."""
    _, pcb = _build(tmp_path, PLUS_MINUS, length_match=True)
    text = pcb.with_suffix(".kicad_dru").read_text()
    assert text.index("(constraint skew (max 2mm))") < text.index("(constraint skew (max 0.1mm))")
    p, n, (pa, pb), (na, nb) = _legs(pcb, PLUS_MINUS)
    jog = _path(p, pa, pb) + _path(n, na, (107, na[1] + 1.5), nb)      # 0.22 mm longer
    assert SKEW_V in _pair_violations(_drawn(tmp_path, pcb, jog))


def test_the_gap_band_comes_after_the_zdiff_rule_it_limits(boards):
    text = boards[PLUS_MINUS][1].with_suffix(".kicad_dru").read_text()
    assert text.index('"zdiff90_DiffPair_USB"') < text.index('"pair_gap_DiffPair_USB"')
    assert "(constraint diff_pair_gap (min 0.12mm) (opt 0.15mm) (max 0.18mm))" in text
    assert f"(constraint diff_pair_uncoupled (max {MAX_UNCOUPLED_MM:g}mm))" in text
    assert f"(constraint skew (max {MAX_SKEW_MM:g}mm))" in text


def test_a_target_entry_sets_its_own_limits(tmp_path):
    res, pcb = _build(tmp_path, PLUS_MINUS, {
        "pair": list(PLUS_MINUS), "zdiff": 90, "max_uncoupled_mm": 12, "max_skew_mm": 0.5})
    (rec,) = res["diff_pair_impedance"]
    assert (rec["max_uncoupled_mm"], rec["max_skew_mm"]) == (12.0, 0.5)
    assert rec["pairs"] == [list(PLUS_MINUS)]
    text = pcb.with_suffix(".kicad_dru").read_text()
    assert "diff_pair_uncoupled (max 12mm)" in text and "skew (max 0.5mm)" in text
    assert recorded_diff_classes(pcb) == {
        "DiffPair_USB": {"target_ohm": 90.0, "gap_mm": 0.15, "max_uncoupled_mm": 12.0}}


@pytest.mark.parametrize(("a", "b", "paired"), [
    ("USB_D+", "USB_D-", True), ("USB_D_P", "USB_D_N", True), ("USB_DP", "USB_DN", True),
    ("RX_P1", "RX_N1", True), ("D+1", "D-1", True), ("/s/USB_D+", "/s/USB_D-", True),
    ("USB_DP", "USB_DM", False), ("TX_P_A", "TX_N_A", False), ("RXp", "RXn", False),
    ("CANH", "CANL", False), ("USB_D+_C", "USB_D-_C", False), ("RX_P1", "RX_N2", False)])
def test_which_names_kicad_pairs(a, b, paired):
    """Each row was read off kicad-cli 10.0.9 with an uncoupled-length rule
    (the last row off the rule those show)."""
    assert kicad_pairs(a, b) is paired


def test_class_nets_are_paired_by_name_then_by_being_the_only_two():
    assert class_pairs(["A_P", "A_N", "B_P", "B_N"]) == ([("A_P", "A_N"), ("B_P", "B_N")], [])
    assert class_pairs(["RXN", "RXP"]) == ([("RXP", "RXN")], [])
    assert class_pairs(["CANH", "CANL"]) == ([("CANH", "CANL")], [])
    assert class_pairs(["+3V3", "+5V"], differential=False) == ([], ["+3V3", "+5V"])
    assert class_pairs(["A_P", "A_N", "X"]) == ([("A_P", "A_N")], ["X"])


def test_the_band_never_closes_below_the_routers_own_step():
    assert gap_band(0.15) == (0.12, 0.18)
    assert gap_band(0.075) == (0.055, 0.095)


# --- the measurement -------------------------------------------------------------

@needs_cli
def test_coupled_length_is_what_kicad_counts(boards, tmp_path):
    _, pcb = boards[PLUS_MINUS]
    p, n, *_ = _legs(pcb, PLUS_MINUS)
    dru = pcb.with_suffix(".kicad_dru").read_text().replace(
        f"uncoupled (max {MAX_UNCOUPLED_MM:g}mm)", "uncoupled (max 0.01mm)")
    near = _drawn(tmp_path, pcb, coupled(pcb, PLUS_MINUS), dru=dru)
    assert UNCOUPLED_V in _pair_violations(near)
    kicad = float(re.search(r"uncoupled length 0\.0100 mm; actual ([\d.]+) mm",
                            near.with_suffix(".json").read_text())[1])
    got = measure_pair(_parse_pcb(near)["tracks"], p, n, 0.18)
    assert got["uncoupled_length_mm"] == pytest.approx(kicad, abs=0.1)
    assert got["measured_gap_mm"] == pytest.approx(GAP, abs=1e-3)


def test_arcs_couple_and_other_layers_do_not():
    r2 = 2 ** -0.5
    arcs = [_Track((r, 0), (0, r), 0.2, "F.Cu", net, mid=(r * r2, r * r2))
            for net, r in ((1, 5.0), (2, 5.35))]
    got = measure_pair(arcs, 1, 2, 0.18)
    assert got["coupled_fraction"] == 1.0
    assert got["measured_gap_mm"] == pytest.approx(0.15, abs=0.005)
    split = [_Track((0, 0), (9, 0), 0.2, "F.Cu", 1), _Track((0, 0), (9, 0), 0.2, "B.Cu", 2)]
    got = measure_pair(split, 1, 2, 0.18)
    assert got["measured_gap_mm"] is None and got["coupled_fraction"] == 0.0
    assert measure_pair(split[:1], 1, 2, 0.18) is None


# --- analyze_impedance -------------------------------------------------------------

@pytest.mark.parametrize("names", [PLUS_MINUS, DP_DM])
def test_the_impedance_check_fails_the_issues_board(tmp_path, boards, names):
    _, pcb = boards[names]
    rep = analyze_impedance(_drawn(tmp_path, pcb, apart(pcb, names)))
    assert rep["all_within_tolerance"] is False
    (pair,) = rep["diff_pairs"]
    assert (pair["status"], pair["z0_diff_ohm"]) == ("not_coupled", None)
    assert (pair["target_ohm"], pair["within_tolerance"]) == (90.0, False)
    assert pair["measured_gap_mm"] > 5 and pair["coupled_fraction"] == 0.0
    assert any("misses its 90 ohm target" in w for w in rep["warnings"])
    # the legs are no longer 50 ohm lines
    graded = {n["net"]: (n["target_ohm"], n["within_tolerance"]) for n in rep["nets"]}
    assert graded == dict.fromkeys(names, (None, None))


@pytest.mark.parametrize("names", [PLUS_MINUS, DP_DM])
def test_the_coupled_pair_passes_on_its_measured_gap(tmp_path, boards, names):
    _, pcb = boards[names]
    rep = analyze_impedance(_drawn(tmp_path, pcb, coupled(pcb, names)))
    (pair,) = rep["diff_pairs"]
    assert rep["all_within_tolerance"] is True and pair["within_tolerance"] is True
    assert pair["spacing_mm"] == pytest.approx(GAP, abs=1e-3)
    assert pair["z0_diff_masked_ohm"] == pytest.approx(90.0, abs=0.5)


def test_a_typed_spacing_does_not_make_a_pair(tmp_path, boards):
    """No recorded target: the same measurement, the same refusal, no verdict."""
    _, pcb = boards[PLUS_MINUS]
    far = _drawn(tmp_path, pcb, apart(pcb, PLUS_MINUS), dru="(version 1)\n")
    (pair,) = analyze_impedance(far, diff_spacing_mm=GAP)["diff_pairs"]
    assert (pair["status"], pair["z0_diff_ohm"]) == ("not_coupled", None)
    assert "target_ohm" not in pair


def test_the_zdiff_is_read_at_the_gap_on_the_board(tmp_path, boards):
    _, pcb = boards[PLUS_MINUS]
    near = _drawn(tmp_path, pcb, coupled(pcb, PLUS_MINUS), dru="(version 1)\n")
    at_gap = analyze_impedance(near, diff_spacing_mm=GAP)
    typed = analyze_impedance(near, diff_spacing_mm=0.2)
    assert typed["diff_pairs"][0]["z0_diff_ohm"] == at_gap["diff_pairs"][0]["z0_diff_ohm"]
    assert any("is not the gap on the board" in w for w in typed["warnings"])
    assert not any("is not the gap" in w for w in at_gap["warnings"])


def test_a_recorded_pair_with_a_leg_missing_is_not_checked(tmp_path, boards):
    _, pcb = boards[PLUS_MINUS]
    p, _, (pa, pb), _ = _legs(pcb, PLUS_MINUS)
    rep = analyze_impedance(_drawn(tmp_path, pcb, _path(p, pa, pb)))
    assert rep["all_within_tolerance"] is None
    assert any("USB_D+ / USB_D-" in n["net"] for n in rep["not_checked"])


def test_a_recorded_class_with_no_net_is_not_checked(tmp_path, boards):
    _, pcb = boards[PLUS_MINUS]
    near = _drawn(tmp_path, pcb, coupled(pcb, PLUS_MINUS))
    near.with_suffix(".kicad_pro").unlink()
    rep = analyze_impedance(near)
    assert rep["all_within_tolerance"] is not True
    assert any(n["net"] == "DiffPair_USB" for n in rep["not_checked"])


def test_an_explicit_leg_target_is_still_graded_beside_the_pair(tmp_path, boards):
    _, pcb = boards[PLUS_MINUS]
    rep = analyze_impedance(_drawn(tmp_path, pcb, coupled(pcb, PLUS_MINUS)),
                            targets={"USB_D+": 20.0})
    row = {n["net"]: n for n in rep["nets"]}
    assert row["USB_D+"]["within_tolerance"] is False
    assert row["USB_D-"]["graded_as_pair"] == list(PLUS_MINUS)
    assert rep["all_within_tolerance"] is False


# --- autoroute ------------------------------------------------------------------------

def test_a_route_that_does_not_couple_the_pair_names_the_tool_that_does(tmp_path, boards):
    _, pcb = boards[PLUS_MINUS]
    res = stamp_uncoupled_pairs(
        {"ok": True, "pcb_out": str(_drawn(tmp_path, pcb, apart(pcb, PLUS_MINUS)))}, pcb)
    (row,) = res["uncoupled_pairs"]
    assert (row["netclass"], row["pair"]) == ("DiffPair_USB", list(PLUS_MINUS))
    assert row["coupled_fraction"] == 0.0
    (warning,) = res["warnings"]
    assert "route_diff_pairs(nets=['USB_D+', 'USB_D-'], gap_mm=0.16, track_width_mm=0.138)" \
        in warning
    assert "route_nets=['*', '!USB_D+', '!USB_D-']" in warning
    assert stamp_uncoupled_pairs(dict(res), pcb)["warnings"] == [warning]      # once


def test_nothing_is_said_of_a_pair_the_route_did_not_lay_apart(tmp_path, boards):
    _, pcb = boards[PLUS_MINUS]
    near = _drawn(tmp_path, pcb, coupled(pcb, PLUS_MINUS))
    assert pairs_routed_uncoupled(pcb, near) == []         # came out coupled
    assert pairs_routed_uncoupled(near, near) == []        # its copper is unchanged
    assert pairs_routed_uncoupled(pcb, pcb) == []          # left alone (route_nets)
    assert pairs_routed_uncoupled(pcb, None) != []         # no routed board to read
    assert stamp_uncoupled_pairs({"ok": False}, pcb) == {"ok": False}


def test_two_rails_in_a_class_with_a_saved_gap_are_no_pair(tmp_path, boards):
    """KiCad writes ``diff_pair_gap`` on every class it saves."""
    _, pcb = boards[PLUS_MINUS]
    text = pcb.read_text()
    for old, new in zip(PLUS_MINUS, ("+3V3", "+5V"), strict=True):
        text = text.replace(f'"{old}"', f'"{new}"')
    board = tmp_path / "r.kicad_pcb"
    board.write_text(text)
    board.with_suffix(".kicad_pro").write_text(json.dumps({"net_settings": {
        "classes": [{"name": "Power", "diff_pair_gap": 0.25}],
        "netclass_patterns": [{"pattern": n, "netclass": "Power"} for n in ("+3V3", "+5V")]}}))
    assert pairs_routed_uncoupled(board, None) == []


def test_a_coupled_pair_the_router_ripped_up_is_named(tmp_path, boards):
    """engine="krt" on a board route_diff_pairs had finished did this."""
    _, pcb = boards[PLUS_MINUS]
    for sub in ("in", "out"):
        (tmp_path / sub).mkdir()
    near = _drawn(tmp_path / "in", pcb, coupled(pcb, PLUS_MINUS))
    (row,) = pairs_routed_uncoupled(near, _drawn(tmp_path / "out", pcb, apart(pcb, PLUS_MINUS)))
    assert row["coupled_fraction"] == 0.0


@pytest.mark.parametrize("engine", ["freerouting", "krt"])
def test_every_engine_result_passes_through_the_notice(tmp_path, boards, monkeypatch, engine):
    from silkrein.route.autorouter import engines
    _, pcb = boards[PLUS_MINUS]
    routed = _drawn(tmp_path, pcb, apart(pcb, PLUS_MINUS))
    done = {"ok": True, "pcb_out": str(routed)}
    monkeypatch.setattr(engines, "_route_with_engine", lambda *a, **k: dict(done))
    res = engines.route_with_engine(pcb, engine, out_pcb=routed, fr_route=None)
    assert res["uncoupled_pairs"] and "route_diff_pairs" in res["warnings"][0]


def test_the_default_engine_path_carries_it_too(tmp_path, boards):
    from silkrein.route.autorouter.orchestrator import _flag_self_short
    _, pcb = boards[PLUS_MINUS]
    routed = _drawn(tmp_path, pcb, apart(pcb, PLUS_MINUS))
    res = _flag_self_short({"ok": True, "pcb_out": str(routed)}, pcb, None, False)
    assert any("route_diff_pairs" in w for w in res["warnings"])

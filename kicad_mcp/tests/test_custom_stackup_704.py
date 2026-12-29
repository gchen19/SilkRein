"""#704 — a stackup the build changed is called custom, a lopsided one is called
lopsided, and the pair tools route at the width and gap the build solved.

Before, on ``jlcpcb_4layer`` with 50 ohm at 0.5 mm: dielectric 1 = 0.278 mm,
dielectric 3 = 0.0994 mm, ``modified_by: ["controlled_impedance"]`` beside
``order_note: "select JLC04161H-3313 when ordering"`` and no warning. And with
``impedance_ohms=90`` KRT laid the USB pair 0.2095 mm wide at a 0.26 mm gap on a
board whose build had solved 0.138 mm at 0.15 mm.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from silkrein.core.authoring.custom_stackup import stackup_asymmetry, stackup_warnings
from silkrein.core.board_route_rules import impedance_rules_for_target
from silkrein.route.autorouter import krt_impedance as ki
from silkrein.route.autorouter.diff_pair import route_diff_pairs
from silkrein.route.autorouter.length_match import route_length_matched

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.board_spec import (
    BoardSpec,
    resolve_stackup,
    stackup_provenance,
    validate_against_fab,
)
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend

RF_WIDE = {"net": "RF", "z0": 50, "width_mm": 0.5}
USB = {"pair": ["USB_D+", "USB_D-"], "zdiff": 90}


def _board(profile="jlcpcb_4layer", layers=4, targets=(RF_WIDE,), **kw) -> BoardSpec:
    kw.setdefault("impedance_solve", "height")      # the default before #831
    return BoardSpec(layers=layers, fab_profile=profile, controlled_impedance=True,
                     impedance_targets=list(targets), **kw)


# --- the order note and the warnings ------------------------------------------


@pytest.mark.parametrize(("profile", "layers", "entry"), [
    ("jlcpcb_4layer", 4, "JLC04161H-3313"), ("jlcpcb_6layer", 6, "JLC06161H-3313"),
    ("oshpark_4layer", 4, "OSHPark-4L-FR408HR")])
def test_a_back_solved_entry_is_not_to_be_ordered_by_name(profile, layers, entry):
    p = stackup_provenance(_board(profile, layers))
    assert (p["entry"], p["modified_by"]) == (entry, ["controlled_impedance"])
    assert "select" not in p["order_note"]
    assert f"Do not order it as {entry}" in p["order_note"]
    assert "impedance_solve: 'width'" in p["order_note"]
    moved = {c["layer"] for c in p["custom_stackup"]["changes"]}
    assert "dielectric 1" in moved and "F.Cu" not in moved
    custom, lopsided = stackup_warnings(p)
    assert "custom stackup" in custom and "not symmetric" in lopsided


def test_the_asymmetry_is_the_issues():
    [pair] = stackup_provenance(_board())["asymmetry"]["pairs"]
    assert pair["layers"] == ["dielectric 1", "dielectric 3"]
    assert pair["thickness_mm"] == [pytest.approx(0.278, abs=1e-3), 0.0994]


def test_other_knobs_are_custom_and_name_their_own_way_back():
    p = stackup_provenance(BoardSpec(layers=4, fab_profile="jlcpcb_4layer",
                                     inner_copper_weight_oz=1.0))
    assert "drop copper_weight_oz" in p["order_note"]
    assert "impedance_solve" not in p["order_note"]
    [w] = stackup_warnings(p)
    assert "custom stackup" in w


def test_an_explicit_stackup_that_was_solved_is_custom_with_no_entry_to_order():
    base = resolve_stackup(BoardSpec(layers=4, fab_profile="jlcpcb_4layer"))
    p = stackup_provenance(_board(stackup=base))
    assert "order_note" not in p and p["custom_stackup"]["entry"] is None
    assert "changed board.stackup" in stackup_warnings(p)[0]


@pytest.mark.parametrize("board", [
    BoardSpec(layers=4, fab_profile="jlcpcb_4layer"),
    BoardSpec(layers=6, fab_profile="jlcpcb_6layer"),
    _board(impedance_solve="width", targets=[{"net": "RF", "z0": 50}]),
    _board(targets=[USB]),          # pairs only: nothing is back-solved
])
def test_a_published_stackup_keeps_its_note_and_has_no_warning(board):
    p = stackup_provenance(board)
    assert p["modified_by"] == [] and p["published_stackup"] is True
    assert p["order_note"].startswith("select ")
    assert not {"custom_stackup", "asymmetry"} & set(p)
    assert stackup_warnings(p) == []


def test_a_profile_that_names_no_fab_warns_of_the_asymmetry_only():
    p = stackup_provenance(_board("generic_2layer"))
    assert "custom_stackup" not in p
    [w] = stackup_warnings(p)
    assert "not symmetric" in w


def test_symmetric_targets_give_a_symmetric_stackup():
    both = [{**RF_WIDE}, {**RF_WIDE, "net": "RF2", "layer": "B.Cu"}]
    assert stackup_asymmetry(resolve_stackup(_board(targets=both))) is None


def test_validate_against_fab_reports_the_asymmetry():
    rules = [w["rule"] for w in validate_against_fab(_board())["warnings"]]
    assert "stackup symmetry" in rules


# --- the build ------------------------------------------------------------------


def _spec(*targets, **board) -> dict:
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "SOIC-8", "at_mm": [100, 50]},
            {"ref": "J1", "value": "USB", "footprint": "SOIC-8", "at_mm": [120, 50]},
            {"ref": "R1", "value": "1k", "footprint": "0603", "at_mm": [100, 65]},
            {"ref": "R2", "value": "1k", "footprint": "0603", "at_mm": [115, 65]}],
        "nets": [
            {"name": "GND", "nodes": [["U1", "2"], ["J1", "2"]]},
            {"name": "USB_D+", "nodes": [["U1", "3"], ["J1", "3"]]},
            {"name": "USB_D-", "nodes": [["U1", "4"], ["J1", "4"]]},
            {"name": "RF", "nodes": [["R1", "1"], ["R2", "1"]]}],
        "board": {"layers": 4, "fab_profile": "jlcpcb_4layer", "controlled_impedance": True,
                  "origin_mm": [80, 20], "size_mm": [60, 60],
                  "impedance_targets": list(targets), **board}}


def _build(out: Path, *targets, **board) -> tuple[dict, Path]:
    res = build_project(_spec(*targets, **board), str(out), project_name="b",
                        schematic=False, place_board=False)
    return res, out / "b.kicad_pcb"


def test_the_build_warns_that_the_stackup_is_custom_and_lopsided(tmp_path):
    res, _ = _build(tmp_path, RF_WIDE, impedance_solve="height")
    said = [w for w in res["warnings"] if w.startswith("stackup: ")]
    assert len(said) == 2
    assert "custom stackup" in said[0] and "not symmetric" in said[1]
    assert "select" not in res["stackup"]["order_note"]
    json.dumps(res["stackup"])


def test_a_pairs_only_board_writes_the_project_record_it_always_wrote(tmp_path):
    res, pcb = _build(tmp_path, USB, impedance_solve="height")
    assert not [w for w in res["warnings"] if w.startswith("stackup: ")]
    assert res["stackup"]["published_stackup"] is True
    assert "layers unchanged" in res["stackup"]["decision_basis"]
    assert json.loads(pcb.with_suffix(".kicad_pro").read_text())["text_variables"] == {
        "KICAD_MCP_STACKUP_SOURCE": "caller"}


# --- which width the router is given ----------------------------------------------


@pytest.fixture(scope="module")
def board(tmp_path_factory) -> Path:
    return _build(tmp_path_factory.mktemp("k"), USB, {"net": "RF", "z0": 50},
                  impedance_solve="width")[1]


def test_the_builds_pair_geometry_is_found_and_applied(board):
    geo, why = ki.build_geometry(board, 90, ["USB_D*"], differential=True)
    assert why == "" and (geo["width_mm"], geo["gap_mm"]) == (0.138, 0.15)
    options = {"impedance": 90, "track_width": None, "gap": None}
    ki.apply_build_geometry(options, geo)
    assert options == {"impedance": None, "track_width": 0.138, "gap": 0.16}
    # no net list: every pair of the board, which is this one
    assert ki.build_geometry(board, 90, None, differential=True)[0] == geo


@pytest.mark.parametrize(("ohms", "nets", "kw", "why"), [
    (100, ["USB_D*"], {}, "for 90 ohm, not 100"),
    (90, ["USB_D*", "RF"], {}, "no differential target for every net"),
    (90, ["USB_D*"], {"gap_mm": 0.2}, "own track width or gap"),
    (90, ["NOPE*"], {}, "no net of the board"),
])
def test_the_builds_pair_geometry_is_not_used_where_it_does_not_apply(
        board, ohms, nets, kw, why):
    geo, said = ki.build_geometry(board, ohms, nets, differential=True, **kw)
    assert geo is None and why in said


def test_the_builds_single_ended_width_is_matched_on_its_target(board):
    geo, _ = ki.build_geometry(board, 50, ["RF", "GND", "!GN*"], differential=False)
    assert geo["width_mm"] == 0.155 and geo["gap_mm"] is None
    dru = board.with_suffix(".kicad_dru")
    assert set(impedance_rules_for_target(dru, 50)) == {"RF"}
    assert impedance_rules_for_target(dru, 5) == {}
    for ohms, nets in ((60, ["RF"]), (50, ["RF", "GND"]), (50, None)):
        assert ki.build_geometry(board, ohms, nets, differential=False)[0] is None


def test_a_width_solved_for_an_inner_layer_is_not_used_on_every_layer(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text('(kicad_pcb (net 0 "") (net 1 "RF"))')
    pcb.with_suffix(".kicad_dru").write_text(
        '(version 1)\n(rule "z49_9_RF"\n\t(condition "A.NetName == \'RF\'")\n'
        '\t(layer "In1.Cu")\n'
        "\t(constraint track_width (min 0.1mm) (opt 0.1mm) (max 0.1mm)))\n")
    geo, why = ki.build_geometry(pcb, 49.9, ["RF"], differential=False)
    assert geo is None and "In1.Cu only" in why


PLAN = """
Layer        Type         Width(mm)    Width(mil)   Verified Z
F.Cu         Microstrip   0.2095       8.25         90.2 Ω diff
In1.Cu       Stripline    0.2000       7.87         89.9 Ω diff (clamped to min 0.200mm)
In2.Cu       ERROR        -            -            Layer In2.Cu not found in stackup
"""


def test_krts_printed_plan_is_read():
    assert ki.krt_plan(PLAN) == [
        {"layer": "F.Cu", "width_mm": 0.2095, "krt_ohm": 90.2, "clamped": False},
        {"layer": "In1.Cu", "width_mm": 0.2, "krt_ohm": None, "clamped": True}]
    assert ki.krt_plan("no plan here") == []


def test_no_plan_means_no_width_was_solved(board):
    result: dict = {}
    ki.stamp_impedance(result, board, 90, ["USB_D*"], geometry=None, why_not="x",
                       stats={}, differential=True)
    assert result["impedance_model"]["source"] == "none"
    assert "solved no trace width" in result["warnings"][0]
    ki.stamp_impedance(untouched := {}, board, None, None, geometry=None, why_not="",
                       stats={}, differential=True)
    assert untouched == {}


# --- live (real KRT; skips when absent) -------------------------------------------


@pytest.fixture(scope="module")
def krt() -> KiCadRoutingToolsBackend:
    backend = KiCadRoutingToolsBackend()
    ok, reason = backend.available()
    if not ok:
        pytest.skip(f"KRT not available: {reason}")
    return backend


@pytest.mark.parametrize(("route", "nets", "ohms", "width"), [
    (route_diff_pairs, ["USB_D*"], 90, 0.138), (route_length_matched, ["RF"], 50, 0.155)])
def test_live_the_copper_is_the_builds_width(krt, board, tmp_path, route, nets, ohms, width):
    out = route(board, out_pcb=tmp_path / "r.kicad_pcb", nets=nets, impedance_ohms=ohms,
                verify=False, backend=krt, timeout_s=180.0)
    assert out["ok"], out.get("reason")
    rec = out["impedance_model"]
    assert rec["source"] == "build"
    [row] = [r for r in rec["layers"] if r["routed_mm"] > 0]
    assert row["width_mm"] == width and abs(row["error_pct"]) < 2
    assert not [w for w in out.get("warnings") or () if w.startswith("impedance:")]


@pytest.mark.parametrize(("route", "nets", "ohms", "width"), [
    (route_diff_pairs, ["USB_D*"], 100, 0.138), (route_length_matched, ["RF"], 60, 0.155)])
def test_live_krts_own_width_is_recorded_beside_our_reading(
        krt, board, tmp_path, route, nets, ohms, width):
    """The build's rules hold these nets at the widths it solved for 90 and 50 ohm. KRT
    0.25.2 keeps to them, not to the width it solves for the target asked here (#992), so
    the record reads what is on the board. Up to 0.25.0 the pair was at the Default
    class's 0.2 mm and the single line at 0.1328 mm."""
    out = route(board, out_pcb=tmp_path / "r.kicad_pcb", nets=nets, impedance_ohms=ohms,
                verify=False, backend=krt, timeout_s=180.0)
    assert out["ok"], out.get("reason")
    rec = out["impedance_model"]
    assert rec["source"] == "krt" and rec["build_geometry"]["used"] is False
    [row] = [r for r in rec["layers"] if r["routed_mm"] > 0]
    assert row["width_mm"] == width and row["krt_ohm"] is None
    assert [r["width_mm"] for r in rec["layers"]
            if r["layer"] == row["layer"] and r is not row] == [row["solved_mm"]]
    assert row["reads_ohm"] < ohms                    # wider than the target asks
    warned = [w for w in out.get("warnings") or () if w.startswith("impedance:")]
    assert bool(warned) is (abs(row["error_pct"]) > ki.TOLERANCE_PCT)

"""SR-2555 — a differential target on a held (catalog) stackup: width AND gap.

Before, with ``board.impedance_solve: "width"`` a differential
``impedance_targets`` entry was solved for width at the class template's gap
and written whatever came out: 90 ohm on JLC04161H-1080 F.Cu became a
0.112 mm class under JLCPCB's 0.127 mm track floor, a ``gap_mm`` of 0.05 was
solved at 0.05 and then clamped to 0.127 after the solve (a 131 ohm class with
a 90 ohm rule), and a ``width_mm`` on the entry was ignored.

The pass rule (fixed on the issue before any result): on every catalog
stackup, outer and inner layers, 90 and 100 ohm, the solved width / gap read
back through the independent 2-D oracle (``_fd_line_oracle``, under the mask
where the stackup declares one) is within 3 % of target, or the result is a
structured refusal; every solved pair is at or above the fab's track and
clearance floors.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from silkroute.core.analysis.tline import geometry_mask, layer_geometry
from silkroute.core.authoring.board_spec_mask import analysis_stack
from silkroute.core.authoring.diff_pair_held import (
    GAP_GRID_MM,
    GAP_RULE,
    MAX_EVALUATIONS,
    MAX_WIDTH_SOLVES,
    default_gap,
    pair_floors,
    solve_pair,
)

from kicad_mcp import fab_stackup as fs
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.board_spec_fabs import FAB_PROFILES
from kicad_mcp.authoring.board_spec_parse import parse_board_spec
from kicad_mcp.authoring.diff_pair_impedance import diff_targets_from_dru
from kicad_mcp.authoring.stackup_recommend import recommend_stackup
from tests._fd_line_oracle import fd_z0

#: ``(fab profile, layers, catalog entry)`` for every published stackup.
CATALOG = [(key, n, name) for key, prof in FAB_PROFILES.items()
           for n, names in prof.offered_stackups.items() for name in names]
REFUSALS = {"below_width_floor", "below_gap_floor", "outside_model_range", "unreachable"}


def _held(profile: str, layers: int, entry: str | None = None, **board):
    raw = {"layers": layers, "fab_profile": profile, "controlled_impedance": True,
           "impedance_solve": "width", **board}
    if entry:
        raw["fab_stackup"] = entry
    return parse_board_spec(raw, validate_fab=False)


def _geo(board, layer: str = "F.Cu") -> dict:
    return layer_geometry(analysis_stack(board), layer)


def _oracle_zdiff(geo: dict, width: float, gap: float, basis: str) -> float:
    """Zdiff of the pair in the 2-D finite-difference solver: no code shared
    with the model, the mask included where the solve targeted it."""
    t = geo["copper_thickness_mm"]
    if geo["kind"] == "microstrip":
        mask = geometry_mask(geo) if basis == "masked" else None
        kw = {} if mask is None else {"mask": (mask.thickness_mm, mask.eps_r),
                                      "mask_base": mask.over_laminate_mm}
        return 2.0 * fd_z0("microstrip", width, geo["height_mm"], t, geo["eps_r"],
                           gap=gap, **kw)
    (h1, h2), (e1, e2) = geo["heights_mm"], geo["eps_r_sides"]
    return 2.0 * fd_z0("stripline", width, h1, t, e1, h2, e2, gap=gap,
                       embedded="h2" if geo.get("embedded_in") else "h1")


# --- the pass rule ------------------------------------------------------------

@pytest.mark.parametrize(("profile", "layers", "entry"), CATALOG,
                         ids=[c[2] for c in CATALOG])
def test_every_catalog_layer_solves_within_3_pct_of_the_oracle_or_refuses(
        profile, layers, entry):
    board = _held(profile, layers, entry)
    floors = pair_floors(board)
    stack = analysis_stack(board)
    seen: dict[tuple, float] = {}       # B.Cu / In4 mirror F.Cu / In1: one oracle solve
    solved = 0
    for layer in [ly.name for ly in stack if ly.kind == "copper"]:
        geo = layer_geometry(stack, layer)
        for zdiff in (90.0, 100.0):
            got = solve_pair(geo, zdiff, floors, layer=layer)
            where = (entry, layer, zdiff)
            assert got["width_solves"] <= MAX_WIDTH_SOLVES, where
            assert got["evaluations"] <= MAX_EVALUATIONS, where
            if not got["feasible"]:
                assert got["status"] in REFUSALS and got["reason"], where
                assert "width_mm" not in got and got["achieved_ohm"] is None, where
                continue
            solved += 1
            w, g = got["width_mm"], got["gap_mm"]
            assert w >= floors["track_mm"] - 1e-9 and g >= floors["gap_mm"] - 1e-9, where
            assert got["basis"] == ("masked" if geo["kind"] == "microstrip" else "bare_copper")
            key = (w, g, got["basis"], *sorted((k, str(v)) for k, v in geo.items()))
            if key not in seen:
                seen[key] = _oracle_zdiff(geo, w, g, got["basis"])
            assert seen[key] == pytest.approx(zdiff, rel=0.03), (where, w, g, seen[key])
            assert got["achieved_ohm"] == pytest.approx(zdiff, rel=0.02), where
    assert solved, f"{entry}: every layer refused both targets"


# --- the rule -----------------------------------------------------------------

def test_the_default_gap_is_the_clearance_floor_rounded_up_to_the_grid():
    assert GAP_GRID_MM == 0.025
    assert default_gap(0.127) == 0.15 and default_gap(0.1524) == 0.175
    assert default_gap(0.15) == 0.15 and default_gap(0.0889) == 0.1
    board = _held("oshpark_2layer", 2)
    got = solve_pair(_geo(board), 90, pair_floors(board))
    assert (got["gap_mm"], got["gap_source"], got["solved"]) == (
        0.175, "fab_min_clearance", "width")
    assert got["rule"] == GAP_RULE and "clearance" in GAP_RULE


def test_a_callers_gap_is_held_and_the_width_solved():
    board = _held("jlcpcb_4layer", 4, "JLC04161H-7628")
    floors = pair_floors(board)
    wide = solve_pair(_geo(board), 90, floors, gap_mm=0.2)
    tight = solve_pair(_geo(board), 90, floors, gap_mm=0.127)
    assert (wide["gap_mm"], wide["gap_source"], wide["width_source"]) == (
        0.2, "caller", "solved")
    assert tight["gap_mm"] == 0.127 and tight["width_mm"] < wide["width_mm"]
    for got in (wide, tight):
        assert got["status"] == "solved" and got["target_ohm"] == 90.0
        assert abs(got["error_pct"]) < 1.0 and got["basis"] == "masked"


def test_a_width_below_the_floor_widens_a_gap_the_caller_did_not_give():
    """90 ohm on JLC04161H-1080 F.Cu at the 0.15 mm default gap needs 0.112 mm
    (what main wrote, under the 0.127 mm floor); a wider gap couples less, so
    the same Zdiff takes a wider trace."""
    board = _held("jlcpcb_4layer", 4, "JLC04161H-1080")
    got = solve_pair(_geo(board), 90, pair_floors(board))
    assert got["status"] == "solved" and got["gap_source"] == "widened"
    assert got["gap_widened_from_mm"] == 0.15 and got["gap_mm"] == 0.25
    assert 0.127 <= got["width_mm"] == pytest.approx(0.130, abs=0.002)
    # the first grid step that fits: one step tighter needs a sub-floor trace
    one_less = solve_pair(_geo(board), 90, pair_floors(board), gap_mm=0.225)
    assert one_less["status"] == "below_width_floor"


def test_a_callers_gap_is_never_moved_it_is_refused_with_the_closest_pair():
    board = _held("jlcpcb_4layer", 4, "JLC04161H-1080")
    got = solve_pair(_geo(board), 90, pair_floors(board), gap_mm=0.15)
    assert (got["feasible"], got["status"]) == (False, "below_width_floor")
    assert got["required_width_mm"] == pytest.approx(0.112, abs=0.002)
    assert got["fits_at_gap_mm"] == 0.25 and "is not moved" in got["reason"]
    assert got["closest"]["width_mm"] == 0.127 and got["closest"]["gap_mm"] == 0.15
    assert got["closest"]["zdiff_ohm"] == got["zdiff_at_floor_ohm"] < 90
    assert "width_mm" not in got


def test_no_gap_fits_is_a_refusal_with_the_highest_figure_the_floor_reaches():
    board = _held("jlcpcb_4layer", 4, "JLC04161H-1080")
    got = solve_pair(_geo(board), 100, pair_floors(board))
    assert got["status"] == "below_width_floor" and "width_mm" not in got
    assert got["closest"]["width_mm"] == 0.127 and got["closest"]["gap_mm"] > 0.3
    assert got["closest"]["zdiff_ohm"] < 100 and "no gap up to" in got["reason"]


def test_a_gap_under_the_clearance_floor_is_refused_before_anything_is_solved():
    board = _held("jlcpcb_4layer", 4)
    got = solve_pair(_geo(board), 90, pair_floors(board), gap_mm=0.05)
    assert got["status"] == "below_gap_floor" and got["requested_gap_mm"] == 0.05
    assert (got["width_solves"], got["evaluations"]) == (0, 0)


def test_the_board_rule_tightens_the_floors():
    board = _held("jlcpcb_4layer", 4, design_rules={"min_track_width_mm": 0.15,
                                                   "min_clearance_mm": 0.2})
    floors = pair_floors(board)
    assert (floors["track_mm"], floors["gap_mm"]) == (0.15, 0.2)
    assert floors["track_source"].startswith("board.design_rules")
    got = solve_pair(_geo(board), 90, floors)
    assert got["feasible"] and got["width_mm"] >= 0.15 and got["gap_mm"] >= 0.2


def test_a_fixed_width_solves_the_gap():
    board = _held("jlcpcb_4layer", 4, "JLC04161H-7628")
    geo, floors = _geo(board), pair_floors(board)
    got = solve_pair(geo, 100, floors, width_mm=0.2)
    assert (got["status"], got["solved"], got["width_source"], got["gap_source"]) == (
        "solved", "gap", "caller", "solved")
    assert got["width_mm"] == 0.2 and got["gap_mm"] >= floors["gap_mm"]
    assert got["width_solves"] == 0 and got["evaluations"] <= MAX_EVALUATIONS
    assert _oracle_zdiff(geo, 0.2, got["gap_mm"], got["basis"]) == pytest.approx(100, rel=0.03)
    # both given: the gap is held unless the entry says which one to solve
    both = solve_pair(geo, 100, floors, width_mm=0.2, gap_mm=0.15)
    assert both["solved"] == "width" and both["gap_mm"] == 0.15
    said = solve_pair(geo, 100, floors, width_mm=0.2, gap_mm=0.15, solve="gap")
    assert said["solved"] == "gap" and said["gap_mm"] == got["gap_mm"]


def test_the_gap_solve_refuses_at_both_ends_and_under_the_track_floor():
    board = _held("jlcpcb_4layer", 4, "JLC04161H-7628")
    geo, floors = _geo(board), pair_floors(board)
    low = solve_pair(geo, 90, floors, width_mm=0.2)      # 91 ohm at the floor gap
    assert low["status"] == "below_gap_floor" and low["zdiff_at_floor_ohm"] > 90
    assert low["closest"]["gap_mm"] == floors["gap_mm"] and "width_mm" not in low
    high = solve_pair(geo, 150, floors, width_mm=0.2)
    assert high["status"] == "unreachable" and high["closest"]["zdiff_ohm"] < 150
    thin = solve_pair(geo, 100, floors, width_mm=0.1)
    assert thin["status"] == "below_width_floor" and thin["requested_width_mm"] == 0.1


def test_outside_the_model_and_malformed_targets_are_refusals_not_numbers():
    board = _held("jlcpcb_4layer", 4, "JLC04161H-1080")
    geo, floors = _geo(board), pair_floors(board)
    far = solve_pair(geo, 90, floors, gap_mm=3.0)       # s/h = 39, model stops at 20
    assert far["status"] == "outside_model_range" and "s/h" in far["reason"]
    assert solve_pair(None, 90, floors, layer="In9.Cu")["status"] == "no_geometry"
    for bad in ({"solve": "height"}, {"solve": "gap"}, {"gap_mm": -1}, {"width_mm": "x"}):
        assert solve_pair(geo, 90, floors, **bad)["status"] == "invalid_target", bad
    assert solve_pair(geo, None, floors)["status"] == "invalid_target"
    low = solve_pair(geo, 5, floors)        # the solve stops at its 10 mm bracket end
    assert low["status"] == "outside_model_range" and "width_mm" not in low


# --- the build ----------------------------------------------------------------

def _spec(*targets, solve: str | None = "width", **board) -> dict:
    b = {"layers": 4, "fab_profile": "jlcpcb_4layer", "controlled_impedance": True,
         "impedance_targets": list(targets), **board}
    if solve:
        b["impedance_solve"] = solve
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "SOIC-8", "at_mm": [100, 50]},
            {"ref": "J1", "value": "USB", "footprint": "SOIC-8", "at_mm": [120, 50]}],
        "nets": [
            {"name": "GND", "nodes": [["U1", "2"], ["J1", "2"]]},
            {"name": "USB_D+", "nodes": [["U1", "3"], ["J1", "3"]]},
            {"name": "USB_D-", "nodes": [["U1", "4"], ["J1", "4"]]}],
        "board": b}


def _build(tmp_path: Path, spec: dict) -> tuple[dict, dict]:
    res = build_project(spec, str(tmp_path), project_name="b", schematic=False)
    assert res["ok"], res.get("reason")
    pro = json.loads((tmp_path / "b.kicad_pro").read_text())
    return res, {c["name"]: c for c in pro["net_settings"]["classes"]}["DiffPair_USB"]


USB_90 = {"pair": ["USB_D+", "USB_D-"], "zdiff": 90}


def test_a_usb_pair_gets_a_90_ohm_width_and_gap_from_the_chosen_catalog_stackup(tmp_path):
    """The issue's acceptance case, on the stackup JLCPCB builds unasked."""
    res, usb = _build(tmp_path, _spec(USB_90, fab_stackup="JLC04161H-7628"))
    (rec,) = res["diff_pair_impedance"]
    assert (rec["status"], rec["solved"], rec["source"]) == ("solved", "width", "declared")
    assert (rec["width_mm"], rec["gap_mm"]) == (0.236, 0.15)
    assert usb["diff_pair_width"] == usb["track_width"] == 0.236
    assert usb["diff_pair_gap"] == 0.15
    assert rec["target_ohm"] == rec["zdiff_ohm"] == 90.0
    assert rec["achieved_ohm"] == rec["achieved_zdiff_ohm"] == pytest.approx(90, abs=0.2)
    assert rec["basis"] == rec["solved_for"] == "masked" and rec["achieved_bare_ohm"] > 93
    assert (rec["width_floor_mm"], rec["gap_floor_mm"]) == (0.127, 0.127)
    assert rec["rule"] == GAP_RULE and rec["width_solves"] <= MAX_WIDTH_SOLVES
    assert diff_targets_from_dru(tmp_path / "b.kicad_dru") == {"DiffPair_USB": 90.0}
    assert res["controlled_impedance"]["held_stackup"]["entry"] == "JLC04161H-7628"
    # the stackup did not move, and the same row is on the build and in the bundle
    record = fs.stackup_record(tmp_path / "b.kicad_pcb")
    assert record["name"] == "JLC04161H-7628" and record["status"] == "exact"
    (row,) = fs.impedance_table(record)
    assert (row["net_class"], row["kind"], row["layer"], row["width_mm"], row["gap_mm"],
            row["target_ohm"]) == ("DiffPair_USB", "differential", "F.Cu", 0.236, 0.15, 90.0)
    assert row["computed_z_ohm"] == pytest.approx(90, abs=0.2)
    assert row["impedance_basis"] == "masked" and row["nets"] == ["USB_D+", "USB_D-"]
    assert (res.get("pcb") or res)["stackup"]["impedance_table"] == [row]
    note = fs.render_order_note(record, "b")
    line = next(ln for ln in note.splitlines() if ln.strip().startswith("DiffPair_USB  "))
    assert line.split() == ["DiffPair_USB", "F.Cu", "0.2360", "0.1500", "90", "90"]


def test_a_widened_gap_is_written_and_said(tmp_path):
    res, usb = _build(tmp_path, _spec(USB_90, fab_stackup="JLC04161H-1080"))
    (rec,) = res["diff_pair_impedance"]
    assert rec["gap_source"] == "widened" and usb["diff_pair_gap"] == rec["gap_mm"] == 0.25
    assert usb["track_width"] == rec["width_mm"] >= 0.127
    assert any("the gap was widened to 0.25 mm" in w for w in res["warnings"])
    assert not any("NOT clamped" in w for w in res["warnings"])
    dru = (tmp_path / "b.kicad_dru").read_text()
    assert "(constraint diff_pair_gap (opt 0.25mm))" in dru


@pytest.mark.parametrize(("target", "status"), [
    ({**USB_90, "zdiff": 100}, "below_width_floor"),
    ({**USB_90, "gap_mm": 0.05}, "below_gap_floor"),
    ({**USB_90, "gap_mm": 3.0}, "outside_model_range"),
    ({**USB_90, "width_mm": 0.2}, "unreachable"),
])
def test_a_refusal_writes_no_solved_geometry_and_no_rule(tmp_path, target, status):
    res, usb = _build(tmp_path, _spec(target, fab_stackup="JLC04161H-1080"))
    (rec,) = res["diff_pair_impedance"]
    assert (rec["feasible"], rec["status"]) == (False, status) and "width_mm" not in rec
    # the class is the template, exactly as a board with no impedance control has it
    assert (usb["diff_pair_width"], usb["track_width"], usb["diff_pair_gap"]) == (
        0.2, 0.2, 0.15)
    assert diff_targets_from_dru(tmp_path / "b.kicad_dru") == {}
    assert any("is NOT met" in w and status in w and "No width or gap was written" in w
               for w in res["warnings"])
    rows = fs.impedance_table(fs.stackup_record(tmp_path / "b.kicad_pcb"))
    assert [r["target_ohm"] for r in rows] == [None]


def test_a_fixed_width_entry_solves_the_gap_on_the_board(tmp_path):
    res, usb = _build(tmp_path, _spec({**USB_90, "zdiff": 100, "width_mm": 0.2},
                                      fab_stackup="JLC04161H-7628"))
    (rec,) = res["diff_pair_impedance"]
    assert (rec["solved"], rec["width_mm"]) == ("gap", 0.2)
    assert usb["diff_pair_width"] == 0.2 and usb["diff_pair_gap"] == rec["gap_mm"] > 0.15
    assert rec["achieved_ohm"] == pytest.approx(100, abs=0.3)


def test_an_unused_width_is_said(tmp_path):
    res, usb = _build(tmp_path, _spec({**USB_90, "width_mm": 0.3, "gap_mm": 0.15},
                                      fab_stackup="JLC04161H-7628"))
    assert usb["diff_pair_width"] == 0.236
    assert any("width_mm 0.3 is not used" in w for w in res["warnings"])


def test_without_a_declared_target_and_without_the_knob_the_old_solve_runs(tmp_path):
    """Byte identity is measured against a main worktree in the PR; this holds
    the routing: the class default (no entry) and the height solve never reach
    the new code, so their records carry none of its keys."""
    for i, spec in enumerate((_spec(), _spec(USB_90, solve=None),
                              _spec(USB_90, solve="height"))):
        out = tmp_path / str(i)
        out.mkdir()
        res, usb = _build(out, spec)
        (rec,) = res["diff_pair_impedance"]
        assert "solved" not in rec and "status" not in rec and "rule" not in rec
        assert set(rec) >= {"netclass", "zdiff_ohm", "gap_mm", "layer", "source",
                            "kind", "width_mm", "template_width_mm"}
        assert usb["diff_pair_gap"] == 0.15 and usb["diff_pair_width"] == rec["width_mm"]


# --- recommend_stackup --------------------------------------------------------

def test_recommend_stackup_solves_the_pair_on_every_candidate():
    spec = _spec(USB_90)
    res = recommend_stackup(spec)
    assert res["ok"] and res["not_evaluated"] == []
    assert res["derived"]["differential_targets"] == [USB_90]
    for cand in res["candidates"]:
        chk = cand["checks"]["impedance"]
        (row,) = chk["differential_targets"]
        board = _held(cand["fab_profile"], cand["layers"], cand["name"])
        direct = solve_pair(_geo(board), 90, pair_floors(board))
        assert row["status"] == direct["status"] and row["target"] == "USB_D+/USB_D-"
        assert row.get("width_mm") == direct.get("width_mm")
        assert row.get("gap_mm") == direct.get("gap_mm")
        assert chk["status"] == ("met" if direct["feasible"] else "not_met")
        assert cand["checks"]["impedance_control"]["status"] != "not_applicable"
        if direct["feasible"]:
            assert f"{row['width_mm']:g} mm / {row['gap_mm']:g} mm gap" in chk["detail"]
    by_name = {c["name"]: c["checks"]["impedance"]["differential_targets"][0]
               for c in res["candidates"]}
    assert (by_name["JLC04161H-7628"]["width_mm"], by_name["JLC04161H-7628"]["gap_mm"]) == (
        0.236, 0.15)
    assert by_name["JLC04161H-1080"]["gap_source"] == "widened"
    assert by_name["JLC-2L-1.6"]["width_mm"] > 0.4


def test_recommend_stackup_ranks_a_refused_pair_below_a_solved_one():
    res = recommend_stackup(_spec({**USB_90, "zdiff": 100}))
    refused = [c for c in res["candidates"]
               if c["checks"]["impedance"]["status"] == "not_met"]
    solved = [c for c in res["candidates"] if c["checks"]["impedance"]["status"] == "met"]
    assert {c["name"] for c in refused} >= {"JLC04161H-1080", "JLC06161H-1080"}
    for c in refused:
        (row,) = c["checks"]["impedance"]["differential_targets"]
        assert row["status"] == "below_width_floor" and row["closest"]["zdiff_ohm"] < 100
        assert any(s.startswith("impedance: ") and "below_width_floor" in s
                   for s in c["does_not_satisfy"])
    assert solved and max(c["rank"] for c in solved) < min(c["rank"] for c in refused)


# --- the fab bundle, through the MCP server (kicad-cli) -------------------------

def _call(tool: str, args: dict) -> dict:
    from kicad_mcp.server import mcp
    res = asyncio.run(mcp.call_tool(tool, args))
    return res[1] if isinstance(res, tuple) else json.loads(res[0].text)


def test_the_fab_bundle_states_the_pair_in_its_impedance_table(tmp_path):
    from kicad_mcp.cli import KiCadCli
    try:
        KiCadCli()
    except Exception as exc:
        pytest.skip(f"kicad-cli unavailable: {exc}")
    picked = next(c for c in _call("recommend_stackup", {"spec": _spec(USB_90)})["candidates"]
                  if c["name"] == "JLC04161H-7628")
    spec = _spec(USB_90)
    spec["board"].update(picked["spec_patch"]["board"])
    built = _call("build_project", {"spec": spec, "out_dir": str(tmp_path / "proj"),
                                    "project_name": "usb"})
    assert built["ok"], built.get("reason")
    res = _call("export_fab_package", {
        "project": str(tmp_path / "proj" / "usb.kicad_pro"),
        "out_dir": str(tmp_path / "fab"), "include_3d": False})
    manifest = json.loads(Path(res["manifest_path"]).read_text())
    st = manifest["stackup"]
    assert (st["name"], st["source"]) == ("JLC04161H-7628", "recommended")
    (row,) = st["impedance_table"]
    assert (row["net_class"], row["kind"], row["width_mm"], row["gap_mm"],
            row["target_ohm"]) == ("DiffPair_USB", "differential", 0.236, 0.15, 90.0)
    assert row["computed_z_ohm"] == pytest.approx(90, abs=0.2)
    note = " ".join((tmp_path / "fab" / "STACKUP_ORDER_NOTE.txt").read_text().split())
    assert ("DiffPair_USB (differential): target 90 ohm, layer F.Cu, width 0.236 mm, "
            "gap 0.15 mm") in note

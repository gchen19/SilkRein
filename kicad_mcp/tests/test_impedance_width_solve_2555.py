"""SR-2555 — ``board.impedance_solve: "width"``: hold the fab's stackup, solve the width.

The oracle is NOT the model that did the solving. ``_fd_z0`` is a 2-D
finite-difference Laplace solver (capacitance with and without the dielectric,
``tests/_fd_line_oracle.py``), itself held to the exact Cohn stripline; the
microstrip model is also compared with the openEMS line impedances recorded in
``design/data``.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from kicad_mcp.analysis.impedance import SolderMask, _ellipk, parse_stackup
from kicad_mcp.analysis.layout_rules import impedance_width_rules_from_board
from kicad_mcp.analysis.single_ended_line import (
    ACCURACY_PCT,
    MICROSTRIP_MODEL,
    STRIPLINE_MODEL,
    LineGeometry,
    microstrip_z0_hj,
)
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.board_spec import (
    FAB_PROFILES,
    parse_board_spec,
    resolve_stackup,
    solve_impedance_stackup,
    validate_against_fab,
)
from kicad_mcp.authoring.fab_stackup_catalog import get_stackup
from tests._fd_line_oracle import fd_z0

REPO = Path(__file__).resolve().parents[2]


# --- the oracle ------------------------------------------------------------

def _fd_z0(geo: LineGeometry, w: float, n: int = 6) -> float:
    """The 2-D solver on ``geo`` — under its declared mask on an outer layer,
    embedded where it says on an inner one (SR-3120)."""
    if geo.kind == "microstrip" and geo.mask is not None:
        return fd_z0("microstrip", w, geo.h1_mm, geo.copper_mm, geo.eps_r1, n=n,
                     mask=(geo.mask.thickness_mm, geo.mask.eps_r),
                     mask_base=geo.mask.over_laminate_mm)
    return fd_z0(geo.kind, w, geo.h1_mm, geo.copper_mm, geo.eps_r1,
                 geo.h2_mm, geo.eps_r2, n=n, embedded="h2" if geo.embedded_in else "h1")


def test_the_oracle_matches_exact_cohn_stripline():
    """Zero-thickness centred strip: 30*pi*K(k)/K(k'), exact."""
    k = 1.0 / math.cosh(math.pi * 0.4 / 2)
    exact = 30 * math.pi * _ellipk(k) / _ellipk(math.sqrt(1 - k * k))
    geo = LineGeometry("stripline", 0.4995, 1.0, 0.001, (), 0.4995, 1.0)
    assert _fd_z0(geo, 0.4) == pytest.approx(exact, rel=0.008)


# --- the models over their stated range ------------------------------------

@pytest.mark.parametrize(("h", "t", "er", "w_over_h"), [
    (0.0764, 0.07, 3.2, 1), (0.0764, 0.035, 4.5, 3), (0.2, 0.035, 4.5, 0.5),
    (0.2, 0.0152, 10.2, 1), (0.2, 0.07, 2.0, 0.5), (1.5, 0.035, 4.5, 0.1),
    (1.5, 0.035, 2.0, 10), (0.1, 0.1, 4.2, 1), (0.1, 0.1, 10.2, 1)])
def test_microstrip_model_against_the_2d_solver(h, t, er, w_over_h):
    geo = LineGeometry("microstrip", h, er, t, ())
    got = geo.z0(w_over_h * h)
    assert got == pytest.approx(_fd_z0(geo, w_over_h * h),
                                rel=ACCURACY_PCT[MICROSTRIP_MODEL] / 100)


@pytest.mark.parametrize(("h1", "ratio", "t", "e1", "e2", "w"), [
    (0.1, 1.0, 0.0152, 4.2, 4.2, 0.2), (0.2, 1.5, 0.035, 4.4, 4.4, 0.127),
    (0.1, 2.0, 0.0152, 4.2, 4.6, 0.09), (0.2, 2.0, 0.035, 3.8, 4.6, 0.3),
    (0.4, 2.0, 0.0152, 4.4, 4.6, 0.09), (0.1, 1.0, 0.05, 4.2, 4.2, 0.5),
    (0.1, 2.0, 0.0152, 2.0, 2.0, 0.5), (0.1, 2.0, 0.0152, 10.2, 10.2, 0.09)])
def test_stripline_model_against_the_2d_solver(h1, ratio, t, e1, e2, w):
    geo = LineGeometry("stripline", h1, e1, t, (), h1 * ratio, e2)
    assert geo.z0(w) == pytest.approx(_fd_z0(geo, w, n=8),
                                      rel=ACCURACY_PCT[STRIPLINE_MODEL] / 100)


def test_microstrip_model_against_recorded_openems_lines():
    """Full-wave line impedances already in the repo (w = h = 0.2 mm, 35 um,
    five dielectric constants), measured for another purpose."""
    data = json.loads((REPO / "design/data/openems_xtalk_epsr_2026-07-28.json").read_text())
    seen = 0
    for p in data["points"].values():
        g = p["geometry"]
        if g["kind"] != "microstrip":
            continue
        z = microstrip_z0_hj(g["width_mm"], g["h_mm"], 0.035, g["eps_r"])
        assert z == pytest.approx(p["line"]["z0_ohm"], rel=0.035)
        seen += 1
    assert seen >= 5


def test_stripline_model_is_exact_cohn_at_vanishing_thickness():
    """b = 0.4 mm, w = 0.2 mm, a 0.1 um trace: the exact
    zero-thickness line, less the 0.1 % a 0.1 um trace takes off it."""
    k = 1.0 / math.cosh(math.pi * 0.25)
    exact = 30 * math.pi / math.sqrt(4.4) * _ellipk(k) / _ellipk(math.sqrt(1 - k * k))
    geo = LineGeometry("stripline", 0.19995, 4.4, 0.0001, (), 0.19995, 4.4)
    assert geo.z0(0.2) == pytest.approx(exact, rel=0.005)


# --- the solve --------------------------------------------------------------

def _board(targets, **kw):
    return parse_board_spec({
        "layers": 4, "fab_profile": "jlcpcb_4layer", "controlled_impedance": True,
        "impedance_solve": "width", "impedance_targets": targets, **kw})


def _solve(targets, **kw):
    return solve_impedance_stackup(_board(targets, **kw))


CATALOG = sorted({(prof.key, n, name) for prof in FAB_PROFILES.values()
                  for n, names in prof.offered_stackups.items() for name in names})


@pytest.mark.parametrize(("profile", "layers", "name"), CATALOG)
def test_every_catalog_layer_is_met_or_refused(profile, layers, name):
    """50 ohm on each distinct layer: a solved width is 50 ohm in the 2-D solver
    too and at or above the floor; anything else carries no width at all."""
    copper = [ly.name for ly in get_stackup(name).to_layers() if ly.kind == "copper"]
    half = copper[:layers // 2]
    r = _solve([{"net": ly, "z0": 50, "layer": ly} for ly in half],
               layers=layers, fab_profile=profile, fab_stackup=name)
    assert r["held_stackup"]["published"] and r["held_stackup"]["entry"] == name
    by = {t["layer"]: t for t in r["targets"]}
    # SR-3120: the catalog declares each fab's mask, so F.Cu is solved under it.
    # On the two 1080 stackups (0.0764 mm prepreg) that takes 50 ohm from 0.135
    # mm to 0.117 mm, under JLCPCB's 0.127 mm floor: the highest the layer
    # reaches is 48.1 ohm.
    thin = name.endswith("-1080")
    assert by["F.Cu"]["feasible"] == (not thin)
    assert by["F.Cu"].get("solved_for", "masked") == "masked"
    if thin:
        assert by["F.Cu"]["status"] == "below_width_floor"
        assert by["F.Cu"]["required_width_mm"] == pytest.approx(0.117, abs=0.002)
        assert by["F.Cu"]["z0_at_floor_ohm"] == pytest.approx(48.1, abs=0.3)
    for t in r["targets"]:
        if not t["feasible"]:
            assert t["width_mm"] is None and t["achieved_z0_ohm"] is None and not t["ok"]
            assert t["status"] in ("outside_model_range", "below_width_floor")
            continue
        g = t["geometry"]
        geo = (LineGeometry("microstrip", g["height_mm"], g["eps_r"], g["copper_mm"], (),
                            mask=SolderMask(**g["mask"]) if "mask" in g else None)
               if t["kind"] == "microstrip" else
               LineGeometry("stripline", g["heights_mm"][0], g["eps_r"][0], g["copper_mm"],
                            (), g["heights_mm"][1], g["eps_r"][1],
                            embedded_in=g["reference_layers"].index(g["embedded_in"])))
        assert t["width_mm"] >= t["width_floor_mm"]
        assert _fd_z0(geo, t["width_mm"]) == pytest.approx(50.0, rel=0.03)
        assert t["achieved_z0_ohm"] == pytest.approx(50.0, abs=0.2)


def test_bottom_layer_mirrors_the_top():
    r = _solve([{"net": "A", "z0": 50}, {"net": "B", "z0": 50, "layer": "B.Cu"}])
    a, b = r["targets"]
    assert a["width_mm"] == b["width_mm"]
    assert (a["geometry"]["reference_layers"], b["geometry"]["reference_layers"]) == (
        ["In1.Cu"], ["In2.Cu"])


def test_inner_layer_is_solved_where_the_cavity_allows():
    r = _solve([{"net": "S", "z0": 50, "layer": "In1.Cu"}], layers=6,
               fab_profile="jlcpcb_6layer", fab_stackup="JLC06161H-2116")
    t = r["targets"][0]
    assert t["kind"] == "stripline" and t["model"]["name"] == STRIPLINE_MODEL
    assert t["width_mm"] == pytest.approx(0.214, abs=0.002)
    assert t["geometry"]["reference_layers"] == ["F.Cu", "In2.Cu"]


def test_offset_inner_cavity_is_solved_where_the_trace_is():
    """A 12.7:1 cavity. Refused until SR-3037 (the stripline model stopped at
    2:1); a centred stripline gives a 0.5+ mm trace here that is about 20 ohm
    in the 2-D solver. ``test_every_catalog_layer_is_met_or_refused`` holds the
    solved width to that solver."""
    r = _solve([{"net": "S", "z0": 50, "layer": "In1.Cu"}], fab_stackup="JLC04161H-3313")
    t = r["targets"][0]
    assert (t["status"], t["width_mm"], r["feasible"]) == ("solved", 0.13, True)
    assert t["model"]["name"] == STRIPLINE_MODEL == "offset_stripline_bem"
    assert t["model"]["here"]["h_max/h_min"] == pytest.approx(12.73, abs=0.01)
    assert t["geometry"]["heights_mm"] == [0.0994, 1.265]


def test_a_cavity_beyond_the_validated_range_is_refused():
    stack = [{"name": "F.Cu", "kind": "copper", "thickness_mm": 0.035},
             {"name": "pp1", "kind": "dielectric", "thickness_mm": 0.05, "epsilon_r": 4.1},
             {"name": "In1.Cu", "kind": "copper", "thickness_mm": 0.0152},
             {"name": "core", "kind": "dielectric", "thickness_mm": 1.35, "epsilon_r": 4.6},
             {"name": "In2.Cu", "kind": "copper", "thickness_mm": 0.0152},
             {"name": "pp2", "kind": "dielectric", "thickness_mm": 0.05, "epsilon_r": 4.1},
             {"name": "B.Cu", "kind": "copper", "thickness_mm": 0.035}]
    r = _solve([{"net": "S", "z0": 50, "layer": "In1.Cu"}], stackup=stack)
    t = r["targets"][0]
    assert (t["status"], t["width_mm"], r["feasible"]) == ("outside_model_range", None, False)
    assert "h_max/h_min = 27" in t["reason"]


def test_below_the_floor_is_infeasible_and_says_what_is_reachable():
    r = _solve([{"net": "RF", "z0": 75, "width_mm": 0.2}], fab_stackup="JLC04161H-3313")
    t = r["targets"][0]
    assert t["status"] == "below_width_floor" and not r["feasible"]
    assert t["width_mm"] is None and t["achieved_z0_ohm"] is None
    assert t["required_width_mm"] < t["width_floor_mm"] == 0.127
    assert 50 < t["z0_at_floor_ohm"] < 75
    assert any("NOT met" in w for w in r["warnings"])


def test_a_board_rule_can_raise_the_floor():
    base = {"fab_stackup": "JLC04161H-3313"}
    assert _solve([{"net": "RF", "z0": 50}], **base)["feasible"]
    t = _solve([{"net": "RF", "z0": 50}], **base,
               design_rules={"min_track_width_mm": 0.2})["targets"][0]
    assert t["status"] == "below_width_floor" and t["width_floor_mm"] == 0.2
    assert t["width_floor_source"] == "board.design_rules.min_track_width_mm"


@pytest.mark.parametrize(("targets", "status"), [
    ([{"net": "X"}], "invalid_target"), ([{"net": "X", "z0": -5}], "invalid_target"),
    ([{"net": "X", "z0": "abc"}], "invalid_target"),
    ([{"net": "X", "z0": 50, "layer": "In9.Cu"}], "no_geometry"),
    ([{"net": "X", "z0": 3}], "outside_model_range"),
    ([{"net": "X", "z0": 0.01}], "unreachable"),
    ([{"net": "X", "z0": 50}, {"net": "X", "z0": 45}], "duplicate_net")])
def test_targets_that_cannot_be_solved(targets, status):
    r = _solve(targets)
    assert r["targets"][-1]["status"] == status and not r["feasible"]
    assert r["targets"][-1]["width_mm"] is None


def test_the_record_carries_model_range_and_what_other_tools_will_read():
    # (JLC04161H-1080 until SR-3120: under JLCPCB's mask 50 ohm is below its floor)
    r = _solve([{"net": "RF", "z0": 50}], fab_stackup="JLC04161H-2116")
    t = r["targets"][0]
    assert t["model"]["name"] == MICROSTRIP_MODEL
    assert t["model"]["valid_for"]["w/h"] == [0.03, 40.0]
    assert any("solder mask" in s for s in t["model"]["not_modelled"])
    # SR-3037: the readers use the solve's model (they read 43.8 ohm before, and
    # the record warned about it)
    assert t["analysis_z0_ohm"] == pytest.approx(t["achieved_z0_ohm"], abs=0.011)
    assert not any("will read" in w for w in r["warnings"])
    json.dumps({k: v for k, v in r.items() if k != "stackup"})


def test_unpublished_stackup_is_named():
    r = _solve([{"net": "RF", "z0": 50}], layers=2, fab_profile="generic_2layer")
    assert not r["held_stackup"]["published"]
    assert any("not one generic_2layer publishes" in w for w in r["warnings"])


def test_knob_is_validated():
    with pytest.raises(ValueError, match="impedance_solve must be one of"):
        parse_board_spec({"layers": 2, "impedance_solve": "both"})
    with pytest.raises(ValueError, match=r"needs board\.controlled_impedance"):
        parse_board_spec({"layers": 2, "impedance_solve": "width"})


# --- the build --------------------------------------------------------------

def _spec(targets, **board):
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "0603", "at_mm": [100, 50]},
            {"ref": "J1", "value": "RF", "footprint": "0603", "at_mm": [110, 50]}],
        "nets": [{"name": "RF_FEED", "nodes": [["U1", "1"], ["J1", "1"]]},
                 {"name": "GND", "nodes": [["U1", "2"], ["J1", "2"]]}],
        "board": {"layers": 4, "fab_profile": "jlcpcb_4layer", "controlled_impedance": True,
                  "impedance_targets": targets, **board}}


def _build(tmp_path, targets, **board):
    return build_project(_spec(targets, **board), tmp_path, project_name="w",
                         schematic=False)


def _classes(tmp_path):
    ns = json.loads((tmp_path / "w.kicad_pro").read_text())["net_settings"]
    return {c["name"]: c for c in ns["classes"]}


def test_build_holds_the_catalog_stackup_and_writes_the_width(tmp_path):
    r = _build(tmp_path, [{"net": "RF_FEED", "z0": 50, "width_mm": 0.3}],
               impedance_solve="width")
    t = r["controlled_impedance"]["targets"][0]
    # 0.175 mm bare copper (SR-3037); 0.155 mm under the mask JLCPCB publishes (SR-3120)
    assert t["width_mm"] == pytest.approx(0.155, abs=0.002) and t["solved_for"] == "masked"
    assert _classes(tmp_path)["Z50_RF_FEED"]["track_width"] == t["width_mm"]
    dru = (tmp_path / "w.kicad_dru").read_text()
    assert f"(opt {t['width_mm']:.4g}mm) (max {t['width_mm']:.4g}mm)" in dru
    heights = [(ly.name, ly.thickness_mm) for ly in parse_stackup(tmp_path / "w.kicad_pcb")
               if ly.kind != "copper"]
    want = [(ly.name, ly.thickness_mm) for ly in get_stackup("JLC04161H-3313").to_layers()
            if ly.kind != "copper"]
    assert heights == want
    assert r["stackup"]["published_stackup"] is True
    assert r["stackup"]["modified_by"] == []
    assert any("width_mm 0.3 is not used" in w for w in r["warnings"])


def test_the_fab_bundle_names_the_held_stackup(tmp_path):
    from kicad_mcp.fab_stackup import stackup_record
    _build(tmp_path, [{"net": "RF_FEED", "z0": 50}], impedance_solve="width")
    rec = stackup_record(tmp_path / "w.kicad_pcb")
    assert rec["determined"] and rec["name"] == "JLC04161H-3313"


def test_an_unmet_target_writes_no_class_and_no_rule(tmp_path):
    """Not even at the width the entry declared (0.2 mm is not 75 ohm)."""
    r = _build(tmp_path, [{"net": "RF_FEED", "z0": 75, "width_mm": 0.2}],
               impedance_solve="width")
    assert r["controlled_impedance"]["feasible"] is False
    assert not [c for c in _classes(tmp_path) if c.startswith("Z75")]
    dru = tmp_path / "w.kicad_dru"
    assert not dru.is_file() or "RF_FEED" not in dru.read_text()
    assert any("NOT met" in w for w in r["warnings"])


def test_validate_against_fab_warns_about_an_unmet_target():
    rep = validate_against_fab(_board([{"net": "RF", "z0": 75}]))
    hits = [w for w in rep["warnings"] if w["rule"] == "impedance width"]
    assert len(hits) == 1 and hits[0]["status"] == "below_width_floor"


def test_differential_entries_keep_their_own_solve_on_the_held_stackup():
    board = _board([{"net": "RF", "z0": 50}, {"netclass": "DiffPair_USB", "zdiff": 90}])
    r = solve_impedance_stackup(board)
    assert [t["net"] for t in r["targets"]] == ["RF"]
    assert [ly.thickness_mm for ly in resolve_stackup(board)] == [
        ly.thickness_mm for ly in get_stackup("JLC04161H-3313").to_layers()]
    assert [x.net for x in impedance_width_rules_from_board(board, r)] == ["RF"]


def test_the_height_solve_is_there_on_request_and_unset_is_the_width_solve(tmp_path):
    """#831: ``"height"`` still moves the prepreg and nothing of the width report
    reaches it; unset and ``"width"`` write the same files."""
    tgt = [{"net": "RF_FEED", "z0": 50, "width_mm": 0.2}]
    a, b = tmp_path / "a", tmp_path / "b"
    r = _build(tmp_path / "h", tgt, impedance_solve="height")
    _build(a, tgt)
    _build(b, tgt, impedance_solve="width")
    assert "solve" not in r["controlled_impedance"]
    # 0.1124 mm for 50 ohm at 0.2 mm (SR-3037; IPC-2141A said 0.127 mm)
    assert r["controlled_impedance"]["targets"][0]["solved_height_mm"] > 0.11
    for ext in ("kicad_pcb", "kicad_pro", "kicad_dru"):
        assert (a / f"w.{ext}").read_bytes() == (b / f"w.{ext}").read_bytes(), ext

"""#832 — a new JLCPCB board is built to the figures JLCPCB publishes.

``kicad-cli pcb drc`` is the oracle where a rule is what changed; a board on any
other manufacturer's profile gets the same files as before.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from silkrein.core.authoring.board_spec import board_design_rules, parse_board_spec
from silkrein.core.authoring.board_spec_fabs import FAB_PROFILES, get_fab_profile
from silkrein.core.authoring.component_hole_rule import (
    PITCH_RULE,
    RING_RULE,
    TRACK_RULE,
    component_hole_minimum,
    merge_component_hole_rules,
    thin_ring_parts,
    thin_ring_warnings,
)
from silkrein.core.authoring.fab_capabilities import published
from silkrein.parts.authoring.library_footprint import resolve_library_footprint_path

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.cli import KiCadCli

RIGID = ("jlcpcb_2layer", "jlcpcb_4layer", "jlcpcb_6layer", "jlcpcb_multilayer")
#: every rigid board with component holes; the HDI one took the figures with #970
HOLES = (*RIGID, "jlcpcb_hdi_6layer")
OTHERS = [k for k in FAB_PROFILES if not k.startswith("jlcpcb_") and k != "flex_2layer"]
_HEADER_127 = "Connector_PinHeader_1.27mm:PinHeader_1x04_P1.27mm_Vertical"
_HEADER_254 = "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"
_QFN = "Package_DFN_QFN:QFN-24-1EP_4x4mm_P0.5mm_EP2.7x2.7mm_ThermalVias"


def _stock() -> bool:
    try:
        KiCadCli()
        return all(resolve_library_footprint_path(f) for f in (_HEADER_127, _HEADER_254, _QFN))
    except Exception:
        return False


_needs_stock = pytest.mark.skipif(not _stock(), reason="KiCad stock libraries / kicad-cli "
                                                       "not installed")


def _board(key: str, layers: int | None = None, **rules):
    raw = {"layers": layers or FAB_PROFILES[key].supported_layers[0], "fab_profile": key}
    return parse_board_spec({**raw, "design_rules": rules} if rules else raw)


def _part(ref: str, footprint: str, at: list[float]) -> dict:
    return {"ref": ref, "value": ref, "footprint": footprint, "pcb_at_mm": at,
            "symbol": "Connector_Generic:Conn_01x04"}


def _build(tmp_path: Path, key: str, *parts: dict, layers: int = 2, **options) -> tuple[Path, dict]:
    spec = {"board": {"layers": layers, "fab_profile": key, "size_mm": [40, 30]},
            "parts": list(parts),
            "nets": [{"name": "SIG", "nodes": [[p["ref"], "1"] for p in parts]}]}
    res = pb.build_project(spec, tmp_path, project_name="b", schematic=False,
                           place_board=False, **options)
    assert res["ok"], res.get("reason")
    return Path(res["files"]["pcb"]), res


def _errors(pcb: Path, kind: str, severities=("error",)) -> list[str]:
    report = KiCadCli().drc(pcb, report_path=pcb.with_name("drc.json"),
                            schematic_parity=False).report
    return [v["description"] + " " + v["items"][0]["description"] for v in report["violations"]
            if v["type"] == kind and v["severity"] in severities]


# --- 1. the copper ring round a component hole ---------------------------------------

def test_the_ring_round_a_component_hole_is_the_published_one():
    want = {"jlcpcb_2layer": 0.18, "jlcpcb_4layer": 0.15, "jlcpcb_6layer": 0.15,
            "jlcpcb_multilayer": 0.15, "jlcpcb_hdi_6layer": 0.15, "flex_2layer": 0.18}
    got = {k: component_hole_minimum(RING_RULE, _board(k)) for k in FAB_PROFILES}
    assert {k: v for k, v in got.items() if v is not None} == want
    for key, value in want.items():
        assert published(get_fab_profile(key), "min_pth_annular_ring_mm") == value
    # a via keeps the rule it had, which the default via (ring 0.15) passes
    assert board_design_rules(_board("jlcpcb_2layer"))["min_via_annular_width"] == 0.13
    # a spec's own number is for every ring
    own = _board("jlcpcb_2layer", min_annular_ring_mm=0.2)
    assert component_hole_minimum(RING_RULE, own) is None
    assert component_hole_minimum(RING_RULE, None) is None


@pytest.mark.parametrize("key", OTHERS)
def test_no_other_manufacturer_gets_a_rule(key, tmp_path):
    dru = tmp_path / "b.kicad_dru"
    assert merge_component_hole_rules(dru, _board(key)) is None
    assert not dru.exists()


def test_the_rules_follow_the_profile_and_leave_the_users_alone(tmp_path):
    dru = tmp_path / "b.kicad_dru"
    mine = '(version 1)\n(rule "mine"\n\t(constraint clearance (min 0.3mm)))\n'
    dru.write_text(mine)
    first = merge_component_hole_rules(dru, _board("jlcpcb_2layer"))["rules"]
    assert first["pad_hole_to_track"] == {"min_mm": 0.28, "action": "appended"}
    assert first["pad_annular_ring"] == {"min_mm": 0.18, "action": "appended"}
    assert dru.read_text().startswith(mine)
    four = merge_component_hole_rules(dru, _board("jlcpcb_4layer"))["rules"]
    assert four["pad_annular_ring"] == {"min_mm": 0.15, "action": "rewritten"}
    assert merge_component_hole_rules(dru, _board("generic_2layer")) is None
    assert dru.read_text() == mine


def _pad(num: str, kind: str, shape: str, at: str, size: str, drill: str = "") -> str:
    return (f'(pad "{num}" {kind} {shape} (at {at}) (size {size}) '
            f'{f"(drill {drill}) " if drill else ""}(layers "*.Cu"))')


def test_which_pads_count_as_thin():
    def thin(*pads: str) -> list[tuple[float, int]]:
        text = ('(footprint "x:y" (layer "F.Cu") (at 10 10 90)\n\t(property "Reference" "J1" '
                '(at 0 0 0))\n\t' + "\n\t".join(pads) + "\n)\n")
        return [(p["ring_mm"], p["count"]) for p in thin_ring_parts(text, 0.18)]
    hole = _pad("1", "thru_hole", "circle", "0 0 90", "1 1", "0.65")
    assert thin(hole, hole) == [(0.175, 2)]
    assert thin(_pad("1", "thru_hole", "circle", "0 0", "1.01 1.01", "0.65")) == []
    # an oval slot is measured on both axes, and an off-centre drill on its near side
    assert thin(_pad("1", "thru_hole", "oval", "0 0", "1 2", "oval 0.6 1.7")) == [(0.15, 1)]
    aside = _pad("1", "thru_hole", "rect", "0 0", "1.1 1.1", "0.6 (offset 0.1 0)")
    assert thin(aside) == [(0.15, 1)]
    # a via drawn as a pad is not a component hole; another pad's copper counts
    assert thin(_pad("1", "thru_hole", "circle", "0 0", "0.5 0.5", "0.2")) == []
    land = _pad("1", "smd", "rect", "0.5 0 90", "2 1.2")
    assert thin(hole, land) == [(0.175, 1)]       # turned with the part: too short in x
    assert thin(hole, _pad("1", "smd", "rect", "0.5 0 180", "1.2 2.4")) == []
    assert thin(hole, _pad("2", "smd", "rect", "0 0 90", "3 3")) == [(0.175, 1)]


@_needs_stock
def test_kicad_holds_a_component_hole_to_it_and_not_a_thermal_via(tmp_path):
    parts = (_part("J1", _HEADER_127, [8, 8]), _part("J2", _HEADER_254, [18, 8]),
             _part("U1", _QFN, [28, 15]))
    pcb, res = _build(tmp_path / "two", "jlcpcb_2layer", *parts)
    errors = _errors(pcb, "annular_width")
    assert len(errors) == 4 and all("of J1" in e and "0.1800 mm; actual 0.1750" in e
                                    for e in errors)
    (said,) = [w for w in res["warnings"] if "copper ring" in w]
    assert said.startswith(f"J1 ({_HEADER_127}): 4 plated pad(s)") and "0.01 mm larger" in said
    pcb, res = _build(tmp_path / "four", "jlcpcb_4layer", *parts, layers=4)
    assert _errors(pcb, "annular_width") == []
    assert not [w for w in res.get("warnings", []) if "copper ring" in w]


# --- 2. a component hole to a track --------------------------------------------------

def test_a_component_hole_keeps_the_published_distance_to_a_track():
    got = {k: component_hole_minimum(TRACK_RULE, _board(k)) for k in FAB_PROFILES}
    assert {k: v for k, v in got.items() if v is not None} == dict.fromkeys(HOLES, 0.28)
    assert all(published(get_fab_profile(k), "min_pth_hole_to_track_mm") == 0.28 for k in HOLES)
    # every other hole keeps the board's rule, which the router reads
    assert board_design_rules(_board("jlcpcb_2layer"))["min_hole_clearance"] == 0.25
    own = _board("jlcpcb_2layer", min_hole_clearance_mm=0.25)
    assert component_hole_minimum(TRACK_RULE, own) is None
    assert component_hole_minimum(RING_RULE, own) == 0.18


@_needs_stock
def test_kicad_holds_a_track_to_it_and_a_via_to_its_own(tmp_path):
    """Tracks 0.27 mm from a 1.0 mm hole and from a via's hole, over the bare board."""
    pcb, _ = _build(tmp_path, "jlcpcb_2layer", _part("J1", _HEADER_254, [18, 8]))
    text = pcb.read_text()
    i = text.index('(pad "4" thru_hole circle')
    j = text.index("(size 1.7 1.7)", i)           # a thin land, so the hole is what is near
    text = text[:j] + "(size 1.02 1.02)" + text[j + len("(size 1.7 1.7)"):]
    x, y = 18, 8 + 3 * 2.54
    copper = "".join(
        f'(segment (start {a:.4f} {b - 1:.4f}) (end {a:.4f} {b + 1:.4f}) (width 0.2) '
        f'(layer "B.Cu") (net 1))'
        for a, b in ((x + 0.5 + 0.27 + 0.1, y), (30.15 + 0.27 + 0.1, 20)))
    copper += '(via (at 30 20) (size 0.31) (drill 0.3) (layers "F.Cu" "B.Cu") (net 0))'
    pcb.write_text(text[:text.rstrip().rfind(")")] + copper + ")\n")
    (error,) = _errors(pcb, "hole_clearance")
    assert "pad_hole_to_track" in error and "0.2800 mm; actual 0.2700" in error


@_needs_stock
def test_a_generated_project_file_has_the_rule_too(tmp_path):
    from silkrein.authoring.project_file import ensure_project_file
    pcb, _ = _build(tmp_path, "jlcpcb_2layer", _part("J1", _HEADER_127, [8, 8]))
    for ext in (".kicad_pro", ".kicad_dru"):
        pcb.with_suffix(ext).unlink()
    res = ensure_project_file(pcb, fab_profile="jlcpcb_2layer")
    assert res["component_hole_rules"]["rules"]["pad_annular_ring"]["min_mm"] == 0.18
    assert res["written"].count(str(pcb.with_suffix(".kicad_dru"))) == 1
    assert res["warnings"] == thin_ring_warnings(pcb, _board("jlcpcb_2layer"))
    assert json.loads(pcb.with_suffix(".kicad_pro").read_text())


# --- 3. silkscreen text height -------------------------------------------------------

def test_silk_text_is_not_drawn_under_the_published_height(tmp_path):
    from silkrein.layout.authoring.pcb.silk_labels import pin_label_size_mm
    for key in (*HOLES, "flex_2layer"):
        assert get_fab_profile(key).min_silk_text_height_mm == 1.0
        assert pin_label_size_mm(_board(key)) == 1.0
    for key in OTHERS:
        assert get_fab_profile(key).min_silk_text_height_mm == 0.8
        assert pin_label_size_mm(_board(key)) == 0.8
    assert pin_label_size_mm(None) == 0.8


@_needs_stock
def test_the_pin_labels_of_a_build_have_that_height(tmp_path):
    for key, size in (("jlcpcb_2layer", "1 1"), ("oshpark_2layer", "0.8 0.8")):
        pcb, _ = _build(tmp_path / key, key, _part("J1", _HEADER_254, [18, 8]),
                        silk_label_pins="connectors")
        label = pcb.read_text().split('(gr_text "SIG"')[1]
        assert f"(size {size})" in label.split("(gr_text")[0]


# --- 4. hole to hole on the HDI profile ----------------------------------------------

def test_component_holes_on_hdi_keep_the_published_distance_and_vias_do_not_move():
    from silkrein.layout.authoring.pcb.bga_escape import escape_table
    got = {k: component_hole_minimum(PITCH_RULE, _board(k)) for k in FAB_PROFILES}
    assert {k: v for k, v in got.items() if v is not None} == {"jlcpcb_hdi_6layer": 0.45}
    hdi = get_fab_profile("jlcpcb_hdi_6layer")
    assert hdi.min_hole_to_hole_mm == published(hdi, "min_hole_to_hole_mm") == 0.45
    # the project's one rule, which routers and via fields read, is the via's
    assert board_design_rules(_board("jlcpcb_hdi_6layer"))["min_hole_to_hole"] == 0.25
    assert board_design_rules(_board("jlcpcb_2layer"))["min_hole_to_hole"] == 0.50
    rows = escape_table([(0.5, 0.25)], ["jlcpcb_hdi_6layer"])["rows"]
    assert all(r["rules"]["hole_to_hole"] == 0.25 and r["via_in_pad"]["fits"] for r in rows)


@_needs_stock
def test_kicad_holds_pad_holes_apart_and_lets_vias_closer(tmp_path):
    pcb, _ = _build(tmp_path, "jlcpcb_hdi_6layer", _part("J1", _HEADER_254, [18, 8]), layers=4)
    text = pcb.read_text()
    assert text.count("(drill 1)") == 4
    text = text.replace("(drill 1)", "(drill 2.14)").replace("(size 1.7 1.7)", "(size 2.4 2.4)")
    vias = "".join(f'(via (at {x} 20) (size 0.3) (drill 0.15) (layers "F.Cu" "B.Cu") (net 0))'
                   for x in (30, 30.45))              # holes 0.30 mm apart
    pcb.write_text(text[:text.rstrip().rfind(")")] + vias + ")\n")
    errors = _errors(pcb, "hole_to_hole")             # the header's holes: 0.40 mm
    assert len(errors) == 3
    assert all("pad_hole_to_hole" in e and "0.4500 mm; actual 0.4000" in e for e in errors)


# --- 5. laser microvias --------------------------------------------------------------

@pytest.mark.parametrize("key", ["jlcpcb_4layer", "jlcpcb_6layer", "jlcpcb_hdi_6layer"])
def test_a_microvia_is_held_to_the_published_pad_and_hole(key):
    from silkrein.core.authoring.board_spec import hdi_design_rules
    rules = hdi_design_rules(_board(key))
    assert (rules["min_microvia_diameter"], rules["min_microvia_drill"]) == (0.225, 0.075)
    assert rules["min_via_diameter"] == 0.225
    # the escape's own microvia, 0.30 on 0.15 mm, still passes: its ring is the published one
    assert rules["min_via_annular_width"] == pytest.approx((0.225 - 0.075) / 2)


def test_pcbway_microvias_do_not_move():
    from silkrein.core.authoring.board_spec import hdi_design_rules
    rules = hdi_design_rules(_board("pcbway_hdi_multilayer"))
    assert (rules["min_microvia_diameter"], rules["min_microvia_drill"]) == (0.2, 0.1)


# --- 6. fiducials --------------------------------------------------------------------

def test_board_fiducials_sit_at_the_published_distance():
    for key in FAB_PROFILES:
        want = 3.85 if key.startswith("jlcpcb_") else 3.0
        assert get_fab_profile(key).fiducial_edge_clearance_mm == want


@pytest.mark.parametrize(("rail", "options", "want"), [
    (5.0, {}, 3.85),
    (12.0, {}, 3.85),
    (5.0, {"fiducial_mask_mm": 3.0}, 3.5),       # the opening stays on the rail
])
def test_panel_fiducials_sit_at_the_published_distance(tmp_path, rail, options, want):
    from kicad_mcp.authoring.panelize import panelize
    pcb, _ = _build(tmp_path, "jlcpcb_2layer", _part("J1", _HEADER_254, [18, 8]))

    def offsets(key: str) -> set[float]:
        out = set()
        for sides in ("top_bottom", "left_right"):
            res = panelize(pcb, tmp_path / f"{key}_{sides}.kicad_pcb",
                           {"rows": 2, "cols": 2, "rail_mm": rail, "rail_sides": sides, **options},
                           fab_profile=key)
            w, h = res["panel_size_mm"]
            assert len(res["fiducials"]) == 3
            for x, y in (f["at_mm"] for f in res["fiducials"]):
                out.add(round(min(x, y, w - x, h - y), 3))
        return out

    assert offsets("jlcpcb_2layer") == {want}
    for sides in ("top_bottom", "left_right"):       # the names stay on the rail as well
        assert _errors(tmp_path / f"jlcpcb_2layer_{sides}.kicad_pcb", "silk_edge_clearance",
                       ("error", "warning")) == []
    assert offsets("generic_2layer") == {rail / 2}

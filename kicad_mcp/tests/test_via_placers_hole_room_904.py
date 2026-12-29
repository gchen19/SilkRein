"""#904 — the via placers #896 left out keep a via's room from a pad's hole, and a slotted
pad is measured as the slot it is.

The error to avoid is a via KiCad refuses, so ``kicad-cli pcb drc`` after a refill, under the
project files a build writes, is the oracle. Each placer has a control: the site it took
before, which KiCad refuses.
"""
from __future__ import annotations

import copy
import math
import re
import shutil

import pytest
from silkrein.authoring.authoring.return_path_sites import SiteChecker
from silkrein.authoring.authoring.rf_frontend_route import route_rf_chain
from silkrein.core.authoring.pad_holes import (
    BoardHoles,
    PadHole,
    declined_vias_text,
    read_hole_floors,
    spec_hole_floors,
)
from silkrein.layout.authoring.pcb.bga_escape import via_site_checker
from silkrein.layout.authoring.pcb.placement_board import read_placed_board
from silkrein.layout.authoring.recipes.hot_loop_drc import _guard_candidate_vias
from silkrein.parts.authoring.library_footprint import build_catalog_entry
from silkrein.parts.authoring.pcb.footprint_catalog import FOOTPRINT_CATALOG
from silkrein.route.autorouter import dsn, fanout_caps, fanout_prepass, fanout_stage
from silkrein.route.autorouter.dsn_si import FixedVia
from silkrein.route.autorouter.hole_room_dsn import via_hole_clearance_um

from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec

from ._component_hole_board_896 import AT, PIN, SITE, pin_board
from ._hole_room_boards_904 import (
    JLC,
    LAYERS,
    errors,
    pad,
    with_project,
    with_vias,
    write_board,
)
from .test_fanout_stage_2551 import _krt_ready

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
needs_krt = pytest.mark.skipif(not _krt_ready(), reason="KRT checkout not provisioned")
PROFILES = (*JLC, "generic_2layer")


def _pin(left: float, y: float = 15.0, *, ring: float = 0.15, hole: float = 1.0) -> tuple:
    """A round plated pin whose copper starts at ``left``."""
    d = hole + 2 * ring
    return (left + d / 2, y, 0, [pad("1", "thru_hole", 0, 0, (d, d), "PIN", drill=hole,
                                     shape="circle")])


# --- the shape of a hole ----------------------------------------------------------------

def test_a_slot_is_not_a_round_hole_of_its_longer_axis():
    slot = PadHole.drilled((10, 10), (0.6, 1.6), 0)
    assert slot.gap(11, 10) == pytest.approx(0.7)              # 0.2 as a 1.6 mm round hole
    assert slot.gap(10, 11) == pytest.approx(0.2)
    assert PadHole.drilled((10, 10), (0.6, 1.6), 90).gap(11, 10) == pytest.approx(0.2)
    assert PadHole.drilled((10, 10), (0.6,), 30) == PadHole.round((10, 10), 0.6)
    assert PadHole.drilled((10, 10), (), 0) is None
    assert slot.track_gap((11, 0), (11, 20)) == pytest.approx(0.7)
    assert slot.track_gap((5, 10), (15, 10)) == pytest.approx(-0.3)


@needs_cli
@pytest.mark.parametrize("turn, own", [(0, 0), (0, 90), (90, 0), (30, 0), (0, 30), (90, 45)])
def test_the_room_beside_a_slot_is_kicads(tmp_path, turn, own):
    """Eight vias round a slot with a 0.05 mm ring, 3 um either side of 0.28 mm from the slot.
    Their own rings are wide, so only the pad's hole to the via's copper is close."""
    parts = {"J1": (15, 15, turn, [pad("1", "thru_hole", 0, 0, (0.7, 1.7), "PIN", shape="oval",
                                       drill="oval 0.6 1.6", angle=own)])}
    pcb = write_board(tmp_path / "b.kicad_pcb", "jlcpcb_4layer", parts)
    holes = BoardHoles(pcb)
    (slot,) = holes.pads
    (placed,) = read_placed_board(pcb).pads
    want, sites = 0.45 + 0.28, {-0.003: [], 0.003: []}
    for k in range(8):
        ux, uy = math.cos(k * math.pi / 4 + 0.2), math.sin(k * math.pi / 4 + 0.2)
        assert placed.hole.gap(15 + 2 * ux, 15 + 2 * uy) == pytest.approx(
            slot.hole.gap(15 + 2 * ux, 15 + 2 * uy))
        for off, out in sites.items():
            lo, hi = 0.0, 4.0
            for _ in range(50):
                mid = (lo + hi) / 2
                near = slot.hole.gap(15 + mid * ux, 15 + mid * uy) < want + off
                lo, hi = (mid, hi) if near else (lo, mid)
            out.append((round(15 + hi * ux, 6), round(15 + hi * uy, 6)))
    for off, at in sites.items():
        fits = [holes.via("GND", p, 0.9, 0.3) is None for p in at]
        assert fits == [off > 0] * 8
        found, said = errors(with_vias(pcb, tmp_path / f"v{off > 0}.kicad_pcb", at, size=0.9))
        assert found["hole_clearance"] == (0 if off > 0 else 8), said


@needs_cli
@pytest.mark.parametrize("profile", PROFILES)
def test_a_via_beside_the_narrow_side_of_a_slotted_pad(tmp_path, profile):
    """1.0 x 2.2 mm: 0.95 mm from the via's hole, which a 2.2 mm round hole made 0.35."""
    pcb = pin_board(tmp_path / "b.kicad_pcb", profile, gap=0.30, pin_drill="oval 1 2.2")
    at, board = (AT + PIN[0] + SITE, AT), read_placed_board(pcb)
    check, arrays = via_site_checker(pcb, board=board)
    (pin,) = [p for p in board.pads if p.name == "J1.1"]
    assert pin.drill_mm == 2.2 and pin.hole.gap(*at) - 0.15 == pytest.approx(0.95)
    assert check("U1", "GND", *at, 0.45, 0.3)["fits"]
    assert fanout_caps.pad_hole_misfit(board.pads, check.floors, "GND", at, 0.45, 0.3) is None
    via = {"net": "GND", "at": at, "size": 0.45, "drill": 0.3, "layers": ("F.Cu", "B.Cu")}
    fanout_stage._judge_vias("U1", [via], check, arrays["U1"], 0.8, consent=False,
                             permitted=None, fab_profile=profile, kept_before=[],
                             pads=board.pads)
    assert via["verdict"] is None
    stamped = with_vias(pcb, tmp_path / "s.kicad_pcb", [at], size=0.45)
    assert errors(stamped)[0] == errors(pcb)[0]
    # control: the same pin with a round hole that size is refused, by its real distance
    round_pin = pin_board(tmp_path / "r.kicad_pcb", profile, gap=0.30, pin_drill=2.2)
    bad = BoardHoles(round_pin).via("GND", at, 0.45, 0.3)
    assert (bad or {}).get("actual_mm") == (None if profile == "generic_2layer" else 0.35)


def test_the_return_path_sites_measure_the_slot_too(tmp_path):
    parts = {"J1": (15, 15, 0, [pad("1", "thru_hole", 0, 0, (0.9, 1.9), "PIN", shape="oval",
                                    drill="oval 0.6 1.6")])}
    pcb = write_board(tmp_path / "b.kicad_pcb", "jlcpcb_4layer", parts)
    sites = SiteChecker(pcb, "GND", via_size_mm=0.6, via_drill_mm=0.3)
    assert sites.check(15 + 0.3 + 0.15 + 0.51, 15, ["F.Cu", "B.Cu"], min_pours=0) is None
    assert "hole_to_hole" in sites.check(15, 15 + 0.8 + 0.15 + 0.49, ["F.Cu", "B.Cu"],
                                         min_pours=0)


# --- the distances ----------------------------------------------------------------------

@pytest.mark.parametrize("profile", [*PROFILES, "oshpark_4layer", "jlcpcb_hdi_6layer"])
def test_the_spec_and_the_files_give_one_set_of_distances(tmp_path, profile):
    pcb = write_board(tmp_path / "b.kicad_pcb", profile, {"J1": _pin(10)})
    spec = parse_spec(_spec(profile, "R_0805"))
    assert spec_hole_floors(spec.board) == read_hole_floors(pcb)


# --- route_rf_chain ---------------------------------------------------------------------

_PLAN = {"lines": [{"net": "RF", "points": [[5, 5], [8, 5]]}], "line": {"width_mm": 0.3},
         "chain": {"nets": ["X"]},
         "ground": {"outline_mm": [0, 0, 30, 30],
                    "radio": {"ref": "U1", "pads": [{"pad": "9", "net": "GND"}]},
                    "parts": [{"ref": "C1", "pad": "2", "net": "GND"}]}}


def _rf_board(path, profile, pin):
    def one(net):
        return [pad("1", "smd", 0, 0, (0.5, 0.5), net)]
    return write_board(path, profile, {
        "A1": (5, 5, 0, one("RF")), "A2": (8, 5, 0, one("RF")),
        "C1": (14.5, 15, 0, [pad("1", "smd", -0.5, 0, (0.5, 0.5), "SIG"),
                             pad("2", "smd", 0.5, 0, (0.5, 0.5), "GND")]),
        "U1": (22, 22, 0, [pad("9", "smd", 0, 0, (4, 4), "GND")]), "J1": pin})


@needs_cli
@pytest.mark.parametrize("profile", PROFILES)
def test_an_rf_ground_via_keeps_its_room_from_a_pin(tmp_path, profile):
    pcb = _rf_board(tmp_path / "b.kicad_pcb", profile, _pin(16.102))
    before = pcb.read_text()
    out = route_rf_chain(str(pcb), copy.deepcopy(_PLAN))
    assert out["ok"] and out["ground_vias"] == 10
    assert not errors(pcb)[0], errors(pcb)[1]
    if profile == "generic_2layer":
        assert "refused_for_hole_room" not in out and out["warnings"] == []
        return
    (row,) = out["refused_for_hole_room"]
    assert (row["pad"], row["rule"], row["need_mm"], row["actual_mm"], row["against"]) == (
        "C1.2", "min_hole_to_hole", 0.5, 0.452, "J1.1")
    assert "C1.2: 0.452 mm from J1.1" in out["warnings"][0]
    pcb.write_text(before)
    old = with_vias(pcb, tmp_path / "old.kicad_pcb", [row["at_mm"]])
    assert errors(old)[0] == {"hole_to_hole": 1}


@needs_cli
def test_an_rf_ground_via_names_a_pins_thin_ring(tmp_path):
    """0.152 mm from a ring of 0.10: the pin's hole is 0.252 mm from the via's copper."""
    pcb = _rf_board(tmp_path / "b.kicad_pcb", "jlcpcb_4layer", _pin(16.102, ring=0.10, hole=2.2))
    out = route_rf_chain(str(pcb), copy.deepcopy(_PLAN))
    assert out["refused_for_hole_room"][0]["against"] == "J1.1"
    assert out["ground_vias"] == 10 and not errors(pcb)[0], errors(pcb)[1]


# --- recipe stamps without kicad-cli ----------------------------------------------------

def _guard(pcb, sites):
    declined: list = []
    kept = _guard_candidate_vias(pcb, [FixedVia(net="GND", at_mm=at) for at in sites], None,
                                 via_size_mm=0.6, via_drill_mm=0.3, declined=declined)
    return [v.at_mm for v in kept], declined


@needs_cli
@pytest.mark.parametrize("gap, ring, reason", [
    (0.130, 0.30, "pad_clearance"),        # over the board's 0.127, under the class's 0.15
    (0.152, 0.15, "hole_room"),            # 0.452 mm between the holes
    (0.152, 0.10, "hole_room"),            # 0.252 from the pin's hole to the ring
    (0.152, 0.30, None)])
@pytest.mark.parametrize("profile", JLC)
def test_a_recipe_via_without_the_oracle(tmp_path, profile, gap, ring, reason):
    land = {"C1": (15, 15, 0, [pad("1", "smd", 0, 0, (0.5, 0.5), "GND")]),
            "J1": _pin(15.3 + gap, ring=ring)}
    pcb = write_board(tmp_path / "b.kicad_pcb", profile, land)
    kept, declined = _guard(pcb, [(15.0, 15.0)])
    assert [d["reason"] for d in declined] == ([reason] if reason else [])
    drc = errors(with_vias(pcb, tmp_path / "s.kicad_pcb", [(15.0, 15.0)]))
    assert (not drc[0]) is bool(kept) is (reason is None), drc[1]
    if reason:
        assert "J1.1" in declined_vias_text(declined)


@needs_cli
def test_two_recipe_vias_without_the_oracle_keep_their_holes_apart(tmp_path):
    pcb = write_board(tmp_path / "b.kicad_pcb", "jlcpcb_4layer", {"C1": (15, 15, 0, [
        pad("1", "smd", 0, 0, (0.4, 0.4), "GND"), pad("2", "smd", 0.75, 0, (0.4, 0.4), "GND")])})
    both = [(15.0, 15.0), (15.75, 15.0)]
    kept, (row,) = _guard(pcb, both)
    assert kept == both[:1] and row["hole_room"]["actual_mm"] == 0.45
    assert errors(with_vias(pcb, tmp_path / "s.kicad_pcb", both))[0] == {"hole_to_hole": 1}


def test_a_return_via_refused_on_a_rounding_edge_keeps_its_reason(tmp_path):
    """The candidate's coordinate and the recorded one fell on two sides of 0.0005 mm."""
    from silkrein.layout.authoring.recipes.hot_loop_return_vias import _guarded_return_vias
    at = (15.787499999999994, 15.0)
    pcb = write_board(tmp_path / "b.kicad_pcb", "jlcpcb_4layer", {
        "C1": (at[0], 15, 0, [pad("1", "smd", 0, 0, (0.5, 0.5), "GND")]),
        "J1": _pin(at[0] + 0.452)})
    declined: list = []
    assert _guarded_return_vias([("C1", "GND", [at], 1)], pcb, None, via_size_mm=0.6,
                                via_drill_mm=0.3, wire_type="fix", declined=declined) == []
    assert (declined[0]["ref"], declined[0]["reason"]) == ("C1", "hole_room")


# --- stitching and the wide-net vias of build_pcb ---------------------------------------

_MOD = """(footprint "H904" (layer "F.Cu") (attr smd)
 (property "Reference" "REF**" (at 0 -5) (layer "F.SilkS"))
 (pad "1" smd rect (at -2 0) (size 0.5 0.5) (layers "F.Cu" "F.Mask"))
 (pad "2" smd rect (at 1.5 0) (size 0.5 0.5) (layers "F.Cu" "F.Mask"))
 (pad "3" smd rect (at -2 1.5) (size 0.5 0.5) (layers "F.Cu" "F.Mask"))
 (pad "4" smd rect (at -2 3) (size 0.5 0.5) (layers "F.Cu" "F.Mask"))
 %s
 (fp_rect (start -4 -4) (end 5 4) (stroke (width 0.05) (type solid)) (fill no)
  (layer "F.CrtYd")))"""
_PIN = ('(pad "4" thru_hole circle (at {x} 0) (size 1.3 1.3) (drill 1.0) '
        '(layers "*.Cu" "*.Mask"))')
_PEG = ('(pad "" np_thru_hole circle (at {x} 0) (size 1.0 1.0) (drill 1.0) '
        '(layers "*.Cu" "*.Mask"))')


@pytest.fixture
def footprint(tmp_path):
    """Registers ``H904`` with a hole the via of its pad 2 would crowd."""
    def register(hole: str) -> None:
        mod = tmp_path / "H904.kicad_mod"
        mod.write_text(_MOD % hole)
        FOOTPRINT_CATALOG["H904"] = build_catalog_entry("t:H904", mod)
    yield register
    FOOTPRINT_CATALOG.pop("H904", None)


def _spec(profile: str, footprint: str = "H904", **board) -> dict:
    parts = [{"ref": "R1", "value": "1k", "footprint": "0805", "pcb_at_mm": [5, 5]}]
    nets = [{"name": "GND", "nodes": [["R1", "1"]]}, {"name": "PIN", "nodes": [["R1", "2"]]}]
    if footprint == "H904":
        parts.append({"ref": "U1", "value": "X", "footprint": "H904", "pcb_at_mm": [15, 15]})
        nets[0]["nodes"].append(["U1", "2"])
        nets[1]["nodes"].append(["U1", "4"])
        nets.append({"name": "S", "nodes": [["U1", "1"], ["U1", "3"]]})
    return {"parts": parts, "nets": nets, "board": {
        "layers": LAYERS[profile], "size_mm": [30, 30], "fab_profile": profile, **board}}


_BOTH = [{"net": "GND", "layers": ["F.Cu", "B.Cu"]}]


def _build(path, spec, **kw):
    kw.setdefault("pour_specs", _BOTH)
    got = build_pcb(parse_spec(spec), path, place_board=False, generate_pours=True, **kw)
    with_project(path, spec["board"]["fab_profile"])
    return got


@needs_cli
@pytest.mark.parametrize("hole, x, generic_refuses", [(_PIN, 3.102, False), (_PEG, 2.9, True)])
@pytest.mark.parametrize("layer", ["F.Cu", "B.Cu"])
@pytest.mark.parametrize("profile", PROFILES)
def test_a_targeted_stitch_via_keeps_its_room(tmp_path, footprint, profile, layer, hole, x,
                                              generic_refuses):
    """The hole is in the via's own part, whose courtyard says nothing about it."""
    footprint(hole.format(x=x))
    spec = _spec(profile)
    spec["parts"][1]["layer"] = layer
    pcb = tmp_path / "b.kicad_pcb"
    got = _build(pcb, spec, generate_stitching=True, stitch_style="targeted",
                 stitch_pitch_mm=8.0)["stitching"]
    assert got["by_category"]["ic_pad"] == 1 and got["pad_targets_unplaced"] == []
    assert got["skipped_not_joining_two_pours"] == 0
    assert not errors(pcb)[0], errors(pcb)[1]
    refused = got.get("refused_for_hole_room", [])
    assert bool(refused) is (generic_refuses or profile in JLC)
    if refused:
        assert refused[0]["pad"] == "U1.2"
        assert errors(with_vias(pcb, tmp_path / "old.kicad_pcb", [refused[0]["at_mm"]]))[0]


@needs_cli
@pytest.mark.parametrize("profile", PROFILES)
def test_a_grid_stitch_via_keeps_its_room_from_a_mounting_hole(tmp_path, profile):
    pcb = tmp_path / "b.kicad_pcb"
    got = _build(pcb, _spec(profile, "0805", mounting_holes=[
        {"at_mm": [17.5, 15], "diameter_mm": 3.86}]), generate_stitching=True,
        stitch_pitch_mm=5.0)["stitching"]
    refused = got.get("refused_for_hole_room", [])
    assert len(refused) == (0 if profile == "generic_2layer" else 2)
    assert not errors(pcb)[0], errors(pcb)[1]
    if refused:
        old = with_vias(pcb, tmp_path / "old.kicad_pcb", [r["at_mm"] for r in refused])
        assert errors(old)[0] == {"hole_to_hole": 2}


@needs_cli
@pytest.mark.parametrize("profile", PROFILES)
def test_a_wide_net_via_of_build_pcb_keeps_its_room(tmp_path, footprint, profile):
    footprint(_PIN.format(x=2.602))
    pcb = tmp_path / "b.kicad_pcb"
    got = _build(pcb, _spec(profile), wide_via_specs=[{"net": "GND", "min_vias": 2}])
    declined = got.get("wide_net_vias_declined", [])
    assert not errors(pcb)[0], errors(pcb)[1]
    if profile == "generic_2layer":
        assert declined == []
        return
    (row,) = declined
    assert row["reason"] == "hole_room" and row["hole_room"]["against"] == "U1.4"
    assert any("0.452 mm from U1.4" in w for w in got["warnings"])
    assert errors(with_vias(pcb, tmp_path / "old.kicad_pcb", [row["at_mm"]]))[0]


# --- the perimeter fanout ---------------------------------------------------------------

def _row_part() -> tuple:
    return (15, 15, 0, [pad(str(i + 1 + 8 * k), "smd", 4 * k - 2, 0.5 * i - 1.75, (0.6, 0.25),
                            f"N{i}") for k in range(2) for i in range(8)])


@needs_cli
@needs_krt
@pytest.mark.parametrize("ring", [0.15, 0.30])
@pytest.mark.parametrize("profile", PROFILES)
def test_the_perimeter_fanout_leaves_no_error_beside_a_pin(tmp_path, profile, ring):
    """One pin 0.152 mm from a dogbone via; one at 0.145, where the rule is 0.15. The tool
    once let 5 % of it go and laid that via, to be refused afterwards (#937)."""
    d = 1.0 + 2 * ring
    pcb = write_board(tmp_path / "b.kicad_pcb", profile, {
        "U1": _row_part(), "J1": _pin(12.25 - 0.3 - 0.152 - d, 13.75, ring=ring),
        "J2": _pin(17.75 + 0.3 + 0.145, 14.75, ring=ring)})
    out = tmp_path / "f" / "b.kicad_pcb"
    got = fanout_stage.public(fanout_stage.fanout_board(pcb, out, mode="perimeter", verify=False))
    assert got["parts"][0]["n_dogbones"] == got["copper"]["vias"] == got["copper"]["segments"]
    assert got["copper"]["vias"] >= 10
    assert not errors(out)[0], errors(out)[1]
    refused = got["parts"][0].get("refused_for_hole_room", [])
    assert bool(refused) is any("dogbone(s) of the perimeter" in w for w in got["warnings"])
    if ring == 0.30:
        assert refused == []
        assert got["copper"]["vias"] == 12      # the pad of the refused one gets another place


def test_a_refused_dogbone_goes_with_its_stub(tmp_path):
    from silkrein.route.autorouter.fanout_hole_room import keep_with_room
    pcb = write_board(tmp_path / "b.kicad_pcb", "jlcpcb_4layer", {"J1": _pin(15.752)})
    vias = [{"net": n, "at": at, "size": 0.6, "drill": 0.3, "layers": ("F.Cu", "B.Cu")}
            for n, at in (("A", (15.3, 15.0)), ("B", (15.3, 13.0)), ("C", (15.3, 13.75)))]
    segs = [{"net": v["net"], "layer": "F.Cu", "width": 0.2, "start": (13.0, v["at"][1]),
             "end": v["at"]} for v in vias]
    kept_s, kept_v, refused = keep_with_room(pcb, segs, vias, [], clearance=0.15)
    assert [v["net"] for v in kept_v] == [s["net"] for s in kept_s] == ["B"]
    assert [(r["net"], r["rule"], r["actual_mm"]) for r in refused] == [
        ("A", "min_hole_to_hole", 0.452), ("C", "min_hole_to_hole", 0.45)]


def test_the_tool_is_asked_for_the_boards_hole_distance(tmp_path):
    from silkrein.route.autorouter.fanout_hole_room import tool_hole_to_hole_mm
    pcb = write_board(tmp_path / "b.kicad_pcb", "jlcpcb_4layer", {"J1": _pin(15)})
    assert tool_hole_to_hole_mm(pcb) == pytest.approx(0.5, abs=1e-6)
    assert fanout_prepass.FanoutResult(ok=True).to_dict().keys().isdisjoint(
        {"refused_for_hole_room"})


# --- what Freerouting's DSN says --------------------------------------------------------

_THIN = {"via_diameter": 0.45, "via_drill": 0.30, "min_via_diameter": 0.45,
         "min_via_annular_width": 0.075}


def _dsn_ready() -> bool:
    try:
        return bool(dsn.find_kicad_python())
    except Exception:
        return False


@pytest.mark.parametrize("profile, pin, asked, want", [
    ("jlcpcb_4layer", 1.0, 250.0, 280.0), ("jlcpcb_2layer", 1.0, 250.0, 280.0),
    ("jlcpcb_4layer", 0.3, 250.0, 250.0),        # no component hole on the board
    ("jlcpcb_4layer", 1.0, 0, 0), ("jlcpcb_4layer", 1.0, 300.0, 300.0),
    ("generic_2layer", 1.0, 250.0, 250.0)])
def test_the_figure_the_dsn_guard_is_given(tmp_path, profile, pin, asked, want):
    pcb = write_board(tmp_path / "b.kicad_pcb", profile, {"J1": _pin(15, hole=pin)})
    assert via_hole_clearance_um(pcb, asked) == want


@needs_cli
@pytest.mark.skipif(not _dsn_ready(), reason="no Python with pcbnew")
@pytest.mark.parametrize("profile", JLC)
def test_a_thin_ring_via_is_widened_in_the_dsn(tmp_path, profile):
    """No route: the nearest place the DSN lets the router put the via, judged by KiCad."""
    pcb = write_board(tmp_path / "b.kicad_pcb", profile, {
        "J1": _pin(15, ring=0.3), "J2": _pin(5, 5, ring=0.3)}, net_class=_THIN)
    seen = {}
    for name, figure in (("old", 250.0), ("new", via_hole_clearance_um(pcb, 250.0))):
        spec = tmp_path / f"{name}.dsn"
        assert dsn.export_dsn(pcb, spec)["ok"]
        assert "_450:300_um" in spec.read_text()
        dsn.pad_dsn_clearances(spec, epsilon_um=5.0)
        guard = dsn.guard_dsn_via_hole_clearances(spec, hole_clearance_um=figure)
        (od,) = {float(v) for v in re.findall(r"\(circle \S+ ([\d.]+)\)", re.search(
            r'\(padstack "?Via\[[^\n]*(?:\n[^\n]*\(shape[^\n]*)+', spec.read_text())[0])}
        at = (15 - (od / 2 + guard["min_clearance_um"]) / 1000.0, 15.0)
        seen[name] = errors(with_vias(pcb, tmp_path / f"{name}.kicad_pcb", [at], size=0.45))
    assert seen["old"][0] == {"hole_clearance": 1} and "actual 0.2500" in seen["old"][1][0]
    assert not seen["new"][0], seen["new"][1]

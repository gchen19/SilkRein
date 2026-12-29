"""#896 — the BGA fanout and the vias of the caps under an array keep the room a JLCPCB
board asks beside a component hole (``pad_hole_to_track``, 0.28 mm), not only the board's
0.25 mm.

The error to avoid is a via KiCad's DRC refuses, so ``kicad-cli pcb drc`` after a refill,
under the board's own rules, is the oracle; the controls place the via the old rule took
and show that KiCad refuses it.
"""
from __future__ import annotations

import math
import shutil
import subprocess
from pathlib import Path

import pytest
from silkrein.core.authoring.component_hole_rule import TRACK_RULE
from silkrein.core.authoring.hole_room import pad_hole_need, read_hole_room
from silkrein.core.authoring.own_npth_rule import own_npth_dru_rules
from silkrein.core.drc import stage_design_rules
from silkrein.layout.authoring.pcb.bga_escape import report_bga_escape, via_site_checker
from silkrein.layout.authoring.pcb.placement_board import read_placed_board
from silkrein.route.autorouter import fanout_caps, fanout_repair, fanout_stage
from silkrein.route.autorouter.fanout_prepass import (
    FanoutCopper,
    board_design_rules,
    stamp_fanout,
)

from ._component_hole_board_896 import AT, DRILL, GAP, PIN, SITE, VIA, errors, pin_board
from .test_fanout_stage_2551 import _fake_krt, _krt_ready, _no_repair, _seg, _via

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
JLC = ("jlcpcb_2layer", "jlcpcb_4layer")
HDI = "jlcpcb_hdi_6layer"
#: the cell centre beside the pin, and the ball it serves
BESIDE = (AT + PIN[0] + SITE, AT)
#: a pin whose ring is so thin that its hole, not its copper, is the nearer to a via's copper
#: (a JLCPCB board also asks 0.50 mm between the two holes, which are 0.34 mm apart)
THIN = {"gap": 0.30, "pin_drill": 2.22}


def _stamp(pcb: Path, out: Path, segs=(), vias=()) -> Path:
    out.write_text(stamp_fanout(pcb.read_text(),
                                FanoutCopper(segments=list(segs), vias=list(vias))))
    stage_design_rules(out, rules_from=pcb)
    return out


def _gnd_via(at, size=VIA, drill=DRILL) -> dict:
    return {"net": "GND", "at": at, "size": size, "drill": drill, "layers": ("F.Cu", "B.Cu")}


def _new_hole_errors(pcb: Path, stamped: Path) -> tuple[int, list[str]]:
    before, after = errors(pcb), errors(stamped)
    new = after[0] - before[0]
    assert set(new) <= {"hole_clearance", "hole_to_hole"}, new
    return new.total(), after[1]


# --- one reader ----------------------------------------------------------------------

def _rule(name: str, mm: float, condition: str = "") -> str:
    cond = f'\n\t(condition "{condition}")' if condition else ""
    return f'(rule "{name}"\n\t(constraint hole_clearance (min {mm}mm)){cond})\n'


@pytest.mark.parametrize("profile, room", [
    ("jlcpcb_2layer", (0.25, 0.28, 0.2)), ("jlcpcb_4layer", (0.25, 0.28, 0.2)),
    (HDI, (0.25, 0.28, 0.2)),
    ("generic_2layer", (0.25, 0.25, 0.25))])
def test_the_reader_finds_what_the_build_wrote(tmp_path, profile, room):
    pcb = pin_board(tmp_path / "b.kicad_pcb", profile)
    got = read_hole_room(pcb, 0.25)
    assert (got.any_mm, got.component_pad_mm, got.via_mm) == room
    floors = report_bga_escape(pcb)["board"]["rules"]
    assert (floors["min_hole_clearance"], floors["component_pad_hole_clearance"],
            floors["via_hole_clearance"]) == room


@pytest.mark.parametrize("added, room", [
    (_rule("mine", 0.4), (0.4, 0.4, 0.4)),
    (_rule("mine", 0.4, "A.NetClass == 'HV'"), (0.4, 0.4, 0.4)),            # not evaluated
    (_rule(TRACK_RULE.name, 0.4, "A.Type == 'Pad'"), (0.4, 0.4, 0.4)),      # somebody's edit
    ("\n".join(own_npth_dru_rules(["J9"])) + "\n", (0.25, 0.28, 0.2)),      # a part's own pegs
])
def test_a_rule_the_reader_does_not_know_holds_everywhere(tmp_path, added, room):
    pcb = pin_board(tmp_path / "b.kicad_pcb", "jlcpcb_4layer")
    with pcb.with_suffix(".kicad_dru").open("a") as f:
        f.write(added)
    got = read_hole_room(pcb, 0.25)
    assert (got.any_mm, got.component_pad_mm, got.via_mm) == room


@pytest.mark.parametrize("kind, drill, rule, need", [
    ("thru_hole", 1.0, "pad_hole_to_track", 0.28), ("thru_hole", 0.3, "min_hole_clearance", 0.25),
    ("np_thru_hole", 1.0, "min_hole_clearance", 0.25)])
def test_which_pads_the_component_rule_covers(kind, drill, rule, need):
    floors = {"min_hole_clearance": 0.25, "component_pad_hole_clearance": 0.28}
    assert pad_hole_need(floors, kind, drill) == (rule, need)
    assert pad_hole_need({"min_hole_clearance": 0.25}, kind, drill)[1] == 0.25


# --- the site check against KiCad --------------------------------------------------------

@needs_cli
@pytest.mark.parametrize("profile", [*JLC, HDI, "generic_2layer"])
@pytest.mark.parametrize("shape, fits_generic", [
    ({"gap": GAP}, True), ({"gap": 0.24}, False), ({"gap": 0.285}, True),
    (THIN, True), ({"gap": 0.30, "pin_drill": 2.27}, False)])
def test_the_site_check_is_kicads(tmp_path, profile, shape, fits_generic):
    """A via at the site beside the pin, by either way round of the rule."""
    pcb = pin_board(tmp_path / "b.kicad_pcb", profile, **shape)
    board = read_placed_board(pcb)
    check, _arrays = via_site_checker(pcb, board=board)
    got = check("U1", "GND", *BESIDE, VIA, DRILL)
    bad = fanout_caps.pad_hole_misfit(board.pads, check.floors, "GND", BESIDE, VIA, DRILL)
    n, _said = _new_hole_errors(pcb, _stamp(pcb, tmp_path / "s.kicad_pcb",
                                            vias=[_gnd_via(BESIDE)]))
    assert (bad is None) is (n == 0), (bad, _said)
    if bad is not None:
        assert not got["fits"]
    assert (n == 0) is (fits_generic if profile == "generic_2layer" else shape["gap"] == 0.285)


@needs_cli
@pytest.mark.parametrize("profile, size, ring, net, rule", [
    ("jlcpcb_4layer", 0.9, 0.075, "GND", "pad_hole_to_track"),   # its hole to the via's copper
    ("generic_2layer", 0.9, 0.075, "GND", None),
    (HDI, 0.9, 0.075, "GND", "pad_hole_to_track"),
    (HDI, 0.6, 0.15, "GND", None),               # 0.45 mm between the holes: two pads' rule
    ("jlcpcb_4layer", 0.6, 0.15, "GND", "min_hole_to_hole"),     # the build's own default via
    ("jlcpcb_4layer", 0.6, 0.15, "PIN", "min_hole_to_hole"),     # on the pin's own net too
    ("generic_2layer", 0.6, 0.15, "GND", None)])
def test_a_via_outside_the_field_against_kicad(tmp_path, profile, size, ring, net, rule):
    copper = {0.9: 0.19, 0.6: 0.15}[size]          # from the pin's copper to the via's
    pcb = pin_board(tmp_path / "b.kicad_pcb", profile, pin_drill=2 * (1.185 - ring))
    at = (AT + PIN[0] - 1.185 - copper - size / 2, AT)
    board = read_placed_board(pcb)
    check, _arrays = via_site_checker(pcb, board=board)
    bad = fanout_caps.pad_hole_misfit(board.pads, check.floors, net, at, size, 0.3)
    assert (bad or {"rule": None})["rule"] == rule, bad
    stamped = _stamp(pcb, tmp_path / "s.kicad_pcb", vias=[dict(_gnd_via(at, size, 0.3), net=net)])
    assert (_new_hole_errors(pcb, stamped)[0] > 0) is (rule is not None)


# --- the BGA escape -------------------------------------------------------------------------

def _plant(monkeypatch, blocks: str) -> None:
    fake, real = _fake_krt(blocks), subprocess.run
    _no_repair(monkeypatch)
    monkeypatch.setattr(fanout_stage.subprocess, "run", lambda cmd, **kw: (
        fake(cmd, **kw) if "--component" in cmd else real(cmd, **kw)))
    monkeypatch.setattr(fanout_stage, "_find_krt_dir", lambda: Path("/nonexistent/krt"))
    monkeypatch.setattr(fanout_stage, "_resolve_script", lambda d, n: Path("/nonexistent") / n)
    monkeypatch.setattr(fanout_stage, "_find_krt_python", lambda d: "python-not-run")


def _fan(pcb: Path, out: Path, profile: str) -> dict:
    out.parent.mkdir(exist_ok=True)
    return fanout_stage.public(
        fanout_stage.fanout_board(pcb, out, fab_profile=profile, verify=False))


@needs_cli
@pytest.mark.parametrize("profile", [*JLC, HDI])
def test_an_escape_via_beside_the_pin_is_refused_with_its_reason(tmp_path, monkeypatch, profile):
    pcb = pin_board(tmp_path / "b.kicad_pcb", profile)
    ball = (AT - 0.4, AT - 0.4)                      # D4, on GND
    site = (BESIDE[0], AT)
    _plant(monkeypatch, _via("GND", site, 1, VIA, DRILL) + _seg("GND", ball, site, 2))
    out = tmp_path / "f" / "b.kicad_pcb"
    r = _fan(pcb, out, profile)
    row = next(x for x in r["parts"][0]["rows"] if x["pad"] == "D4")
    assert row["refused"] and row["why"]["reason"] == "does_not_fit"
    assert row["why"]["binding"] == {"rule": "pad_hole_to_track", "need_mm": 0.28,
                                     "actual_mm": GAP, "against": "J1.1"}
    assert _new_hole_errors(pcb, out)[0] == 0

    n, said = _new_hole_errors(pcb, _stamp(pcb, tmp_path / "old.kicad_pcb",
                                           vias=[_gnd_via(site)]))
    assert n == 1 and "pad_hole_to_track" in said[0], said        # control


def test_an_escape_via_outside_the_field_is_held_to_the_pin_too(tmp_path, monkeypatch):
    """The site arithmetic stops at the field's edge; the pin's hole does not."""
    pcb = pin_board(tmp_path / "b.kicad_pcb", "jlcpcb_4layer")
    left = AT + PIN[0] - SITE                      # as far from the pin, on its other side
    ball = (AT - 2.8, AT - 1.2 - 0.8)
    _plant(monkeypatch, _via("S01", (left, AT), 1, VIA, DRILL)
           + _seg("S01", ball, (left, ball[1]), 2) + _seg("S01", (left, ball[1]), (left, AT), 3))
    r = _fan(pcb, tmp_path / "f" / "b.kicad_pcb", "jlcpcb_4layer")
    row = next(x for x in r["parts"][0]["rows"] if x["pad"] == "B1")
    refusal = row["why"].get("tool_escape_not_stamped") or row["why"]
    assert refusal["binding"]["rule"] == "pad_hole_to_track", row
    assert r["copper"]["vias"] == 0


@needs_cli
@pytest.mark.skipif(not _krt_ready(), reason="KRT checkout not provisioned")
@pytest.mark.parametrize("cap", [False, True])
@pytest.mark.parametrize("profile", JLC)
def test_the_real_fanout_leaves_no_error_beside_the_pin(tmp_path, profile, cap):
    pcb = pin_board(tmp_path / "b.kicad_pcb", profile, cap=cap)
    out = tmp_path / "f" / "b.kicad_pcb"
    r = _fan(pcb, out, profile)
    assert r["parts"][0]["escaped"] > 20
    assert errors(out)[0] == errors(pcb)[0]


# --- the caps under the array ----------------------------------------------------------------

def _connect(pcb: Path, floors: dict | None = None):
    board = read_placed_board(pcb)
    check, arrays = via_site_checker(pcb, board=board)
    check.floors.update(floors or {})
    entry = {"kind": "area_array", "ok": True, "ref": "U1", "pitch_mm": 0.8,
             "via_in_pad": {"permitted": False}}
    segs, vias, _warn = fanout_caps.connect_backside_caps(
        board, arrays, check, [entry], rules=board_design_rules(pcb), segs=[], vias=[],
        consent=False)
    return segs, vias, entry["backside_caps"]["rows"][0]


@needs_cli
@pytest.mark.parametrize("profile", [*JLC, HDI])
@pytest.mark.parametrize("shape", [{}, THIN])
def test_a_caps_own_via_goes_to_a_site_kicad_accepts(tmp_path, profile, shape):
    pcb = pin_board(tmp_path / "b.kicad_pcb", profile, cap=True, **shape)
    segs, vias, row = _connect(pcb)
    assert row["connected"] == "own_via" and math.dist(vias[0]["at"], BESIDE) > 0.5, row
    assert _new_hole_errors(pcb, _stamp(pcb, tmp_path / "s.kicad_pcb", segs, vias))[0] == 0

    if not shape:      # control: the nearest site is what the board's rule alone takes
        segs, vias, _row = _connect(pcb, {"component_pad_hole_clearance": 0.25})
        assert math.dist(vias[0]["at"], BESIDE) < 1e-6
        assert _new_hole_errors(pcb, _stamp(pcb, tmp_path / "old.kicad_pcb", segs, vias))[0] == 1


def test_a_profile_without_the_rule_keeps_the_nearest_site(tmp_path):
    _segs, vias, _row = _connect(pin_board(tmp_path / "b.kicad_pcb", "generic_2layer", cap=True))
    assert math.dist(vias[0]["at"], BESIDE) < 1e-6


# --- the tracks that come with them --------------------------------------------------------------

def _judge(pcb: Path, tmp_path: Path):
    board = read_placed_board(pcb)
    check, arrays = via_site_checker(pcb, board=board)
    return board, check, arrays["U1"]


@needs_cli
def test_a_track_beside_the_pins_hole_is_judged_as_kicad_does(tmp_path):
    """Ring 0.075 mm and clearance 0.19: 0.265 mm from the hole."""
    pcb = pin_board(tmp_path / "b.kicad_pcb", "jlcpcb_4layer", **THIN)
    board, check, arr = _judge(pcb, tmp_path)
    y = AT + 1.11 + GAP + 0.1
    seg = {"net": "GND", "layer": "B.Cu", "width": 0.2,
           "start": (AT - 3.4, y), "end": (AT - 1.4, y)}
    judge = fanout_caps._Judge(board, check, board.pads, [], [])
    bad = judge.stub("GND", "B.Cu", seg["start"], seg["end"], 0.2)
    assert bad["rule"] == "pad_hole_to_track" and bad["against"] == "J1.1", bad
    fanout_stage._judge_segments("U1", [seg], [], check, arr, board)
    assert seg["verdict"]["binding"]["rule"] == "pad_hole_to_track"
    assert _new_hole_errors(pcb, _stamp(pcb, tmp_path / "s.kicad_pcb", [seg]))[0] == 1


def test_the_repair_planner_keeps_off_the_pins_hole(tmp_path):
    pcb = pin_board(tmp_path / "b.kicad_pcb", "jlcpcb_4layer", **THIN)
    board, check, arr = _judge(pcb, tmp_path)
    planner = fanout_repair.Planner(arr, 0.8, ["B.Cu"], board_design_rules(pcb), check, board,
                                    [], [])
    free = planner.base["B.Cu"].free("GND", planner.half, planner.need, planner.hole_need)
    pin = board.parts["J1"].pads[0]
    for x, y in zip(planner.grid.wx[free], planner.grid.wy[free], strict=True):
        assert math.dist((x, y), pin.at) - pin.drill_mm / 2 - planner.half >= 0.28 - 0.003

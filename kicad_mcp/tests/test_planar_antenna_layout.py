"""The copper, the board file and the solver's film of the planar antennas:
hand arithmetic on the geometry, a DRC of the emitted boards, the refusals."""
from __future__ import annotations

import json
import math
import shutil
import subprocess

import pytest
from silkroute.em.openems.planar_antenna import (
    FEED_AT,
    antenna_layout,
    emit_planar_antenna_board,
    expand_environment,
    gap_port_from_board,
    resolve_substrate,
    solver_substrate,
    start_length_mm,
)

F0 = 2.45e9
LAM = 299_792_458e3 / F0
FLEX, FR4 = resolve_substrate("flex"), resolve_substrate("fr4")


def _touch(a, b) -> bool:
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def _connected(rects) -> set[int]:
    """Indices reachable from rect 0 through touching rectangles."""
    seen, todo = {0}, [0]
    while todo:
        i = todo.pop()
        new = [j for j in range(len(rects)) if j not in seen and _touch(rects[i], rects[j])]
        seen.update(new)
        todo += new
    return seen


@pytest.mark.parametrize("feed", ["coax_pads", "ufl"])
@pytest.mark.parametrize("knobs", [{}, {"max_length_mm": 35.0}])
def test_dipole_is_two_separate_arms_of_equal_reach(feed, knobs):
    lay = antenna_layout("dipole", F0, FLEX, feed=feed, **knobs)
    copper = [q["rect"] for q in lay["pads"]] + lay["polys"]
    arm = _connected(copper)
    right = {i for i, r in enumerate(copper) if (r[0] + r[2]) / 2 > FEED_AT[0]}
    assert arm == right
    xs = [v for r in copper for v in (r[0], r[2])]
    assert max(xs) - FEED_AT[0] == pytest.approx(FEED_AT[0] - min(xs), abs=1e-3)
    if knobs:
        assert lay["outline"][2] - lay["outline"][0] <= 35.0


def test_straight_dipole_is_a_little_under_half_a_wave():
    lay = antenna_layout("dipole", F0, FLEX)
    tip_to_tip = lay["outline"][2] - lay["outline"][0] - 2 * FLEX["edge_mm"]
    assert 0.44 * LAM < tip_to_tip < 0.48 * LAM


def test_the_feed_stays_put_when_the_length_moves():
    a = antenna_layout("monopole", F0, FR4, length_mm=20.0)
    b = antenna_layout("monopole", F0, FR4, length_mm=25.0)
    assert a["port"] == b["port"] and a["port"]["at"] == list(FEED_AT)
    assert b["outline"][3] - a["outline"][3] == pytest.approx(5.0)


def test_folded_copper_length_is_the_length_asked_for():
    lay = antenna_layout("dipole", F0, FLEX, max_length_mm=35.0)
    w, n = lay["trace_width_mm"], 0.0
    arm = [r for r in lay["polys"] if (r[0] + r[2]) / 2 > FEED_AT[0]]
    # Each segment's rectangle is its centreline plus w/2 at every corner it has.
    corners = 2 * len(arm) - 2
    n = sum(max(r[2] - r[0], r[3] - r[1]) for r in arm) - corners * w / 2
    # a last stub shorter than the trace is wide is measured across, so allow w
    assert n == pytest.approx(lay["length_mm"], abs=w)


def test_slot_sheet_is_one_piece_with_an_open_slot():
    lay = antenna_layout("slot", F0, FR4)
    copper = lay["polys"] + [q["rect"] for q in lay["pads"]]
    assert _connected(copper) == set(range(len(copper)))
    x, y = lay["port"]["at"]
    inside = [r for r in copper if r[0] < x < r[2] and r[1] < y < r[3]]
    assert not inside
    left = max(r[2] for r in lay["polys"] if r[2] < x)
    right = min(r[0] for r in lay["polys"] if r[0] > x)
    assert right - left == pytest.approx(lay["length_mm"], abs=1e-3)
    assert (x - left) / (right - left) == pytest.approx(lay["feed_frac"], abs=1e-3)


@pytest.mark.parametrize(("call", "word"), [
    ({"structure": "patch"}, "structure"),
    ({"structure": "dipole", "feed": "sma"}, "feed"),
    ({"structure": "dipole", "ground_mm": [30, 40]}, "no ground plane"),
    ({"structure": "dipole", "feed_frac": 0.1}, "feed_frac"),
    ({"structure": "slot", "feed": "ufl"}, "u.FL"),
    ({"structure": "slot", "max_length_mm": 30}, "does not fold"),
    ({"structure": "slot", "ground_mm": [40, 40]}, "slot needs"),
    ({"structure": "dipole", "max_length_mm": 12.0}, "no fold fits"),
    ({"structure": "dipole", "max_width_mm": 2.0}, "max_width_mm"),
    ({"structure": "monopole", "ground_mm": [30]}, "ground_mm"),
    ({"structure": "monopole", "trace_width_mm": -1}, "trace_width_mm"),
    ({"structure": "monopole", "ground_mm": [2, 30]}, "ground_mm's width"),
    ({"structure": "slot", "trace_width_mm": 0}, "no trace"),
])
def test_bad_geometry_is_refused_by_name(call, word):
    with pytest.raises(ValueError, match=word):
        antenna_layout(call.pop("structure"), F0, FR4, **call)


@pytest.mark.parametrize(("spec", "word"), [
    ("kapton", "unknown substrate"), ({"base": "flex", "er": 3}, "'er'"),
    ({"eps_r": 3.3}, "missing"), ({"base": "flex", "thickness_mm": 0}, "thickness_mm"),
    ({"base": "flex", "coverlay": {"thickness_mm": 0.02}}, "epsilon_r"), (7, "substrate"),
])
def test_bad_substrates_are_refused_by_name(spec, word):
    with pytest.raises((ValueError, TypeError), match=word):
        resolve_substrate(spec)


def test_the_flex_preset_is_the_vendors_single_sided_build():
    """JLCPCB lists 0.12 mm finished for one 18 um layer on a 50 um core."""
    finished = FLEX["thickness_mm"] + FLEX["copper_mm"] + FLEX["coverlay"]["thickness_mm"]
    assert finished == pytest.approx(0.12, abs=0.005)


# --- the film's stand-in -----------------------------------------------------

WALL = {"shape": "wall", "material": {"eps_r": 2.8, "tan_delta": 0.01}, "thickness_mm": 1.5,
        "side": "bottom"}


def test_equivalent_slab_keeps_the_films_contrast_and_the_walls_place():
    lay = antenna_layout("dipole", F0, FLEX)
    slab, bodies, note = solver_substrate(
        FLEX, expand_environment([WALL], lay["outline"]), tuple(lay["outline"]), F0)
    assert note["how"] == "equivalent slab"
    # core 2.3 x 0.05 + coverlay 1.9 x 0.05 + the wall's first 0.25 mm x 1.8
    want = 1 + (2.3 * 0.05 + 1.9 * 0.05 + 1.8 * 0.25) / 0.3
    assert slab["eps_r"] == pytest.approx(want, abs=1e-4)
    # the wall's far face: 0.05 + 1.5 below the copper sheet, in the slab's frame
    # (board bottom = slab + one 0.1 mm copper cell under the sheet)
    assert bodies[0]["z_mm"][0] == pytest.approx(-(0.05 + 1.5) + 0.3 + 0.1)
    assert bodies[0]["x_mm"][0] == pytest.approx(lay["outline"][0] - 5.0)


@pytest.mark.parametrize("body", [
    {"material": "metal", "z_ref": "bottom", "z_mm": [-3.0, -0.1]},
    {"material": "abs", "z_ref": "bottom", "z_mm": [-3.0, -0.1]},      # covers half
    {"shape": "housing", "material": "abs", "gap_top_mm": 3.0, "gap_bottom_mm": 0.2},
])
def test_a_body_the_slab_cannot_stand_for_leaves_the_film_resolved(body):
    lay = antenna_layout("dipole", F0, FLEX)
    x0, y0, _x1, y1 = lay["outline"]
    b = dict(body)
    if b.get("shape") != "housing":
        b |= {"shape": "box", "x_mm": [x0, FEED_AT[0]], "y_mm": [y0, y1]}
    slab, bodies, note = solver_substrate(FLEX, [b], tuple(lay["outline"]), F0)
    assert slab is FLEX and bodies == [b]
    assert note["how"] == "as drawn" and note["why"]


def test_a_rigid_boards_laminate_is_kept_and_only_its_foil_thickens():
    slab, bodies, _ = solver_substrate(FR4, expand_environment([WALL], (0, 0, 9, 9)),
                                       (0, 0, 9, 9), F0)
    assert slab == {**FR4, "copper_mm": 0.1}
    # the wall still touches the laminate, 1.53 mm under the copper sheet
    assert bodies[0]["z_mm"] == pytest.approx([-1.4, 0.1])


@pytest.mark.parametrize(("wall", "word"), [
    ({**WALL, "wall_mm": 1}, "wall_mm"), ({**WALL, "side": "left"}, "side"),
    ({"shape": "wall", "material": "abs"}, "thickness_mm"),
])
def test_bad_walls_are_refused_by_name(wall, word):
    with pytest.raises(ValueError, match=word):
        expand_environment([wall], (0, 0, 1, 1))


# --- the file ------------------------------------------------------------------

CASES = {
    "flex_ufl_folded": ("dipole", FLEX, {"feed": "ufl", "max_length_mm": 35.0}),
    "flex_coax": ("dipole", FLEX, {}),
    "monopole_coax": ("monopole", FR4, {}),
    "monopole_ufl": ("monopole", FR4, {"feed": "ufl", "max_length_mm": 14.0}),
    "slot": ("slot", FR4, {}),
}


@pytest.mark.parametrize("name", CASES)
def test_port_and_stackup_round_trip_through_the_file(tmp_path, name):
    from silkroute.analysis.analysis.impedance import parse_stackup
    from silkroute.em.openems.ifa_result_view import port_from_board
    structure, sub, knobs = CASES[name]
    lay = antenna_layout(structure, F0, sub, **knobs)
    pcb = tmp_path / "a.kicad_pcb"
    board = emit_planar_antenna_board(lay, sub, pcb)
    first = pcb.read_bytes()
    assert gap_port_from_board(pcb) == board["port"] == lay["port"]
    # A reader of the vertical port may know gap ports or find none; it must
    # never hand back a port of the wrong kind.
    seen = port_from_board(pcb, "AE1")
    assert seen is None or seen["port"].get("gap_mm") == lay["port"]["gap_mm"]
    diel = [ly for ly in parse_stackup(pcb) if ly.kind == "dielectric"]
    assert [(d.thickness_mm, d.eps_r) for d in diel] == [(sub["thickness_mm"], sub["eps_r"])]
    emit_planar_antenna_board(lay, sub, pcb)
    assert pcb.read_bytes() == first


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli absent")
@pytest.mark.parametrize("name", CASES)
def test_kicads_drc_is_clean(tmp_path, name):
    from silkroute.authoring.project_file import ensure_project_file
    structure, sub, knobs = CASES[name]
    pcb = tmp_path / "a.kicad_pcb"
    emit_planar_antenna_board(antenna_layout(structure, F0, sub, **knobs), sub, pcb)
    assert ensure_project_file(
        pcb, fab_profile="flex_2layer" if sub is FLEX else "jlcpcb_2layer")["ok"]
    rep = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "--refill-zones", "-o", str(rep), str(pcb)], check=True, capture_output=True)
    doc = json.loads(rep.read_text())
    assert not doc["violations"] and not doc["unconnected_items"]


@pytest.mark.parametrize("name", ["flex_coax", "monopole_coax", "slot"])
def test_the_static_antenna_rules_pass(tmp_path, name):
    from silkroute.em.openems.antenna_gate import antenna_gate
    structure, sub, knobs = CASES[name]
    pcb = tmp_path / "a.kicad_pcb"
    emit_planar_antenna_board(antenna_layout(structure, F0, sub, **knobs), sub, pcb)
    rep = antenna_gate(pcb, antenna_ref="AE1", f0_hz=F0, rules_only=True, write_verdict=False)
    assert rep["reasons"] == []


@pytest.mark.parametrize("structure", ["dipole", "monopole"])
def test_no_pad_hides_under_another(structure):
    """openEMS drops a primitive that a second one covers, and calls the run unhealthy."""
    lay = antenna_layout(structure, F0, FLEX if structure == "dipole" else FR4, feed="ufl")
    pads = [q["rect"] for q in lay["pads"] + lay["connector"]["pads"]]
    for a in pads:
        for b in pads:
            assert a is b or not (b[0] <= a[0] and b[1] <= a[1] and a[2] <= b[2] and a[3] <= b[3])


def test_start_lengths_scale_with_wavelength():
    ratio = start_length_mm("dipole", 1e9, FLEX) / start_length_mm("dipole", 2e9, FLEX)
    assert math.isclose(ratio, 2.0, rel_tol=1e-9)

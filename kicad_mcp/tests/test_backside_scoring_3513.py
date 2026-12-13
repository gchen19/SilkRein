"""SR-3513 — the placer and the recipe binder read a back-side part where the board
file has it.

Three placer paths move a part to the back after it has been packed as a
front-side part (a ``side="opposite"`` companion, ``relocate_backside``, the
enclosure head-room flip). Until SR-3513 the placer kept the front-side part to
the end, so everything after the decision — the legalizer, the pad-short guard,
the decoupler distances, the reported score — read the front-side pads, and
``BoardPlacement.apply_to`` mirrored the footprint afterwards. Measured on the
specs below: pins 1/3/4/6 of a SOT-23-6 sit 1.9 mm from where they were scored,
pins 1/4/5/8 of a SOIC-8 3.81 mm, and the reported HPWL is off by up to 3.4 mm
(34.65 reported against 31.28 emitted).

Since SR-3513 an ``opposite`` companion and a relocated part are back-side parts
from before the pack (``back_side_settle.pack_on_back``), and an enclosure flip
turns the part in place when it is decided (``settle_on_back``).

The recipe binder read the IC's footprint by name, so for an IC on the back it
took a QFN's N row for its S row (2.7 mm on a QFN-16): a side hint naming the
edge the pin is on in the file was dropped with a warning, and one naming the
opposite edge was kept.

Every test here uses a CHIRAL footprint: a two-pad chip is its own mirror
image and cannot tell the two readings apart.
"""
from __future__ import annotations

import math
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from silkroute.analysis.authoring.circuit_to_netgraph import circuit_to_netgraph
from silkroute.core import sexpr
from silkroute.core.constraints import Constraint, Constraints
from silkroute.layout.authoring.pcb.back_side_settle import parts_as_placed, settle_on_back
from silkroute.layout.authoring.recipes.schema import LayoutRecipe

from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig, place_board
from kicad_mcp.authoring.pcb.board_score import BoardScore, board_hpwl
from kicad_mcp.authoring.pcb.placer_types import BoardPlacement
from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec
from kicad_mcp.authoring.recipes import binder
from kicad_mcp.authoring.recipes.compiler import compile_recipes

LIB = Path(__file__).parent / "fixtures" / "backside_flip_3506" / "lib"
OFF_CENTRE = "Flip3506:Chiral"      # courtyard centre 0.35, -0.15 off the origin

#: footprint -> (pin count, how far its worst pad moves when it is mirrored in place)
CHIRAL = {"SOT-23-6": (6, 1.9), "SOIC-8": (8, 3.81)}
PATHS = ("opposite", "relocate", "enclosure")


@pytest.fixture(autouse=True)
def _own_library(monkeypatch):
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(LIB))


# ---- the board --------------------------------------------------------------

def _spec(fp: str, n_pins: int) -> dict:
    """U1 a hub, U2 the chiral part that gets flipped, wired pin for pin so that
    mirroring U2 changes real net lengths."""
    return {
        "parts": [
            {"ref": "U1", "value": "HUB", "footprint": "SOIC-8"},
            {"ref": "U2", "value": "CHIRAL", "footprint": fp},
            {"ref": "R1", "value": "10k", "footprint": "0603"},
            {"ref": "R2", "value": "10k", "footprint": "0603"},
            {"ref": "C1", "value": "100n", "footprint": "0603"},
            {"ref": "C2", "value": "100n", "footprint": "0603"},
        ],
        "nets": [
            {"name": "A", "nodes": [["U1", "1"], ["U2", "1"], ["R1", "1"]]},
            {"name": "B", "nodes": [["U1", "2"], ["U2", "3"], ["R2", "1"]]},
            {"name": "C", "nodes": [["U1", "7"], ["U2", str(n_pins)], ["C1", "1"]]},
            {"name": "D", "nodes": [["U1", "8"], ["U2", str(n_pins - 2)], ["C2", "1"]]},
            {"name": "GND", "nodes": [["U1", "4"], ["U2", "2"], ["R1", "2"], ["R2", "2"],
                                      ["C1", "2"], ["C2", "2"]]},
        ],
        "board": {"size_mm": [40, 30], "origin_mm": [0, 0]},
    }


_ENCLOSURE = {"internal_size_mm": [50, 40, 6.0], "standoff_height_mm": 3.0,
              "top_clearance_mm": 0.5, "bottom_clearance_mm": 0.5}


def _place(path: str, circuit):
    """``circuit`` placed with U2 moved to the back by ``path``."""
    if path == "opposite":
        return place_board(
            circuit, config=BoardPlacerConfig(backside_opposite=True),
            constraints=Constraints(version=1, path=Path("x"), fixed={
                "U2": Constraint(ref="U2", relative_to="U1", relative_pin="1",
                                 side="opposite", max_dist_mm=4.0)}))
    if path == "relocate":
        return place_board(circuit, config=BoardPlacerConfig(
            backside_relocate_refs=frozenset({"U2"})))
    # Top budget 6 - (3 + 1.6) - 0.5 = 0.9 mm, bottom 3 - 0.5 = 2.5 mm: a 2 mm
    # U2 busts the top and fits below; the 0.5 mm parts stay where they are.
    return place_board(circuit, enclosure=_ENCLOSURE, part_heights={
        "U2": 2.0, "U1": 0.5, "R1": 0.5, "R2": 0.5, "C1": 0.5, "C2": 0.5})


# ---- the emitted file, read without the product's own pad parser ------------

def _file_pads(pcb: Path) -> dict[tuple[str, str], tuple[float, float]]:
    """``(ref, pad) -> world centre`` from the board file: a pad is at
    ``footprint_at + R(-rot) · pad_at`` on either side (SR-3459)."""
    out: dict[tuple[str, str], tuple[float, float]] = {}
    for fp in sexpr.find_all(sexpr.load(pcb), "footprint"):
        ref = next(str(n[2]) for n in sexpr.find_all(fp, "property")
                   if str(n[1]) == "Reference")
        at = sexpr.first(fp, "at")
        fx, fy = float(at[1]), float(at[2])
        t = math.radians(-(float(at[3]) if len(at) > 3 else 0.0))
        for pad in sexpr.find_all(fp, "pad"):
            pat = sexpr.first(pad, "at")
            px, py = float(pat[1]), float(pat[2])
            out.setdefault((ref, str(pad[1])), (
                fx + px * math.cos(t) - py * math.sin(t),
                fy + px * math.sin(t) + py * math.cos(t)))
    return out


def _layer_of(pcb: Path, ref: str) -> str:
    for fp in sexpr.find_all(sexpr.load(pcb), "footprint"):
        if any(str(n[1]) == "Reference" and str(n[2]) == ref
               for n in sexpr.find_all(fp, "property")):
            return str(sexpr.first(fp, "layer")[1])
    raise AssertionError(ref)


def _emit(placement, circuit, tmp_path: Path) -> tuple[Path, object]:
    placed = placement.apply_to(circuit)
    pcb = tmp_path / "placed.kicad_pcb"
    build_pcb(placed, pcb)
    return pcb, placed


def _scorer_pads(placement, circuit, ref: str) -> dict[str, tuple[float, float]]:
    """The pads the placer holds for ``ref`` when it scores."""
    part = next(p for p in parts_as_placed(placement, circuit.parts) if p.ref == ref)
    return geom.pad_world_positions(
        part, at=placement.positions[ref],
        rot_deg=placement.rotations.get(ref, part.rotation_deg))


# ---- 1. each late-flip path --------------------------------------------------

@pytest.mark.parametrize("fp", list(CHIRAL))
@pytest.mark.parametrize("path", PATHS)
def test_a_late_flipped_chiral_part_is_scored_where_the_file_has_it(path, fp, tmp_path):
    n_pins, mirror_mm = CHIRAL[fp]
    circuit = parse_spec(_spec(fp, n_pins), strict=False)
    placement = _place(path, circuit)
    assert "U2" in placement.backside_refs, path
    assert "U2" in placement.back_posed_refs, path

    pcb, placed = _emit(placement, circuit, tmp_path)
    assert _layer_of(pcb, "U2") == "B.Cu"
    file_pads = _file_pads(pcb)
    scored = _scorer_pads(placement, circuit, "U2")
    assert len(scored) == n_pins
    for num, xy in scored.items():
        assert xy == pytest.approx(file_pads[("U2", num)], abs=1e-6), (path, fp, num)

    # … and the front-side reading of the same pose is NOT the file: the part is
    # chiral, so this test cannot pass on a footprint that is its own mirror.
    front = next(p for p in circuit.parts if p.ref == "U2")
    as_front = geom.pad_world_positions(
        front, at=placement.positions["U2"], rot_deg=placement.rotations["U2"])
    worst = max(math.dist(as_front[n], file_pads[("U2", n)]) for n in as_front)
    assert worst == pytest.approx(mirror_mm, abs=1e-6)

    # The score the placement reports is the score of the emitted board.
    emitted = list(placed.parts)
    hpwl = board_hpwl(emitted, {p.ref: tuple(p.pcb_at_mm) for p in emitted},
                      {p.ref: p.pcb_rotation_deg for p in emitted}, circuit.nets)
    assert placement.score.hpwl == pytest.approx(hpwl, abs=1e-9)


@pytest.mark.parametrize("path", PATHS)
def test_an_off_centre_part_is_emitted_at_the_pose_the_placer_holds(path, tmp_path):
    """The off-centre footprint: ``back_pose_in_place`` moves its origin, and
    the pose must be turned exactly once — by the placer, not again by
    ``apply_to``."""
    circuit = parse_spec(_spec(OFF_CENTRE, 6), strict=False)
    placement = _place(path, circuit)
    assert "U2" in placement.back_posed_refs
    pcb, placed = _emit(placement, circuit, tmp_path)
    u2 = next(p for p in placed.parts if p.ref == "U2")
    assert tuple(u2.pcb_at_mm) == pytest.approx(placement.positions["U2"])
    assert u2.pcb_rotation_deg == pytest.approx(placement.rotations["U2"])
    file_pads = _file_pads(pcb)
    for num, xy in _scorer_pads(placement, circuit, "U2").items():
        assert xy == pytest.approx(file_pads[("U2", num)], abs=1e-6), (path, num)


@pytest.mark.parametrize("fp", list(CHIRAL))
@pytest.mark.parametrize("refine", [False, True])
def test_a_relocated_part_is_placed_as_the_back_side_part_it_is(fp, refine):
    """The relocation set is known before anything is packed, so the part goes
    through the whole cascade — and the refine — exactly as a part the spec put
    on the back does."""
    n_pins, _mm = CHIRAL[fp]
    moved = place_board(parse_spec(_spec(fp, n_pins), strict=False), config=BoardPlacerConfig(
        backside_relocate_refs=frozenset({"U2"}), refine=refine))
    declared = _spec(fp, n_pins)
    declared["parts"][1]["layer"] = "B.Cu"
    spec_back = place_board(parse_spec(declared, strict=False),
                            config=BoardPlacerConfig(refine=refine))
    assert moved.positions == spec_back.positions
    assert moved.rotations == spec_back.rotations
    assert moved.score.hpwl == spec_back.score.hpwl
    assert moved.back_posed_refs == frozenset({"U2"})
    assert spec_back.back_posed_refs == frozenset()


@pytest.mark.parametrize("fp, face", [("SOT-23-6", "1"), ("SOT-23-6", "3"), ("SOT-23-6", "6"),
                                      ("SOIC-8", "1"), ("SOIC-8", "3"), ("SOIC-8", "8")])
def test_an_opposite_companion_faces_its_pin_with_the_pads_it_will_have(fp, face, tmp_path):
    """``orient`` + ``face_pad`` turn a companion so that pad faces the anchor
    pin. Turned as a front-side part and mirrored afterwards, a chiral
    companion ended with ANOTHER pad nearest the pin (pad 3 at 2.25 mm and the
    face pad 1 at 3.76 mm on a SOT-23-6; 2.35 against 5.51 mm on a SOIC-8)."""
    n_pins, _mm = CHIRAL[fp]
    circuit = parse_spec(_spec(fp, n_pins), strict=False)

    def face_pad_run(side: str) -> tuple[str, dict[str, float]]:
        placement = place_board(
            circuit, config=BoardPlacerConfig(backside_opposite=True),
            constraints=Constraints(version=1, path=Path("x"), fixed={
                "U2": Constraint(ref="U2", relative_to="U1", relative_pin="1", side=side,
                                 max_dist_mm=4.0, orient=True, face_pad=face)}))
        out = tmp_path / side
        out.mkdir()
        pcb, _placed = _emit(placement, circuit, out)
        pads = _file_pads(pcb)
        pin = pads[("U1", "1")]
        return _layer_of(pcb, "U2"), {num: math.dist(xy, pin)
                                      for (ref, num), xy in pads.items() if ref == "U2"}

    layer, dist = face_pad_run("opposite")
    assert layer == "B.Cu"
    assert min(dist, key=dist.get) == face
    # … and as near as the same companion gets on the front
    front_layer, front = face_pad_run("near")
    assert front_layer == "F.Cu"
    assert dist[face] == pytest.approx(front[face], abs=1e-6)


def test_a_companion_is_seated_at_the_pin_an_enclosure_flip_moves(tmp_path):
    """The enclosure flip is decided from the final XY, after a companion was
    seated at its IC pin. Flipping a chiral IC moves that pin (3.81 mm on a
    SOIC-8). Before SR-3519 the companion stayed where the pin had been — 2.0 mm
    from its pin became 5.8 mm, which SR-3513 made the score report as a
    ``relative_anchor_violation``. Since SR-3519 a flip that moves pads re-runs
    the cascade with the IC on the back from the start, so the cap is seated at
    the pin the file has (the eight rows: ``test_enclosure_side_first_3519``)."""
    circuit = parse_spec(_spec("SOT-23-6", 6), strict=False)
    anchor = Constraints(version=1, path=Path("x"), fixed={
        "C1": Constraint(ref="C1", relative_to="U1", relative_pin="1", side="near",
                         max_dist_mm=2.0, orient=True, face_pad="1")})
    low = {"U1": 0.5, "U2": 0.5, "R1": 0.5, "R2": 0.5, "C1": 0.5, "C2": 0.5}

    def run(heights, out: Path):
        placement = place_board(circuit, constraints=anchor, enclosure=_ENCLOSURE,
                                part_heights=heights)
        out.mkdir()
        pcb, _placed = _emit(placement, circuit, out)
        pads = _file_pads(pcb)
        kinds = [v.kind for v in placement.score.constraint_violations]
        return placement, pcb, math.dist(pads[("C1", "1")], pads[("U1", "1")]), kinds

    kept, _pcb, near_mm, kinds = run(low, tmp_path / "low")
    assert kept.backside_refs == frozenset() and kinds == []
    flipped, pcb, seated_mm, kinds = run({**low, "U1": 2.0}, tmp_path / "tall")
    assert _layer_of(pcb, "U1") == "B.Cu"
    assert flipped.back_posed_refs == frozenset({"U1"})
    assert seated_mm == pytest.approx(near_mm, abs=1e-6) and seated_mm <= 2.0
    assert kinds == []


def _gerber_pads(cli: str, pcb: Path) -> dict[tuple[str, str], tuple[float, float]]:
    """KiCad's own reading of the back copper: the X2 ``TO.P,<ref>,<pad>``
    attribute and the flash that follows it."""
    gdir = pcb.parent / "gbr"
    gdir.mkdir()
    subprocess.run([cli, "pcb", "export", "gerbers", "--layers", "B.Cu",
                    "--no-protel-ext", "-o", f"{gdir}/", str(pcb)],
                   capture_output=True, check=False, timeout=300)
    out: dict[tuple[str, str], tuple[float, float]] = {}
    for gbr in gdir.glob("*.gbr"):
        text = gbr.read_text()
        fmt = re.search(r"%FSLAX\d(\d)Y", text)
        if fmt is None:
            continue
        div = 10 ** int(fmt.group(1))
        cur = None
        for line in text.splitlines():
            attr = re.match(r"%TO\.P,([^,]+),([^,*]+)", line)
            if attr:
                cur = (attr.group(1), attr.group(2))
            elif line.startswith("%TD"):
                cur = None
            else:
                flash = re.match(r"X(-?\d+)Y(-?\d+)D03\*", line)
                if flash and cur:
                    out[cur] = (int(flash.group(1)) / div, -int(flash.group(2)) / div)
    return out


@pytest.mark.parametrize("path", PATHS)
def test_kicad_flashes_the_pads_where_the_placer_scored_them(path, tmp_path):
    cli = shutil.which("kicad-cli")
    if cli is None:
        pytest.skip("kicad-cli not installed")
    circuit = parse_spec(_spec("SOT-23-6", 6), strict=False)
    placement = _place(path, circuit)
    pcb, _placed = _emit(placement, circuit, tmp_path)
    flashed = _gerber_pads(cli, pcb)
    if not flashed:
        pytest.skip("kicad-cli wrote no pad attributes")
    for num, xy in _scorer_pads(placement, circuit, "U2").items():
        assert xy == pytest.approx(flashed[("U2", num)], abs=1e-4), (path, num)


# ---- 2. what must not move ---------------------------------------------------

@pytest.mark.parametrize("fp", ["0603", "0402"])
@pytest.mark.parametrize("rot", [0.0, 90.0, 180.0, 270.0])
def test_settling_a_chip_passive_changes_its_layer_and_nothing_else(fp, rot):
    """Every late flip before SR-3513 was a two-pad passive: same pose, same pads."""
    circuit = parse_spec({"parts": [{"ref": "C1", "value": "X", "footprint": fp}],
                          "nets": []}, strict=False)
    parts = list(circuit.parts)
    by_ref = {p.ref: p for p in parts}
    positions, rotations = {"C1": (12.5, 7.25)}, {"C1": rot}
    before = geom.pad_world_positions(parts[0], at=positions["C1"], rot_deg=rot)
    done = settle_on_back({"C1"}, parts, by_ref, positions, rotations)
    assert done == frozenset({"C1"})
    assert (positions, rotations) == ({"C1": (12.5, 7.25)}, {"C1": rot})
    assert parts[0].layer == "B.Cu" and by_ref["C1"] is parts[0]
    assert geom.pad_world_positions(parts[0], at=positions["C1"], rot_deg=rot) == before
    # asked again, or for a part the spec already put on the back: nothing
    assert settle_on_back({"C1"}, parts, by_ref, positions, rotations, done) == done
    assert (positions, rotations) == ({"C1": (12.5, 7.25)}, {"C1": rot})


def test_a_board_with_no_flip_is_placed_as_before():
    circuit = parse_spec(_spec("SOT-23-6", 6), strict=False)
    placement = place_board(circuit)
    assert placement.backside_refs == frozenset()
    assert placement.back_posed_refs == frozenset()
    assert parts_as_placed(placement, circuit.parts) == list(circuit.parts)
    placed = placement.apply_to(circuit)
    assert {p.layer for p in placed.parts} == {"F.Cu"}


def test_apply_to_still_turns_a_part_the_placement_holds_as_a_front_part():
    """A hand-built placement, or a cap put under an array after the cascade:
    ``backside_refs`` without ``back_posed_refs`` keeps the SR-3506 behaviour."""
    circuit = parse_spec({"parts": [
        {"ref": "U1", "value": "X", "footprint": OFF_CENTRE, "at_mm": [40, 30]},
        {"ref": "U2", "value": "X", "footprint": OFF_CENTRE, "at_mm": [60, 30]},
    ], "nets": []})
    front = {p.ref: p for p in circuit.parts}
    back_at, back_rot = geom.back_pose_in_place(front["U2"], at=(60.0, 30.0), rot_deg=90.0)
    placement = BoardPlacement(
        positions={"U1": (40.0, 30.0), "U2": back_at},
        rotations={"U1": 90.0, "U2": back_rot},
        outline_bbox=(0.0, 0.0, 120.0, 60.0), score=BoardScore(),
        backside_refs=frozenset({"U1", "U2"}), back_posed_refs=frozenset({"U2"}))
    by_ref = {p.ref: p for p in placement.apply_to(circuit).parts}
    want_at, want_rot = geom.back_pose_in_place(front["U1"], at=(40.0, 30.0), rot_deg=90.0)
    assert by_ref["U1"].pcb_at_mm == pytest.approx(want_at)
    assert by_ref["U1"].pcb_rotation_deg == pytest.approx(want_rot)
    assert tuple(want_at) != pytest.approx((40.0, 30.0))     # it did have to move
    # U2 was already at its back-side pose: emitted there, not turned again
    assert by_ref["U2"].pcb_at_mm == pytest.approx(back_at)
    assert by_ref["U2"].pcb_rotation_deg == pytest.approx(back_rot)
    assert {p.layer for p in by_ref.values()} == {"B.Cu"}
    assert [p.layer for p in parts_as_placed(placement, circuit.parts)] == ["F.Cu", "B.Cu"]


# ---- 3. the recipe binder ----------------------------------------------------

# QFN-16: pins 13-16 on the front-side footprint's N row (y = -1.35), 5-8 on
# its S row, 1-4 W, 9-12 E.
_VIN, _SW, _GND, _FB = "14", "6", "2", "11"


def _buck_spec(layer: str, vin2: str | None = None) -> dict:
    vin = [["U1", _VIN], ["C1", "1"], ["C2", "1"]]
    if vin2:
        vin.insert(1, ["U1", vin2])
    return {"parts": [
        {"ref": "U1", "value": "BUCK3513", "footprint": "QFN-16", "layer": layer},
        {"ref": "C1", "value": "10u", "footprint": "0603"},
        {"ref": "C2", "value": "10u", "footprint": "0603"},
        {"ref": "L1", "value": "2u2", "footprint": "0805"},
        {"ref": "C3", "value": "22u", "footprint": "0603"},
        {"ref": "R1", "value": "100k", "footprint": "0603"},
    ], "nets": [
        {"name": "VIN", "nodes": vin},
        {"name": "SW", "nodes": [["U1", _SW], ["L1", "1"]]},
        {"name": "VOUT", "nodes": [["L1", "2"], ["C3", "1"], ["R1", "1"]]},
        {"name": "FB", "nodes": [["U1", _FB], ["R1", "2"]]},
        {"name": "GND", "nodes": [["U1", _GND], ["C1", "2"], ["C2", "2"], ["C3", "2"]]},
    ], "board": {"size_mm": [30, 30], "origin_mm": [0, 0]}}


def _recipe(vin_hint: str | None, sw_hint: str | None, n_vin: int = 1) -> dict:
    comps = [{"net_role": "VIN", "role": "decouple", "side": "near", "max_dist_mm": 3.0,
              **({"side_hint": vin_hint} if vin_hint else {})} for _ in range(n_vin)]
    comps.append({"net_role": "SW", "role": "inductor", "side": "near", "max_dist_mm": 4.0,
                  **({"side_hint": sw_hint} if sw_hint else {})})
    return {"name": "probe 3513", "part_match": {"value_regex": "BUCK3513"},
            "pin_map": {"VIN": _VIN, "SW": _SW, "GND": _GND, "FB": _FB},
            "companions": comps, "hot_loop": ["VIN", "SW", "GND"]}


def _edge_in_file(pcb_pads, centre, pin: str, half: float = 1.35) -> str:
    dx = pcb_pads[("U1", pin)][0] - centre[0]
    dy = pcb_pads[("U1", pin)][1] - centre[1]
    dist = {"W": dx + half, "E": half - dx, "N": dy + half, "S": half - dy}
    return min(dist, key=dist.get)


@pytest.mark.parametrize("layer", ["F.Cu", "B.Cu"])
def test_the_binder_reads_a_pin_on_the_edge_the_file_has_it_on(layer, tmp_path):
    circuit = parse_spec(_buck_spec(layer, vin2="7"), strict=False)
    graph = circuit_to_netgraph(circuit)
    binder._note_sides(graph, circuit)
    pad_geom = binder._ic_pad_geometry(graph, "U1")

    compiled = compile_recipes(circuit, [_recipe(None, None)])
    placement = place_board(circuit, constraints=compiled.constraints)
    pcb, placed = _emit(placement, circuit, tmp_path)
    ic = next(p for p in placed.parts if p.ref == "U1")
    assert ic.layer == layer and ic.pcb_rotation_deg == 0.0
    file_pads = _file_pads(pcb)
    for pin in (_VIN, _SW, _GND, _FB, "7"):
        assert binder._pin_natural_edge(pad_geom, pin) == \
            _edge_in_file(file_pads, ic.pcb_at_mm, pin), (layer, pin)
        bx, by = pad_geom[0][pin]
        assert (ic.pcb_at_mm[0] + bx, ic.pcb_at_mm[1] + by) == \
            pytest.approx(file_pads[("U1", pin)], abs=1e-6)
    # the two rows have changed places on the back, and only there
    assert binder._pin_natural_edge(pad_geom, _VIN) == ("N" if layer == "F.Cu" else "S")
    assert binder._pin_natural_edge(pad_geom, _SW) == ("S" if layer == "F.Cu" else "N")


@pytest.mark.parametrize("layer, kept, dropped", [
    ("F.Cu", ("N", "S"), ("S", "N")),
    ("B.Cu", ("S", "N"), ("N", "S")),
])
def test_a_side_hint_is_judged_against_the_pins_edge_in_the_file(layer, kept, dropped):
    """``kept``: (VIN hint, SW hint) naming each pin's own edge on that side —
    bound as given, no warning. ``dropped``: the opposite edges — unreachable
    for a perimeter pin, dropped with the warning."""
    circuit = parse_spec(_buck_spec(layer), strict=False)
    ok = binder.bind_recipe(circuit, LayoutRecipe.from_dict(_recipe(*kept)))[0]
    assert ok.warnings == []
    assert {bc.ref: bc.side_hint for bc in ok.companions} == {
        "C1": kept[0], "C2": kept[0], "L1": kept[1]}

    bad = binder.bind_recipe(circuit, LayoutRecipe.from_dict(_recipe(*dropped)))[0]
    assert len(bad.warnings) == 2
    assert all("points away from the pin's package edge" in w for w in bad.warnings)
    assert {bc.side_hint for bc in bad.companions} == {None}


@pytest.mark.parametrize("layer", ["F.Cu", "B.Cu"])
def test_a_split_rail_hint_names_the_edge_its_cap_is_placed_on(layer, tmp_path):
    """Two input caps over a VIN that spans the N and the S row: the binder
    points each cap's hint at its pin's edge, and that is where the cap lands."""
    circuit = parse_spec(_buck_spec(layer, vin2="7"), strict=False)
    compiled = compile_recipes(circuit, [_recipe(None, None, n_vin=2)])
    caps = {bc.ref: bc for bc in compiled.bound[0].companions if bc.role == "decouple"}
    assert {bc.ic_pin for bc in caps.values()} == {_VIN, "7"}
    placement = place_board(circuit, constraints=compiled.constraints)
    pcb, placed = _emit(placement, circuit, tmp_path)
    ic = next(p for p in placed.parts if p.ref == "U1")
    file_pads = _file_pads(pcb)
    for ref, bc in caps.items():
        assert bc.side_hint == _edge_in_file(file_pads, ic.pcb_at_mm, bc.ic_pin), (layer, ref)
        cap = next(p for p in placed.parts if p.ref == ref)
        landed = "S" if cap.pcb_at_mm[1] > ic.pcb_at_mm[1] else "N"
        assert landed == bc.side_hint, (layer, ref)


def test_a_dual_row_ic_reads_the_same_edges_on_either_side():
    """A SOIC's pins are on W and E, which the back-side mirror leaves alone."""
    edges = {}
    for layer in ("F.Cu", "B.Cu"):
        circuit = parse_spec({"parts": [{"ref": "U1", "value": "X", "footprint": "SOIC-8",
                                         "layer": layer}], "nets": []}, strict=False)
        graph = circuit_to_netgraph(circuit)
        binder._note_sides(graph, circuit)
        pad_geom = binder._ic_pad_geometry(graph, "U1")
        edges[layer] = {str(n): binder._pin_natural_edge(pad_geom, str(n))
                        for n in range(1, 9)}
    assert edges["F.Cu"] == edges["B.Cu"]
    assert set(edges["F.Cu"].values()) == {"W", "E"}

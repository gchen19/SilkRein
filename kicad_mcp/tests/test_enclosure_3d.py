"""Enclosure → solid spec for mechanical-CAD 3D verification (issue SR-90).

Same fixture board as ``test_enclosure_fit``: 30×20 mm outline at
(95, 45)–(125, 65), core 1.53 mm + 0.035 mm copper each side (build_pcb's
emitted stackup), three 0603 parts. Hand-computed board-STEP-frame numbers:

* x_step = x_board, y_step = -y_board → outline AABB (95, -65, 125, -45).
* substrate z ∈ [0, 1.53]; component seat planes at
  1.53 + 0.035 + 0.05 = 1.615 (top) and -(0.035 + 0.05) = -0.085 (bottom).

Demo enclosure: 40×30×11 cavity, board pinned at offset (5, 5), standoff 3.
Cavity→STEP translations: x_off = 95 - 5 = 90, y_off = -65 - 5 = -70.
top_space = 11 - 3 - 1.6 = 6.4 → z_floor = -0.085 - 3 = -3.085,
z_ceiling = 1.615 + 6.4 = 8.015.

The two integration tests at the bottom pin the frame convention against a
REAL ``kicad-cli pcb export step`` run — board origin alignment is the trap
this module exists to state explicitly, so it is enforced by measurement,
not assumed.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_pcb
from kicad_mcp.enclosure import check_enclosure_fit
from kicad_mcp.enclosure_3d import (
    KICAD_STEP_SEAT_EXTRA_MM,
    board_step_frame,
    enclosure_to_solid_spec,
)
from kicad_mcp.threed.heights import step_bbox_mm

requires_kicad_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not installed",
)

_SPEC = {
    "parts": [
        {"ref": "U1", "value": "R", "footprint": "0603", "at_mm": [100, 50]},
        {"ref": "J1", "value": "CONN", "footprint": "0603",
         "at_mm": [124, 55], "rotation_deg": 90},
        {"ref": "C2", "value": "C", "footprint": "0603",
         "at_mm": [110, 60], "layer": "B.Cu"},
    ],
    "nets": [
        {"name": "SIG", "nodes": [["U1", "1"], ["J1", "1"], ["C2", "1"]]},
        {"name": "GND", "nodes": [["U1", "2"], ["J1", "2"], ["C2", "2"]]},
    ],
    "board": {"size_mm": [30, 20], "origin_mm": [95, 45]},
}

_ENCLOSURE = {
    "name": "demo",
    "internal_size_mm": [40, 30, 11],
    "standoff_height_mm": 3.0,
    "board_offset_mm": [5, 5],
    "board_xy_clearance_mm": 0.5,
    "top_clearance_mm": 0.5,
    "bottom_clearance_mm": 0.5,
    "zones": [
        {"name": "display", "rect_mm": [2, 2, 20, 28],
         "max_height_mm": 1.0, "side": "top"},
    ],
    "keepouts": [
        {"name": "rib", "rect_mm": [24, 4, 26, 26], "z_mm": [0, 2.5]},
    ],
    "port_windows": [
        {"ref": "J1", "wall": "east", "center_mm": 15, "width_mm": 8,
         "max_setback_mm": 6.0, "name": "usb"},
    ],
    "boss_positions": [
        {"at_mm": [8, 8], "keepout_diameter_mm": 5.0, "name": "sw"},
    ],
}

SEAT_TOP = 1.53 + 0.035 + KICAD_STEP_SEAT_EXTRA_MM        # 1.615
SEAT_BOT = -(0.035 + KICAD_STEP_SEAT_EXTRA_MM)            # -0.085


@pytest.fixture(scope="module")
def board(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("enc3d") / "board.kicad_pcb"
    build_pcb(_SPEC, out)
    return out


@pytest.fixture(scope="module")
def spec(board: Path) -> dict:
    return enclosure_to_solid_spec(_ENCLOSURE, board)


def _solid(spec: dict, name: str) -> dict:
    hits = [s for s in spec["solids"] if s["name"] == name]
    assert hits, f"no solid named {name!r}"
    return hits[0]


# ---------------------------------------------------------------------------
# board_step_frame
# ---------------------------------------------------------------------------


def test_frame_xy_is_y_negated(board: Path) -> None:
    f = board_step_frame(board)
    assert f.outline_board_mm == (95.0, 45.0, 125.0, 65.0)
    assert f.xy_bbox_mm == (95.0, -65.0, 125.0, -45.0)


def test_frame_z_stack_from_stackup(board: Path) -> None:
    f = board_step_frame(board)
    assert f.substrate_z_mm == (0.0, 1.53)
    assert f.seat_top_z_mm == pytest.approx(SEAT_TOP)
    assert f.seat_bottom_z_mm == pytest.approx(SEAT_BOT)
    assert f.board_thickness_mm == 1.6
    assert not f.warnings


def test_frame_no_stackup_fallback(board: Path, tmp_path: Path) -> None:
    """Without a stackup section the substrate falls back to
    thickness - 2×0.035 and says so."""
    text = board.read_text()
    start = text.index("(stackup")
    depth = 0
    i = start
    while True:
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                break
        i += 1
    stripped = tmp_path / "nostack.kicad_pcb"
    stripped.write_text(text[:start] + text[i + 1:])
    f = board_step_frame(stripped)
    assert f.substrate_z_mm == (0.0, pytest.approx(1.6 - 2 * 0.035))
    assert any("no stackup" in w for w in f.warnings)


def test_frame_requires_outline(tmp_path: Path) -> None:
    empty = tmp_path / "empty.kicad_pcb"
    empty.write_text('(kicad_pcb (version 20241229) (general (thickness 1.6)))')
    with pytest.raises(ValueError, match="Edge.Cuts"):
        board_step_frame(empty)


def test_frame_substrate_box_is_import_gate(board: Path) -> None:
    d = board_step_frame(board).to_dict()
    assert d["substrate_box_mm"] == [95.0, -65.0, 0.0, 125.0, -45.0, 1.53]
    assert d["units"] == "mm"


# ---------------------------------------------------------------------------
# enclosure_to_solid_spec — hand-computed geometry
# ---------------------------------------------------------------------------


def test_cavity_to_step_translations(spec: dict) -> None:
    c = spec["cavity_to_step"]
    assert c["x_offset_mm"] == 90.0
    assert c["y_offset_mm"] == -70.0
    assert c["z_floor_mm"] == pytest.approx(SEAT_BOT - 3.0)          # -3.085
    assert c["z_ceiling_mm"] == pytest.approx(SEAT_TOP + 6.4)        # 8.015


def test_lid_and_floor_boxes(spec: dict) -> None:
    lid = _solid(spec, "lid")
    # cavity (0,0)-(40,30) → step (90,-70)-(130,-40), walls 2 mm proud.
    assert lid["box_mm"] == [88.0, -72.0, 8.015, 132.0, -38.0, 10.015]
    floor = _solid(spec, "floor")
    assert floor["box_mm"] == [88.0, -72.0, -5.085, 132.0, -38.0, -3.085]


def test_wall_ring_disjoint_and_placed(spec: dict) -> None:
    walls = {s["name"]: s["box_mm"] for s in spec["solids"]
             if s["role"] == "wall"}
    assert walls["wall_west"] == [88.0, -72.0, -3.085, 90.0, -38.0, 8.015]
    assert walls["wall_east"] == [130.0, -72.0, -3.085, 132.0, -38.0, 8.015]
    assert walls["wall_south"] == [90.0, -72.0, -3.085, 130.0, -70.0, 8.015]
    assert walls["wall_north"] == [90.0, -40.0, -3.085, 130.0, -38.0, 8.015]
    # pairwise disjoint (no double material to confuse a fuse or a check)
    names = list(walls)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            ax0, ay0, _, ax1, ay1, _ = walls[a]
            bx0, by0, _, bx1, by1, _ = walls[b]
            overlap = (min(ax1, bx1) - max(ax0, bx0) > 0
                       and min(ay1, by1) - max(ay0, by0) > 0)
            assert not overlap, f"{a} overlaps {b}"


def test_zone_ceiling_hangs_from_top_seat(spec: dict) -> None:
    z = _solid(spec, "zone_ceiling_display")
    # cavity rect [2,2,20,28] → step x [92,110], y [-68,-42]; underside at
    # seat_top + 1.0 = 2.615, up to the cavity ceiling.
    assert z["box_mm"] == [92.0, -68.0, 2.615, 110.0, -42.0, 8.015]
    assert z["max_height_mm"] == 1.0


def test_keepout_bottom_anchored(spec: dict) -> None:
    k = _solid(spec, "keepout_rib")
    # z [0, 2.5] cavity, midpoint 1.25 < board mid 3.8 → bottom anchor:
    # seat_bottom + (z - standoff) → [-3.085, -0.585]
    assert k["box_mm"] == [114.0, -66.0, -3.085, 116.0, -44.0, -0.585]
    assert k["z_anchor"] == "bottom_seat"


def test_boss_cylinder_floor_to_bottom_seat(spec: dict) -> None:
    b = _solid(spec, "boss_sw")
    assert b["shape"] == "cylinder"
    assert b["center_mm"] == [98.0, -62.0]
    assert b["diameter_mm"] == 5.0
    assert b["z_mm"] == [pytest.approx(-3.085), pytest.approx(SEAT_BOT)]


def test_port_window_cut_through_east_wall(spec: dict) -> None:
    (cut,) = spec["cuts"]
    assert cut["apply_to"] == "wall_east"
    assert cut["ref"] == "J1"
    x0, y0, z0, x1, y1, z1 = cut["box_mm"]
    # center 15, width 8 → cavity y [11,19] → step y [-59,-51]; proud of
    # both wall faces; full cavity height (no z_mm on the window).
    assert (y0, y1) == (-59.0, -51.0)
    assert x0 < 130.0 < 132.0 < x1
    assert z0 <= -3.085 and z1 >= 8.015


def test_centered_offset_default(board: Path) -> None:
    enc = {k: v for k, v in _ENCLOSURE.items() if k != "board_offset_mm"}
    spec = enclosure_to_solid_spec(enc, board)
    # board 30×20 in 40×30 cavity → centered offset (5, 5): identical result.
    assert spec["cavity_to_step"]["x_offset_mm"] == 90.0
    assert spec["cavity_to_step"]["y_offset_mm"] == -70.0


def test_expected_checks_carry_the_contract(spec: dict) -> None:
    ch = spec["expected_checks"]
    assert ch["min_clearance_mm"]["lid"] == 0.5
    assert ch["min_clearance_mm"]["floor"] == 0.5
    assert ch["min_clearance_mm"]["zone_ceiling"] == 0.0
    assert spec["frame"] == "board_step"
    assert spec["units"] == "mm"


def test_agreement_with_analytic_checker_by_construction(
        board: Path, spec: dict) -> None:
    """The geometric gap between a part top and the lid equals the analytic
    margin + required clearance — the identity that makes the CAD verdict
    and check_enclosure_fit agree."""
    fit = check_enclosure_fit(board, _ENCLOSURE)
    assert fit["fits"], fit["findings"]
    # U1: heuristic 0603 height 0.55 mm; analytic top envelope margin =
    # top_space - clearance - h = 6.4 - 0.5 - 0.55 = 5.35.
    top_space = 11 - 3 - 1.6
    h = 0.55
    analytic_margin = top_space - 0.5 - h
    lid_underside = _solid(spec, "lid")["box_mm"][2]
    part_top = SEAT_TOP + h
    geometric_gap = lid_underside - part_top
    assert geometric_gap == pytest.approx(analytic_margin + 0.5)
    # zone ceilings are hard limits: gap == analytic zone margin exactly.
    zone_underside = _solid(spec, "zone_ceiling_display")["box_mm"][2]
    assert zone_underside - part_top == pytest.approx(1.0 - h)


# ---------------------------------------------------------------------------
# STEP number-format fix (trailing-dot reals from KiCad's own exporter)
# ---------------------------------------------------------------------------


def test_step_bbox_reads_trailing_dot_reals(tmp_path: Path) -> None:
    step = tmp_path / "kicadish.step"
    step.write_text(
        "ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n"
        "#1 = CARTESIAN_POINT('',(125.,-65.,0.));\n"
        "#2 = CARTESIAN_POINT('',(95.,-45.,1.53));\n"
        "#3 = CARTESIAN_POINT('',(.5,1.,2.E-1));\n"
        "ENDSEC;\nEND-ISO-10303-21;\n")
    bbox, unit = step_bbox_mm(step)
    assert bbox is not None
    assert unit == "assumed_mm"
    assert (bbox.xmin, bbox.xmax) == (0.5, 125.0)
    assert (bbox.ymin, bbox.ymax) == (-65.0, 1.0)
    assert (bbox.zmin, bbox.zmax) == (0.0, 1.53)


def test_step_bbox_exact_sees_placement_lifted_bodies(tmp_path: Path) -> None:
    """SR-93's generated solids write the body in a local frame lifted by an
    AXIS2_PLACEMENT (the seating standoff). The point-scan under-reads the
    height by exactly that offset; the kernel path must see the located
    solid: a 0603 with body_h 0.55 + 0.1 standoff is 0.65 mm tall."""
    pytest.importorskip("build123d")
    from kicad_mcp.threed.heights import step_bbox_mm_exact
    from kicad_mcp.threed.resolve import FootprintSpec
    from kicad_mcp.threed.solids import generate_step_solid

    model = tmp_path / "R_0603.step"
    r = generate_step_solid(
        FootprintSpec(family_canonical="0603", body_w_mm=0.8,
                      body_l_mm=1.6, body_h_mm=0.55),
        model)
    assert r.ok
    scan, _ = step_bbox_mm(model)
    exact, unit = step_bbox_mm_exact(model)
    assert unit == "mm"
    assert exact.zmax == pytest.approx(0.65, abs=1e-4)
    assert exact.zmin == pytest.approx(0.1, abs=1e-4)
    # and this is precisely what the point-scan cannot see:
    assert scan.zmax == pytest.approx(0.55, abs=1e-4)


# ---------------------------------------------------------------------------
# Integration: the convention is measured, not assumed
# ---------------------------------------------------------------------------


def _export_step(pcb: Path, out: Path, *extra: str) -> None:
    res = subprocess.run(
        ["kicad-cli", "pcb", "export", "step", "--no-dnp", "-f", *extra,
         "-o", str(out), str(pcb)],
        capture_output=True, text=True, timeout=120)
    assert out.is_file(), f"kicad-cli step export failed: {res.stderr}"


def _strip_model_blocks(text: str) -> str:
    """Remove every ``(model …)`` block from a ``.kicad_pcb`` text.

    Since SR-318, build_pcb-emitted footprints carry (model …) refs; on a
    machine where kicad-cli resolves a 3dmodels install those bodies would
    be exported too. Tests that attach their OWN models strip the emitted
    refs first so they control exactly which models are in the STEP."""
    while True:
        i = text.find("(model ")
        if i == -1:
            return text
        depth = 0
        j = i
        while True:
            if text[j] == "(":
                depth += 1
            elif text[j] == ")":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        text = text[:i] + text[j + 1:]


@requires_kicad_cli
def test_board_step_frame_matches_kicad_cli(board: Path, tmp_path: Path) -> None:
    """Bare board (no models): every point in the exported STEP body must lie
    inside the predicted substrate box, and its extremes must reach it.

    The point scan includes placement/axis origins at (0,0,0), so the check
    is containment of the substrate span plus exact agreement on the corners
    that aren't shadowed by the origin points (xmax / ymin / zmax here —
    the fixture board is in +x/-y STEP space).

    --no-components keeps the premise honest: since SR-318, build_pcb-emitted
    footprints carry (model …) refs, so on a machine where kicad-cli resolves
    a 3dmodels install the export embeds the chip bodies, and their placement
    frames sit exactly at the seat planes (substrate + cu + 0.05 mm = 1.615
    on this stack). The transform-naive point scan then reads seat_top as
    zmax — the SR-512 red. This test asserts the BOARD frame; the component
    seat planes have their own test below."""
    out = tmp_path / "board.step"
    _export_step(board, out, "--no-components")
    bbox, _unit = step_bbox_mm(out)
    assert bbox is not None, "exported STEP had no parseable points"
    f = board_step_frame(board)
    x0, y0, x1, y1 = f.xy_bbox_mm
    assert bbox.xmax == pytest.approx(x1, abs=1e-6)
    assert bbox.ymin == pytest.approx(y0, abs=1e-6)
    assert bbox.zmax == pytest.approx(f.substrate_z_mm[1], abs=1e-6)
    assert bbox.zmin == pytest.approx(0.0, abs=1e-6)


@requires_kicad_cli
def test_component_seat_planes_match_kicad_cli(tmp_path: Path) -> None:
    """Attach known-height STEP solids to a top and a bottom part, export,
    and verify the parts land exactly on the predicted seat planes — this
    pins the +0.05 mm KiCad exporter constant with real geometry."""
    pytest.importorskip("build123d")
    from kicad_mcp.threed.resolve import FootprintSpec
    from kicad_mcp.threed.solids import generate_step_solid

    pcb = tmp_path / "board.kicad_pcb"
    build_pcb(_SPEC, pcb)
    model = tmp_path / "R_0603.step"
    r = generate_step_solid(
        FootprintSpec(family_canonical="0603", body_w_mm=0.8,
                      body_l_mm=1.6, body_h_mm=0.55),
        model)
    assert r.ok
    # model-local z span: [0.1, 0.65] (0.1 mm standoff in the generator)
    zlo, zhi = r.bbox[0][2], r.bbox[1][2]

    block = (f'\n\t\t(model "{model}"\n\t\t\t(offset (xyz 0 0 0))\n'
             f'\t\t\t(scale (xyz 1 1 1))\n\t\t\t(rotate (xyz 0 0 0))\n\t\t)\n\t')
    # Strip the SR-318 emitted refs (else 5 small solids, not our 2 — see
    # _strip_model_blocks) so this test controls exactly what is attached.
    text = _strip_model_blocks(pcb.read_text())
    for ref in ("U1", "C2"):
        i = text.index(f'"{ref}"')
        fs = text.rindex("(footprint", 0, i)
        depth = 0
        j = fs
        while True:
            if text[j] == "(":
                depth += 1
            elif text[j] == ")":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        text = text[:j] + block + text[j:]
    pcb.write_text(text)

    out = tmp_path / "board_models.step"
    _export_step(pcb, out)

    from build123d import import_step
    shape = import_step(str(out))
    f = board_step_frame(pcb)
    small = [s for s in shape.solids() if s.volume < 10.0]
    assert len(small) == 2, "expected the two 0603 bodies"
    tops = sorted(s.bounding_box().max.Z for s in small)
    bots = sorted(s.bounding_box().min.Z for s in small)
    # top part (U1): [seat_top + zlo, seat_top + zhi]
    assert tops[1] == pytest.approx(f.seat_top_z_mm + zhi, abs=1e-4)
    assert bots[1] == pytest.approx(f.seat_top_z_mm + zlo, abs=1e-4)
    # bottom part (C2), mirrored: [seat_bottom - zhi, seat_bottom - zlo]
    assert bots[0] == pytest.approx(f.seat_bottom_z_mm - zhi, abs=1e-4)
    assert tops[0] == pytest.approx(f.seat_bottom_z_mm - zlo, abs=1e-4)

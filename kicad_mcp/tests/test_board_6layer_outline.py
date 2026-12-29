"""Phase 14d, Thread A — 6-layer boards + custom (polygon) outlines.

Two config-breadth slices:

* **6-layer.** The copper ordinals (F=0, In1=4, In2=6, In3=8, In4=10, B=2) were
  read back from a real pcbnew 10.0.0 board (``tests/datasets/kicad10_layer_reference/``),
  not guessed. A 6-layer board must DRC-clean (no ``invalid_layer``), expose the
  verified ordinals, and round-trip its 6-copper ``(stackup)`` through the SI
  solver. The reference fixture pins the ordinals so a future KiCad bump that
  renumbers them fails loudly here.
* **Polygon outline.** ``outline_polygon`` cuts a non-rectangular Edge.Cuts; it
  must DRC-clean (no ``invalid_outline``), STEP-export, and contain the placed
  parts (checked via the ray-cast containment helper).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.analysis import impedance
from kicad_mcp.authoring import build_pcb, build_project, parse_spec
from kicad_mcp.authoring.board_spec import (
    BoardSpec, parse_board_spec, point_in_polygon, resolve_stackup,
)
from kicad_mcp.cli import KiCadCli

REPO = Path(__file__).resolve().parents[2]
SIX_REF = (REPO / "kicad_mcp" / "tests" / "datasets" /
           "kicad10_layer_reference" / "six_layer_pcbnew.kicad_pcb")


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


LINK = {
    "parts": [
        {"ref": "U1", "value": "MCU", "footprint": "0603", "at_mm": [100, 50]},
        {"ref": "J1", "value": "USB", "footprint": "0603", "at_mm": [108, 50]},
    ],
    "nets": [
        {"name": "SIG", "nodes": [["U1", "1"], ["J1", "1"]]},
        {"name": "GND", "nodes": [["U1", "2"], ["J1", "2"]]},
    ],
}


def _with_board(board: dict) -> dict:
    return {**LINK, "board": board}


# --- 6-layer ----------------------------------------------------------------

# The verified copper ordinals (see the reference fixture README).
SIX_LAYER_ORDINALS = {"F.Cu": 0, "In1.Cu": 4, "In2.Cu": 6,
                      "In3.Cu": 8, "In4.Cu": 10, "B.Cu": 2}


def test_reference_board_pins_the_ordinals():
    """Guard: the on-disk pcbnew reference still carries the ordinals the
    emitter is anchored on. If KiCad ever renumbers inner copper, this trips."""
    if not SIX_REF.is_file():
        pytest.skip("6-layer reference fixture absent")
    txt = SIX_REF.read_text()
    for name, ordinal in SIX_LAYER_ORDINALS.items():
        assert f'({ordinal} "{name}" signal)' in txt, name


def test_6layer_layer_table(tmp_path: Path):
    out = tmp_path / "six.kicad_pcb"
    build_pcb(_with_board({"layers": 6, "fab_profile": "jlcpcb_6layer"}), out)
    txt = out.read_text()
    for name, ordinal in SIX_LAYER_ORDINALS.items():
        assert f'({ordinal} "{name}" signal)' in txt, name
    assert "(stackup" in txt


def test_6layer_drc_no_structural_errors(cli: KiCadCli, tmp_path: Path):
    build_project(_with_board({"layers": 6, "fab_profile": "jlcpcb_6layer"}),
                  tmp_path, project_name="six")
    pcb = tmp_path / "six.kicad_pcb"
    res = cli.drc(pcb, report_path=tmp_path / "drc.json", schematic_parity=False)
    assert res.returncode == 0, res.stderr
    types = {v["type"] for v in (res.report.get("violations", []) or [])}
    for bad in ("invalid_layer", "invalid_outline", "malformed_courtyard"):
        assert bad not in types, f"{bad} present: {sorted(types)}"


def test_6layer_stackup_round_trips_impedance(tmp_path: Path):
    out = tmp_path / "six.kicad_pcb"
    build_pcb(_with_board({"layers": 6, "fab_profile": "jlcpcb_6layer"}), out)
    stack = impedance.parse_stackup(out)
    copper = [l for l in stack if l.kind == "copper"]
    dielectric = [l for l in stack if l.kind == "dielectric"]
    assert [l.name for l in copper] == \
        ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"]
    assert len(dielectric) >= 5
    # An interior layer classifies as stripline (it has a plane each side).
    assert impedance.layer_geometry(stack, "In2.Cu")["kind"] == "stripline"


def test_6layer_resolve_stackup_generic_fallback():
    """A bare 6-layer board (no fab_profile) resolves the generic 6L stack."""
    stack = resolve_stackup(BoardSpec(layers=6))
    assert [l.name for l in stack if l.kind == "copper"] == \
        ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"]


def test_6layer_with_controlled_impedance(tmp_path: Path):
    """6-layer + a microstrip target: the width is solved on the published stackup
    (0.155 mm, not the 0.2 mm asked for; the height solve kept 0.2 mm before #831)
    and the emitted board measures on-target."""
    out = tmp_path / "six_ci.kicad_pcb"
    res = build_pcb(_with_board({
        "layers": 6, "fab_profile": "jlcpcb_6layer",
        "controlled_impedance": True,
        "impedance_targets": [{"net": "SIG", "z0": 50, "width_mm": 0.2}],
    }), out)
    geo = impedance.layer_geometry(impedance.parse_stackup(out), "F.Cu")
    # SR-3120: a jlcpcb_6layer board declares JLCPCB's solder mask, and the
    # width is solved for the line under it
    [target] = res["controlled_impedance"]["targets"]
    assert target["width_mm"] == 0.155 and res["stackup"]["published_stackup"] is True
    z0 = impedance.line_z0_for(geo, target["width_mm"])
    assert impedance.impedance_basis(geo) == "masked"
    assert abs(z0 - 50.0) / 50.0 <= 0.01, z0


def test_layers_3_rejected():
    with pytest.raises(ValueError, match="unsupported"):
        parse_board_spec({"layers": 3})


# --- polygon outline --------------------------------------------------------

HEX = [[80, 50], [92, 30], [116, 30], [128, 50], [116, 70], [92, 70]]


def test_polygon_outline_emits_gr_poly(tmp_path: Path):
    out = tmp_path / "hex.kicad_pcb"
    res = build_pcb(_with_board({"layers": 2, "outline_polygon": HEX}), out)
    txt = out.read_text()
    assert "(gr_poly" in txt and "(gr_rect" not in txt
    assert txt.count("(xy ") == len(HEX)
    assert '(layer "Edge.Cuts")' in txt
    # bbox in the result is the polygon AABB.
    bb = res["outline_bbox_mm"]
    assert (bb["min_x"], bb["min_y"], bb["max_x"], bb["max_y"]) == (80, 30, 128, 70)


def test_polygon_outline_drc_clean(cli: KiCadCli, tmp_path: Path):
    build_project(_with_board({"layers": 2, "outline_polygon": HEX}),
                  tmp_path, project_name="hex")
    pcb = tmp_path / "hex.kicad_pcb"
    res = cli.drc(pcb, report_path=tmp_path / "drc.json", schematic_parity=False)
    assert res.returncode == 0, res.stderr
    types = {v["type"] for v in (res.report.get("violations", []) or [])}
    assert "invalid_outline" not in types, sorted(types)


def test_polygon_outline_step_export(cli: KiCadCli, tmp_path: Path):
    build_project(_with_board({"layers": 2, "outline_polygon": HEX}),
                  tmp_path, project_name="hex")
    step = tmp_path / "hex.step"
    res = cli.export_step(tmp_path / "hex.kicad_pcb", step)
    assert res.ok, getattr(res, "stderr", res)
    assert step.is_file() and step.stat().st_size > 0


def test_placed_parts_inside_polygon():
    """The explicitly-placed parts sit inside the hexagon outline."""
    circuit = parse_spec(_with_board({"layers": 2, "outline_polygon": HEX}))
    poly = [tuple(p) for p in circuit.board.outline_polygon]
    for part in circuit.parts:
        x, y = part.at_mm
        assert point_in_polygon(poly, x, y), (part.ref, x, y)


def test_point_in_polygon_basic():
    sq = [(0, 0), (10, 0), (10, 10), (0, 10)]
    assert point_in_polygon(sq, 5, 5) is True
    assert point_in_polygon(sq, 15, 5) is False
    assert point_in_polygon(sq, -1, -1) is False


def test_polygon_rejects_too_few_points():
    with pytest.raises(ValueError, match=">= 3"):
        parse_board_spec({"layers": 2, "outline_polygon": [[0, 0], [1, 1]]})


# --- canary: config breadth stays default-off / byte-identical --------------

def test_board_less_still_byte_identical(tmp_path: Path):
    a, b = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    build_pcb(LINK, a)
    build_pcb(LINK, b)
    assert a.read_bytes() == b.read_bytes()
    # A plain board emits no polygon / no 6-layer inner copper.
    assert "(gr_poly" not in a.read_text()
    assert '"In3.Cu"' not in a.read_text()

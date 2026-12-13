"""SR-2083 — a top-edge connector deep on one side shipped with the IC on top of it.

A 24-way SMD connector 14 mm wide whose body reaches 3.88 mm north of its
origin, pinned ``role: edge_connector`` on a 26 x 18 mm board: on the top edge
U1 (SOIC-8) came out over it — ``courtyard_overlap J1/U1`` 9.59 mm², three
KiCad ``shorting_items``. Left / right / bottom with the same footprint were
clean.

The mechanism is the legalizer, not the edge plan. The interior block is seeded
from the board's top-left corner, so on the top edge U1 starts under the
connector's west end. ``_push_apart`` slides along the SMALLER overlap — here
along the edge (4.45 mm, west) rather than into the board (4.65 mm, south) —
and the connector is fixed, so U1 takes the whole push; the outline keep-in
clamps it straight back. Every sweep, until the budget ran out with the pair
still overlapping (``_escape_wedged`` found no pose clear of every inflated
box on a board this full). A push against a fixed partner that its keep-in
would undo now takes the other axis when that one stays inside.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from collections import Counter

import pytest

from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_emit import build_pcb
from kicad_mcp.authoring.pcb.board_placer import place_board
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.footprints.parse import parse_kicad_mod
from tests.conftest import seeded_footprints

_KEYS = ("t2083:deep3.0", "t2083:deep3.88", "t2083:deep5.0")
_PADS = "\n".join(
    f'  (pad "{i + 1}" smd rect (at {-5.75 + 0.5 * i:.3f} -1.874) (size 0.3 0.81)'
    f' (layers "F.Cu" "F.Paste" "F.Mask"))' for i in range(24))


def _mod(north: float) -> str:
    """Body ``x ±7, y north..1.524``; courtyard 0.25 mm outside it; pad row at
    y = -1.874 and two MP pads at y = 0.626 — the body is deep on the NORTH."""
    return f'''(footprint "DEEP" (layer "F.Cu") (attr smd)
  (fp_rect (start -7 {north}) (end 7 1.524) (stroke (width 0.1) (type solid)) (layer "F.Fab"))
  (fp_rect (start -7.25 {north - 0.25}) (end 7.25 1.78)
    (stroke (width 0.05) (type solid)) (layer "F.CrtYd"))
{_PADS}
  (pad "MP" smd rect (at -6.75 0.626) (size 0.4 0.81) (layers "F.Cu" "F.Paste" "F.Mask"))
  (pad "MP" smd rect (at 6.75 0.626) (size 0.4 0.81) (layers "F.Cu" "F.Paste" "F.Mask"))
)'''


@pytest.fixture(autouse=True)
def _catalog_teardown():
    with seeded_footprints(*_KEYS):
        yield


def _circuit(tmp_path, north: float, edge: str):
    key = f"t2083:deep{abs(north)}"
    f = tmp_path / f"deep_{abs(north)}.kicad_mod"
    f.write_text(_mod(north))
    pcb_writer.FOOTPRINT_CATALOG[key] = footprint_to_catalog_entry(parse_kicad_mod(f))[0]
    parts = [{"ref": "J1", "value": "FFC", "footprint": key,
              "role": "edge_connector", "edge": edge},
             {"ref": "U1", "value": "IC", "footprint": "SOIC-8"},
             {"ref": "C1", "value": "100n", "footprint": "0603"}]
    nets = [{"name": "VCC", "nodes": [["U1", "8"], ["C1", "1"]]},
            {"name": "GND", "nodes": [["U1", "7"], ["C1", "2"], ["J1", "MP"]]}]
    for i in range(1, 7):
        parts.append({"ref": f"R{i}", "value": "1k", "footprint": "0603"})
        nets += [{"name": f"S{i}", "nodes": [["J1", str(i)], [f"R{i}", "1"]]},
                 {"name": f"T{i}", "nodes": [[f"R{i}", "2"], ["U1", str(i)]]}]
    return parse_spec({"parts": parts, "nets": nets, "board": {"size_mm": [26.0, 18.0]}})


@pytest.mark.parametrize("north", [-3.0, -3.88, -5.0])
@pytest.mark.parametrize("edge", ["top", "bottom", "left", "right"])
def test_nothing_lands_on_a_deep_edge_connector(tmp_path, edge, north):
    c = _circuit(tmp_path, north, edge)
    pl = place_board(c)
    by_ref = {p.ref: p for p in c.parts}

    def rect(ref):
        return geom.courtyard_rect_world(by_ref[ref], at=pl.positions[ref],
                                         rot_deg=pl.rotations[ref])

    j = rect("J1")
    on_it = {r: round(geom.aabb_overlap_area(j, rect(r)), 3)
             for r in by_ref if r != "J1" and geom.aabb_overlap_area(j, rect(r)) > 0.01}
    assert on_it == {}, (edge, north, pl.positions["J1"], pl.rotations["J1"], on_it)
    assert not [v for v in pl.score.courtyard_overlaps if "J1" in v.refs], (
        edge, north, pl.score.courtyard_overlaps)
    # the connector stays on its edge and inside the outline
    x0, y0, x1, y1 = j
    assert min(x0, y0) >= 0.0 and x1 <= 26.0 and y1 <= 18.0
    gap = {"top": y0, "bottom": 18.0 - y1, "left": x0, "right": 26.0 - x1}[edge]
    assert gap <= 1.0, (edge, j)


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
@pytest.mark.parametrize("edge", ["top", "bottom", "left", "right"])
def test_drc_has_no_shorts_on_any_edge(tmp_path, edge):
    """The verification signal. Was (top): 3 shorting_items, 3 solder_mask_bridge."""
    pcb = tmp_path / "b.kicad_pcb"
    build_pcb(_circuit(tmp_path, -3.88, edge), pcb)
    rep = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(rep), str(pcb)], check=True, capture_output=True)
    kinds = Counter(v["type"] for v in json.loads(rep.read_text())["violations"])
    for bad in ("shorting_items", "solder_mask_bridge", "courtyards_overlap", "clearance"):
        assert kinds[bad] == 0, (edge, dict(kinds))

"""#245 — a THT pad's barrel joins its copper layers in the PDN graph.

The PDN graph had one node per layer at a pad and no edge through a plated
hole, and ``_snap_pad_to_graph`` returned the first layer with a node at the
pad centre. A THT pad whose F.Cu copper was a dead-end stub, with its real path
on B.Cu, came back ``reachable: false`` from ``analyze_pdn`` and was dropped by
``segment_currents``. Fixture: J1.1 → J2.1 by a 10 mm × 0.5 mm B.Cu track, with
a 0.15 mm F.Cu stub leaving each pad toward nothing.
"""
from __future__ import annotations

import math
from pathlib import Path

import pytest

from kicad_mcp.analysis.pdn import (
    COPPER_RHO_OHM_M,
    DEFAULT_COPPER_THICKNESS_M,
    _add_pad_barrels,
    _build_graph,
    _parse_pcb,
    _qkey,
    analyze_pdn,
    segment_currents,
)

# ρ·L/(w·t) of the B.Cu path, 10 mm × 0.5 mm × 35 µm ≈ 9.83 mΩ.
B_CU_R_MOHM = COPPER_RHO_OHM_M * 0.010 / (0.5e-3 * DEFAULT_COPPER_THICKNESS_M) * 1000
# ρ·L/A of one barrel (#271): 1.6 mm of 25 µm plating round the 1 mm hole.
BARREL_R_MOHM = COPPER_RHO_OHM_M * 1.6e-3 / (
    math.pi * (0.525e-3 ** 2 - 0.5e-3 ** 2)) * 1000


def _footprint(ref: str, x: float, pad1_type: str = "thru_hole") -> str:
    if pad1_type == "smd":
        pad = '(pad "1" smd rect (at 0 0) (size 1.7 1.7) (layers "F.Cu" "F.Mask") (net 1 "+5V"))'
    else:
        pad = ('(pad "1" thru_hole rect (at 0 0) (size 1.7 1.7) (drill 1) '
               '(layers "*.Cu" "*.Mask") (net 1 "+5V"))')
    return f'''\t(footprint "kicad_mcp:Conn_1x01"
\t\t(layer "F.Cu")
\t\t(at {x} 50)
\t\t(property "Reference" "{ref}" (at 0 -2 0) (layer "F.SilkS"))
\t\t{pad}
\t)
'''


def _segment(x0, y0, x1, y1, width, layer, n):
    return (f'\t(segment (start {x0} {y0}) (end {x1} {y1}) (width {width}) '
            f'(layer "{layer}") (net 1) (uuid "00000000-0000-0000-0000-00000000000{n}"))\n')


def _write_board(path: Path, *, j2_type: str = "thru_hole") -> Path:
    """J1.1 at (100, 50), J2.1 at (110, 50); real path on B.Cu, F.Cu stubs.

    With ``j2_type="smd"`` J2.1 is an F.Cu-only pad: the B.Cu track ending
    under it must stay unreached (no barrel through an SMD pad)."""
    body = (
        _footprint("J1", 100) + _footprint("J2", 110, j2_type)
        + _segment(100, 50, 110, 50, 0.5, "B.Cu", 1)
        + _segment(100, 50, 100, 53, 0.15, "F.Cu", 2)   # dead-end stub at J1
        + _segment(110, 50, 110, 53, 0.15, "F.Cu", 3)   # dead-end stub at J2
    )
    path.write_text(f'''(kicad_pcb
\t(version 20241229)
\t(generator "kicad_mcp_test")
\t(general (thickness 1.6))
\t(paper "A4")
\t(layers
\t\t(0 "F.Cu" signal)
\t\t(2 "B.Cu" signal)
\t\t(13 "F.Mask" user)
\t\t(15 "B.Mask" user)
\t\t(44 "Edge.Cuts" user)
\t)
\t(net 0 "")
\t(net 1 "+5V")
{body})
''')
    return path


def _load(source: str, sink: str) -> dict:
    return {
        "net": "+5V",
        "source": {"ref": source, "pad": "1"},
        "sinks": [{"ref": sink, "pad": "1", "current_a": 3.0}],
        "rail_voltage_v": 5.0,
        "max_drop_pct": 2.0,
    }


@pytest.mark.parametrize("coupled", [False, True])
@pytest.mark.parametrize(("source", "sink"), [("J1", "J2"), ("J2", "J1")])
def test_tht_pad_with_fcu_stub_reaches_bcu_path(tmp_path, coupled, source, sink):
    pcb = _write_board(tmp_path / "tht.kicad_pcb")
    result = analyze_pdn(pcb, _load(source, sink), coupled=coupled)
    assert result["ok"], result
    path = result["paths"][0]
    assert path["reachable"], path
    # Both pads' nodes are on F.Cu, so the load goes down one barrel and up the other.
    assert path["resistance_mohm"] == pytest.approx(
        B_CU_R_MOHM + 2 * BARREL_R_MOHM, rel=1e-4)
    assert result["total_current_a"] == pytest.approx(3.0)
    assert {s["layer"] for s in path.get("path_segments", [])} <= {"B.Cu"}


def test_segment_currents_puts_the_load_on_the_bcu_track(tmp_path):
    pcb = _write_board(tmp_path / "tht.kicad_pcb")
    result = segment_currents(pcb, _load("J1", "J2"))
    assert result["ok"], result
    by_layer = {s["layer"]: s["current_a"] for s in result["segments"]
                if s["width_mm"] == 0.5}
    assert by_layer["B.Cu"] == pytest.approx(3.0, rel=1e-6)
    assert not any("excluded" in w for w in result.get("warnings", []))


def test_barrel_edges_join_only_multilayer_pads(tmp_path):
    """One ~0 Ω barrel per THT pad; an SMD pad gets none."""
    pcb = _parse_pcb(_write_board(tmp_path / "smd.kicad_pcb", j2_type="smd"))
    graph = _build_graph(pcb["tracks"], pcb["vias"], 1, pcb["copper_layers"],
                         DEFAULT_COPPER_THICKNESS_M, 5e-4)
    added = _add_pad_barrels(graph, pcb["pads"].values(), 1, pcb["copper_layers"])
    assert added == 1
    j1_f, j1_b = _qkey(100, 50, "F.Cu"), _qkey(100, 50, "B.Cu")
    assert graph.get_edge_data(j1_f, j1_b)["kind"] == "pad_barrel"
    assert not graph.has_edge(_qkey(110, 50, "F.Cu"), _qkey(110, 50, "B.Cu"))


def test_smd_pad_does_not_reach_a_track_on_the_other_layer(tmp_path):
    """Existing behaviour kept: an F.Cu SMD sink is not reached by B.Cu copper."""
    pcb = _write_board(tmp_path / "smd.kicad_pcb", j2_type="smd")
    path = analyze_pdn(pcb, _load("J1", "J2"))["paths"][0]
    assert path["reachable"] is False


_SOLAR_PCB = Path(__file__).resolve().parents[2] / "solar_charger" / "solar_charger.kicad_pcb"


@pytest.mark.skipif(not _SOLAR_PCB.is_file(), reason="solar_charger PCB missing")
@pytest.mark.parametrize("coupled", [False, True])
def test_solar_batt_tht_source_reaches_both_layers(coupled):
    """solar_charger +BATT: the auto-resolved source J3.1 is a THT pad whose
    F.Cu copper feeds U3.8 and whose In2.Cu copper feeds U4.1, with no via
    between them — the barrel is the layer change. Snapped to one layer it
    reached only one of the two sinks, whichever the mesh step picked."""
    from kicad_mcp.analysis import analyze_pdn

    res = analyze_pdn(_SOLAR_PCB, {
        "net": "+BATT",
        "sinks": [{"ref": "U3", "pad": "8", "current_a": 1.0},
                  {"ref": "U4", "pad": "1", "current_a": 1.0}],
        "rail_voltage_v": 3.7, "max_drop_pct": 5.0,
    }, coupled=coupled)
    assert res["ok"], res
    assert (res["source"]["ref"], res["source"]["pad"]) == ("J3", "1")
    assert [p["reachable"] for p in res["paths"]] == [True, True], res["paths"]
    assert all(0 < p["resistance_mohm"] < 50 for p in res["paths"])

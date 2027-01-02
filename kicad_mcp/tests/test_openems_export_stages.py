"""Direct tests for the stages of ``export_to_csxcad`` (SR-1671).

The exporter used to be one 800-line function whose drawing blocks shared five closures.
Each stage now takes a :class:`_CsxBuilder` (or plain inputs) and returns the counts it
produced; these tests drive the stages one at a time on tiny synthetic boards and check
what the mesher and the summary will read — the metal-edge sets, the material handles, the
clearance fallbacks, the loss model — without a solver.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from silkrein.core.netclass_patterns import NetClasses

from kicad_mcp.openems.export import export_to_csxcad
from kicad_mcp.openems.export_stages import (
    _ClearanceResolver,
    _CsxBuilder,
    _draw_tracks,
    _draw_vias,
    _export_inputs,
    _resolve_loss,
)
from tests.conftest import requires_openems_bindings

MICROSTRIP = (Path(__file__).resolve().parents[1]
              / "examples/phase_7c_openems/microstrip_50ohm.kicad_pcb")


def _two_layer_board(tmp_path: Path, *, tracks: str = "", vias: str = "", zones: str = "") -> Path:
    p = tmp_path / "b.kicad_pcb"
    p.write_text(f"""(kicad_pcb (version 20241229) (generator "t")
  (layers (0 "F.Cu" signal) (31 "B.Cu" signal))
  (net 0 "") (net 1 "SIG") (net 2 "GND")
  {tracks}
  {vias}
  {zones}
)""")
    return p


SEG = '(segment (start 0 0) (end 10 0) (width 0.5) (layer "F.Cu") (net 1))'
GND_POUR = ('(zone (net 2) (net_name "GND") (layers "B.Cu") (connect_pads (clearance 0.3))'
            ' (polygon (pts (xy -5 -5) (xy 15 -5) (xy 15 5) (xy -5 5))))')
VIA = '(via (at 5 0) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1))'


# --- stage 1: inputs -----------------------------------------------------------------------

def test_export_inputs_bbox_follows_the_copper_then_the_margin_then_the_region(tmp_path):
    board = _two_layer_board(tmp_path, tracks=SEG)
    w: list = []
    inp = _export_inputs(board, region_mm=None, margin_mm=0.0, pour_geometry="auto", warnings=w)
    assert inp.bbox == (0.0, 0.0, 10.0, 0.0) and inp.fill_mode is False
    inp = _export_inputs(board, region_mm=None, margin_mm=1.5, pour_geometry="auto", warnings=w)
    assert inp.bbox == (-1.5, -1.5, 11.5, 1.5)
    inp = _export_inputs(board, region_mm=(2, -3, 8, 3), margin_mm=0.5, pour_geometry="auto",
                         warnings=w)
    assert inp.bbox == (1.5, -3.5, 8.5, 3.5)                          # the crop IS the fixture
    assert "F.Cu" in inp.layer_z and "B.Cu" in inp.layer_z and inp.total_h > 0


def test_export_inputs_refuses_a_board_with_no_copper_and_an_empty_region(tmp_path):
    empty = _two_layer_board(tmp_path)
    with pytest.raises(RuntimeError, match="no copper geometry"):
        _export_inputs(empty, region_mm=None, margin_mm=0, pour_geometry="auto", warnings=[])
    board = _two_layer_board(tmp_path, tracks=SEG)
    with pytest.raises(RuntimeError, match="contains no copper"):
        _export_inputs(board, region_mm=(50, 50, 60, 60), margin_mm=0, pour_geometry="auto",
                       warnings=[])


def test_clearance_resolver_prefers_the_nets_class_then_the_default_then_the_ui_fallback():
    classes = NetClasses({"classes": [{"name": "fast", "clearance": 0.4}],
                          "netclass_assignments": {"SIG": "fast"},
                          "netclass_patterns": [{"pattern": "CLK_*", "netclass": "fast"}]})
    r = _ClearanceResolver(net_names={1: "SIG", 2: "CLK_P", 3: "X"}, classes=classes,
                           fallback_clearance_mm=0.25)
    assert r(1) == 0.4                           # assigned class
    assert r(2) == 0.4                           # pattern-matched class
    assert r(3) == 0.25                          # no class: the project's Default / UI fallback
    assert r(99) == 0.25                         # unknown net id


# --- stage 1b: loss --------------------------------------------------------------------------

def test_resolve_loss_is_lossless_by_default_and_refuses_an_unknown_model():
    m = _resolve_loss(copper_conductivity_s_per_m=None, loss_tangent=None, stackup=None,
                      dielectric_model="constant_kappa", f_eval_hz=5e9, df_band_hz=None, n_poles=8)
    assert not m.lossy_copper and not m.lossy_diel and not m.use_debye and m.df_band is None
    m = _resolve_loss(copper_conductivity_s_per_m=5.8e7, loss_tangent=0.02, stackup=None,
                      dielectric_model="djordjevic", f_eval_hz=5e9, df_band_hz=None, n_poles=8)
    assert m.lossy_copper and m.lossy_diel and m.use_djordjevic and not m.use_debye
    assert m.df_band is not None and m.df_band[0] < 5e9 < m.df_band[1]   # the decade round f_eval
    with pytest.raises(ValueError, match="dielectric_model must be one of"):
        _resolve_loss(copper_conductivity_s_per_m=None, loss_tangent=0.02, stackup=None,
                      dielectric_model="bogus", f_eval_hz=5e9, df_band_hz=None, n_poles=8)


# --- the builder + drawing stages --------------------------------------------------------------

@requires_openems_bindings
def _builder(board: Path, **kw) -> tuple[_CsxBuilder, dict]:
    import numpy as np
    from CSXCAD import ContinuousStructure
    w: list = []
    inp = _export_inputs(board, region_mm=None, margin_mm=0.0, pour_geometry="auto", warnings=w)
    b = _CsxBuilder(csx=ContinuousStructure(), np=np, layer_z=inp.layer_z,
                    net_names=inp.pcb["net_names"], zones=inp.pcb["zones"], fill_mode=inp.fill_mode,
                    region_mm=None, metal_prio=10, lossy_copper=False,
                    copper_conductivity_s_per_m=None, layer_t_mm={},
                    net_fallback_clearance_mm=inp.net_fallback_clearance_mm, **kw)
    return b, inp.pcb


@requires_openems_bindings
def test_prop_for_creates_each_net_metal_exactly_once_and_none_for_the_no_net(tmp_path):
    b, _ = _builder(_two_layer_board(tmp_path, tracks=SEG))
    p1 = b.prop_for(1, "F.Cu")
    assert p1 is not None and b.prop_for(1, "B.Cu") is p1
    assert b.net_metals == {"SIG": "metal_SIG"} and b.prop_for(0) is None   # net 0 has no name


@requires_openems_bindings
def test_draw_tracks_forces_the_trace_edges_as_mesh_lines(tmp_path):
    b, pcb = _builder(_two_layer_board(tmp_path, tracks=SEG))
    n_traces, n_carves, n_default = _draw_tracks(b, pcb["tracks"])
    assert (n_traces, n_carves, n_default) == (1, 0, 0)
    assert sorted(b.edges_x) == [0.0, 10.0] and sorted(b.edges_y) == [-0.25, 0.25]


@requires_openems_bindings
def test_draw_tracks_carves_a_same_layer_foreign_pour_and_forces_the_carve_edges(tmp_path):
    same_layer_pour = GND_POUR.replace('"B.Cu"', '"F.Cu"')
    b, pcb = _builder(_two_layer_board(tmp_path, tracks=SEG, zones=same_layer_pour))
    b.diel_props.append((-1.0, 0.0, b.csx.AddMaterial("sub", epsilon=4.4)))   # a gap under F.Cu
    n_traces, n_carves, n_default = _draw_tracks(b, pcb["tracks"])
    assert (n_traces, n_carves, n_default) == (1, 1, 0)                # the zone declares 0.3
    # carve = width/2 + clearance = 0.55 each side; end caps extend by the clearance (SR-288)
    assert min(b.edges_x) == pytest.approx(-0.3) and max(b.edges_x) == pytest.approx(10.3)
    assert min(b.edges_y) == pytest.approx(-0.55) and max(b.edges_y) == pytest.approx(0.55)


@requires_openems_bindings
def test_draw_vias_counts_barrels_pads_and_the_default_radius(tmp_path):
    b, pcb = _builder(_two_layer_board(tmp_path, tracks=SEG, vias=VIA))
    via = _draw_vias(b, pcb, 0.5)
    assert via["vias"] == 1 and via["default_radius"] == 0 and via["antipads"] == 0
    assert via["via_pads"] == 2                                        # one ring per copper layer
    assert via["via_radii"] == [0.3] and 4.7 in b.edges_x and 5.3 in b.edges_x


@requires_openems_bindings
def test_the_pipeline_agrees_with_its_stages_on_the_microstrip_coupon():
    model = export_to_csxcad(MICROSTRIP)
    assert model.summary["traces"] == 1 and model.summary["metals"] == 2
    assert model.metal_edges_x == sorted(set(model.metal_edges_x))   # deduped, sorted
    assert model.summary["loss_model"] == {
        "copper": "PEC", "dielectric": "lossless", "dielectric_model": None,
        "copper_conductivity_s_per_m": None, "loss_tangent": None,
        "declared_loss_tangent": model.summary["loss_model"]["declared_loss_tangent"],
        "f_eval_hz": None,
        "copper_geometry": "3-D slabs (one z cell per copper layer)"}   # SR-1822

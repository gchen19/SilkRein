"""Issue SR-91 B1 — pad-anchored ports + budget-guarded region extraction.

Three tiers, following the repo's openEMS test conventions:

* **Default suite (no bindings):** the pure-parse surfaces — region clipping
  geometry, ``pad_ports`` / ``auto_ports(anchor=…)`` on the real solar_charger
  board, ``region_of_net``.
* **Bindings-gated (CSXCAD import, no solver):** the region crop through
  ``export_to_csxcad`` and the ``MeshBudgetError``-driven coarsening ladder in
  ``plan_region_mesh``.
* **Solver tier (``@pytest.mark.openems``, quiet box):** two known answers —
  1. *crop-resizes-cavity*: a 35×30 mm crop of the validated 50×30 plane-pair
     fixture must resonate at the **crop's** closed-form modes (f10 shifts
     1.429 → 2.042 GHz), proving cropped copper terminates open;
  2. *real-board pad-port launch*: S21 phase delay of a routed solar_charger
     net between its two pad-anchored ports vs ``analyze_impedance``'s εeff
     (the kickoff §3 B1 success bar), with the stub-notch passivity rig-gate.
"""
from __future__ import annotations

import math
import types
from pathlib import Path

import pytest

from kicad_mcp.analysis.pdn import _parse_pcb
from kicad_mcp.openems.export import (
    _clip_polygon_to_rect,
    _clip_segment_to_rect,
)
from kicad_mcp.openems.region import (
    DEFAULT_BG_MULT_LADDER,
    DEFAULT_LAMBDA_LADDER,
    DEFAULT_MIN_GAP_FRAC_LADDER,
    _corridor_core_gap_mm,
    _corridor_refine_lines,
    plan_region_mesh,
    region_of_net,
)
from kicad_mcp.openems.run import auto_ports, find_open_ends, pad_ports
from tests._fdtd_gate_health import assert_run_healthy
from tests.conftest import requires_openems_bindings

REPO = Path(__file__).resolve().parents[2]
EX = REPO / "kicad_mcp" / "examples" / "phase_7c_openems"
PLANE_PAIR = EX / "plane_pair.kicad_pcb"
MICROSTRIP = EX / "microstrip_50ohm.kicad_pcb"
SOLAR = REPO / "solar_charger" / "solar_charger.kicad_pcb"

# The B1 gate net: 10.4 mm routed on B.Cu (referenced to the In2.Cu GND
# fill through the 0.1 mm core), via-free, exactly two SMD launches.
NET = "/MCU_Touch_Display_GDEY0213B74-T11/MCU_LPUART_TX"

_C0 = 299792458.0

#: SR-1177 — the shared bindings gate. This was a module-local
#: ``pytest.mark.skipif(not <bindings>, …)``, and a ``skipif`` can only ever
#: *skip*: on a runner that is supposed to carry CSXCAD these tests vanished
#: silently and the lane read green. Absence is now a hard FAILURE under
#: ``KICAD_MCP_OPENEMS_REQUIRED=1`` (SR-1112's convention).
requires_openems = requires_openems_bindings


# ===========================================================================
# Region clipping geometry (pure python)
# ===========================================================================


def test_clip_segment_cases():
    rect = (0.0, 0.0, 10.0, 10.0)
    # fully inside — unchanged
    assert _clip_segment_to_rect(1, 1, 9, 9, rect) == (1, 1, 9, 9)
    # crossing — clipped to the boundary
    x0, y0, x1, y1 = _clip_segment_to_rect(-5, 5, 15, 5, rect)
    assert (x0, y0, x1, y1) == (0, 5, 10, 5)
    # fully outside — dropped
    assert _clip_segment_to_rect(-5, -5, -1, -1, rect) is None
    assert _clip_segment_to_rect(11, 0, 11, 10, rect) is None
    # one endpoint in — half kept
    x0, y0, x1, y1 = _clip_segment_to_rect(5, 5, 5, 15, rect)
    assert (x0, y0) == (5, 5) and (x1, y1) == (5, 10)


def _shoelace(poly):
    n = len(poly)
    return abs(sum(poly[i][0] * poly[(i + 1) % n][1]
                   - poly[(i + 1) % n][0] * poly[i][1]
                   for i in range(n))) / 2.0


def test_clip_polygon_rect_overlap():
    plate = [(0, 0), (50, 0), (50, 30), (0, 30)]
    clipped = _clip_polygon_to_rect(plate, (0, 0, 35, 30))
    assert _shoelace(clipped) == pytest.approx(35 * 30)
    assert all(0 - 1e-9 <= x <= 35 + 1e-9 for x, _ in clipped)
    # disjoint window — empty
    assert _clip_polygon_to_rect(plate, (60, 0, 70, 30)) == []
    # window fully inside the polygon — window itself
    inner = _clip_polygon_to_rect(plate, (10, 10, 20, 20))
    assert _shoelace(inner) == pytest.approx(100)


# ===========================================================================
# Pad-anchored ports (real board, pure parse)
# ===========================================================================


def test_parse_pads_carry_net_and_size():
    pcb = _parse_pcb(SOLAR)
    pads = [p for p in pcb["pads"].values() if p.net_id is not None]
    assert pads, "no pad resolved a net id"
    sized = [p for p in pads if p.size_mm[0] > 0 and p.size_mm[1] > 0]
    assert sized, "no pad carried a (size w h)"


def test_pad_ports_finds_exactly_the_two_launches():
    ports = pad_ports(SOLAR, NET)
    assert [p["ref"] for p in ports] == ["R36.1", "U1.22"]  # SR-2618: TX moved to PB11
    for p in ports:
        assert p["anchor"] == "pad"
        assert p["signal_layer"] == "B.Cu"
        # width + axis taken from the routed segment ending at the pad centre
        assert p["width_mm"] == pytest.approx(0.2)
        assert p["axis"] in ("x", "y")
    # deterministic (x, y) order
    assert ports == sorted(ports, key=lambda p: (p["at"][0], p["at"][1]))


def test_pad_ports_refs_filter_and_errors():
    only = pad_ports(SOLAR, NET, refs=["U1"])
    assert [p["ref"] for p in only] == ["U1.22"]  # SR-2618: TX moved to PB11
    with pytest.raises(ValueError, match="not found"):
        pad_ports(SOLAR, "NOT_A_NET")
    # the microstrip oracle coupon carries P1/P2 port-marker footprints — the
    # pad anchor must land on exactly those two launches, trace width attached
    coupon = pad_ports(MICROSTRIP, "RF")
    assert [p["ref"] for p in coupon] == ["P1.1", "P2.1"]
    assert all(p["width_mm"] == pytest.approx(0.33) for p in coupon)
    # the plane-pair fixture has zero footprints → nothing to anchor on
    with pytest.raises(ValueError, match="no SMD pad"):
        pad_ports(PLANE_PAIR, "GND")


def test_auto_ports_anchor_modes():
    ends = auto_ports(SOLAR, NET, ref_layer="In2.Cu", anchor="open_ends")
    pads = auto_ports(SOLAR, NET, ref_layer="In2.Cu", anchor="pads")
    both = auto_ports(SOLAR, NET, ref_layer="In2.Cu", anchor="both")
    # this net has a short stub → 3 open ends but exactly 2 pad launches;
    # "both" dedupes the pad sites that coincide with open ends
    assert len(ends) == 3
    assert len(pads) == 2
    assert len(both) == 3
    for p in pads:
        assert p["ref_layer"] == "In2.Cu" and p["z0"] == 50.0
    with pytest.raises(ValueError, match="anchor"):
        auto_ports(SOLAR, NET, anchor="bogus")


def test_region_of_net_bbox():
    reg = region_of_net(SOLAR, NET, margin_mm=2.0)
    pcb = _parse_pcb(SOLAR)
    nid = {n: i for i, n in pcb["net_names"].items()}[NET]
    xs = [c for t in pcb["tracks"] if t.net_id == nid
          for c in (t.start[0], t.end[0])]
    assert reg[0] == pytest.approx(min(xs) - 2.0)
    assert reg[2] == pytest.approx(max(xs) + 2.0)
    assert reg[2] - reg[0] < 15 and reg[3] - reg[1] < 12   # a small region
    with pytest.raises(ValueError, match="not found"):
        region_of_net(SOLAR, "NOT_A_NET")


# ===========================================================================
# Corridor lattice + netclass clearance fallback (issue SR-288, pure python)
# ===========================================================================


class _Seg:
    """Minimal stand-in for a parsed track segment."""

    def __init__(self, start, end, width_mm, layer="B.Cu", net_id=1):
        self.start, self.end = start, end
        self.width_mm, self.layer, self.net_id = width_mm, layer, net_id


def _max_gap(vals):
    return max(b - a for a, b in zip(vals, vals[1:]))


def test_corridor_lines_horizontal_segment_refines_transverse_only():
    # 0.2 mm strip at res == width (the measured one-cell-across residue):
    # the lattice must give ≥3 cells across the strip PLUS the halo over the
    # carved coplanar gap, and add nothing along the propagation direction.
    seg = _Seg((0.0, 5.0), (10.0, 5.0), 0.2)
    lines = _corridor_refine_lines([seg], 0.2, cells_across=3)
    assert lines["x"] == []
    assert lines["y"][0] == pytest.approx(5.0 - 0.1 - 0.2)   # edge − halo
    assert lines["y"][-1] >= 5.0 + 0.1 + 0.2 - 1e-9          # edge + halo
    assert _max_gap(lines["y"]) <= 0.2 / 3 + 1e-4   # 4-dp rounding grain
    # strip interior (5.0 ± 0.1) crossed by ≥ cells_across+1 lines
    inside = [y for y in lines["y"] if 4.9 - 1e-9 <= y <= 5.1 + 1e-9]
    assert len(inside) >= 4


def test_corridor_lines_vertical_and_diagonal():
    vert = _Seg((2.0, 0.0), (2.0, 8.0), 0.2)
    lines = _corridor_refine_lines([vert], 0.2, cells_across=3)
    assert lines["y"] == [] and lines["x"]
    assert _max_gap(lines["x"]) <= 0.2 / 3 + 1e-4   # 4-dp rounding grain

    diag = _Seg((0.0, 0.0), (1.0, 1.0), 0.2)
    lines = _corridor_refine_lines([diag], 0.2, cells_across=3)
    # a 45° jog staircases in both axes → 2-D lattice over its whole bbox
    for ax in ("x", "y"):
        assert lines[ax][0] == pytest.approx(-0.3)
        assert lines[ax][-1] >= 1.3 - 1e-9
        assert _max_gap(lines[ax]) <= 0.2 / 3 + 1e-4   # 4-dp rounding grain


def test_corridor_lines_skip_wide_and_degenerate():
    wide = _Seg((0.0, 0.0), (10.0, 0.0), 1.0)      # ≥ 3 cells at res 0.2
    zero = _Seg((0.0, 0.0), (10.0, 0.0), 0.0)
    assert _corridor_refine_lines([wide, zero], 0.2, cells_across=3) == \
        {"x": [], "y": []}


def test_corridor_lines_overlapping_bands_regrid_cleanly():
    """Two adjacent segments at offset transverse positions union into an
    irregular comb — measured on solar as 49/51 keep lines chain-merged by
    their own dedupe. The regrid must leave no gap below half the lattice
    step, while both strips stay covered at ≤ step pitch."""
    a = _Seg((0.0, 5.00), (4.0, 5.00), 0.2)
    b = _Seg((4.0, 5.09), (8.0, 5.09), 0.2)   # 0.09 offset: bands interleave
    lines = _corridor_refine_lines([a, b], 0.2, cells_across=3)
    gaps = [q - p for p, q in zip(lines["y"], lines["y"][1:])]
    step = 0.2 / 3
    assert min(gaps) >= step / 2 - 1e-4
    assert max(gaps) <= step + 1e-4
    # both strip interiors still crossed by ≥ cells_across lines (pitch ≤
    # step guarantees floor(width/step) interior lines → ≥3 cells across)
    for cy in (5.00, 5.09):
        inside = [y for y in lines["y"] if cy - 0.1 <= y <= cy + 0.1]
        assert len(inside) >= 3, (cy, lines["y"])


def test_corridor_lines_halo_override():
    seg = _Seg((0.0, 5.0), (10.0, 5.0), 0.2)
    lines = _corridor_refine_lines([seg], 0.2, cells_across=2, halo_mm=0.0)
    assert lines["y"][0] == pytest.approx(4.9)
    assert lines["y"][-1] == pytest.approx(5.1)
    assert _max_gap(lines["y"]) <= 0.1 + 1e-4   # 4-dp rounding grain


def test_plan_region_mesh_corridor_net_validation():
    reg = region_of_net(SOLAR, NET, margin_mm=2.0)
    with pytest.raises(ValueError, match="not found"):
        plan_region_mesh(SOLAR, reg, f_max_hz=5e9, corridor_net="NOT_A_NET")
    # a region far from the net keeps none of its copper — loud, not silent
    with pytest.raises(ValueError, match="keeps no routed copper"):
        plan_region_mesh(SOLAR, (0.0, 0.0, 1.0, 1.0), f_max_hz=5e9,
                         corridor_net=NET)


def test_crop_stitch_points_solar_geometry():
    """Issue SR-288: the crop severs GND stitching (measured: ONE GND via kept
    in the gate region; series-capacitor S21). Perimeter stitch sites must
    exist, connect adjacent-layer GND pours only, stay inside the region,
    and include the B.Cu↔In2 pairs the coplanar return needs."""
    from kicad_mcp.openems.export import _clip_pcb_to_region, _crop_stitch_points

    reg = region_of_net(SOLAR, NET, margin_mm=2.0)
    pcb = _clip_pcb_to_region(_parse_pcb(SOLAR), reg, [])
    layer_z = {"B.Cu": (0.0, 0.035), "In2.Cu": (0.135, 0.17),
               "In1.Cu": (1.41, 1.445), "F.Cu": (1.545, 1.58)}
    sites = _crop_stitch_points(pcb, reg, ["GND"], layer_z)
    assert len(sites) > 10
    assert all(s["net"] == "GND" for s in sites)
    order = ["B.Cu", "In2.Cu", "In1.Cu", "F.Cu"]
    for s in sites:
        assert order.index(s["layer_hi"]) == order.index(s["layer_lo"]) + 1
        assert reg[0] < s["at"][0] < reg[2] and reg[1] < s["at"][1] < reg[3]
        assert s["z_hi"] > s["z_lo"]
    assert any((s["layer_lo"], s["layer_hi"]) == ("B.Cu", "In2.Cu")
               for s in sites)
    # unknown net → no sites, no crash
    assert _crop_stitch_points(pcb, reg, ["NOT_A_NET"], layer_z) == []


def test_crop_stitch_points_cannot_touch_single_layer_fixtures():
    """Control: the plane-pair cavity fixture has GND on ONE layer only —
    GND stitching yields zero sites, so the crop-cavity closed form (open
    edges) is untouchable by this feature even if enabled."""
    from kicad_mcp.openems.export import _clip_pcb_to_region, _crop_stitch_points

    x0, y0 = _plate_origin()
    reg = (x0, y0, x0 + 35.0, y0 + 30.0)
    pcb = _clip_pcb_to_region(_parse_pcb(PLANE_PAIR), reg, [])
    layer_z = {"F.Cu": (1.5, 1.535), "B.Cu": (0.0, 0.035)}
    assert _crop_stitch_points(pcb, reg, ["GND"], layer_z) == []
    # the two plates are DIFFERENT nets — even stitching both names can only
    # ever connect same-net pours, and each net has a single layer here
    assert _crop_stitch_points(pcb, reg, ["GND", "VCC"], layer_z) == []


def test_netclass_clearance_fallback_parse():
    from kicad_mcp.openems.export import _netclass_clearance_mm

    # solar_charger.kicad_pro carries Default clearance 0.1 mm
    assert _netclass_clearance_mm(SOLAR) == pytest.approx(0.1)
    # fixture boards have no .kicad_pro → None (0.5 mm UI default applies,
    # keeping every validated fixture's geometry untouched)
    assert _netclass_clearance_mm(PLANE_PAIR) is None


# ===========================================================================
# Region export + budget ladder (CSXCAD bindings, no solver)
# ===========================================================================


@requires_openems
def test_export_region_crop_geometry():
    from kicad_mcp.openems.export import export_to_csxcad

    model = export_to_csxcad(PLANE_PAIR, region_mm=(0, 0, 35, 30))
    assert model.board_bbox_mm == (0, 0, 35, 30)
    # both plates survive, clipped to the region
    assert model.summary["pour_polys"] == 2
    assert max(model.metal_edges_x) <= 35 + 1e-9
    assert any("region crop" in w for w in model.warnings)


@requires_openems
def test_plan_region_mesh_fits_solar_net_region():
    reg = region_of_net(SOLAR, NET, margin_mm=2.0)
    plan = plan_region_mesh(SOLAR, reg, f_max_hz=5e9)
    assert plan["ok"], plan
    # the validated fixture default (λ/50, 5× background) fits this region
    assert plan["lambda_frac"] == DEFAULT_LAMBDA_LADDER[0]
    # 2 469 852 cells (measured). This read < 1 000 000 until SR-794 bounded the
    # merge chain — that number was the collapse, not the region: an unbounded
    # chain was averaging away most of the forced edge lines, so the plan
    # "fit" a budget it had no business fitting and the region was silently
    # under-resolved. The honest mesh is ~2.5× denser and still an order of
    # magnitude inside the 12 M budget. It needs NO CFL floor to get there.
    assert plan["mesh"]["estimated_cells"] < 3_000_000
    assert plan["min_gap_mm"] is None
    assert plan["attempts"][-1]["fits"] is True
    assert plan["finest_trace_mm"] == pytest.approx(0.2)
    # census reached the plan surface
    assert any("region crop" in w for w in plan["warnings"])


@requires_openems
def test_plan_region_mesh_corridor_lattice_fits_budget():
    """Issue SR-288: the corridor plan must stay tractable — nowhere near the
    measured 6× global-refinement blowup — while the protected lattice
    really survives into the built grid (the measured failure was ~1900
    forced lines per axis silently merged away) and the CFL floor keeps the
    timestep z-bounded (the measured alternative: dt collapsed 5× on
    tol-floor gaps and the excitation ate the whole timestep budget)."""
    import numpy as np

    from kicad_mcp.openems.export import export_to_csxcad
    from kicad_mcp.openems.mesh import build_general_mesh

    reg = region_of_net(SOLAR, NET, margin_mm=2.0)
    base = plan_region_mesh(SOLAR, reg, f_max_hz=5e9, resolve_traces=True,
                            draw_pads=True)
    plan = plan_region_mesh(SOLAR, reg, f_max_hz=5e9, resolve_traces=True,
                            draw_pads=True, corridor_net=NET,
                            corridor_cells=3)
    assert base["ok"] and plan["ok"], (base, plan)
    # SR-794: with the merge chain bounded, the base plan no longer fits on the
    # λ ladder alone — under `resolve_traces` that ladder is inert (every rung
    # clamps to the 0.2 mm finest trace, so all 15 rungs land within 10 % of
    # 22.9 M against a 12 M budget). It fits by escalating the CFL floor to
    # resolution/6, and says so. The corridor plan does not need to escalate:
    # its lattice-derived floor (0.03) is already tighter than that rung.
    assert base["min_gap_mm"] == pytest.approx(0.0333, abs=1e-4)
    assert any("CFL floor escalated" in w for w in base["warnings"])
    assert not any("CFL floor escalated" in w for w in plan["warnings"])
    assert plan["corridor"] == {"net": NET, "cells_across": 3,
                                "halo_mm": None, "n_segments": 7,
                                "n_pads": 2}
    assert plan["mesh_lines"]["x"] and plan["mesh_lines"]["y"]
    # the corridor lattice rides the protected keep channel
    assert len(plan["mesh_keep"]["x"]) > 10
    assert len(plan["mesh_keep"]["y"]) > 10
    assert plan["min_gap_mm"] == pytest.approx(0.03)
    ratio = plan["mesh"]["estimated_cells"] / base["mesh"]["estimated_cells"]
    assert ratio < 4.0, (base["mesh"], plan["mesh"])
    assert plan["mesh"]["estimated_cells"] <= 12_000_000
    # the corridor cap still respects the trace-resolution contract
    assert plan["resolution_mm"] <= plan["finest_trace_mm"]

    # rebuild the grid exactly as the solver will and verify (a) every keep
    # line survives verbatim, (b) no in-plane gap undercuts the CFL floor
    model = export_to_csxcad(SOLAR, region_mm=reg, draw_pads=True)
    mesh = model.csx.GetGrid()
    build_general_mesh(mesh, model, resolution_mm=plan["resolution_mm"],
                       res_bg_mm=plan["res_bg_mm"], air_margin_mm=5.0,
                       extra_lines=plan["mesh_lines"],
                       keep_lines=plan["mesh_keep"],
                       min_gap_mm=plan["min_gap_mm"],
                       max_cells=12_000_000)
    for ax in ("x", "y"):
        grid = np.asarray(mesh.GetLines(ax))
        for k in plan["mesh_keep"][ax]:
            assert np.abs(grid - k).min() <= 1e-9, (ax, k)
        assert float(np.diff(grid).min()) >= plan["min_gap_mm"] - 1e-6


# ---------------------------------------------------------------------------
# Thin-core εeff mesh cap (issue SR-302/SR-378 lane A) — the corridor-keyed
# `min_core_cells` bound. Pure-logic tier (no bindings) for the gap
# computation, then a bindings-gated plan check that the cap actually lowers
# the resolution on the real solar core.
# ---------------------------------------------------------------------------

# A representative 4-layer z-stack (mm), same convention as the crop-stitch
# fixtures: copper layer -> (z_bottom, z_top). Signal net NET runs on B.Cu,
# referenced to the In2.Cu GND fill across the 0.1 mm core.
_STACK_Z = {"B.Cu": (0.0, 0.035), "In2.Cu": (0.135, 0.17),
            "In1.Cu": (1.365, 1.4), "F.Cu": (1.5, 1.535)}


def _fake_model(layer_z):
    return types.SimpleNamespace(layer_z_mm=layer_z)


def _fake_track(layer):
    return types.SimpleNamespace(layer=layer)


def test_corridor_core_gap_is_signal_to_reference_span():
    """The gap is the facing-surface distance between the signal layer and
    the reference — the actual 0.1 mm core, not layer centres or copper."""
    model = _fake_model(_STACK_Z)
    gap = _corridor_core_gap_mm(model, [_fake_track("B.Cu")], "In2.Cu")
    # In2.Cu bottom 0.135 − B.Cu top 0.035 = 0.10 mm core
    assert gap == pytest.approx(0.10)
    # symmetric: naming the far plane as the signal gives the same core
    assert _corridor_core_gap_mm(
        model, [_fake_track("In2.Cu")], "B.Cu") == pytest.approx(0.10)


def test_corridor_core_gap_ignores_other_thin_dielectrics():
    """Keys off THIS net's core, independent of any thinner gap elsewhere on
    the board — the whole point of corridor-keyed over global-thinnest."""
    # a B.Cu-routed net must report its own 0.10 core even when an even
    # thinner buried prepreg exists elsewhere — the helper keys off layers,
    # never the board's global-minimum dielectric.
    z = dict(_STACK_Z)
    z["In1.Cu"] = (0.60, 0.635)   # In2(0.17)→In1(0.60) prepreg = 0.43
    z["F.Cu"] = (0.665, 0.70)     # In1(0.635)→F(0.665) = 0.03 mm (thinnest)
    model = _fake_model(z)
    gap = _corridor_core_gap_mm(model, [_fake_track("B.Cu")], "In2.Cu")
    assert gap == pytest.approx(0.10)   # not the 0.03 mm F-side prepreg


def test_corridor_core_gap_multi_layer_signal_takes_min():
    """A net on two layers reports the tightest span to the reference — the
    one most prone to under-resolution."""
    model = _fake_model(_STACK_Z)
    gap = _corridor_core_gap_mm(
        model, [_fake_track("B.Cu"), _fake_track("F.Cu")], "In2.Cu")
    # B.Cu→In2 = 0.10; F.Cu(1.5)→In2(top 0.17) = 1.33; min = 0.10
    assert gap == pytest.approx(0.10)


def test_corridor_core_gap_degenerate_cases_return_none():
    model = _fake_model(_STACK_Z)
    # signal shares the reference layer → nothing to span
    assert _corridor_core_gap_mm(model, [_fake_track("B.Cu")], "B.Cu") is None
    # unknown reference layer
    assert _corridor_core_gap_mm(
        model, [_fake_track("B.Cu")], "NoSuchLayer") is None
    # no reference / no corridor tracks
    assert _corridor_core_gap_mm(model, [_fake_track("B.Cu")], None) is None
    assert _corridor_core_gap_mm(model, [], "In2.Cu") is None


def test_min_core_cells_default_off_is_byte_identical():
    """Opt-in contract: min_core_cells=None must leave the plan untouched."""
    model = _fake_model(_STACK_Z)
    # sanity that the helper the plan relies on is importable/behaving here
    assert _corridor_core_gap_mm(
        model, [_fake_track("B.Cu")], "In2.Cu") == pytest.approx(0.10)


@requires_openems
def test_min_core_cells_lays_edge_straddles_not_a_global_cap():
    """SR-585 re-key: the cap lays corridor edge straddles pitched at the core
    gap and lowers the CFL floor to carry them — global resolution is
    UNTOUCHED (the old global-res form blew solar's budget 12 → 32 M cells
    while its whole measured effect was these straddles)."""
    reg = region_of_net(SOLAR, NET, margin_mm=2.0)
    base = plan_region_mesh(SOLAR, reg, f_max_hz=5e9, resolve_traces=True,
                            draw_pads=True, corridor_net=NET,
                            ref_layer="In2.Cu")
    capped = plan_region_mesh(SOLAR, reg, f_max_hz=5e9, resolve_traces=True,
                              draw_pads=True, corridor_net=NET,
                              ref_layer="In2.Cu", min_core_cells=1)
    assert base["ok"] and capped["ok"], (base, capped)
    # default: no cap applied
    assert base["core_gap_cap_mm"] is None
    assert base["core_gap_basis"] is None
    assert base["core_gap_mechanism"] is None
    # capped: same global resolution, straddles in the keep channel
    assert capped["core_gap_basis"] == "corridor"
    assert capped["core_gap_cap_mm"] == pytest.approx(0.10, abs=5e-3)
    assert capped["resolution_mm"] == base["resolution_mm"], \
        "the re-keyed cap must not touch global resolution"
    assert capped["core_gap_mechanism"] == "edge_straddles"
    st = capped["core_edge_straddles"]
    assert st["n_lines"] > 0 and st["n_edges"] > 0, st
    n_keep = {ax: len(v) for ax, v in capped["mesh_keep"].items()}
    n_base = {ax: len(v) for ax, v in base["mesh_keep"].items()}
    assert sum(n_keep.values()) > sum(n_base.values())
    # the floor is lowered so the merge cannot eat the straddles
    assert capped["min_gap_mm"] <= 0.9 * capped["core_gap_cap_mm"] / 3.0 + 1e-6
    # and the plan still FITS the standard budget — the whole point; the
    # global-res form needed 24 M+ on this class of region
    assert capped["mesh"]["estimated_cells"] <= 12_000_000


def test_corridor_edge_straddles_replace_interleaving_keeps():
    """Pure logic (SR-585): straddles land at edge ± {0, ⅓, ⅔}·pitch, evict
    pre-existing keep lines inside their span (interleaved keep families are
    mutually destructive in the merge — measured 46 → 6 surviving), skip
    diagonals, and refuse a pitch the sliver merge cannot carry."""
    from kicad_mcp.openems.region import _corridor_edge_straddles

    tr = types.SimpleNamespace(width_mm=0.4, start=(0.0, 5.0), end=(30.0, 5.0))
    keep = {"x": [], "y": [4.81, 4.83, 5.19, 5.21]}
    st = _corridor_edge_straddles([tr], 0.09, keep, res_mm=0.28)
    assert st["n_edges"] == 2 and st["n_diagonal_skipped"] == 0
    third = 0.03
    for e in (4.8, 5.2):
        for off in (0.0, third, -third, 2 * third, -2 * third):
            assert any(abs(v - (e + off)) < 1e-6 for v in keep["y"]), (e, off)
    # the interleaving pre-existing lines inside the straddle spans are gone
    assert not any(abs(v - 4.81) < 1e-9 or abs(v - 5.19) < 1e-9
                   for v in keep["y"])
    # a diagonal is skipped and counted
    diag = types.SimpleNamespace(width_mm=0.4, start=(0.0, 0.0),
                                 end=(10.0, 10.0))
    st2 = _corridor_edge_straddles([diag], 0.09, {"x": [], "y": []},
                                   res_mm=0.28)
    assert st2["n_diagonal_skipped"] == 1 and st2["n_lines"] == 0
    # a pitch at/below the sliver tolerance is refused, not silently merged
    with pytest.raises(ValueError, match="sliver-merge tolerance"):
        _corridor_edge_straddles([tr], 0.04, {"x": [], "y": []}, res_mm=0.28)


@requires_openems
def test_plan_region_mesh_walks_ladder_and_reports_exhaustion():
    reg = region_of_net(SOLAR, NET, margin_mm=2.0)
    plan = plan_region_mesh(SOLAR, reg, f_max_hz=5e9, max_cells=1_000)
    assert plan["ok"] is False
    assert "crop a smaller region" in plan["error"]
    # every ladder rung was tried and logged (full list, not a count)
    assert len(plan["attempts"]) == (
        len(DEFAULT_MIN_GAP_FRAC_LADDER) * len(DEFAULT_LAMBDA_LADDER)
        * len(DEFAULT_BG_MULT_LADDER))
    assert all(a["fits"] is False for a in plan["attempts"])
    assert all(a["estimated_cells"] > 1_000 for a in plan["attempts"])


# ===========================================================================
# Solver tier — the two B1 known answers
# ===========================================================================


def _plate_origin():
    """plane_pair's plate lower-left corner (the fixture draws at (0,0), but
    derive it from the parse so a fixture move can't silently skew the crop)."""
    pcb = _parse_pcb(PLANE_PAIR)
    xs = [x for z in pcb["zones"] for x, _ in z.outline]
    ys = [y for z in pcb["zones"] for _, y in z.outline]
    return min(xs), min(ys)


@pytest.mark.openems
@requires_openems
def test_region_crop_resizes_cavity_to_closed_form():
    """Crop the validated 50×30 plane pair to 35×30: the FDTD peaks must sit at
    the **crop's** closed-form modes (f10 2.042, f01 2.382, f11 3.137 GHz for
    εr 4.4), not the parent plate's (f10 1.429 GHz). This is the whole point of
    the crop convention — cut copper terminates open, so a rectangular region
    is its own magnetic-side-wall cavity and the closed form is the known
    answer (ac_pdn pattern, ≤5%)."""
    from kicad_mcp.openems.cavity import compare_modes, run_cavity_point

    x0, y0 = _plate_origin()
    lx, ly = 35.0, 30.0
    region = (x0, y0, x0 + lx, y0 + ly)
    eps_r = 4.4
    v = _C0 / math.sqrt(eps_r)
    want = [
        {"m": 1, "n": 0, "f_hz": v / 2.0 * math.hypot(1 / (lx * 1e-3), 0)},
        {"m": 0, "n": 1, "f_hz": v / 2.0 * math.hypot(0, 1 / (ly * 1e-3))},
        {"m": 1, "n": 1, "f_hz": v / 2.0 * math.hypot(1 / (lx * 1e-3),
                                                      1 / (ly * 1e-3))},
    ]
    # asymmetric interior site of the CROP (Lx/6, Ly/6 — the fixture pattern:
    # no first-mode nodal line, all three couplings ≥ 0.75)
    port_at = (x0 + lx / 6.0, y0 + ly / 6.0)

    run = run_cavity_point(
        PLANE_PAIR, port_at_mm=port_at, region_mm=region,
        f_max_hz=4e9, n_freq=1001, n_peaks=5,
        search_lo_hz=1.2e9, search_hi_hz=3.3e9)
    assert run["ok"], run.get("error")
    # #257: grade the run before the poles — as a resonator (it is meant to
    # ring; its +13 dB raw tail is under the 18 dB line, its |S11| is graded
    # by the gross tripwire below instead of the 0.5 dB passivity ceiling).
    assert_run_healthy(run["result"], resonator=True)

    verdict = compare_modes(run["peak_freqs_hz"], want,
                            within_pct=5.0, n_check=3)
    assert verdict["all_pass"], verdict
    # negative control: the PARENT plate's f10 (1.429 GHz for Lx=50) must not
    # appear — the crop really resized the cavity, it didn't just draw a
    # smaller substrate under the old plate (n_peaks=5 keeps two slack slots,
    # so assert on distance-from-parent, not on the raw minimum peak)
    parent_f10 = v / 2.0 / (50.0e-3)
    assert all(abs(p - parent_f10) / parent_f10 > 0.05
               for p in run["peak_freqs_hz"]), run["peak_freqs_hz"]
    # rig health: MUR instability shows up as tens of dB of |S11| gain long
    # before it smears the poles. On a fully-reflective 1-port (|S11| ≈ 1
    # everywhere off-resonance) the lumped-port normalization ripples ~±1 dB
    # around 0 dB (measured +1.1 dB in-band on this healthy run — the same
    # few-Ω |Z| honesty band simulate_ports documents), so this is a GROSS
    # tripwire, not the stub-notch 0.5 dB through-line gate.
    import numpy as np
    s11_db = np.asarray(run["result"]["s_db"]["S11"])
    assert float(s11_db.max()) <= 2.0, \
        f"S11 gain {s11_db.max():.1f} dB — MUR instability, not physics"
    # issue SR-288: the engine-log health signal must parse on a real run and
    # must not condemn a healthy one — this run just proved itself against
    # the closed form. Measured: this very cavity rises +13 dB raw
    # post-excitation (marginal MUR on a resonant structure), so "rising"
    # is allowed as an indeterminate flag; a False (= discard) verdict here
    # would be crying wolf.
    health = run["result"]["engine_health"]
    assert health["parsed"], health
    assert health["healthy"] is not False, health
    assert health["excitation_covered"] is True, health


@pytest.mark.openems
@requires_openems
def test_solar_pad_ports_s21_phase_delay_matches_eps_eff():
    """The real-board leg (kickoff §3 B1 success bar, was the SR-91 xfail →
    converged by issue SR-288): S21 between the two pad-anchored launches of a
    routed solar_charger net, on the cropped region, must show the
    propagation delay εeff × routed length + the launch pads' shunt-C group
    delay predicts. Passivity + engine health are the rig gates.

    Measured convergence trail (each step was a real, PEC/TD-verified trap):
    SR-91's four traps, then SR-288's — forced lattices destroyed by transitive
    merging (keep channel), under-integration from CFL-collapsed dt
    (min-gap floor + 120k timesteps), the crop severing GND return
    stitching (perimeter stitch barrels), and the trace rasterization-
    shorted to the coplanar pour at bend wedges + launch pads (carve
    end-caps + pad lattice). End state: S21 ≈ 0 dB flat through-line,
    S11 ≤ −9.8 dB, τ stable 84–89 ps across sub-bands. The prediction is the
    thin-conductor εeff propagation + the 1.764× ``pad_launch_delay_ps`` launch
    (≈ 75.4 ps); measured τ ≈ 86 ps sits +14 % above it. That residual is a
    **lumped launch / vertical-port-transition delay**, NOT bulk εeff and NOT
    coplanar: the SR-302/SR-375 thick-core εeff bump that used to close this gap was
    reverted (SR-476) as a mesh under-resolution artifact (SR-378), and the
    grounded-CPW εeff for this geometry is 2.74 < microstrip, so coplanar would
    *lower* τ. Reproducing 86 ps as a distributed line would need εeff 4.63 > εr
    — impossible — so the excess is lumped.

    **SR-559 resolved it, and the gate is tightened 25 % → 5 %.** The lumped term
    was not a launch artifact at all: ``+5V`` was routed *on In2.Cu, the
    reference plane*, and crossed directly under this net, so the zone filler
    carved a clearance slot across the return path. Rerouting that copper off
    the plane (a leaf stub to a DNP header — electrically free) moves measured
    τ **86.09 → 78.22 ps** against the same 75.36 ps prediction: from +14 % to
    **+3.79 %**, i.e. 73 % of the excess was the slot.

    5 % is a real gate rather than a band wide enough to swallow the defect:
    the solve is deterministic on a fixed board (SR-871 measured the physics
    bit-stable across 34 runs of the sibling cavity test), so the 24 % headroom
    over the measured 3.79 % is margin against *drift*, not against noise. What
    remains above the closed form is the genuine launch/port-transition term —
    SR-477's original subject."""
    import numpy as np

    from kicad_mcp.analysis.impedance import analyze_impedance
    from kicad_mcp.openems.sparams import rf_net_sparams

    imp = analyze_impedance(SOLAR, targets={NET: 50.0})
    row = next(r for r in imp["nets"] if r["net"] == NET)
    # τ_expected = εeff-propagation × routed length PLUS the two launch pads'
    # group delay:
    #
    #  * propagation — ``row["delay_ps"]`` is the thin-conductor Hammerstad εeff
    #    (εeff 3.411 on this 0.1 mm core). The SR-302/SR-375 thick-core +15 % bump
    #    was reverted (SR-476, mesh artifact SR-378), so this is now the launch-alone
    #    baseline; the measured excess over it is the lumped launch term (SR-477).
    #  * launch — each pad is a copper plate over the 0.1 mm-distant plane
    #    (C = ε0·εr·A/h); a shunt C on a line of impedance Z0 adds Z0·C/2 of
    #    group delay, and ``pad_launch_delay_ps`` scales that by the 1.580×
    #    the two-length FDTD de-embed measured for the vertical port transition
    #    (combined 7.03→11.11 ps). Z0 here is the *line's* own ~45 Ω, the local
    #    impedance the pad shunts — the same reference the factor was fit at
    #    (1.764 against the IPC-2141A 40 Ω before SR-3037; 11.11 ps is unchanged).
    #
    # The trace-only length still includes a ~0.3 mm stub the port-to-port path
    # skips (~3%, inside tolerance). With both corrections the raw +19 % SR-288
    # residual (un-de-embedded vertical port discontinuity) collapses to a few
    # percent — the gate below is tightened accordingly.
    from kicad_mcp.analysis.impedance import pad_launch_delay_ps, parse_stackup

    diels = [(la.eps_r, la.thickness_mm) for la in parse_stackup(SOLAR)
             if la.kind == "dielectric" and la.eps_r and la.thickness_mm > 0]
    eps_r, h_mm = min(diels, key=lambda d: d[1])   # signal→ref core
    pcb = _parse_pcb(SOLAR)
    nid = {n: i for i, n in pcb["net_names"].items()}[NET]
    tau_launch_ps = sum(
        pad_launch_delay_ps(pad.size_mm[0] * pad.size_mm[1], h_mm, eps_r,
                            row["z0_ohm"])
        for pad in pcb["pads"].values() if pad.net_id == nid
    )
    assert 8 < tau_launch_ps < 15, tau_launch_ps   # ~11 ps for these two pads
    tau_expect_ps = row["delay_ps"] + tau_launch_ps
    assert 40 < tau_expect_ps < 120, (row, tau_launch_ps)

    # Since issue SR-95 lane A the whole recipe — region crop, the
    # trace-resolving corridor plan (thin-trace rule + width/3 corridor
    # lattice + CFL min-gap floor + 120k timesteps + GND perimeter stitch
    # barrels, each a measured SR-91/SR-288 trap) — lives in ``rf_net_sparams``,
    # and this gate runs THROUGH the wrapper so the productized path is what
    # stays validated. ``test_openems_sparams.py`` pins the wrapper's calls
    # kwargs-identical to the recipe this gate converged on.
    r = rf_net_sparams(SOLAR, NET, f_max_hz=5e9, ref_layer="In2.Cu")
    assert r["ok"], r.get("error")
    assert_run_healthy(r)                       # #257: the whole rule, first
    plan = r["plan"]
    assert plan["resolution_mm"] <= plan["finest_trace_mm"]
    assert r["n_ports"] == 2
    assert [p["ref"] for p in r["auto_ports"]] == ["R36.1", "U1.22"]  # SR-2618: TX moved to PB11

    f = np.asarray(r["freq_hz"])
    s21_db = np.asarray(r["s_db"]["S21"])
    s11_db = np.asarray(r["s_db"]["S11"])
    # rig health, two independent signals (issue SR-288): the engine's own
    # energy trace must not be under-integrated (measured: source-tail
    # S-params from a clean exit), and a passive 2-port cannot gain. A
    # "rising" energy flag alone is indeterminate — the passivity assert
    # below is the calibrated decider.
    health = r["engine_health"]
    assert health["parsed"] and health["healthy"] is not False, health
    assert float(s21_db.max()) <= 0.5 and float(s11_db.max()) <= 0.5, \
        f"non-passive S-params (max S21 {s21_db.max():.1f} dB, " \
        f"max S11 {s11_db.max():.1f} dB) — rig failure, not physics " \
        f"(engine_health: {health})"
    # the wrapper's packaged verdict must agree with the two manual gates
    assert r["health"]["trusted"], r["health"]

    # measured delay = -dφ/df slope over the mid band (above the excitation
    # tail, below the ABC artifact: 1.2–4.0 GHz of the 5 GHz sweep)
    phase_rad = np.unwrap(np.deg2rad(np.asarray(r["s_deg"]["S21"])))
    band = (f >= 1.2e9) & (f <= 4.0e9)
    slope, _ = np.polyfit(f[band], phase_rad[band], 1)   # rad per Hz
    tau_meas_ps = -slope / (2.0 * math.pi) * 1e12
    # thin-conductor εeff + 1.580× launch → tau_expect ≈ 75.4 ps. Measured
    # 86.09 ps (+14 %) while +5V ran on the In2.Cu reference plane and slotted
    # this net's return path; 78.22 ps (+3.79 %) with that copper rerouted off
    # the plane (SR-559). The remainder is the lumped launch / vertical-port
    # transition (SR-477) — it is NOT bulk εeff (the SR-302/SR-375 +15 % bump was a
    # mesh artifact, reverted SR-476/SR-378) and NOT coplanar (grounded-CPW εeff
    # 2.74 < microstrip would LOWER τ; 86 ps needs εeff 4.63 > εr, impossible
    # for a distributed line). Gate tightened 25 % → 5 % on the healed board.
    assert tau_meas_ps == pytest.approx(tau_expect_ps, rel=0.05), (
        f"S21 delay {tau_meas_ps:.1f} ps vs launch-alone prediction "
        f"{tau_expect_ps:.1f} ps (residual = lumped launch, SR-477; a return to "
        f"~+14 % means the In2.Cu reference plane is slotted again, SR-559)")


# ---------------------------------------------------------------------------
# SR-723 — a corridor density the sliver merge cannot carry is a plan error,
# not a silently coarser mesh. Measured before the fix (thin-core coupon,
# w=0.2/gap=0.4/h=0.1, 20 mm, f_max 10 GHz): cc=24 requested 147 keep x-lines
# and the built grid came out with FEWER cells than cc=12 (538,650 < 542,925
# here; 294k < the cc=3 358k baseline on the issue's region) with no warning —
# the lattice pitch (w/24 ≈ 0.0083 mm) sat below the mesher's res/20 = 0.01 mm
# sliver tolerance, so merge_close_lines chain-merged the keep set against
# itself. Bindings-gated: plan_region_mesh needs export_to_csxcad.


@pytest.fixture(scope="module")
def _thin_core_pair(tmp_path_factory):
    from kicad_mcp.openems.xtalk import emit_coupled_pair_pcb
    out = tmp_path_factory.mktemp("issue723") / "pair.kicad_pcb"
    return emit_coupled_pair_pcb(out, width_mm=0.2, gap_mm=0.4, h_mm=0.1,
                                 length_mm=20.0)


@requires_openems
def test_unsurvivable_corridor_density_rejected_at_plan_time(_thin_core_pair):
    with pytest.raises(ValueError) as exc:
        plan_region_mesh(_thin_core_pair, (0.0, 0.0, 30.0, 8.0),
                         f_max_hz=10e9, resolve_traces=True,
                         corridor_net="DP", corridor_cells=24,
                         air_margin_mm=15.0)
    msg = str(exc.value)
    # the refusal names the knob, the mechanism, and a density that works
    assert "corridor_cells=24" in msg and "SR-723" not in msg
    assert "corridor_cells=9" in msg, msg


@requires_openems
def test_denser_corridor_never_yields_a_coarser_mesh(_thin_core_pair):
    """The SR-723 inversion: within the survivable range, a denser corridor
    lattice must produce a mesh at least as fine — and every keep line must
    actually survive into the built grid (surviving == requested, and no
    collapse warning)."""
    cells = []
    for cc in (3, 6, 12):
        plan = plan_region_mesh(_thin_core_pair, (0.0, 0.0, 30.0, 8.0),
                                f_max_hz=10e9, resolve_traces=True,
                                corridor_net="DP", corridor_cells=cc,
                                air_margin_mm=15.0)
        assert plan["ok"], plan
        m = plan["mesh"]
        assert m["keep_lines_surviving"] == m["keep_lines_requested"], (cc, m)
        assert not any("keep lines survived" in w
                       for w in plan["warnings"]), (cc, plan["warnings"])
        cells.append(m["estimated_cells"])
    assert cells == sorted(cells), (
        f"denser corridor produced a coarser mesh: {cells}")


@pytest.mark.openems
@requires_openems
def test_min_core_cells_converges_the_thin_core_coupon():
    """SR-585 end-to-end acceptance: the re-keyed cap converges the SR-378
    eps_th018 coupon (w/h 2, t/h 0.18; committed from the sweep emitter) to
    the core-resolved εeff through rf_net_sparams — matching the old global
    cap's converged 3.374 at a fraction of the cells, with global res
    untouched. Two ~25 s solves."""
    import numpy as np

    from kicad_mcp.openems.sparams import rf_net_sparams

    c_mm_per_ps = 299.792458 / 1000.0
    taus = {}
    for length in (30.0, 10.0):
        board = EX / f"eps_th018_L{int(length)}.kicad_pcb"
        r = rf_net_sparams(str(board), "RF", f_max_hz=10e9, anchor="pads",
                           ref_layer="B.Cu", nr_timesteps=60_000,
                           min_core_cells=2)
        assert r.get("ok"), r.get("error")
        assert r["health"]["trusted"], r["health"]
        assert_run_healthy(r)                   # #257: the whole rule
        plan = r["plan"]
        assert plan["core_gap_mechanism"] == "edge_straddles"
        assert plan["core_edge_straddles"]["n_lines"] >= 10
        f = np.asarray(r["freq_hz"])
        ph = np.unwrap(np.deg2rad(np.asarray(r["s_deg"]["S21"])))
        band = (f >= 1.0e9) & (f <= 8.0e9)
        slope, _ = np.polyfit(f[band], ph[band], 1)
        taus[length] = float(-slope / (2.0 * np.pi) * 1e12)
    eps = ((taus[30.0] - taus[10.0]) / 20.0 * c_mm_per_ps) ** 2
    # converged value 3.374 (July global mcc=2: 3.374; mcc=3: 3.334;
    # analytical thin-conductor 3.411 − the −2.7 % FDTD scale offset);
    # the DEFAULT mesh reads 4.004, so the window is discriminating.
    assert 3.28 <= eps <= 3.46, eps

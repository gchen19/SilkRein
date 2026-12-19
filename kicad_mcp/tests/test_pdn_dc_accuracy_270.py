"""#270, #271, #272, #347 — the DC PDN solve against closed-form answers.

Each board is small enough that the right resistance is known without the
solver: a sheet is ``ρ/t · L/W``, a pad spreads current as a disc, a thermal
spoke is ``ρ/t · gap/width``, a plated hole is ``ρ · L / A``. The boards carry
their fill as the filler would have drawn it.
"""
from __future__ import annotations

import math
import shutil
import subprocess
from pathlib import Path

import networkx as nx
import numpy as np
import pytest
import scipy.sparse as sp
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import spsolve

from kicad_mcp.analysis import analyze_pdn
from kicad_mcp.analysis.pdn import (
    COPPER_RHO_OHM_M,
    _add_zones_to_graph,
    _effective_resistances,
    _node_xy,
    _parse_pcb,
    _Zone,
    check_ampacity,
    check_via_ampacity,
    segment_currents,
)

REPO = Path(__file__).resolve().parents[2]
SOLAR_PCB = REPO / "solar_charger" / "solar_charger.kicad_pcb"
T_CU = 35e-6
R_SHEET_MOHM = COPPER_RHO_OHM_M / T_CU * 1000.0


# --- boards ------------------------------------------------------------------


def rect(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def smd(ref, x, y, w, h, extra="", shape="rect", layer="F.Cu"):
    pad = (f'(pad "1" smd {shape} (at 0 0) (size {w} {h}) '
           f'(layers "{layer}") (net 1 "GND") {extra})')
    return (ref, x, y, pad)


def write_board(path: Path, pads, fills, *, zone="(connect_pads yes (clearance 0.2))",
                tracks=(), vias=(), layers=("F.Cu",), relief=(0.5, 0.5)) -> Path:
    """``fills``: the copper polygons, on every one of ``layers``."""
    def pts(poly):
        return " ".join(f"(xy {x:.6f} {y:.6f})" for x, y in poly)

    out = ['(kicad_pcb (version 20241229) (generator "kicad_mcp_test")',
           '(general (thickness 1.6)) (paper "A4")',
           '(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (44 "Edge.Cuts" user))',
           '(net 0 "") (net 1 "GND")']
    out += [(f'(footprint "t:p" (layer "F.Cu") (at {x} {y}) '
             f'(property "Reference" "{ref}" (at 0 0 0) (layer "F.SilkS")) {pad})')
            for ref, x, y, pad in pads]
    out += [f'(segment (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width {w}) '
            f'(layer "F.Cu") (net 1))' for a, b, w in tracks]
    out += [f'(via (at {x} {y}) (size {s}) (drill {d}) (layers "F.Cu" "B.Cu") (net 1))'
            for x, y, s, d in vias]
    if fills:
        names = " ".join(f'"{ly}"' for ly in layers)
        allp = np.concatenate([np.asarray(p, float) for p in fills])
        (x0, y0), (x1, y1) = allp.min(axis=0), allp.max(axis=0)
        out.append(f'(zone (net 1) (net_name "GND") (layers {names}) {zone} '
                   f'(fill yes (thermal_gap {relief[0]}) (thermal_bridge_width {relief[1]})) '
                   f'(polygon (pts {pts(rect(x0, y0, x1, y1))}))')
        out += [f'(filled_polygon (layer "{ly}") (pts {pts(p)}))' for ly in layers for p in fills]
        out.append(")")
    out.append(")")
    path.write_text("\n".join(out))
    return path


def solve(pcb, source="A", sinks=("B",), amps=1.0, **kw):
    kw.setdefault("copper_thickness_m", T_CU)
    res = analyze_pdn(pcb, {
        "net": "GND", "source": {"ref": source, "pad": "1"},
        "sinks": [{"ref": s, "pad": "1", "current_a": amps} for s in sinks],
        "rail_voltage_v": 3.3, "max_drop_pct": 50.0}, **kw)
    assert res["ok"], res
    return res


def r_mohm(res, i=0):
    assert res["paths"][i]["reachable"], res
    return res["paths"][i]["resistance_mohm"]


def two_discs_mohm(L, W, p, q, a, b, n=200):
    """Two equipotential discs of radius ``a``, ``b`` at ``p``, ``q`` on an
    insulated ``L × W`` sheet: the discs' images in the four edges."""
    m = np.arange(-n, n + 1)

    def log_sum(at, src, radius):
        x = np.concatenate([2 * m * L + src[0], 2 * m * L - src[0]])
        y = np.concatenate([2 * m * W + src[1], 2 * m * W - src[1]])
        d = np.hypot(at[0] - x[:, None], at[1] - y[None, :])
        return np.log(np.maximum(d, radius))

    v = (log_sum(p, q, b) - log_sum(p, p, a)) - (log_sum(q, q, b) - log_sum(q, p, a))
    return R_SHEET_MOHM * float(v.sum()) / (2 * math.pi)


# --- #270: the mesh ----------------------------------------------------------


@pytest.mark.parametrize("step", [1.0, 0.7, 0.5])
@pytest.mark.parametrize("size", [(20, 10), (19.3, 7.7), (30, 2.4)])
def test_a_sheet_is_rho_over_t_l_over_w_at_any_step(size, step):
    """Done-when: the analytic sheet within 1 % at a 1 mm step. The half-open
    grid read it ``step/L`` low."""
    length, width = size
    g = nx.Graph()
    _add_zones_to_graph(g, [_Zone(net_id=1, layers=["F.Cu"], outline=rect(0, 0, length, width))],
                        1, resolution_mm=step, copper_thickness_m=T_CU)
    for n in list(g.nodes):
        x = _node_xy(n)[0]
        if x < 1e-6:
            g.add_edge("S", n, resistance=1e-9)
        elif x > length - 1e-6:
            g.add_edge("T", n, resistance=1e-9)
    got = _effective_resistances(g, "S", ["T"])["T"] * 1000.0
    assert got == pytest.approx(R_SHEET_MOHM * length / width, rel=0.01)


@pytest.mark.parametrize(("shape", "size", "radius"), [
    ("circle", (0.6, 0.6), 0.3), ("circle", (1.4, 1.4), 0.7), ("rect", (1.0, 1.0), 0.5902)])
def test_a_pad_spreads_current_as_its_own_size(tmp_path, shape, size, radius):
    """Done-when: a single-pad drop moves under 3 % between 1 mm and 0.5 mm,
    here to the closed form too. A square of side ``s`` is a disc of 0.5902 s."""
    p, q = (5.2, 5.2), (74.8, 5.1)
    exact = two_discs_mohm(80, 28, p, q, radius, radius)
    pcb = write_board(tmp_path / "p.kicad_pcb",
                      [smd("A", *p, *size, shape=shape), smd("B", *q, *size, shape=shape)],
                      [rect(0, 0, 80, 28)])
    got = [r_mohm(solve(pcb, zone_resolution_mm=h, check_convergence=False)) for h in (1.0, 0.5)]
    assert got == pytest.approx([exact, exact], rel=0.03)
    assert got[0] == pytest.approx(got[1], rel=0.03)


def test_a_settled_answer_keeps_the_asked_step_and_says_so(tmp_path):
    pcb = write_board(tmp_path / "s.kicad_pcb", [smd("A", 5, 5, 1, 1), smd("B", 75, 5, 1, 1)],
                      [rect(0, 0, 80, 28)])
    res = solve(pcb)
    note = res["mesh"]["convergence"]
    assert note["checked"] and note["converged"], note
    assert note["max_change_pct"] < 5.0
    assert (note["step_mm"], note["compared_with_mm"]) == (1.0, 0.5)
    assert res["mesh"]["refined_from_mm"] is None
    assert not any("converged" in w for w in res["warnings"])


def test_a_moving_answer_is_refined_and_warned(tmp_path):
    """A 1.2 mm strip at 37° to the grid: ``ρ/t · L/W`` between its pads. The
    0.5 mm mesh reads it 8 % high and the next one shows it."""
    c, s = math.cos(math.radians(37)), math.sin(math.radians(37))
    at = [(c * t - s * v, s * t + c * v) for t, v in (
        (0, -0.6), (33, -0.6), (33, 0.6), (0, 0.6), (1.5, 0), (31.5, 0))]
    pcb = write_board(tmp_path / "n.kicad_pcb",
                      [smd("A", *at[4], 0.4, 0.4), smd("B", *at[5], 0.4, 0.4)], [at[:4]])
    res = solve(pcb)
    mesh = res["mesh"]
    assert mesh["step_mm"] == 0.25 and mesh["refined_from_mm"] == 1.0
    assert any("still moving with the step" in w for w in res["warnings"])
    assert r_mohm(res) == pytest.approx(R_SHEET_MOHM * 30 / 1.2, rel=0.05)
    once = solve(pcb, zone_resolution_mm=0.5, check_convergence=False)
    assert once["mesh"]["step_mm"] == 0.5
    assert once["mesh"]["convergence"]["checked"] is False
    assert r_mohm(once) > 1.05 * r_mohm(res)


# --- #271: thermal reliefs, splits, barrels ----------------------------------


def relief_fill(outer, cx, cy, half, gap, width):
    """A fill with a square relief round a pad of half-side ``half`` at
    ``(cx, cy)`` and two spokes, left and right, reaching into the pad."""
    h, w, t = half + gap, width / 2, half * 0.5
    x0, y0, x1, y1 = outer
    # Two C-shaped halves' worth of hole, cut by the spokes, joined by slits.
    upper = [(cx - h, cy - w), (cx - t, cy - w), (cx + t, cy - w), (cx + h, cy - w),
             (cx + h, cy - h), (cx - h, cy - h)]
    lower = [(cx - h, cy + w), (cx - h, cy + h), (cx + h, cy + h), (cx + h, cy + w)]
    if t:
        # the spokes stop inside the pad: the middle of the hole is open
        upper = [(cx - h, cy - w), (cx - t, cy - w), (cx - t, cy + w), (cx - h, cy + w),
                 *lower[1:3], (cx + h, cy + w), (cx + t, cy + w), (cx + t, cy - w),
                 (cx + h, cy - w), (cx + h, cy - h), (cx - h, cy - h)]
    slit = (cx - h, y0)
    start = upper.index((cx - h, cy - h))
    hole = upper[start:] + upper[:start] + [upper[start]]
    return [(x0, y0), slit, *hole, slit, (x1, y0), (x1, y1), (x0, y1)]


THERMAL = "(connect_pads (clearance 0.2))"


def _relief_pair(tmp_path, gap, width):
    """``(result with the relief, the same pad joined solidly)``."""
    pads = [smd("A", 10, 10, 1, 1), smd("B", 35, 10, 1, 1, "(zone_connect 2)")]
    kw = {"zone": THERMAL, "relief": (gap, width)}
    cut = write_board(tmp_path / "cut.kicad_pcb", pads,
                      [relief_fill((0, 0, 40, 20), 10, 10, 0.5, gap, width)], **kw)
    whole = write_board(tmp_path / "whole.kicad_pcb", pads, [rect(0, 0, 40, 20)], **kw)
    return solve(cut, zone_resolution_mm=0.5), solve(whole, zone_resolution_mm=0.5)


def test_two_spoke_relief_drops_the_spoke_formula(tmp_path):
    """Done-when: a pad on a 2-spoke relief shows the spokes' drop within 10 %:
    ``ρ/t · gap/width`` each, two in parallel. Long thin spokes: the
    spreading where each meets the pour is real (the raster below has it too)
    and has to be small beside them."""
    gap, width = 3.0, 0.2
    cut, whole = _relief_pair(tmp_path, gap, width)
    formula = R_SHEET_MOHM * gap / width / 2
    assert r_mohm(cut) - r_mohm(whole) == pytest.approx(formula, rel=0.10)


def test_relief_resistance_is_reported_per_terminal(tmp_path):
    cut, whole = _relief_pair(tmp_path, 0.5, 0.5)
    relief = cut["source"]["thermal_relief"]
    assert relief["spokes"] == 2 and relief["gap_mm"] == 0.5
    assert relief["spoke_widths_mm"] == {"F.Cu": pytest.approx([0.5, 0.5], abs=0.02)}
    assert relief["resistance_mohm"] == pytest.approx(R_SHEET_MOHM / 2, rel=0.05)
    assert r_mohm(cut) > r_mohm(whole) + relief["resistance_mohm"]
    assert "thermal_relief" not in whole["source"]
    assert "thermal_relief" not in cut["paths"][0]


def raster_mohm(poly, size, pad_a, pad_b, px=0.1):
    """An independent solve: the copper as ``px`` cells, each joined to its four
    neighbours by one sheet square, both 1 mm pads at one potential."""
    nx_, ny_ = round(size[0] / px), round(size[1] / px)
    x, y = np.meshgrid((np.arange(nx_) + 0.5) * px, (np.arange(ny_) + 0.5) * px, indexing="ij")
    cu = np.zeros_like(x, dtype=bool)
    for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1], strict=True):
        if y0 != y1:
            cu ^= ((y0 > y) != (y1 > y)) & (x < x0 + (y - y0) * (x1 - x0) / (y1 - y0))
    ids = np.full(cu.shape, -1)
    pads = [(abs(x - c[0]) < 0.5) & (abs(y - c[1]) < 0.5) for c in (pad_a, pad_b)]
    free = cu & ~pads[0] & ~pads[1]
    ids[pads[0]], ids[pads[1]] = 0, 1
    ids[free] = np.arange(free.sum()) + 2
    pairs = np.concatenate([np.stack([ids[:-1].ravel(), ids[1:].ravel()], 1),
                            np.stack([ids[:, :-1].ravel(), ids[:, 1:].ravel()], 1)])
    pairs = pairs[(pairs >= 0).all(axis=1) & (pairs[:, 0] != pairs[:, 1])]
    n = int(ids.max()) + 1
    adj = sp.coo_matrix((np.ones(len(pairs)), pairs.T), shape=(n, n))
    adj = (adj + adj.T).tocsr()
    # Islands the pads do not reach would leave the matrix singular.
    island = connected_components(adj)[1]
    keep = np.flatnonzero(island == island[0])
    adj = adj[keep][:, keep]
    lap = (sp.diags(np.asarray(adj.sum(axis=1)).ravel()) - adj).tocsc()[1:, 1:]
    rhs = np.zeros(len(keep) - 1)
    rhs[0] = 1.0
    return R_SHEET_MOHM * float(spsolve(lap, rhs)[0])


@pytest.mark.parametrize(("gap", "width"), [(0.5, 0.5), (2.0, 0.2)])
def test_a_relief_agrees_with_a_raster_of_the_same_copper(tmp_path, gap, width):
    """The spoke resistors and the pour round them against 0.1 mm cells that
    simply see the spokes as copper."""
    cut, _whole = _relief_pair(tmp_path, gap, width)
    fill = relief_fill((0, 0, 40, 20), 10, 10, 0.5, gap, width)
    assert r_mohm(cut) == pytest.approx(raster_mohm(fill, (40, 20), (10, 10), (35, 10)),
                                        rel=0.03)


def test_a_via_in_a_split_does_not_join_the_far_island(tmp_path):
    """Done-when: a via in a 0.6 mm split gap. Its ring touches the left island
    only; the sink is on the right one."""
    pads = [smd("A", 2, 5, 1, 1), smd("B", 18, 5, 1, 1)]
    halves = [rect(0, 0, 10, 10), rect(10.6, 0, 20, 10)]
    pcb = write_board(tmp_path / "via.kicad_pcb", pads, halves, vias=[(10.15, 5, 0.5, 0.3)])
    res = solve(pcb)
    assert res["paths"][0]["reachable"] is False
    assert "real open" in res["mesh"]["still_cut_off"]


def test_a_pad_in_a_split_is_not_joined_either(tmp_path):
    pads = [smd("A", 2, 5, 1, 1), smd("B", 10.3, 5, 0.3, 0.3)]
    pcb = write_board(tmp_path / "pad.kicad_pcb", pads,
                      [rect(0, 0, 10, 10), rect(10.6, 0, 20, 10)], zone=THERMAL)
    assert solve(pcb)["paths"][0]["reachable"] is False


def test_a_spoke_starved_pad_reads_open(tmp_path):
    """A relief hole with no spoke left is no connection, as KiCad's own
    connectivity has it."""
    hole = [(9, 9), (9, 11), (11, 11), (11, 9)]
    fill = [(0, 0), (9, 0), *hole, (9, 9), (9, 0), (40, 0), (40, 20), (0, 20)]
    pcb = write_board(tmp_path / "starved.kicad_pcb",
                      [smd("A", 35, 10, 1, 1, "(zone_connect 2)"), smd("B", 10, 10, 1, 1)],
                      [fill], zone=THERMAL)
    assert solve(pcb)["paths"][0]["reachable"] is False


def test_a_plated_hole_has_its_plating_resistance(tmp_path):
    """J (THT) feeds a B.Cu track from its F.Cu side: 1.6 mm of 25 µm plating
    round a 1 mm hole is ``ρ·L/A`` ≈ 0.34 mΩ."""
    tht = ('(pad "1" thru_hole circle (at 0 0) (size 1.7 1.7) (drill 1) '
           '(layers "*.Cu") (net 1 "GND"))')
    pcb = write_board(tmp_path / "tht.kicad_pcb",
                      [("A", 0, 0, tht), smd("B", 10, 0, 1, 1, layer="B.Cu")], [],
                      tracks=[((0, 0), (0, 4), 0.2)])
    text = pcb.read_text()
    pcb.write_text(text[:-1] + '(segment (start 0 0) (end 10 0) (width 0.5) '
                               '(layer "B.Cu") (net 1)))')
    area = math.pi * ((0.525e-3) ** 2 - (0.5e-3) ** 2)
    barrel = COPPER_RHO_OHM_M * 1.6e-3 / area * 1000.0
    assert barrel == pytest.approx(0.342, abs=0.001)
    assert r_mohm(solve(pcb)) == pytest.approx(R_SHEET_MOHM * 10 / 0.5 + barrel, rel=1e-4)


def test_zone_and_pad_connection_settings_are_read(tmp_path):
    oval = ('(pad "1" thru_hole oval (at 0 0) (size 2 1) (drill oval 1.2 0.6) '
            '(layers "*.Cu") (net 1 "GND") (thermal_bridge_width 0.7))')
    pads = [smd("A", 1, 1, 1, 1, "(zone_connect 2) (thermal_gap 0.3)", shape="oval"),
            ("B", 5, 5, oval)]
    pcb = _parse_pcb(write_board(tmp_path / "z.kicad_pcb", pads, [rect(0, 0, 9, 9)],
                                 zone="(connect_pads thru_hole_only (clearance 0.2))",
                                 relief=(0.25, 0.4)))
    (zone,) = pcb["zones"]
    assert (zone.connect_mode, zone.thermal_gap_mm, zone.thermal_bridge_width_mm) == (
        "thru_hole_only", 0.25, 0.4)
    a, b = pcb["pads"][("A", "1")], pcb["pads"][("B", "1")]
    assert (a.zone_connect, a.thermal_gap_mm, a.shape, a.drill_mm) == (2, 0.3, "oval", (0.0, 0.0))
    assert (b.zone_connect, b.thermal_bridge_width_mm, b.drill_mm) == (None, 0.7, (1.2, 0.6))


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
def test_the_spokes_kicad_draws_are_found(tmp_path):
    """KiCad's own filler: four 0.5 mm spokes on an SMD and on a through-hole
    pad, none on a pad set to a solid connection."""
    tht = ('(pad "1" thru_hole circle (at 0 0) (size 1.7 1.7) (drill 1) '
           '(layers "*.Cu" "*.Mask") (net 1 "GND"))')
    pcb = write_board(tmp_path / "k.kicad_pcb",
                      [smd("A", 10, 10, 0.9, 1), ("B", 30, 10, tht),
                       smd("C", 45, 10, 1, 1, "(zone_connect 2)")],
                      [rect(0, 0, 55, 20)], zone=THERMAL)
    text = pcb.read_text()
    pcb.write_text(text[:-1] + '(gr_rect (start -2 -2) (end 57 22) (stroke (width 0.05) '
                               '(type solid)) (fill no) (layer "Edge.Cuts")))')
    (tmp_path / "k.kicad_pro").write_text('{"meta": {"version": 3}}')
    subprocess.run(["kicad-cli", "pcb", "drc", "--refill-zones", "--save-board",
                    "-o", str(tmp_path / "k.rpt"), str(pcb)], check=True, capture_output=True)
    res = solve(pcb, sinks=("B", "C"))
    assert res["source"]["thermal_relief"]["spoke_widths_mm"]["F.Cu"] == pytest.approx(
        [0.5] * 4, abs=0.03)
    assert res["paths"][0]["thermal_relief"]["spoke_widths_mm"]["F.Cu"] == pytest.approx(
        [0.5] * 4, abs=0.03)
    assert "thermal_relief" not in res["paths"][1]


# --- #347: a track over its own pour ----------------------------------------


def test_a_track_lying_on_its_pour_adds_no_copper(tmp_path):
    """The fill runs under a same-net track, so a track inside it changes
    nothing: still two pads on one sheet."""
    pads = [smd("A", 3, 5, 1, 1), smd("B", 37, 5, 1, 1)]
    bare = write_board(tmp_path / "bare.kicad_pcb", pads, [rect(0, 0, 40, 10)])
    laid = write_board(tmp_path / "laid.kicad_pcb", pads, [rect(0, 0, 40, 10)],
                       tracks=[((3, 5), (37, 5), 2.0)])
    assert r_mohm(solve(laid)) == pytest.approx(r_mohm(solve(bare)), rel=0.01)


def test_a_track_crossing_a_pour_feeds_it_where_it_crosses(tmp_path):
    """The track runs right through the pour with both ends outside it. The
    copper it crosses is the same conductor, so a pad on the pour is reached,
    and the crossing is the sheet: B sees 5 mm of track, then the pour."""
    pads = [smd("A", -5, 5, 0.4, 0.4), smd("B", 45, 5, 0.4, 0.4), smd("C", 20, 8, 1, 1)]
    pcb = write_board(tmp_path / "x.kicad_pcb", pads, [rect(0, 0, 40, 10)],
                      tracks=[((-5, 5), (45, 5), 0.5)])
    res = solve(pcb, sinks=("B", "C"), zone_resolution_mm=0.5)
    lead = R_SHEET_MOHM * (5 - 0.2) / 0.5      # off the pour, less the pad
    sheet = r_mohm(res) - 2 * lead
    # 40 × 10 mm of sheet entered and left through 0.5 mm strips on its edge,
    # each half a disc of 0.125 mm: L/W + 2 · (1/π) · ln(W / (2π · r)).
    exact = R_SHEET_MOHM * (4 + 2 / math.pi * math.log(10 / (2 * math.pi * 0.125)))
    assert sheet == pytest.approx(exact, rel=0.05)
    assert lead < r_mohm(res, 1) < r_mohm(res)


def test_track_and_pour_read_the_same_drop_along_the_overlap(tmp_path):
    """Done-when: equal drops along the overlap, on the field the heatmap
    draws — each end of every stretch of track on the pour against the grid
    node nearest it."""
    from silkroute.analysis.analysis.pdn_plot import dc_drop_field

    pads = [smd("A", -5, 5, 0.4, 0.4), smd("B", 45, 5, 0.4, 0.4)]
    pcb = write_board(tmp_path / "x.kicad_pcb", pads, [rect(0, 0, 40, 10)],
                      tracks=[((-5, 5), (45, 5), 0.5)])
    res = solve(pcb, zone_resolution_mm=0.5)
    field = dc_drop_field(pcb, res, copper_thickness_m=T_CU, zone_resolution_mm=0.5)
    volts = field["voltages"]
    total = res["paths"][0]["voltage_drop_mv"]
    seen = 0
    for _tr, pieces in field["tracks"]:
        for pc in pieces:
            if pc.mesh is None or not 2 < pc.p[0] < 38:
                continue
            grid = pc.mesh.volts(volts)
            on_track = pc.mesh.volt_at(grid, *pc.p) * 1000.0
            node = min(pc.mesh.keys, key=lambda k: math.dist(_node_xy(k), pc.p))
            assert on_track == pytest.approx(volts[node] * 1000.0, abs=0.01 * total)
            seen += 1
    assert seen > 20


def test_current_in_a_track_on_the_pour_is_its_share_of_the_sheet(tmp_path):
    """4 A down a 40 × 10 mm sheet is 0.4 A/mm; a 0.5 mm track on it carries
    0.2 A of that, and its stub off the pour carries all 4."""
    bar = "(zone_connect 2)"
    pads = [smd("A", 0.5, 5, 1, 10, bar), smd("B", 39.5, 5, 1, 10, bar)]
    pcb = write_board(tmp_path / "i.kicad_pcb", pads, [rect(0, 0, 40, 10)],
                      tracks=[((10, 5), (30, 5), 0.5)])
    res = segment_currents(pcb, {
        "net": "GND", "source": {"ref": "A", "pad": "1"},
        "sinks": [{"ref": "B", "pad": "1", "current_a": 4.0}]}, copper_thickness_m=T_CU)
    assert res["ok"], res
    (seg,) = res["segments"]
    assert seg["current_a"] == pytest.approx(0.2, rel=0.02)


# --- #272: one graph for every tool ------------------------------------------


GND_LOAD = {
    "net": "GND", "source": {"ref": "J1", "pad": "B12"},
    "sinks": [{"ref": "U1", "pad": "35", "current_a": 1.0},
              {"ref": "C26", "pad": "2", "current_a": 0.5},
              {"ref": "U8", "pad": "3", "current_a": 0.5},
              {"ref": "J5", "pad": "MP", "current_a": 0.2}],
    "rail_voltage_v": 3.3, "max_drop_pct": 5.0,
}


@pytest.mark.skipif(not SOLAR_PCB.is_file(), reason="solar_charger PCB missing")
def test_solar_gnd_is_one_graph_for_every_tool():
    """Done-when: on solar_charger GND, ``segment_currents`` and the ampacity
    check reach every terminal ``analyze_pdn`` reaches, at the same step, and
    the result carries a convergence figure."""
    pdn = analyze_pdn(SOLAR_PCB, dict(GND_LOAD))
    assert all(p["reachable"] for p in pdn["paths"]), pdn["paths"]
    note = pdn["mesh"]["convergence"]
    assert note["checked"] and note["max_change_pct"] is not None, note
    spec = {k: GND_LOAD[k] for k in ("source", "sinks")}
    seg = segment_currents(SOLAR_PCB, dict(GND_LOAD))
    amp = check_ampacity(SOLAR_PCB, loads={"GND": spec}, include_vias=False)
    via = check_via_ampacity(SOLAR_PCB, loads={"GND": spec})
    for name, res, mesh in (("segments", seg, seg["mesh"]),
                            ("traces", amp, amp["nets"][0]["mesh"]),
                            ("vias", via, via["nets"][0]["mesh"])):
        assert not any("excluded" in w and "sink" in w for w in res["warnings"]), (name, res)
        for key in ("step_mm", "refined_from_mm", "mesh_nodes", "still_cut_off"):
            assert mesh[key] == pdn["mesh"][key], (name, key)


def test_a_cut_off_sink_is_said_not_dropped(tmp_path):
    """A sink on the far side of a split draws nothing through these tracks;
    the tool used to leave its current out without a word."""
    pads = [smd("A", 2, 5, 1, 1), smd("B", 18, 5, 1, 1), smd("C", 8, 5, 1, 1)]
    pcb = write_board(tmp_path / "c.kicad_pcb", pads, [rect(0, 0, 10, 10), rect(10.6, 0, 20, 10)])
    res = segment_currents(pcb, {
        "net": "GND", "source": {"ref": "A", "pad": "1"},
        "sinks": [{"ref": "B", "pad": "1", "current_a": 1.0},
                  {"ref": "C", "pad": "1", "current_a": 1.0}]})
    assert any("B.1 has no connected path" in w for w in res["warnings"]), res["warnings"]
    assert not any("C.1" in w for w in res["warnings"])

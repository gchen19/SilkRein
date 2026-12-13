"""SR-3315 — the copper a fab makes from an emitted distributed element is the
flat-ended copper the synthesis sized.

KiCad plots a track as a stroke with a round aperture: a half disc of radius
w/2 beyond each endpoint. ``emit_microstrip_board`` used to write every strip
as a plain ``segment`` from the strip's start to its end, so every open end,
every port end and the wide side of every width step carried copper the
synthesis and the openEMS rig (which draws a track as a flat rectangle) did
not have: 27 mm² on the SR-3157 bandpass, reaching 1.4 mm past the design.

Held here:

* the plan — which ends are squared and which are left alone;
* what the readers see — the tracks and copper polygons parsed from the board
  cover the design's rectangles exactly (this is what the openEMS exporter
  draws);
* **KiCad's own output** — the ``F.Cu`` gerber plotted by ``kicad-cli`` has
  copper everywhere inside the design's rectangles and nowhere outside them,
  to 10 um, and the same check FAILS on the plain-segment board;
* KiCad's DRC sees every squared end connected;
* the openEMS exporter draws an end rectangle ON the edges of the track it
  squares, so the rig's copper does not depend on the last bit of a float.
"""
from __future__ import annotations

import itertools
import json
import math
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from kicad_mcp.analysis.pdn import _parse_pcb
from kicad_mcp.authoring import distributed_elements as de
from kicad_mcp.authoring.distributed_elements import (
    emit_microstrip_board,
    synthesize_distributed_element,
)
from tests.conftest import requires_openems_bindings

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")

#: How closely the plotted copper has to follow the design, mm.
TOL_MM = 0.010

SU_2L = {"height_mm": 1.53, "eps_r": 4.5, "copper_mm": 0.035}
SU_THIN = {"height_mm": 0.2, "eps_r": 4.4, "copper_mm": 0.035}
REQUESTS = {
    # the SR-3157 fixture: 14 squared ends, 6 junction ends left alone
    "bandpass": {"kind": "edge_coupled_bandpass", "frequency_hz": 2.4e9,
                 "order": 3, "fractional_bw": 0.10, "family": "chebyshev",
                 "ripple_db": 0.5, "z0_ohm": 50.0, "stackup": SU_2L},
    # the SR-95 fixture: a stub as wide as its line
    "stub_notch": {"kind": "open_stub_notch", "frequency_hz": 2.5e9,
                   "z0_ohm": 50.0, "stackup": SU_THIN},
    # a stub WIDER than its line: its cap would cross the line
    "wide_stub_notch": {"kind": "open_stub_notch", "frequency_hz": 2.5e9,
                        "z0_ohm": 50.0, "stub_z0_ohm": 30.0, "stackup": SU_2L},
    # width steps, narrowing along the line
    "transformer": {"kind": "quarter_wave_transformer", "frequency_hz": 2.4e9,
                    "source_ohm": 50.0, "load_ohm": 100.0, "n_sections": 3,
                    "stackup": SU_2L},
    # width steps both ways (100 -> 50 -> 25 ohm)
    "transformer_down": {"kind": "quarter_wave_transformer",
                         "frequency_hz": 2.4e9, "source_ohm": 100.0,
                         "load_ohm": 25.0, "stackup": SU_2L},
    # a tee whose stub leaves the joint of two strips
    "single_stub": {"kind": "single_stub_match", "frequency_hz": 2.4e9,
                    "z0_ohm": 50.0, "load": {"r": 25.0, "x": -30.0},
                    "stub": "open", "stackup": SU_2L},
    # a strip wider than it is long (the 20 ohm feed at 5.8 GHz): no segment
    "short_wide_feed": {"kind": "quarter_wave_transformer",
                        "frequency_hz": 5.8e9, "source_ohm": 50.0,
                        "load_ohm": 20.0, "n_sections": 3,
                        "stackup": {"height_mm": 1.0, "eps_r": 3.48,
                                    "copper_mm": 0.035}},
}
#: Copper polygons per request: one per squared end (2 ports + open ends +
#: wide sides of steps), or one for a whole strip that keeps no segment.
POLYGONS = {"bandpass": 14, "stub_notch": 3, "wide_stub_notch": 4,
            "transformer": 6, "transformer_down": 4, "single_stub": 3,
            "short_wide_feed": 5}
#: Strips written as a polygon alone.
NO_SEGMENT = {"short_wide_feed": 1}


def _emit(name: str, tmp_path: Path) -> tuple[dict, dict, Path]:
    result = synthesize_distributed_element(REQUESTS[name])
    assert result["ok"], result
    out = tmp_path / f"{name}.kicad_pcb"
    return result, emit_microstrip_board(result, out), out


def _design_rects(result: dict, info: dict) -> list[tuple]:
    """The flat-ended rectangles the synthesis sized, in board coordinates:
    the plan's, moved by the emitter's ``plan_offset_mm`` (SR-3330 — the edge
    clearance in x; the centreline's place plus it in y)."""
    geo = result["geometry"]
    x0, y0 = info["plan_offset_mm"]
    assert x0 == de.EDGE_CLEARANCE_MM
    assert y0 == pytest.approx(
        geo["centre_y_frac"] * geo["board_w_mm"] + de.EDGE_CLEARANCE_MM, abs=1e-4)
    rects = []
    for t in geo["traces"]:
        (xa, ya), (xb, yb) = t["start"], t["end"]
        h = t["width"] / 2.0
        assert (xa == xb) != (ya == yb), "axis-aligned strips only"
        if ya == yb:
            rects.append((min(xa, xb) + x0, ya + y0 - h,
                          max(xa, xb) + x0, ya + y0 + h))
        else:
            rects.append((xa + x0 - h, min(ya, yb) + y0,
                          xa + x0 + h, max(ya, yb) + y0))
    return rects


def _in_rects(rects, x, y, grow: float = 0.0):
    """Mask of the points inside any rectangle grown by ``grow`` (shrunk when
    negative)."""
    m = np.zeros(np.shape(x), dtype=bool)
    for x0, y0, x1, y1 in rects:
        m |= ((x >= x0 - grow) & (x <= x1 + grow)
              & (y >= y0 - grow) & (y <= y1 + grow))
    return m


def _sample_points(rects, board_l: float, board_w: float):
    """A 0.1 mm grid over the board, plus a 5 um grid in a window around
    every strip corner (where a cap or a missing corner would be)."""
    xs, ys = np.meshgrid(np.arange(0.05, board_l, 0.1),
                         np.arange(0.05, board_w, 0.1))
    px, py = [xs.ravel()], [ys.ravel()]
    for x0, y0, x1, y1 in rects:
        reach = min(0.5 * min(x1 - x0, y1 - y0) + 0.05, 1.6)
        fine = np.arange(-reach, reach + 1e-9, 0.005) + 0.00123
        for cx in (x0, x1):
            for cy in (y0, y1):
                gx, gy = np.meshgrid(cx + fine, cy + fine)
                px.append(gx.ravel())
                py.append(gy.ravel())
    return np.concatenate(px), np.concatenate(py)


# --- the plan ------------------------------------------------------------------

@pytest.mark.parametrize("name", sorted(REQUESTS))
def test_squared_ends_and_untouched_junctions(name, tmp_path: Path):
    result, info, _out = _emit(name, tmp_path)
    traces = result["geometry"]["traces"]
    plan = de._flat_end_plan(traces)
    assert info["n_traces"] == len(traces)
    assert info["n_segments"] == len(traces) - NO_SEGMENT.get(name, 0)
    assert info["n_flat_end_polygons"] == POLYGONS[name]
    assert sum(len(p["patches"]) for p in plan) == POLYGONS[name]
    for t, p in zip(traces, plan, strict=True):
        length = math.dist(t["start"], t["end"])
        if p["start"] is None:             # the whole strip, as one rectangle
            assert length <= t["width"]
            ((x0, y0, x1, y1),) = p["patches"]
            assert sorted([x1 - x0, y1 - y0]) == pytest.approx(
                sorted([length, t["width"]]), abs=1e-9)
            continue
        drawn = math.dist(p["start"], p["end"])
        # each squared end pulls the segment back by half its width
        assert drawn == pytest.approx(
            length - len(p["patches"]) * t["width"] / 2.0, abs=1e-9)
        for x0, y0, x1, y1 in p["patches"]:
            assert sorted([x1 - x0, y1 - y0]) == pytest.approx(
                [t["width"] / 2.0, t["width"]], abs=1e-9)


def test_which_ends_of_the_bandpass_are_squared(tmp_path: Path):
    """The two feeds at both ends (a port end, and the wide side of the step
    into the first section); each resonator's two open ends; and the wide side
    of the width step in the middle of resonators 1 and 3. The narrow side of
    a step and the equal-width joint in resonator 2 keep their caps: they lie
    inside the next strip."""
    result, _info, _out = _emit("bandpass", tmp_path)
    plan = de._flat_end_plan(result["geometry"]["traces"])
    squared = {}
    for t, p in zip(result["geometry"]["traces"], plan, strict=True):
        ends = []
        if tuple(p["start"]) != tuple(t["start"]):
            ends.append("start")
        if tuple(p["end"]) != tuple(t["end"]):
            ends.append("end")
        squared[t["role"]] = ends
    assert squared == {
        "feed_in": ["start", "end"],
        "strip_1_upper": ["end"],          # start: inside the wider feed
        "strip_1_lower": ["start"],        # end: inside the wider strip_2_upper
        "strip_2_upper": ["start", "end"],
        "strip_2_lower": ["start"],        # end: joins strip_3_upper, same width
        "strip_3_upper": ["end"],
        "strip_3_lower": ["start", "end"],
        "strip_4_upper": ["end"],
        "strip_4_lower": ["start"],
        "feed_out": ["start", "end"],
    }


def test_a_stub_leaving_a_joint_keeps_its_junction(tmp_path: Path):
    """The single-stub tee sits on the joint of the feed and the d-line: the
    stub's cap is inside the two of them together, not inside either."""
    result, _info, _out = _emit("single_stub", tmp_path)
    traces = result["geometry"]["traces"]
    by_role = dict(zip((t["role"] for t in traces), de._flat_end_plan(traces),
                       strict=True))
    stub = next(t for t in traces if t["role"] == "stub")
    assert tuple(by_role["stub"]["start"]) == tuple(stub["start"])
    assert tuple(by_role["stub"]["end"]) != tuple(stub["end"])
    assert len(by_role["feed"]["patches"]) == 1        # its port end only
    assert len(by_role["d_line"]["patches"]) == 1      # its load end only


def test_a_strip_too_short_for_a_segment_is_one_polygon(tmp_path: Path):
    """A strip no longer than the pull-back keeps no segment: it is written as
    its own rectangle."""
    traces = [{"start": [5.0, 0.0], "end": [5.8, 0.0], "width": 2.0,
               "net": "SIG", "role": "stub"}]
    (plan,) = de._flat_end_plan(traces)
    assert plan["start"] is None and plan["end"] is None
    assert plan["patches"] == [(5.0, -1.0, 5.8, 1.0)]
    result = {"geometry": {"board_l_mm": 12.0, "board_w_mm": 10.0,
                           "centre_y_frac": 0.5, "traces": traces,
                           "ports": []},
              "stackup": {**SU_2L, "loss_tangent": None, "material": None}}
    info = emit_microstrip_board(result, tmp_path / "short.kicad_pcb")
    assert info["n_segments"] == 0 and info["n_flat_end_polygons"] == 1
    text = (tmp_path / "short.kicad_pcb").read_text()
    assert "(segment" not in text
    # plan x 5.0..5.8, y -1..1 about the centreline at 5.0; +0.5 mm each way
    assert "(gr_poly (pts (xy 5.5 4.5) (xy 6.3 4.5) (xy 6.3 6.5) (xy 5.5 6.5))" in text


# --- what the readers of the board see -----------------------------------------

@pytest.mark.parametrize("name", sorted(REQUESTS))
def test_parsed_copper_covers_the_design_rectangles_exactly(name, tmp_path: Path):
    """The board's tracks as flat rectangles (how the openEMS exporter draws a
    track) plus its copper polygons are the design's rectangles: same union.
    Every strip is still a track of its plan net at its designed width (one
    net, SIG, but for the bandpass: a net per piece since SR-3330)."""
    result, info, out = _emit(name, tmp_path)
    pcb = _parse_pcb(out)
    design = _design_rects(result, info)
    assert len(pcb["tracks"]) == info["n_segments"]
    plan = de._flat_end_plan(result["geometry"]["traces"])
    assert [pcb["net_names"][t.net_id] for t in pcb["tracks"]] == [
        t["net"] for t, p in zip(result["geometry"]["traces"], plan, strict=True)
        if p["start"] is not None]
    if "bandpass" not in name:
        assert {t["net"] for t in result["geometry"]["traces"]} == {"SIG"}
    assert sorted(t.width_mm for t in pcb["tracks"]) == pytest.approx(sorted(
        t["width"] for t, p in zip(result["geometry"]["traces"], plan, strict=True)
        if p["start"] is not None))

    drawn = []
    for t in pcb["tracks"]:
        h = t.width_mm / 2.0
        (xa, ya), (xb, yb) = t.start, t.end
        assert (xa == xb) != (ya == yb)
        drawn.append((min(xa, xb) - (h if xa == xb else 0.0),
                      min(ya, yb) - (h if ya == yb else 0.0),
                      max(xa, xb) + (h if xa == xb else 0.0),
                      max(ya, yb) + (h if ya == yb else 0.0)))
    polys = [g for g in pcb["graphic_polys"] if "F.Cu" in g.layers]
    assert len(polys) == info["n_flat_end_polygons"]
    for g in polys:
        gx, gy = [p[0] for p in g.outline], [p[1] for p in g.outline]
        assert len(g.outline) == 4 and g.width_mm == 0
        drawn.append((min(gx), min(gy), max(gx), max(gy)))

    for x0, y0, x1, y1 in drawn:                   # on the board, off its edge
        assert x0 >= 1.0 and x1 <= info["board_l_mm"] - 1.0
        assert y0 >= 1.0 and y1 <= info["board_w_mm"] - 1.0
    x, y = _sample_points(design, info["board_l_mm"], info["board_w_mm"])
    eps = 1e-6
    # nothing drawn outside the design, nothing of the design left undrawn
    assert not (_in_rects(drawn, x, y, -eps) & ~_in_rects(design, x, y, eps)).any()
    assert not (_in_rects(design, x, y, -eps) & ~_in_rects(drawn, x, y, eps)).any()


# --- KiCad's own output --------------------------------------------------------

def _gerber_copper(pcb: Path, workdir: Path, x, y):
    """Mask of the points KiCad's ``F.Cu`` gerber covers with copper (board
    coordinates; gerber y is board -y)."""
    import gerbonara
    from gerbonara import graphic_primitives as gp
    from gerbonara.utils import MM

    workdir.mkdir()
    res = subprocess.run(["kicad-cli", "pcb", "export", "gerbers", "--layers",
                          "F.Cu", "-o", str(workdir), str(pcb)],
                         capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr
    (gerber,) = list(workdir.glob("*F_Cu*"))
    gy = -y
    mask = np.zeros(x.shape, dtype=bool)
    kinds = {"stroke": 0, "region": 0}
    for obj in gerbonara.rs274x.GerberFile.open(gerber).objects:
        for prim in obj.to_primitives(unit=MM):
            assert prim.polarity_dark
            if isinstance(prim, gp.Line):          # a stroke: round both ends
                dx, dy = prim.x2 - prim.x1, prim.y2 - prim.y1
                t = np.clip(((x - prim.x1) * dx + (gy - prim.y1) * dy)
                            / (dx * dx + dy * dy), 0.0, 1.0)
                mask |= np.hypot(x - (prim.x1 + t * dx),
                                 gy - (prim.y1 + t * dy)) <= prim.width / 2.0
                kinds["stroke"] += 1
            else:                                  # a filled region
                assert isinstance(prim, gp.ArcPoly), type(prim)
                assert not any(prim.arc_centers or [])
                inside = np.zeros(x.shape, dtype=bool)
                pts = list(prim.outline)
                for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1], strict=True):
                    if y1 != y2:
                        inside ^= (((y1 > gy) != (y2 > gy))
                                   & (x < x1 + (gy - y1) * (x2 - x1) / (y2 - y1)))
                mask |= inside
                kinds["region"] += 1
    return mask, kinds


def _gerber_vs_design(result: dict, info: dict, pcb: Path, workdir: Path) -> dict:
    """Where KiCad's copper and the design disagree by more than ``TOL_MM``."""
    design = _design_rects(result, info)
    x, y = _sample_points(design, info["board_l_mm"], info["board_w_mm"])
    copper, kinds = _gerber_copper(pcb, workdir, x, y)
    extra = copper & ~_in_rects(design, x, y, TOL_MM)
    missing = _in_rects(design, x, y, -TOL_MM) & ~copper
    reach = 0.0
    if extra.any():
        far = np.full(int(extra.sum()), np.inf)
        ex, ey = x[extra], y[extra]
        for x0, y0, x1, y1 in design:
            far = np.minimum(far, np.hypot(
                np.maximum(np.maximum(x0 - ex, ex - x1), 0.0),
                np.maximum(np.maximum(y0 - ey, ey - y1), 0.0)))
        reach = float(far.max())
    return {"extra": int(extra.sum()), "missing": int(missing.sum()),
            "extra_reach_mm": reach, "copper": int(copper.sum()), **kinds}


@needs_cli
@pytest.mark.parametrize("name", sorted(REQUESTS))
def test_kicad_gerber_copper_is_the_design_copper(name, tmp_path: Path):
    """Plot ``F.Cu`` with kicad-cli and read the gerber's own primitives: there
    is copper at every sampled point more than 10 um inside a design rectangle
    and none more than 10 um outside one — so each open end stops where the
    synthesis says, flat across its width, and each width step is square."""
    pytest.importorskip("gerbonara")
    result, info, out = _emit(name, tmp_path)
    got = _gerber_vs_design(result, info, out, tmp_path / "gerbers")
    assert got["copper"] > 1000                    # KiCad really plotted copper
    assert got["stroke"] == info["n_segments"]
    assert got["region"] == info["n_flat_end_polygons"]
    assert got["extra"] == 0 and got["missing"] == 0, got


@needs_cli
def test_the_gerber_check_sees_a_round_cap(tmp_path: Path, monkeypatch):
    """The same reading of the board as it was emitted before SR-3315 — every
    strip a plain segment from its start to its end: KiCad's copper runs half
    a strip width (1.417 mm on the feeds) past the design, and nothing of the
    design is missing."""
    pytest.importorskip("gerbonara")
    monkeypatch.setattr(de, "_flat_end_plan", lambda traces: [
        {"start": tuple(t["start"]), "end": tuple(t["end"]), "patches": []}
        for t in traces])
    result, info, out = _emit("bandpass", tmp_path)
    assert info["n_flat_end_polygons"] == 0
    got = _gerber_vs_design(result, info, out, tmp_path / "gerbers")
    feed_w = result["geometry"]["traces"][0]["width"]
    assert got["missing"] == 0
    assert got["extra"] > 1000
    assert got["extra_reach_mm"] == pytest.approx(feed_w / 2.0, abs=0.02)


#: What KiCad's DRC says of these boards that is not about the strips' ends:
#: the pour has no pad or via on its net. (``tests/test_distributed_drc_3330.py``
#: runs DRC under a fab project and holds the boards to zero errors; this run
#: has no project, so KiCad's built-in 0.2 mm clearance is in force — and it
#: finds the SR-3157 bandpass's pieces 0.145 and 0.194 mm apart at four corners,
#: SR-3343.)
_NOT_THE_ENDS = {"isolated_copper"}
_CORNERS_3343 = {"bandpass": {"clearance"}}


@needs_cli
@pytest.mark.parametrize("name", sorted(REQUESTS))
def test_kicad_drc_sees_the_squared_ends_connected(name, tmp_path: Path):
    """The pulled-back segments and their polygons are one net to KiCad: no
    unconnected item between a strip and its end, no dangling track end —
    on any board, now that each piece of the bandpass is its own net (SR-3330:
    on one net KiCad counted the four gaps between its five pieces)."""
    _result, _info, out = _emit(name, tmp_path)
    report = tmp_path / "drc.json"
    res = subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json",
                          "--severity-all", "-o", str(report), str(out)],
                         capture_output=True, text=True, check=False)
    assert report.exists(), res.stderr
    drc = json.loads(report.read_text())
    assert drc["unconnected_items"] == []
    assert {v["type"] for v in drc["violations"]} <= (
        _NOT_THE_ENDS | _CORNERS_3343.get(name, set()))


# --- the openEMS rig draws that copper ------------------------------------------

def test_snap_to_edges_takes_the_edge_already_drawn():
    from silkroute.em.openems.export_geometry import _snap_to_edges

    # a track's corner, one ulp off the decimal the file gives the same edge
    track_corner = math.nextafter(13.9555, math.inf)
    drawn = {track_corner, 11.2175, 20.0}
    assert _snap_to_edges([13.9555, 11.2175, 5.0], drawn) == [
        track_corner, 11.2175, 5.0]
    # a real 1 nm step is another edge, and nothing drawn yet changes nothing
    assert _snap_to_edges([13.955501], drawn) == [13.955501]
    assert _snap_to_edges([13.9555], set()) == [13.9555]


def _near_duplicates(values) -> list[tuple]:
    ordered = sorted(values)
    return [(a, b) for a, b in itertools.pairwise(ordered) if 0.0 < b - a < 1e-7]


@requires_openems_bindings
@pytest.mark.parametrize("name", ["bandpass", "stub_notch"])
def test_the_rig_has_one_edge_where_a_track_meets_its_end_rectangle(
        name, tmp_path: Path, monkeypatch):
    """A track's corner is ``y0 + w / 2`` in floating point and the rectangle
    squaring its end says the same edge as a decimal; the two can differ in
    the last bit, and the engine then drops a row of PEC edges from whichever
    lost the tie (SR-3335: 1.5 % on this bandpass's solved centre). The exporter
    draws a board-level copper polygon ON an edge already drawn, so the model
    has ONE coordinate for each such edge — and without that it has two."""
    from silkroute.em.openems import export_stages

    from kicad_mcp.openems.export import export_to_csxcad

    _result, info, out = _emit(name, tmp_path)
    model = export_to_csxcad(out)
    assert model.summary["traces"] == info["n_segments"]
    assert model.summary["graphic_polys"] == info["n_flat_end_polygons"]
    assert _near_duplicates(model.metal_edges_x) == []
    assert _near_duplicates(model.metal_edges_y) == []

    monkeypatch.setattr(export_stages, "_snap_to_edges",
                        lambda values, edges: list(values))
    raw = export_to_csxcad(out)
    assert _near_duplicates(raw.metal_edges_x + raw.metal_edges_y)

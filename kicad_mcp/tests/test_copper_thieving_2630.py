"""Copper thieving (SR-2630): hatched zones in the sparse cells the balance report names.

The pure tests pin the pieces whose answer is known in closed form (the hatch
density, the region tracer, the layer choice, the DRC classification). The kicad-cli
tests run the mutation end to end on a synthetic sparse board with an antenna-style
keep-out and an RF net, and check the result against geometry computed here, not
read back from the tool: the fill stays out of the keep-out and the RF keep-away,
the input is not written, and the balance moves the stated way.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import shutil
from pathlib import Path

import numpy as np
import pytest

from kicad_mcp import sexpr
from kicad_mcp.copper_geometry import Shape, _pts
from kicad_mcp.copper_raster import Raster
from kicad_mcp.copper_thieving import (
    THIEVING_ZONE_NAME,
    _choose_layers,
    add_copper_thieving,
    drc_delta,
    hatch_gap_mm,
)
from kicad_mcp.copper_thieving_board import BoardFeatures, sensitive_net_map
from kicad_mcp.copper_thieving_region import (
    components,
    draw_grown,
    open_tiles,
    region_polygons,
    remove_pinches,
    trace_loops,
)

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
SOLAR = Path(__file__).resolve().parents[2] / "solar_charger"


# --- closed-form pieces --------------------------------------------------------------
@pytest.mark.parametrize("fill", [10.0, 25.0, 50.0, 75.0])
def test_hatch_gap_gives_the_asked_copper_fraction(fill):
    t = 0.5
    g = hatch_gap_mm(fill, t)
    assert 100.0 * (1.0 - (g / (t + g)) ** 2) == pytest.approx(fill, abs=0.05)


def test_grown_shapes_are_the_minkowski_sum():
    r = Raster(0, 0, 20, 20, 0.01)
    m = r.new()
    draw_grown(r, m, [Shape("circle", (10, 10, 2.0))], 1.0)
    assert int(m.sum()) * r.pixel_area == pytest.approx(math.pi * 9, rel=2e-3)
    m = r.new()
    draw_grown(r, m, [Shape("poly", ([(5, 5), (15, 5), (15, 15), (5, 15)],))], 1.0)
    # square grown by a disk: area + perimeter·d + π·d²
    assert int(m.sum()) * r.pixel_area == pytest.approx(100 + 40 + math.pi, rel=2e-3)


def test_tracer_gives_one_outline_and_its_hole():
    t = np.ones((10, 12), dtype=bool)
    t[4:6, 5:8] = False
    (comp,) = components(t)
    loops = trace_loops(comp)
    assert len(loops) == 2
    assert sorted(loops[0]) == [(0, 0), (0, 10), (12, 0), (12, 10)]
    assert sorted(loops[1]) == [(5, 4), (5, 6), (8, 4), (8, 6)]


def test_a_diagonal_pinch_is_cleared_so_components_never_touch():
    t = np.zeros((6, 6), dtype=bool)
    t[0:3, 0:3] = True
    t[3:6, 3:6] = True
    t2 = remove_pinches(t)
    a, b = t2[:-1, :-1], t2[1:, 1:]
    c, d = t2[:-1, 1:], t2[1:, :-1]
    assert not (a & b & ~c & ~d).any() and not (c & d & ~a & ~b).any()
    for comp in components(t2):
        for loop in trace_loops(comp):
            assert len(set(loop)) == len(loop)            # a simple loop


def test_opening_drops_a_one_tile_sliver():
    t = np.zeros((10, 20), dtype=bool)
    t[2:8, 2:8] = True
    t[4, 8:18] = True                                      # a 1-tile-wide arm
    o = open_tiles(t)
    assert o[2:8, 2:8].all() and not o[4, 9:18].any()


def test_region_polygons_are_in_board_mm_and_drop_small_islands():
    r = Raster(100, 50, 10, 10, 0.05)
    m = r.new()
    m[0:100, 0:100] = True
    m[0:20, 0:20] = False
    big = region_polygons(m, r, 10, min_area_mm2=4.0)
    assert len(big) == 1
    xs = [p[0] for p in big[0]["outline"]]
    assert min(xs) == 100.0 and max(xs) == 105.0
    assert big[0]["area_mm2"] == pytest.approx(25 - 1, abs=1e-6)
    assert region_polygons(m, r, 10, min_area_mm2=30.0) == []


# --- which layers ----------------------------------------------------------------------
def _report(pcts: dict, flagged: dict) -> dict:
    names = list(pcts)
    pairs = []
    for k in range(len(names) // 2):
        a, b = names[k], names[-1 - k]
        d = pcts[a] - pcts[b]
        pairs.append({"layers": [a, b], "flagged": flagged.get(a, False),
                      "heavier": a if d > 0 else b if d < 0 else None})
    return {"copper_layers": names, "symmetric_pairs": pairs}


def test_layer_choice_follows_the_flagged_pairs():
    feats = BoardFeatures(copper_layers=["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"],
                          layer_types={"In1.Cu": "signal", "In2.Cu": "signal"})
    rep = _report({"F.Cu": 60, "In1.Cu": 20, "In2.Cu": 70, "B.Cu": 30},
                  {"F.Cu": True, "In1.Cu": True})
    chosen, skipped = _choose_layers(rep, feats, {}, None)
    assert chosen == ["In1.Cu", "B.Cu"]                    # the lighter of each pair
    why = {s["layer"]: s["reason"] for s in skipped}
    assert "heavier" in why["F.Cu"] and "heavier" in why["In2.Cu"]
    # an inner plane is never thieved, flagged or not
    feats.layer_types["In1.Cu"] = "power"
    chosen, skipped = _choose_layers(rep, feats, {}, None)
    assert chosen == ["B.Cu"] and "plane" in {s["layer"]: s["reason"] for s in skipped}["In1.Cu"]
    # unflagged pairs: outer layers only
    rep = _report({"F.Cu": 60, "In1.Cu": 20, "In2.Cu": 70, "B.Cu": 30}, {})
    assert _choose_layers(rep, feats, {}, None)[0] == ["F.Cu", "B.Cu"]


def test_drc_delta_separates_our_floating_isolated_copper():
    ours = {"z1"}
    iso = {"type": "isolated_copper", "items": [{"description": "Zone", "uuid": "z1",
                                                 "pos": {"x": 1, "y": 2}}]}
    other = {"type": "clearance", "items": [{"description": "Track", "uuid": "t",
                                             "pos": {"x": 3, "y": 4}}]}
    d = drc_delta({"violations": []}, {"violations": [iso]}, ours)
    assert d["clean"] and len(d["violations"]["expected_new"]) == 1
    assert not drc_delta({"violations": []}, {"violations": [iso]}, ours,
                         floating=False)["clean"]
    assert not drc_delta({"violations": []}, {"violations": [other]}, ours)["clean"]
    assert drc_delta({"violations": [other]}, {"violations": [other]}, ours)["clean"]
    un = {"type": "unconnected_items", "items": []}
    assert drc_delta({"unconnected_items": [un, un]}, {"unconnected_items": [un]}, ours)["clean"]
    assert not drc_delta({"unconnected_items": []}, {"unconnected_items": [un]}, ours)["clean"]


def test_sensitive_nets_come_from_classes_names_and_the_caller(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    (tmp_path / "b.kicad_pro").write_text(json.dumps({"net_settings": {
        "classes": [{"name": "Default"}, {"name": "Z50_FEED"}, {"name": "Power"}],
        "netclass_patterns": [{"pattern": "FEED", "netclass": "Z50_FEED"},
                              {"pattern": "+3V3", "netclass": "Power"}]}}))
    got = sensitive_net_map(pcb, {"FEED", "+3V3", "RF_OUT", "GND", "CLK"}, ["CLK"], None)
    assert got == {"FEED": "net class Z50_FEED", "RF_OUT": "RF net name",
                   "CLK": "named by the caller (avoid_nets)"}


# --- refusals ----------------------------------------------------------------------------
def test_refuses_to_write_the_input_or_run_without_rules(tmp_path):
    pcb = _sparse_board(tmp_path, project=False)
    assert add_copper_thieving(pcb, pcb)["error"] == "out_pcb_is_input"
    assert add_copper_thieving(pcb, tmp_path / "o.kicad_pcb")["error"] == "no_project"
    (tmp_path / "sparse.kicad_pro").write_text("{}\n")
    assert add_copper_thieving(pcb, tmp_path / "o.kicad_pcb",
                               target_pct=0)["error"] == "bad_target_pct"
    assert add_copper_thieving(pcb, tmp_path / "o.txt")["error"] == "bad_out_pcb"
    assert not (tmp_path / "o.kicad_pcb").exists()


# --- end to end (kicad-cli) ------------------------------------------------------------------
KEEPOUT = (125.0, 102.0, 138.0, 112.0)
RF_TRACK = ((106.0, 110.0), (116.0, 110.0))


def _sparse_board(tmp_path: Path, *, project: bool = True) -> Path:
    x0, y0, x1, y1 = KEEPOUT
    (a, b), (c, d) = RF_TRACK
    body = f"""(kicad_pcb (version 20241229) (generator "test") (generator_version "9.0")
  (general (thickness 1.6))
  (paper "A4")
  (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
  (net 0 "")
  (net 1 "GND")
  (net 2 "SIG")
  (net 3 "RF_ANT")
  (gr_rect (start 100 100) (end 140 130) (stroke (width 0.1) (type default)) (fill no)
    (layer "Edge.Cuts"))
  (segment (start 105 125) (end 135 125) (width 0.25) (layer "F.Cu") (net 2)
    (uuid "00000000-0000-0000-0000-00000000000a"))
  (segment (start {a} {b}) (end {c} {d}) (width 0.3) (layer "F.Cu") (net 3)
    (uuid "00000000-0000-0000-0000-00000000000b"))
  (zone (net 0) (net_name "") (layers "F.Cu" "B.Cu")
    (uuid "00000000-0000-0000-0000-00000000000c") (name "ANTENNA_KEEPOUT")
    (hatch edge 0.5)
    (keepout (tracks not_allowed) (vias not_allowed) (pads allowed)
      (copperpour not_allowed) (footprints allowed))
    (polygon (pts (xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1}))))
)
"""
    p = tmp_path / "sparse.kicad_pcb"
    p.write_text(body)
    if project:
        (tmp_path / "sparse.kicad_pro").write_text("{}\n")
    return p


def _thieving_fill(pcb: Path, raster: Raster) -> dict[str, np.ndarray]:
    masks: dict[str, np.ndarray] = {}
    for node in sexpr.load(pcb):
        if sexpr.tag_of(node) != "zone" or sexpr.value_of(node, "name") != THIEVING_ZONE_NAME:
            continue
        for fp in node:
            if sexpr.tag_of(fp) == "filled_polygon":
                raster.polygon(masks.setdefault(str(sexpr.value_of(fp, "layer")),
                                                raster.new()), _pts(fp, 0.005))
    return masks


@needs_cli
def test_sparse_board_gets_thieving_outside_the_keepout_and_rf_keepaway(tmp_path):
    pcb = _sparse_board(tmp_path)
    digest = hashlib.sha256(pcb.read_bytes()).hexdigest()
    out = tmp_path / "out" / "thieved.kicad_pcb"
    r = add_copper_thieving(pcb, out, rf_clearance_mm=3.0)
    assert r["ok"] and r["written"], r
    assert hashlib.sha256(pcb.read_bytes()).hexdigest() == digest, "the input was written"
    assert out.is_file() and out.with_suffix(".kicad_pro").is_file()
    assert out.read_text().startswith(pcb.read_text()[:200])    # not re-saved by KiCad
    assert {z["layer"] for z in r["zones_added"]} == {"F.Cu", "B.Cu"}
    assert r["keep_away"]["sensitive_nets"] == {"RF_ANT": "RF net name"}
    # DRC: nothing new but the floating zones' own isolated-copper warning
    assert r["drc"]["clean"]
    assert r["drc"]["unconnected_items"]["after"] <= r["drc"]["unconnected_items"]["before"]
    assert {v["type"] for v in r["drc"]["violations"]["expected_new"]} <= {"isolated_copper"}

    # Independent geometry: the fill misses the keep-out on BOTH layers, and stays
    # rf_clearance from the RF track (less a pixel), measured from the written file.
    ras = Raster(100, 100, 40, 30, 0.05)
    fills = _thieving_fill(out, ras)
    keep = ras.new()
    ras.polygon(keep, [(KEEPOUT[0], KEEPOUT[1]), (KEEPOUT[2], KEEPOUT[1]),
                       (KEEPOUT[2], KEEPOUT[3]), (KEEPOUT[0], KEEPOUT[3])])
    rf = ras.new()
    ras.capsule(rf, *RF_TRACK, 0.3 + 2 * (3.0 - 0.1))
    assert set(fills) == {"F.Cu", "B.Cu"}
    for layer, m in fills.items():
        assert not (m & keep).any(), layer
        assert not (m & rf).any(), layer
        assert m.sum() * ras.pixel_area > 300, layer

    # the balance moved the stated way
    bal = r["balance"]["layers"]
    for layer in ("F.Cu", "B.Cu"):
        before, after = bal[layer]["copper_pct"]
        assert after > before + 20
        nb, na = bal[layer]["cells_below_target"]
        assert na < nb
    assert abs(r["balance"]["symmetric_pairs"][0]["delta_pct_points"][1]) < 5


@needs_cli
def test_a_net_tied_zone_with_nothing_to_tie_to_is_refused(tmp_path):
    pcb = _sparse_board(tmp_path)
    out = tmp_path / "gnd.kicad_pcb"
    r = add_copper_thieving(pcb, out, net="GND", rf_clearance_mm=3.0, layers=["B.Cu"])
    assert not r["ok"] and r["error"] == "not_clean" and not out.exists()
    assert add_copper_thieving(pcb, out, net="NOPE")["error"] == "unknown_net"


@needs_cli
def test_registered_tool_through_the_server(tmp_path):
    from kicad_mcp import server

    pcb = _sparse_board(tmp_path)
    out = tmp_path / "srv.kicad_pcb"
    res = asyncio.run(server.mcp._tool_manager.call_tool(
        "add_copper_thieving",
        {"pcb": str(pcb), "out_pcb": str(out), "rf_clearance_mm": 3.0,
         "layers": ["F.Cu"]}))
    assert res["ok"] and res["written"] and out.is_file()
    assert [z["layer"] for z in res["zones_added"]] == ["F.Cu"]
    assert res["drc"]["clean"]


@needs_cli
def test_solar_charger_is_already_balanced_and_comes_back_byte_identical(tmp_path):
    for ext in (".kicad_pcb", ".kicad_pro"):
        shutil.copyfile(SOLAR / f"solar_charger{ext}", tmp_path / f"solar_charger{ext}")
    pcb = tmp_path / "solar_charger.kicad_pcb"
    out = tmp_path / "out" / "solar_thieved.kicad_pcb"
    r = add_copper_thieving(pcb, out)
    assert r["ok"] and r["zones_added"] == []
    assert out.read_bytes() == pcb.read_bytes()
    assert r["drc"]["clean"] and r["drc"]["violations"]["new_count"] == 0
    assert {s["layer"] for s in r["layers_skipped"]} == {"F.Cu", "In1.Cu", "In2.Cu", "B.Cu"}

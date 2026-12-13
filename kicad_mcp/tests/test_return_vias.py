"""Phase 17 return vias — drop a GND via straight down at each cap's ground pad.

The datasheet wants each cap's ground terminal "via'd straight down to the
all-GND inner layer" — a low-inductance return right at the pad. This was
deferred in E1 because the cap's ground-pad position was unreliable on a rotated
companion (the pad parser mirrored rotated pads). With that parser fixed
(verified against pcbnew), ``generate_return_vias`` lands one GND via on each
``gnd_stitch`` companion's ground pad.

On the TPS61235 boost (real RWL0009A) the vias land on the output-cap GND pads,
stamp DRC-clean, and drop the D6 hot-loop mounting inductance ~40 % (each cap's
``cap_to_via`` term → 0).
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project, pcb_writer
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.recipes import (
    bind_recipe, generate_return_vias, grade_recipe_compliance, library_recipe,
)
from kicad_mcp.autorouter.fixed_wiring import stamp_fixed_wiring_file
from kicad_mcp.analysis.pdn import _parse_pads
from kicad_mcp import sexpr
from kicad_mcp.cli import KiCadCli
from kicad_mcp.footprints.parse import parse_kicad_mod
from tests.conftest import seeded_footprints

_DATASET = Path(__file__).parent / "datasets" / "phase17_tps61235"
_FOOTPRINT = _DATASET / "footprints.pretty" / "RWL0009A.kicad_mod"

_SPEC = {
    "board": {"layers": 4, "fab_profile": "jlcpcb_4layer"},
    "parts": [
        {"ref": "U1", "value": "TPS61235P", "footprint": "RWL0009A"},
        {"ref": "L1", "value": "2.2uH", "footprint": "1206"},
        {"ref": "C1", "value": "10uF", "footprint": "0603"},
        {"ref": "C2", "value": "22uF", "footprint": "0805"},
        {"ref": "C3", "value": "22uF", "footprint": "0805"},
        {"ref": "C4", "value": "22uF", "footprint": "0805"},
        {"ref": "R1", "value": "100k", "footprint": "0402"},
        {"ref": "C5", "value": "100pF", "footprint": "0402"},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["U1", "3"], ["U1", "7"], ["C1", "1"], ["L1", "1"]]},
        {"name": "SW", "nodes": [["U1", "2"], ["L1", "2"]]},
        {"name": "VOUT", "nodes": [["U1", "9"], ["U1", "6"],
                                   ["C2", "1"], ["C3", "1"], ["C4", "1"]]},
        {"name": "CC", "nodes": [["U1", "4"], ["R1", "1"], ["C5", "1"]]},
        {"name": "GND", "nodes": [["U1", "1"], ["U1", "5"], ["C1", "2"], ["C2", "2"],
                                  ["C3", "2"], ["C4", "2"], ["R1", "2"], ["C5", "2"]]},
    ],
}


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    """SR-960: restore FOOTPRINT_CATALOG/DEFAULT_SYMBOL_FOR_FOOTPRINT["RWL0009A"]
    once this module's tests are done — ``_register()`` below has no teardown
    of its own."""
    with seeded_footprints("RWL0009A"):
        yield


def _register():
    if "RWL0009A" in pcb_writer.FOOTPRINT_CATALOG:
        return
    entry, warns = footprint_to_catalog_entry(parse_kicad_mod(_FOOTPRINT))
    assert not warns, warns
    pcb_writer.FOOTPRINT_CATALOG["RWL0009A"] = entry
    pcb_writer.DEFAULT_SYMBOL_FOR_FOOTPRINT.setdefault(
        "RWL0009A", "Connector_Generic:Conn_01x09")


def _build(tmp_path):
    _register()
    res = build_project(_SPEC, tmp_path / "b", project_name="tps61235",
                        place_board=True, layout_recipes=["tps61235"])
    pcb = Path(res["files"]["pcb"])
    circuit = pcb_writer.parse_spec(_SPEC, strict=True)
    bound = bind_recipe(circuit, library_recipe("tps61235"))[0]
    return pcb, circuit, bound


def _err_count(pcb, cli, tmp):
    rep = cli.drc(pcb, report_path=tmp / "d.json", schematic_parity=False).report or {}
    return Counter(v.get("type") for v in rep.get("violations", [])
                   if v.get("severity") == "error")


def test_return_vias_land_on_gnd_pads_and_stamp_drc_clean(tmp_path):
    pcb, circuit, bound = _build(tmp_path)
    cli = KiCadCli()
    vias = generate_return_vias(bound, circuit, pcb, cli=cli)
    # one per gnd_stitch companion (the output caps + the input decap)
    assert {round(v.at_mm[0], 3) for v in vias}  # non-empty
    assert all(v.net == "GND" for v in vias)

    # each via sits on its companion's actual GND pad (pcbnew-correct positions)
    pads = _parse_pads(sexpr.load(pcb))
    gnd_pad_xy = {(round(p.world_at[0], 2), round(p.world_at[1], 2))
                  for (ref, num), p in pads.items()
                  if ref in {"C1", "C2", "C3", "C4"} and num == "2"}
    for v in vias:
        assert (round(v.at_mm[0], 2), round(v.at_mm[1], 2)) in gnd_pad_xy

    import shutil
    st = tmp_path / "rv.kicad_pcb"
    shutil.copy(pcb, st)
    shutil.copy(pcb.with_suffix(".kicad_pro"), st.with_suffix(".kicad_pro"))
    stamp_fixed_wiring_file(st, [], vias)
    assert not _err_count(st, cli, tmp_path)          # via-in-pad on GND is clean


def test_return_vias_lower_hot_loop_inductance(tmp_path):
    pcb, circuit, bound = _build(tmp_path)
    cli = KiCadCli()
    vias = generate_return_vias(bound, circuit, pcb, cli=cli)

    import shutil
    st = tmp_path / "rv.kicad_pcb"
    shutil.copy(pcb, st)
    shutil.copy(pcb.with_suffix(".kicad_pro"), st.with_suffix(".kicad_pro"))
    stamp_fixed_wiring_file(st, [], vias)

    g0 = grade_recipe_compliance(pcb, bound, circuit)
    g1 = grade_recipe_compliance(st, bound, circuit)
    # a return via right at each hot-loop cap's GND pad zeroes its cap_to_via term
    hot0 = [c for c in g0.companions if c.on_hot_loop and c.cap_to_via_mm is not None]
    hot1 = [c for c in g1.companions if c.on_hot_loop and c.cap_to_via_mm is not None]
    # via lands on the pad ⇒ cap_to_via ≈ 0 (sub-µm residual from the 4-dp stamp)
    assert hot1 and all(c.cap_to_via_mm < 1e-3 for c in hot1)
    assert any(c.cap_to_via_mm > 0.5 for c in hot0)        # was a lateral detour
    # ...so the hot-loop mounting inductance drops
    assert g1.hot_loop_inductance_nh < g0.hot_loop_inductance_nh


def test_return_vias_survive_a_stale_fill(tmp_path):
    """Session-13 L0 regression: the DRC probe must be fill-aware. kicad-cli
    DRC does NOT refill zones — a board carrying a SAVED fill (post
    ``refill_zones``, e.g. any routed/refilled board) makes a fill-blind probe
    stamp every candidate via into the stale polygons, firing phantom
    clearance errors that drop perfectly good vias (the session-12 "field
    starved to 0"). The probe now refills WITH the candidates stamped, so the
    same vias land on a pristine and a pre-filled board alike."""
    pcb, circuit, bound = _build(tmp_path)
    cli = KiCadCli()
    fresh = generate_return_vias(bound, circuit, pcb, cli=cli)
    assert fresh                                       # baseline lands

    cli.refill_zones(pcb)                              # board now carries fills
    stale = generate_return_vias(bound, circuit, pcb, cli=cli)
    assert {(round(v.at_mm[0], 3), round(v.at_mm[1], 3)) for v in stale} == \
           {(round(v.at_mm[0], 3), round(v.at_mm[1], 3)) for v in fresh}


def test_via_filter_ignores_stale_foreign_fill(tmp_path):
    """The discriminating half of the L0 regression: a GND via INSIDE a
    foreign (SW) island's saved fill polygon. A fill-blind probe stamps it
    into the stale polygons and reads 4 phantom errors (clearance +
    hole_clearance, measured) — dropping a via the final board would accept,
    because the final refill voids the fill around it. The fill-aware filter
    must keep it.

    ⚠ The spot must clear existing DRILLED HOLES as well as pads (SR-1300). This
    picked the interior point farthest from any pad, which is not the same
    thing: on this board that lands 0.7984 mm from an existing via — two 0.3 mm
    drills leaving 0.4985 mm against the 0.4995 mm floor, a real `hole_to_hole`
    error the final board would NOT accept. Before SR-1300 the filter ignored that
    violation type and kept the via, so the test passed for the wrong reason;
    once the filter honours it, the test's own premise ("final-board-legal")
    stopped being true of its chosen point. Constrain the pick, don't relax the
    filter."""
    import math
    from kicad_mcp.authoring.recipes.hot_loop import _drc_filter_return_vias
    from kicad_mcp.autorouter.dsn_si import FixedVia

    pcb, circuit, bound = _build(tmp_path)
    cli = KiCadCli()
    cli.refill_zones(pcb)                              # board carries saved fills

    doc = sexpr.load(pcb)
    pads = [p.world_at for p in _parse_pads(doc).values()]
    holes = [(float(sexpr.first(v, "at")[1]), float(sexpr.first(v, "at")[2]))
             for v in sexpr.find_all(doc, "via") if sexpr.first(v, "at")]

    def _inside(pt, poly):
        x, y = pt
        c = False
        for i in range(len(poly)):
            x1, y1 = poly[i]
            x2, y2 = poly[(i + 1) % len(poly)]
            if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
                c = not c
        return c

    spot = None
    for z in sexpr.find_all(doc, "zone"):
        name, pts, keepout = None, [], False
        for el in z:
            if not isinstance(el, list) or not el:
                continue
            tag = str(el[0])
            # emitted boards: (net 11) + (net_name "SW"); pcbnew re-saves
            # (post-refill) in name-form: (net "SW") with no net_name
            if tag == "net_name" or (tag == "net"
                                     and not isinstance(el[1], (int, float))):
                name = str(el[1])
            elif tag == "keepout":
                keepout = True
            elif tag == "polygon":
                for sub in el:
                    if isinstance(sub, list) and sub and str(sub[0]) == "pts":
                        pts = [(float(xy[1]), float(xy[2])) for xy in sub[1:]
                               if isinstance(xy, list) and str(xy[0]) == "xy"]
        if keepout or not pts or name in (None, "", "GND"):
            continue
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        for i in range(1, 20):
            for j in range(1, 20):
                pt = (min(xs) + (max(xs) - min(xs)) * i / 20,
                      min(ys) + (max(ys) - min(ys)) * j / 20)
                if not _inside(pt, pts):
                    continue
                if min(math.dist(pt, q) for q in pads) < 1.0:
                    continue
                # SR-1300: and clear of every existing DRILL by the board's
                # hole-to-hole floor. 0.3 mm candidate drill + 0.3 mm existing
                # drill + 0.5 mm floor = 0.8 mm centre-to-centre, with a margin
                # so the pick is not decided by a micron.
                if holes and min(math.dist(pt, h) for h in holes) < 1.0:
                    continue
                if (spot is None or min(math.dist(pt, q) for q in pads)
                        > min(math.dist(spot, q) for q in pads)):
                    spot = pt
    assert spot is not None, (
        "no foreign-zone interior point clear of both pads and drills")

    via = FixedVia(net="GND", at_mm=spot)
    kept = _drc_filter_return_vias(pcb, [via], cli,
                                   via_size_mm=0.6, via_drill_mm=0.3)
    assert kept == [via], "fill-blind probe dropped a final-board-legal via"


def test_no_gnd_stitch_no_vias(tmp_path):
    """A recipe whose companions don't request gnd_stitch yields no return vias."""
    from dataclasses import replace
    pcb, circuit, bound = _build(tmp_path)
    stripped = replace(bound, companions=[replace(c, gnd_stitch=False)
                                          for c in bound.companions])
    assert generate_return_vias(stripped, circuit, pcb) == []

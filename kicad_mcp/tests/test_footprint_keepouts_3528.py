"""SR-3528 — a footprint's own keep-out rule areas are read by the placement
reader, ``check_placement`` and copper thieving.

A library footprint can carry rule areas (a module's antenna keep-out, a
connector's no-part area). Since SR-3511 they are in the board file where the
part is — inside the ``(footprint …)`` node, in board coordinates. Three
readers walked the root's ``zone`` nodes only and never saw them.

The fixture module (``fixtures/footprint_keepouts_3528``) has four rule areas,
none its own mirror image, one flag set each:

=================  ==========  =================================
area               layers      bars
=================  ==========  =================================
``no_pour``        F.Cu        tracks, vias, copperpour
``no_parts``       F.Cu        footprints
``no_parts_both``  F.Cu B.Cu   footprints (overlaps its own courtyard)
``no_tracks``      F.Cu        tracks, vias, pads
=================  ==========  =================================

It is placed three ways — front, front turned 30°, back turned 90° — and where
each area lands is computed HERE from the library's numbers with the board-frame
transform SR-3511 measured against pcbnew (back: local y negated first, layers
swapped), not read back from the emitter.

What a rule area bars is KiCad's reading, measured with kicad-cli 10.0.4's DRC
(``items_not_allowed``; 10.0.0 checks no keep-out flag at all, SR-769):

* ``footprints not_allowed`` flags a footprint whose drawn courtyard overlaps
  the area, when the area is on the outer copper layer of the footprint's
  side; never the footprint that carries the area; never one with no courtyard;
* ``copperpour not_allowed`` is the filler's: the pour stays out of the area on
  the area's own layers. Thieving keeps its SR-2630 rule for a rule area — clear
  on every layer, by ``keepout_margin_mm`` — which is stricter.

``EXPECTED_IN_KEEPOUT`` is that measurement, and ``test_kicad_drc_flags_the_same_parts``
re-takes it on a CLI that checks keep-outs.
"""
from __future__ import annotations

import math
import shutil
from pathlib import Path

import pytest
from silkroute.fab.copper_thieving_board import read_features
from silkroute.layout.authoring.pcb.placement_board import read_placed_board
from silkroute.layout.authoring.pcb.placement_check import check_placement

from kicad_mcp import sexpr
from kicad_mcp.authoring.pcb_writer import build_pcb
from kicad_mcp.cli import KiCadCli
from kicad_mcp.copper_geometry import _pts
from kicad_mcp.copper_raster import Raster
from kicad_mcp.copper_thieving import THIEVING_ZONE_NAME, add_copper_thieving

FIXTURE = Path(__file__).parent / "fixtures" / "footprint_keepouts_3528"
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
# kicad-cli releases measured (or, 10.0.1-3, taken) not to check keep-out flags (SR-769).
_KEEPOUT_BLIND_CLI = ("10.0.0", "10.0.1", "10.0.2", "10.0.3")

# The module's rule areas as the LIBRARY draws them: name -> (rect, layers, bars).
AREAS = {
    "no_pour": ((-5.0, -12.0, 2.0, -4.0), ("F.Cu",), {"tracks", "vias", "copperpour"}),
    "no_parts": ((5.0, -4.0, 11.0, 1.0), ("F.Cu",), {"footprints"}),
    "no_parts_both": ((-11.0, -2.0, -4.0, 4.0), ("F.Cu", "B.Cu"), {"footprints"}),
    "no_tracks": ((-2.0, 4.0, 5.0, 9.0), ("F.Cu",), {"tracks", "vias", "pads"}),
}
# ref -> (x, y, rotation the board file stores, side)
MODULES = {"U1": (40.0, 40.0, 0.0, "F"), "U2": (80.0, 40.0, 30.0, "F"),
           "U3": (120.0, 40.0, 90.0, "B")}
# Probes, by a point in the module's library frame: (suffix, local point, same side
# as the module?, in a footprint-barring area on its side?).
PROBES = (
    ("a", (8.0, -2.0), True, True),       # in no_parts, on its side
    ("b", (8.0, -2.0), False, False),     # under no_parts, other side: F.Cu only
    ("c", (-8.0, 1.0), True, True),       # in no_parts_both
    ("d", (-8.0, 1.0), False, True),      # … which is on both sides
    ("e", (-1.5, -8.0), True, False),     # in no_pour: footprints allowed
    ("f", (8.0, 3.2), True, False),       # where no_parts would be if mirrored wrongly
)
EXPECTED_IN_KEEPOUT = {
    f"P{m[1]}{s}": ("no_parts" if s == "a" else "no_parts_both", m)
    for m in MODULES for s in ("a", "c", "d")}


@pytest.fixture(autouse=True)
def _own_library(monkeypatch):
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(FIXTURE / "lib"))


def _world(module: str, local: tuple[float, float]) -> tuple[float, float]:
    """A point of the front-side library footprint, on the board (SR-3511)."""
    ox, oy, rot, side = MODULES[module]
    x, y = local[0], (-local[1] if side == "B" else local[1])
    c, s = math.cos(math.radians(rot)), math.sin(math.radians(rot))
    return (ox + x * c + y * s, oy - x * s + y * c)


def _area_on_board(module: str, name: str) -> tuple[list[tuple[float, float]], set[str]]:
    (x0, y0, x1, y1), layers, _ = AREAS[name]
    swap = {"F.Cu": "B.Cu", "B.Cu": "F.Cu"} if MODULES[module][3] == "B" else {}
    return ([_world(module, p) for p in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))],
            {swap.get(ly, ly) for ly in layers})


def _part(ref, name, xy, side, rot=0.0) -> dict:
    return {"ref": ref, "value": "X", "footprint": f"Keep3528:{name}",
            "layer": f"{side}.Cu", "at_mm": [round(xy[0], 4), round(xy[1], 4)],
            "rotation_deg": rot}


def _board(tmp_path: Path, *, probes: bool) -> Path:
    parts = [_part(ref, "Module", (x, y), side, rot) for ref, (x, y, rot, side) in MODULES.items()]
    if probes:
        for m, (_, _, _, side) in MODULES.items():
            other = "B" if side == "F" else "F"
            parts.extend(_part(f"P{m[1]}{s}", "Probe", _world(m, local), side if same else other)
                         for s, local, same, _ in PROBES)
        # No courtyard, inside U1's no_parts_both: KiCad flags no such part.
        parts.append(_part("N1", "Bare", _world("U1", (-9.5, 3.0)), "F"))
    # Two parts in far corners, so the outline holds every rule area.
    parts += [_part("X1", "Probe", (15.0, 15.0), "F"), _part("X2", "Probe", (145.0, 65.0), "F")]
    nets = [{"name": n, "nodes": [[p["ref"], pad] for p in parts]}
            for n, pad in (("A", "1"), ("B", "2"))]
    out = tmp_path / "keep.kicad_pcb"
    build_pcb({"parts": parts, "nets": nets}, out, place_board=False, center_on_page=False)
    return out


def _same_ring(got, want, tol=1e-4) -> bool:
    return len(got) == len(want) and all(
        any(math.dist(g, w) < tol for w in want) for g in got)


# --- the readers -------------------------------------------------------------

def test_placement_board_reads_every_footprint_rule_area_where_the_part_is(tmp_path):
    board = read_placed_board(_board(tmp_path, probes=False))
    assert board.pours == []                       # a rule area is still not a pour
    assert len(board.keepouts) == len(MODULES) * len(AREAS)
    for module in MODULES:
        for name, (_, _, bars) in AREAS.items():
            (got,) = [k for k in board.keepouts if k.owner == module and k.name == name]
            want, layers = _area_on_board(module, name)
            assert _same_ring(got.outline, want), (module, name, got.outline, want)
            assert set(got.layers) == layers, (module, name)
            assert got.bars == bars, (module, name)
    back = {k.name: k for k in board.keepouts if k.owner == "U3"}
    assert back["no_parts"].bars_footprints_on("B") and not back["no_parts"].bars_footprints_on("F")
    assert back["no_parts_both"].bars_footprints_on("F")
    assert not back["no_pour"].bars_footprints_on("B")


def test_a_board_level_rule_area_is_read_too_and_has_no_owner(tmp_path):
    pcb = _board(tmp_path, probes=False)
    zone = ('\t(zone (net 0) (net_name "") (layers "*.Cu")'
            ' (uuid "35280000-0000-4000-8000-0000000000aa") (name "root") (hatch edge 0.5)\n'
            '\t\t(keepout (tracks allowed) (vias allowed) (pads allowed) (copperpour allowed)'
            ' (footprints not_allowed))\n'
            '\t\t(polygon (pts (xy 13 13) (xy 17 13) (xy 17 17) (xy 13 17))))\n')
    text = pcb.read_text().rstrip()
    pcb.write_text(text[:-1] + zone + ")\n")
    (root,) = [k for k in read_placed_board(pcb).keepouts if not k.owner]
    assert root.name == "root" and root.bars == {"footprints"}
    assert root.bars_footprints_on("F") and root.bars_footprints_on("B")
    res = check_placement(pcb, run_drc=False)
    assert [(r["ref"], r["keepout"], r["keepout_of"]) for r in res["footprints_in_keepout"]] == [
        ("X1", "root", None)]


def test_thieving_features_list_a_footprint_s_copperpour_areas(tmp_path):
    feats = read_features(_board(tmp_path, probes=False))
    blocking = sorted(a.label for a in feats.rule_areas if a.blocks_copperpour)
    assert blocking == ["U1:no_pour", "U2:no_pour", "U3:no_pour"]
    assert len(feats.rule_areas) == len(MODULES) * len(AREAS)
    for area in feats.rule_areas:
        want, layers = _area_on_board(area.owner, area.name)
        assert _same_ring(area.outline, want) and set(area.layers) == layers, area.label


def test_a_footprint_area_on_no_copper_layer_bars_no_copper(tmp_path):
    pcb = _board(tmp_path, probes=False)
    text = pcb.read_text()
    assert text.count('(name "no_pour")') == 3
    # U1's no_pour, moved to Edge.Cuts alone (a card slot's cut-out marker).
    head, sep, tail = text.partition('(name "no_pour")')
    cut = head.rfind('(layers "F.Cu")')
    pcb.write_text(head[:cut] + '(layers "Edge.Cuts")' + head[cut + len('(layers "F.Cu")'):]
                   + sep + tail)
    blocking = sorted(a.label for a in read_features(pcb).rule_areas if a.blocks_copperpour)
    assert blocking == ["U2:no_pour", "U3:no_pour"]


# --- check_placement ---------------------------------------------------------

def test_check_placement_lists_parts_in_a_footprint_s_no_footprint_area(tmp_path):
    res = check_placement(_board(tmp_path, probes=True), run_drc=False)
    assert res["ok"], res
    got = {r["ref"]: (r["keepout"], r["keepout_of"]) for r in res["footprints_in_keepout"]}
    assert got == EXPECTED_IN_KEEPOUT
    assert res["counts"]["footprints_in_keepout"] == len(EXPECTED_IN_KEEPOUT) == 9
    # nothing else is wrong on this board, so the areas are the whole verdict
    assert res["counts"]["courtyard_overlaps"] == res["counts"]["pad_conflicts"] == 0
    assert res["errors"] == 9 and res["legal"] is False
    for row in res["footprints_in_keepout"]:
        assert row["depth_mm"] > 0.5 and row["method"] == "polygon"
        module = row["keepout_of"]
        probe = next(p for p in PROBES if p[0] == row["ref"][-1])
        assert row["side"] == (MODULES[module][3] if probe[2]
                               else "B" if MODULES[module][3] == "F" else "F")


def test_without_the_probes_the_modules_are_legal(tmp_path):
    """A footprint is never in its own rule area (``no_parts_both`` overlaps the
    module's own courtyard by 1 mm)."""
    res = check_placement(_board(tmp_path, probes=False), run_drc=False)
    assert res["footprints_in_keepout"] == [] and res["errors"] == 0


@needs_cli
def test_kicad_drc_flags_the_same_parts(tmp_path):
    cli = KiCadCli()
    if cli.version().startswith(_KEEPOUT_BLIND_CLI):
        pytest.skip(f"kicad-cli {cli.version()} checks no keep-out flag (SR-769)")
    pcb = _board(tmp_path, probes=True)
    rep = cli.drc(pcb, report_path=tmp_path / "drc.json", schematic_parity=False).report
    flagged = set()
    for v in rep["violations"]:
        if v["type"] != "items_not_allowed":
            continue
        (item,) = v["items"]
        assert item["description"].startswith("Footprint "), v
        flagged.add(item["description"].split()[1])
    assert flagged == set(EXPECTED_IN_KEEPOUT)
    # and check_placement counts each once, not again from the DRC section
    res = check_placement(pcb)
    assert res["drc"]["ran"] and res["drc"]["by_kind"].get("items_not_allowed") == 9
    assert res["drc"]["listed_above"] >= 9
    assert not [r for r in res["drc"].get("items", []) if r["kind"] == "items_not_allowed"]
    assert res["errors"] == 9


# --- copper thieving -----------------------------------------------------------

def _thieving_fill(pcb: Path, raster: Raster) -> dict:
    masks: dict = {}
    for node in sexpr.load(pcb):
        if sexpr.tag_of(node) != "zone" or sexpr.value_of(node, "name") != THIEVING_ZONE_NAME:
            continue
        for fp in node:
            if sexpr.tag_of(fp) == "filled_polygon":
                raster.polygon(masks.setdefault(str(sexpr.value_of(fp, "layer")), raster.new()),
                               _pts(fp, 0.005))
    return masks


def _grown(module: str, name: str, by: float) -> list[tuple[float, float]]:
    x0, y0, x1, y1 = AREAS[name][0]
    return [_world(module, p) for p in ((x0 - by, y0 - by), (x1 + by, y0 - by),
                                        (x1 + by, y1 + by), (x0 - by, y1 + by))]


@needs_cli
def test_thieving_stays_out_of_a_footprint_s_copperpour_area_on_every_layer(tmp_path):
    pcb = _board(tmp_path, probes=False)
    out = tmp_path / "out" / "thieved.kicad_pcb"
    r = add_copper_thieving(pcb, out)
    assert r["ok"] and r["written"], {k: r.get(k) for k in ("error", "reason")}
    assert r["keep_away"]["copperpour_rule_areas"] == ["U1:no_pour", "U2:no_pour", "U3:no_pour"]
    assert r["keep_away"]["thieving_inside_keepaway_mm2"] == {"F.Cu": 0.0, "B.Cu": 0.0}
    # KiCad's DRC, before and after under the board's rules: nothing new but the
    # floating zones' own isolated-copper warning.
    assert r["drc"]["clean"]
    assert {v["type"] for v in r["drc"]["violations"]["expected_new"]} <= {"isolated_copper"}

    ras = Raster(10, 10, 140, 60, 0.05)
    fills = _thieving_fill(out, ras)
    assert set(fills) == {"F.Cu", "B.Cu"}
    for layer, fill in fills.items():
        assert fill.sum() * ras.pixel_area > 1000, layer
        for module in MODULES:
            # the area itself and 0.8 of the 1 mm keepout_margin_mm around it,
            # on BOTH layers — the far side of an antenna keep-out included
            keep = ras.new()
            ras.polygon(keep, _grown(module, "no_pour", 0.8))
            assert not (fill & keep).any(), (layer, module)
            # an area that allows the pour is thieved like the rest of the board
            free = ras.new()
            ras.polygon(free, _grown(module, "no_tracks", -0.5))
            assert (fill & free).sum() * ras.pixel_area > 5, (layer, module)

"""SR-2826 — a pad number with two apertures resolves to its lead, whatever the file order.

KiCad's ``SOT-223-3_TabPin2`` has two pads numbered "2": the centre lead and
the tab. The placer's per-number lookups (``footprint_geom.pad_world_positions``,
``placer_anchor_geom``, the binder's edge lookup, ``place_best``'s short
check, ``stitching``'s pad sizes) each built a ``{number: ...}`` dict, which
kept whichever aperture the list gave LAST, while ``pad_local_size`` kept the
FIRST. The placement suite's scorer graded a cap against the last aperture. With
the tab last (the order of KiCad's own file), the placer seated the pin-2
decoupler by the tab and ran its ground return across the package: ams1117 M7
7.51 mm. SR-2825 only hid that for the static catalog by listing the tab first.

Now a repeated number keeps its smallest aperture (``pad_apertures``), and the
scorer measures a cap to the pin's nearest aperture, so the static land in
either order and the library pass-through all place and score the same way.
"""
from __future__ import annotations

import copy
import itertools
import json
import re
import sys
from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.analysis.pdn import _parse_pads
from kicad_mcp.analysis.pdn_parse import _parse_pad_apertures
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.library_footprint import resolve_library_footprint_path
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.footprint_catalog import FOOTPRINT_CATALOG
from kicad_mcp.authoring.pcb.pad_apertures import lead_apertures, lead_positions
from kicad_mcp.authoring.pcb.spec_model import PartSpec
from kicad_mcp.authoring.recipes import placement_suite as ps

sys.path.insert(0, str(Path(__file__).parent))
import test_placement_suite as suite

_LIB_FP = "Package_TO_SOT_SMD:SOT-223-3_TabPin2"
_LEAD_2 = (-3.15, 0.0)
_TAB = ((3.15, 0.0), (2.0, 3.8))
_AT = re.compile(r'\(footprint "[^"]+".*?\(at (-?[\d.]+) (-?[\d.]+)(?: (-?[\d.]+))?\)'
                 r'.*?\(property "Reference" "([^"]+)"', re.DOTALL)


def _orders():
    """The catalog SOT-223 land with the tab first (as shipped) and last (as
    KiCad's file lists it)."""
    pads = list(FOOTPRINT_CATALOG["SOT-223"]["pads"])
    tab = [p for p in pads if tuple(p[1]) == _TAB[0]]
    rest = [p for p in pads if p not in tab]
    assert len(tab) == 1
    return {"tab_first": tab + rest, "tab_last": rest + tab}


@pytest.mark.parametrize("perm", list(itertools.permutations(range(4))))
def test_every_order_of_the_land_resolves_pin_2_to_its_lead(perm):
    pads = [FOOTPRINT_CATALOG["SOT-223"]["pads"][i] for i in perm]
    got = lead_apertures(pads)
    assert set(got) == {"1", "2", "3"}
    assert tuple(got["2"][0]) == _LEAD_2 and tuple(got["2"][1]) == (2.0, 1.5)


def test_equal_apertures_tie_on_position_not_order():
    a = ("9", (0.5, 0.5), (1.0, 1.0))
    b = ("9", (-0.5, 0.5), (1.0, 1.0))
    assert lead_positions([a, b]) == lead_positions([b, a]) == {"9": (-0.5, 0.5)}


@pytest.mark.parametrize("order", ["tab_first", "tab_last"])
@pytest.mark.parametrize("rot", [0.0, 90.0])
def test_geometry_lookups_take_the_lead_in_both_orders(monkeypatch, order, rot):
    monkeypatch.setitem(FOOTPRINT_CATALOG["SOT-223"], "pads", _orders()[order])
    part = PartSpec(ref="U1", footprint="SOT-223", value="x", rotation_deg=rot)
    want = geom._rotate2(*_LEAD_2, rot)
    assert geom.pad_world_positions(part, at=(0.0, 0.0))["2"] == pytest.approx(want)
    assert geom.pad_local_size("SOT-223", "2") == (2.0, 1.5)


def _build(tmp_path, spec, tag):
    lib = json.loads((Path(__file__).parent.parent /
                      ("../packages/silkroute-layout/src/"
                       "silkroute/layout/authoring/recipes/library/ams1117.json")).read_text())
    res = build_project(spec, tmp_path / tag, project_name="ams1117",
                        place_board=True, layout_recipes=[lib])
    return Path(res["files"]["pcb"])


def _poses(pcb: Path) -> dict:
    """Every part's pose relative to U1, so a whole-board shift doesn't count."""
    raw = {m.group(4): (float(m.group(1)), float(m.group(2)), float(m.group(3) or 0.0))
           for m in _AT.finditer(pcb.read_text())}
    ux, uy, _ = raw["U1"]
    return {r: (round(x - ux, 3), round(y - uy, 3), rot % 360) for r, (x, y, rot) in raw.items()}


def test_scorer_grades_the_nearest_aperture_whatever_the_board_lists_last(tmp_path, monkeypatch):
    """The suite's ``active_gap`` measures a cap to the NEAREST aperture of its
    pin, from the board itself; ``_parse_pads`` keeps its last-wins default."""
    monkeypatch.setitem(FOOTPRINT_CATALOG["SOT-223"], "pads", _orders()["tab_last"])
    c = suite._ctx("ams1117")
    pcb = _build(tmp_path, c["spec"], "s")
    doc = sexpr.load(pcb)
    assert _parse_pads(doc)[("U1", "2")].size_mm == (2.0, 3.8)     # default unchanged
    assert sorted(a.size_mm for a in _parse_pad_apertures(doc)[("U1", "2")]) == [
        (2.0, 1.5), (2.0, 3.8)]
    c2 = ps.extract_poses(pcb, c["bound"], c["spec"]).poses["C2"]
    # 0.75 mm to lead 2; the tab, the last pad "2" on this board, is > 6 mm away.
    assert c2.active_gap is not None and c2.active_gap < 1.0, c2


def test_pass_through_and_both_catalog_orders_place_the_same_pin_2_loop(tmp_path, monkeypatch):
    """The issue's acceptance test: one placer case, three lands."""
    c = suite._ctx("ams1117")
    out = {}
    for order, pads in _orders().items():
        with monkeypatch.context() as m:
            m.setitem(FOOTPRINT_CATALOG["SOT-223"], "pads", pads)
            pcb = _build(tmp_path, c["spec"], order)
            out[order] = (_poses(pcb), ps.score_suite(pcb, c["bound"], c["spec"], c["gold"]))
    (pa, sa), (pb, sb) = out["tab_first"], out["tab_last"]
    assert pa == pb, f"file order moved the placement: {pa} vs {pb}"
    assert sa.m7_loop_mm == pytest.approx(sb.m7_loop_mm, abs=1e-9)
    assert sa.m7_loop_mm <= 4.2, sa.values()     # the SR-2825 ratchet, both orders

    path, _tried = resolve_library_footprint_path(_LIB_FP)
    if path is None:
        pytest.skip(f"KiCad stock library has no {_LIB_FP} on this box")
    spec = copy.deepcopy(c["spec"])
    spec["parts"][0]["footprint"] = _LIB_FP
    pcb = _build(tmp_path, spec, "library")
    pl, sl = _poses(pcb), ps.score_suite(pcb, c["bound"], spec, c["gold"])
    # C2 bridges lead 2 to GND lead 1 (lead side, x < U1), not the tab (x > U1).
    assert pl["C2"][0] < 0 and pa["C2"][0] < 0, (pl, pa)
    assert pl["C2"][2] == pa["C2"][2] and pl["C1"][2] == pa["C1"][2]
    # The pass-through's envelope is its stock CrtYd plus the 0.25 mm clearance,
    # 0.275 mm a side wider than the catalog land, so it sits a hair further out.
    assert sl.m7_loop_mm == pytest.approx(sa.m7_loop_mm, abs=0.15), (sl.values(), sa.values())
    assert sl.m6_pin_gap_mm < 0.1, sl.values()

"""SR-2715 — SOT-223 and TO-220 carry KiCad's real lands and body-covering courtyards.

Before: SOT-223 was three pads in a row with the tab merged into pad 2 (a
6.30 x 4.30 mm courtyard on an 8.8 x 7.2 mm stock package) and TO-220 a 3-pad
SMD stand-in (7.08 x 2.90 mm on a 10.5 x 4.9 mm stock courtyard). Both sat in
``static_bodies.ESTIMATED_STATIC_FAMILIES``, so the placer could seat a
neighbour on the real package.

After: SOT-223 is ``Package_TO_SOT_SMD:SOT-223-3_TabPin2`` pad for pad (tab =
a second pad "2"), TO-220 is ``Package_TO_SOT_THT:TO-220-3_Vertical`` (origin on
pad 2 rather than pad 1), and both courtyards are union(pads, body) + 0.25 —
equal to the stock CrtYd. The cross-check against the installed KiCad library
skips cleanly on a box without one.
"""
from __future__ import annotations

import re
from collections import Counter

import pytest

from kicad_mcp.authoring.library_footprint import (
    build_catalog_entry,
    resolve_library_footprint_path,
)
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb import static_bodies
from kicad_mcp.authoring.pcb.footprint_catalog import FOOTPRINT_CATALOG
from kicad_mcp.authoring.pcb.pin_pad_map import footprint_pad_names
from kicad_mcp.authoring.pcb.spec_model import PartSpec

# (family, stock id, x shift that maps our origin onto KiCad's)
_STOCK = [
    ("SOT-223", "Package_TO_SOT_SMD:SOT-223-3_TabPin2", 0.0),
    ("TO-220", "Package_TO_SOT_THT:TO-220-3_Vertical", 2.54),
]


def _part(fam: str, rot: float = 0.0) -> PartSpec:
    return PartSpec(ref="U1", footprint=fam, value="x", rotation_deg=rot)


def _stock(fp_id: str):
    path, _tried = resolve_library_footprint_path(fp_id)
    if path is None:
        pytest.skip(f"KiCad stock library has no {fp_id} on this box")
    return path


def _stock_courtyard(text: str) -> tuple[float, float, float, float]:
    xs, ys = [], []
    for m in re.finditer(r"\((?:fp_line|fp_rect)\s*\(start ([-\d.]+) ([-\d.]+)\)\s*"
                         r"\(end ([-\d.]+) ([-\d.]+)\)(?:(?!\(fp_).)*?\(layer \"F\.CrtYd\"\)",
                         text, re.DOTALL):
        x0, y0, x1, y1 = map(float, m.groups())
        xs += [x0, x1]
        ys += [y0, y1]
    assert xs, "stock footprint has no F.CrtYd"
    return (min(xs), min(ys), max(xs), max(ys))


def _norm_pads(pads, dx=0.0):
    return Counter((str(n), round(x + dx, 4), round(y, 4), round(w, 4), round(h, 4))
                   for n, (x, y), (w, h) in pads)


@pytest.mark.parametrize(("fam", "fp_id", "dx"), _STOCK)
def test_land_is_the_stock_kicad_land(fam, fp_id, dx):
    stock = build_catalog_entry(fp_id, _stock(fp_id))
    ours = FOOTPRINT_CATALOG[fam]
    assert _norm_pads(ours["pads"], dx) == _norm_pads(stock["pads"])
    assert ours["attr"] == stock["attr"]
    for num, meta in stock.get("pad_meta", {}).items():
        mine = ours["pad_meta"][num]
        assert (mine["pad_type"], mine["shape"], mine["drill_mm"]) == (
            meta["pad_type"], meta["shape"], meta["drill_mm"]), (fam, num)
    assert set(ours.get("pad_meta", {})) == set(stock.get("pad_meta", {}))


@pytest.mark.parametrize(("fam", "fp_id", "dx"), _STOCK)
def test_courtyard_is_the_stock_courtyard(fam, fp_id, dx):
    want = _stock_courtyard(_stock(fp_id).read_text())
    x0, y0, x1, y1 = geom.emitted_courtyard_local(_part(fam))
    assert (x0 + dx, y0, x1 + dx, y1) == pytest.approx(want, abs=1e-6)


def test_courtyard_sizes_without_the_library():
    """The same numbers, pinned, so a box without KiCad still checks them."""
    def size(fam):
        x0, y0, x1, y1 = geom.emitted_courtyard_local(_part(fam))
        return round(x1 - x0, 4), round(y1 - y0, 4)
    assert size("SOT-223") == (8.8, 7.2)
    assert size("TO-220") == (10.5, 4.9)


def test_both_families_declare_a_body_and_left_the_estimate():
    assert not static_bodies.ESTIMATED_STATIC_FAMILIES
    sot, to = (FOOTPRINT_CATALOG[f]["body_bbox"] for f in ("SOT-223", "TO-220"))
    assert sot == pytest.approx((-1.85, -3.35, 1.85, 3.35))
    assert to == pytest.approx((-5.0, -3.15, 5.0, 1.25))


def test_sot223_tab_is_pin_2_so_the_pin_map_is_unchanged():
    """TabPin2: the tab is a second aperture of pad "2", so a 3-pin LDO symbol
    still maps onto exactly {1, 2, 3} and nothing is left unconnected."""
    pads = FOOTPRINT_CATALOG["SOT-223"]["pads"]
    assert Counter(n for n, _xy, _wh in pads) == {"1": 1, "2": 2, "3": 1}
    assert footprint_pad_names(_part("SOT-223")) == {"1", "2", "3"}
    tab = [xy for n, xy, wh in pads if wh == (2.0, 3.8)]
    assert tab == [(3.15, 0.0)]


@pytest.mark.parametrize("fam", ["SOT-223", "TO-220"])
@pytest.mark.parametrize("rot", [90.0, 180.0, 270.0])
def test_placer_envelope_holds_the_rotated_off_centre_body(fam, rot):
    x0, y0, x1, y1 = static_bodies.static_body_bbox(fam)
    pts = [geom._rotate2(x, y, rot) for x, y in ((x0, y0), (x1, y0), (x0, y1), (x1, y1))]
    bx0, by0 = min(p[0] for p in pts), min(p[1] for p in pts)
    bx1, by1 = max(p[0] for p in pts), max(p[1] for p in pts)
    rx0, ry0, rx1, ry1 = geom.courtyard_offset_rect(_part(fam, rot))
    assert rx0 <= bx0 + 1e-9 and ry0 <= by0 + 1e-9
    assert rx1 >= bx1 - 1e-9 and ry1 >= by1 - 1e-9

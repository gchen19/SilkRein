"""Impedance coupons on a LEFT/RIGHT panel rail (SR-2711).

On a side rail the coupon is rotated 90°: its lanes run along y, its probe
footprints turn by their own ``(at x y 90)`` (pad offsets stay footprint-local),
and the length rule is measured along y between that rail's tooling holes and
fiducials. Everything is read back from the WRITTEN panel. The top/bottom
emission is pinned byte-for-byte to what it was before side rails existed.
"""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.authoring.panel_coupons import _rotate90, parse_coupon_spec
from kicad_mcp.authoring.panelize import panelize
from tests.test_panel_coupons_2640 import _CLASSES, _RAIL_NEEDED, _coupon_items, _source, _xy

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


def _side(tmp_path: Path, rows: int = 6, cols: int = 1, sides: str = "left_right",
          **coupons):
    pcb = _source(tmp_path)
    out = tmp_path / "panel" / "panel.kicad_pcb"
    spec = {"rows": rows, "cols": cols, "rail_sides": sides,
            "coupons": {"classes": _CLASSES, **coupons}}
    return out, panelize(pcb, out, spec)


# --- the spec -------------------------------------------------------------------------
def test_side_rail_specs_parse():
    assert parse_coupon_spec(True, "left_right").rail == "left"
    assert parse_coupon_spec({"rail": "right"}, "left_right").rail == "right"
    assert parse_coupon_spec({"rail": "left"}, "all").rail == "left"
    assert parse_coupon_spec(True, "top_bottom").rail == "bottom"      # unchanged
    with pytest.raises(ValueError, match="rail_sides='left_right' or 'all'"):
        parse_coupon_spec({"rail": "right"}, "top_bottom")


# --- top/bottom output is unchanged ----------------------------------------------------
#: sha256 of the panel file each top/bottom spec wrote BEFORE SR-2711 (origin/main a9efbba2).
#: A deliberate change to the coupon's drawing updates these; a side-rail change must not.
#:
#: Re-pinned once, for SR-3037 (PR SR-3121): the two lanes are solved from the board's
#: stackup, and the impedance models moved, so RF50 went 0.3491 -> 0.3714 mm and
#: USB90 0.2594 -> 0.2820 mm (0.15 mm gap). A node-by-node diff of all five panels
#: against origin/main 0c50a726 found the same 31 nodes changed in each and nothing
#: else: the coupon's 11 segments (width; the pair's coupled run moves with its
#: pitch), its 16 probe / ground pads and its plane outline (0.0115 mm in x: the
#: coupon is centred and its fan-in is 0.022 mm shorter), and its 3 silk labels
#: (``W=0.349`` -> ``W=0.371``, ``W=0.259`` -> ``W=0.282``, the title's x).
#:
#: Re-pinned for #1163: the source board's mounting holes carry ``board_only`` in their
#: ``attr``. Each panel is byte-identical to its old pin once that word is taken out again
#: (checked for all five when the pins were moved).
_PINNED = {
    "bottom": ({"rows": 1, "cols": 3, "coupons": {"classes": _CLASSES}},
               "5017ff12f873ca4ebc31e96a59e0caa28144bd94bb0f97dfe2192be89735898c"),
    "top": ({"rows": 1, "cols": 3, "coupons": {"classes": _CLASSES, "rail": "top"}},
            "88ea6a5ed1c7cf3b6457257c669a00eb8d4ec70ee7543377d8491b23bdc24ee5"),
    "shortened": ({"rows": 1, "cols": 2, "coupons": {"classes": _CLASSES}},
                  "b8db164fbb01efb9466f52001fed3158d07b102fa10ae5598beebd7aef29ec3d"),
    "all_sides": ({"rows": 2, "cols": 3, "rail_sides": "all",
                   "coupons": {"classes": _CLASSES}},
                  "d9793cecd03a1fcf2bc61e054ab124d1d4e177b50e7c98715cf4de37b5c9529d"),
    "v_score": ({"rows": 1, "cols": 3, "break_method": "v_score",
                 "coupons": {"classes": _CLASSES, "min_length_mm": 30}},
                "695d1546daed69f41e2b61fbbebe5cb419c75b98cb93005167326d234a47fa60"),
}


@pytest.mark.parametrize("case", sorted(_PINNED))
def test_top_bottom_coupon_panels_are_byte_identical(tmp_path, case):
    spec, digest = _PINNED[case]
    out = tmp_path / "panel" / "panel.kicad_pcb"
    r = panelize(_source(tmp_path), out, spec)
    assert hashlib.sha256(out.read_bytes()).hexdigest() == digest
    assert "lane_axis" not in r["coupons"] and "rail_band_y_mm" in r["coupons"]


# --- the rotation itself ----------------------------------------------------------------
def test_rotate90_turns_the_footprint_not_its_pads():
    fp = sexpr.loads('(footprint "x" (at 10 2) (property "Reference" "TP1" (at 0 0 0))'
                     ' (pad "1" thru_hole circle (at 0.5 0) (size 1.5 1.5)))')
    _rotate90(fp)
    assert sexpr.first(fp, "at")[1:] == [2.0, -10.0, 90.0]
    pad = sexpr.first(fp, "pad")
    assert sexpr.first(pad, "at")[1:] == [0.5, 0]               # footprint-local, untouched
    seg = sexpr.loads("(segment (start 1 2) (end 5 2) (width 0.3))")
    _rotate90(seg)
    assert sexpr.first(seg, "start")[1:] == [2.0, -1.0]
    assert sexpr.first(seg, "end")[1:] == [2.0, -5.0]           # +x run → −y run


# --- placement on a side rail ------------------------------------------------------------
@pytest.mark.parametrize(("rail", "sides", "cols"), [("left", "left_right", 1),
                                                      ("right", "all", 2)])
def test_side_rail_coupon_runs_along_y_inside_the_rail(tmp_path, rail, sides, cols):
    out, r = _side(tmp_path, cols=cols, sides=sides, rail=rail)
    c = r["coupons"]
    assert c["rail"] == rail and c["lane_axis"] == "y" and c["rotation_deg"] == 90.0
    assert c["rail_mm"] == _RAIL_NEEDED == r["rails_mm"][rail]
    other = "right" if rail == "left" else "left"
    assert r["rails_mm"][other] == r["panel"]["rail_mm"] < _RAIL_NEEDED
    bx0, bx1 = c["rail_band_x_mm"]
    x0, y0, x1, y1 = c["outline_mm"]
    assert bx0 + 1.0 - 1e-6 <= x0 and x1 <= bx1 - 1.0 + 1e-6       # 1 mm off the cut edges
    assert (y1 - y0) > 5 * (x1 - x0), "the outline is tall and narrow"
    items = [(t, n) for t, n in _coupon_items(out) if t != "net"]
    assert {"footprint", "segment", "zone"} <= {t for t, _ in items}
    for tag, node in items:
        for x, y in _xy(node):
            assert x0 - 1e-6 <= x <= x1 + 1e-6 and y0 - 1e-6 <= y <= y1 + 1e-6, (x, y)
        if tag == "footprint":
            assert float(sexpr.first(node, "at")[3]) == 90.0
            for pad in sexpr.find_all(node, "pad"):
                assert [float(v) for v in sexpr.first(pad, "at")[1:3]] == [0.0, 0.0]
    # the line itself runs along y: the longest segment of every lane is vertical
    segs = [n for t, n in items if t == "segment"]
    longest = max(segs, key=_seg_len)
    (sx, sy), (ex, ey) = (sexpr.first(longest, k)[1:3] for k in ("start", "end"))
    assert sx == ex and abs(ey - sy) == pytest.approx(c["length_mm"], abs=1e-3)
    # the length rule is measured along y, between this rail's holes and fiducials
    lo, hi = c["clear_run_mm"]
    assert lo - 1e-6 <= y0 and y1 <= hi + 1e-6
    feats = [(t["at_mm"], t["diameter_mm"] / 2) for t in r["tooling_holes"]]
    feats += [(f["at_mm"], f["mask_mm"] / 2) for f in r["fiducials"]]
    in_band = [(p, rad) for p, rad in feats if bx0 <= p[0] <= bx1]
    assert in_band, "the side rail carries tooling holes / fiducials"
    for (_fx, fy), rad in in_band:
        assert fy + rad + 1.0 <= y0 + 1e-6 or fy - rad - 1.0 >= y1 - 1e-6
    assert all("y_mm" in k for k in c["kept_clear_of"])
    for tab in r["tabs"]:
        tx, ty = tab["centre_mm"]
        assert not (x0 - 1.0 < tx < x1 + 1.0 and y0 - 1.0 < ty < y1 + 1.0), tab
    # lanes re-analysed on the panel file, at the length drawn
    assert c["all_within_tolerance"] is True
    rf, _usb = c["classes"]
    assert rf["analyzed_length_mm"] == c["length_mm"]
    lx0, ly0, lx1, ly1 = rf["lane_rect_mm"]
    assert x0 <= lx0 < lx1 <= x1 and y0 <= ly0 < ly1 <= y1 and ly1 - ly0 > lx1 - lx0


def _seg_len(n: list) -> float:
    (sx, sy), (ex, ey) = (sexpr.first(n, k)[1:3] for k in ("start", "end"))
    return ((ex - sx) ** 2 + (ey - sy) ** 2) ** 0.5


def test_side_rail_too_short_names_the_missing_height(tmp_path):
    with pytest.raises(ValueError, match=r"more panel height \(fit='refuse'\)\. Add rows"):
        _side(tmp_path, rows=4, fit="refuse")


@needs_cli
@pytest.mark.parametrize(("rail", "sides", "cols"), [("left", "left_right", 1),
                                                      ("right", "all", 2)])
def test_side_rail_coupon_panel_is_drc_clean(tmp_path, rail, sides, cols):
    from kicad_mcp.drc import run_drc

    out, _r = _side(tmp_path, cols=cols, sides=sides, rail=rail)
    res = run_drc(out, schematic_parity=False, refill_zones=True)
    assert res.report is not None
    errors = [v for v in res.report["violations"] if v["severity"] == "error"]
    assert errors == [], [(v["type"], v["description"]) for v in errors]
    assert res.report.get("unconnected_items", []) == []
    # what warnings remain are the 3 mm rails' fiducial labels, not the coupon
    for v in res.report["violations"]:
        assert v["type"] == "silk_edge_clearance", v
        assert all("CPN_" not in (i.get("description") or "") for i in v.get("items", []))

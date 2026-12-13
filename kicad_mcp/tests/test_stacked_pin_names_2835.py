"""SR-2835 — pin names a symbol prints on one point are ONE obstacle, priced once.

KiCad's ``Connector:USB_C_Receptacle_USB2.0_16P`` draws its four GND pins (A1, A12, B1,
B12) on a single point and its four VBUS pins on another: same name, same direction,
same length, so the four "GND" land pixel on pixel and a reader sees one word. The pool
held one ``PIN_TEXT`` box per pin, so a wire that met the word was charged four
``wire_over_pin_text`` and a label four ``label_over_pin_text`` (usb_front_end_c's one
VBUS label: 4 SOFT). ``_register_symbol`` now registers one box per drawn name; every
pin keeps its own tip and stub, which is what connectivity reads.

Every pool builder goes through ``_register_symbol``, so the file frame
(``build_pool_from_sch``) and the in-memory frame (``build_pool_from_geometry``) are
held to the same count below.
"""
from __future__ import annotations

import tempfile
from collections import Counter
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch import obstacle_pool_parser_register as reg
from kicad_mcp.authoring.sch.boundary_score import score_pool
from kicad_mcp.authoring.sch.boundary_score_model import ViolationKind
from kicad_mcp.authoring.sch.obstacle_pool import Kind, make_wire_obstacle
from kicad_mcp.authoring.sch.obstacle_pool_from_geometry import build_pool_from_geometry
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file

_USB_C = {"symbol": "Connector:USB_C_Receptacle_USB2.0_16P",
          "value": "USB_C_Receptacle_USB2.0_16P",
          "footprint": "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal"}
_SPEC = {"parts": [{"ref": "J2", **_USB_C}], "nets": [
    {"name": "GND", "nodes": [["J2", p] for p in ("A1", "A12", "B1", "B12")]},
    {"name": "VBUS", "nodes": [["J2", p] for p in ("A4", "A9", "B4", "B9")]},
    {"name": "SHIELD", "nodes": [["J2", "S1"]]},
]}


@pytest.fixture(scope="module")
def built():
    res = run_on_spec(_SPEC)
    out = Path(tempfile.mkdtemp()) / "usbc.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets,
                      center_on_page=False, snap_wires=False,
                      relocate_crossing_stubs=False)
    return res, out


def _names(pool) -> Counter:
    return Counter(ob.name for ob in pool.iter_kind(Kind.PIN_TEXT))


def _tips_at(pool, name) -> int:
    """The symbol's own pin tips lying in ``name``'s box — the stack's electrical pins
    (a power glyph hung on the tip brings a tip of its own; it is not counted)."""
    x0, y0, x1, y1 = name.bbox
    own = name.uuid.rsplit("/pin/", 1)[0] + "/pintip/"
    return sum(1 for t in pool.iter_kind(Kind.PIN_TIP) if t.uuid.startswith(own)
               and x0 - 0.01 <= t.anchor[0] <= x1 + 0.01 and y0 - 0.01 <= t.anchor[1] <= y1 + 0.01)


def test_stacked_names_are_one_obstacle_in_the_file_frame(built):
    _res, out = built
    pool = build_pool_from_sch(out)
    names = _names(pool)
    assert names["GND"] == 1 and names["VBUS"] == 1, names
    # ... and nothing electrical went with the three boxes: all four tips stay.
    gnd = next(ob for ob in pool.iter_kind(Kind.PIN_TEXT) if ob.name == "GND")
    assert _tips_at(pool, gnd) == 4
    # A name the symbol prints at two DIFFERENT places is two words (D+ on A6 and B6).
    assert names["D+"] == 2 and names["D-"] == 2, names


def test_the_in_memory_frame_agrees(built):
    res, out = built
    direct = build_pool_from_geometry(res.geometry, res.parts, res.catalog,
                                      driven_power_nets=res.driven_power_nets)
    assert _names(direct) == _names(build_pool_from_sch(out))


def test_the_surviving_name_still_pairs_with_a_tip(built):
    """``boundary_score_api`` maps ``…/pin/<i>`` <-> ``…/pintip/<i>`` (the faithful
    trim, the own-pin pad exemption); the kept box must be one of those pairs."""
    _res, out = built
    pool = build_pool_from_sch(out)
    tips = {t.uuid for t in pool.iter_kind(Kind.PIN_TIP)}
    for ob in pool.iter_kind(Kind.PIN_TEXT):
        assert ob.uuid.replace("/pin/", "/pintip/") in tips, ob.uuid


def _crossings(pool, name: str) -> int:
    box = next(ob for ob in pool.iter_kind(Kind.PIN_TEXT) if ob.name == name).bbox
    # A wire straight through the middle of the word, ending well clear of every tip.
    cx, cy = (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0
    horizontal = (box[3] - box[1]) > (box[2] - box[0])   # cross the box's short axis
    a, b = (((box[0] - 5.0, cy), (box[2] + 5.0, cy)) if horizontal
            else ((cx, box[1] - 5.0), (cx, box[3] + 5.0)))
    pool.add(make_wire_obstacle("probe-2835", "PROBE", a, b))
    score = score_pool(pool)
    return sum(1 for v in score.soft
               if v.kind is ViolationKind.WIRE_OVER_PIN_TEXT and "probe-2835" in v.items
               and any(pool.get(u).name == name for u in v.items if u != "probe-2835"))


def test_a_wire_across_the_stacked_word_is_one_crossing(built):
    _res, out = built
    assert _crossings(build_pool_from_sch(out), "GND") == 1


def test_the_switch_restores_the_old_ruler(built, monkeypatch):
    """The A/B handle: OFF is one box per pin, and the same wire is four crossings."""
    _res, out = built
    monkeypatch.setattr(reg, "ONE_PIN_TEXT_PER_DRAWN_NAME", False)
    pool = build_pool_from_sch(out)
    assert _names(pool)["GND"] == 4
    assert _crossings(pool, "GND") == 4


def test_only_identical_ink_is_merged():
    key = reg._drawn_name_key
    base = key("GND", (10.0, 20.0), (0.0, -1.0), 2.54)
    assert key("GND", (10.00001, 20.0), (0.0, -1.0), 2.54) == base       # %.4f noise
    assert key("VSS", (10.0, 20.0), (0.0, -1.0), 2.54) != base           # another word
    assert key("GND", (10.0, 22.54), (0.0, -1.0), 2.54) != base          # another place
    assert key("GND", (10.0, 20.0), (1.0, 0.0), 2.54) != base            # another direction
    assert key("GND", (10.0, 20.0), (0.0, -1.0), 5.08) != base           # another length

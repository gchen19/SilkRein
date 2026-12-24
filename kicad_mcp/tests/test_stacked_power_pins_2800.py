"""SR-2800 — pins of one part stacked on one tip get ONE power glyph, not one each,
and the PWR_FLAG that rides it is not drawn back up the pin.

KiCad's ``Connector:USB_C_Receptacle_USB2.0_16P`` draws its four GND pins (A1, A12, B1,
B12) on a single point, and its four VBUS pins on another. The glyph stage walked the
net's nodes and emitted a glyph per pin, so the receptacle's GND tip carried four
``power:GND`` symbols. On a small sheet they sat on each other; on solar_charger_full's
sheet_p1 the finish passes pulled the copies apart, and three of them ended up on the far
side of the SHIELD pin with their leader drawn straight through its tip — LETHAL
``wire_through_foreign_pin`` plus ``label_anchor_on_foreign_wire`` on the SHIELD label,
a drawing that reads as SHIELD shorted to GND while the netlist says it is not.

Pins that share a point are one connection in KiCad, so one glyph is the whole net.

SR-2753 built that and took it back out: the one glyph stays on the bare tip, it is the
net's first glyph, and the coincident PWR_FLAG was emitted at rot 0 — straight up the
pin (``power_glyph_into_own_pin``, which ``test_glyph_into_own_pin_2059`` forbids
adding). The flag half is here too: a flag that would be drawn up its glyph's own pin
is turned to a clear side (``pwr_flag_unstack``), and the pierce pass never hands a
flag to a carrier it would be drawn up the pin of (``serialize_glyphs``).

``finish_occupancy.STACKED_TIP_SIBLINGS_OWN`` (OFF, waits for SR-2840) is the other way
out — the glyph may leave the tip because its stacked siblings stop being foreign pin
tips to it — together with ``serialize_glyphs.FLAG_CARRIER_OFF_OWN_PIN`` (ON since
#318), which keeps the flag it then hands on off the next glyph's pin. Both settings
are held to "one glyph, nothing drawn into a pin" below.
"""
from __future__ import annotations

import re
from collections import Counter
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.project_builder import build_project
from kicad_mcp.authoring.sch.glyph_into_own_pin import detect_glyphs_into_own_pin
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch_gd import finish_occupancy, serialize_glyphs
from kicad_mcp.authoring.sch_gd.finish_occupancy import (
    build_finish_occupancy,
    power_served_pin_stacks,
)
from kicad_mcp.authoring.sch_gd.glue_stages_wire import _stacked_on_listed_pin
from kicad_mcp.authoring.sch_gd.glyph_reface import faces_into_own_pin
from kicad_mcp.authoring.sch_gd.ir import Geometry, PowerSym
from kicad_mcp.authoring.sch_gd.occupancy import Occupancy
from kicad_mcp.authoring.sch_gd.pwr_flag_unstack import coincident_flag_rotation

_USB_C = {"symbol": "Connector:USB_C_Receptacle_USB2.0_16P",
          "value": "USB_C_Receptacle_USB2.0_16P",
          "footprint": "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal"}
_GND_PADS = ("A1", "A12", "B1", "B12")


def _spec(ground_net: str = "GND") -> dict:
    """The receptacle alone, wired as solar_charger_full wires J2: the four stacked
    GND pins on the ground rail, the shield on a net of its own."""
    return {"parts": [{"ref": "J2", **_USB_C}], "nets": [
        {"name": ground_net, "nodes": [["J2", p] for p in _GND_PADS]},
        {"name": "SHIELD", "nodes": [["J2", "SH"]]},
        {"name": "VBUS_IN", "nodes": [["J2", p] for p in ("A4", "A9", "B4", "B9")]},
        {"name": "CC1", "nodes": [["J2", "A5"]]},
        {"name": "CC2", "nodes": [["J2", "B5"]]},
    ]}


def _power_symbols(text: str) -> Counter:
    """``{(lib_id, x, y): count}`` over the sheet's placed power symbols."""
    return Counter(
        (m.group(1), float(m.group(2)), float(m.group(3)))
        for m in re.finditer(
            r'\n\t\(symbol\s*\(lib_id "(power:[^"]+)"\)\s*\(at ([-\d.]+) ([-\d.]+)', text))


def test_helper_matches_only_the_same_part_on_the_same_point():
    listed = [("J2", "A1", (10.0, 20.0))]
    assert _stacked_on_listed_pin(listed, "J2", (10.0, 20.0))
    assert not _stacked_on_listed_pin(listed, "J2", (10.0, 22.54))   # another tip
    assert not _stacked_on_listed_pin(listed, "C1", (10.0, 20.0))    # another part
    assert not _stacked_on_listed_pin([], "J2", (10.0, 20.0))


def test_four_stacked_ground_pins_draw_one_glyph(tmp_path):
    res = build_project(_spec(), tmp_path, project_name="usbc", place_board=False,
                        strict_footprints=False)
    assert res["ok"], res
    gnd = {k: n for k, n in _power_symbols((tmp_path / "usbc.kicad_sch").read_text()).items()
           if k[0] == "power:GND"}
    assert sum(gnd.values()) == 1, f"one GND glyph for the stacked tip, got {gnd}"


def test_the_stacked_pins_are_all_still_on_the_net(tmp_path):
    """One glyph must still be the whole net: KiCad's own netlist of the emitted
    sheet puts A1/A12/B1/B12 on GND and leaves the shield alone on its net."""
    res = build_project(_spec(), tmp_path, project_name="usbc", place_board=False,
                        strict_footprints=False)
    part = res.get("netlist_partition") or {}
    if not part.get("checked"):
        pytest.skip("kicad-cli netlist not available")
    assert part["ok"] and not part["merged"] and not part["split"], part
    assert not res["lethal_other"]["by_kind"], res["lethal_other"]


# --- the flag half: never drawn back up the pin ------------------------------

@pytest.mark.parametrize("own", [False, True], ids=["glyph_on_tip", "siblings_own"])
def test_nothing_is_drawn_into_the_stacked_pin(tmp_path, monkeypatch, own):
    """The SR-2753 revert's reason, on the receptacle alone and under both settings
    of the flag: one GND glyph, and neither it nor the PWR_FLAG points up a pin."""
    monkeypatch.setattr(finish_occupancy, "STACKED_TIP_SIBLINGS_OWN", own)
    monkeypatch.setattr(serialize_glyphs, "FLAG_CARRIER_OFF_OWN_PIN", own)
    res = build_project(_spec(), tmp_path, project_name="usbc", place_board=False,
                        strict_footprints=False)
    assert res["ok"], res
    sch = tmp_path / "usbc.kicad_sch"
    syms = _power_symbols(sch.read_text())
    assert sum(n for k, n in syms.items() if k[0] == "power:GND") == 1, syms
    assert not detect_glyphs_into_own_pin(build_pool_from_sch(sch))


def test_a_flag_is_asked_the_into_pin_question_as_a_flag():
    """A GND triangle at rot 0 hangs BELOW a bottom pin (outward = down): clear.
    The PWR_FLAG on the same anchor at rot 0 grows UP — along the pin."""
    at = (100.0, 100.0)
    ps = PowerSym(at=at, net="GND", sym_at=at, outward=(0.0, 1.0))
    assert not faces_into_own_pin(ps, 0)
    assert faces_into_own_pin(ps, 0, lib="power:PWR_FLAG")
    assert not faces_into_own_pin(ps, 270, lib="power:PWR_FLAG")     # sideways
    # on a stub the flag is off the pin, whatever way it grows
    stubbed = PowerSym(at=at, net="GND", sym_at=(100.0, 102.54), outward=(0.0, 1.0),
                       stub=[at, (100.0, 102.54)])
    assert not faces_into_own_pin(stubbed, 0, lib="power:PWR_FLAG")


def _geom(syms):
    return SimpleNamespace(wires=[], power_symbols=list(syms), labels=[])


def test_a_flag_up_its_own_pin_is_turned_aside():
    at = (100.0, 100.0)
    ps = PowerSym(at=at, net="GND", sym_at=at, outward=(0.0, 1.0))
    r = coincident_flag_rotation(ps, "power:GND", at, 0, {}, None, _geom([ps]))
    assert r in (90, 270)            # never 0 (the pin) and never 180 (the triangle)


def test_a_flag_on_a_stubbed_or_side_pin_glyph_keeps_rot0():
    """Only the stubless glyph under its pin is turned: every other GND keeps the
    legacy upright flag (byte-identical)."""
    at = (100.0, 100.0)
    below = PowerSym(at=at, net="GND", sym_at=(100.0, 102.54), outward=(0.0, 1.0),
                     stub=[at, (100.0, 102.54)])
    assert coincident_flag_rotation(below, "power:GND", below.sym_at, 0, {}, None,
                                    _geom([below])) == 0
    side = PowerSym(at=at, net="GND", sym_at=at, outward=(1.0, 0.0))
    assert coincident_flag_rotation(side, "power:GND", at, 270, {}, None,
                                    _geom([side])) == 0


# --- the occupancy half (OFF by default) -------------------------------------

def test_aliased_keys_are_one_owner():
    occ = Occupancy()
    box = (9.7, 19.7, 10.3, 20.3)
    for pad in _GND_PADS:
        occ.add(box, key=("J2", pad), kind="pin")
    occ.add(box, key=("C1", "2"), kind="pin")
    assert occ.collides(box, exempt_key=("J2", "A1"))            # siblings block
    occ2 = Occupancy()
    for pad in _GND_PADS:
        occ2.add(box, key=("J2", pad), kind="pin")
    occ2.alias_keys([("J2", p) for p in _GND_PADS])
    for pad in _GND_PADS:                                        # any member owns all
        assert not occ2.collides(box, exempt_key=("J2", pad))
    assert occ2.collides(box, exempt_key=("C1", "2"))            # a stranger owns none
    assert occ2.collides(box)
    occ2.add(box, key=("C1", "2"), kind="pin")
    assert occ2.collides(box, exempt_key=("J2", "B12"))          # a foreign pin still blocks
    assert not occ2.without_key(("C1", "2")).collides(box, exempt_key=("J2", "B12"))


def test_only_a_stack_a_power_glyph_serves_is_found():
    tips = {("J2", p): (10.0, 20.0) for p in _GND_PADS}
    tips |= {("J2", p): (10.0, 5.0) for p in ("A4", "A9", "B4", "B9")}   # VBUS: labels
    tips[("C1", "2")] = (10.0, 20.0)                                      # another part
    geo = Geometry()
    assert power_served_pin_stacks(geo, tips) == []
    geo.power_symbols.append(PowerSym(at=(10.0, 20.0), net="GND"))
    assert power_served_pin_stacks(geo, tips) == [[("J2", p) for p in _GND_PADS]]


def test_the_served_stack_is_exempt_only_when_enrolled(monkeypatch):
    tips = {("J2", p): (10.0, 20.0) for p in _GND_PADS}
    geo = Geometry()
    geo.power_symbols.append(PowerSym(at=(10.0, 20.0), net="GND"))
    stub = ((10.0, 20.0), (10.0, 22.54))

    def blocked():
        occ = build_finish_occupancy(geo, bodies={}, pin_tips=tips,
                                     include=frozenset({"pin"}))
        return occ.segment_collides(*stub, net="GND", exempt_key=("J2", "A1"))

    assert blocked()                                             # default: as on main
    monkeypatch.setattr(finish_occupancy, "STACKED_TIP_SIBLINGS_OWN", True)
    assert not blocked()


def test_a_flag_is_not_handed_to_a_carrier_on_its_own_pin(monkeypatch):
    """Enrolled by #318 (ON by default): a carrier on its own pin tip is refused."""
    at = (100.0, 100.0)
    under_pin = PowerSym(at=at, net="GND", sym_at=at, outward=(0.0, 1.0))
    stubbed = PowerSym(at=at, net="GND", sym_at=(100.0, 102.54), outward=(0.0, 1.0),
                       stub=[at, (100.0, 102.54)])
    assert serialize_glyphs.FLAG_CARRIER_OFF_OWN_PIN
    assert serialize_glyphs._carrier_draws_flag_up_its_pin(under_pin)
    assert not serialize_glyphs._carrier_draws_flag_up_its_pin(stubbed)
    monkeypatch.setattr(serialize_glyphs, "FLAG_CARRIER_OFF_OWN_PIN", False)
    assert not serialize_glyphs._carrier_draws_flag_up_its_pin(under_pin)   # switched off


def test_enrolled_usb_front_end_c_frees_the_glyph_and_draws_nothing_into_a_pin(
        tmp_path, monkeypatch):
    """What the two OFF switches buy on the one golden with a stacked tip: J1's GND
    glyph leaves the tip, and the PWR_FLAG it can no longer carry is not parked up
    C2's pin (which is where the pierce pass put it without the carrier rule)."""
    import itertools
    import json

    from kicad_mcp.authoring.sch_gd import glue
    from kicad_mcp.authoring.sch_gd.verification import emit_cache, golden

    monkeypatch.setattr(finish_occupancy, "STACKED_TIP_SIBLINGS_OWN", True)
    monkeypatch.setattr(serialize_glyphs, "FLAG_CARRIER_OFF_OWN_PIN", True)
    spec = golden.load_spec("usb_front_end_c")
    combo = json.loads(
        (golden.GOLDEN_DIR / "usb_front_end_c.combo.json").read_text())["combo"]
    saved = dict(emit_cache._RUN_CACHE)       # an enrolled build must not be memoized
    try:
        text = golden.shipped_text(spec, glue._run_once(spec, **combo), combo)
    finally:
        emit_cache._RUN_CACHE.clear()
        emit_cache._RUN_CACHE.update(saved)
    n = itertools.count()
    sch = tmp_path / "usb.kicad_sch"
    sch.write_text(re.sub("<UUID>", lambda _m: f"00000000-0000-4000-8000-{next(n):012d}",
                          text))
    assert not detect_glyphs_into_own_pin(build_pool_from_sch(sch))
    recorded = _power_symbols((golden.GOLDEN_DIR / "usb_front_end_c.canon.sch").read_text())
    on_tip = [k for k in recorded if k[0] == "power:GND" and recorded[k] == 1
              and k not in _power_symbols(sch.read_text())]
    assert on_tip, "the recorded sheet keeps J1's GND glyph on the tip; enrolled, it leaves"

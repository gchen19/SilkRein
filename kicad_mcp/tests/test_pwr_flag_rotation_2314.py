"""SR-2314 — a ``power:PWR_FLAG`` override is not drawn back along its own pin.

Found verifying SR-2015 (a glyph drawn back along its own pin, into the part).
The placer rotates a glyph from the NET's glyph table
(``occupancy.rotation_for_outward``) and models it with the same table. An
op-amp template emits its ``V+`` / ``V-`` supply pins as
``PowerSym(lib="power:PWR_FLAG")``; neither name has a stock rail glyph, so the
table is the GND triangle's (DOWN at rot 0) while the flag is drawn like a rail
arrow (UP at rot 0). V+ (outward up) got rot 180 and V- (outward down) rot 0 —
both flags drawn down the supply pin onto its pin number: 20 flags on 11 of the
101 emit goldens, none of them priced (SR-2059).

Re-rotating in the placer was measured first and refused: every in-memory model
site (finish occupancy, the serializer's movers, glyph_off_label …) boxes the
glyph by net, so the turned flag disagreed with all of them, the decoupling
caps were re-placed, and instrumentation_amp's Cvn landed on Rg (lex unchanged,
eyeballed worse). The model is right about WHERE it reserved room — along
``+outward`` — and only the drawn rotation is wrong, so the fix turns the
drawn glyph at emit (``glyph_reface._turn_off_own_pin``, inside the SR-1632
repair, under the same SR-1690 guard plus a net-label check), in the SHIP frame
only (``serialize(turn_flags_off_own_pin=True)``): with the turn visible to the
refine loops, whose labels are still moving, 8 goldens were re-laid-out. The 9
changed goldens differ only in 15 flags' rotation and hidden Value anchor.
"""
from __future__ import annotations

import math
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp import sexpr
from kicad_mcp.authoring.sch.geometry import rotate_2d
from kicad_mcp.authoring.sch_gd.glyph_reface import (
    drawn_extent_table,
    repair_glyph_drawn_into_own_body,
)

_GOLDENS = Path(__file__).parent / "goldens" / "sch_gd_emit"
_FLAG = "power:PWR_FLAG"
_UP, _DOWN, _LEFT, _RIGHT = (0.0, -1.0), (0.0, 1.0), (-1.0, 0.0), (1.0, 0.0)
_PIN = (100.0, 100.0)


def _repair(net, outward, rot, *, lib=_FLAG, stub=(), wires=(), labels=(), ship=True):
    ps = SimpleNamespace(net=net, at=_PIN, outward=outward, sym_at=None,
                         stub=list(stub), lib=lib, flag_stub=None)
    geo = SimpleNamespace(wires=[SimpleNamespace(a=a, b=b, net=n) for a, b, n in wires],
                          power_symbols=[ps], labels=list(labels))
    return repair_glyph_drawn_into_own_body(lib, ps, _PIN, rot, {}, None, geo,
                                            turn_off_pin=ship)


def test_the_reported_pair_is_turned_away_from_the_pin():
    assert _repair("V+", _UP, 180) == 0
    assert _repair("V-", _DOWN, 0) == 180


@pytest.mark.parametrize("outward", [_UP, _DOWN, _LEFT, _RIGHT])
@pytest.mark.parametrize("rot", [0, 90, 180, 270])
def test_a_stubless_flag_never_ships_facing_its_pin(outward, rot):
    out = _repair("V+", outward, rot)
    ex, ey = drawn_extent_table("V+", _FLAG)[out]
    assert ex * outward[0] + ey * outward[1] >= -0.5, (outward, rot, out)


def test_a_glyph_already_pointing_away_is_left_alone():
    assert _repair("V+", _UP, 0) == 0
    assert _repair("GND", _DOWN, 0, lib="power:GND") == 0


def test_a_glyph_on_a_stub_is_not_this_repairs_business():
    assert _repair("V+", _UP, 180, stub=[_PIN, (100.0, 97.46)]) == 180


def test_a_turn_onto_a_foreign_wire_is_refused():
    """The SR-1690 guard: the turned box would sit under another net's wire, so
    the flag does not go up — it goes sideways, clear of it (SR-2382). Since SR-2382
    an own-net wire across the flag refuses the up-turn too: KiCad draws both
    the same way, and the scorer prices both as a pierce."""
    across = ((97.0, 98.0), (103.0, 98.0), "SIG")
    assert _repair("V+", _UP, 180, wires=[across]) == 90
    assert _repair("V+", _UP, 180, wires=[(*across[:2], "V+")]) == 90
    assert _repair("V+", _UP, 180) == 0


def test_a_turn_onto_a_label_is_refused_but_a_graze_is_not():
    """opamp_differentiator's V-: the turned flag would be drawn on its own
    ``V-`` label (SOFT). opamp_buffer's V+: the label sits beside the wire end
    the flag turns onto, and only its corner meets the stem (a cosmetic graze)."""
    on = SimpleNamespace(net="V-", at=(99.0, 102.0), rotation=0, justify="left")
    assert _repair("V-", _DOWN, 0, labels=[on]) == 90   # SR-2382: sideways, off it
    beside = SimpleNamespace(net="V+", at=(100.0, 97.46), rotation=0, justify="left")
    assert _repair("V+", _UP, 180, labels=[beside]) == 0


def test_a_turn_onto_its_own_supply_wire_goes_sideways_2382():
    """SR-2382: opamp_*'s V+ flag turned up onto the decap's supply wire, which
    ends at the pin tip from above — the stem and diamond strung on it, an
    eyeball HARD ``wire_through_own_power_body``. Same net is no excuse: the
    turn goes across the pin instead, still off it."""
    supply = (_PIN, (100.0, 92.38), "V+")
    out = _repair("V+", _UP, 180, wires=[supply])
    ex, ey = drawn_extent_table("V+", _FLAG)[out]
    assert out in (90, 270) and abs(ex * _UP[0] + ey * _UP[1]) <= 0.5


def test_no_clean_turn_keeps_the_placement_2382():
    """Up is pierced and both sides are taken by foreign wires: no turn is
    clean, so the flag keeps the rotation it was placed at."""
    supply = (_PIN, (100.0, 92.38), "V+")
    left = ((95.0, 99.0), (99.0, 99.0), "SIG")
    right = ((101.0, 99.0), (105.0, 99.0), "SIG")
    assert _repair("V+", _UP, 180, wires=[supply, left, right]) == 180


def test_a_wire_ending_at_the_anchor_from_the_pin_side_does_not_refuse_2382():
    """The pin's own connection, arriving from the part side, touches the anchor
    only — the turned-away flag is not pierced by it."""
    from_pin = ((100.0, 102.54), _PIN, "V+")
    assert _repair("V+", _UP, 180, wires=[from_pin]) == 0


def test_the_turn_is_ship_frame_only():
    """Inside the refine loops the turn is off: the labels it checks are still
    moving there, and letting it steer those loops re-laid-out 8 goldens."""
    assert _repair("V+", _UP, 180, ship=False) == 180


# ---- the census, read from the shipped file --------------------------------

def _walk_pins(node, unit: int, pins: list) -> None:
    for ch in node[2:]:
        if not isinstance(ch, list):
            continue
        if sexpr.tag_of(ch) == "symbol":
            parts = ch[1].rsplit("_", 2)
            sub = int(parts[-2]) if len(parts) == 3 and parts[-2].isdigit() else 0
            _walk_pins(ch, sub, pins)
        elif sexpr.tag_of(ch) == "pin":
            a = sexpr.first(ch, "at")
            num = sexpr.first(ch, "number")
            pins.append((str(num[1]), float(a[1]), float(a[2]),
                         float(a[3]) if len(a) > 3 else 0.0, unit))


def _lib_pins(root) -> dict:
    out = {}
    for sym in sexpr.find_all(sexpr.first(root, "lib_symbols") or [], "symbol"):
        if isinstance(sym[1], str):
            out[sym[1]] = []
            _walk_pins(sym, 0, out[sym[1]])
    return out


def glyphs_into_own_pin(sch: Path) -> list[str]:
    """Power glyphs anchored ON a part's pin tip whose drawn body extends back
    along that pin (extent · outward < −0.5)."""
    root = sexpr.load(sch)
    libs = _lib_pins(root)
    tips, glyphs = [], []
    for inst in root[1:]:
        if not (isinstance(inst, list) and sexpr.tag_of(inst) == "symbol"):
            continue
        lib = sexpr.first(inst, "lib_id")[1]
        at = sexpr.first(inst, "at")
        x, y, r = float(at[1]), float(at[2]), float(at[3]) if len(at) > 3 else 0.0
        if lib.startswith("power:"):
            glyphs.append((lib, x, y, r))
            continue
        mir = sexpr.first(inst, "mirror")
        mir = str(mir[1]) if mir else None
        unit = sexpr.first(inst, "unit")
        unit = int(unit[1]) if unit else 1
        ref = next((p[2] for p in sexpr.find_all(inst, "property") if p[1] == "Reference"), "?")
        for num, lx, ly, lrot, u in libs.get(lib, []):
            if u not in (0, unit):
                continue
            rx, ry = rotate_2d(lx, -ly, r)
            ix, iy = rotate_2d(math.cos(math.radians(lrot)), -math.sin(math.radians(lrot)), r)
            if mir == "x":
                ry, iy = -ry, -iy
            elif mir == "y":
                rx, ix = -rx, -ix
            tips.append((x + rx, y + ry, -ix, -iy, f"{ref}.{num}"))
    hits = []
    for lib, gx, gy, rot in glyphs:
        ex, ey = drawn_extent_table(lib.split(":", 1)[1], lib)[int(rot) % 360]
        for tx, ty, ox, oy, name in tips:
            if abs(tx - gx) < 0.05 and abs(ty - gy) < 0.05 and ex * ox + ey * oy < -0.5:
                hits.append(f"{lib[6:]}@{name} rot{rot:.0f}")
    return hits


#: Left, measured (20 -> 5 under SR-2314, 5 -> 1 under SR-2382): tps56a37's de-stacked
#: ERC flag on C2's GND stub, which the flag stage emits at a hard-coded rot 0
#: (``serialize_glyphs``, ``ps.flag_at``), not through this repair.
#:
#: SR-2382 cleared the other four: each was a turn the guard refused — onto its
#: own ``V-`` label's text (opamp_differentiator and transimpedance_amp U1.4) or
#: onto another wire / glyph / body (instrumentation_amp and opamp_difference
#: U1.8) — and is now turned sideways instead, under the same checks.
#:
#: SR-3138 took the last one off: C2 lies in line on the VIN row and its ground
#: flag no longer stands on its own pin. The ledger is empty.
_KNOWN: dict = {}


def test_the_census_sees_a_flag_on_its_own_pin(tmp_path):
    """A positive for the corpus check below: opamp_buffer's V+ flag re-rotated
    back to the pre-fix rot 180."""
    text = (_GOLDENS / "opamp_buffer.canon.sch").read_text()
    # SR-2352: the sheet re-centres 1.27 mm higher (was 99.0600).
    sym = '(lib_id "power:PWR_FLAG")\n\t\t(at 147.3200 97.7900 90)'
    assert sym in text
    p = tmp_path / "pos.kicad_sch"
    p.write_text(text.replace(sym, sym[:-3] + "180)"))
    assert glyphs_into_own_pin(p) == ["PWR_FLAG@U1.8 rot180"]


def test_no_golden_draws_a_glyph_back_along_its_own_pin():
    sheets = sorted(_GOLDENS.glob("*.canon.sch"))
    assert len(sheets) >= 100
    found = {s.name: h for s in sheets if (h := glyphs_into_own_pin(s))}
    assert found == _KNOWN


def _flag_turn(wires, rot=0, labels=()):
    """SR-3000: ``_turn_off_crossing_wire`` on a stubless flag at a top pin's tip."""
    from types import SimpleNamespace

    from kicad_mcp.authoring.sch_gd.glyph_reface import _turn_off_crossing_wire
    ps = SimpleNamespace(net="VPHY", at=(100.0, 50.8), sym_at=None, stub=[], outward=(0.0, -1.0),
                         lib="power:PWR_FLAG")
    return _turn_off_crossing_wire("power:PWR_FLAG", ps, rot, ps.at, wires,
                                   lambda r, own, wires=True: False, labels, wires)


def test_a_flag_under_another_nets_wire_is_turned_off_it():
    """ft2232hl: VPLL ran one grid step above VPHY's pin, through VPHY's PWR_FLAG."""
    across = [((90.0, 49.53), (103.0, 49.53))]
    turned = _flag_turn(across)
    assert turned in (90, 270)
    # A wire that only passes beside the ink leaves the flag alone, and a flag with no
    # clear side stays where it is (180 is back along its own pin).
    assert _flag_turn([((90.0, 47.0), (103.0, 47.0))]) is None
    boxed = [*across, ((98.0, 45.0), (98.0, 60.0)), ((102.0, 45.0), (102.0, 60.0))]
    assert _flag_turn(boxed) is None


def test_only_a_flag_is_turned_off_a_wire():
    from types import SimpleNamespace

    from kicad_mcp.authoring.sch_gd.glyph_reface import _turn_off_crossing_wire
    ps = SimpleNamespace(net="GND", at=(100.0, 50.8), sym_at=None, stub=[], outward=(0.0, 1.0),
                         lib="power:GND")
    assert _turn_off_crossing_wire("power:GND", ps, 0, ps.at, [((90.0, 52.07), (103.0, 52.07))],
                                   lambda r, own, wires=True: False) is None

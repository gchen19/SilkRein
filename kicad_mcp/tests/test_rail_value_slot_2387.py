"""SR-2387 — a rail's net name, drawn above its arrow, moves only when that slot is taken.

SR-2230/SR-2310 put a rail glyph's Value past the arrow tip. The placers reserve that box,
but not against everything a reader sees: a no-connect X, a pin number, a part's
Reference/Value as finally written. ``kicad-cli sch export svg`` (the text oracle)
measured 11 of 147 visible rail names on 8 goldens within 0.25 mm of such ink after
SR-2350; ``rail_value_slot`` re-seats them at emit time and leaves every clear name alone.
"""
from __future__ import annotations

import math
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.label_geometry import power_value_text_anchor
from kicad_mcp.authoring.sch_gd import rail_value_slot as rvs
from kicad_mcp.authoring.sch_gd.verification import golden as gh

_SYM = (100.0, 100.0)


def test_a_clear_name_stays_above_the_arrow():
    at, _ = rvs.choose_value_at("+3V3", _SYM, 0, "power:+3V3", [])
    assert at == power_value_text_anchor("+3V3", _SYM, 0, lib_id="power:+3V3")


@pytest.mark.parametrize("rot", (0, 90, 180, 270))
def test_a_blocked_name_moves_somewhere_clear(rot):
    above = power_value_text_anchor("VCC", _SYM, rot, lib_id="power:VCC")
    nc = (above[0] - 0.6, above[1] - 0.6, above[0] + 0.6, above[1] + 0.6)
    at, box = rvs.choose_value_at("VCC", _SYM, rot, "power:VCC", [nc])
    assert at != above
    assert rvs.gap(box, nc) >= rvs.CLEAR_MM
    assert rvs.gap(box, rvs.glyph_ink("VCC", _SYM, rot, "power:VCC")) >= rvs.CLEAR_MM


def test_nowhere_clear_keeps_the_above_slot():
    """Boxed in on every side: the name stays where the placers modelled it."""
    wall = (_SYM[0] - 20, _SYM[1] - 20, _SYM[0] + 20, _SYM[1] + 20)
    at, _ = rvs.choose_value_at("VCC", _SYM, 0, "power:VCC", [wall])
    assert at == power_value_text_anchor("VCC", _SYM, 0, lib_id="power:VCC")


def test_the_knob_ships_on():
    assert rvs.RAIL_VALUE_SLOT is True


# --- the oracle: KiCad's own SVG text spans on the committed goldens ----------------

_TXT = re.compile(
    r'(?:<g transform="rotate\(([-\d.]+) ([-\d.]+) ([-\d.]+)\)">\s*)?'
    r'<text x="([-\d.]+)" y="([-\d.]+)"\s*textLength="([-\d.]+)"[^>]*'
    r'text-anchor="(\w+)" opacity="0"[^>]*>([^<]*)</text>')
_PWR = re.compile(
    r'\(lib_id "(power:[^"]+)"\)\s*\(at ([-\d.]+) ([-\d.]+) \d+\).*?\(property "Value" "([^"]*)"'
    r'\s*\(at ([-\d.]+) ([-\d.]+) [-\d.]+\)\s*\(effects([^\n]*)', re.DOTALL)
_NC = re.compile(r'\(no_connect\s*\(at ([-\d.]+) ([-\d.]+)\)')
#: the eight goldens the census found touching on main after SR-2350
_TOUCHED = ("bus_with_third_consumer", "flasher_astable", "diff_pair_mirror",
            "bq25622_charger", "debug_header_bdm26", "debug_header_updi3",
            "i2c_bidir_ports", "mcu_decoupling_congestion")
#: goldens where a later change cleared the touch upstream, so the slot pass has
#: no Value to move. SR-2142: bq25622_charger's bypass row now starts past the IC
#: lead (bypass_rail._row_start_mm); its rail name no longer touches other text
#: with the slot pass off (the no-touch test above still covers it).
#: SR-3564: i2c_bidir_ports is recorded combed (side_comb); on that sheet the knob
#: off and on emit the same text (the no-touch test above still covers it).
_NO_LONGER_MOVED = frozenset({"bq25622_charger", "i2c_bidir_ports"})


def _svg_texts(svg: str):
    out = []
    for rot, rcx, rcy, xs_, ys_, ls_, anchor, s in _TXT.findall(svg):
        x, y, length = float(xs_), float(ys_), float(ls_)
        x0 = {"start": x, "middle": x - length / 2, "end": x - length}[anchor]
        pts = [(x0, y - 1.27), (x0 + length, y - 1.27), (x0, y), (x0 + length, y)]
        if rot:
            a, cx, cy = math.radians(float(rot)), float(rcx), float(rcy)
            pts = [(cx + (px - cx) * math.cos(a) - (py - cy) * math.sin(a),
                    cy + (px - cx) * math.sin(a) + (py - cy) * math.cos(a)) for px, py in pts]
        if s.strip():
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            out.append((s, (min(xs), min(ys), max(xs), max(ys))))
    return out


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
@pytest.mark.parametrize("fx", _TOUCHED)
def test_no_rail_name_touches_other_text_or_a_no_connect(fx, tmp_path):
    src = (gh.GOLDEN_DIR / f"{fx}.canon.sch").read_text()
    sch = tmp_path / f"{fx}.kicad_sch"
    sch.write_text(src)
    subprocess.run(["kicad-cli", "sch", "export", "svg", "--no-background-color",
                    "-o", str(tmp_path), str(sch)], check=True, capture_output=True)
    texts = _svg_texts((tmp_path / f"{fx}.svg").read_text())
    ncs = [(float(a) - 0.635, float(b) - 0.635, float(a) + 0.635, float(b) + 0.635)
           for a, b in _NC.findall(src)]
    bad = []
    for lib, _x, _y, net, vxs, vys, eff in _PWR.findall(src):
        if "hide" in eff or "GND" in lib or "FLAG" in lib:
            continue
        vx, vy = float(vxs), float(vys)
        mine = [b for s, b in texts if s == net
                and abs((b[0] + b[2]) / 2 - vx) < 0.8 and abs((b[1] + b[3]) / 2 - vy) < 0.8]
        assert mine, (fx, net, vx, vy)
        box = mine[0]
        for s, b in texts:
            if b != box and rvs.gap(box, b) < rvs.CLEAR_MM:
                bad.append((net, (vx, vy), s, round(rvs.gap(box, b), 2)))
        bad.extend((net, (vx, vy), "no_connect", round(rvs.gap(box, b), 2))
                   for b in ncs if rvs.gap(box, b) < rvs.CLEAR_MM)
    assert not bad, (fx, bad)


@pytest.mark.parametrize("fx", _TOUCHED)
def test_only_value_text_moved(fx):
    """The slot pass rewrites a Value anchor and nothing else: the knob off and on
    differ only in ``(property "Value" …)`` lines."""
    if not (Path(gh.GOLDEN_DIR) / f"{fx}.combo.json").exists():
        pytest.skip("no recorded combo")
    import json
    combo = json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    on = gh.canonicalize(gh.emit_fixed(fx, combo)).splitlines()
    try:
        rvs.RAIL_VALUE_SLOT = False
        off = gh.canonicalize(gh.emit_fixed(fx, combo)).splitlines()
    finally:
        rvs.RAIL_VALUE_SLOT = True
    assert len(on) == len(off)
    changed = [i for i, (a, b) in enumerate(zip(on, off, strict=True)) if a != b]
    if fx in _NO_LONGER_MOVED:
        # the slot pass has nothing left to move here; it must stay inert
        assert not changed, (fx, [on[i] for i in changed])
        return
    assert changed, fx
    for i in changed:
        assert on[i].lstrip().startswith("(at "), (fx, on[i], off[i])
        assert on[i - 1].lstrip().startswith('(property "Value"'), (fx, on[i - 1])

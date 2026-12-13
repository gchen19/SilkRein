"""SR-2052 — a same-net glyph graze is no reason to re-stub a power glyph.

``restub_dirty_power`` re-stubs a glyph it finds dirty and takes the first clear
candidate of the placer's stub-tier x lateral fan. U3.VO's +5V arrow (placed
straight, one grid right of the pin) was dirty only because its keep-out box
overlapped the corner of C9's +5V box by 0.31 mm² of empty paper. The fan tries
the +lateral (DOWN for a right-facing pin) first, and a down leg into an up arrow
runs through the arrow's own stem. SR-2023's ``_relocate_pierced_glyphs`` then
re-routed the stub, which left the arrow below the pin with its ``+5V`` text
crowding C9. The scorer files a same-net overlap under its 0.5 mm² cosmetic
threshold as a graze, and the re-stub now treats it the same way.
"""
from __future__ import annotations

import copy
import re
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.ir import Geometry, PowerSym
from kicad_mcp.authoring.sch_gd.layer1_geometry import power_restub as pr
from kicad_mcp.authoring.sch_gd.occupancy import power_symbol_bbox
from kicad_mcp.tools import authoring

from .test_glyph_restub_rides_body_2023 import _SPEC

_U3_VO = ("U3", "2")


def _build(out) -> dict:
    return authoring.build_project(
        copy.deepcopy(_SPEC), str(out), "reg5v", preserve_edits=False,
        auto_split=False, sch_gd_levers={"label_outward_justify": True})


_AT = r'\(lib_id "{lib}"\)\s*\(at ([-\d.]+) ([-\d.]+) ([-\d.]+)\)'
#: NCP1117-5.0_SOT223 pin 2 (VO) sits at (7.62, 0) in the symbol, facing right.
_VO_OFFSET = 7.62


def _vo_glyph(sch_path) -> tuple[tuple[float, float], tuple[float, float]]:
    """(U3.VO pin tip, the +5V glyph anchor drawn for it) on the emitted sheet."""
    text = Path(sch_path).read_text()
    (ux, uy, urot), = re.findall(_AT.format(lib="Regulator_Linear:NCP1117-5.0_SOT223"),
                                 text)
    assert float(urot) == 0.0, "fixture drifted: U3 is rotated"
    tip = (float(ux) + _VO_OFFSET, float(uy))
    glyphs = [(float(x), float(y))
              for x, y, _r in re.findall(_AT.format(lib="power:\\+5V"), text)]
    # The VO glyph is the +5V glyph nearest the pin tip.
    g = min(glyphs, key=lambda a: abs(a[0] - tip[0]) + abs(a[1] - tip[1]))
    return tip, g


def _vo_pose(out) -> tuple[float, float]:
    r = _build(out)
    assert r["ok"] is True
    tip, g = _vo_glyph(r["files"]["sch"])
    return round(g[0] - tip[0], 2), round(g[1] - tip[1], 2)


def test_vo_glyph_keeps_the_straight_pose(tmp_path):
    # One grid right of the pin, on its axis — not one grid DOWN under its stub.
    assert _vo_pose(tmp_path) == (2.54, 0.0)


def test_without_the_refusal_the_glyph_drops_below_the_pin(tmp_path, monkeypatch):
    """Keeps the test above honest: with the graze counted as dirt again, the
    fan's down-lateral is taken. If this stops reproducing, the fixture drifted off the path."""
    monkeypatch.setattr(pr, "_same_net_graze", lambda *a: False)
    dx, dy = _vo_pose(tmp_path)
    assert dy > 0.0, (dx, dy)


def _restub(ps, nb) -> int:
    geo = Geometry()
    geo.power_symbols = [ps, nb]
    return pr.restub_dirty_power(
        geo, pin_tips={("U", "1"): ps.at, ("N", "1"): nb.at},
        pwr_pin_owner={id(ps): ("U", "1"), id(nb): ("N", "1")},
        glyph_bbox=power_symbol_bbox)


def _pair(nb_net: str, nb_x: float):
    """A right-facing pin's straight glyph and a neighbour glyph ``nb_x`` mm right
    of it, its anchor 5.08 mm up (the SR-2052 geometry, re-based to the pin)."""
    ps = PowerSym(at=(0.0, 0.0), net="+5V", rotation=0.0, outward=(1.0, 0.0),
                  sym_at=(2.54, 0.0), stub=[(0.0, 0.0), (2.54, 0.0)])
    nb = PowerSym(at=(nb_x, 0.0), net=nb_net, rotation=0.0, outward=(0.0, -1.0),
                  sym_at=(nb_x, -5.08), stub=[(nb_x, 0.0), (nb_x, -5.08)])
    return ps, nb


@pytest.mark.parametrize("nb_net, nb_x, moves", [
    # same net, boxes overlap 0.31 mm² (the SR-2052 pair): a graze, left alone
    ("+5V", 5.08, False),
    # same net, boxes overlap well past the 0.5 mm² threshold: still re-stubbed
    ("+5V", 3.81, True),
    # a foreign rail at the SR-2052 offset: an overlap of two nets is never a graze
    ("+3V3", 5.08, True),
])
def test_only_a_same_net_graze_is_left_alone(nb_net, nb_x, moves):
    ps, nb = _pair(nb_net, nb_x)
    assert pr._bbox_overlap(power_symbol_bbox("+5V", ps.sym_at),
                            power_symbol_bbox(nb_net, nb.sym_at))
    _restub(ps, nb)
    assert (ps.sym_at != (2.54, 0.0)) is moves, ps.stub


def test_a_pwr_flag_overlap_is_never_a_graze():
    ps, nb = _pair("+5V", 5.08)
    nb.lib = "power:PWR_FLAG"
    box = power_symbol_bbox("+5V", ps.sym_at)
    assert pr._same_net_graze(ps, nb, box, box) is False


def test_a_gnd_graze_still_counts():
    """GND triangles on adjacent pins read as a stack even at a graze (tps7h4012's
    U1 ground pins were judged worse in both orders when they were left alone)."""
    a = PowerSym(at=(0.0, 0.0), net="GND", outward=(0.0, 1.0), sym_at=(0.0, 2.54))
    b = PowerSym(at=(2.54, 0.0), net="GND", outward=(0.0, 1.0), sym_at=(2.54, 2.54))
    box, box2 = (0.0, 0.0, 1.0, 1.0), (0.9, 0.9, 2.0, 2.0)     # 0.01 mm²
    assert pr._same_net_graze(a, b, box, box2) is False
    a.net = b.net = "+5V"
    assert pr._same_net_graze(a, b, box, box2) is True

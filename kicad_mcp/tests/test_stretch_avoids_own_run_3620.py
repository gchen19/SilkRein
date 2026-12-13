"""SR-3620 — the stretch-by-stretch redraw must not cross its own run.

``wire_cleanup.reroute_dirty_hops(keep_own_pins=True)`` (SR-3391) redraws a dirty
run stretch by stretch between the own pins it passes through. Each stretch
looked only for COLLINEAR overlaps with the others, so one could be drawn
straight across another. Measured on opamp_inverter (SR-3429, hygiene flipped to
``keep_own_pins=True``): NINV is drawn U1.2 -> Rf.1 -> Rin.2 through Rf.1, the
U1.2 -> Rf.1 stretch runs through U1's body, and its replacement went up past
Rf.1 and back down, over the Rf.1 -> Rin.2 stretch at (144.78, 82.55).

Wire hygiene keeps the end-to-end redraw (SR-3416), so the corpus does not draw
this; the lock re-pose repair (``gd_bridge._gd_repair_reposed_wires``) uses
``keep_own_pins=True`` and could. The inputs below are what hygiene handed the
redraw on opamp_inverter (recorded combo), replayed with ``keep_own_pins=True``
— the call the repair makes (no maze router, as there).

Now a stretch takes a clean shape that crosses no other stretch of its run; if
every clean shape does cross, the first is cut where it meets the run: a T onto
its own net, which the serializer dots. Here that is U1.2 -> left one grid step
-> up onto the Rf.1 -> Rin.2 wire, the "junction and a short wire" the SR-3429
judge asked for.
"""
from __future__ import annotations

import copy
import json

import pytest

from kicad_mcp.authoring.sch_gd.ir import Geometry, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry import wire_cleanup
from kicad_mcp.authoring.sch_gd.serialize_grid import _junction_points
from tests.test_reroute_keeps_own_pins_3391 import _connected_pins

_U1_2, _RF_1, _RIN_2 = (146.05, 106.68), (147.32, 82.55), (129.54, 100.33)
_TIPS = {
    ("Cvn", "2"): (139.7, 113.03), ("Cvp", "2"): (138.43, 128.27), ("U1", "2"): _U1_2,
    ("Rf", "1"): _RF_1, ("Rin", "2"): _RIN_2, ("U1", "1"): (146.05, 104.14),
    ("Rf", "2"): (147.32, 90.17), ("U1", "3"): (146.05, 109.22),
    ("U1", "8"): (146.05, 121.92), ("Cvp", "1"): (138.43, 120.65),
    ("U1", "4"): (146.05, 111.76), ("Cvn", "1"): (139.7, 105.41),
    ("Rin", "1"): (121.92, 100.33), ("U1", "5"): (146.05, 114.3),
    ("U1", "6"): (146.05, 116.84), ("U1", "7"): (146.05, 119.38),
}
_OUTWARD = {("U1", p): (-1.0, 0.0) for p in "12345678"}
_OUTWARD.update({("Cvn", "2"): (0.0, 1.0), ("Cvp", "2"): (0.0, 1.0), ("Rf", "1"): (0.0, -1.0),
                 ("Rin", "2"): (1.0, 0.0), ("Rf", "2"): (0.0, 1.0), ("Cvp", "1"): (0.0, -1.0),
                 ("Cvn", "1"): (0.0, -1.0), ("Rin", "1"): (-1.0, 0.0)})
_NETS = {"NINV": {("Rin", "2"), ("U1", "2"), ("Rf", "1")}, "OUT": {("U1", "1"), ("Rf", "2")},
         "V+": {("U1", "8"), ("Cvp", "1")}, "V-": {("U1", "4"), ("Cvn", "1")},
         "GND": {("Cvp", "2"), ("Cvn", "2")}, "V_IN": {("Rin", "1")}, "PINV": {("U1", "3")}}
_U1_BODY = (149.86, 102.87, 152.4, 123.19)
_BODIES = {"U1": _U1_BODY, "Rf": (146.304, 83.82, 148.336, 88.9),
           "Rin": (123.19, 99.314, 128.27, 101.346), "Cvn": (137.668, 108.458, 141.732, 109.982),
           "Cvp": (136.398, 123.698, 140.462, 125.222)}
_WIRES = [
    ((146.05, 106.68), (161.29, 106.68), "NINV"), ((129.54, 82.55), (147.32, 82.55), "NINV"),
    ((147.32, 82.55), (161.29, 82.55), "NINV"), ((161.29, 82.55), (161.29, 106.68), "NINV"),
    ((129.54, 82.55), (129.54, 100.33), "NINV"), ((146.05, 104.14), (147.32, 104.14), "OUT"),
    ((147.32, 90.17), (147.32, 104.14), "OUT"), ((138.43, 121.92), (146.05, 121.92), "V+"),
    ((138.43, 120.65), (138.43, 121.92), "V+"), ((142.24, 111.76), (146.05, 111.76), "V-"),
    ((139.7, 105.41), (142.24, 105.41), "V-"), ((142.24, 105.41), (142.24, 111.76), "V-"),
]


def _case(bodies=None):
    geo = Geometry(wires=[WireSeg(a=a, b=b, net=n) for a, b, n in _WIRES])
    kw = {"ref_bboxes": dict(bodies or _BODIES),
          "net_members": {n: {r for r, _ in pins} for n, pins in _NETS.items()},
          "pin_tips": dict(_TIPS), "net_pins": copy.deepcopy(_NETS),
          "pin_outward": {_TIPS[k]: v for k, v in _OUTWARD.items()},
          "power_nets": frozenset({"GND"}), "escape_lengths": (1.27,),
          "keep_own_pins": True}
    return geo, kw


def _same_net_crossings(wires) -> list:
    segs = [((w.a, w.b), w.net) for w in wires]
    return [(n, s, t) for i, (s, n) in enumerate(segs) for t, n2 in segs[i + 1:]
            if n == n2 and not wire_cleanup._share_endpoint(s, t)
            and wire_cleanup._interior_cross(s, t)]


def _ninv_groups(wires) -> list[set]:
    """NINV's pins grouped by what its wires join, a wire END lying inside
    another wire joining it (the T the serializer dots, ``_junction_points``)."""
    ws = _ninv(wires)
    pts = {k: _TIPS[k] for k in _NETS["NINV"]}
    pts.update({("end", str(i), j): p for i, w in enumerate(ws) for j, p in enumerate((w.a, w.b))})
    return [g & _NETS["NINV"] for g in _connected_pins(ws, pts) if g & _NETS["NINV"]]


def _ninv(wires):
    return [w for w in wires if w.net == "NINV"]


def _through(bb, wires) -> list:
    return [w for w in wires if wire_cleanup._seg_through_bbox(w.a, w.b, bb)]


def test_the_input_run_passes_through_rf_1_and_u1s_body():
    geo, _kw = _case()
    assert wire_cleanup._build_runs(_ninv(geo.wires)) == [
        [_U1_2, (161.29, 106.68), (161.29, 82.55), _RF_1, (129.54, 82.55), _RIN_2]]
    assert _through(_U1_BODY, _ninv(geo.wires))


def test_without_the_fix_the_stretch_crosses_its_own_run(monkeypatch):
    """The SR-3429 measurement, reproduced: one new same-net crossing."""
    monkeypatch.setattr(wire_cleanup, "STRETCH_AVOIDS_OWN_RUN", False)
    geo, kw = _case()
    assert wire_cleanup.reroute_dirty_hops(geo, **kw) == 1
    assert [(n, *x) for n, *x in _same_net_crossings(geo.wires)] == [
        ("NINV", ((144.78, 106.68), (144.78, 81.28)), ((147.32, 82.55), (129.54, 82.55)))]


def test_the_stretch_tees_onto_its_run_instead_of_crossing_it():
    geo, kw = _case()
    assert wire_cleanup.reroute_dirty_hops(geo, **kw) == 1
    assert _same_net_crossings(geo.wires) == []
    assert _through(_U1_BODY, _ninv(geo.wires)) == []
    assert _ninv_groups(geo.wires) == [_NETS["NINV"]]
    assert sorted((w.a, w.b) for w in _ninv(geo.wires)) == sorted([
        (_U1_2, (144.78, 106.68)), ((144.78, 106.68), (144.78, 82.55)),   # U1.2 up to the T
        (_RF_1, (129.54, 82.55)), ((129.54, 82.55), _RIN_2)])           # Rf.1 -> Rin.2 kept
    assert (144.78, 82.55) in _junction_points(geo)                       # the T is dotted
    assert sorted(tuple(sorted((w.a, w.b))) for w in geo.wires if w.net != "NINV") == sorted(
        tuple(sorted((a, b))) for a, b, n in _WIRES if n != "NINV")    # nothing else moves


def test_a_stretch_teed_onto_is_held_even_when_dirty():
    """A body across Rf.1 -> Rin.2 makes that stretch dirty too. It carries the
    T, so it is kept: redrawing it would leave U1.2's wire ending in the air."""
    bodies = dict(_BODIES, X=(128.0, 88.0, 131.0, 92.0))
    geo, kw = _case(bodies)
    wire_cleanup.reroute_dirty_hops(geo, **kw)
    assert _ninv_groups(geo.wires) == [_NETS["NINV"]]
    assert _same_net_crossings(geo.wires) == []


def test_the_flag_does_not_touch_the_end_to_end_redraw(monkeypatch):
    """Hygiene's call (``keep_own_pins=False``) is the same with the flag on or off."""
    out = []
    for flag in (False, True):
        monkeypatch.setattr(wire_cleanup, "STRETCH_AVOIDS_OWN_RUN", flag)
        geo, kw = _case()
        kw["keep_own_pins"] = False
        wire_cleanup.reroute_dirty_hops(geo, **kw)
        out.append(list(geo.wires))
    assert out[0] == out[1]


@pytest.mark.parametrize("fx", ["opamp_inverter"])
def test_the_corpus_hygiene_input_replays_to_the_same_t(monkeypatch, fx):
    """The inputs above are still what hygiene hands the redraw on the corpus
    fixture; if this fails, the build moved and the case above needs re-recording."""
    from kicad_mcp.authoring.sch_gd import glue
    from kicad_mcp.authoring.sch_gd.verification import golden as gh

    seen = []
    real = wire_cleanup.reroute_dirty_hops

    def spy(geometry, **kw):
        seen.append(sorted((w.a, w.b, w.net) for w in geometry.wires))
        return real(geometry, **kw)

    monkeypatch.setattr(wire_cleanup, "reroute_dirty_hops", spy)
    combo = json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    glue._run_once(gh.load_spec(fx), **combo)
    def norm(wires):
        return sorted((*sorted((tuple(round(c, 3) for c in a), tuple(round(c, 3) for c in b))), n)
                      for a, b, n in wires)

    assert [norm(call) for call in seen] == [norm(_WIRES)]

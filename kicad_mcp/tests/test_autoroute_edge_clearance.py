"""SR-1051 / SR-1981 — Freerouting and the board-edge clearance.

The DSN KiCad exports carries no ``copper_edge_clearance``: its boundary is an
obstacle at the ordinary net clearance, so Freerouting lays copper 0.15 mm from
Edge.Cuts and a routed board fails the 0.5 mm rule it is graded by (SR-1051: a
5-part board, 3 errors; SR-1981: 8 errors over 3 of 6 agent-placed rp2040 boards).

Since SR-1981 the default route is conditional: unwalled first, and only when
that adds ``copper_edge_clearance`` errors (and, since SR-2071, nudging the
offending copper off the edge does not leave the board clean —
``test_autoroute_edge_nudge.py``) a second route with the board's own
rule walled off, kept when strictly better and free of shorts. The wall is
keep-out rectangles ``rule − router clearance`` wide (Freerouting adds its own
clearance to a keep-out) with a window at a pad that already sits inside them.
``board_edge_clearance_mm=<n>`` forces it; ``0`` forces the unwalled route.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import ClassVar

import pytest

from kicad_mcp.autorouter.edge_keepout import (
    BAND_SAFETY_MM,
    board_edge_rule_mm,
    boundary_points_mm,
    edge_keepout_areas_from_dsn,
    pad_boxes_mm,
    resolve_edge_keepout,
    walled_route_is_better,
)

_RECT_DSN = """(pcb test
  (resolution um 10)
  (structure
    (boundary
      (path pcb 0  36000 0  0 0  0 -24000  36000 -24000  36000 0)
    )
    (layer F.Cu (type signal))
    (layer B.Cu (type signal))
  )
)"""

_POLY_DSN = _RECT_DSN.replace(
    "(path pcb 0  36000 0  0 0  0 -24000  36000 -24000  36000 0)",
    "(path pcb 0  36000 0  0 0  0 -24000  18000 -30000  36000 -24000  36000 0)")


def test_boundary_points_are_kicad_frame_mm():
    pts = boundary_points_mm(_RECT_DSN)
    assert pts[0] == (36.0, 0.0) and (0.0, 24.0) in pts, pts


def test_rect_outline_gives_four_bands_inside_it():
    ek = edge_keepout_areas_from_dsn(_RECT_DSN, 0.5, router_clearance_mm=0)
    assert ek["applied"], ek
    assert ek["outline_mm"] == (0.0, 0.0, 36.0, 24.0)
    names = sorted(a["name"] for a in ek["areas"])
    assert names == ["edge_clearance_bottom", "edge_clearance_left",
                     "edge_clearance_right", "edge_clearance_top"]
    top = next(a for a in ek["areas"] if a["name"].endswith("top"))
    ys = {y for _, y in top["polygon"]}
    assert ys == {0.0, 0.5}
    # every band lies inside the outline
    for a in ek["areas"]:
        for x, y in a["polygon"]:
            assert 0.0 <= x <= 36.0 and 0.0 <= y <= 24.0, (a["name"], x, y)


def test_polygon_outline_gets_its_band_too():
    """#491: this outline used to be reported and left alone; see
    ``test_edge_outline_491.py`` for the geometry."""
    ek = edge_keepout_areas_from_dsn(_POLY_DSN, 0.5)
    assert ek["applied"] and ek["areas"], ek["reason"]


def test_an_outline_that_crosses_itself_is_reported_not_guessed():
    dsn = _RECT_DSN.replace("36000 0  0 0  0 -24000  36000 -24000  36000 0",
                            "0 0  36000 -24000  30000 0  0 -20000  0 0")
    ek = edge_keepout_areas_from_dsn(dsn, 0.5)
    assert not ek["applied"] and not ek["areas"]
    assert "crosses itself" in ek["reason"]


def test_zero_or_missing_clearance_is_a_noop():
    assert edge_keepout_areas_from_dsn(_RECT_DSN, 0.0)["areas"] == []
    assert edge_keepout_areas_from_dsn("(pcb x)", 0.5)["areas"] == []


# --- SR-1981: the band the router needs is not the rule ----------------------

# What KiCad exports for a 2-layer board after the 5 um clearance pad: the
# boundary, a structure rule, and nothing about the edge.
_RULED_DSN = """(pcb test
  (parser (string_quote ") (space_in_quoted_tokens on))
  (resolution um 10)
  (unit um)
  (structure
    (layer F.Cu (type signal))
    (layer B.Cu (type signal))
    (boundary
      (path pcb 0  36000 -24000  0 -24000  0 0  36000 0  36000 -24000)
    )
    (rule
      (width 200)
      (clearance 155)
      (clearance 37.5 (type smd_smd))
    )
  )
  (placement
    (component "Conn:Edge_2"
      (place J1 %(jx)s -12000 front %(jrot)s (PN EDGE))
    )
    (component Device:R_0603
      (place R1 18000 -12000 front 0 (PN 10k))
    )
  )
  (library
    (image "Conn:Edge_2"
      (pin Rect[T]Pad_600x2000_um 1 0 -1500)
      (pin Rect[T]Pad_600x2000_um 2 0 1500)
    )
    (image Device:R_0603
      (pin Rect[T]Pad_800x950_um 1 -825 0)
      (pin Rect[T]Pad_800x950_um 2 825 0)
    )
    (padstack Rect[T]Pad_600x2000_um
      (shape (rect F.Cu -300 -1000 300 1000))
      (attach off)
    )
    (padstack Rect[T]Pad_800x950_um
      (shape (polygon F.Cu 0  -400 -475  400 -475  400 475  -400 475  -400 -475))
      (attach off)
    )
  )
)"""


def _ruled(jx_mm: float, jrot: int = 0) -> str:
    return _RULED_DSN % {"jx": round(jx_mm * 1000), "jrot": jrot}


def test_the_exported_dsn_says_nothing_about_the_edge_rule():
    """Cause (a). The only edge geometry in the DSN is the boundary, and the
    only distance the router is given is the net clearance — so 0.155 mm is
    what it keeps off the outline, against a rule of 0.5."""
    dsn = _ruled(30.0)
    assert "copper_edge" not in dsn and "edge_clearance" not in dsn
    ek = edge_keepout_areas_from_dsn(dsn, 0.5)
    assert ek["router_clearance_mm"] == pytest.approx(0.155)


def test_band_is_the_rule_minus_the_routers_own_clearance():
    """Freerouting enlarges a keep-out by the default clearance, so the wall
    plus that clearance must equal the rule — not the rule plus it (0.655)."""
    ek = edge_keepout_areas_from_dsn(_ruled(30.0), 0.5)
    assert ek["applied"] and len(ek["areas"]) == 4, ek
    assert ek["band_mm"] == pytest.approx(0.5 - 0.155 + BAND_SAFETY_MM)
    held_off = ek["band_mm"] + ek["router_clearance_mm"]
    assert 0.5 <= held_off <= 0.5 + 0.01, held_off
    right = next(a for a in ek["areas"] if a["name"].endswith("right"))
    assert sorted({x for x, _ in right["polygon"]}) == pytest.approx([36.0 - ek["band_mm"], 36.0])


def test_router_clearance_that_already_covers_the_rule_adds_no_wall():
    ek = edge_keepout_areas_from_dsn(_ruled(30.0), 0.15)
    assert not ek["applied"] and not ek["areas"]
    assert "already keeps copper" in ek["reason"]


def test_pad_boxes_are_the_boards_frame():
    """J1 at x=35.4 mm, pads 0.6 x 2.0 at local (0, ∓1.5): DSN y-up → KiCad
    y-down, and a 90° placement swaps the pad's extents."""
    boxes = {n: b for n, *b in pad_boxes_mm(_ruled(35.4))}
    assert boxes["J1-1"] == pytest.approx([35.1, 12.5, 35.7, 14.5])
    assert boxes["J1-2"] == pytest.approx([35.1, 9.5, 35.7, 11.5])
    assert boxes["R1-1"] == pytest.approx([16.775, 11.525, 17.575, 12.475])
    turned = {n: b for n, *b in pad_boxes_mm(_ruled(30.0, 90))}
    assert turned["J1-1"] == pytest.approx([30.5, 11.7, 32.5, 12.3])


def test_a_pad_inside_the_band_keeps_a_window():
    """An edge-mounted connector: pads 0.3 mm from the right edge. The right
    wall must not cover them (a keep-out over a pad makes the pin unroutable),
    and the other three sides are untouched."""
    ek = edge_keepout_areas_from_dsn(_ruled(35.4), 0.5)
    assert ek["spared_pads"] == ["J1-1", "J1-2"], ek
    right = [a for a in ek["areas"] if a["name"].endswith("right")]
    assert len(right) == 2, right                     # above and below the connector
    for name, _x0, y0, _x1, y1 in pad_boxes_mm(_ruled(35.4)):
        if not name.startswith("J1"):
            continue
        for a in right:
            ys = [y for _, y in a["polygon"]]
            # the wall stops a router clearance + a track short of the pad
            assert max(ys) <= y0 - 0.155 or min(ys) >= y1 + 0.155, (name, ys)
    assert sum(1 for a in ek["areas"] if not a["name"].endswith("right")) == 3


def test_a_pad_clear_of_the_band_changes_nothing():
    ek = edge_keepout_areas_from_dsn(_ruled(35.0), 0.5)   # pad edge 0.7 mm in
    assert ek["spared_pads"] == [] and len(ek["areas"]) == 4


def test_a_pad_exactly_at_the_rule_is_spared_not_walled_in():
    """A placer that snaps a pad to the 0.5 mm margin leaves it 5 µm inside
    band + clearance (the rounding allowance). It must read as "at the wall",
    which gets a window, not as a pad in violation against the keep-out."""
    ek = edge_keepout_areas_from_dsn(_ruled(35.2), 0.5)   # pad edge 0.5 mm in
    assert ek["spared_pads"] == ["J1-1", "J1-2"]


# --- SR-1981: which rule — the board's own ------------------------------------


def _project(tmp_path, design_settings=None, raw=None):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    if raw is not None:
        (tmp_path / "b.kicad_pro").write_text(raw)
    elif design_settings is not None:
        (tmp_path / "b.kicad_pro").write_text(
            json.dumps({"board": {"design_settings": design_settings}}))
    return pcb


def test_board_rule_is_read_off_the_project(tmp_path):
    pcb = _project(tmp_path, {"rules": {"min_copper_edge_clearance": 0.3}})
    assert board_edge_rule_mm(pcb) == (0.3, "project min_copper_edge_clearance")


@pytest.mark.parametrize("kind", ["missing", "garbage", "silent"])
def test_board_rule_falls_back_to_kicads_default(tmp_path, kind):
    """What kicad-cli DRC applies to a project that states no value: 0.5 mm."""
    pcb = _project(tmp_path, {"rules": {}} if kind == "silent" else None,
                   raw="{not json" if kind == "garbage" else None)
    mm, source = board_edge_rule_mm(pcb)
    assert mm == 0.5 and source.startswith("KiCad default"), (mm, source)


def test_a_board_that_does_not_grade_the_edge_gets_no_wall(tmp_path):
    pcb = _project(tmp_path, {"rules": {"min_copper_edge_clearance": 0.5},
                              "rule_severities": {"copper_edge_clearance": "ignore"}})
    assert board_edge_rule_mm(pcb)[0] is None
    areas, info = resolve_edge_keepout(pcb, _ruled(30.0), None)
    assert areas == [] and not info["applied"] and "ignore" in info["reason"]
    pcb = _project(tmp_path, {"rules": {"min_copper_edge_clearance": 0}})
    assert board_edge_rule_mm(pcb)[0] is None


def test_default_route_is_told_the_boards_own_rule(tmp_path):
    """The SR-1981 fix at the seam the orchestrator calls: no argument ⇒ the
    project's rule; a number ⇒ that number; 0 ⇒ the pre-SR-1981 DSN."""
    pcb = _project(tmp_path, {"rules": {"min_copper_edge_clearance": 0.4}})
    areas, info = resolve_edge_keepout(pcb, _ruled(30.0), None)
    assert info["applied"] and info["clearance_mm"] == 0.4
    assert info["source"] == "project min_copper_edge_clearance"
    assert info["band_mm"] == pytest.approx(0.4 - 0.155 + BAND_SAFETY_MM)
    assert len(areas) == info["n_areas"] == 4

    areas, info = resolve_edge_keepout(pcb, _ruled(30.0), 0.8)
    assert info["clearance_mm"] == 0.8 and info["source"] == "caller" and len(areas) == 4

    areas, info = resolve_edge_keepout(pcb, _ruled(30.0), 0)
    assert areas == [] and not info["applied"] and info["source"] == "caller"

    bare = tmp_path / "bare" / "b.kicad_pcb"           # no project beside it
    bare.parent.mkdir()
    bare.write_text("(kicad_pcb)")
    assert resolve_edge_keepout(bare, _ruled(30.0), None)[1]["clearance_mm"] == 0.5


def test_default_wall_reaches_the_dsn_freerouting_reads(tmp_path):
    """Through the real injection path: the augmented DSN carries the bands on
    every copper layer, at the exact width, and ``0`` leaves it untouched."""
    from kicad_mcp.autorouter import dsn as _dsn

    pcb = _project(tmp_path)                           # KiCad default, 0.5 mm
    dsn = tmp_path / "b.dsn"
    dsn.write_text(_ruled(30.0))
    areas, _ = resolve_edge_keepout(pcb, dsn.read_text(), None)
    _dsn.augment_dsn_file(dsn, keepout_areas=areas)
    text = dsn.read_text()
    assert text.count('(keepout "edge_clearance_') == 8, text      # 4 sides x 2 layers
    assert '(keepout "edge_clearance_right" (polygon F.Cu 0 35650 0 36000 0' in text, text

    untouched = tmp_path / "off.dsn"
    untouched.write_text(_ruled(30.0))
    areas, _ = resolve_edge_keepout(pcb, untouched.read_text(), 0)
    assert areas == [] and "keepout" not in untouched.read_text()


# --- SR-1981: the default is conditional --------------------------------------


def _graded(unconnected, by_type, ok=True, added=None):
    return {"ok": ok, "unconnected_after": unconnected, "drc_errors_by_type": dict(by_type),
            "drc_errors_added_by_type": dict(by_type if added is None else added)}


def test_walled_route_is_kept_only_when_strictly_better_and_short_free():
    edge2 = _graded(0, {"copper_edge_clearance": 2})
    assert walled_route_is_better(edge2, _graded(1, {}))[0]            # 2 -> 1
    assert not walled_route_is_better(edge2, _graded(2, {}))[0]        # a tie keeps main's route
    assert not walled_route_is_better(edge2, _graded(3, {}))[0]
    # SR-1981's tools_3 with the old band: fewer edge errors, Freerouting's own shorts.
    keep, why = walled_route_is_better(
        _graded(6, {"copper_edge_clearance": 9}),
        _graded(4, {"shorting_items": 6, "tracks_crossing": 1, "clearance": 1}))
    assert not keep and "shorting_items" in why
    assert not walled_route_is_better(edge2, _graded(0, {"tracks_crossing": 1}))[0]
    assert not walled_route_is_better(edge2, _graded(0, {}, ok=False))[0]
    assert not walled_route_is_better(edge2, {"ok": True})[0]          # ungraded


class _FakePass:
    """Stands in for ``_AutoroutePass``: records the edge value it was built
    with and what shipped, and returns a canned graded result per edge mode."""
    built: ClassVar[list] = []
    shipped: ClassVar[list] = []
    results: ClassVar[dict] = {}

    def __init__(self, pcb, backend, options, out_pcb, timeout_s, verify, xt, ko, edge_mm,
                 *rest, **kw):
        self.pcb, self.edge_mm, self.workdir, self.result = pcb, edge_mm, None, None
        self.dsn_path = None
        _FakePass.built.append(edge_mm)

    def prepare(self):
        return None

    def route(self):
        self.dsn_path = self.workdir / "b.dsn"
        self.dsn_path.write_text(_ruled(30.0))
        return None

    import_routed = prepare

    def cooperative_finish(self):
        pass

    isolation_gate = cooperative_finish
    neck_repair = cooperative_finish      # SR-2332

    def assemble(self):
        _, info = resolve_edge_keepout(self.pcb, self.dsn_path.read_text(), self.edge_mm)
        self.result = {"ok": True, "edge_keepout": info}

    def verify_drc(self):
        self.result.update(_FakePass.results["walled" if self.edge_mm else "unwalled"])

    def ship(self):
        _FakePass.shipped.append(self.edge_mm)


@pytest.fixture
def fake_route(monkeypatch, tmp_path):
    from kicad_mcp.autorouter import orchestrator

    _FakePass.built, _FakePass.shipped, _FakePass.results = [], [], {}
    monkeypatch.setattr(orchestrator, "_AutoroutePass", _FakePass)
    pcb = _project(tmp_path)                       # KiCad default rule, 0.5 mm

    def run(unwalled, walled=None, **kw):
        _FakePass.results = {"unwalled": unwalled, "walled": walled}
        return orchestrator.autoroute(pcb, backend=None, **kw)
    return run


def test_default_route_without_edge_errors_is_one_unwalled_route(fake_route):
    """The property the suite depends on: a board that comes back with no
    edge errors is routed once, with the wall off — main's DSN, main's cost."""
    out = fake_route(_graded(1, {}))
    assert _FakePass.built == [0] and _FakePass.shipped == [0]
    ek = out["edge_keepout"]
    assert ek["path"] == "unwalled" and not ek["applied"] and ek["walled_score"] is None
    assert ek["clearance_mm"] == 0.5 and ek["unwalled_score"]["total"] == 1
    # an edge error that was on the board BEFORE routing is not the route's
    out = fake_route(_graded(0, {"copper_edge_clearance": 1}, added={}))
    assert _FakePass.built[-1:] == [0] and out["edge_keepout"]["path"] == "unwalled"


def test_default_route_with_edge_errors_reroutes_walled_and_keeps_the_better(fake_route):
    out = fake_route(_graded(0, {"copper_edge_clearance": 5}), _graded(1, {}))
    assert _FakePass.built == [0, 0.5] and _FakePass.shipped == [0.5]
    ek = out["edge_keepout"]
    assert ek["path"] == "walled" and ek["applied"] and ek["band_mm"] == pytest.approx(0.35)
    assert ek["unwalled_score"]["total"] == 5 and ek["walled_score"]["total"] == 1
    assert out["unconnected_after"] == 1 and ek["unwalled_loops"] == 0


def test_a_cut_out_without_a_wall_is_still_said_when_the_walled_board_ships(
        fake_route, monkeypatch):
    bow_tie = ('    (keepout "" (polygon signal 0  10000 -10000  20000 -12000  20000 -10000'
               "  10000 -12000  10000 -10000))\n    (rule\n")
    monkeypatch.setitem(globals(), "_ruled", lambda w, was=_ruled: was(w).replace(
        "    (rule\n", bow_tie, 1))
    out = fake_route(_graded(0, {"copper_edge_clearance": 5}), _graded(1, {}))
    ek = out["edge_keepout"]
    assert ek["path"] == "walled" and ek["applied"] and ek["unwalled_loops"] == 1


@pytest.mark.parametrize("walled", [
    _graded(4, {"shorting_items": 6, "tracks_crossing": 1, "clearance": 1}),   # tools_3, old band
    _graded(2, {}),                                                            # a tie
    _graded(7, {}),
])
def test_default_route_keeps_the_unwalled_board_when_the_wall_does_not_pay(fake_route, walled):
    out = fake_route(_graded(0, {"copper_edge_clearance": 2}), walled)
    assert _FakePass.built == [0, 0.5] and _FakePass.shipped == [0]
    ek = out["edge_keepout"]
    assert ek["path"] == "unwalled (walled re-route not better)" and not ek["applied"]
    assert ek["unwalled_score"]["total"] == 2
    assert ek["walled_score"]["total"] == walled["unconnected_after"] + sum(
        walled["drc_errors_by_type"].values())
    assert out["drc_errors_by_type"] == {"copper_edge_clearance": 2}


def test_explicit_value_and_zero_are_single_routes(fake_route):
    out = fake_route(_graded(0, {"copper_edge_clearance": 2}), _graded(9, {}),
                     board_edge_clearance_mm=0.4)
    assert _FakePass.built == [0.4] and _FakePass.shipped == [0.4]
    assert out["edge_keepout"]["path"] == "forced" and out["edge_keepout"]["applied"]
    out = fake_route(_graded(0, {"copper_edge_clearance": 2}), _graded(0, {}),
                     board_edge_clearance_mm=0)
    assert _FakePass.built[-1:] == [0] and _FakePass.shipped[-1:] == [0]
    assert out["edge_keepout"]["path"] == "off"


def test_ungraded_default_route_does_not_try_the_wall(fake_route):
    out = fake_route({}, verify=False)
    assert _FakePass.built == [0]
    assert "verify=False" in out["edge_keepout"]["reason"]


# --- the measured defect, end to end ---------------------------------------

_HDR2 = "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"
EDGE_SPEC = {
    "board": {"layers": 2, "size_mm": [36.0, 24.0]},
    "parts": [
        {"ref": "J1", "value": "VIN", "footprint": _HDR2, "role": "connector",
         "edge": "left"},
        {"ref": "J2", "value": "VOUT", "footprint": _HDR2, "role": "connector",
         "edge": "right"},
        {"ref": "U1", "value": "TOYREG", "footprint": "SOIC-8"},
        {"ref": "C1", "value": "10u", "footprint": "0805", "decouples": "U1.1"},
        {"ref": "C2", "value": "10u", "footprint": "0805", "decouples": "U1.8"},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["J1", "1"], ["U1", "1"], ["C1", "1"]]},
        {"name": "VOUT", "nodes": [["U1", "8"], ["C2", "1"], ["J2", "1"]]},
        {"name": "GND", "nodes": [["J1", "2"], ["J2", "2"], ["U1", "4"], ["U1", "5"],
                                  ["C1", "2"], ["C2", "2"]]},
    ],
}


def _edge_errors(report: dict) -> list[str]:
    """The offending copper of every ``copper_edge_clearance`` error (the
    Edge.Cuts rectangle itself is listed as the other item of each pair)."""
    return [i.get("description", "") for v in report.get("violations", [])
            if v.get("severity") == "error" and v.get("type") == "copper_edge_clearance"
            for i in v.get("items", []) if "Edge.Cuts" not in i.get("description", "")]


# The poses the SR-1050-fixed placer produces for EDGE_SPEC (U1 thrown clear of
# the top-left cluster, both decaps re-snapped along the top edge). Locked
# here so the board is the same on every branch and every run: on it
# Freerouting lays three GND tracks inside the 0.5 mm band, deterministically
# (3/3 runs measured 2026-08-22), with the placement itself edge-clean.
LOCKS = [
    {"ref": "U1", "x_mm": 18.5, "y_mm": 5.5, "rotation_deg": 0.0, "lock": True},
    {"ref": "C1", "x_mm": 12.5, "y_mm": 1.5, "rotation_deg": 0.0, "lock": True},
    {"ref": "C2", "x_mm": 24.0, "y_mm": 1.5, "rotation_deg": 0.0, "lock": True},
]


def _pcm_224_jar() -> Path | None:
    """The KiCad PCM's Freerouting 2.2.4 jar, if this box has it."""
    from kicad_mcp.autorouter import freerouting as _fr
    for pattern in _fr._PLUGIN_JAR_GLOBS:
        hits = sorted(p for p in Path.home().glob(pattern) if p.name == "freerouting-2.2.4.jar")
        if hits:
            return hits[-1]
    return None


@pytest.mark.freerouting
@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
def test_edge_keepout_ring_clears_copper_edge_clearance(tmp_path):
    """Route the measured board unwalled, defaulted and walled. The unwalled arm
    (``board_edge_clearance_mm=0``) must REPRODUCE the defect (edge-band tracks
    on an edge-clean placement) — a gate whose bad arm passes is vacuous — and
    every board the wall logic ships must be edge-clean and fully routed.

    SR-2117: the BAD arm is pinned to Freerouting 2.2.4 (KiCad PCM's jar). On the
    pinned 2.5.0 the unwalled route stays out of the 0.5 mm band by itself — on
    this board and on ten lock variants probed 2026-10-30 (decaps 1.2-1.5 mm
    from an edge, corners, bottom, left, IC rotated): every variant was either
    edge-clean before and after routing, or already in the band before routing, so
    no cheap board makes 2.5.0 reproduce it. 2.2.4 still does, and the wall
    logic is jar-independent DSN work, so the defect arm runs on the jar that
    has the defect and is skipped where that jar is absent; the walled arm and
    the default arm run on the jar the backend ships with."""
    from kicad_mcp.authoring.project_builder import build_project
    from kicad_mcp.autorouter import FreeroutingJarBackend, autoroute
    from kicad_mcp.cli import KiCadCli

    backend = FreeroutingJarBackend()
    ok, why = backend.available()
    if not ok:
        pytest.skip(f"Freerouting unavailable: {why}")
    jar224 = _pcm_224_jar()
    if jar224 is None:
        pytest.skip("the defect arm needs KiCad PCM's freerouting-2.2.4.jar (SR-2117)")
    old = FreeroutingJarBackend(jar_path=jar224)
    ok, why = old.available()
    if not ok:
        pytest.skip(f"Freerouting 2.2.4 unavailable: {why}")
    (tmp_path / "edge").mkdir()
    (tmp_path / "edge" / "edge.constraints.json").write_text(
        json.dumps({"version": 1, "fixed": LOCKS}))
    # No default ground pour (#163): the defect is GND drawn as tracks along
    # the edge, and a board whose GND is a plane has no such tracks (#398).
    res = build_project(EDGE_SPEC, tmp_path / "edge", project_name="edge",
                        place_board=True, schematic=False, generate_pours=False)
    pcb = tmp_path / "edge" / "edge.kicad_pcb"
    assert pcb.exists(), res["files"]
    cli = KiCadCli()
    pre = cli.drc(pcb, report_path=pcb.with_suffix(".pre.drc.json"),
                  schematic_parity=False).report
    assert _edge_errors(pre) == [], f"placement itself is in the edge band: {_edge_errors(pre)}"

    def route(name, be, **kw):
        out_pcb = tmp_path / f"{name}.kicad_pcb"
        out = autoroute(pcb, be, options={"threads": 1, "passes": 25},
                        timeout_s=180, out_pcb=out_pcb, **kw)
        assert out.get("ok"), out
        rep = cli.drc(out_pcb, report_path=out_pcb.with_suffix(".drc.json"),
                      schematic_parity=False).report
        return out, rep

    def shipped_clean(rep):
        assert _edge_errors(rep) == [], json.dumps(_edge_errors(rep), indent=1)
        assert not rep.get("unconnected_items"), rep.get("unconnected_items")

    # 1. BAD arm (2.2.4, unwalled): the defect is there.
    out, rep = route("plain_224", old, board_edge_clearance_mm=0)
    assert not out["edge_keepout"]["applied"], out["edge_keepout"]
    assert _edge_errors(rep), (
        "Freerouting 2.2.4's unwalled route no longer enters the edge band — "
        "re-measure; the defect this guards may be gone")

    # 2. SR-1981 on the jar with the defect: the DEFAULT route sees those errors
    # and ships a better board — since SR-2071 the unwalled board with the
    # offending copper nudged off the edge when that leaves it clean, else the
    # walled re-route.
    out, rep = route("ring_224", old)
    ek = out["edge_keepout"]
    assert ek["path"] in ("walled", "unwalled+nudged") and ek["clearance_mm"] == 0.5, ek
    assert ek["source"].startswith(("KiCad default", "project")), ek
    if ek["path"] == "walled":
        assert ek["applied"], ek
    shipped_score = ek["walled_score"] if ek["path"] == "walled" else ek["nudged_score"]
    assert shipped_score["total"] < ek["unwalled_score"]["total"], ek
    shipped_clean(rep)

    # 3. The wall itself on the shipped jar: forced, applied, clean, routed.
    out, rep = route("walled", backend, board_edge_clearance_mm=0.5)
    ek = out["edge_keepout"]
    assert ek["path"] == "forced" and ek["applied"], ek
    shipped_clean(rep)

    # 4. The default on the shipped jar: whichever path it takes, the board
    # it ships is edge-clean and fully routed.
    out, rep = route("ring", backend)
    assert out["edge_keepout"]["clearance_mm"] == 0.5, out["edge_keepout"]
    shipped_clean(rep)


# --- SR-1981: the board the defect was found on --------------------------------

_ORACLE = (Path(__file__).resolve().parents[2]
           / "experiments" / "placement_oracle_1883" / "data")


def _errors(report: dict, *kinds: str) -> list[str]:
    return [v.get("description", "") for v in report.get("violations", [])
            if v.get("severity") == "error" and v.get("type") in kinds]


@pytest.mark.freerouting
@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
@pytest.mark.skipif(not (_ORACLE / "arms" / "tools_3" / "final.place.json").exists(),
                    reason="experiments/placement_oracle_1883 data not in this checkout")
def test_rp2040_agent_placement_routes_edge_clean_without_shorts(tmp_path):
    """SR-1981's own board: rp2040_min as agent ``tools_3`` placed it (40 parts,
    2 layers, USB-C on the right edge, headers 2 mm in from top and bottom).

    Unwalled, Freerouting leaves 2 ``copper_edge_clearance`` errors (a GND via
    0.36 mm from the right edge). With the SR-1051 full-rule band it instead came
    back with CC1 shorted to USB_CONN_DM. The wall at its exact width must be
    clean of both, and the default route must see the edge errors, try the
    wall, and ship a board no worse than the unwalled one and free of shorts.
    Freerouting only — the KRT finish is not what is under test."""
    from kicad_mcp.authoring import build_project
    from kicad_mcp.autorouter import FreeroutingJarBackend, autoroute
    from kicad_mcp.cli import KiCadCli

    backend = FreeroutingJarBackend()
    ok, why = backend.available()
    if not ok:
        pytest.skip(f"Freerouting unavailable: {why}")
    spec = json.loads((_ORACLE / "rp2040_min.spec.json").read_text())
    place = json.loads((_ORACLE / "arms" / "tools_3" / "final.place.json").read_text())
    spec.setdefault("board", {})["size_mm"] = list(place["board_mm"])
    out_dir = tmp_path / "rp"
    out_dir.mkdir()
    (out_dir / "rp.constraints.json").write_text(json.dumps({
        "version": 1,
        "fixed": [{"ref": r, "x_mm": float(x), "y_mm": float(y),
                   "rotation_deg": float(rot), "lock": True}
                  for r, (x, y, rot) in place["parts"].items()]}))
    build_project(spec, out_dir, project_name="rp", schematic=False, place_board=True,
                  place_intent=False, generate_pours=True)
    pcb = out_dir / "rp.kicad_pcb"
    cli = KiCadCli()

    def route(name, **kw):
        target = out_dir / f"{name}.kicad_pcb"
        shutil.copy(pcb.with_suffix(".kicad_pro"), target.with_suffix(".kicad_pro"))
        res = autoroute(pcb, backend, timeout_s=900, out_pcb=target, **kw)
        assert res.get("ok"), res
        rep = cli.drc(target, report_path=target.with_suffix(".drc.json"),
                      schematic_parity=False).report
        return res, rep

    # Forced: the wall itself, at the exact width, is clean of both defects.
    res, rep = route("walled", board_edge_clearance_mm=0.5)
    ek = res["edge_keepout"]
    assert ek["path"] == "forced" and ek["applied"] and ek["spared_pads"] == [], ek
    assert ek["band_mm"] == pytest.approx(0.35)
    assert _errors(rep, "copper_edge_clearance") == []
    assert _errors(rep, "shorting_items", "tracks_crossing") == []

    # Default: whichever board ships, it is never worse than the unwalled one
    # and never carries shorts; the result says which path was taken and why.
    # SR-2071: the two edge errors are one GND via and its stub; the nudge moves
    # them off the edge, so whichever board ships is now EDGE-CLEAN too (the
    # tie that used to ship them is gone) and strictly better than unwalled.
    res, rep = route("default")
    ek = res["edge_keepout"]
    if ek["path"] == "unwalled":
        # SR-2117: on Freerouting 2.5.0 the unwalled route stays out of the band
        # by itself (measured 2026-10-30), so there is nothing to wall or nudge.
        # The contract is unchanged: the board that ships is edge-clean and
        # short-free. The 2.2.4 path below still holds the rest.
        assert "added no copper_edge_clearance" in (ek["reason"] or ""), ek
        assert _errors(rep, "copper_edge_clearance") == []
        assert _errors(rep, "shorting_items", "tracks_crossing") == []
        return
    assert ek["path"] in ("walled", "unwalled+nudged",
                          "unwalled+nudged (walled re-route not better)"), ek
    assert ek["unwalled_score"]["by_type"].get("copper_edge_clearance"), (
        f"the unwalled route no longer enters the edge band — re-measure: {ek}")
    assert ek["nudge"]["adopted"] and ek["nudge"]["moved"], ek
    if ek["path"] != "unwalled+nudged":
        assert ek["walled_score"], ek
    assert _errors(rep, "shorting_items", "tracks_crossing") == []
    assert _errors(rep, "copper_edge_clearance") == []
    shipped = len(rep.get("unconnected_items") or []) + len(
        [v for v in rep.get("violations", []) if v.get("severity") == "error"])
    assert shipped < ek["unwalled_score"]["total"], (shipped, ek)

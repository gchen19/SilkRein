"""#999: a guided corridor at bends, at the board's own rules, and with the real routers."""
from __future__ import annotations

import json
import shutil
from itertools import pairwise
from pathlib import Path

import pytest
from silkrein.core.analysis.pdn_parse import _parse_pcb
from silkrein.route.autorouter.guide_rules import guide_rules
from silkrein.route.autorouter.hard_corridor import (
    check_corridor_compliance,
    compile_hard_corridor,
    pad_fit_width_mm,
)
from silkrein.server.tools import routing
from silkrein.server.tools.routing_guide import route_guide, route_in_corridor

STRAIGHT = [(10, 10), (22, 10)]
BEND_90 = [(10, 10), (16, 10), (16, 16)]
BEND_45 = [(10, 10), (16, 10), (21, 15)]
SLANTED = [(10, 10), (22, 14)]


def _pad(ref: str, at, net: int, name: str, size=(0.3, 0.3), angle: float = 0.0) -> str:
    return (f'(footprint "t:P" (layer "F.Cu") (at {at[0]} {at[1]} {angle}) '
            f'(property "Reference" "{ref}" (at 0 0) (layer "F.Fab")) '
            f'(pad "1" smd rect (at 0 0 {angle}) (size {size[0]} {size[1]}) (layers "F.Cu") '
            f'(net {net} "{name}")))\n')


def _board(tmp_path: Path, copper: str, *, default=(0.2, 0.15), power=(0.8, 0.2)) -> Path:
    """A 40 x 40 mm board; ``PWR`` is in the class ``Power``, ``SIG`` in ``Default``."""
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text(
        '(kicad_pcb (version 20241229) (generator "pcbnew")\n'
        '(general (thickness 1.6)) (paper "A4")\n'
        '(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (1 "F.Mask" user) (3 "B.Mask" user) '
        '(25 "Edge.Cuts" user) (35 "F.Fab" user))\n'
        '(net 0 "")\n(net 1 "SIG")\n(net 2 "PWR")\n'
        '(gr_rect (start 0 0) (end 40 40) (stroke (width 0.1) (type default)) (fill no) '
        '(layer "Edge.Cuts"))\n' + copper + ")\n", encoding="utf-8")
    base = {"via_diameter": 0.6, "via_drill": 0.3}
    pcb.with_suffix(".kicad_pro").write_text(json.dumps({
        "board": {"design_settings": {"rules": {"min_track_width": 0.127, "min_clearance": 0.1}}},
        "net_settings": {
            "classes": [{"name": name, "track_width": rule[0], "clearance": rule[1], **base}
                        for name, rule in (("Default", default), ("Power", power))],
            "netclass_patterns": [{"netclass": "Power", "pattern": "PWR"}]}}), encoding="utf-8")
    return pcb


def _segment(a, b, width: float) -> str:
    return (f'(segment (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width {width}) '
            '(layer "F.Cu") (net 1))\n')


# --- the compliance check -----------------------------------------------------------------

@pytest.mark.parametrize("guide", [[(10, 10), (16, 10), (22, 10)], BEND_90, BEND_45])
def test_a_track_down_the_middle_of_the_guide_is_inside(tmp_path, guide):
    intent, _ = compile_hard_corridor(guide, nets=("SIG",))
    pcb = _board(tmp_path, "".join(_segment(a, b, 0.2) for a, b in pairwise(guide)))
    got = check_corridor_compliance(pcb, [c.polygon_mm for c in intent.corridors], ("SIG",))
    assert got["status"] == "pass", got["items"]


def test_one_straight_track_over_an_inner_waypoint_is_inside(tmp_path):
    intent, _ = compile_hard_corridor([(10, 10), (16, 10), (22, 10)], nets=("SIG",))
    pcb = _board(tmp_path, _segment((10, 10), (22, 10), 0.2))
    got = check_corridor_compliance(pcb, [c.polygon_mm for c in intent.corridors], ("SIG",))
    assert got["status"] == "pass", got["items"]


@pytest.mark.parametrize(("cut", "status"), [(0.6, "pass"), (0.5, "findings")])
def test_a_wide_track_cutting_the_inside_of_a_bend(tmp_path, cut, status):
    """The corridor's inner corner is at (15.3, 10.7); a 45-degree track ``cut`` mm away
    from it is inside when ``cut`` is at least half its 1.0 mm width."""
    intent, _ = compile_hard_corridor(BEND_90, nets=("SIG",), width_mm=1.4)
    reach = (cut + (0.001 if status == "pass" else -0.001)) * 2 ** 0.5
    cx, cy = 15.3 + reach / 2, 10.7 - reach / 2
    pcb = _board(tmp_path, _segment((cx - 0.05, cy - 0.05), (cx + 0.05, cy + 0.05), 1.0))
    got = check_corridor_compliance(pcb, [c.polygon_mm for c in intent.corridors], ("SIG",))
    assert got["status"] == status


# --- the rules a guide is routed at -------------------------------------------------------

def test_the_rules_come_from_the_class_of_the_net(tmp_path):
    pcb = _board(tmp_path, _pad("A1", (10, 10), 2, "PWR") + _pad("A2", (10, 12), 1, "SIG"))
    got = guide_rules(pcb, ["/PWR"])
    assert (got.track_mm, got.clearance_mm, got.nets) == (0.8, 0.2, ("PWR",))
    assert got.net_classes == () and set(got.source.values()) == {"net class"}
    both = guide_rules(pcb, ["PWR", "SIG"])
    assert (both.track_mm, both.clearance_mm) == (0.8, 0.2)


def test_a_figure_the_caller_names_is_a_net_class_of_the_intent(tmp_path):
    pcb = _board(tmp_path, _pad("A1", (10, 10), 2, "PWR") + _pad("A2", (10, 12), 1, "SIG"))
    got = guide_rules(pcb, ["PWR", "SIG"], track_mm=0.4)
    assert (got.track_mm, got.clearance_mm) == (0.4, 0.2)
    assert [(c.nets, c.track_width_mm, c.clearance_mm, c.via_diameter_mm)
            for c in got.net_classes] == [(("PWR",), 0.4, 0.2, 0.6), (("SIG",), 0.4, 0.15, 0.6)]
    with pytest.raises(ValueError, match="track_mm must be positive"):
        guide_rules(pcb, ["SIG"], track_mm=0)


def test_a_larger_default_clearance_sizes_the_corridor(tmp_path):
    pcb = _board(tmp_path, _pad("A1", (10, 10), 2, "PWR"), default=(0.2, 0.3))
    got = guide_rules(pcb, ["PWR"])
    assert (got.clearance_mm, got.wall_clearance_mm) == (0.2, 0.3)


def test_a_board_without_a_project_falls_back(tmp_path):
    got = guide_rules(tmp_path / "none.kicad_pcb", ["SIG"])
    assert (got.track_mm, got.clearance_mm) == (0.2, 0.15)
    assert set(got.source.values()) == {"fallback"}


def test_a_turned_pad_is_measured_as_kicad_draws_it(tmp_path):
    """KiCad turns a pad counter-clockwise on a y-down board: at 45 degrees the long side
    runs up to the right, across a guide that runs down to the right."""
    pcb = _board(tmp_path, _pad("A1", (10, 10), 1, "SIG", size=(1.6, 0.4), angle=45))
    across = pad_fit_width_mm(pcb, [(10, 10), (16, 16)], ("SIG",))
    along = pad_fit_width_mm(pcb, [(10, 10), (16, 4)], ("SIG",))
    assert across == pytest.approx(1.7) and along == pytest.approx(0.5)


def test_a_slanted_guide_names_one_the_router_can_follow():
    _intent, report = compile_hard_corridor(SLANTED, nets=("SIG",))
    assert report["eight_way_waypoints"] == [[10, 10], [18, 10], [22, 14]]
    assert "45 degrees" in report["warning"]
    for guide in (STRAIGHT, BEND_90, BEND_45):
        assert "warning" not in compile_hard_corridor(guide, nets=("SIG",))[1]


# --- the real routers ---------------------------------------------------------------------

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")


def _tracks(result: dict) -> dict[str, set[float]]:
    pcb = _parse_pcb(result["pcb_out"])
    widths: dict[str, set[float]] = {}
    for track in pcb["tracks"]:
        widths.setdefault(pcb["net_names"][track.net_id], set()).add(track.width_mm)
    return widths


def _need_freerouting() -> None:
    from kicad_mcp.autorouter import FreeroutingJarBackend
    ok, why = FreeroutingJarBackend().available()
    if not ok:
        pytest.skip(f"Freerouting unavailable: {why}")


@pytest.mark.freerouting
@needs_cli
@pytest.mark.parametrize(("guide", "net", "asked", "laid"), [
    (STRAIGHT, "SIG", {}, 0.2),
    (BEND_90, "SIG", {}, 0.2),
    (BEND_45, "SIG", {}, 0.2),
    (BEND_90, "PWR", {}, 0.8),
    (BEND_90, "SIG", {"track_mm": 0.4, "clearance_mm": 0.2}, 0.4),
    ([(10, 10), (18, 10), (22, 14)], "SIG", {}, 0.2),
])
def test_route_in_corridor_lays_the_asked_width_inside(tmp_path, guide, net, asked, laid):
    """At the default corridor width. The last guide is ``SLANTED`` as the tool redraws it."""
    _need_freerouting()
    number = {"SIG": 1, "PWR": 2}[net]
    pcb = _board(tmp_path, _pad("A1", guide[0], number, net) + _pad("A2", guide[-1], number, net))
    before = pcb.read_bytes()
    got = route_in_corridor(str(pcb), guide, [net], out_pcb=str(tmp_path / "r.kicad_pcb"),
                            timeout_s=120, **asked)
    assert got["unconnected_after"] == 0 and got["corridor_check"]["status"] == "pass", got
    assert _tracks(got) == {net: {laid}}
    assert pcb.read_bytes() == before


@pytest.mark.freerouting
@needs_cli
def test_route_in_corridor_away_from_the_pads_lays_nothing(tmp_path):
    """The control: with the pads outside, the walls hold and the net stays open."""
    _need_freerouting()
    pcb = _board(tmp_path, _pad("A1", (10, 30), 1, "SIG") + _pad("A2", (22, 30), 1, "SIG"))
    got = route_in_corridor(str(pcb), STRAIGHT, ["SIG"], out_pcb=str(tmp_path / "r.kicad_pcb"),
                            timeout_s=120)
    assert got["unconnected_after"] == 1 and _tracks(got) == {}
    assert len(got["hard_corridor"]["pads_outside_corridor"]) == 2


@pytest.mark.freerouting
@needs_cli
def test_route_guide_keeps_another_net_out_of_the_reserved_strip(tmp_path):
    """KRT charges ``PWR`` to enter the strip reserved for ``SIG``, so it goes round."""
    from silkrein.route.autorouter.routability_backend import KiCadRoutingToolsBackend
    ok, why = KiCadRoutingToolsBackend().available()
    if not ok:
        pytest.skip(f"KRT unavailable: {why}")
    pcb = _board(tmp_path, _pad("A1", (10, 10), 2, "PWR") + _pad("A2", (22, 10), 2, "PWR"),
                 power=(0.2, 0.15))
    crossed = {}
    for owner in ("PWR", "SIG"):
        got = route_guide(str(pcb), [(16, 7), (16, 13)], [owner], width_mm=2.0, cost=50.0,
                          out_pcb=str(tmp_path / f"{owner}.kicad_pcb"), timeout_s=120)
        assert got["unconnected_after"] == 0, got
        crossed[owner] = any(min(t.start[0], t.end[0]) < 16 < max(t.start[0], t.end[0])
                             and 7 < t.start[1] < 13 and 7 < t.end[1] < 13
                             for t in _parse_pcb(got["pcb_out"])["tracks"])
    assert crossed == {"PWR": True, "SIG": False}


def test_the_tools_pass_the_named_figures_to_the_router(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(routing, "route_with_intent",
                        lambda _pcb, intent, **_kw: seen.append(intent) or {"ok": True})
    pcb = _board(tmp_path, _pad("A1", (10, 10), 1, "SIG"))
    route_in_corridor(str(pcb), STRAIGHT, ["SIG"])
    route_in_corridor(str(pcb), STRAIGHT, ["SIG"], track_mm=0.4)
    route_guide(str(pcb), STRAIGHT, ["SIG"], track_mm=0.4)
    widths = [[c["track_width_mm"] for c in i.get("net_classes") or []] for i in seen]
    assert widths == [[], [0.4], [0.4]]

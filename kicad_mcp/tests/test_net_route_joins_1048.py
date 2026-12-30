"""#1048 — a route is joined wherever its copper overlaps, as KiCad joins it.

``net_route_path`` joined two items only where an anchor of one (a track end, a pad or via
centre) lay in the other, and took a round pad for its rectangle. A finished net whose
tracks meet by their round ends read "not connected", and a track that ends at the corner
a round pad has not read as a route.
"""
from __future__ import annotations

import shutil

import pytest
from silkrein.core.analysis.net_route_path import RoutePath, _Net, net_route_path
from silkrein.core.analysis.pdn_parse import _parse_pcb
from silkrein.core.cli import KiCadCli

from tests.util import copper_cases_989 as cases
from tests.util.copper_cases_989 import THT, UNUSED, pad, part, track, via

needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")

#: What a route does not follow: a pour (it has no length), a jumper, a drawing. And copper
#: of another net, which is not the net's.
_OTHER = ("(zone ", "(gr_", "jumper", cases.OTHER)
#: ``test_copper_pieces_989`` holds the count of each of these against a live KiCad.
SAME = [n for n, (items, want) in cases.CASES.items()
        if want is not None and not any(word in items for word in _OTHER)]


def _pieces(pcb: dict, net_id: int) -> int:
    net = _Net(pcb, net_id, ())
    nodes = ([("pad", i) for i in range(len(net.pads))] + [ln.cuts[0][1] for ln in net.lines]
             + [("via", i, span[0]) for i, span in enumerate(net.via_layers)])
    return len({net.sets.root(n) for n in nodes})


@pytest.fixture(scope="module")
def sheet(tmp_path_factory) -> dict:
    return _parse_pcb(cases.write(tmp_path_factory.mktemp("cases") / "cases.kicad_pcb"))


@pytest.mark.parametrize("name", SAME)
def test_a_net_is_in_as_many_pieces_as_kicad_says(sheet, name):
    (net_id,) = (i for i, n in sheet["net_names"].items() if n == name)
    assert _pieces(sheet, net_id) == cases.CASES[name][1]


# --- the route through such a joint ------------------------------------------------------

ENDS = part(pad(0, 0), ref="A") + part(pad(10, 0), ref="B")
ROUND = part(pad(0, 0), ref="A") + part(pad(10, 0, 2, 2, "circle"), ref="B")
#: name -> (items, the length of the route or None where the net is open)
ROUTES = {
    "tracks that meet by their round ends": (
        ENDS + track(0, 0, 5, 0) + track(5.15, 0, 10, 0), 10.0),
    "tracks whose round ends are apart": (
        ENDS + track(0, 0, 5, 0) + track(5.25, 0, 10, 0), None),
    "round ends that meet past a corner": (
        ENDS + track(0, 0, 5, 0) + track(5.1, 0.1, 10, 0.1), 5 + 0.02 ** 0.5 + 4.9 + 0.1),
    "a track that runs over the edge of a pad": (
        ENDS + part(pad(5, 0.55), ref="C") + track(0, 0, 10, 0), 10.0),
    "a track that stops at the edge of a pad": (
        ENDS + track(0.55, 0, 9.45, 0), 10.0),
    "a track that runs past the ring of a via, and one from it": (
        ENDS + track(0, 0, 5, 0) + via(5.35, 0) + track(5.35, 0, 10, 0, layer="B.Cu")
        + via(10, 0), 10 + 2 * 1.6),
    "a track to the corner a round pad has not": (
        ROUND + track(0, 0, 9.2, 0.8), None),
    "a track to the edge of the round pad": (
        ROUND + track(0, 0, 9.2, 0), 10.0),
    "a land that KiCad may have taken off": (
        part(pad(0, 0, **THT), ref="A") + part(pad(10, 0, 2, 2, more=UNUSED, **THT), ref="B")
        + track(0, 0, 8.95, 0, layer="In1.Cu"), None),
}


@pytest.fixture(scope="module")
def routes(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(cases, "CASES", ROUTES)
        return cases.write(tmp_path_factory.mktemp("routes") / "routes.kicad_pcb")


@pytest.mark.parametrize("name", ROUTES)
def test_the_length_of_a_route_with_such_a_joint(routes, name):
    pcb = _parse_pcb(routes)
    (net_id,) = (i for i, n in pcb["net_names"].items() if n == name)
    path, want = net_route_path(pcb, net_id), ROUTES[name][1]
    if want is None:
        assert isinstance(path, str) and "not connected" in path
        return
    assert isinstance(path, RoutePath), path
    assert path.length_mm == pytest.approx(want, abs=1e-6)
    assert set(path.pads) == {"A.1", "B.1"} and path.loose_mm == 0.0


@needs_kicad
def test_kicad_says_the_same_nets_are_open(routes):
    report = KiCadCli().drc(routes, report_path=routes.with_suffix(".drc.json"),
                            schematic_parity=False).report
    said = " ".join(i["description"] for e in report["unconnected_items"] for i in e["items"])
    assert {n for n in ROUTES if f"[{n}]" in said} == {
        n for n, (_items, mm) in ROUTES.items() if mm is None}

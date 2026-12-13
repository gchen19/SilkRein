"""SR-249 — different-net track sharing (net-merge at the netlister).

The per-net routers are net-LOCAL, so parallel nets between the same two pin
columns generate IDENTICAL channel candidates and stack their runs on ONE
track. Measured against kicad-cli 10.0.0 (ground-truth probe, 2026-07-14):
the netlister FUSES two different-net wires when they share an exact vertex,
when one lies collinear FULLY INSIDE the other's span, or when a junction dot
sits on a touch point — interf_u shipped 173→171 nets exactly this way.
Partial collinear overlap / junction-less perpendicular T do NOT fuse (yet)
but read as bonded and are one hygiene-split from merging — banned alike.

Toy-fixture-gated per ``feedback_toy_problems_for_schematic``: two tall
connectors + parallel point-to-point nets reproduce the shared-track pick;
held-out boards stay report-only (``tests/datasets/held_out/README.md``).
"""
from __future__ import annotations

import itertools

import pytest

from kicad_mcp.authoring.sch_gd.layer1_geometry.routing import (
    _seg_touches,
    resolve_inter_net_crossings,
    route_off_foreign_tracks,
    segments_touch_foreign,
    _RoutedHop,
)

# ---------------------------------------------------------------------------
# unit: the touch predicate (the netlister-semantics contract)
# ---------------------------------------------------------------------------

def test_touch_collinear_partial_overlap():
    assert _seg_touches((0, 0), (10, 0), (5, 0), (15, 0))


def test_touch_collinear_containment():
    assert _seg_touches((3, 0), (7, 0), (0, 0), (10, 0))


def test_touch_shared_vertex_end_to_end():
    # The interf_u merge class: two runs stacked end-to-end on one track.
    assert _seg_touches((0, 0), (5, 0), (5, 0), (10, 0))


def test_touch_vertex_on_interior_perpendicular_T():
    assert _seg_touches((5, -3), (5, 0), (0, 0), (10, 0))
    # ...and the mirrored direction (foreign vertex on my interior).
    assert _seg_touches((0, 0), (10, 0), (5, 0), (5, -3))


def test_no_touch_proper_X_crossing():
    # An interior X-crossing does NOT connect (SOFT class, resolver-handled).
    assert not _seg_touches((5, -5), (5, 5), (0, 0), (10, 0))


def test_no_touch_parallel_separate_tracks():
    assert not _seg_touches((0, 0), (10, 0), (0, 2.54), (10, 2.54))


def test_segments_touch_foreign_same_net_exempt():
    fs = [((0.0, 0.0), (10.0, 0.0), "A")]
    assert segments_touch_foreign([(5.0, 0.0), (5.0, 5.0)], fs, net="B")
    assert not segments_touch_foreign([(5.0, 0.0), (5.0, 5.0)], fs, net="A")


# ---------------------------------------------------------------------------
# unit: the nudge reroute (next free track)
# ---------------------------------------------------------------------------

def test_route_off_foreign_tracks_nudges_to_free_track():
    # A foreign run occupies the MIDDLE of the straight a->b track (the pins
    # themselves are free) -> the nudge detours onto an adjacent free track.
    a, b = (0.0, 0.0), (0.0, 20.0)
    foreign = [((0.0, 5.0), (0.0, 15.0), "OTHER")]
    pts = route_off_foreign_tracks(a, b, [], foreign, "ME")
    assert pts is not None
    assert not segments_touch_foreign(pts, foreign, net="ME")
    assert pts[0] == a and pts[-1] == b


def test_route_off_foreign_tracks_none_when_endpoint_occupied():
    # The foreign run passes THROUGH both endpoints (a foreign wire on the pin
    # line): no reroute can help — every candidate starts/ends on the foreign
    # track -> None (the caller label-falls-back).
    a, b = (0.0, 0.0), (0.0, 20.0)
    foreign = [((0.0, -5.0), (0.0, 25.0), "OTHER")]
    assert route_off_foreign_tracks(a, b, [], foreign, "ME") is None


def test_route_off_foreign_tracks_none_when_walled_in():
    # Every escape is blocked by obstacles; the straight track's middle is
    # foreign-occupied -> no touch-free clear route exists.
    a, b = (0.0, 0.0), (0.0, 20.0)
    foreign = [((0.0, 5.0), (0.0, 15.0), "OTHER")]
    walls = [(-60.0, -30.0, -0.1, 50.0), (0.1, -30.0, 60.0, 50.0)]
    assert route_off_foreign_tracks(a, b, walls, foreign, "ME") is None


# ---------------------------------------------------------------------------
# unit: the crossing resolver can't trade a crossing for a touch
# ---------------------------------------------------------------------------

def test_resolver_flip_never_lands_on_foreign_track():
    # A crosses B; the only elbow flip that uncrosses A would stack it
    # collinear on C's track -> the geometry-only resolver must refuse.
    hop_a = _RoutedHop(net="A", points=[(0.0, 0.0), (10.0, 0.0), (10.0, 10.0)],
                       obstacles=[])
    hop_b = _RoutedHop(net="B", points=[(5.0, -5.0), (5.0, 5.0)], obstacles=[])
    # C occupies the VH alternative (vertical at x=0 then horizontal at y=10).
    hop_c = _RoutedHop(net="C", points=[(0.0, 2.0), (0.0, 8.0)], obstacles=[])
    hops = [hop_a, hop_b, hop_c]
    _, before, after = resolve_inter_net_crossings(hops)
    for h1, h2 in itertools.combinations(hops, 2):
        if h1.net == h2.net:
            continue
        fs = [(p, q, h2.net) for p, q in zip(h2.points, h2.points[1:])]
        assert not segments_touch_foreign(h1.points, fs, net=h1.net), (
            f"flip landed {h1.net} touching {h2.net}")


# ---------------------------------------------------------------------------
# e2e toy: two tall connectors, parallel point-to-point nets
# ---------------------------------------------------------------------------

def _toy_spec(n_nets=6, pins=8, reverse=False):
    order = list(range(1, n_nets + 1))
    if reverse:
        order = order[::-1]
    return {
        "parts": [
            {"ref": "P1", "value": "CONN_A",
             "symbol": f"Connector_Generic:Conn_01x{pins:02d}",
             "footprint": "PinHeader"},
            {"ref": "U1", "value": "CONN_B",
             "symbol": f"Connector_Generic:Conn_01x{pins:02d}",
             "footprint": "PinHeader"},
        ],
        "nets": [
            {"name": f"SIG{k}",
             "nodes": [["P1", str(k)], ["U1", str(order[k - 1])]]}
            for k in range(1, n_nets + 1)
        ],
    }


def _diffnet_touches(geometry):
    ws = geometry.wires
    out = []
    for i, j in itertools.combinations(range(len(ws)), 2):
        w1, w2 = ws[i], ws[j]
        if w1.net == w2.net:
            continue
        if _seg_touches(w1.a, w1.b, w2.a, w2.b):
            out.append((w1.net, (w1.a, w1.b), w2.net, (w2.a, w2.b)))
    return out


@pytest.mark.parametrize("reverse", [False, True], ids=["straight", "reversed"])
def test_toy_emit_has_no_diffnet_wire_touch(reverse):
    """The shipped geometry carries ZERO different-net wire touches — the
    invariant that makes a netlister merge impossible by construction."""
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    res = _run_once(_toy_spec(6, reverse=reverse))
    touches = _diffnet_touches(res.geometry)
    assert touches == [], f"different-net wire touches shipped: {touches}"


def test_toy_negative_control_ban_off_touches(monkeypatch):
    """With the ban neutralized the toy DOES stack different-net runs on a
    shared track — proves the fixture still triggers the SR-249 mechanism."""
    from kicad_mcp.authoring.sch_gd import glue as G
    from tests.util.rebind import rebind_everywhere

    # SR-1669: the router lives in glue_stages_wire now; patch every binding.
    patched = rebind_everywhere(monkeypatch, G, "segments_touch_foreign",
                                lambda *a, **k: False)
    assert G.__name__ + "_stages_wire" in patched, patched
    res = G._run_once(_toy_spec(6))
    assert len(_diffnet_touches(res.geometry)) >= 1


def test_toy_netlist_partition_preserved():
    """kicad-cli netlist == spec partition on the toy (the authoritative
    no-merge oracle — the in-process tier can't see collinear fusion)."""
    import json
    import tempfile
    from pathlib import Path

    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.verification import netlist as N

    spec = _toy_spec(6)
    run = _run_once(spec)
    out = Path(tempfile.mkdtemp(prefix="track_touch_"))
    nl, meta = N.emitted_netlist_kicadcli(run, out, "toy", with_pro=True)
    assert meta["raw_net_count"] > 0
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, f"toy netlist != spec partition\n{json.dumps(diff, indent=2)}"


# ---------------------------------------------------------------------------
# SR-271: the connectivity-repair pass (the kit crystal⊕VDDPLL merge producer)
# ---------------------------------------------------------------------------
#
# _repair_floating_pins used to accept ANY route ("connectivity wins"), so a
# repair wire could thread a different-net elbow vertex; the serializer's
# junction pass then bonds them (kit: 278→277 nets). Now: a repair route must
# be obstacle-clear AND touch-free vs different-net geometry (template-name
# aware), else the stray pin is connected BY NAME (label fallback).

from types import SimpleNamespace

from kicad_mcp.authoring.sch_gd.ir import Geometry, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry.routing import (
    _repair_floating_pins,
    make_router,
)


def _mk_circuit(nets):
    return SimpleNamespace(nets=[SimpleNamespace(name=n, nodes=list(nodes))
                                 for n, nodes in nets])


_PINS = {("P", "1"): (0.0, 0.0), ("P", "2"): (30.0, 0.0), ("Q", "1"): (20.0, 10.0)}


def _repair_setup(extra_wires=(), net_a_wire=True):
    g = Geometry()
    if net_a_wire:
        g.wires.append(WireSeg(a=(0.0, 0.0), b=(10.0, 0.0), net="A"))
    for w in extra_wires:
        g.wires.append(w)
    circuit = _mk_circuit([("A", [("P", "1"), ("P", "2")]),
                           ("B", [("Q", "1")])])
    return g, circuit


def _run_repair(g, circuit, *, ref_bboxes=None):
    return _repair_floating_pins(
        circuit, g, lambda r, p: _PINS.get((r, p)), make_router("bendmin"),
        ref_bboxes=ref_bboxes or {}, pin_tips=dict(_PINS),
        avoid_foreign_pins=True, net_render={"A": "wire", "B": "wire"},
    )


def test_repair_routes_around_foreign_vertex():
    # B's wire ENDS at (20, 0) — on the straight A-repair track. The repair
    # must detour (an X-crossing would be fine; a vertex touch is not).
    b = WireSeg(a=(20.0, 0.0), b=(20.0, 10.0), net="B")
    g, circuit = _repair_setup(extra_wires=[b])
    n = _run_repair(g, circuit)
    assert n == 1
    new = [w for w in g.wires if w.net == "A"][1:]
    assert new, "stray should be wire-joined"
    fs = [(b.a, b.b, "B")]
    for w in new:
        assert not segments_touch_foreign([w.a, w.b], fs, net="A"), (
            f"repair wire {w.a}->{w.b} touches B")


def test_repair_labels_stray_when_walled_in():
    # Same foreign vertex on the track, plus walls sealing every detour:
    # the stray must be connected BY NAME (label), never force-wired.
    b = WireSeg(a=(20.0, 0.0), b=(20.0, 10.0), net="B")
    g, circuit = _repair_setup(extra_wires=[b])
    walls = {"W1": (-50.0, 0.6, 50.0, 40.0), "W2": (-50.0, -40.0, 50.0, -0.6)}
    _run_repair(g, circuit, ref_bboxes=walls)
    assert len(g.wires) == 2, "no new wire may ship through the foreign vertex"
    # BOTH sides must carry the name: the stray pin AND the (label-less,
    # auto-named) anchor wire component — one label alone would leave the
    # stray on net "A" and the anchor on "Net-(P-Pad1)" (still split).
    assert [l.net for l in g.labels] == ["A", "A"]
    assert g.labels[0].at == (30.0, 0.0)
    assert g.labels[1].at in ((0.0, 0.0), (10.0, 0.0))


def test_repair_still_wires_onto_own_template_geometry():
    # The net's existing wire carries a TEMPLATE-internal name ("A:U1") —
    # string-foreign but electrically net A (resolved via pin P.1's tip).
    # The repair must still wire-join, not label-fallback.
    g = Geometry()
    g.wires.append(WireSeg(a=(0.0, 0.0), b=(10.0, 0.0), net="A:U1"))
    circuit = _mk_circuit([("A", [("P", "1"), ("P", "2")])])
    n = _repair_floating_pins(
        circuit, g, lambda r, p: _PINS.get((r, p)), make_router("bendmin"),
        ref_bboxes={}, pin_tips=dict(_PINS), avoid_foreign_pins=True,
        net_render={"A": "wire"},
    )
    assert n == 1 and not g.labels
    assert len(g.wires) > 1

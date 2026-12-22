"""Phase 17 wide-traces — un-defer the recipe ``wide_nets`` (the datasheet
"wide SW / VOUT trace") into real routed copper.

D3 captured ``wide_nets`` but deferred them ("needs a per-net width override").
This realizes them: each ``wide_net`` → a dedicated ``Wide_<NET>`` class at the
requested (or defaulted) width in the emitted ``.kicad_pro``; Freerouting honours
net-class width (verified), so the routed SW/VOUT land wide. Demonstrated on the
TPS61235 boost (real RWL0009A footprint): SW 0.2→0.4 mm, VOUT 0.3→0.6 mm, with a
56–65 % drop in trace DC resistance vs the narrow build.
"""
from __future__ import annotations

import heapq
import itertools
import json
import math
from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project, pcb_writer
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.recipes import compile_recipes, library_recipe
from kicad_mcp.authoring.recipes.schema import WideNet
from kicad_mcp.footprints.parse import parse_kicad_mod
from tests.conftest import seeded_footprints

_DATASET = Path(__file__).parent / "datasets" / "phase17_tps61235"
_FOOTPRINT = _DATASET / "footprints.pretty" / "RWL0009A.kicad_mod"

_SPEC = {
    "board": {"layers": 4, "fab_profile": "jlcpcb_4layer"},
    "parts": [
        {"ref": "U1", "value": "TPS61235P", "footprint": "RWL0009A"},
        {"ref": "L1", "value": "2.2uH", "footprint": "1206"},
        {"ref": "C1", "value": "10uF", "footprint": "0603"},
        {"ref": "C2", "value": "22uF", "footprint": "0805"},
        {"ref": "C3", "value": "22uF", "footprint": "0805"},
        {"ref": "C4", "value": "22uF", "footprint": "0805"},
        {"ref": "R1", "value": "100k", "footprint": "0402"},
        {"ref": "C5", "value": "100pF", "footprint": "0402"},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["U1", "3"], ["U1", "7"], ["C1", "1"], ["L1", "1"]]},
        {"name": "SW", "nodes": [["U1", "2"], ["L1", "2"]]},
        {"name": "VOUT", "nodes": [["U1", "9"], ["U1", "6"],
                                   ["C2", "1"], ["C3", "1"], ["C4", "1"]]},
        {"name": "CC", "nodes": [["U1", "4"], ["R1", "1"], ["C5", "1"]]},
        {"name": "GND", "nodes": [["U1", "1"], ["U1", "5"], ["C1", "2"], ["C2", "2"],
                                  ["C3", "2"], ["C4", "2"], ["R1", "2"], ["C5", "2"]]},
    ],
}


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    """SR-960: restore FOOTPRINT_CATALOG/DEFAULT_SYMBOL_FOR_FOOTPRINT["RWL0009A"]
    once this module's tests are done — ``_register()`` below has no teardown
    of its own."""
    with seeded_footprints("RWL0009A"):
        yield


def _register():
    if "RWL0009A" in pcb_writer.FOOTPRINT_CATALOG:
        return
    entry, warns = footprint_to_catalog_entry(parse_kicad_mod(_FOOTPRINT))
    assert not warns, warns
    pcb_writer.FOOTPRINT_CATALOG["RWL0009A"] = entry
    pcb_writer.DEFAULT_SYMBOL_FOR_FOOTPRINT.setdefault(
        "RWL0009A", "Connector_Generic:Conn_01x09")


def _classes(pro_path):
    ns = json.loads(Path(pro_path).read_text())["net_settings"]
    cls = {c["name"]: c["track_width"] for c in ns["classes"]}
    pat = {p["pattern"]: p["netclass"] for p in ns["netclass_patterns"]}
    return cls, pat


# --- schema + compiler -----------------------------------------------------


def test_widenet_schema_parses_width_mm():
    w = WideNet.from_dict({"net_role": "SW", "width_mm": 0.45, "min_vias": 2})
    assert w.width_mm == 0.45 and w.min_vias == 2
    assert WideNet.from_dict({"net_role": "VOUT"}).width_mm is None


def test_compiler_resolves_recipe_widths():
    _register()
    comp = compile_recipes(pcb_writer.parse_spec(_SPEC, strict=True), ["tps61235"])
    assert comp.width_overrides == {"SW": 0.4, "VOUT": 0.6}


# --- emitted .kicad_pro net classes ----------------------------------------


def test_recipe_emits_wide_net_classes(tmp_path):
    _register()
    res = build_project(_SPEC, tmp_path / "wide", project_name="tps61235",
                        place_board=True, layout_recipes=["tps61235"])
    cls, pat = _classes(res["files"]["pro"])
    assert cls.get("Wide_SW") == 0.4 and cls.get("Wide_VOUT") == 0.6
    # the wide pattern replaces the net's prior class assignment (one match each)
    assert pat["SW"] == "Wide_SW" and pat["VOUT"] == "Wide_VOUT"
    assert "VOUT" not in {k: v for k, v in pat.items() if v == "Power"}


def test_default_wide_width_when_unspecified(tmp_path):
    """A wide_net without an explicit width gets the wide default (2× the fab
    default track = 0.4 mm here), never below the fab floor."""
    _register()
    rec = replace(library_recipe("tps61235"),
                  wide_nets=[WideNet(net_role="SW")])   # no width_mm
    res = build_project(_SPEC, tmp_path / "def", project_name="tps61235",
                        place_board=True, layout_recipes=[rec])
    cls, _ = _classes(res["files"]["pro"])
    assert cls.get("Wide_SW") == pytest.approx(0.4)     # 2 × 0.2 default track


def test_no_recipe_no_wide_classes(tmp_path):
    """Default-off: without layout_recipes the project has no Wide_* classes."""
    _register()
    res = build_project(_SPEC, tmp_path / "plain", project_name="tps61235",
                        place_board=True)
    cls, _ = _classes(res["files"]["pro"])
    assert not any(n.startswith("Wide_") for n in cls)


# --- end-to-end: routed traces are wider + lower-resistance -----------------


def _on_segment(p, a, b, tol=0.02):
    """Is ``p`` within ``tol`` mm of the segment a-b?"""
    dx, dy = b[0] - a[0], b[1] - a[1]
    len2 = dx * dx + dy * dy
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / len2)) if len2 else 0.0
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy) <= tol


def _path_squares(tracks, vias, sources, sinks):
    """Σ length/width (∝ DC resistance) along the least-resistive track path
    from a ``sources`` point to a ``sinks`` point, ``inf`` when no track path
    joins them. A branch off the path adds nothing: summing every track of the
    net read a second, parallel branch as MORE resistance (#510). Points are
    ``(x, y, layer)``; a via joins its layers at no cost."""
    points = {(*q, t.layer) for t in tracks for q in (t.start, t.end)}
    points |= {(*v.at, layer) for v in vias for layer in v.layers}
    points |= {*sources, *sinks}
    edges = defaultdict(list)

    def join(a, b, cost):
        edges[a].append((b, cost))
        edges[b].append((a, cost))

    for t in tracks:
        # a tee lands mid-segment, so chain every point that touches the track
        on = sorted((math.dist(p[:2], t.start), p) for p in points
                    if p[2] == t.layer and _on_segment(p, t.start, t.end))
        for (d0, a), (d1, b) in itertools.pairwise(on):
            join(a, b, (d1 - d0) / t.width_mm)
    for v in vias:
        near = [p for p in points if p[2] in v.layers and math.dist(p[:2], v.at) <= 0.02]
        for p in near[1:]:
            join(near[0], p, 0.0)

    best = dict.fromkeys(sources, 0.0)
    heap = [(0.0, p) for p in sources]
    while heap:
        cost, p = heapq.heappop(heap)
        if p in sinks:
            return cost
        if cost > best[p]:
            continue
        for q, step in edges[p]:
            if cost + step < best.get(q, math.inf):
                best[q] = cost + step
                heapq.heappush(heap, (best[q], q))
    return math.inf


def _track_ends_on(pcb, nid, ref):
    """Net ``nid``'s track ends that land on a pad of part ``ref``."""
    out = set()
    for pad in (q for q in pcb["all_pads"] if q.ref == ref and q.net_id == nid):
        w, h = pad.size_mm if round(pad.rot_deg / 90) % 2 == 0 else pad.size_mm[::-1]
        out |= {(*q, t.layer) for t in pcb["tracks"]
                if t.net_id == nid and t.layer in pad.layers for q in (t.start, t.end)
                if abs(q[0] - pad.world_at[0]) <= w / 2 and abs(q[1] - pad.world_at[1]) <= h / 2}
    return out


def _unpoured_inner_copper(pcb, nid):
    """Inner layers where net ``nid`` has a track but no pour of its own: a
    router's detour, not a drop into a pour the recipe asked for."""
    poured = {layer for z in pcb["zones"] if z.net_id == nid for layer in z.layers}
    return {t.layer for t in pcb["tracks"] if t.net_id == nid
            and t.layer.startswith("In")} - poured


def test_path_squares_ignores_a_branch_off_the_path():
    from types import SimpleNamespace as NS

    def track(a, b, w, layer="F.Cu"):
        return NS(start=a, end=b, width_mm=w, layer=layer)

    src, dst = {(0.0, 0.0, "F.Cu")}, {(4.0, 0.0, "F.Cu")}
    trunk = [track((0.0, 0.0), (4.0, 0.0), 0.4)]
    via = NS(at=(2.0, 1.0), layers=["F.Cu", "In2.Cu"])
    branch = [track((2.0, 0.0), (2.0, 1.0), 0.4),
              track((2.0, 1.0), (0.0, 1.0), 0.4, "In2.Cu")]
    assert _path_squares(trunk, [], src, dst) == pytest.approx(10.0)
    assert _path_squares(trunk + branch, [via], src, dst) == pytest.approx(10.0)
    assert _path_squares([track((0.0, 0.0), (4.0, 0.0), 0.2)], [], src, dst
                         ) == pytest.approx(20.0)
    assert _path_squares(branch, [via], src, dst) == math.inf


def test_unpoured_inner_copper_names_the_detour_layer():
    from types import SimpleNamespace as NS
    pcb = {"tracks": [NS(net_id=1, layer="In1.Cu"), NS(net_id=1, layer="In2.Cu"),
                      NS(net_id=1, layer="F.Cu"), NS(net_id=2, layer="In1.Cu")],
           "zones": [NS(net_id=1, layers=["In2.Cu"]), NS(net_id=2, layers=["In1.Cu"])]}
    assert _unpoured_inner_copper(pcb, 1) == {"In1.Cu"}
    assert _unpoured_inner_copper(pcb, 2) == set()


@pytest.mark.freerouting
def test_wide_traces_route_wider_and_lower_resistance(tmp_path):
    """Each wide net, from the IC pad to the part it feeds."""
    from kicad_mcp.autorouter.freerouting import FreeroutingJarBackend
    from kicad_mcp.autorouter.orchestrator import autoroute
    from kicad_mcp.analysis.pdn import _parse_pcb

    be = FreeroutingJarBackend()
    ok, why = be.available()
    if not ok:
        pytest.skip(f"Freerouting not available: {why}")
    _register()

    wide = library_recipe("tps61235")
    # "narrow" = same recipe with no widening — the wide nets kept at the 0.2 mm
    # default. They are still declared (not dropped) so the wide-net escape stamps
    # for them too: on a fine-pitch package even a narrow VOUT/SW can't exit the
    # pin row unaided, so without the escape the baseline wouldn't route at all and
    # there'd be nothing to compare against.
    narrow = replace(wide, wide_nets=[replace(w, width_mm=0.2)
                                      for w in wide.wide_nets])

    def route(tag, recipe):
        b = build_project(_SPEC, tmp_path / tag, project_name="tps61235",
                          place_board=True, layout_recipes=[recipe],
                          wide_net_escapes=True)
        out = tmp_path / f"{tag}.routed.kicad_pcb"
        r = autoroute(Path(b["files"]["pcb"]), be, options={"passes": 10},
                      out_pcb=out, timeout_s=400)
        assert r.get("ok"), r
        return _parse_pcb(out)

    def net_stats(pcb, net, ref):
        nid = {v: k for k, v in pcb["net_names"].items()}[net]
        tracks = [t for t in pcb["tracks"] if t.net_id == nid]
        ohm = _path_squares(tracks, [v for v in pcb["vias"] if v.net_id == nid],
                            _track_ends_on(pcb, nid, "U1"),
                            _track_ends_on(pcb, nid, ref))
        assert _unpoured_inner_copper(pcb, nid) == set(), net
        return Counter(round(t.width_mm, 3) for t in tracks), ohm

    wp, np_ = route("wide", wide), route("narrow", narrow)
    for net, ref, want_wide in (("SW", "L1", 0.4), ("VOUT", "C3", 0.6)):
        ww, wr = net_stats(wp, net, ref)
        nw, nr = net_stats(np_, net, ref)
        # the wide build routes this net predominantly at its wide width...
        assert max(ww, key=ww.get) >= want_wide - 1e-6, (net, ww)
        assert max(ww, key=ww.get) > max(nw, key=nw.get), (net, ww, nw)
        # ...and at lower DC resistance, pad to pad, than the narrow build
        assert wr < nr < math.inf, (net, wr, nr)

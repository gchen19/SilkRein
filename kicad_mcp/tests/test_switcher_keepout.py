"""Phase 16 Thread C — geometric switcher keep-out.

12d emitted switcher-keepout *guidance* but no geometry ("needs component x/y").
Thread A's placement now provides x/y, so the guidance becomes a real **rule
area**: a named keep-out zone over the switching loop (placed loop centroid +
suggested radius) + a ``.kicad_dru`` ``insideArea`` rule barring each sensitive
net from it. KiCad ``pcb drc`` loads + enforces it (verified).
``build_pcb(switcher_keepouts=True)`` emits the zone; ``build_project`` writes the
rules. Detection works for authored specs via a name-based switch-node finder
(the pin-function detector needs pin functions the bridge doesn't carry).
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import pytest

from kicad_mcp.analysis.annotate import annotate
from kicad_mcp.analysis.layout_rules import (
    SwitcherKeepout,
    SwitcherKeepoutArea,
    keepout_dru_rules,
    render_kicad_dru,
    switcher_keepout_geometry,
    switcher_keepouts_by_name,
)
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.circuit_to_netgraph import circuit_to_netgraph
from kicad_mcp.authoring.pcb_writer import _emit_keepout_zone, build_pcb, parse_spec
from kicad_mcp.cli import KiCadCli


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


def _switcher_keepout(radius=4.0, sensitive=("RESET",)):
    return SwitcherKeepout(
        ref="U1", value="", kind="buck", switch_nets=["SW"], inductors=["L1"],
        loop_components=["U1", "L1"], bootstrap_nets=[], keepout_radius_mm=radius,
        sensitive_nets=list(sensitive))


# --- geometry --------------------------------------------------------------

def test_keepout_geometry_centroid_and_radius():
    """The zone centres on the placed INDUCTOR (the radiator), not the loop
    centroid — 2026-06-09: the loop centroid includes the IC, so the circle
    landed on the IC and barred every pin attachment (its own victim nets
    included). Loop-centroid fallback only when no inductor is placed."""
    area = switcher_keepout_geometry(
        _switcher_keepout(radius=4.0), {"U1": (13.0, 10.0), "L1": (17.0, 10.0)})
    assert area is not None
    assert area.center == pytest.approx((17.0, 10.0))   # the inductor
    assert area.name == "switcher_ko_U1"
    assert area.sensitive_nets == ["RESET"]
    # every polygon vertex sits on the radius circle
    for x, y in area.polygon:
        assert math.hypot(x - 17.0, y - 10.0) == pytest.approx(4.0, rel=1e-6)
    # no inductor placed -> loop-centroid fallback
    area2 = switcher_keepout_geometry(
        _switcher_keepout(radius=4.0), {"U1": (13.0, 10.0)})
    assert area2 is not None and area2.center == pytest.approx((13.0, 10.0))
    # exclude_rect clips the polygon past the separating courtyard edge
    area3 = switcher_keepout_geometry(
        _switcher_keepout(radius=4.0), {"U1": (13.0, 10.0), "L1": (17.0, 10.0)},
        exclude_rect=(11.0, 8.0, 15.0, 12.0))
    assert area3 is not None
    assert all(x >= 15.0 - 1e-9 for x, _y in area3.polygon)


def test_keepout_geometry_escape_clips():
    """Session 13 L3: Freerouting over-honours keep-outs as ALL-net walls, so
    the zone (centred on the inductor) must not cover the inductor's own
    non-switch pads' escape corridors — the measured t6 VIN refusal (removing
    the whole zone went 2→1; clipping keeps the victim coverage AND frees the
    corridor). ``escape_clips`` are forced half-plane keeps applied after the
    IC ``exclude_rect``."""
    # inductor at (17,10); its VIN pad sits at x=18.5 → clip keeps x <= 18.2
    area = switcher_keepout_geometry(
        _switcher_keepout(radius=4.0), {"U1": (13.0, 10.0), "L1": (17.0, 10.0)},
        escape_clips=[(0, 18.2, -1)])
    assert area is not None
    assert all(x <= 18.2 + 1e-9 for x, _y in area.polygon)
    # the switch side (toward the IC) keeps its full radius
    assert min(x for x, _y in area.polygon) == pytest.approx(13.0)
    # a clip that would erase the zone (<3 vertices) is skipped, never fatal
    area2 = switcher_keepout_geometry(
        _switcher_keepout(radius=4.0), {"U1": (13.0, 10.0), "L1": (17.0, 10.0)},
        escape_clips=[(0, 10.0, -1)])
    assert area2 is not None and len(area2.polygon) >= 3


def test_keepout_geometry_none_without_placement_or_sensitive():
    assert switcher_keepout_geometry(_switcher_keepout(), positions={}) is None
    assert switcher_keepout_geometry(
        _switcher_keepout(sensitive=()), {"U1": (1, 1), "L1": (2, 2)}) is None


# --- name-based detection (authored specs, no pin functions) ----------------

def test_name_based_switch_node_detection():
    spec = parse_spec({
        "parts": [
            {"ref": "U1", "value": "buck", "footprint": "SOIC-8"},
            {"ref": "L1", "value": "4.7uH", "footprint": "0805"},
            {"ref": "C1", "value": "10uF", "footprint": "0805"},
        ],
        "nets": [
            {"name": "SW", "nodes": [["U1", "1"], ["L1", "1"]]},   # switch node + inductor
            {"name": "VOUT", "nodes": [["L1", "2"], ["C1", "1"]]},
            {"name": "RESET", "nodes": [["U1", "4"], ["C1", "2"]]},
        ],
    })
    g = circuit_to_netgraph(spec)
    annotate(g)
    kos = switcher_keepouts_by_name(g)
    assert len(kos) == 1
    assert kos[0].switch_nets == ["SW"] and kos[0].inductors == ["L1"]
    assert "RESET" in kos[0].sensitive_nets


def test_name_based_skips_switch_net_without_inductor():
    spec = parse_spec({
        "parts": [{"ref": "U1", "value": "x", "footprint": "SOIC-8"},
                  {"ref": "R1", "value": "1k", "footprint": "0402"}],
        "nets": [{"name": "SW", "nodes": [["U1", "1"], ["R1", "1"]]}],  # no inductor
    })
    g = circuit_to_netgraph(spec)
    annotate(g)
    assert switcher_keepouts_by_name(g) == []


# --- .kicad_dru rules ------------------------------------------------------

def test_keepout_dru_rules_insidearea():
    area = SwitcherKeepoutArea("switcher_ko_U1", "U1", (15, 10), 4.0,
                               [(11, 10), (19, 10)], ["RESET", "AMP_FB"])
    blocks = keepout_dru_rules([area])
    assert len(blocks) == 2
    joined = "\n".join(blocks)
    assert "A.insideArea('switcher_ko_U1') && A.NetName == 'RESET'" in joined
    assert "(constraint disallow track via)" in joined
    # accepts the dict form too
    assert keepout_dru_rules([area.to_dict()]) == blocks


# --- build_pcb emits the zone ----------------------------------------------

def _switcher_spec(layers=4):
    return {
        "parts": [
            {"ref": "U1", "value": "buck", "footprint": "SOIC-8"},
            {"ref": "L1", "value": "4.7uH", "footprint": "0805"},
            {"ref": "C1", "value": "10uF", "footprint": "0805"},
            {"ref": "R1", "value": "10k", "footprint": "0402"},
        ],
        "nets": [
            {"name": "SW", "nodes": [["U1", "1"], ["L1", "1"]]},
            {"name": "VOUT", "nodes": [["L1", "2"], ["C1", "1"]]},
            {"name": "RESET", "nodes": [["U1", "4"], ["R1", "1"]]},
            {"name": "GND", "nodes": [["U1", "5"], ["C1", "2"], ["R1", "2"]]},
        ],
        "board": {"layers": layers, "size_mm": [50.0, 40.0]},
    }


def test_build_pcb_default_off_byte_identical(tmp_path: Path):
    a, b = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    build_pcb(parse_spec(_switcher_spec()), a, place_board=True)
    build_pcb(parse_spec(_switcher_spec()), b, place_board=True, switcher_keepouts=False)
    assert a.read_bytes() == b.read_bytes()
    assert "(keepout" not in a.read_text()


def test_build_pcb_emits_keepout_zone(tmp_path: Path):
    out = tmp_path / "p.kicad_pcb"
    res = build_pcb(parse_spec(_switcher_spec()), out, place_board=True,
                    switcher_keepouts=True)
    text = out.read_text()
    assert "(keepout" in text
    assert '(name "switcher_ko_L1")' in text  # ref = the inductor (inds[0])
    areas = res.get("switcher_keepout_areas", [])
    assert areas and areas[0]["sensitive_nets"] == ["RESET"]


# --- the proof it gates routing (zone + dru → DRC enforced) -----------------

def test_zone_plus_dru_is_enforced(cli: KiCadCli, tmp_path: Path):
    area = switcher_keepout_geometry(
        _switcher_keepout(radius=4.0), {"U1": (13.0, 10.0), "L1": (17.0, 10.0)})
    # SR-769: the control below isolates the DRU's contribution, so the zone must
    # carry NO blanket not_allowed flag of its own. It used to be emitted with
    # the defaults (tracks not_allowed) and the control still passed — but only
    # because kicad-cli 10.0.0 does not enforce zone keepout flags at all.
    # kicad-cli >= 10.0.4 does, so the old control was asserting a CLI blind
    # spot rather than "the DRU is what enforces this", and it flipped red the
    # moment the runner's CLI moved. Flags off ⇒ the test measures the DRU.
    zone = _emit_keepout_zone(area.name, area.polygon, ("F.Cu", "B.Cu"),
                              tracks="allowed", vias="allowed")
    # a RESET track running through the keep-out region (around (15,10))
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(
        "(kicad_pcb\n\t(version 20241229)\n\t(generator \"t\")\n"
        "\t(general (thickness 1.6))\n\t(paper \"A4\")\n"
        "\t(layers (0 \"F.Cu\" signal) (31 \"B.Cu\" signal) (44 \"Edge.Cuts\" user))\n"
        "\t(net 0 \"\")\n\t(net 1 \"RESET\")\n"
        "\t(segment (start 14 10) (end 16 10) (width 0.2) (layer \"F.Cu\") (net 1)"
        " (uuid \"00000000-0000-0000-0000-000000000001\"))\n"
        f"{zone}\n"
        "\t(gr_rect (start 0 0) (end 40 30) (stroke (width 0.1) (type solid)) (layer \"Edge.Cuts\"))\n)\n")

    # control: no .kicad_dru → the track is allowed
    clean = cli.drc(pcb, report_path=tmp_path / "d0.json", schematic_parity=False,
                    allow_builtin_rules=True)
    assert not any(v["type"] == "items_not_allowed"
                   for v in clean.report["violations"])

    (tmp_path / "b.kicad_dru").write_text(render_kicad_dru(keepout_dru_rules([area])))
    flagged = cli.drc(pcb, report_path=tmp_path / "d1.json", schematic_parity=False,
                      allow_builtin_rules=True)
    assert any(v["type"] == "items_not_allowed"
               for v in flagged.report["violations"])


# --- build_project wiring --------------------------------------------------

# SR-1729: these builds used to pass ``parse_spec(...)`` and rode ``engine="auto"``'s SILENT
# fallback to the legacy schematic writer. Only the board side matters here, so they are
# ``schematic=False`` builds of the dict now — sub-second, no schematic engine at all.
def test_build_project_writes_keepout_dru(tmp_path: Path):
    spec = _switcher_spec()
    # give the parts symbols build_sch accepts (2-pin Device:R for passives,
    # SOIC needs a symbol; reuse Device:R-style — only the PCB side matters here)
    for p in spec["parts"]:
        p["symbol"] = "Device:R"
    # build_sch raises on >2-pin Device:R nets → keep all nets 2-pin
    spec["nets"] = [
        {"name": "SW", "nodes": [["U1", "1"], ["L1", "1"]]},
        {"name": "VOUT", "nodes": [["L1", "2"], ["C1", "1"]]},
        {"name": "RESET", "nodes": [["U1", "2"], ["R1", "1"]]},
        {"name": "GND", "nodes": [["C1", "2"], ["R1", "2"]]},
    ]
    res = build_project(spec, tmp_path, project_name="amp", schematic=False,
                        place_board=True, switcher_keepouts=True)
    dru = tmp_path / "amp.kicad_dru"
    assert dru.exists() and res["files"]["dru"] == str(dru)
    assert "insideArea('switcher_ko_L1')" in dru.read_text()
    assert "(keepout" in (tmp_path / "amp.kicad_pcb").read_text()


def test_build_project_default_no_keepout(tmp_path: Path):
    spec = _switcher_spec()
    for p in spec["parts"]:
        p["symbol"] = "Device:R"
    spec["nets"] = [{"name": "SW", "nodes": [["U1", "1"], ["L1", "1"]]},
                    {"name": "GND", "nodes": [["C1", "2"], ["R1", "2"]]}]
    build_project(spec, tmp_path, project_name="amp", schematic=False, place_board=True)
    assert not (tmp_path / "amp.kicad_dru").exists()
    assert "(keepout" not in (tmp_path / "amp.kicad_pcb").read_text()


# --- boot-cap escape clip --------------------------------------------------

def _keepout_zone_polys(pcb: Path, name: str) -> list[list[tuple[float, float]]]:
    """Every polygon of the named keep-out zone, as ordered ``(x, y)`` rings."""
    from kicad_mcp import sexpr
    polys: list[list[tuple[float, float]]] = []

    def walk(node):
        if isinstance(node, list) and node and str(node[0]) == "zone":
            nm, ko, pts = None, False, []

            def scan(m):
                nonlocal nm, ko
                if isinstance(m, list) and m:
                    if str(m[0]) == "name" and len(m) > 1:
                        nm = str(m[1])
                    if str(m[0]) == "keepout":
                        ko = True
                    if str(m[0]) == "xy":
                        pts.append((float(m[1]), float(m[2])))
                    for c in m:
                        if isinstance(c, list):
                            scan(c)
            scan(node)
            if nm == name and ko:
                polys.append(pts)
        if isinstance(node, list):
            for c in node:
                walk(c)

    walk(sexpr.load(pcb))
    return polys


def _in_poly(pt, poly) -> bool:
    x, y = pt
    inside, j = False, len(poly) - 1
    for i in range(len(poly)):
        (xi, yi), (xj, yj) = poly[i], poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi:
            inside = not inside
        j = i
    return inside


def _segments_cross(p1, p2, q1, q2) -> bool:
    def side(a, b, c):
        return (c[1] - a[1]) * (b[0] - a[0]) - (b[1] - a[1]) * (c[0] - a[0])
    return ((side(q1, q2, p1) > 0) != (side(q1, q2, p2) > 0)
            and (side(p1, p2, q1) > 0) != (side(p1, p2, q2) > 0))


def _corridor_walled(a, b, poly) -> bool:
    """The straight run ``a → b`` touches the keep-out: an end inside it, or the
    run crossing one of its edges. Freerouting honours the zone as an all-net
    wall, so either one blocks the BOOT/SW hop."""
    if _in_poly(a, poly) or _in_poly(b, poly):
        return True
    n = len(poly)
    return any(_segments_cross(a, b, poly[i], poly[(i + 1) % n]) for i in range(n))


def _boot_corridors(pads) -> dict:
    """``{name: (c5_pad, u1_pin)}`` for C5's BOOT pad → U1 BST (pin 7) and its SW
    pad → the nearest U1 SW pin (8-12)."""
    boot, sw = pads[("C5", "1")].world_at, pads[("C5", "2")].world_at
    sw_pins = [pads[("U1", str(p))].world_at for p in range(8, 13)
               if ("U1", str(p)) in pads]
    return {"BOOT": (boot, pads[("U1", "7")].world_at),
            "SW": (sw, min(sw_pins, key=lambda q: math.dist(q, sw)))}


def test_bootcap_escape_clip_frees_tps546c23_corridor(tmp_path: Path):
    """The boot cap C5's BOOT and SW hops to U1's BST/SW pins are not walled by
    the switcher keep-out on the built tps546c23 board.

    SR-1522: this used to assert ``max_x <= 145.5``, an absolute coordinate fitted to
    the old basin, where C5 was dragged onto the zone's east boundary and the
    boot-cap escape clip pulled that edge back. On the corrected LQFN-40_RVF land
    (SR-1463) C5 no longer lands on the boundary, so the clip has nothing to do (it
    returns no clip on all 8 nuisance members, on either land). The zone then ends
    at 146.3, east of the old number, while the corridor is open (C5 BOOT at
    x 148.55 → BST at x 147.15, both clear of the zone). So the gate failed with
    nothing broken, and when it passed it was not the clip that made it pass. The
    corridor is the property. The clip itself is held to it by
    :func:`test_bootcap_escape_clip_unwalls_a_dragged_boot_cap`."""
    import copy
    import json

    import silkroute.layout.authoring.recipes as _recipes  # the library moved with it (SR-3091)

    from kicad_mcp import sexpr
    from kicad_mcp.analysis.pdn import _parse_pads

    corpus = (Path(__file__).parent
              / "datasets/hand_authored_references/tps546c23/spec.json")
    if not corpus.exists():
        pytest.skip("tps546c23 corpus spec not present")
    spec = copy.deepcopy(json.loads(corpus.read_text()))
    spec["board"] = {"layers": 4, "fab_profile": "jlcpcb_4layer"}
    rec = json.loads(
        (Path(_recipes.__file__).parent / "library/tps546c23.json").read_text())
    res = build_project(spec, tmp_path / "c23", project_name="tps546c23",
                        schematic=False, place_board=True, layout_recipes=[rec],
                        refine_seed=0, generate_pours=True, pour_power_planes=True,
                        return_vias=True, wide_net_vias=True,
                        cluster_output_caps=True, sense_vias=True)
    pcb = Path(res["files"]["pcb"])
    polys = _keepout_zone_polys(pcb, "switcher_ko_L1")
    assert polys, "tps546c23 emitted no switcher_ko_L1 keep-out"
    corridors = _boot_corridors(_parse_pads(sexpr.load(pcb)))
    walled = {name: ends for name, ends in corridors.items()
              if any(_corridor_walled(*ends, p) for p in polys)}
    assert not walled, f"switcher keep-out walls the boot-cap corridor(s): {walled}"


def test_bootcap_escape_clip_unwalls_a_dragged_boot_cap(monkeypatch):
    """Positive control for the boot-cap escape clip, independent of the placer.

    Hand-placed tps546c23: U1 at (100, 100), L1 at (97, 106) turned 90°, and C5 at
    (98, 109), dragged onto the far side of the inductor's quiet zone from U1's BST
    pin. Without the boot-cap clip the zone walls the BOOT hop. With it the hop is
    open. Found by a 2 x 41 x 25 scan of C5 poses: 170 of them have this signature,
    and (98, 109) sits inside that cluster, not on its rim."""
    import copy
    import json

    from kicad_mcp.analysis import layout_rules
    from kicad_mcp.authoring.pcb import footprint_geom as geom
    from kicad_mcp.authoring.pcb.stitching import _generate_switcher_keepout_zones

    corpus = (Path(__file__).parent
              / "datasets/hand_authored_references/tps546c23/spec.json")
    if not corpus.exists():
        pytest.skip("tps546c23 corpus spec not present")
    spec = json.loads(corpus.read_text())
    spec["board"] = {"layers": 4, "fab_profile": "jlcpcb_4layer"}
    circuit = parse_spec(spec)
    poses = {"U1": ((100.0, 100.0), 0.0), "L1": ((97.0, 106.0), 90.0),
             "C5": ((98.0, 109.0), 0.0)}
    for i, p in enumerate(circuit.parts):
        p.pcb_at_mm, p.pcb_rotation_deg = poses.get(p.ref, ((200.0 + 6 * i, 200.0), 0.0))
    by_ref = {p.ref: p for p in circuit.parts}
    bst = geom.pad_world_positions(by_ref["U1"], at=(100.0, 100.0), rot_deg=0.0)["7"]
    boot = geom.pad_world_positions(by_ref["C5"], at=(98.0, 109.0), rot_deg=0.0)["1"]

    def walled() -> bool:
        _z, areas = _generate_switcher_keepout_zones(
            copy.deepcopy(circuit), layers=("F.Cu", "B.Cu"))
        polys = [[tuple(xy) for xy in a["polygon"]] for a in areas
                 if a["name"] == "switcher_ko_L1"]
        assert polys, "no switcher_ko_L1 keep-out on the hand-placed board"
        return any(_corridor_walled(boot, bst, p) for p in polys)

    assert not walled(), "boot-cap clip left the BOOT hop walled"

    # Strip the boot-cap clips: the first geometry call is the clip's own gate
    # polygon (inductor clips only), and the next one is the emitted zone. Cut
    # the emitted call back to the gate's clip list.
    orig = layout_rules.switcher_keepout_geometry
    seen: dict = {}

    def no_bootcap_clip(ko, positions, *a, escape_clips=None, **kw):
        clips = list(escape_clips or [])
        if "n" not in seen:
            seen["n"] = len(clips)
        else:
            clips = clips[:seen.pop("n")]
        return orig(ko, positions, *a, escape_clips=clips, **kw)

    monkeypatch.setattr(layout_rules, "switcher_keepout_geometry", no_bootcap_clip)
    assert walled(), ("control did not bite: the unclipped zone does not wall the "
                      "BOOT hop, so this geometry cannot tell the clip works")

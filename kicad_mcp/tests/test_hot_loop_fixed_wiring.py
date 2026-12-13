"""Phase 17 D4 — fixed hot-loop wiring: DSN injection + geometry generation.

The offline tests verify the DSN ``(wiring …)`` injection structure (against the
real KiCad-export fixture) and the hot-loop geometry generator (against an
emitted board). The ``freerouting``-marked test proves the end-to-end enabler:
Freerouting keeps a ``(type fix)`` wire when it routes the rest.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe, compile_recipes, generate_hot_loop_wiring, library_recipe,
)
from kicad_mcp.autorouter.dsn_si import (
    FixedVia, FixedWire, _find_scope_close, augment_dsn_text,
)

REAL_DSN = (Path(__file__).parent / "datasets/dsn_si_reference/real_kicad_export.dsn")
FIXTURE = (Path(__file__).parent / "datasets/hand_authored_references"
           / "bq25622_charger/spec.json")


def _wiring_scope(dsn: str) -> str:
    i = dsn.index("(wiring")
    return dsn[i:_find_scope_close(dsn, i) + 1]


# --- DSN injection structure (offline) -------------------------------------


def test_default_off_byte_identical():
    dsn = REAL_DSN.read_text()
    assert augment_dsn_text(dsn) == dsn
    assert augment_dsn_text(dsn, fixed_wires=[], fixed_vias=[]) == dsn


def test_inject_fixed_wire_and_via():
    dsn = REAL_DSN.read_text()
    w = FixedWire(net="GND", layer="F.Cu", width_mm=0.25,
                  points=[(10.0, 5.0), (12.0, 5.0), (12.0, 8.0)], wire_type="fix")
    v = FixedVia(net="GND", at_mm=(12.0, 8.0))  # board-default padstack
    out = augment_dsn_text(dsn, fixed_wires=[w], fixed_vias=[v])
    scope = _wiring_scope(out)
    # wire: F.Cu, width 250 um, coords in um with y negated.
    assert "(wire (path F.Cu 250 10000 -5000 12000 -5000 12000 -8000)" in scope
    assert "(net GND) (type fix))" in scope
    # via: board's declared padstack, y-negated coords.
    assert '(via "Via[0-1]_600:300_um" 12000 -8000 (net GND) (type fix))' in scope
    assert out.count("(") == out.count(")")


def test_wire_type_validation():
    dsn = REAL_DSN.read_text()
    for t in ("protect", "shove_fixed"):
        w = FixedWire(net="GND", layer="F.Cu", width_mm=0.2,
                      points=[(0.0, 0.0), (1.0, 0.0)], wire_type=t)
        assert f"(type {t}))" in _wiring_scope(augment_dsn_text(dsn, fixed_wires=[w]))
    # bogus type falls back to fix.
    bad = FixedWire(net="GND", layer="F.Cu", width_mm=0.2,
                    points=[(0.0, 0.0), (1.0, 0.0)], wire_type="bogus")
    assert "(type fix))" in _wiring_scope(augment_dsn_text(dsn, fixed_wires=[bad]))


def test_degenerate_wire_skipped():
    dsn = REAL_DSN.read_text()
    one_pt = FixedWire(net="GND", layer="F.Cu", width_mm=0.2,
                       points=[(0.0, 0.0)], wire_type="fix")
    assert augment_dsn_text(dsn, fixed_wires=[one_pt]) == dsn


# --- hot-loop geometry generation (offline, emitted board) -----------------


def _emit_recipe_board(tmp_path) -> tuple[Path, object, object]:
    spec = json.loads(FIXTURE.read_text())
    spec["board"] = {"layers": 4, "fab_profile": "jlcpcb_4layer"}
    circ = parse_spec(spec)
    comp = compile_recipes(circ, ["bq25622"])
    pcb = tmp_path / "bq.kicad_pcb"
    build_pcb(parse_spec(spec), pcb, place_board=True, extra_constraints=comp.constraints)
    bound = bind_recipe(circ, library_recipe("bq25622"))[0]
    return pcb, circ, bound


def test_generate_hot_loop_wiring(tmp_path):
    pcb, circ, bound = _emit_recipe_board(tmp_path)
    assert bound.hot_loop_nets == ["VBUS", "PMID", "GND"]
    wires, vias = generate_hot_loop_wiring(bound, circ, pcb, width_mm=0.5)

    # One trace per (companion, hot net) — C3 appears as decouple+bulk but
    # dedups to a single PMID trace; C1/C2 each give a VBUS trace.
    by_net = {}
    for w in wires:
        by_net.setdefault(w.net, []).append(w)
    assert len(by_net["PMID"]) == 1
    assert len(by_net["VBUS"]) == 2
    assert "GND" not in by_net                      # GND is a return, via not trace
    # all traces on F.Cu, 0.5 mm, two endpoints.
    for w in wires:
        assert w.layer == "F.Cu" and w.width_mm == 0.5 and len(w.points) == 2

    # return vias: one per gnd_stitch companion on a hot net (C1/C2/C3), deduped.
    assert len(vias) == 3 and all(v.net == "GND" for v in vias)


def test_hot_loop_wire_endpoints_match_pads(tmp_path):
    from kicad_mcp import sexpr
    from kicad_mcp.analysis.pdn import _parse_pads
    pcb, circ, bound = _emit_recipe_board(tmp_path)
    pads = _parse_pads(sexpr.load(pcb))
    wires, _ = generate_hot_loop_wiring(bound, circ, pcb)
    # The PMID trace must run between C3's PMID pad and U1's PMID pin (pad 17).
    pmid = next(w for w in wires if w.net == "PMID")
    ic_pmid = pads[("U1", "17")].world_at
    assert any(math.isclose(p[0], ic_pmid[0]) and math.isclose(p[1], ic_pmid[1])
               for p in pmid.points)


def test_stamp_fixed_wiring_onto_board(tmp_path):
    from kicad_mcp.autorouter.fixed_wiring import stamp_fixed_wiring
    pcb, circ, bound = _emit_recipe_board(tmp_path)
    wires, vias = generate_hot_loop_wiring(bound, circ, pcb, width_mm=0.5)
    out = stamp_fixed_wiring(pcb.read_text(), wires, vias)
    # one (segment) per wire leg (all single-leg here) + one (via) per return via,
    # all locked, on the right nets. (NB: this is a structural stamp — the V1
    # straight-line geometry is NOT guaranteed DRC-clean; obstacle-aware routing
    # of the hot loop is the documented follow-up.)
    assert out.count("(segment") == len(wires)
    assert out.count("(via") == out_via_count(pcb.read_text()) + len(vias)
    assert out.count("(locked yes)") == len(wires) + len(vias)
    # PMID segment carries PMID's net id from the board table.
    import re as _re
    pmid_id = int(_re.search(r'\(net\s+(\d+)\s+"PMID"\)', out).group(1))
    assert f"(net {pmid_id})" in out
    # default-off byte-identical.
    assert stamp_fixed_wiring(pcb.read_text(), [], []) == pcb.read_text()


def out_via_count(pcb_text: str) -> int:
    return pcb_text.count("(via")


def test_stamp_fixed_wiring_name_only_net_form(tmp_path):
    """pcbnew's ``import_ses`` worker re-saves the board with name-form
    ``(net "X")`` references and NO numeric net table. The numeric-only lookup
    made ``stamp_fixed=True`` a SILENT NO-OP on every routed board — every
    strategic via (thermal field / return / wide-net) was missing from every
    routed capstone, masquerading as a Freerouting refusal (the GND class of
    the 2026-06-10 autopsy). The stamp must fall back to name-form net tokens,
    and still skip nets the board has never heard of."""
    from kicad_mcp.autorouter.dsn_si import FixedVia, FixedWire
    from kicad_mcp.autorouter.fixed_wiring import stamp_fixed_wiring

    pcb, circ, bound = _emit_recipe_board(tmp_path)
    text = pcb.read_text()
    # Simulate the post-import form: drop the numeric net table, rewrite every
    # copper net reference to the name form.
    import re as _re
    ids = {int(n): name for n, name in
           _re.findall(r'\(net\s+(\d+)\s+"([^"]*)"\)', text)}
    routedish = _re.sub(r'\(net\s+\d+\s+("[^"]*")\)', r"(net \1)", text)
    routedish = _re.sub(
        r"\(net (\d+)\)",
        lambda m: f'(net "{ids.get(int(m.group(1)), "?")}")', routedish)
    assert not _re.search(r'\(net\s+\d', routedish)  # numeric form is gone

    wires = [FixedWire(net="PMID", points=[(1.0, 1.0), (2.0, 1.0)],
                       width_mm=0.3, layer="F.Cu")]
    vias = [FixedVia(net="GND", at_mm=(3.0, 3.0)),
            FixedVia(net="NOT_A_NET", at_mm=(9.0, 9.0))]
    out = stamp_fixed_wiring(routedish, wires, vias)
    assert out != routedish                        # no longer a silent no-op
    tail = out[len(routedish) - 2:]
    assert '(net "PMID")' in tail and '(net "GND")' in tail
    assert "NOT_A_NET" not in out                  # unknown nets still skipped
    # classic numeric-table boards keep the numeric form (byte-stable contract)
    out_num = stamp_fixed_wiring(text, [], [FixedVia(net="GND", at_mm=(3.0, 3.0))])
    gnd_id = next(n for n, name in ids.items() if name == "GND")
    assert f"(net {gnd_id})" in out_num[len(text) - 2:]


def test_generate_empty_when_no_hot_loop(tmp_path):
    # A recipe with no hot_loop yields no fixed wiring.
    spec = json.loads(FIXTURE.read_text())
    spec["board"] = {"layers": 4, "fab_profile": "jlcpcb_4layer"}
    circ = parse_spec(spec)
    recipe = library_recipe("bq25622")
    recipe.hot_loop = []
    pcb = tmp_path / "b.kicad_pcb"
    build_pcb(parse_spec(spec), pcb, place_board=True)
    bound = bind_recipe(circ, recipe)[0]
    wires, vias = generate_hot_loop_wiring(bound, circ, pcb)
    assert wires == [] and vias == []


# --- live Freerouting round-trip -------------------------------------------


def _ses_net_wire_counts(ses: str) -> dict[str, int]:
    """net name → number of routed ``(wire …)`` clauses in a SES."""
    counts: dict[str, int] = {}
    for nm in re.finditer(r'\(net\s+"?([A-Za-z0-9_+\-/]+)"?', ses):
        name = nm.group(1)
        i, depth, inq = nm.start(), 0, False
        while i < len(ses):
            c = ses[i]
            if c == '"':
                inq = not inq
            elif not inq:
                depth += 1 if c == "(" else (-1 if c == ")" else 0)
                if c == ")" and depth == 0:
                    break
            i += 1
        counts[name] = counts.get(name, 0) + ses[nm.start():i + 1].count("(wire")
    return counts


@pytest.mark.freerouting
def test_freerouting_honors_fixed_wiring(tmp_path):
    """Freerouting accepts ``(type fix)`` wiring and treats the pinned net as
    existing copper — the D4 enabler. We route the real board once to get a valid
    routed segment, pin that exact segment as ``(type fix)``, re-route, and assert
    (a) the augmented route still succeeds and (b) the pinned net is *not* fully
    re-routed (Freerouting honoured the fixed copper rather than ripping it up).

    NB: Freerouting's SES carries only the wires it *added*, not the fixed input
    wiring — so D4's :func:`fixed_wiring.stamp_fixed_wiring` lands the hot loop on
    the board separately. This test verifies the router-side constraint only."""
    from kicad_mcp.autorouter.dsn_si import _UNIT_TO_UM
    from kicad_mcp.autorouter.freerouting import FreeroutingJarBackend

    be = FreeroutingJarBackend()
    ok, why = be.available()
    if not ok:
        pytest.skip(f"Freerouting not available: {why}")

    def route(dsn_path, out):
        out.mkdir(parents=True, exist_ok=True)
        return be.route(dsn_path, out, options={"passes": 8}, timeout_s=300)

    def ses_scale(ses):
        m = re.search(r"\(resolution\s+(\w+)\s+(\d+)", ses)
        return _UNIT_TO_UM.get(m.group(1).lower(), 1.0) / float(m.group(2)) if m else 1.0

    plain = tmp_path / "plain.dsn"
    plain.write_text(REAL_DSN.read_text())
    r0 = route(plain, tmp_path / "p")
    assert r0.ok, f"plain route failed: {r0.reason}"
    ses0 = Path(r0.ses_path).read_text()
    counts0 = _ses_net_wire_counts(ses0)

    # Pin the first routed segment of some net as (type fix).
    scale = ses_scale(ses0)
    pm = re.search(r"\(path\s+(\S+)\s+([\d.]+)\s+([-\d.\s]+?)\)", ses0)
    assert pm, "no routed path in plain SES"
    nm = ses0.rfind("(net ", 0, pm.start())
    net = re.match(r'\(net\s+"?([^"\s()]+)', ses0[nm:]).group(1)
    nums = [float(x) for x in pm.group(3).split()]
    pts_mm = [(nums[i] * scale / 1000.0, -nums[i + 1] * scale / 1000.0)
              for i in range(0, len(nums) - 1, 2)]
    assert len(pts_mm) >= 2
    pinned = FixedWire(net=net, layer=pm.group(1),
                       width_mm=float(pm.group(2)) * scale / 1000.0,
                       points=pts_mm, wire_type="fix")

    aug = tmp_path / "aug.dsn"
    aug.write_text(augment_dsn_text(plain.read_text(), fixed_wires=[pinned]))
    r1 = route(aug, tmp_path / "a")
    assert r1.ok, f"augmented route failed: {r1.reason}"     # router accepts fixed wiring
    counts1 = _ses_net_wire_counts(Path(r1.ses_path).read_text())
    # The pinned net is honoured as existing copper → fewer (often zero) wires the
    # router needs to add for it, vs the plain route.
    assert counts1.get(net, 0) < counts0.get(net, 0), \
        f"{net} re-routed despite fixed wiring (plain {counts0.get(net)} → aug {counts1.get(net)})"


# --- post-route zone pours (phase 17 s15-s16, rounds 7-11) ------------------


def test_stamp_zone_pours_structural(tmp_path):
    """Zones append in the board's own dialect: id-form boards get
    ``(net N)`` + ``(net_name …)``; outline points round-trip; no pours =
    byte-identical."""
    from kicad_mcp.autorouter.fixed_wiring import stamp_zone_pours
    pcb, circ, bound = _emit_recipe_board(tmp_path)
    text = pcb.read_text()
    out = stamp_zone_pours(text, [
        {"net": "GND", "layer": "F.Cu",
         "outline": [(0, 0), (10, 0), (10, 10), (0, 10)]},
        {"net": "PMID", "layer": "In2.Cu", "island_removal_mode": 1,
         "outline": [(2, 2), (8, 2), (8, 8), (2, 8)], "priority": 3},
    ])
    assert out.count("(zone") == text.count("(zone") + 2
    import re as _re
    gnd_id = int(_re.search(r'\(net\s+(\d+)\s+"GND"\)', text).group(1))
    assert f"(net {gnd_id})" in out and '(net_name "GND")' in out
    assert "(island_removal_mode 1)" in out and "(priority 3)" in out
    assert "(xy 10.0000 10.0000)" in out
    assert stamp_zone_pours(text, []) == text     # default-off byte-identical


def test_stamp_zone_pours_name_only_net_form():
    """Routed boards (post-SES) carry name-form nets and no numeric table —
    the zone must use ``(net "X")`` alone (measured working 2026-06-12)."""
    from kicad_mcp.autorouter.fixed_wiring import stamp_zone_pours
    board = '(kicad_pcb\n\t(segment\n\t\t(net "GND")\n\t)\n)\n'
    out = stamp_zone_pours(board, [
        {"net": "GND", "layer": "F.Cu",
         "outline": [(0, 0), (5, 0), (5, 5), (0, 5)]}])
    assert '(net "GND")' in out.split("(zone")[1]
    assert "net_name" not in out.split("(zone")[1]


def test_stamp_zone_pours_refill_bonds(tmp_path):
    """End-to-end: stamped pour + refill produces actual fill copper."""
    from kicad_mcp.autorouter.fixed_wiring import stamp_zone_pours_file
    from kicad_mcp.cli import KiCadCli
    pcb, circ, bound = _emit_recipe_board(tmp_path)
    before_filled = pcb.read_text().count("(filled_polygon")
    changed = stamp_zone_pours_file(pcb, [
        {"net": "GND", "layer": "B.Cu",
         "outline": [(140, 95), (158, 95), (158, 114), (140, 114)]}])
    assert changed
    KiCadCli().refill_zones(pcb)
    assert pcb.read_text().count("(filled_polygon") > before_filled


def test_planned_pour_outline_merges_all_net_pads(tmp_path):
    """The planned outline is ONE merged bbox over every pad of the net —
    rounds 9-11 measured that per-cluster islands leave a via-only link
    bonding a FLOATING island (closes nothing); the merge is the bridge."""
    from kicad_mcp.analysis.pdn import _parse_pads
    from kicad_mcp import sexpr
    from kicad_mcp.authoring.recipes.hot_loop import (
        _net_pad_positions, planned_pour_outline)
    pcb, circ, bound = _emit_recipe_board(tmp_path)
    outline = planned_pour_outline(circ, pcb, "GND", margin_mm=1.0)
    assert outline is not None and len(outline) == 4
    (x0, y0), _, (x1, y1), _ = outline
    pts = _net_pad_positions(circ, _parse_pads(sexpr.load(pcb)), "GND")
    assert pts
    for px, py in pts:
        assert x0 < px < x1 and y0 < py < y1
    assert planned_pour_outline(circ, pcb, "NO_SUCH_NET") is None


def test_net_pad_positions_excludes_ref_prefixes():
    """Phase 19 S2 — a power island hulls the power CLUSTER (IC pin + caps), not
    high-impedance taps. ``exclude_ref_prefixes`` drops pads by ref prefix (e.g.
    a feedback-divider resistor on the rail) so the outline stays compact rather
    than stretching across the IC to the tap — which voids around the
    intervening copper and fragments the fill (measured on the tps61235 VOUT/VIN
    rails; local_power_pour_specs now defaults to excluding ``("R",)``)."""
    from types import SimpleNamespace

    from kicad_mcp.authoring.recipes.hot_loop import _net_pad_positions

    net = SimpleNamespace(name="VOUT",
                          nodes=[("U1", "9"), ("C1", "1"), ("R5", "1")])
    circ = SimpleNamespace(nets=[net])
    def _p(xy):
        return SimpleNamespace(world_at=xy)
    pads = {("U1", "9"): _p((0.0, 0.0)), ("C1", "1"): _p((2.0, 0.0)),
            ("R5", "1"): _p((0.0, 10.0))}            # the divider tap, far off
    assert (0.0, 10.0) in _net_pad_positions(circ, pads, "VOUT")   # default: all
    kept = _net_pad_positions(circ, pads, "VOUT", exclude_ref_prefixes=("R",))
    assert (0.0, 10.0) not in kept                   # the R5 tap is excluded
    assert {(0.0, 0.0), (2.0, 0.0)} == set(kept)     # power cluster retained


def _spec(net, box, layer="F.Cu", prio=5):
    (x0, y0, x1, y1) = box
    return {"net": net, "layer": layer,
            "outline": [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], "priority": prio}


def test_dedistinct_no_overlap_keeps_base_priority():
    """SR-116 safety — islands that overlap nothing keep the base priority, so a
    board whose local pours don't collide stays fill- (and byte-) identical."""
    from kicad_mcp.authoring.recipes.hot_loop import _dedistinct_overlap_priorities
    specs = [_spec("VIN", (0, 0, 5, 5)), _spec("VOUT", (20, 0, 25, 5))]
    _dedistinct_overlap_priorities(specs, base=5)
    assert [s["priority"] for s in specs] == [5, 5]


def test_dedistinct_overlapping_specs_get_distinct_priorities():
    """Different-net islands that overlap must not share a priority (KiCad's
    'intersecting zones must have distinct priorities')."""
    from kicad_mcp.authoring.recipes.hot_loop import _dedistinct_overlap_priorities
    specs = [_spec("A", (0, 0, 6, 6)), _spec("B", (4, 4, 10, 10)),
             _spec("C", (5, 5, 12, 12))]
    _dedistinct_overlap_priorities(specs, base=5)
    prios = [s["priority"] for s in specs]
    assert prios == [5, 6, 7]                       # all three mutually overlap
    # a fourth island off on its own keeps base
    specs.append(_spec("D", (50, 50, 55, 55)))
    _dedistinct_overlap_priorities(specs, base=5)
    assert specs[-1]["priority"] == 5


def test_dedistinct_different_layers_never_conflict():
    """Overlap only matters within a layer — an F.Cu pour never bumps for a
    same-footprint In2.Cu pour."""
    from kicad_mcp.authoring.recipes.hot_loop import _dedistinct_overlap_priorities
    specs = [_spec("A", (0, 0, 6, 6), layer="F.Cu"),
             _spec("A", (0, 0, 6, 6), layer="In2.Cu")]
    _dedistinct_overlap_priorities(specs, base=5)
    assert [s["priority"] for s in specs] == [5, 5]


def test_dedistinct_avoids_existing_board_zone_priority():
    """SR-116 core — a post-route pour that overlaps a build-time zone of the
    SAME priority (adp5052's hot-loop PVIN2 F.Cu island) is bumped clear; one
    that overlaps a build zone at a DIFFERENT priority keeps base."""
    from kicad_mcp.authoring.recipes.hot_loop import _dedistinct_overlap_priorities
    existing = [({"F.Cu"}, (0, 0, 6, 6), 5),      # same layer + base priority
                ({"F.Cu"}, (20, 0, 26, 6), 3)]    # overlaps the second, prio 3
    specs = [_spec("PVIN2", (2, 2, 8, 8)),        # overlaps the prio-5 zone
             _spec("PVIN3", (22, 2, 24, 4))]      # overlaps only the prio-3 zone
    _dedistinct_overlap_priorities(specs, base=5, existing=existing)
    assert specs[0]["priority"] == 6              # bumped off the colliding 5
    assert specs[1]["priority"] == 5              # 3 != 5, so base is free


def test_existing_zone_boxes_reads_outline_layer_priority():
    """The reader pulls (layer, bbox, priority) from each zone's OUTLINE polygon
    — not its filled_polygon — from a routed name-form board."""
    from kicad_mcp.authoring.recipes.hot_loop import _existing_zone_boxes
    import tempfile, os
    board = (
        '(kicad_pcb\n'
        '  (zone (net "PVIN2") (layer "F.Cu") (priority 5)\n'
        '    (polygon (pts (xy 1 2) (xy 9 2) (xy 9 8) (xy 1 8)))\n'
        '    (filled_polygon (layer "F.Cu") (pts (xy 3 3) (xy 4 4))))\n'
        '  (zone (net "GND") (layers "In1.Cu" "B.Cu")\n'
        '    (polygon (pts (xy 0 0) (xy 20 0) (xy 20 20) (xy 0 20))))\n'
        ')\n')
    fd, path = tempfile.mkstemp(suffix=".kicad_pcb")
    os.write(fd, board.encode()); os.close(fd)
    try:
        boxes = _existing_zone_boxes(path)
    finally:
        os.unlink(path)
    by_layer = {frozenset(l): (b, p) for (l, b, p) in boxes}
    assert by_layer[frozenset({"F.Cu"})] == ((1.0, 2.0, 9.0, 8.0), 5)  # outline bbox, not fill
    assert by_layer[frozenset({"In1.Cu", "B.Cu"})][1] == 0             # no priority -> 0


def test_point_in_poly():
    from kicad_mcp.authoring.recipes.hot_loop import _point_in_poly
    sq = [(0, 0), (10, 0), (10, 10), (0, 10)]
    assert _point_in_poly((5, 5), sq)
    assert not _point_in_poly((15, 5), sq)
    assert not _point_in_poly((-1, 5), sq)


def test_net_filled_islands_reads_filled_polys():
    """SR-116 stitcher — islands come from each zone's ``filled_polygon`` (the
    fill), one entry per disconnected fragment, matched by net + layer."""
    from kicad_mcp.authoring.recipes.hot_loop import _net_filled_islands
    import sexpdata
    board = sexpdata.loads(
        '(kicad_pcb\n'
        '  (zone (net "SW1") (layer "F.Cu")\n'
        '    (polygon (pts (xy 0 0) (xy 9 0) (xy 9 9) (xy 0 9)))\n'
        '    (filled_polygon (layer "F.Cu") (pts (xy 0 0) (xy 3 0) (xy 3 3) (xy 0 3)))\n'
        '    (filled_polygon (layer "F.Cu") (pts (xy 6 6) (xy 8 6) (xy 8 8) (xy 6 8))))\n'
        '  (zone (net "SW1") (layer "In2.Cu")\n'
        '    (filled_polygon (layer "In2.Cu") (pts (xy 0 0) (xy 5 0) (xy 5 5) (xy 0 5)))))\n'
    )
    fcu = _net_filled_islands(board, "SW1", "F.Cu")
    assert len(fcu) == 2                                    # two F.Cu fragments
    assert len(_net_filled_islands(board, "SW1", "In2.Cu")) == 1   # layer-scoped
    assert _net_filled_islands(board, "PVIN4", "F.Cu") == []       # net-scoped


def test_stitch_candidates_via_then_bridge():
    """Candidates: vias offset around the stranded pad (inside the island) come
    first, then F.Cu bridges to the nearest pad on another same-net island."""
    from kicad_mcp.authoring.recipes.hot_loop import _stitch_candidates
    isl = [(0, 0), (10, 0), (10, 10), (0, 10)]
    others = [(isl, [(20, 5)])]      # a far island holding one same-net pad
    cands = _stitch_candidates(isl, (5, 5), others, "PVIN4",
                               layer="F.Cu", bridge_width_mm=0.2)
    vias = [v for (w, v) in cands if v]
    bridges = [w for (w, v) in cands if w]
    assert vias and bridges
    assert cands.index(([], vias[0])) < cands.index((bridges[0], []))  # vias first
    # every via lands inside the island
    for (_w, v) in cands:
        if v:
            assert _stitch_pt_in([isl][0], v[0][1])
    # the bridge connects the stranded pad to the other island's pad
    assert any(pts[0] == (5, 5) and (20, 5) in pts for (n, ly, wd, pts) in bridges[0])


def _stitch_pt_in(poly, pt):
    from kicad_mcp.authoring.recipes.hot_loop import _point_in_poly
    return _point_in_poly(pt, poly)


# --- SR-549: pour-island stitch — gate, padless islands, router vias ----------

def test_measure_stitch_counts_all_error_severities(tmp_path):
    """SR-549 — the accept gate's error count covers EVERY error-severity
    violation, not just ``clearance``. The clearance-only count was
    short-blind: a bridge wire crossing foreign nets added shorting_items +
    tracks_crossing yet passed the gate (measured, asset-tag board)."""
    from types import SimpleNamespace

    from kicad_mcp.authoring.recipes.hot_loop import _measure_stitch

    rep = SimpleNamespace(report={
        "unconnected_items": [{}],
        "violations": [
            {"type": "shorting_items", "severity": "error"},
            {"type": "tracks_crossing", "severity": "error"},
            {"type": "clearance", "severity": "error"},
            {"type": "hole_to_hole", "severity": "warning"},
        ],
    })

    class _Cli:
        def refill_zones(self, p, **_kw):
            return rep

        def drc(self, p, schematic_parity=False, **_kw):
            return rep

    u, c, znets = _measure_stitch(tmp_path / "x.kicad_pcb", _Cli())
    assert (u, c) == (1, 3)          # 3 errors counted, the warning is not
    assert znets == set()


def test_net_via_positions_resolves_id_form_refs(tmp_path):
    """SR-549 — SES-imported router vias carry id-form net refs (``(net 2)``);
    the island classifier must see them or a router-tied island is
    re-stitched. Name-form (stamped) vias keep working."""
    from kicad_mcp import sexpr
    from kicad_mcp.authoring.recipes.hot_loop import _net_via_positions

    pcb = tmp_path / "t.kicad_pcb"
    pcb.write_text(
        '(kicad_pcb (version 20241229) (generator test)\n'
        '  (net 0 "") (net 2 "GND") (net 3 "VCC")\n'
        '  (via (at 1 1) (size 0.6) (drill 0.3) (net 2))\n'
        '  (via (at 2 2) (size 0.6) (drill 0.3) (net "GND"))\n'
        '  (via (at 3 3) (size 0.6) (drill 0.3) (net 3))\n'
        ')\n')
    pts = _net_via_positions(sexpr.load(pcb), "GND")
    assert (1.0, 1.0) in pts and (2.0, 2.0) in pts       # id-form AND name-form
    assert (3.0, 3.0) not in pts                          # foreign id excluded


def test_poly_interior_point_convex_and_concave():
    from kicad_mcp.authoring.recipes.hot_loop import (
        _point_in_poly,
        _poly_interior_point,
    )
    square = [(0, 0), (10, 0), (10, 10), (0, 10)]
    assert _poly_interior_point(square) == (5.0, 5.0)
    # a C-shape whose vertex centroid falls in the notch (outside the copper)
    cshape = [(0, 0), (10, 0), (10, 3), (3, 3), (3, 7), (10, 7), (10, 10), (0, 10)]
    p = _poly_interior_point(cshape)
    assert _point_in_poly(p, cshape)


def test_stitch_candidates_padless_is_via_only_with_interior(monkeypatch):
    """SR-549 — a padless island (routed-GND fill pocket, no pad) gets
    island-interior via candidates and NO bridges (a bridge leg must terminate
    at a pad, which a padless island cannot offer)."""
    from kicad_mcp.authoring.recipes.hot_loop import (
        _point_in_poly,
        _poly_interior_point,
        _stitch_candidates,
    )
    isl = [(0, 0), (10, 0), (10, 10), (0, 10)]
    anchor = _poly_interior_point(isl)
    others = [(isl, [(20, 5)])]
    cands = _stitch_candidates(isl, anchor, others, "GND",
                               layer="F.Cu", bridge_width_mm=0.2, bridges=False)
    assert cands, "via candidates expected"
    assert all(v and not w for (w, v) in cands)          # via-only
    for (_w, v) in cands:
        assert _point_in_poly(v[0][1], isl)              # all inside the island
    assert any(v[0][1] == anchor for (_w, v) in cands)   # the interior anchor
    # pad-bearing islands still offer bridges after the vias
    cands_b = _stitch_candidates(isl, (5, 5), others, "GND",
                                 layer="F.Cu", bridge_width_mm=0.2)
    assert any(w for (w, _v) in cands_b)

# --- SR-612: orphan fill islands off the routing residual ---------------------

def test_local_power_pour_specs_emit_island_removal_mode_zero(tmp_path):
    """SR-612 — the local power pour hull ships at ``island_removal_mode 0``:
    KiCad drops orphan fill slivers (no pad/via/track) at fill time, so a pure
    hull-vs-foreign-copper artifact can no longer land in ``unconnected_items``
    (the routing-residual metric) or ``isolated_copper``. The phase-18
    fragmentation signal moves to :func:`pour_fragmentation`."""
    from kicad_mcp.authoring.recipes.hot_loop import local_power_pour_specs
    pcb, circ, _bound = _emit_recipe_board(tmp_path)
    specs = local_power_pour_specs(circ, pcb, ["VBUS", "SYS"], margin_mm=0.5)
    assert specs, "fixture nets must resolve to pour specs"
    for s in specs:
        assert s["island_removal_mode"] == 0, s


_FRAG_PCB = """(kicad_pcb (version 20241229) (generator test)
  (net 0 "") (net 1 "VOUT1") (net 2 "VOUT2")
  (zone (net 1) (net_name "VOUT1") (layers "F.Cu")
    (polygon (pts (xy 0 0) (xy 10 0) (xy 10 10) (xy 0 10)))
    (filled_polygon (layer "F.Cu")
      (pts (xy 0 0) (xy 4 0) (xy 4 4) (xy 0 4)))
    (filled_polygon (layer "F.Cu")
      (pts (xy 6 6) (xy 9 6) (xy 9 9) (xy 6 9)))
    (filled_polygon (layer "B.Cu")
      (pts (xy 0 0) (xy 1 0) (xy 1 1) (xy 0 1)))
  )
  (zone (net 2) (net_name "VOUT2") (layers "F.Cu")
    (polygon (pts (xy 20 0) (xy 30 0) (xy 30 10) (xy 20 10)))
    (filled_polygon (layer "F.Cu")
      (pts (xy 20 0) (xy 24 0) (xy 24 4) (xy 20 4)))
  )
  (zone (net 0) (net_name "") (layers "F.Cu")
    (polygon (pts (xy 40 0) (xy 50 0) (xy 50 10) (xy 40 10)))
  )
)
"""


def test_pour_fragmentation_counts_filled_islands(tmp_path):
    """``pour_fragmentation`` = per-net filled-island count on the given layer:
    >1 means the pour couldn't form one connected island (the phase-18 signal),
    an unfilled zone reports nothing, and other layers don't leak in."""
    from kicad_mcp.authoring.recipes.hot_loop import pour_fragmentation
    pcb = tmp_path / "frag.kicad_pcb"
    pcb.write_text(_FRAG_PCB)
    frag = pour_fragmentation(pcb, ["VOUT1", "VOUT2", "VOUT3"])
    assert frag == {"VOUT1": 2, "VOUT2": 1}     # B.Cu island NOT counted;
    assert "VOUT3" not in frag                  # absent net reports nothing
    assert pour_fragmentation(pcb, ["VOUT1"], layer="B.Cu") == {"VOUT1": 1}

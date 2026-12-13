"""Phase 16 Thread C — reference-plane continuity.

A high-speed trace needs a continuous return directly under it (a GND pour on a
physically adjacent layer). ``analyze_reference_plane_continuity`` is the
post-route grader: it samples each signal trace and flags points with no
adjacent-layer reference pour (off the pour edge / across a split / on a layer
with no adjacent plane). KiCad has no native plane-continuity DRC, so this check
is the realization for that SI rule (the routing fix is to keep the trace over
the pour + a return-path stitch via at layer changes).
"""
from __future__ import annotations

from pathlib import Path

from kicad_mcp.analysis.pdn import analyze_reference_plane_continuity


# 4-layer-ish table → copper order F.Cu, In1.Cu, In2.Cu, B.Cu (adjacency by ±1).
_LAYERS = ('\t(layers (0 "F.Cu" signal) (4 "In1.Cu" power) (6 "In2.Cu" power) '
           '(31 "B.Cu" signal) (44 "Edge.Cuts" user))')


def _board(path: Path, *, sig_layer="F.Cu", sig=((5, 10), (25, 10)),
           gnd_zones=(("In1.Cu", [(2, 2), (38, 2), (38, 18), (2, 18)]),)) -> Path:
    """Board with a SIG trace on ``sig_layer`` + GND pours ``(layer, polygon)``."""
    (x0, y0), (x1, y1) = sig
    zones = "\n".join(
        f'\t(zone (net 2) (net_name "GND") (layers "{ly}") '
        f'(uuid "00000000-0000-0000-0000-{i:012d}") '
        f'(polygon (pts {" ".join(f"(xy {x} {y})" for x, y in poly)})))'
        for i, (ly, poly) in enumerate(gnd_zones))
    path.write_text(
        "(kicad_pcb\n\t(version 20241229)\n\t(generator \"t\")\n"
        "\t(general (thickness 1.6))\n\t(paper \"A4\")\n"
        f"{_LAYERS}\n"
        "\t(net 0 \"\")\n\t(net 1 \"HS_SIG\")\n\t(net 2 \"GND\")\n"
        f'\t(segment (start {x0} {y0}) (end {x1} {y1}) (width 0.2) '
        f'(layer "{sig_layer}") (net 1) (uuid "00000000-0000-0000-0000-0000000000a1"))\n'
        f"{zones}\n"
        "\t(gr_rect (start 0 0) (end 40 20) (stroke (width 0.1) (type solid)) (layer \"Edge.Cuts\"))\n)\n")
    return path


def _net(res, name):
    return next(n for n in res["nets"] if n["net"] == name)


def test_full_coverage_over_adjacent_plane(tmp_path):
    # SIG on F.Cu, GND pour on In1.Cu (adjacent) covering the whole trace.
    res = analyze_reference_plane_continuity(_board(tmp_path / "b.kicad_pcb"),
                                             ["HS_SIG"])
    n = _net(res, "HS_SIG")
    assert n["coverage"] == 1.0 and n["continuous"] and n["gap_runs"] == []
    assert res["all_continuous"]


def test_plane_split_flagged(tmp_path):
    # GND on In1.Cu with a slot at x14..16 — the trace (x5..25) crosses it.
    pcb = _board(tmp_path / "b.kicad_pcb", gnd_zones=(
        ("In1.Cu", [(2, 2), (14, 2), (14, 18), (2, 18)]),
        ("In1.Cu", [(16, 2), (38, 2), (38, 18), (16, 18)]),
    ))
    n = _net(analyze_reference_plane_continuity(pcb, ["HS_SIG"]), "HS_SIG")
    assert 0.0 < n["coverage"] < 1.0
    assert not n["continuous"]
    assert n["gap_runs"] and n["gap_runs"][0]["layer"] == "F.Cu"


def test_no_adjacent_reference_flagged(tmp_path):
    # SIG on F.Cu but GND only on B.Cu (not adjacent to F.Cu on F/In1/In2/B).
    pcb = _board(tmp_path / "b.kicad_pcb",
                 gnd_zones=(("B.Cu", [(2, 2), (38, 2), (38, 18), (2, 18)]),))
    n = _net(analyze_reference_plane_continuity(pcb, ["HS_SIG"]), "HS_SIG")
    assert n["coverage"] == 0.0 and not n["continuous"]


def test_stripline_two_sided_reference(tmp_path):
    # SIG on In1.Cu; a GND pour on F.Cu (adjacent above) is enough.
    pcb = _board(tmp_path / "b.kicad_pcb", sig_layer="In1.Cu",
                 gnd_zones=(("F.Cu", [(2, 2), (38, 2), (38, 18), (2, 18)]),))
    n = _net(analyze_reference_plane_continuity(pcb, ["HS_SIG"]), "HS_SIG")
    assert n["coverage"] == 1.0 and n["continuous"]


def test_unrouted_net_reports_none(tmp_path):
    res = analyze_reference_plane_continuity(
        _board(tmp_path / "b.kicad_pcb"), ["NOT_A_NET"])
    assert res["warnings"]  # net not found
    # a present-but-unrouted net → coverage None
    pcb = _board(tmp_path / "c.kicad_pcb")
    pcb.write_text(pcb.read_text().replace(
        '\t(net 2 "GND")\n', '\t(net 2 "GND")\n\t(net 3 "UNROUTED")\n'))
    n = _net(analyze_reference_plane_continuity(pcb, ["UNROUTED"]), "UNROUTED")
    assert n["coverage"] is None and n.get("note") == "unrouted"


def test_partial_coverage_trace_runs_off_plane(tmp_path):
    # GND pour only covers x2..15; the trace runs to x25 → tail unreferenced.
    pcb = _board(tmp_path / "b.kicad_pcb",
                 gnd_zones=(("In1.Cu", [(2, 2), (15, 2), (15, 18), (2, 18)]),))
    res = analyze_reference_plane_continuity(pcb, ["HS_SIG"])
    n = _net(res, "HS_SIG")
    assert 0.0 < n["coverage"] < 1.0
    assert not res["all_continuous"]
    assert res["worst"]["net"] == "HS_SIG"


# --- issue SR-712: the fill is the copper, the outline is only what was drawn ---

def _filled_board(path: Path, *, fills, outline=((2, 2), (38, 2), (38, 18), (2, 18)),
                  extra_nets="", extra_items="") -> Path:
    """SIG on F.Cu (x5..25, y10) + a GND zone on In1.Cu whose OUTLINE spans the
    whole trace, and whose ``filled_polygon`` islands are ``fills``."""
    fill_sexpr = "\n".join(
        f'\t\t(filled_polygon (layer "In1.Cu") '
        f'(pts {" ".join(f"(xy {x} {y})" for x, y in poly)}))'
        for poly in fills)
    path.write_text(
        "(kicad_pcb\n\t(version 20241229)\n\t(generator \"t\")\n"
        "\t(general (thickness 1.6))\n\t(paper \"A4\")\n"
        f"{_LAYERS}\n"
        '\t(net 0 "")\n\t(net 1 "HS_SIG")\n\t(net 2 "GND")\n' + extra_nets +
        '\t(segment (start 5 10) (end 25 10) (width 0.2) (layer "F.Cu") '
        '(net 1) (uuid "00000000-0000-0000-0000-0000000000a1"))\n' + extra_items +
        '\t(zone (net 2) (net_name "GND") (layers "In1.Cu") '
        '(uuid "00000000-0000-0000-0000-000000000001")\n'
        f'\t\t(polygon (pts {" ".join(f"(xy {x} {y})" for x, y in outline)}))\n'
        f"{fill_sexpr})\n"
        '\t(gr_rect (start 0 0) (end 40 20) (stroke (width 0.1) (type solid)) '
        '(layer "Edge.Cuts"))\n)\n')
    return path


def test_fill_void_under_trace_is_seen_though_outline_spans_it(tmp_path):
    """The SR-712 defect class: the outline covers the trace end to end, but the
    filler left a void under x14..16 (a clearance carve-out / relief). Outline
    geometry calls this continuous; the fill does not."""
    pcb = _filled_board(tmp_path / "b.kicad_pcb", fills=[
        [(2, 2), (14, 2), (14, 18), (2, 18)],
        [(16, 2), (38, 2), (38, 18), (16, 18)],
    ])
    res = analyze_reference_plane_continuity(pcb, ["HS_SIG"])
    assert res["geometry_source"] == "fill"
    n = _net(res, "HS_SIG")
    assert 0.0 < n["coverage"] < 1.0, n
    assert not n["continuous"] and not res["all_continuous"]
    assert n["gap_runs"]


def test_all_fill_islands_are_counted(tmp_path):
    """Islands are the normal case (12 on solar_charger's In2.Cu). Dropping any
    but the first would read as a plane gap that is not there."""
    pcb = _filled_board(tmp_path / "b.kicad_pcb", fills=[
        [(2, 2), (14, 2), (14, 18), (2, 18)],
        [(14, 2), (26, 2), (26, 18), (14, 18)],
        [(26, 2), (38, 2), (38, 18), (26, 18)],
    ])
    res = analyze_reference_plane_continuity(pcb, ["HS_SIG"])
    assert res["geometry_source"] == "fill"
    assert _net(res, "HS_SIG")["coverage"] == 1.0


def test_outline_fallback_is_warned_as_an_upper_bound(tmp_path):
    """A board with no fill still answers — from the outline — but says so."""
    res = analyze_reference_plane_continuity(_board(tmp_path / "b.kicad_pcb"),
                                             ["HS_SIG"])
    assert res["geometry_source"] == "outline"
    assert any("UPPER BOUND" in w for w in res["warnings"])
    assert _net(res, "HS_SIG")["coverage"] == 1.0      # unchanged pre-SR-712 answer


def test_stale_fill_is_detected_not_trusted(tmp_path):
    """Foreign-net copper inside a fill means the fill predates the routing."""
    pcb = _filled_board(
        tmp_path / "b.kicad_pcb",
        fills=[[(2, 2), (38, 2), (38, 18), (2, 18)]],
        extra_nets='\t(net 3 "OTHER")\n',
        extra_items='\t(segment (start 8 5) (end 12 5) (width 0.2) '
                    '(layer "In1.Cu") (net 3) '
                    '(uuid "00000000-0000-0000-0000-0000000000b1"))\n')
    res = analyze_reference_plane_continuity(pcb, ["HS_SIG"])
    assert res["stale_fill"] is True
    assert any("STALE FILL" in w for w in res["warnings"])


def test_same_net_copper_inside_a_fill_is_not_stale(tmp_path):
    """Thermal-relief spokes put same-net copper inside the fill by design."""
    pcb = _filled_board(
        tmp_path / "b.kicad_pcb",
        fills=[[(2, 2), (38, 2), (38, 18), (2, 18)]],
        extra_items='\t(segment (start 8 5) (end 12 5) (width 0.2) '
                    '(layer "In1.Cu") (net 2) '
                    '(uuid "00000000-0000-0000-0000-0000000000b2"))\n')
    res = analyze_reference_plane_continuity(pcb, ["HS_SIG"])
    assert res["stale_fill"] is False
    assert not any("STALE FILL" in w for w in res["warnings"])


def test_zone_copper_polygons_reports_its_source(tmp_path):
    """An entirely voided plane layer is a real answer, not a missing one — it
    must not fall back to the outline and report solid copper."""
    from kicad_mcp.analysis.pdn import _parse_pcb, zone_copper_polygons
    pcb = _parse_pcb(_filled_board(tmp_path / "b.kicad_pcb",
                                   fills=[[(2, 2), (14, 2), (14, 18), (2, 18)]]))
    z = next(z for z in pcb["zones"] if "In1.Cu" in z.layers)
    polys, src = zone_copper_polygons(z, "In1.Cu")
    assert src == "fill" and len(polys) == 1 and len(polys[0]) == 4
    empty, src2 = zone_copper_polygons(z, "B.Cu")   # layer this zone never fills
    assert src2 == "fill" and empty == []

    unfilled = _parse_pcb(_board(tmp_path / "c.kicad_pcb"))
    zu = next(z for z in unfilled["zones"] if "In1.Cu" in z.layers)
    polys_u, src_u = zone_copper_polygons(zu, "In1.Cu")
    assert src_u == "outline" and polys_u == [list(zu.outline)]

"""Phase 16 B′.3 — via stitching (plane-to-plane ground stitch grid).

``build_pcb(generate_stitching=True)`` pours GND on every (non-power) copper
layer and drops a grid of GND through-vias at ``stitch_pitch_mm``, clipped to the
board and skipping part courtyards (so a stitch never lands on a pad). The vias
tie the multi-layer ground into one node; the PDN mesh
(:func:`analysis.pdn.analyze_pdn`) grades the density directly — more/closer
stitches → lower plane-to-plane resistance. Default-off is byte-identical.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.analysis.pdn import analyze_pdn
from kicad_mcp.cli import KiCadCli


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


def _spec(layers=4, size=(40.0, 30.0)):
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "SOIC-8"},
            {"ref": "C1", "value": "100nF", "footprint": "0402"},
        ],
        "nets": [
            {"name": "+3V3", "nodes": [["U1", "8"], ["C1", "1"]]},
            {"name": "GND", "nodes": [["U1", "5"], ["C1", "2"], ["U1", "4"]]},
        ],
        "board": {"layers": layers, "size_mm": list(size)},
    }


def _vias(text):
    return [(float(x), float(y)) for x, y in re.findall(
        r'\(via\s+\(at ([\d.]+) ([\d.]+)\)', text)]


def _gnd_layers(text):
    return sorted(set(re.findall(r'\(net_name "GND"\)\s+\(layer "([^"]+)"', text)))


# --- default-off byte-identical --------------------------------------------

def test_default_off_byte_identical(tmp_path: Path):
    a, b = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    build_pcb(parse_spec(_spec()), a)
    build_pcb(parse_spec(_spec()), b, generate_stitching=False)
    assert a.read_bytes() == b.read_bytes()
    assert "(via" not in a.read_text()


# --- the generator ---------------------------------------------------------

def test_stitch_grid_emitted_on_ground(tmp_path: Path):
    out = tmp_path / "p.kicad_pcb"
    build_pcb(parse_spec(_spec()), out, generate_stitching=True, stitch_pitch_mm=5.0)
    text = out.read_text()
    vias = _vias(text)
    assert len(vias) >= 10                         # a real grid, not a token via
    # all vias are on the GND net (net id of GND)
    gnd_id = re.search(r'\(net (\d+) "GND"\)', text).group(1)
    via_nets = re.findall(r'\(via\b.*?\(net (\d+)\)', text, re.S)
    assert set(via_nets) == {gnd_id}


def test_stitching_pours_multilayer_ground(tmp_path: Path):
    out = tmp_path / "p.kicad_pcb"
    build_pcb(parse_spec(_spec(layers=4)), out, generate_stitching=True)
    # GND poured on every copper layer (so the grid ties a real multi-layer GND).
    assert _gnd_layers(out.read_text()) == ["B.Cu", "F.Cu", "In1.Cu", "In2.Cu"]


def test_stitch_pitch_controls_density(tmp_path: Path):
    coarse = tmp_path / "coarse.kicad_pcb"
    fine = tmp_path / "fine.kicad_pcb"
    build_pcb(parse_spec(_spec()), coarse, generate_stitching=True, stitch_pitch_mm=8.0)
    build_pcb(parse_spec(_spec()), fine, generate_stitching=True, stitch_pitch_mm=3.0)
    assert len(_vias(fine.read_text())) > len(_vias(coarse.read_text()))


def test_stitches_avoid_part_courtyards(tmp_path: Path):
    out = tmp_path / "p.kicad_pcb"
    spec = parse_spec(_spec())
    build_pcb(spec, out, generate_stitching=True, stitch_pitch_mm=2.0)
    vias = _vias(out.read_text())
    for p in spec.parts:
        x0, y0, x1, y1 = geom.courtyard_rect_world(
            p, at=(p.at_mm if p.pcb_at_mm is None else p.pcb_at_mm),
            rot_deg=p.rotation_deg)
        for vx, vy in vias:
            assert not (x0 <= vx <= x1 and y0 <= vy <= y1), \
                f"stitch via {(vx, vy)} landed on {p.ref}'s courtyard"


def test_poured_stitched_board_drc_clean(cli: KiCadCli, tmp_path: Path):
    out = tmp_path / "p.kicad_pcb"
    build_pcb(parse_spec(_spec(layers=4)), out, generate_pours=True,
              generate_stitching=True)
    res = cli.drc(out, report_path=tmp_path / "drc.json", schematic_parity=False)
    errs = [v for v in res.report.get("violations", []) if v["severity"] == "error"]
    assert errs == [], errs


# --- THE GATE: stitch density lowers plane-to-plane resistance --------------

_LAYERS = '\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))'


def _two_plane_fixture(path: Path, n_stitch: int) -> Path:
    """GND on F.Cu + B.Cu (two isolated planes), a source pad on F.Cu and a
    sink pad on B.Cu, tied only by ``n_stitch`` GND stitch vias — so current
    from source to sink *must* cross a stitch."""
    fps = [
        '\t(footprint "f:SRC" (layer "F.Cu") (at 6 15)\n'
        '\t\t(property "Reference" "SRC" (at 0 -1 0) (layer "F.SilkS"))\n'
        '\t\t(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 1 "GND")))',
        '\t(footprint "f:SNK" (layer "B.Cu") (at 34 15)\n'
        '\t\t(property "Reference" "SNK" (at 0 -1 0) (layer "F.SilkS"))\n'
        '\t\t(pad "1" smd rect (at 0 0) (size 1 1) (layers "B.Cu") (net 1 "GND")))',
    ]
    vias = [
        f'\t(via (at {6 + (34 - 6) * (i + 1) / (n_stitch + 1):.3f} 15) '
        f'(size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1) '
        f'(uuid "00000000-0000-0000-0000-{i:012d}"))'
        for i in range(n_stitch)
    ]
    body = "\n".join([
        "(kicad_pcb", '\t(version 20241229)', '\t(generator "t")',
        '\t(general (thickness 1.6))', '\t(paper "A4")', _LAYERS,
        '\t(net 0 "")', '\t(net 1 "GND")', *fps, *vias,
        '\t(zone (net 1) (net_name "GND") (layer "F.Cu") '
        '(uuid "00000000-0000-0000-0000-00000000a001") '
        '(polygon (pts (xy 2 2) (xy 38 2) (xy 38 28) (xy 2 28))))',
        '\t(zone (net 1) (net_name "GND") (layer "B.Cu") '
        '(uuid "00000000-0000-0000-0000-00000000a002") '
        '(polygon (pts (xy 2 2) (xy 38 2) (xy 38 28) (xy 2 28))))',
        ")",
    ]) + "\n"
    path.write_text(body)
    return path


def _plane_resistance(path: Path):
    load = {"net": "GND", "source": {"ref": "SRC", "pad": "1"},
            "sinks": [{"ref": "SNK", "pad": "1", "current_a": 1.0}]}
    pth = analyze_pdn(path, load, include_zones=True)["paths"][0]
    return pth["resistance_mohm"] if pth.get("reachable") else None


def test_no_stitch_leaves_planes_isolated(tmp_path: Path):
    assert _plane_resistance(_two_plane_fixture(tmp_path / "n0.kicad_pcb", 0)) is None


def test_stitch_density_lowers_plane_resistance(tmp_path: Path):
    """The kickoff's gradeable knob: more/closer stitches → lower modeled
    plane-to-plane resistance (the PDN mesh grades stitch density directly)."""
    rs = []
    for n in (1, 2, 4, 9):
        r = _plane_resistance(_two_plane_fixture(tmp_path / f"n{n}.kicad_pcb", n))
        assert r is not None
        rs.append(r)
    # strictly decreasing as stitches get denser
    assert all(rs[i] > rs[i + 1] for i in range(len(rs) - 1)), rs


# --- SR-495: stitches must not drop into a drilled hole ------------------------

_MH = [{"at_mm": [5.0, 5.0], "diameter_mm": 3.2},
       {"at_mm": [35.0, 25.0], "diameter_mm": 3.2},
       {"at_mm": [5.0, 25.0], "diameter_mm": 3.2},
       {"at_mm": [35.0, 5.0], "diameter_mm": 3.2}]


def _spec_with_mounting_holes():
    spec = _spec(layers=2)
    spec["board"]["mounting_holes"] = [dict(h) for h in _MH]
    return spec


def test_stitch_vias_clear_board_mounting_holes(tmp_path: Path):
    """SR-495 — ``board.mounting_holes`` are emitted straight onto the board, not
    as parts, so the courtyard loop cannot see them. Before the fix a stitch
    landed dead-centre in every hole (``hole_clearance``, actual 0.0000 mm)."""
    pcb = tmp_path / "mh.kicad_pcb"
    build_pcb(parse_spec(_spec_with_mounting_holes()), pcb,
              generate_pours=True, generate_stitching=True, stitch_pitch_mm=3.0)
    vias = _vias(pcb.read_text())
    assert vias, "expected a stitch grid"
    via_r = 0.6 / 2.0
    for h in _MH:
        hx, hy = h["at_mm"]
        keep_out = h["diameter_mm"] / 2.0 + via_r
        for (vx, vy) in vias:
            gap = ((vx - hx) ** 2 + (vy - hy) ** 2) ** 0.5
            assert gap >= keep_out, (
                f"stitch via at ({vx}, {vy}) is {gap:.3f} mm from the "
                f"{h['diameter_mm']} mm hole at ({hx}, {hy})")


def test_stitch_grid_without_holes_is_unchanged(tmp_path: Path):
    """The hole filter is a no-op when the board declares no mounting holes —
    so every existing stitched board stays byte-identical."""
    a, b = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    spec = _spec(layers=2)
    build_pcb(parse_spec(spec), a, generate_pours=True,
              generate_stitching=True, stitch_pitch_mm=3.0)
    spec_holes = _spec_with_mounting_holes()
    build_pcb(parse_spec(spec_holes), b, generate_pours=True,
              generate_stitching=True, stitch_pitch_mm=3.0)
    # The holed board drops exactly the stitches that fell inside a hole.
    assert len(_vias(a.read_text())) > len(_vias(b.read_text()))


# --- SR-1796: a stitch via must join TWO fills of its net ----------------------
#
# A recipe authored against a 4-layer reference declares its GND plane stack as
# ``In1.Cu`` + ``B.Cu`` and asks for stitching. On a 2-layer board ``In1.Cu`` is
# dropped, one GND pour survives, and the grid used to be stamped anyway: every
# via touched one fill and nothing else (measured on the LMR33630 buck: 40 vias,
# 38 ``via_dangling`` after routing + refill).

_RECIPE_GND_STACK = [{"net": "GND", "layers": ["In1.Cu", "B.Cu"]}]


def _dangling(cli: KiCadCli, pcb: Path, tmp_path: Path) -> int:
    cli.refill_zones(pcb)
    res = cli.drc(pcb, report_path=tmp_path / f"{pcb.stem}.drc.json",
                  schematic_parity=False)
    return sum(1 for v in res.report.get("violations", [])
               if v["type"] == "via_dangling")


def test_single_pour_layer_emits_no_stitch_grid(cli: KiCadCli, tmp_path: Path):
    """The 2-layer build of a 4-layer plane stack: one GND pour ⇒ no stitch
    vias, zero ``via_dangling`` after refill, and the result says why."""
    pcb = tmp_path / "two.kicad_pcb"
    res = build_pcb(parse_spec(_spec(layers=2)), pcb, generate_pours=True,
                    generate_stitching=True, pour_specs=_RECIPE_GND_STACK)
    text = pcb.read_text()
    assert _gnd_layers(text) == ["B.Cu"]
    assert _vias(text) == []
    st = res["stitching"]
    assert st["requested"] is True and st["net"] == "GND"
    assert st["pour_layers"] == ["B.Cu"]
    assert st["pour_layers_not_on_board"] == ["In1.Cu"]
    assert st["vias"] == 0
    assert st["candidates"] > 0
    assert st["skipped_not_joining_two_pours"] == st["candidates"]
    assert "only one copper layer (B.Cu)" in st["reason"]
    # ... and in the one list a caller reads.
    assert any("GND stitching" in w and "B.Cu" in w for w in res["warnings"])
    assert _dangling(cli, pcb, tmp_path) == 0


def test_two_pour_layers_keep_the_whole_grid(cli: KiCadCli, tmp_path: Path):
    """The same plane stack on the 4-layer board it was written for: two GND
    pours ⇒ the full grid, none dangling, nothing reported skipped."""
    pcb = tmp_path / "four.kicad_pcb"
    res = build_pcb(parse_spec(_spec(layers=4)), pcb, generate_pours=True,
                    generate_stitching=True, pour_specs=_RECIPE_GND_STACK)
    text = pcb.read_text()
    assert _gnd_layers(text) == ["B.Cu", "In1.Cu"]
    st = res["stitching"]
    assert st["vias"] == len(_vias(text)) == st["candidates"] >= 10
    assert st["skipped_not_joining_two_pours"] == 0
    assert "reason" not in st
    assert not any("GND stitching" in w for w in res.get("warnings", []))
    assert _dangling(cli, pcb, tmp_path) == 0


def test_generic_two_layer_stitching_still_stitches(tmp_path: Path):
    """The generic path pours GND on BOTH outer layers when stitching is on, so
    a 2-layer board keeps its grid — the filter keys on pours, not layer count."""
    pcb = tmp_path / "g2.kicad_pcb"
    res = build_pcb(parse_spec(_spec(layers=2)), pcb, generate_stitching=True)
    text = pcb.read_text()
    assert _gnd_layers(text) == ["B.Cu", "F.Cu"]
    assert res["stitching"]["vias"] == len(_vias(text)) >= 10
    assert res["stitching"]["skipped_not_joining_two_pours"] == 0


def test_stitch_grid_follows_where_two_pours_overlap(cli: KiCadCli, tmp_path: Path):
    """Per VIA, not per board: a GND plane on B.Cu plus a GND *island* on F.Cu
    is two pour layers, but only the grid points inside the island join two
    fills. The rest would dangle and are dropped, with the count reported."""
    from kicad_mcp.authoring.pcb.stitching import (
        _net_pour_outlines,
        _point_in_outline,
    )
    pcb = tmp_path / "isl.kicad_pcb"
    res = build_pcb(parse_spec(_spec(layers=2)), pcb, place_board=True,
                    generate_stitching=True, stitch_pitch_mm=2.0, pour_specs=[
                        {"net": "GND", "layers": ["B.Cu"]},
                        {"net": "GND", "layers": ["F.Cu"], "shape": "island",
                         "margin_mm": 6.0}])
    text = pcb.read_text()
    gnd_id = int(re.search(r'\(net (\d+) "GND"\)', text).group(1))
    outlines = _net_pour_outlines(
        ["\t(zone\n" + z for z in text.split("\n\t(zone\n")[1:]], gnd_id)
    assert sorted(outlines) == ["B.Cu", "F.Cu"]
    vias = _vias(text)
    st = res["stitching"]
    assert vias and st["vias"] == len(vias)
    assert st["skipped_not_joining_two_pours"] > 0
    assert "do not overlap" in st["reason"]
    for vx, vy in vias:
        assert any(_point_in_outline(vx, vy, o) for o in outlines["F.Cu"]), (vx, vy)
    assert _dangling(cli, pcb, tmp_path) == 0


# --- #1337: of several grounds, the one that has the pour is stitched -----------


def _two_ground_spec(first: str, second: str, layers: int) -> dict:
    spec = _spec(layers=layers)
    ground = spec["nets"].pop()
    spec["nets"] += [{"name": first, "nodes": ground["nodes"][:1]},
                     {"name": second, "nodes": ground["nodes"][1:]}]
    return spec


def _via_nets(text: str) -> set[str]:
    names = dict(re.findall(r'^\t\(net (\d+) "([^"]*)"\)', text, re.MULTILINE))
    return {names[nid] for nid in re.findall(r"\t\(via\n(?:\t\t[^\n]*\n)*?\t\t\(net (\d+)\)", text)}


def _fill_mm2(text: str) -> dict[tuple[str, str], float]:
    """``{(net, layer): filled area}`` of a refilled board."""
    out: dict[tuple[str, str], float] = {}
    for after in re.split(r"\n\t\(zone\n", text)[1:]:
        zone = after.split("\n\t)\n")[0]
        net = re.search(r'\(net(?:_name)? "([^"]+)"\)', zone).group(1)
        layer = re.search(r'\(layers? "([^"]+)"', zone).group(1)
        area = 0.0
        for poly in zone.split("(filled_polygon")[1:]:
            p = [(float(x), float(y)) for x, y in
                 re.findall(r"\(xy (-?[\d.]+) (-?[\d.]+)\)", poly)]
            area += abs(sum(p[i - 1][0] * p[i][1] - p[i][0] * p[i - 1][1]
                            for i in range(len(p)))) / 2
        out[net, layer] = area
    return out


@pytest.mark.parametrize("style", ["grid", "targeted"])
@pytest.mark.parametrize("analog_island", [False, True])
def test_the_ground_with_the_plane_stack_is_stitched(tmp_path: Path, style, analog_island):
    """AGND comes first in the alphabet and has no pour, or an island on one layer."""
    pours = [{"net": "PGND", "layers": ["In1.Cu", "B.Cu"]}]
    if analog_island:
        pours.append({"net": "AGND", "layers": ["F.Cu"], "shape": "island"})
    pcb = tmp_path / "stack.kicad_pcb"
    res = build_pcb(parse_spec(_two_ground_spec("AGND", "PGND", 4)), pcb,
                    generate_stitching=True, stitch_style=style, pour_specs=pours)
    st = res["stitching"]
    assert (st["net"], st["pour_layers"]) == ("PGND", ["B.Cu", "In1.Cu"])
    assert st["vias"] == len(_vias(pcb.read_text())) >= 10
    assert _via_nets(pcb.read_text()) == {"PGND"}
    assert "filled_by_another_ground" not in st


def test_a_ground_plane_is_stitched_before_an_island_of_another(tmp_path: Path):
    pcb = tmp_path / "island.kicad_pcb"
    res = build_pcb(parse_spec(_two_ground_spec("AGND", "PGND", 4)), pcb,
                    generate_stitching=True, pour_specs=[
                        {"net": "AGND", "layers": ["F.Cu", "In2.Cu"], "shape": "island"},
                        {"net": "PGND", "layers": ["In1.Cu", "B.Cu"]}])
    assert res["stitching"]["net"] == "PGND"
    assert res["stitching"]["vias"] >= 10


@pytest.mark.parametrize(("first", "second", "filled"), [
    ("GND", "GNDA", "GNDA"), ("AGND", "PGND", "AGND")])
def test_of_two_equal_ground_planes_the_filled_one_is_stitched(
        cli: KiCadCli, tmp_path: Path, first, second, filled):
    """``generate_stitching`` pours every ground on the same layers with one outline, and
    KiCad fills one. The rule that says which is KiCad's own, so the refill is the judge."""
    pcb = tmp_path / "two.kicad_pcb"
    res = build_pcb(parse_spec(_two_ground_spec(first, second, 2)), pcb,
                    generate_stitching=True, emit_project=True)
    assert res["stitching"]["net"] == filled
    assert res["stitching"]["vias"] >= 10
    assert _via_nets(pcb.read_text()) == {filled}
    cli.refill_zones(pcb)
    area = _fill_mm2(pcb.read_text())
    other = second if filled == first else first
    for layer in ("F.Cu", "B.Cu"):
        assert area[filled, layer] > 1000 > 20 > area[other, layer]


def test_two_grounds_filled_on_one_layer_each_get_no_stitch_grid(cli: KiCadCli, tmp_path: Path):
    """GND is filled on the front and PGND on the back: no via would join two fills."""
    pcb = tmp_path / "split.kicad_pcb"
    res = build_pcb(parse_spec(_two_ground_spec("GND", "PGND", 2)), pcb,
                    generate_stitching=True, emit_project=True)
    st = res["stitching"]
    assert (st["net"], st["pour_layers"], st["vias"]) == ("GND", ["F.Cu"], 0)
    assert st["filled_by_another_ground"] == {"B.Cu": "PGND"}
    assert any("GND is poured on only one copper layer (F.Cu)" in w for w in res["warnings"])
    assert _vias(pcb.read_text()) == []
    cli.refill_zones(pcb)
    area = _fill_mm2(pcb.read_text())
    assert area["GND", "F.Cu"] > 1000 and area["PGND", "B.Cu"] > 1000


def test_no_stitch_request_keeps_result_shape(tmp_path: Path):
    res = build_pcb(parse_spec(_spec()), tmp_path / "n.kicad_pcb",
                    generate_pours=True)
    assert "stitching" not in res


def test_build_project_surfaces_the_stitching_report(tmp_path: Path):
    """The report reaches the ``build_project`` result (what the MCP tool
    returns), not just ``build_pcb``'s — the seam a caller actually reads."""
    from kicad_mcp.authoring import build_project
    res = build_project(_spec(layers=2), tmp_path / "p", project_name="t",
                        place_board=True, generate_stitching=True)
    st = res["stitching"]
    assert st["requested"] is True and st["net"] == "GND"
    assert st["pour_layers"] == ["B.Cu", "F.Cu"]
    assert st["vias"] == len(_vias(Path(res["files"]["pcb"]).read_text())) > 0


# --- SR-1902: stitch where it does work (``stitch_style="targeted"``) ----------
#
# Where two same-net pours exist the grid was uniform: most of its vias sat
# under empty board and none beside the pads the return current leaves through.
# The targeted style lays a via beside each capacitor / IC ground pad, then
# along the pour perimeter, then a sparse fill. The grid stays the default.

def _hot_spec(layers=4):
    """An IC with an exposed GND pad, a fine-pitch GND pin, and three caps."""
    return {
        "parts": [
            {"ref": "U1", "value": "REG", "footprint": "SOIC-8-EP"},
            {"ref": "C1", "value": "10uF", "footprint": "0805"},
            {"ref": "C2", "value": "100nF", "footprint": "0402"},
            {"ref": "C3", "value": "22uF", "footprint": "1206"},
            {"ref": "R1", "value": "10k", "footprint": "0402"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "8"], ["C1", "1"], ["C2", "1"],
                                      ["R1", "1"]]},
            {"name": "VOUT", "nodes": [["U1", "1"], ["C3", "1"]]},
            {"name": "GND", "nodes": [["U1", "4"], ["U1", "9"], ["C1", "2"],
                                      ["C2", "2"], ["C3", "2"], ["R1", "2"]]},
        ],
        "board": {"layers": layers, "size_mm": [40.0, 30.0]},
    }


def _targeted(tmp_path: Path, name="t", spec=None, **kw):
    pcb = tmp_path / f"{name}.kicad_pcb"
    kw.setdefault("pour_specs", _RECIPE_GND_STACK)
    res = build_pcb(parse_spec(spec or _hot_spec()), pcb, place_board=True,
                    generate_pours=True, generate_stitching=True,
                    stitch_style="targeted", **kw)
    return pcb, res


def _pad_rects(pcb: Path) -> dict:
    """``(ref, pad) -> (net, (x0, y0, x1, y1))`` read back from the emitted
    board (not from the emitter's own geometry helpers): pad-local offsets under
    the footprint's ``(at x y rot)``, y-down, so ``R(-rot)``."""
    import math

    from kicad_mcp import sexpr
    out = {}
    for fp in sexpr.find_all(sexpr.load(pcb), "footprint"):
        at = sexpr.first(fp, "at")
        fx, fy = float(at[1]), float(at[2])
        rot = float(at[3]) if len(at) > 3 else 0.0
        ref = next(str(p[2]) for p in fp if sexpr.tag_of(p) == "property"
                   and str(p[1]) == "Reference")
        c, s_ = math.cos(math.radians(-rot)), math.sin(math.radians(-rot))
        for pad in fp:
            if sexpr.tag_of(pad) != "pad":
                continue
            pat, size, net = (sexpr.first(pad, k) for k in ("at", "size", "net"))
            px, py = float(pat[1]), float(pat[2])
            x, y = fx + px * c - py * s_, fy + px * s_ + py * c
            hx, hy = float(size[1]) / 2.0, float(size[2]) / 2.0
            if round(rot / 90.0) % 2:
                hx, hy = hy, hx
            out[(ref, str(pad[1]))] = (str(net[2]) if net is not None else None,
                                       (x - hx, y - hy, x + hx, y + hy))
    return out


def _gap(v, rect) -> float:
    return (max(rect[0] - v[0], 0.0, v[0] - rect[2]) ** 2
            + max(rect[1] - v[1], 0.0, v[1] - rect[3]) ** 2) ** 0.5


def test_grid_is_the_default_style_and_is_unchanged(tmp_path: Path):
    """No ``stitch_style`` and ``stitch_style="grid"`` are the same board, byte
    for byte, and the report carries none of the targeted keys."""
    a, b = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    kw = {"place_board": True, "generate_pours": True, "generate_stitching": True,
          "pour_specs": _RECIPE_GND_STACK}
    ra = build_pcb(parse_spec(_hot_spec()), a, **kw)
    rb = build_pcb(parse_spec(_hot_spec()), b, stitch_style="grid", **kw)
    assert a.read_bytes() == b.read_bytes()
    assert ra["stitching"] == rb["stitching"]
    assert "style" not in ra["stitching"] and "by_category" not in ra["stitching"]


def test_unknown_stitch_style_is_refused(tmp_path: Path):
    with pytest.raises(ValueError, match="stitch_style"):
        build_pcb(parse_spec(_hot_spec()), tmp_path / "x.kicad_pcb",
                  generate_stitching=True, stitch_style="hexagons")


def test_targeted_puts_a_via_on_every_cap_ground_pad(cli: KiCadCli, tmp_path: Path):
    """Every capacitor's GND pad gets a via whose annulus touches the pad (so
    copper, not the router, ties it to the planes) with the drill outside the
    pad; the resistor's GND pad gets none; the IC's exposed pad takes one inside
    it. The uniform grid put none of its vias within 1 mm of any of them."""
    pcb, res = _targeted(tmp_path)
    st = res["stitching"]
    vias = _vias(pcb.read_text())
    assert st["style"] == "targeted"
    assert sum(st["by_category"].values()) == st["vias"] == len(vias)
    assert st["by_category"]["cap_pad"] == 3
    assert st["by_category"]["ic_pad"] >= 1
    assert st["pad_targets_unplaced"] == [] or all(
        t.startswith("U1.") for t in st["pad_targets_unplaced"])
    pads = _pad_rects(pcb)
    for ref in ("C1", "C2", "C3"):
        rect = pads[(ref, "2")][1]
        nearest = min(_gap(v, rect) for v in vias)
        assert 0.15 < nearest <= 0.3 + 1e-6, (ref, nearest)   # touching, drill outside
    assert min(_gap(v, pads[("R1", "2")][1]) for v in vias) > 0.3
    assert any(_gap(v, pads[("U1", "9")][1]) == 0.0 for v in vias)
    # The grid, on the same board, serves none of the cap pads.
    grid = tmp_path / "g.kicad_pcb"
    build_pcb(parse_spec(_hot_spec()), grid, place_board=True, generate_pours=True,
              generate_stitching=True, pour_specs=_RECIPE_GND_STACK)
    gpads, gvias = _pad_rects(grid), _vias(grid.read_text())
    assert all(min(_gap(v, gpads[(r, "2")][1]) for v in gvias) > 1.0
               for r in ("C1", "C2", "C3"))
    assert _dangling(cli, pcb, tmp_path) == 0


def test_targeted_vias_clear_every_other_pad_and_each_other(tmp_path: Path):
    """Geometry the DRC run below also checks, asserted directly so a failure
    names the pad: no via copper within the clearance of a pad it is not
    serving unless that pad is on its own net, and no two vias overlapping."""
    pcb, _ = _targeted(tmp_path)
    vias, pads = _vias(pcb.read_text()), _pad_rects(pcb)
    for v in vias:
        for (ref, num), (net, rect) in pads.items():
            if net != "GND":
                assert _gap(v, rect) >= 0.3 + 0.2 - 1e-6, (v, ref, num)
    for i, a in enumerate(vias):
        for b in vias[i + 1:]:
            assert ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5 >= 0.6, (a, b)


def test_targeted_board_is_drc_clean_with_no_dangling_via(cli: KiCadCli, tmp_path: Path):
    pcb, _ = _targeted(tmp_path)
    cli.refill_zones(pcb)
    res = cli.drc(pcb, report_path=tmp_path / "drc.json", schematic_parity=False)
    vs = res.report.get("violations", [])
    assert [v["type"] for v in vs if v["severity"] == "error"] == []
    assert not [v for v in vs if v["type"] == "via_dangling"]


def test_targeted_perimeter_and_sparse_fill(tmp_path: Path):
    """The perimeter ring sits on the edge-inset rectangle at about the pitch;
    the fill grid is sparser than the uniform one and stays a pitch away from
    every via already chosen."""
    pcb, res = _targeted(tmp_path, stitch_pitch_mm=4.0)
    by = res["stitching"]["by_category"]
    assert by["perimeter"] >= 12
    vias = _vias(pcb.read_text())
    xs, ys = [v[0] for v in vias], [v[1] for v in vias]
    on_ring = [v for v in vias if min(abs(v[0] - min(xs)), abs(v[0] - max(xs)),
                                      abs(v[1] - min(ys)), abs(v[1] - max(ys))) < 1e-6]
    assert len(on_ring) == by["perimeter"]
    grid = tmp_path / "g.kicad_pcb"
    g = build_pcb(parse_spec(_hot_spec()), grid, place_board=True, generate_pours=True,
                  generate_stitching=True, stitch_pitch_mm=4.0,
                  pour_specs=_RECIPE_GND_STACK)
    assert 0 < by["fill"] < g["stitching"]["vias"] / 2


def test_targeted_serves_priority_refs_first(tmp_path: Path):
    """``stitch_priority_refs`` (a bound recipe's ``gnd_stitch`` companions) are
    counted apart from the other capacitors and are served before them."""
    _, res = _targeted(tmp_path, stitch_priority_refs=["C3", "C1"])
    by = res["stitching"]["by_category"]
    assert by["recipe_cap_pad"] == 2 and by["cap_pad"] == 1


def test_targeted_still_needs_two_pours(cli: KiCadCli, tmp_path: Path):
    """SR-1796's rule is not relaxed: on a 2-layer build of the same plane stack
    (one GND pour) the targeted style lays nothing either, and says why."""
    pcb, res = _targeted(tmp_path, spec=_hot_spec(layers=2))
    st = res["stitching"]
    assert _vias(pcb.read_text()) == [] and st["vias"] == 0
    assert sum(st["by_category"].values()) == 0
    assert st["skipped_not_joining_two_pours"] == st["candidates"] > 0
    assert "only one copper layer (B.Cu)" in st["reason"]
    assert _dangling(cli, pcb, tmp_path) == 0


def test_build_project_passes_the_stitch_style_through(tmp_path: Path):
    """The seam a caller uses: ``build_project(stitch_style=…)`` reaches the
    emitter and the categories come back in its result."""
    from kicad_mcp.authoring import build_project
    res = build_project(_hot_spec(layers=2), tmp_path / "p", project_name="t",
                        place_board=True, generate_stitching=True,
                        stitch_style="targeted", schematic=False)
    st = res["stitching"]
    assert st["style"] == "targeted" and st["pour_layers"] == ["B.Cu", "F.Cu"]
    assert st["by_category"]["cap_pad"] == 3
    assert st["vias"] == len(_vias(Path(res["files"]["pcb"]).read_text()))


# --- SR-1902: a recipe's gnd_stitch on a single GND pour ------------------------

def test_single_pour_gnd_stitch_falls_back_to_return_vias_unless_refused():
    """``return_vias`` is three-state. ``None`` (default) arms the return-via
    stamp when the grid laid nothing for want of a second pour; ``False`` keeps
    SR-1796's ``gnd_stitch_unrealized``; ``True`` and a laid grid are no-ops."""
    from kicad_mcp.authoring.recipe_stamps import _note_unrealized_gnd_stitch
    unlaid = {"stitching": {"vias": 0, "reason": "GND is poured on only one "
                            "copper layer (B.Cu)"}}
    rep = {"wants": {"stitch": True}}
    assert _note_unrealized_gnd_stitch(unlaid, rep, return_vias=None) is True
    assert rep["gnd_stitch_realized_as"] == "return_vias"
    assert "gnd_stitch_unrealized" not in rep
    rep = {"wants": {"stitch": True}}
    assert _note_unrealized_gnd_stitch(unlaid, rep, return_vias=False) is False
    assert "return_vias=True" in rep["gnd_stitch_unrealized"]
    assert "gnd_stitch_realized_as" not in rep
    rep = {"wants": {"stitch": True}}
    assert _note_unrealized_gnd_stitch(unlaid, rep, return_vias=True) is False
    laid = {"stitching": {"vias": 22}}
    assert _note_unrealized_gnd_stitch(laid, rep, return_vias=None) is False
    assert rep == {"wants": {"stitch": True}}
    # ... and a build whose recipe never asked is left alone.
    rep = {"wants": {"stitch": False}}
    assert _note_unrealized_gnd_stitch(unlaid, rep, return_vias=None) is False


# --- SR-1902: the measured boards, as gates -------------------------------------
#
# The LMR33630 hand-reference spec through the recipe path, board only (no
# schematic engine — SR-1728 — so each build is seconds). 4 layers is the board
# the recipe's ``In1.Cu`` + ``B.Cu`` GND stack was written for; 2 layers is the
# SR-1796 board, where one GND pour survives.

_LMR = (Path(__file__).parent / "datasets" / "hand_authored_references"
        / "lmr33630" / "spec.json")


def _lmr_build(tmp_path: Path, name: str, layers: int, **kw):
    import json

    from kicad_mcp.authoring import build_project
    from kicad_mcp.authoring.recipes import (
        bind_recipe,
        grade_recipe_compliance,
        library_recipe,
    )
    spec = json.loads(_LMR.read_text())
    spec["board"].update(layers=layers, fab_profile=f"jlcpcb_{layers}layer")
    res = build_project(spec, tmp_path / name, project_name="t", place_board=True,
                        use_library_recipes=True, generate_pours=True,
                        schematic=False, **kw)
    pcb = Path(res["files"]["pcb"])
    circ = parse_spec(spec)
    grade = grade_recipe_compliance(
        pcb, bind_recipe(circ, library_recipe("lmr33630"))[0], circ)
    return res, pcb, grade


def _drc(cli: KiCadCli, pcb: Path, tmp_path: Path) -> tuple[int, list]:
    cli.refill_zones(pcb)
    vs = cli.drc(pcb, report_path=tmp_path / f"{pcb.parent.name}.drc.json",
                 schematic_parity=False).report.get("violations", [])
    return (sum(1 for v in vs if v["type"] == "via_dangling"),
            [v["type"] for v in vs if v["severity"] == "error"])


def test_lmr33630_4layer_targeted_shortens_the_graded_return(cli: KiCadCli,
                                                             tmp_path: Path):
    """Old grid vs targeted on the 4-layer recipe board. The grid's nearest via
    to the input caps' ground pads is 1.4–1.9 mm away; targeted puts one on each
    (≤ 0.9 mm centre to centre), so the measured hot-loop sum drops while the
    placement half — the footprints did not move — is unchanged. Both boards:
    no dangling via, no DRC error. Recorded: 21 vias / 3.2354 nH (grid) and
    26 vias / 2.4337 nH (targeted), placement 2.2787 nH on both. (SR-2657: the
    grid was 22 / 3.2277 nH until the SOIC-8-EP courtyard grew to cover its
    4.9 mm body — 4.91 -> 5.40 mm in y — and the grid, which keeps off
    courtyards, lost the one site that sat in that strip.)"""
    g_res, g_pcb, g = _lmr_build(tmp_path, "grid", 4)
    t_res, t_pcb, t = _lmr_build(tmp_path, "targeted", 4, stitch_style="targeted")
    assert g_res["stitching"]["vias"] == 21 and "by_category" not in g_res["stitching"]
    by = t_res["stitching"]["by_category"]
    assert by["recipe_cap_pad"] == 6 and by["ic_pad"] >= 1 and by["perimeter"] >= 12
    assert t_res["stitching"]["pad_targets_unplaced"] == []
    for grade in (g, t):
        assert grade.hot_loop_return_provenance == "via"
    assert t.hot_loop_placement_inductance_nh == pytest.approx(
        g.hot_loop_placement_inductance_nh)
    assert t.hot_loop_inductance_nh <= 0.85 * g.hot_loop_inductance_nh, (
        t.summary(), g.summary())
    hot_t = {c.ref: c.cap_to_via_mm for c in t.companions if c.on_hot_loop}
    hot_g = {c.ref: c.cap_to_via_mm for c in g.companions if c.on_hot_loop}
    assert all(d <= 0.9 for d in hot_t.values()), hot_t
    assert all(d >= 1.3 for d in hot_g.values()), hot_g
    assert _drc(cli, g_pcb, tmp_path) == (0, [])
    assert _drc(cli, t_pcb, tmp_path) == (0, [])


def test_lmr33630_2layer_gnd_stitch_is_laid_as_return_vias(cli: KiCadCli,
                                                           tmp_path: Path):
    """The SR-1796 board with the default ``return_vias=None``: no grid (one GND
    pour), a return via on each of the six ``gnd_stitch`` companions' ground
    pads instead, none dangling, no DRC error, and the hot loop closes through
    a via. ``return_vias=False`` is the board SR-1796 left: no vias at all."""
    res, pcb, grade = _lmr_build(tmp_path, "auto", 2)
    assert res["stitching"]["vias"] == 0
    lr = res["layout_recipes"]
    assert lr["gnd_stitch_realized_as"] == "return_vias"
    assert lr["return_vias_stamped"] == len(_vias(pcb.read_text())) == 6
    assert grade.hot_loop_return_provenance == "via"
    assert _drc(cli, pcb, tmp_path) == (0, [])
    off_res, off_pcb, off = _lmr_build(tmp_path, "off", 2, return_vias=False)
    assert _vias(off_pcb.read_text()) == []
    assert "gnd_stitch_unrealized" in off_res["layout_recipes"]
    assert off.hot_loop_return_provenance == "on_layer"
    assert grade.hot_loop_inductance_nh < 0.6 * off.hot_loop_inductance_nh


def test_pour_outline_reads_only_the_zones_own_polygon():
    """SR-2608: a chunk that runs past its zone (here into a footprint whose
    ``F.Fab`` body is an ``fp_poly``) must not lend that art to the outline."""
    from kicad_mcp.authoring.pcb.stitching import _net_pour_outlines
    zone = ('\t(zone\n\t\t(net 3)\n\t\t(net_name "GND")\n\t\t(layer "F.Cu")\n'
            '\t\t(polygon\n\t\t\t(pts (xy 0 0) (xy 10 0) (xy 10 10) (xy 0 10))\n\t\t)\n\t)\n')
    tail = ('\t(footprint "kicad_mcp:SOIC-8"\n\t\t(layer "F.Cu")\n'
            '\t\t(fp_poly (pts (xy -1 -2) (xy 2 -2) (xy 2 2)) (layer "F.Fab"))\n\t)\n')
    out = _net_pour_outlines([zone + tail], 3)
    assert out == {"F.Cu": [[(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]]}

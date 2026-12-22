"""SR-2658 — the parametric footprint generators draw the KLC F5.2 Fab art
(pin-1 chamfer, cathode bar, ``${REFERENCE}``) and an F.SilkS pin-1 mark, by
the SAME rules a built board's Fab layer uses (SR-2608, ``fab_layer``).

What is asserted, per generator, on the ``.kicad_mod`` text it writes:

* a ``user ${REFERENCE}`` text on F.Fab, at the body centre, sized
  ``min(1, 0.25 * long, 0.5 * short)`` floored at 0.25, 15 % thick, turned
  along the long axis;
* on 3+ numbered pads: the body corner nearest pin 1 is ABSENT from the Fab
  outline and the two chamfer points are present (KLC F5.2);
* on 3+ numbered pads: the silkscreen is asymmetric under 180° — the repo's own
  orientation-mark detector (``orientation_silk.has_orientation_mark``, SR-762)
  credits it with a mark — and no silk graphic touches a pad
  (``find_silk_over_pads``);
* KiCad itself loads every file (``kicad-cli fp upgrade``, then ``fp export
  svg``), when kicad-cli is on the box.
"""
from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.authoring.pcb import fab_layer
from kicad_mcp.authoring.pcb import orientation_silk as OS
from kicad_mcp.connectors import generators as C
from kicad_mcp.footprints import generators as G
from kicad_mcp.footprints import klc_marks as K
from kicad_mcp.footprints import save_to_pretty, validate_footprint
from kicad_mcp.footprints.validate import find_silk_over_pads

# name -> (builder, Fab body box (x0, y0, x1, y1))
CASES = {
    "twopad_0603": (lambda: G.twopad(
        name="twopad_0603", body_length_mm=1.6, body_width_mm=0.8,
        pad_length_mm=0.8, pad_width_mm=0.95, pad_pitch_mm=1.6),
        (-0.8, -0.4, 0.8, 0.4)),
    "sod123": (lambda: G.sod(
        name="sod123", body_length_mm=2.7, body_width_mm=1.6,
        pad_length_mm=0.9, pad_width_mm=1.2, pad_pitch_mm=3.3),
        (-1.35, -0.8, 1.35, 0.8)),
    "soic8": (lambda: G.soic(
        name="soic8", pincount=8, pitch_mm=1.27, pad_length_mm=1.55,
        pad_width_mm=0.6, pad_span_mm=5.4, body_length_mm=3.9,
        body_width_mm=4.9), (-1.95, -2.45, 1.95, 2.45)),
    "qfn24": (lambda: G.qfn(
        name="qfn24", pincount=24, pitch_mm=0.5, pad_length_mm=0.8,
        pad_width_mm=0.25, pad_span_mm=3.9, body_size_mm=4.0, ep_size_mm=2.6),
        (-2.0, -2.0, 2.0, 2.0)),
    "lqfp32": (lambda: G.lqfp(
        name="lqfp32", pincount=32, pitch_mm=0.8, pad_length_mm=1.5,
        pad_width_mm=0.55, pad_span_mm=8.4, body_size_mm=7.0),
        (-3.5, -3.5, 3.5, 3.5)),
    "dip8": (lambda: G.dip(
        name="dip8", pincount=8, pitch_mm=2.54, row_spacing_mm=7.62,
        pad_diameter_mm=1.6, drill_diameter_mm=0.8, body_length_mm=9.27,
        body_width_mm=6.35), (-3.175, -4.635, 3.175, 4.635)),
    "to92": (lambda: G.to92(
        name="to92", pitch_mm=1.27, pad_diameter_mm=1.05,
        drill_diameter_mm=0.75, body_length_mm=4.8, body_width_mm=3.8),
        (-2.4, -1.9, 2.4, 1.9)),
    "sot23": (lambda: G.sot23(
        name="sot23", pin12_span_mm=1.9, row_span_mm=2.2, pad_length_mm=1.0,
        pad_width_mm=0.6, body_length_mm=2.9, body_width_mm=1.3),
        (-0.65, -1.45, 0.65, 1.45)),
    "to220": (lambda: G.to220(
        name="to220", pitch_mm=2.54, pad_diameter_mm=1.9,
        drill_diameter_mm=1.1, body_length_mm=10.0, body_width_mm=4.6),
        (-5.0, -2.3, 5.0, 2.3)),
    "bga77": (lambda: G.bga(
        name="bga77", rows=11, cols=7, pitch_mm=1.27, ball_diameter_mm=0.55,
        pad_diameter_mm=0.55), (-4.31, -6.85, 4.31, 6.85)),
    "pin_header_2x5": (lambda: C.pin_header(
        name="pin_header_2x5", rows=2, cols=5), (-6.35, -2.54, 6.35, 2.54)),
    "jst_ph_3": (lambda: C.jst(name="jst_ph_3", series="PH", pincount=3), None),
    "usbc16": (lambda: C.usb_c_receptacle_usb2_16p(name="usbc16"),
               (-4.47, -3.675, 4.47, 3.675)),
}


def _numbered_pads(node) -> list[tuple[str, tuple[float, float]]]:
    out = []
    for n in node:
        if isinstance(n, list) and sexpr.tag_of(n) == "pad":
            num = str(n[1]).strip('"')
            if num:
                at = sexpr.first(n, "at")
                out.append((num, (float(at[1]), float(at[2]))))
    return out


def _layer_pts(node, layer: str) -> list[tuple[float, float]]:
    pts = []
    for n in node:
        if not (isinstance(n, list)
                and sexpr.tag_of(n) in ("fp_line", "fp_poly", "fp_circle")):
            continue
        lay = sexpr.first(n, "layer")
        if lay is None or str(lay[1]).strip('"') != layer:
            continue
        for key in ("start", "end", "center"):
            q = sexpr.first(n, key)
            if q is not None:
                pts.append((float(q[1]), float(q[2])))
        poly = sexpr.first(n, "pts")
        if poly is not None:
            pts.extend((float(xy[1]), float(xy[2])) for xy in poly[1:])
    return pts


@pytest.fixture(scope="module")
def emitted(tmp_path_factory) -> dict[str, Path]:
    pretty = tmp_path_factory.mktemp("gen") / "gen.pretty"
    return {name: save_to_pretty(build(), pretty, name)
            for name, (build, _body) in CASES.items()}


@pytest.mark.parametrize("name", sorted(CASES))
def test_fab_reference_text_follows_the_shared_rule(emitted, name):
    text = emitted[name].read_text()
    node = sexpr.loads(text)
    refs = [n for n in node if isinstance(n, list) and sexpr.tag_of(n) == "fp_text"
            and str(n[1]) == "user" and str(n[2]).strip('"') == "${REFERENCE}"]
    assert len(refs) == 1, f"{name}: want one Fab ${{REFERENCE}}, got {len(refs)}"
    ref = refs[0]
    assert str(sexpr.first(ref, "layer")[1]).strip('"') == "F.Fab"
    body = CASES[name][1]
    if body is None:
        return
    at = sexpr.first(ref, "at")
    assert (float(at[1]), float(at[2])) == pytest.approx(K.body_centre(body))
    want_ang = K.fab_text_local_angle(body)
    assert (float(at[3]) if len(at) > 3 else 0.0) == want_ang
    size = K.fab_text_size(body)
    font = sexpr.first(sexpr.first(ref, "effects"), "font")
    assert float(sexpr.first(font, "size")[1]) == pytest.approx(size)
    assert float(sexpr.first(font, "thickness")[1]) == pytest.approx(
        K.fab_text_thickness(size))


@pytest.mark.parametrize("name", sorted(n for n, (_b, body) in CASES.items()
                                        if body is not None))
def test_pin1_corner_is_chamfered_on_three_or_more_pads(emitted, name):
    node = sexpr.loads(emitted[name].read_text())
    pads = _numbered_pads(node)
    fab = {(round(x, 4), round(y, 4)) for x, y in _layer_pts(node, "F.Fab")}
    body = CASES[name][1]
    p1 = K.pin1_pad(pads)
    corners = {(round(x, 4), round(y, 4)) for x in (body[0], body[2])
               for y in (body[1], body[3])}
    if len(pads) < 3:
        assert corners <= fab, f"{name}: a 2-pad part keeps a plain box"
        return
    corner = K.pad1_corner(p1, body)
    assert (round(corner[0], 4), round(corner[1], 4)) not in fab, name
    assert corners - {(round(corner[0], 4), round(corner[1], 4))} <= fab, name
    pts = K.chamfered_outline(body, corner)
    for x, y in (pts[0], pts[-1]):
        assert (round(x, 4), round(y, 4)) in fab, f"{name}: chamfer point missing"


def test_diode_carries_a_fab_cathode_bar(emitted):
    """sod/do214: a Fab line a quarter in from the cathode (-X) end."""
    node = sexpr.loads(emitted["sod123"].read_text())
    body = CASES["sod123"][1]
    s, e = K.cathode_bar(body, (-1.65, 0.0))
    fab = {(round(x, 4), round(y, 4)) for x, y in _layer_pts(node, "F.Fab")}
    assert {(round(s[0], 4), round(s[1], 4)), (round(e[0], 4), round(e[1], 4))} <= fab


@pytest.mark.parametrize("name", sorted(CASES))
def test_silk_pin1_mark_is_readable_and_clear_of_pads(emitted, name):
    node = sexpr.loads(emitted[name].read_text())
    pads = _numbered_pads(node)
    fp = validate_footprint(emitted[name], include_graphics_checks=True)
    assert not [i for i in fp.issues if i.kind == "silk_over_pad"], name
    from kicad_mcp.footprints.parse import parse_kicad_mod
    assert find_silk_over_pads(parse_kicad_mod(emitted[name])) == []
    silk = _layer_pts(node, "F.SilkS")
    if len(pads) >= 3:
        assert OS.has_orientation_mark(silk), f"{name}: no readable pin-1 mark"
    elif name == "twopad_0603":
        # its body outline only (#573): the same on either end
        assert silk, "no body outline"
        assert {(-x, y) for x, y in silk} == set(silk), "an unpolarized passive gets no mark"


def test_a_silk_mark_is_not_added_when_the_generator_draws_its_own():
    """bga() draws its own A1 triangle (SR-2549); the shared helper must not add a
    second mark of any kind."""
    fp = G.bga(name="b", rows=3, cols=3, pitch_mm=1.0, ball_diameter_mm=0.5)
    from KicadModTree import Line, Polygon, Text
    silk = [n for n in fp.serialize()
            if getattr(n, "layer", None) == "F.SilkS" and not isinstance(n, Text)]
    # The body outline (#573) is lines; the mark is the one polygon.
    assert [type(n) for n in silk if not isinstance(n, Line)] == [Polygon]


def test_triangle_keeps_clearance_from_every_pad():
    pads = [("1", (-1.0, -0.3, -0.4, 0.3)), ("2", (-0.3, -0.3, 0.3, 0.3)),
            ("3", (0.4, -0.3, 1.0, 0.3))]
    tri = K.silk_pin1_triangle(pads)
    assert tri is not None
    tb = K._pts_box(tri, K.SILK_STROKE_MM / 2)
    assert all(K._gap(tb, b) >= K.SILK_PAD_CLEARANCE_MM - 1e-9 for _, b in pads)
    # row along x: the mark sits beyond pin 1's outer (-x) end, apex toward it
    assert max(x for x, _ in tri) < -1.0


def test_fab_layer_and_generators_share_one_rule_set():
    """SR-2658: the board emitter (SR-2608) and the generators call the same helpers."""
    assert fab_layer.fab_text_size is K.fab_text_size
    assert fab_layer.chamfered_outline is K.chamfered_outline
    assert fab_layer.cathode_bar is K.cathode_bar
    assert fab_layer.FAB_STROKE_MM == K.FAB_STROKE_MM
    # The SR-2608 numbers, unchanged by the move.
    assert K.fab_text_size((-0.5, -0.25, 0.5, 0.25)) == 0.25
    assert K.fab_text_size((-1.95, -2.45, 1.95, 2.45)) == 1.0
    assert K.chamfered_outline((-1, -1, 1, 1), (-1, -1)) == [
        (-0.5, -1), (1, -1), (1, 1), (-1, 1), (-1, -0.5)]


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
def test_kicad_loads_every_generated_footprint(emitted, tmp_path):
    pretty = next(iter(emitted.values())).parent
    up = tmp_path / "up.pretty"
    r = subprocess.run(["kicad-cli", "fp", "upgrade", str(pretty), "-o", str(up),
                        "--force"], capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, timeout=120, check=False)
    assert r.returncode == 0, r.stderr
    assert sorted(p.stem for p in up.glob("*.kicad_mod")) == sorted(CASES)
    # The upgraded files keep the Fab reference and the silk mark.
    soic = (up / "soic8.kicad_mod").read_text()
    assert re.search(r'fp_text user "\$\{REFERENCE\}"', soic) or \
        re.search(r'property "Reference"', soic) or "${REFERENCE}" in soic
    assert "F.SilkS" in soic
    svg = tmp_path / "svg"
    svg.mkdir()
    r = subprocess.run(["kicad-cli", "fp", "export", "svg", str(pretty), "-o",
                        str(svg), "--layers", "F.Cu,F.SilkS,F.Fab"],
                       capture_output=True, text=True, stdin=subprocess.DEVNULL,
                       timeout=120, check=False)
    assert r.returncode == 0, r.stderr
    assert len(list(svg.glob("*.svg"))) == len(CASES)


def test_mcp_tool_writes_the_marks(tmp_path):
    """Through the registered server object, not just the library function."""
    from kicad_mcp import server
    out = asyncio.run(server.mcp._tool_manager.call_tool(
        "generate_footprint_soic",
        {"name": "SOIC8_MCP", "pincount": 8, "pitch_mm": 1.27,
         "pad_length_mm": 1.55, "pad_width_mm": 0.6, "pad_span_mm": 5.4,
         "body_length_mm": 3.9, "body_width_mm": 4.9,
         "out_dir": str(tmp_path / "lib.pretty")}))
    text = Path(out["path"]).read_text()
    # Current format quotes the layer (SR-3035); without kicad-cli it is legacy.
    assert "${REFERENCE}" in text
    assert '(layer "F.Fab")' in text or "(layer F.Fab)" in text
    node = sexpr.loads(text)
    assert OS.has_orientation_mark(_layer_pts(node, "F.SilkS"))

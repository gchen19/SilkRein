"""SR-2694 — connector generators: courtyard encloses pads AND body; 2-pin
connectors carry the pin-1 marks.

1. KLC F5.3: the F.CrtYd box encloses every pad's copper (numbered or not —
   mount tabs, shield tabs, NPTH holes) and the F.Fab body, by at least
   ``CRTYD_CLEARANCE``. Before the fix ``pin_header`` drew its body 0.17 mm
   outside the courtyard, ``pin_header_smt`` 0.52 mm, ``screw_terminal``
   1.09 mm, and the USB-C 16P shield tabs poked 0.07 mm out of theirs.
2. A connector is polarized at any pin count: a 2-pin header / JST / screw
   terminal gets the Fab pin-1 chamfer and a silk pin-1 mark the repo's own
   detector (``orientation_silk.has_orientation_mark``, SR-762) credits, clear of
   every pad. ``polarized=False`` opts out (a jumper); the footprint
   generators' unpolarized two-pad passives are untouched.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.authoring.pcb import orientation_silk as OS
from kicad_mcp.connectors import generators as C
from kicad_mcp.connectors.jst_series import JST_CRTYD_CLEARANCE
from kicad_mcp.footprints import klc_marks as K
from kicad_mcp.footprints import save_to_pretty
from kicad_mcp.footprints.generators import CRTYD_CLEARANCE
from kicad_mcp.footprints.parse import parse_kicad_mod
from kicad_mcp.footprints.validate import find_silk_over_pads

BUILDERS = {
    "hdr_1x2": lambda **kw: C.pin_header(name="hdr_1x2", cols=2, **kw),
    "hdr_2x5": lambda **kw: C.pin_header(name="hdr_2x5", rows=2, cols=5, **kw),
    "smt_1x2": lambda **kw: C.pin_header_smt(name="smt_1x2", cols=2, **kw),
    "smt_2x4": lambda **kw: C.pin_header_smt(name="smt_2x4", rows=2, cols=4, **kw),
    "jst_ph_2": lambda **kw: C.jst(name="jst_ph_2", series="PH", pincount=2, **kw),
    "jst_sh_4_notab": lambda **kw: C.jst(name="jst_sh_4_notab", series="SH",
                                         pincount=4, include_mount_tabs=False, **kw),
    "screw_2": lambda **kw: C.screw_terminal(name="screw_2", pincount=2, **kw),
    "screw_3": lambda **kw: C.screw_terminal(name="screw_3", pincount=3, **kw),
    "ffc_10": lambda **kw: C.ffc_fpc(name="ffc_10", pincount=10, pitch_mm=0.5, **kw),
    "ffc_2": lambda **kw: C.ffc_fpc(name="ffc_2", pincount=2, pitch_mm=1.0, **kw),
    "usbc16": lambda **kw: C.usb_c_receptacle_usb2_16p(name="usbc16", **kw),
    "usbc24": lambda **kw: C.usb_c_receptacle_usb3_24p(name="usbc24", **kw),
}
TWO_PIN = ("hdr_1x2", "smt_1x2", "jst_ph_2", "screw_2", "ffc_2")


def _emit(tmp_path: Path, name: str, **kw) -> tuple[list, Path]:
    path = save_to_pretty(BUILDERS[name](**kw), tmp_path / "c.pretty", name)
    return sexpr.loads(path.read_text()), path


def _layer_pts(node, layer):
    pts = []
    for n in node:
        if not (isinstance(n, list) and sexpr.tag_of(n) in ("fp_line", "fp_poly")):
            continue
        lay = sexpr.first(n, "layer")
        if lay is None or str(lay[1]).strip('"') != layer:
            continue
        for key in ("start", "end"):
            q = sexpr.first(n, key)
            if q is not None:
                pts.append((float(q[1]), float(q[2])))
        poly = sexpr.first(n, "pts")
        if poly is not None:
            pts.extend((float(xy[1]), float(xy[2])) for xy in poly[1:])
    return pts


def _bbox(pts):
    xs, ys = zip(*pts, strict=True)
    return min(xs), min(ys), max(xs), max(ys)


def _pad_boxes(node):
    """(number, copper bbox) of every pad, from the written file."""
    out = []
    for n in node:
        if not (isinstance(n, list) and sexpr.tag_of(n) == "pad"):
            continue
        at, size = sexpr.first(n, "at"), sexpr.first(n, "size")
        x, y = float(at[1]), float(at[2])
        hx, hy = float(size[1]) / 2, float(size[2]) / 2
        if len(at) > 3 and abs(float(at[3]) % 180 - 90) < 1e-6:
            hx, hy = hy, hx
        out.append((str(n[1]).strip('"'), (x - hx, y - hy, x + hx, y + hy)))
    return out


def _inset(outer, inner) -> float:
    """How far ``inner`` sits inside ``outer`` on its tightest side."""
    return min(inner[0] - outer[0], inner[1] - outer[1],
               outer[2] - inner[2], outer[3] - inner[3])


@pytest.mark.parametrize("name", sorted(BUILDERS))
def test_courtyard_encloses_every_pad_and_the_body(tmp_path, name):
    node, _ = _emit(tmp_path, name)
    # A catalogued JST part takes KLC's connector clearance, as stock (SR-3065).
    clearance = JST_CRTYD_CLEARANCE if name.startswith("jst") else CRTYD_CLEARANCE
    crt = _bbox(_layer_pts(node, "F.CrtYd"))
    body = _bbox(_layer_pts(node, "F.Fab"))
    assert _inset(crt, body) >= clearance - 1e-6, (name, crt, body)
    for num, box in _pad_boxes(node):
        assert _inset(crt, box) >= clearance - 1e-6, (name, num, crt, box)
    # Tight, as land_pattern's: one side of the union sits at exactly the clearance.
    pads = [b for _, b in _pad_boxes(node)]
    union = _bbox([p for b in [*pads, body] for p in ((b[0], b[1]), (b[2], b[3]))])
    assert _inset(crt, union) == pytest.approx(clearance, abs=1e-6), name


@pytest.mark.parametrize("name", TWO_PIN)
def test_two_pin_connector_gets_the_fab_chamfer_and_a_silk_mark(tmp_path, name):
    node, path = _emit(tmp_path, name)
    pads = [(n, K.body_centre(b)) for n, b in _pad_boxes(node)
            if n not in ("", "MP")]
    assert len(pads) == 2, name
    fab_pts = _layer_pts(node, "F.Fab")
    body = _bbox(fab_pts)
    corner = K.pad1_corner(K.pin1_pad(pads), body)
    fab = {(round(x, 4), round(y, 4)) for x, y in fab_pts}
    assert (round(corner[0], 4), round(corner[1], 4)) not in fab, name
    for x, y in (K.chamfered_outline(body, corner)[0], K.chamfered_outline(body, corner)[-1]):
        assert (round(x, 4), round(y, 4)) in fab, f"{name}: chamfer point missing"
    assert OS.has_orientation_mark(_layer_pts(node, "F.SilkS")), name
    assert find_silk_over_pads(parse_kicad_mod(path)) == [], name


@pytest.mark.parametrize("name", ("hdr_1x2", "screw_2"))
def test_polarized_false_keeps_a_plain_box_and_no_silk(tmp_path, name):
    node, _ = _emit(tmp_path, name, polarized=False)
    fab_pts = _layer_pts(node, "F.Fab")
    body = _bbox(fab_pts)
    corners = {(round(x, 4), round(y, 4)) for x in (body[0], body[2])
               for y in (body[1], body[3])}
    assert corners <= {(round(x, 4), round(y, 4)) for x, y in fab_pts}
    assert _layer_pts(node, "F.SilkS") == []


def test_wants_pin1_mark_rule():
    assert K.wants_pin1_mark(3, None) and not K.wants_pin1_mark(2, None)
    assert K.wants_pin1_mark(2, True) and not K.wants_pin1_mark(1, True)
    assert not K.wants_pin1_mark(8, False)


def test_one_pin_header_gets_no_chamfer(tmp_path):
    """A 1x1 header has nothing to key against — the flag needs 2+ pads."""
    path = save_to_pretty(C.pin_header(name="h1", cols=1), tmp_path / "c.pretty", "h1")
    fab_pts = _layer_pts(sexpr.loads(path.read_text()), "F.Fab")
    body = _bbox(fab_pts)
    corners = {(round(x, 4), round(y, 4)) for x in (body[0], body[2])
               for y in (body[1], body[3])}
    assert corners <= {(round(x, 4), round(y, 4)) for x, y in fab_pts}


def test_connector_default_is_polarized():
    import inspect
    for fn in (C.pin_header, C.pin_header_smt, C.jst, C.screw_terminal,
               C.ffc_fpc, C.usb_c_receptacle_usb2_16p, C.usb_c_receptacle_usb3_24p):
        assert inspect.signature(fn).parameters["polarized"].default is True, fn


def test_mcp_tool_passes_polarized_through(tmp_path):
    from kicad_mcp import server
    for pol, want_mark in ((None, True), (False, False)):
        args = {"family": "SCREW_TERMINAL", "pincount": 2,
                "out_dir": str(tmp_path / f"p{pol}")}
        if pol is not None:
            args["polarized"] = pol
        out = asyncio.run(server.mcp._tool_manager.call_tool("generate_connector", args))
        assert out["ok"], out
        node = sexpr.loads(Path(out["kicad_mod_path"]).read_text())
        assert OS.has_orientation_mark(_layer_pts(node, "F.SilkS")) is want_mark


@pytest.mark.parametrize("name", ("ffc_2", "ffc_10", "usbc24"))
def test_silk_mark_clears_mount_tabs_and_holes(tmp_path, name):
    """The triangle kept clear of numbered pads only, so on an FFC it landed on
    the mount tab's copper and on the USB-C 24P it touched an NPTH peg hole.
    Every pad — tab, shield, hole — is now an obstacle."""
    node, _ = _emit(tmp_path, name)
    silk = _layer_pts(node, "F.SilkS")
    assert silk, name
    tb = K._pts_box(silk, K.SILK_STROKE_MM / 2)
    for num, box in _pad_boxes(node):
        assert K._gap(tb, box) >= K.SILK_PAD_CLEARANCE_MM - 1e-6, (name, num)

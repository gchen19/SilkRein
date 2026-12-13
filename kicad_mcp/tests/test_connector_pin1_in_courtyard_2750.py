"""SR-2750 — the connector generators' silk pin-1 triangle sits inside the courtyard.

A connector body leaves no room for the triangle inside union(pads, body) +
clearance, so ``klc_marks`` placed it just outside the courtyard, under the
F.Fab value text — on every JST series (0.48 mm out), every pin header (THT
0.06 mm, SMT 0.48 mm) and the USB-C 16P (0.24 mm). The courtyard now grows over
the mark (KLC F5.3 lets it enclose silk) and the text fields move with it.

The sweep walks every family ``connectors.build`` dispatches, so a new family
is held to the same rule, and reads the written ``.kicad_mod`` back.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.connectors import build as B
from kicad_mcp.connectors import generators as C
from kicad_mcp.footprints import klc_marks as K
from kicad_mcp.footprints import save_to_pretty
from kicad_mcp.footprints.generators import CRTYD_CLEARANCE
from kicad_mcp.footprints.parse import parse_kicad_mod
from kicad_mcp.footprints.validate import find_silk_over_pads

from .test_connector_courtyard_pin1_2694 import _bbox, _inset, _layer_pts, _pad_boxes

#: Per-family sweep: (pincount, extra kwargs) for each variant generated.
_JST = [(n, {"include_mount_tabs": tabs}) for n in (2, 3, 4, 6, 8, 12)
        for tabs in (True, False)]
_HDR = [(n, {"rows": r}) for n in (2, 3, 5, 10) for r in (1, 2)]
_VARIANTS: dict[str, list[tuple[int, dict]]] = {
    "PIN_HEADER": _HDR,
    "PIN_HEADER_SMT": _HDR,
    **{f"JST_{s}": _JST for s in sorted(C._JST_SERIES)},
    "SCREW_TERMINAL": [(n, {}) for n in (2, 3, 6)],
    "FFC": [(n, {"pitch_mm": p}) for n, p in ((2, 1.0), (10, 0.5), (24, 0.5),
                                              (6, 1.25))],
    "FPC": [(8, {"pitch_mm": 0.8})],
    "USB_C_16P": [(16, {})],
    "USB_C_24P": [(24, {})],
}
_CASES = [pytest.param(fam, n, kw, id=f"{fam}-{n}-" + "-".join(
              f"{k}={v}" for k, v in kw.items()))
          for fam, variants in _VARIANTS.items() for n, kw in variants]


def _build(tmp_path: Path, family: str, pincount: int, kw: dict) -> Path:
    gen, defaults = B._FAMILY_DISPATCH[family]
    args = {**defaults, **kw, "name": "c"}
    if family not in ("USB_C_16P", "USB_C_24P"):
        args["cols" if family.startswith("PIN_HEADER") else "pincount"] = pincount
    return save_to_pretty(gen(**args), tmp_path / "c.pretty", "c")


def _text_band(node, kind: str) -> tuple[float, float]:
    """The y extent of the ``kind`` (reference / value) text, from its at + size."""
    for n in node:
        if (isinstance(n, list) and sexpr.tag_of(n) in ("fp_text", "property")
                and str(n[1]).strip('"').lower() == kind):
            y = float(sexpr.first(n, "at")[2])
            size = sexpr.first(sexpr.first(sexpr.first(n, "effects"), "font"), "size")
            return y - float(size[2]) / 2, y + float(size[2]) / 2
    pytest.fail(f"no {kind} text")


def test_sweep_covers_every_dispatched_family():
    assert set(_VARIANTS) == set(B._FAMILY_DISPATCH)


@pytest.mark.parametrize(("family", "pincount", "kw"), _CASES)
def test_pin1_triangle_inside_courtyard_clear_of_pads_and_text(
        tmp_path, family, pincount, kw):
    path = _build(tmp_path, family, pincount, kw)
    node = sexpr.loads(path.read_text())
    silk = _layer_pts(node, "F.SilkS")
    assert silk, f"{family}: no silk pin-1 mark"
    tri = K._pts_box(silk, K.SILK_STROKE_MM / 2)
    crt = _bbox(_layer_pts(node, "F.CrtYd"))
    assert _inset(crt, tri) >= CRTYD_CLEARANCE - 1e-6, (family, crt, tri)
    # Still clear of every pad's copper — numbered, tab, shield, hole.
    for num, box in _pad_boxes(node):
        assert K._gap(tri, box) >= K.SILK_PAD_CLEARANCE_MM - 1e-6, (family, num)
    assert find_silk_over_pads(parse_kicad_mod(path)) == []
    # And off the text fields, which sit outside the (grown) courtyard.
    for kind in ("reference", "value"):
        lo, hi = _text_band(node, kind)
        assert hi <= tri[1] - CRTYD_CLEARANCE + 1e-6 or lo >= tri[3] + CRTYD_CLEARANCE - 1e-6, \
            (family, kind, (lo, hi), tri)


def test_grow_over_silk_only_grows():
    crt = (-1.0, -1.0, 1.0, 1.0)
    assert K.grow_over_silk(crt, None, 0.25) == crt
    inside = [(0.0, 0.0), (0.2, 0.1), (0.1, 0.2)]
    assert K.grow_over_silk(crt, inside, 0.25) == crt
    out = K.grow_over_silk(crt, [(0.0, 1.2), (0.3, 1.5), (-0.3, 1.5)], 0.25)
    assert out[:3] == crt[:3]
    assert out[3] == pytest.approx(1.5 + K.SILK_STROKE_MM / 2 + 0.25)

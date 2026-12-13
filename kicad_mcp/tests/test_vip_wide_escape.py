"""Wide power-net via-in-pad escape — the multi-rail-QFN routing residual fix
(tps65263, 2026-06-29).

The wide power nets (LX/VIN/VOUT) route their trace almost to the IC pad but
can't make the final fine-pitch attachment across the boxed pin ring. A
DRC-filtered via-in-pad on the wide pads lets Freerouting finish them on a free
layer. These tests pin the GATE (``_route_plan`` enables ``via_in_pad_fanout=
"wide"`` only for the multi-rail recipe, single-rail bucks stay byte-identical)
and the MODE contract (``_stamp_recipe_via_in_pad_fanout`` targets the bound's
wide nets in "wide" mode, and is a no-op for an unknown/empty mode). The full
escape (11 → 6 unrouted, real Freerouting, ×3) is proven at the integration
level — see design/tps65263_routing_residual_2026-06-29.md.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

from kicad_mcp.authoring import _stamp_recipe_via_in_pad_fanout
from render_nogold_wiring import _route_plan

LIB = ROOT.parent / "packages/silkroute-layout/src/silkroute/layout/authoring/recipes/library"


def _rec(stem):
    return json.loads((LIB / f"{stem}.json").read_text())


def test_route_plan_gates_wide_vip_to_multi_rail():
    # tps65263 (the multi-rail recipe) gets the wide via-in-pad escape...
    rec = _rec("tps65263")
    assert rec.get("_multi_rail_note"), "tps65263 should carry the multi-rail note"
    _spec, build_kw, _strip = _route_plan({"board": {}}, rec)
    assert build_kw.get("via_in_pad_fanout") == "wide"
    # ...and it rides alongside the rank-wrap spoke (both multi-rail-gated).
    assert build_kw.get("rank_wrap_overflow") is True
    # the wide escape is microvia-class ⇒ the gallery opts into HDI so it fires.
    assert build_kw.get("hdi_via_escape") is True
    # the QFN exposed thermal pad needs the under-IC GND via field (EPAD→plane) or
    # it reads unconnected to AGND — the datasheet thermal path, multi-rail-gated.
    assert build_kw.get("thermal_via_field") is True


def test_route_plan_single_rail_buck_no_wide_vip():
    # A single-rail buck (tps546c23) must NOT get the lever — byte-identical there.
    rec = _rec("tps546c23")
    assert not rec.get("_multi_rail_note")
    _spec, build_kw, _strip = _route_plan({"board": {}}, rec)
    assert "via_in_pad_fanout" not in build_kw
    assert "rank_wrap_overflow" not in build_kw


def test_stamp_vip_unknown_mode_is_noop(tmp_path):
    # The stamper is a no-op for any mode outside {plane, full, wide} (default "").
    fake_pcb = tmp_path / "x.kicad_pcb"
    fake_pcb.write_text("(kicad_pcb)")
    assert _stamp_recipe_via_in_pad_fanout(fake_pcb, [object()], None, "") == 0
    assert _stamp_recipe_via_in_pad_fanout(fake_pcb, [object()], None, "bogus") == 0
    # ...and a no-op when there are no bounds, regardless of mode.
    assert _stamp_recipe_via_in_pad_fanout(fake_pcb, [], None, "wide") == 0


# --- In1-free guard (issue SR-117) --------------------------------------------
#
# The "wide" microvia spans F.Cu↔In1.Cu, so it only helps where In1.Cu is a FREE
# routing layer. If In1.Cu carries a plane pour (the GND plane on a standard
# 4-layer stack — adp5052 et al.), a F↔In1 microvia lands in foreign plane copper.
# A top-side laser microvia can only reach In1.Cu, so the correct behaviour is to
# SKIP the stamp and flag it, not stamp into the plane. tps65263 pours GND on
# B.Cu → In1 free → the lever still fires.
from types import SimpleNamespace

_IN1_POURED = (
    '(kicad_pcb (zone (net 1) (net_name "GND") (layer "In1.Cu")'
    ' (polygon (pts (xy 0 0) (xy 10 0) (xy 10 10) (xy 0 10)))))'
)
_IN1_FREE = (  # GND poured on B.Cu instead (the tps65263 stackup) → In1 is free
    '(kicad_pcb (zone (net 1) (net_name "GND") (layer "B.Cu")'
    ' (polygon (pts (xy 0 0) (xy 10 0) (xy 10 10) (xy 0 10)))))'
)


def _wide_bound():
    return SimpleNamespace(ic_ref="U1", wide_nets=[(0.5, "VOUT")])


def test_wide_vip_skips_when_in1_poured(tmp_path):
    # In1.Cu carries a plane → wide-vip self-skips (returns 0) and flags the skip.
    pcb = tmp_path / "in1_poured.kicad_pcb"
    pcb.write_text(_IN1_POURED)
    report: dict = {}
    circuit = SimpleNamespace(parts=[], nets=[])
    n = _stamp_recipe_via_in_pad_fanout(pcb, [_wide_bound()], circuit, "wide",
                                        report=report)
    assert n == 0
    assert report.get("via_in_pad_fanout_skipped") == "in1_poured"


def test_wide_vip_fires_when_in1_free(tmp_path):
    # In1.Cu free (GND on B.Cu) → the guard does NOT skip; no skip flag is set.
    # (No real IC geometry here, so 0 vias stamp, but crucially the guard is
    # transparent — the skip flag is absent, unlike the In1-poured branch.)
    pcb = tmp_path / "in1_free.kicad_pcb"
    pcb.write_text(_IN1_FREE)
    report: dict = {}
    circuit = SimpleNamespace(parts=[], nets=[])
    _stamp_recipe_via_in_pad_fanout(pcb, [_wide_bound()], circuit, "wide",
                                    report=report)
    assert "via_in_pad_fanout_skipped" not in report

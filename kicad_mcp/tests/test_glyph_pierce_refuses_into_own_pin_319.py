"""#319: a pierce-clearing pass may not turn a power glyph back along its own pin.

Seen while #318 cut its ``usb_hs_si`` fixture down: the FT232H core without the
crystal and its two load caps (``Y1``, ``C9``, ``C10``), built with the pinned combo
through the golden harness's ship path, drew two bottom-bank ``power:GND`` glyphs
stubless at rot 180, 4.0 mm back up their own ground pins, and a ``+3V3`` the same
way up its supply pin.

The rotation came from ``refine_glyph_pierce``'s pure-rotation fallback, which kept
the into-the-pin spin as a last resort when no other rotation and no outward stub
passed the score gate. ``power_glyph_into_own_pin`` is reporter-only (SR-2059), so
the gate traded a ``wire_through_own_power_body`` for a defect it cannot see. The
spin is now refused (the glyph keeps its pose). ``serialize_glyphs``'s re-face
pass, which sorted the same candidate last, refuses it too.

With the spin refused, the same pass's lateral slide took over and slid two of
those GND glyphs half a pitch onto the bank glyph between them (five
``same_net_power_symbol_overlap``, COSMETIC, so the slide's gate let it through).
The slide now refuses a spot on another glyph.
"""
from __future__ import annotations

import itertools
import json
import re
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.boundary_score import score_schematic
from kicad_mcp.authoring.sch.glyph_into_own_pin import detect_glyphs_into_own_pin
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch_gd import build_memo, glue
from kicad_mcp.authoring.sch_gd.verification import emit_cache, golden

_SPEC = Path(__file__).parent / "fixtures" / "usb_hs_si_318" / "ft232h_core.json"
_DROP = {"Y1", "C9", "C10"}
_COMBO = {"connection_aware_orient": True, "power_glyph_avoid_pierce": True,
          "label_outward_justify": True}


def _spec() -> dict:
    spec = json.loads(_SPEC.read_text())
    spec["parts"] = [p for p in spec["parts"] if p["ref"] not in _DROP]
    for net in spec["nets"]:
        net["nodes"] = [n for n in net["nodes"] if n[0] not in _DROP]
    spec["nets"] = [n for n in spec["nets"] if n["nodes"]]
    return spec


def _build(tmp_path: Path) -> Path:
    spec = _spec()
    saved = dict(emit_cache._RUN_CACHE)   # a monkeypatched build must not be memoized
    build_memo.clear()      # nor served: the orient gate's baseline reads this memo
    try:
        text = golden.shipped_text(spec, glue._run_once(spec, **_COMBO), _COMBO)
    finally:
        build_memo.clear()
        emit_cache._RUN_CACHE.clear()
        emit_cache._RUN_CACHE.update(saved)
    n = itertools.count()
    sch = tmp_path / "ft232h_cut.kicad_sch"
    sch.write_text(re.sub("<UUID>", lambda _m: f"00000000-0000-4000-8000-{next(n):012d}",
                          text))
    return sch


def _into_pin(sch: Path) -> list[str]:
    return [v.description for v in detect_glyphs_into_own_pin(build_pool_from_sch(sch))]


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    return _build(tmp_path_factory.mktemp("ft232h_cut"))


def test_no_glyph_is_turned_back_up_its_own_pin(built):
    assert _into_pin(built) == []


def test_no_glyph_is_slid_onto_another(built):
    sc = score_schematic(built)
    assert not [v for v in sc.cosmetic if v.kind.value == "same_net_power_symbol_overlap"]


@pytest.mark.slow
def test_with_the_predicate_off_the_ground_glyphs_go_up_their_pins(tmp_path, monkeypatch):
    """The control (~75 s): blind ``refine_glyph_pierce`` to the predicate and the
    rot-180 GND glyphs on the FT232H's bottom bank come back."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry import power_glyph_refine as pgr
    monkeypatch.setattr(pgr, "faces_into_own_pin", lambda *a, **k: False)
    hits = _into_pin(_build(tmp_path))
    gnd = [h for h in hits if "'GND' (power:GND)" in h and "rot 180" in h]
    assert len(gnd) == 2, hits


@pytest.mark.slow
def test_without_the_slide_guard_the_glyphs_pile_up(tmp_path, monkeypatch):
    """The control for the slide guard (~75 s): the spin refused, the guard off."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry import power_glyph_refine as pgr
    monkeypatch.setattr(pgr, "_lands_on_glyph", lambda *a, **k: False)
    sch = _build(tmp_path)
    assert _into_pin(sch) == []
    sc = score_schematic(sch)
    assert [v for v in sc.cosmetic if v.kind.value == "same_net_power_symbol_overlap"]

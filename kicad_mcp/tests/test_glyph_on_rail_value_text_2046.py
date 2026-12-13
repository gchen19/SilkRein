"""SR-2046 — a power glyph drawn on ANOTHER rail's net-name text must be priced.

Reported on the round-5 ``rs485_node`` sheet: J3 pin 5's GND triangle was
re-stubbed onto the ``+5V`` text of pin 6's rail symbol, and no tier of the
production lens named the two symbols together. The cause was SR-2230's: the
emitter drew a rail's Value text 3 mm along the PIN's outward vector, while
every placer and both scorer lenses boxed it along the GLYPH's extent, so on a
lateral pin the text sat beside the arrow, in nobody's box — unscored (half 1)
and undodged by the glyph movers (half 2). PR SR-2237 (ab46b738) moved the text
into the modelled box; ``test_power_value_text_one_geometry_2230`` pins that
the emitted anchor lies inside the box every mover reserves (half 2).

Verified on main 43d069a5 (2026-10-30): the rs485_node no-draw build now puts
J3.5's GND on a stub clear of ``+5V``; a drawn-ink census finds 0 glyph-on-
foreign-rail-text overlaps on the 101 ``sch_gd_emit`` goldens and the 97 hand
references. What was never pinned is half 1 — that the scorer prices the
overlap when it does happen. That, and the corpus count, are pinned here.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.authoring.sch.boundary_score_api import score_schematic
from kicad_mcp.authoring.sch.label_geometry import (
    power_glyph_extent_unit,
    power_value_text_anchor,
)
from kicad_mcp.authoring.sch.power_symbols import emit_power_symbol

_GOLDENS = Path(__file__).parent / "goldens" / "sch_gd_emit"
_RAIL_AT = (100.0, 100.0)


def _sheet(tmp_path, name: str, blocks: list[str]) -> Path:
    p = tmp_path / f"{name}.kicad_sch"
    p.write_text('(kicad_sch (version 20250114) (generator "t")\n'
                 + "".join(blocks) + "\n)\n")
    return p


def _findings_naming(sch: Path, a: str, b: str) -> list[dict]:
    out = []
    for tier, items in score_schematic(sch).to_dict()["violations"].items():
        for v in items:
            d = v["description"]
            if f"'{a}'" in d and f"'{b}'" in d:
                out.append(dict(v, tier=tier))
    return out


def _gnd_over_text(rail: str, rot: int) -> tuple[float, float]:
    """A GND anchor whose triangle covers the corner of ``rail``'s Value text
    but stays one arrow-width clear of the arrow itself, across the pin axis."""
    vx, vy = power_value_text_anchor(rail, _RAIL_AT, rot, lib_id=f"power:{rail}")
    ex, _ey = power_glyph_extent_unit(rail, rot, lib_id=f"power:{rail}")
    # Step across the axis by the GND bar's half-width plus a little, so the
    # triangle's edge (not its apex) lands on the text; GND rot 0 hangs DOWN
    # from its anchor, so lift the anchor to put the triangle across the text.
    if ex == 0:            # vertical rail: text centred on x = vx
        return (vx - 2.1, vy - 1.0)
    return (vx, vy - 2.6)  # horizontal rail: text centred on y = vy


@pytest.mark.parametrize("rail", ["+5V", "+3V3"])
@pytest.mark.parametrize("rot", [0, 90, 180, 270])
def test_a_glyph_on_another_rails_value_text_is_priced(tmp_path, rail, rot):
    gnd = _gnd_over_text(rail, rot)
    sch = _sheet(tmp_path, f"on_{rot}", [
        emit_power_symbol(f"power:{rail}", rail, _RAIL_AT, rot, "u1", "s", "a"),
        emit_power_symbol("power:GND", "GND", gnd, 0, "u2", "s", "b"),
    ])
    assert len(glyphs_on_foreign_rail_text(sch)) == 1   # the ink IS on the text
    hits = _findings_naming(sch, "GND", rail)
    assert hits, f"GND at {gnd} on {rail}'s text (rot {rot}) is unpriced"
    assert {h["tier"] for h in hits} <= {"lethal", "hard"}, hits


@pytest.mark.parametrize("rail", ["+5V", "+3V3"])
def test_the_same_pair_apart_is_not(tmp_path, rail):
    sch = _sheet(tmp_path, "apart", [
        emit_power_symbol(f"power:{rail}", rail, _RAIL_AT, 0, "u1", "s", "a"),
        emit_power_symbol("power:GND", "GND", (_RAIL_AT[0] - 10.16, 96.0), 0,
                          "u2", "s", "b"),
    ])
    assert _findings_naming(sch, "GND", rail) == []


# ---- the drawn-ink census, read from the file rather than the scorer's model ----

def _drawn_value_boxes(root) -> list[tuple[str, tuple, tuple]]:
    """``(lib, anchor+rot, visible-Value text box)`` per power symbol, the text
    boxed where the FILE puts it (centre-justified, 0.75 em per glyph)."""
    out = []
    for inst in root[1:]:
        if not (isinstance(inst, list) and sexpr.tag_of(inst) == "symbol"):
            continue
        lib = sexpr.first(inst, "lib_id")[1]
        if not lib.startswith("power:"):
            continue
        at = sexpr.first(inst, "at")
        box = None
        for p in sexpr.find_all(inst, "property"):
            if p[1] != "Value":
                continue
            eff = sexpr.first(p, "effects") or []
            hide = sexpr.first(eff, "hide") if eff else None
            if hide is not None and str(hide[1] if len(hide) > 1 else "yes") == "yes":
                continue
            pat = sexpr.first(p, "at")
            w, h = len(p[2]) * 1.27 * 0.75, 1.27
            if float(pat[3] if len(pat) > 3 else 0) % 180:
                w, h = h, w
            box = (p[2], (pat[1] - w / 2, pat[2] - h / 2, pat[1] + w / 2, pat[2] + h / 2))
        out.append((lib, (float(at[1]), float(at[2]), float(at[3])), box))
    return out


def _glyph_ink(lib: str, x: float, y: float, rot: float) -> tuple:
    ex, ey = power_glyph_extent_unit(lib.split(":", 1)[1], int(rot), lib_id=lib)
    along, half = 3.0, 1.27
    x0, x1 = sorted((x, x + ex * along))
    y0, y1 = sorted((y, y + ey * along))
    if ex == 0:
        x0, x1 = x - half, x + half
    if ey == 0:
        y0, y1 = y - half, y + half
    return (x0, y0, x1, y1)


def glyphs_on_foreign_rail_text(sch: Path) -> list[str]:
    syms = _drawn_value_boxes(sexpr.load(sch))
    hits = []
    for lib, (x, y, rot), _ in syms:
        if lib.endswith("PWR_FLAG"):
            continue                       # a flag blesses the net it sits on
        ink = _glyph_ink(lib, x, y, rot)
        own = lib.split(":", 1)[1]
        for _lib2, _at2, box in syms:
            if box is None or box[0] == own:
                continue
            t = box[1]
            a = (max(0.0, min(ink[2], t[2]) - max(ink[0], t[0]))
                 * max(0.0, min(ink[3], t[3]) - max(ink[1], t[1])))
            if a > 0.2:
                hits.append(f"{own}@({x:.2f},{y:.2f}) on '{box[0]}' ({a:.2f} mm²)")
    return hits


def test_the_census_sees_the_reported_shape(tmp_path):
    """The corpus check below is only worth its zero if it fires on a positive."""
    gnd = _gnd_over_text("+5V", 0)
    sch = _sheet(tmp_path, "pos", [
        emit_power_symbol("power:+5V", "+5V", _RAIL_AT, 0, "u1", "s", "a"),
        emit_power_symbol("power:GND", "GND", gnd, 0, "u2", "s", "b"),
    ])
    assert len(glyphs_on_foreign_rail_text(sch)) == 1


def test_no_golden_draws_a_glyph_on_another_rails_name():
    sheets = sorted(_GOLDENS.glob("*.canon.sch"))
    assert len(sheets) >= 100
    bad = {s.name: h for s in sheets if (h := glyphs_on_foreign_rail_text(s))}
    assert bad == {}

"""SR-2142: a bypass-rail row's first cap must keep a slot for its Value caption.

On tps61235's VOUT row the first cap sat with the IC lead 2.54 mm past the pin
tips and its body 4.32 mm past them -- 1.78 mm apart, less than the caption
clearance -- so its Reference took the slot above and ``_value_fallback`` put
``22uF`` on the cap's own body (a part's own body is exempt from every occupancy
count, so that slot reads clean). ``_row_start_mm`` now starts the row where the
first cap's inboard side holds its Reference past the outermost lead column.

The issue's other case (tps56a37 C4 under ``{bootstrap_cap, decap_anchor}``, a
combo only a forced build reaches since SR-2842) is
a legibility_refine pack, not a bypass row; it is tracked separately (SR-2508).

Second half: on the sheet tps61235 SHIPS, ``fb_divider`` stands its column
inboard of that row and the caption came back. The row now also starts past the
column's captions (``fb_divider.inboard_column_reach_mm``).
"""
from __future__ import annotations

import itertools
import re
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)
from tests._tps61235_assets import tps61235_symbol  # noqa: F401  (autouse)

#: The scorer's cosmetic threshold: an own-body overlap at or above it is the
#: caption the SR-1742 ratchet counts.
_OWN_BODY_MM2 = 0.5


def _own_body_overlap_mm2(sch_text: str, tmp, ref: str, field: str) -> float:
    """Overlap area of ``ref``'s ``field`` caption with ``ref``'s own body."""
    ctr = itertools.count()
    tmp.write_text(re.sub(r'"<UUID>"', lambda _m: f'"{next(ctr):08x}-0000-4000-8000-'
                          f'000000000000"', sch_text))
    obs = list(build_pool_from_sch(tmp).iter_obstacles())
    sym = next(o.uuid.rsplit("/prop/", 1)[0] for o in obs
               if o.kind is Kind.FREE_TEXT and o.name == f"[Reference] {ref}")
    body = next(o.bbox for o in obs if o.kind is Kind.BODY and o.uuid == sym)
    cap = next(o.bbox for o in obs if o.kind is Kind.FREE_TEXT
               and o.uuid == f"{sym}/prop/{field}")
    return (max(0.0, min(cap[2], body[2]) - max(cap[0], body[0]))
            * max(0.0, min(cap[3], body[3]) - max(cap[1], body[1])))


# --- the bypass-rail row's first cap (tps61235 C2) -----------------------------

def test_row_start_clears_the_lead_for_the_first_caps_reference():
    """One bank of two-character refs: lead 2.84 past the tips, 3.0 clearance, a
    2.46 mm Reference box and the 2.03 mm half-plate need 10.33 mm — 11.43 on the
    grid, up from the fixed 6.35. The old value is the floor, never exceeded
    downward; a second bank's lead column (+1.27) and a three-character ref
    reach 12.7."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.bypass_rail import _row_start_mm
    ctx = SimpleNamespace(part_at={}, symbol_of=lambda r: None, catalog=None)
    one = [SimpleNamespace(cap_refs=("C2", "C3", "C4"))]
    assert _row_start_mm(ctx, one) == pytest.approx(11.43)
    two = [*one, SimpleNamespace(cap_refs=("C10",))]
    assert _row_start_mm(ctx, two) == pytest.approx(12.7)
    assert _row_start_mm(ctx, [SimpleNamespace(cap_refs=())]) >= 6.35


def test_tps61235_c2_value_is_off_its_own_body(tmp_path):
    """The issue's second signal: the first cap of tps61235's VOUT row no longer
    draws ``22uF`` across its own plates (it was one of the ten the SR-1742 ratchet
    counted), and the row's other captions stay off their bodies too."""
    text = gh.emit_fixed("tps61235", {})
    for ref in ("C2", "C3", "C4"):
        for field in ("value", "reference"):
            assert _own_body_overlap_mm2(text, tmp_path / "s.kicad_sch", ref, field) \
                < _OWN_BODY_MM2, (ref, field)


# --- a feedback-divider column standing inboard of the row ---------------------

#: tps61235's shipped combo: the SR-102 rescue ladder composes these two.
_TPS61235_SHIPPED = {"fb_divider": True, "power_glyph_avoid_pierce": True}


def test_row_start_stands_past_a_divider_columns_captions():
    """The column's body ends 7.37 mm past the tips (6.35 tap + half an R) and
    its captions take 3.0 clearance and a four-character box (4.62): 14.98. The
    first cap's own inboard caption (``22uF``, 4.62) and half-plate (2.03) go
    past that: 21.63, 22.86 on the grid. No column, no change."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.bypass_rail import _row_start_mm
    caps = {r: SimpleNamespace(value="22uF") for r in ("C2", "C3", "C4")}
    ctx = SimpleNamespace(part_at=caps, symbol_of=lambda r: None, catalog=None)
    one = [SimpleNamespace(cap_refs=("C2", "C3", "C4"))]
    assert _row_start_mm(ctx, one, 0.0) == _row_start_mm(ctx, one)
    assert _row_start_mm(ctx, one, 6.35 + 1.016 + 3.0 + 4.618) == pytest.approx(22.86)
    # A column that reaches less than the lead's own slot changes nothing.
    assert _row_start_mm(ctx, one, 1.0) == _row_start_mm(ctx, one)


def test_no_divider_lever_no_column_reach():
    """``fb_divider`` off (every default build): the row is never asked to move."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.fb_divider import (
        inboard_column_reach_mm,
    )
    ctx = SimpleNamespace(use_fb_divider=False)
    assert inboard_column_reach_mm(ctx, "U1", 1, 100.0, (0.0, 50.0)) == 0.0


def test_tps61235_shipped_c2_value_is_off_its_own_body(tmp_path):
    """The shipped sheet: ``fb_divider`` stands R5 between U1 and the VOUT row.
    The row used to start 5.08 mm outboard of the column, R5's captions took the
    slots beside and below C2, and ``22uF`` went back onto C2's plates (1.29 mm²,
    SR-2574). The row now starts past R5's captions; the divider is still a posed
    column (R5 over R6 on one x), not label-connected floaters."""
    text = gh.emit_fixed("tps61235", _TPS61235_SHIPPED)
    sch = tmp_path / "s.kicad_sch"
    for ref in ("C2", "C3", "C4", "R5", "R6"):
        for field in ("value", "reference"):
            assert _own_body_overlap_mm2(text, sch, ref, field) < _OWN_BODY_MM2, \
                (ref, field)
    obs = list(build_pool_from_sch(sch).iter_obstacles())
    box = {}
    for o in obs:
        if o.kind is Kind.FREE_TEXT and o.name.startswith("[Reference] "):
            sym = o.uuid.rsplit("/prop/", 1)[0]
            box[o.name.split("] ", 1)[1]] = next(
                b.bbox for b in obs if b.kind is Kind.BODY and b.uuid == sym)
    assert box["R5"][0] == pytest.approx(box["R6"][0]), "divider is not a column"
    assert box["R5"][3] < box["R6"][1], "R_top is not above R_bot"
    # ...and C2's body stands clear of R5's body by R5's caption slot and its own.
    assert box["C2"][0] - box["R5"][2] > 3.0 + 4.6 + 4.6

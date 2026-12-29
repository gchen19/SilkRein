"""SR-2839 — L3's crossing-trunk -> label gate could not see a pin label dropped on a rail glyph.

``_stage_trunk_to_label`` converts a pierced trunk into pin labels and keeps the
conversion when crossings strictly drop, no short is added and (L, H, S) does not
rise — scored with the ink frame off (SR-1534-SR-1536), where ``power_glyph_on_label``
is unpriced. On tps61235 under the forced pair
``{label_outward_justify, power_glyph_avoid_pierce}`` (main c30cc3d4) the CC
conversion put a pin label under a GND glyph that an earlier pierce clear had
re-faced 90 -> 270 before any CC label existed: production lex (1, 0, 9, 13), ink
lens (1, 1, 5, 13), the LETHAL being that GND on ``CC``. With the glyph-on-label
count as a fourth element of the L3 score that no conversion may raise (SR-2166's
pattern for ``legibility_refine`` and the glyph pass): (0, 0, 9, 13) / (0, 1, 5, 13).
"""
from __future__ import annotations

from pathlib import Path

from kicad_mcp.authoring.sch_gd.trunk_pick import _accepted
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)
from tests._tps61235_assets import tps61235_symbol  # noqa: F401  (autouse)

_PAIR = {"label_outward_justify": True, "power_glyph_avoid_pierce": True}


def test_a_glyph_on_label_rise_vetoes_an_otherwise_winning_conversion():
    pre = ((0, 0, 9, 12), 2, 0, 0)
    win = ((0, 0, 9, 12), 0, 0, 0)
    on_label = ((0, 0, 9, 12), 0, 0, 1)
    assert _accepted(pre, win)
    assert not _accepted(pre, on_label)
    # never bought by a crossing or tier drop, and a drop in it is fine
    assert not _accepted(((1, 0, 9, 12), 3, 0, 0), ((0, 0, 9, 12), 0, 0, 1))
    assert _accepted(((0, 0, 9, 12), 2, 0, 1), ((0, 0, 9, 12), 0, 0, 0))


def test_the_three_slot_score_keeps_its_gate():
    """Callers that score without the term (``test_trunk_pick_2384``) are unchanged."""
    assert _accepted(((0, 0, 9, 12), 2, 0), ((0, 0, 9, 12), 1, 0))
    assert not _accepted(((0, 0, 9, 12), 2, 0), ((0, 0, 9, 12), 1, 1))


def test_tps61235_forced_pair_ships_no_glyph_on_label(tmp_path: Path):
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    from kicad_mcp.authoring.sch_gd.verification.golden import emit_fixed, load_spec
    out = tmp_path / "tps61235.kicad_sch"
    out.write_text(emit_fixed("tps61235", _PAIR))
    d = diagnose(out, load_spec("tps61235"))
    kinds = [v["kind"] for v in d["violations"] if v["tier"] == "lethal"]
    assert "power_glyph_on_label" not in kinds, kinds
    assert d["lex"][0] == 0, d["lex"]

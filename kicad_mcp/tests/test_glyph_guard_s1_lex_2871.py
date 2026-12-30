"""SR-2871 — the S1 glyph-refine emit guard takes a lexicographic (L, H, S) tier test.

``_stage_glyph_label_refine`` re-emits after ``refine_power_glyphs`` and reverts
the whole refine unless the emitted frame improves. With a non-LETHAL objective
(the pierce lever alone) it used to forbid any HARD or SOFT rise, so a clear of a
HARD ``wire_through_own_power_body`` that cost one SOFT was thrown away. On
tps61235 under ``{label_outward_justify, power_glyph_avoid_pierce}`` (main
e925b66b) the guard read lex (0,1,2,13) -> (0,0,3,12) and reverted, shipping the
SW glyph with its own stub through it, while a build whose base SOFT was already
3 kept the same move. The LETHAL-objective branch was already lexicographic.
"""
from __future__ import annotations

from pathlib import Path

from kicad_mcp.authoring.sch_gd.glue_stages_refine import _s1_tiers_hold
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)
from tests._tps61235_assets import tps61235_symbol  # noqa: F401  (autouse)

_PAIR = {"label_outward_justify": True, "power_glyph_avoid_pierce": True}


def test_a_hard_drop_may_buy_soft():
    assert _s1_tiers_hold((0, 1, 2, 13), (0, 0, 3, 12))     # tps61235's trade
    assert _s1_tiers_hold((0, 8, 1, 27), (0, 4, 2, 25))     # a tps546c23 candidate
    assert _s1_tiers_hold((0, 3, 2, 0), (0, 1, 4, 0))       # one SOFT per HARD dropped


def test_but_only_one_soft_per_hard_dropped():
    assert not _s1_tiers_hold((0, 1, 2, 13), (0, 0, 4, 0))
    assert not _s1_tiers_hold((0, 3, 2, 0), (0, 1, 5, 0))


def test_lethal_and_held_hard_keep_their_rules():
    assert not _s1_tiers_hold((0, 1, 2, 13), (1, 0, 0, 0))   # LETHAL never bought
    assert not _s1_tiers_hold((0, 1, 2, 13), (0, 1, 3, 0))   # HARD held: SOFT may not rise
    assert not _s1_tiers_hold((0, 1, 2, 13), (0, 2, 0, 0))   # HARD may not rise
    assert _s1_tiers_hold((0, 1, 2, 13), (0, 1, 2, 99))      # cosmetic is not a tier here
    assert _s1_tiers_hold((1, 3, 5, 0), (0, 9, 9, 0))        # a LETHAL drop buys anything
    assert not _s1_tiers_hold((0, 1), (0, 0, 0))             # short lex: no verdict


def test_tps61235_forced_pair_ships_the_sw_pierce_cleared(tmp_path: Path):
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    from kicad_mcp.authoring.sch_gd.verification.golden import emit_fixed, load_spec
    out = tmp_path / "tps61235.kicad_sch"
    out.write_text(emit_fixed("tps61235", _PAIR))
    d = diagnose(out, load_spec("tps61235"))
    kinds = [v["kind"] for v in d["violations"] if v["tier"] in ("lethal", "hard")]
    assert "wire_through_own_power_body" not in kinds, (d["lex"], kinds)
    assert tuple(d["lex"][:2]) == (0, 0), d["lex"]

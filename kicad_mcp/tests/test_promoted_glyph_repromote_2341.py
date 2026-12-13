"""SR-2341 — a rail glyph the restub cannot clear off a promoted global label gets the net's
other label promoted instead.

The sheet the issue measured (solar_charger_full, ipl on, ~1 h to build) is in the PR; these
tests pin the swap rule on a two-label net with the scorer and the restub faked.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch import promoted_glyph_repromote as rp
from kicad_mcp.authoring.sch.emit import emit_global_label


def _plain(name, x, y, rot, just, uuid):
    return (f'\t(label "{name}"\n\t\t(at {x:.4f} {y:.4f} {rot})\n'
            f"\t\t(effects (font (size 1.27 1.27)) (justify {just}))\n"
            f'\t\t(uuid "{uuid}")\n\t)\n')


A = _plain("N", 10, 20, 180, "right", "ua")
B = _plain("N", 30, 15, 90, "left", "ub")
OTHER = _plain("M", 50, 50, 0, "left", "uc")
ORIGINAL = "(kicad_sch\n" + A + B + OTHER + ")\n"
# The pass promoted B (the vertical one); the GND glyph g1 sits stuck on it.
PROMOTED_B = ORIGINAL.replace(B, emit_global_label("N", (30, 15), "ub", rotation_deg=90,
                                                   justify="left") + "\n")


def _score_for(stuck_on: set[str]):
    """The glyph g1 is LETHAL on the global label when that label's uuid is in ``stuck_on``."""
    def score(text):
        u = _global_uuid(text)
        vs = [{"kind": "power_glyph_on_label", "tier": "LETHAL", "items": ["g1", u]}
              ] if u in stuck_on else []
        return [{"violations": {"lethal": vs}}]
    return score


def _global_uuid(text):
    m = rp._GLOBAL.search(text)
    return m[3] if m else None


def _lex(text):
    # A global on B leaves the glyph LETHAL; on A it does not.
    return (1, 0, 0, 0) if _global_uuid(text) == "ub" else (0, 1, 0, 0)


@pytest.fixture(autouse=True)
def _no_restub(monkeypatch):
    monkeypatch.setattr(rp, "restub_glyphs_off_promoted", lambda t, *a, **k: (t, []))


def test_stuck_glyph_moves_the_global_to_the_other_label():
    text, swapped = rp.repromote_stuck_globals(PROMOTED_B, ORIGINAL, {"N"}, _lex,
                                               _score_for({"ub"}))
    assert _global_uuid(text) == "ua"
    assert B in text                             # B is back to the exact plain block
    assert '(global_label "N"\n\t\t(shape bidirectional)\n\t\t(at 10.0000 20.0000 180)' in text
    assert OTHER in text
    assert swapped == [{"net": "N", "was": [1, 0, 0, 0], "lex": [0, 1, 0, 0]}]


def test_no_stuck_glyph_leaves_the_sheet_alone():
    text, swapped = rp.repromote_stuck_globals(PROMOTED_B, ORIGINAL, {"N"}, _lex,
                                               _score_for(set()))
    assert text == PROMOTED_B and swapped == []


def test_a_swap_that_is_not_strictly_better_is_refused():
    text, swapped = rp.repromote_stuck_globals(PROMOTED_B, ORIGINAL, {"N"},
                                               lambda t: (1, 0, 0, 0), _score_for({"ub"}))
    assert text == PROMOTED_B and swapped == []


def test_a_net_the_pass_did_not_promote_is_not_touched():
    text, swapped = rp.repromote_stuck_globals(PROMOTED_B, ORIGINAL, {"M"}, _lex,
                                               _score_for({"ub"}))
    assert text == PROMOTED_B and swapped == []


def test_connectivity_veto_is_honoured():
    text, swapped = rp.repromote_stuck_globals(PROMOTED_B, ORIGINAL, {"N"}, _lex,
                                               _score_for({"ub"}),
                                               keeps_connectivity=lambda t: False)
    assert text == PROMOTED_B and swapped == []

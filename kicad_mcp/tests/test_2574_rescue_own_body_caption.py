"""SR-2574 — the SR-102 rescue ladder may not buy a tier drop with a caption drawn
over its own part's body.

A part's own body is exempt from every occupancy count ("symbol-library
defaults sit at the body edge"), so the tier lex a rung is accepted on cannot
see C2's ``22uF`` drawn across C2. On tps61235 the registry picks ``{}`` and the
``fb_divider`` rung drops the tier (0, 0, 3) -> (0, 0, 0) by standing R5 between
U1 and C2; C2 is left no free Value slot and ``_value_fallback`` puts the text
on its plates (1.29 mm²). The selector's own SR-2035 guard already refuses that
trade (``registry_select._legibility_not_worse``); the rescue runs after it and
did not. The rung guard is the same measure, per rung.

SR-2142 (PR SR-2834) has since fixed the pose: a bypass row starts past an inboard
feedback-divider column, so the ``fb_divider`` rung no longer costs C2 its
Value slot and the guard has nothing to decline on tps61235; when it landed
no rung in the corpus's selections added an own-body caption, so it moved no
pick. It is a BACKSTOP: these tests hold that it still bites when a rung does.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch_gd import registry_rescue as RR
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from kicad_mcp.authoring.sch_gd.verification import legibility_floor as lf
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)
from tests._tps61235_assets import tps61235_symbol  # noqa: F401  (autouse)


class _Log:
    def __init__(self):
        self.rows = []

    def record(self, **kw):
        self.rows.append(kw)


def _counts(monkeypatch, table):
    monkeypatch.setattr(lf, "own_body_captions_of", lambda res: table[res])


def test_a_rung_that_adds_an_own_body_caption_is_declined(monkeypatch):
    _counts(monkeypatch, {"inc": 0, "cand": 1})
    log = _Log()
    assert RR._rung_draws_own_body_caption("inc", "cand", "fb_divider", diag=log)
    assert [(r["decision"], r["rule"]) for r in log.rows] == [
        ("declined", "caption_over_own_body")]
    assert "fb_divider" in log.rows[0]["rationale"]


@pytest.mark.parametrize("was,now", [(1, 1), (2, 1), (0, 0)])
def test_a_rung_that_holds_or_lowers_the_count_passes(monkeypatch, was, now):
    _counts(monkeypatch, {"inc": was, "cand": now})
    log = _Log()
    assert not RR._rung_draws_own_body_caption("inc", "cand", "x", diag=log)
    assert log.rows == []


@pytest.mark.parametrize("was,now", [(None, 3), (0, None)])
def test_an_unmeasurable_side_does_not_decline(monkeypatch, was, now):
    """Blind-oracle posture, as the SR-1596 rung floor: a harness error must not
    turn the ladder off corpus-wide."""
    _counts(monkeypatch, {"inc": was, "cand": now})
    assert not RR._rung_draws_own_body_caption("inc", "cand", "x")


def _shipped(fixture):
    import json

    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    combo = json.loads(gh._combo_path(fixture).read_text())["combo"]
    return gh.load_spec(fixture), combo, cached_run_once(gh.load_spec(fixture), combo)


def test_the_measure_is_the_corpus_ratchets(tmp_path):
    """``own_body_captions_of(res)`` is ``own_body_captions`` of the sheet the
    golden records — one measure for the ratchet, the selector and the rescue.
    Read on ``series_vref``, whose shipped sheet draws C's ``1uF`` on C."""
    spec, combo, res = _shipped("series_vref")
    out = tmp_path / "s.kicad_sch"
    out.write_text(gh.emit_fixed("series_vref", combo))
    want = lf.own_body_captions(out)
    assert want >= 1, "series_vref no longer draws a caption on its own part — pick another sheet"
    assert lf.own_body_captions_of(res) == want
    assert lf.shipped_own_body_captions(spec, combo) == want


def test_the_guard_bites_on_real_sheets_unpatched():
    """No monkeypatch: the guard, on two real builds, with the real measure.
    The incumbent is tps61235's shipped sheet (0 captions on their own part),
    the candidate a shipped sheet that draws one. They are different fixtures —
    the guard only compares the two builds it is handed — because no rung in
    today's corpus adds one; the ladder itself is exercised in the test below."""
    _s, _c, clean = _shipped("tps61235")
    _s, _c, drawn = _shipped("series_vref")
    assert lf.own_body_captions_of(clean) == 0
    log = _Log()
    assert RR._rung_draws_own_body_caption(clean, drawn, "x", diag=log)
    assert [r["rule"] for r in log.rows] == ["caption_over_own_body"]
    assert not RR._rung_draws_own_body_caption(drawn, clean, "x")
    assert not RR._rung_draws_own_body_caption(drawn, drawn, "x")


def test_tps61235_ships_no_caption_over_its_own_part(tmp_path):
    """The issue's signal, on the recorded pick."""
    import json
    combo = json.loads(gh._combo_path("tps61235").read_text())["combo"]
    out = tmp_path / "s.kicad_sch"
    out.write_text(gh.emit_fixed("tps61235", combo))
    assert lf.own_body_captions(out) == 0, combo


def _walk_tps61235():
    """``ship_guard._post_rescue`` asks the rescue with its memo entry removed,
    so the walk really runs and its records are this call's."""
    from kicad_mcp.authoring.sch_gd import ship_guard
    combo, _res, records = ship_guard._post_rescue(gh.load_spec("tps61235"), {})
    return combo, [r for r in records if r["rule"] == "caption_over_own_body"]


def test_tps61235_ladder_declines_nothing_today():
    """Zero picks moved: with the pose fixed the ``fb_divider`` rung engages
    and the guard records no decline."""
    combo, declined = _walk_tps61235()
    assert combo.get("fb_divider"), combo
    assert declined == []


def test_the_ladder_declines_a_rung_that_adds_an_own_body_caption(monkeypatch):
    """The SR-2574 sheet, re-created on the real ladder. The ``fb_divider`` rung's
    candidate build is made to read one more own-body caption than it draws
    (what it drew before SR-2142); everything else — the rung order, the tier
    drop, the SR-1596 floor, the guard — is the production code. The rung is
    declined, the decline is recorded, and the walk goes on without it."""
    planted = []
    real_try, real_count = RR._try_rescue_rung, lf.own_body_captions_of

    def _try(spec, chosen, cur, flag, circuit, ctx):
        hit = real_try(spec, chosen, cur, flag, circuit, ctx)
        if hit is not None and flag == "fb_divider":
            planted.append(hit[0][1])
        return hit

    def _count(res):
        n = real_count(res)
        return n + 1 if n is not None and any(res is p for p in planted) else n

    monkeypatch.setattr(RR, "_try_rescue_rung", _try)
    monkeypatch.setattr(lf, "own_body_captions_of", _count)
    combo, declined = _walk_tps61235()
    assert planted, "the fb_divider rung never reached the guard — re-read the ladder"
    assert not combo.get("fb_divider"), combo
    assert [r["decision"] for r in declined] == ["declined"]
    assert "fb_divider" in declined[0]["rationale"]

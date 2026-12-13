"""SR-2470 — the SR-126 guard judges the pick against the sheet its fallback SHIPS.

``guard_fires`` compared the post-rescue pick with ``{}`` as BUILT, while
``guarded_fallback`` (SR-2034) — and every standalone check of "would the fallback
be cleaner?" — compared it with ``{}`` as RESCUED. Measured on ce1f7588 (the
SR-2404 merge), tps61088:

* the pick ``{connection_aware_orient, pin_anchor, port_labels}`` rescues to
  ``+power_glyph_avoid_pierce`` and ships (0,1,3,13);
* ``{}`` as built also reads (0,1,3,13) — a tie, so the guard passed the pick
  and it shipped (SR-2423's known-red);
* ``{}`` as rescued, ``{derake_body_ride, power_glyph_avoid_pierce}``, reads
  (0,0,2,13): the pick is a HARD regression against what the fallback ships.

The lens is stubbed (as in ``test_ship_guard_fallback_2034``): SR-2431 removed
that trigger on main, and no committed fixture carries the shape today (census
of the 101 routine goldens, 2026-11-07), so a real fixture would pass vacuously.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch_gd import ship_guard

PICK = {"connection_aware_orient": True, "pin_anchor": True, "port_labels": True}
PICK_RESCUED = {**PICK, "power_glyph_avoid_pierce": True}
BASE_RESCUED = {"derake_body_ride": True, "power_glyph_avoid_pierce": True}
SPEC = {"parts": [{"ref": "U1"}], "nets": [], "_2470": True}


def _k(c):
    return "+".join(sorted(c)) or "{}"


@pytest.fixture
def lens(monkeypatch):
    """The ce1f7588 tps61088 tables; records every rescue and lens question."""
    ship_guard.SHIPPED_LEX_CACHE.clear()
    rescued = {_k(PICK): PICK_RESCUED, "{}": BASE_RESCUED}
    lex = {_k(PICK_RESCUED): (0, 1, 3, 13), "{}": (0, 1, 3, 13),
           _k(BASE_RESCUED): (0, 0, 2, 13)}
    log = {"rescued": [], "lex": []}

    def _post(spec, c, metered=False):
        log["rescued"].append(_k(c))
        return dict(rescued.get(_k(c), c)), None, None

    monkeypatch.setattr(ship_guard, "_post_rescue", _post)
    monkeypatch.setattr(ship_guard, "post_rescue",
                        lambda spec, c, metered=False: _post(spec, c, metered)[:2])
    # The fallback probes through ``probe_rescue`` (the capped ladder);
    # rescue the same way there.
    monkeypatch.setattr(ship_guard, "probe_rescue",
                        lambda spec, c, metered=False: _post(spec, c, metered)[:2])

    def _lex(spec, c, res=None):
        log["lex"].append(_k(c))
        return lex.get(_k(c))

    monkeypatch.setattr(ship_guard, "shipped_diag_lex", _lex)
    yield rescued, lex, log
    ship_guard.SHIPPED_LEX_CACHE.clear()


def test_guard_refuses_a_hard_regression_against_the_rescued_default(lens):
    """The ce1f7588 verdict: the pick ties ``{}`` as built but regresses ``{}``
    as rescued. Before SR-2470 this returned False and the pick shipped."""
    assert ship_guard.guard_fires(SPEC, PICK)


def test_guard_and_fallback_measure_the_same_baseline(lens):
    """The in-selection verdict and the fallback's own measurement ask about
    ONE sheet: ``{}`` as rescued, never ``{}`` as built."""
    _rescued, _lex, log = lens
    ship_guard.guard_fires(SPEC, PICK)
    assert "{}" not in log["lex"], "the guard measured {} as built"
    assert _k(BASE_RESCUED) in log["lex"]
    base = ({}, None, 0.0, (0, 0, 0, 0))
    assert ship_guard.guarded_fallback(SPEC, (PICK, None, 0.0, (0,) * 4), [base],
                                       base, family=lambda t: 0) is base
    assert ship_guard.rescued_base_lex(SPEC) == (0, 0, 2, 13)


def test_a_rescued_default_that_reads_worse_holds_the_pick(lens):
    """Policy A unchanged: when ``{}`` as rescued is as dirty as the pick on
    (lethal, HARD), that is a tie, and a tie keeps the pick."""
    _rescued, lex, _log = lens
    lex[_k(BASE_RESCUED)] = (0, 1, 3, 13)
    assert not ship_guard.guard_fires(SPEC, PICK)


def test_a_clean_pick_never_pays_for_the_defaults_ladder(lens):
    """A pick clean on (lethal, HARD) cannot regress anything, so the guard does
    not walk ``{}``'s rescue ladder for it."""
    _rescued, lex, log = lens
    lex[_k(PICK_RESCUED)] = (0, 0, 5, 20)
    assert not ship_guard.guard_fires(SPEC, PICK)
    assert "{}" not in log["rescued"]


def test_the_rescued_default_is_walked_once_per_spec(lens):
    """Memoised: the guard's verdict and the fallback's probes share one walk."""
    _rescued, _lex, log = lens
    assert ship_guard.guard_fires(SPEC, PICK)
    assert ship_guard.guard_fires(SPEC, PICK)
    ship_guard.guarded_fallback(SPEC, (PICK, None, 0.0, (0,) * 4), [], ({},),
                                family=lambda t: 0)
    assert log["rescued"].count("{}") == 1


def test_an_unmeasurable_rescued_default_never_fires(lens):
    _rescued, lex, _log = lens
    del lex[_k(BASE_RESCUED)]
    assert not ship_guard.guard_fires(SPEC, PICK)

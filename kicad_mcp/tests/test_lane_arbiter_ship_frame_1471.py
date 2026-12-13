"""SR-1471 — ``lane_arbiter`` must be better on the frame the USER RECEIVES, not
only on the candidate frame.

``selection._build_candidate`` builds candidates with ``glyph_pierce_refine=False``
so selection stays neutral to a cosmetic last actor. That frame is NOT
conservative: the final-emit settings (centering, crossing-stub relocate,
horizontal Reference/Value text) can CREATE defects it never applies. Measured on
``tps61088``, candidate ``{decap_anchor, port_labels, lane_arbiter}`` vs incumbent
``{decap_anchor, port_labels}``::

    build[3]    candidate frame  (0, 0, 3, 10)   <- HARD 0
    shipped_lex ship frame       (0, 2, 3, 12)   <- HARD 2  (label_over_annotation)

Both of this lever's gates read the candidate frame, so neither could refuse it:
``_lane_improves`` compares ``(lethal, HARD, family, soft)`` lexicographically and
the FAMILY term decides, and ``_override_holds``' never-declinable HARD sees no
rise. The only thing declining it on main was the guard's ``wofp`` dimension —
and that count was the power-anchor double count this branch fixes (SR-1441), so
correcting the measurement would have shipped the regression.

The integration lock is ``test_sch_gd_registry.py::
test_registry_selects_recorded_combo[tps61088]`` (slow, registry group). These are
the fast unit locks on the predicate itself.
"""
from types import SimpleNamespace

from kicad_mcp.authoring.sch_gd import registry as reg
from tests.util.rebind import rebind_everywhere

# build tuple: (combo, RunResult, honest_area, serial_lex, xnet, overlay, crossing).
# _lane_improves reads [0] (combo) and [3][2] (soft); _family is stubbed below.
_CHOSEN = ({"a": True}, None, 0.0, (0, 0, 2, 9), 0, 0, 0)
_CAND = ({"a": True, "lane_arbiter": True}, None, 0.0, (0, 0, 3, 10), 0, 0, 0)


def _Ctx():
    """Minimal stand-in — _lane_improves only ever reads ``ctx.spec``."""
    return SimpleNamespace(spec={})


def _install(monkeypatch, *, families, finals):
    """Stub the two measurements _lane_improves consults, keyed by combo id."""
    rebind_everywhere(monkeypatch, reg, "_family", lambda ctx, b: families[id(b[0])])
    rebind_everywhere(monkeypatch, reg, "_diag_lex_final", lambda spec, combo: finals[id(combo)])


def test_candidate_frame_win_with_ship_frame_hard_rise_is_REFUSED(monkeypatch):
    """The tps61088 shape: the candidate-frame tuple improves (family 4 -> 3) but
    the FINAL emit gains 2 HARD. Must be refused."""
    _install(monkeypatch,
             families={id(_CAND[0]): (0, 0, 3), id(_CHOSEN[0]): (0, 0, 4)},
             finals={id(_CAND[0]): (0, 2, 3, 12), id(_CHOSEN[0]): (0, 0, 2, 9)})
    assert reg._lane_improves(_Ctx(), _CAND, _CHOSEN) is False


def test_win_on_both_frames_is_ACCEPTED(monkeypatch):
    """Non-vacuity: the two fixtures that legitimately ship the arbiter
    (regulator_with_fb_and_indicator 2 vs 4, lt8640 5 vs 7) improve the final
    frame's HARD, and must still be accepted."""
    _install(monkeypatch,
             families={id(_CAND[0]): (0, 0, 3), id(_CHOSEN[0]): (0, 0, 4)},
             finals={id(_CAND[0]): (0, 2, 3, 5), id(_CHOSEN[0]): (0, 4, 3, 7)})
    assert reg._lane_improves(_Ctx(), _CAND, _CHOSEN) is True


def test_ship_frame_tie_is_ACCEPTED(monkeypatch):
    """The new clause gates on lethal/HARD only, and a TIE there still lets the
    candidate-frame win stand — it must not silently become a strict-drop demand
    (that would retire the lever on every fixture whose HARD is already 0)."""
    _install(monkeypatch,
             families={id(_CAND[0]): (0, 0, 3), id(_CHOSEN[0]): (0, 0, 4)},
             finals={id(_CAND[0]): (0, 0, 9, 99), id(_CHOSEN[0]): (0, 0, 2, 9)})
    assert reg._lane_improves(_Ctx(), _CAND, _CHOSEN) is True


def test_unmeasurable_final_frame_keeps_the_incumbent(monkeypatch):
    """Blind-oracle posture, same as the SR-954 soft lens: a final frame that will
    not build/score declines rather than guessing."""
    for cf, hf in (((0, 0, 2, 9), None), (None, (0, 0, 2, 9)), (None, None)):
        _install(monkeypatch,
                 families={id(_CAND[0]): (0, 0, 3), id(_CHOSEN[0]): (0, 0, 4)},
                 finals={id(_CAND[0]): cf, id(_CHOSEN[0]): hf})
        assert reg._lane_improves(_Ctx(), _CAND, _CHOSEN) is False


def test_candidate_frame_loss_still_short_circuits(monkeypatch):
    """The original contract is unchanged and is still checked FIRST — a
    candidate that does not win the candidate-frame tuple is refused without
    paying for two final-frame emits."""
    calls = []

    def _boom(spec, combo):
        calls.append(combo)
        return (0, 0, 0, 0)

    rebind_everywhere(monkeypatch, reg, "_family", lambda ctx, b: {id(_CAND[0]): (0, 0, 5),
                                        id(_CHOSEN[0]): (0, 0, 4)}[id(b[0])])
    rebind_everywhere(monkeypatch, reg, "_diag_lex_final", _boom)
    assert reg._lane_improves(_Ctx(), _CAND, _CHOSEN) is False
    assert calls == [], "final-frame emits paid for a candidate-frame loser"


def test_diag_lex_final_is_memoised(monkeypatch):
    """SR-1471 — ``_diag_lex_final`` is the expensive half (serialize + ``diagnose``
    with every detector ON) and BOTH consumers re-ask for the same combo: the SR-954
    soft lens re-measures the incumbent on every declined candidate, and the
    lane_arbiter clause above re-measures it once per seed re-fold. Memoised like
    its sibling ``_final_frame_shorts``; sound because ``_run_once`` is a pure
    function of (spec, combo).
    """
    calls = []
    reg._DIAG_LEX_FINAL_CACHE.clear()
    rebind_everywhere(monkeypatch, reg, "_spec_key", lambda spec: "fixed-key")

    class _Stop(RuntimeError):
        """Raised past the cache check so the body's cost is never paid here."""

    def _fake_run_once(spec, combo):
        calls.append(tuple(sorted((combo or {}).items())))
        raise _Stop

    import kicad_mcp.authoring.sch_gd.verification.emit_cache as ec
    monkeypatch.setattr(ec, "cached_run_once", _fake_run_once)

    combo = {"lane_arbiter": True}
    first = reg._diag_lex_final({}, combo)
    second = reg._diag_lex_final({}, combo)
    assert first is None and second is None, "the stub raises, so both are None"
    assert len(calls) == 1, (
        f"second call re-did the emit; cache missed (calls={calls})")
    # a DIFFERENT combo is a different key and must still be measured
    reg._diag_lex_final({}, {"lane_arbiter": True, "pin_anchor": True})
    assert len(calls) == 2

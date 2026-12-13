"""SR-2863 — the SR-126 guard may not swap a refused pick for a sheet that is worse
in the PRODUCTION scorer.

The guard judges on ``diagnose(ink_overlaps=False)``, which prices a power
glyph on its own net's pin axis as the COSMETIC ``structural_pin_label`` however
deep inside the body it sits. The production scorer (``score_schematic`` at its
defaults, ink ON since SR-1536) applies SR-1552's rule: 3 mm² or more of glyph
inside the body is the HARD ``power_symbol_inside_body``. So on tps61088 the
guard's baseline — ``{}`` as rescued, ``{derake_body_ride,
power_glyph_avoid_pierce}`` — read (0, 0, 2, 10) while the sheet ships GND
3.82 mm² inside C7, production (0, 1, 3, 9). On SR-2794's first head the guard
refused a pick at production (0, 0, 3, 6) (one HARD in its own lens) and fell
back to that sheet.

The stub tests pin the veto's shape; the slow test pins the real lens split on
the fixture.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch_gd import ship_guard


def _t(combo, serial=(0, 0, 0, 0), area=0.0):
    return (dict(combo), None, area, serial)


def key(c):
    return "+".join(sorted(c)) or "{}"


@pytest.fixture
def stub(monkeypatch):
    rescued, lex, prod, fires = {}, {}, {}, set()
    monkeypatch.setattr(ship_guard, "SHIPPED_LEX_CACHE", {})
    monkeypatch.setattr(ship_guard, "PICK_INK_LEX", {})
    monkeypatch.setattr(ship_guard, "PICK_PROD_LEX", {})
    monkeypatch.setattr(ship_guard, "post_rescue",
                        lambda spec, c, metered=False: (rescued.get(key(c), dict(c)), None))
    # The fallback probes through ``probe_rescue`` (the capped ladder);
    # rescue the same way there.
    monkeypatch.setattr(ship_guard, "probe_rescue",
                        lambda spec, c, metered=False: (rescued.get(key(c), dict(c)), None))
    monkeypatch.setattr(ship_guard, "shipped_diag_lex",
                        lambda spec, c, res=None: lex.get(key(c)))
    monkeypatch.setattr(ship_guard, "shipped_ink_lex", lambda spec, c, res=None: None)
    monkeypatch.setattr(ship_guard, "shipped_prod_lex",
                        lambda spec, c, res=None: prod.get(key(c)))
    monkeypatch.setattr(ship_guard, "guard_fires",
                        lambda spec, c, metered=False: key(c) in fires)
    return rescued, lex, prod, fires


def _pick_prod(pick, val):
    ship_guard.PICK_PROD_LEX[ship_guard._key({}, pick[0])] = val


def _fallback(chosen, pool, base):
    return ship_guard.guarded_fallback({}, chosen, pool, base, family=lambda t: (0,))


def test_the_tps61088_shape_keeps_the_pick(stub):
    """Rescued ``{}`` reads clean to the guard and ships a production HARD the
    refused pick does not carry: the pick ships."""
    rescued, lex, prod, _ = stub
    rescued["{}"] = {"derake_body_ride": True, "power_glyph_avoid_pierce": True}
    lex["derake_body_ride+power_glyph_avoid_pierce"] = (0, 0, 2, 10)
    prod["derake_body_ride+power_glyph_avoid_pierce"] = (0, 1, 3, 9)
    ship_guard.rescued_base_lex({})
    pick, base = _t({"align_decaps": True, "connection_aware_orient": True}), _t({})
    _pick_prod(pick, (0, 0, 3, 6))
    assert _fallback(pick, [base, pick], base) is pick


def test_an_alternative_worse_in_production_is_skipped(stub):
    _r, lex, prod, _ = stub
    lex["{}"] = (0, 0, 9, 9)
    lex["a"] = lex["b"] = (0, 0, 1, 1)
    prod["a"], prod["b"] = (0, 2, 0, 0), (0, 0, 5, 5)
    pick, base = _t({"p": True}), _t({})
    _pick_prod(pick, (0, 1, 0, 0))
    a, b = _t({"a": True}), _t({"b": True})
    assert _fallback(pick, [a, b], base) is b


def test_the_default_still_wins_when_it_is_no_worse_in_production(stub):
    """A tie on production ``(lethal, hard)`` is not a regression; soft/cosmetic
    never vetoes."""
    _r, lex, prod, _ = stub
    lex["{}"] = (0, 0, 9, 9)
    prod["{}"] = (0, 1, 30, 30)
    ship_guard.rescued_base_lex({})
    pick, base = _t({"p": True}), _t({})
    _pick_prod(pick, (0, 1, 0, 0))
    assert _fallback(pick, [], base) is base


def test_an_unmeasured_side_leaves_the_guard_verdict_alone(stub):
    _r, lex, prod, _ = stub
    lex["{}"] = (0, 0, 9, 9)
    prod["{}"] = (9, 9, 9, 9)
    ship_guard.rescued_base_lex({})
    pick, base = _t({"p": True}), _t({})
    assert _fallback(pick, [], base) is base


def test_guard_fires_records_the_picks_production_lex(monkeypatch):
    """The veto reads the refused pick's production lex from ``PICK_PROD_LEX``;
    a fired guard must leave it there."""
    monkeypatch.setattr(ship_guard, "SHIPPED_LEX_CACHE", {})
    monkeypatch.setattr(ship_guard, "PICK_INK_LEX", {})
    monkeypatch.setattr(ship_guard, "PICK_PROD_LEX", {})
    monkeypatch.setattr(ship_guard, "_post_rescue",
                        lambda spec, c, metered=False: (dict(c), None, None))
    monkeypatch.setattr(ship_guard, "rescued_base_lex", lambda spec, metered=False: (0, 0, 0, 0))
    monkeypatch.setattr(ship_guard, "shipped_diag_lex", lambda spec, c, res=None: (0, 1, 0, 0))
    monkeypatch.setattr(ship_guard, "shipped_ink_lex", lambda spec, c, res=None: (0, 2, 0, 0))
    monkeypatch.setattr(ship_guard, "shipped_prod_lex", lambda spec, c, res=None: (0, 0, 3, 6))
    assert ship_guard.guard_fires({}, {"p": True})
    assert ship_guard.PICK_PROD_LEX[ship_guard._key({}, {"p": True})] == (0, 0, 3, 6)


@pytest.mark.slow
def test_tps61088_rescued_default_ships_a_production_hard_the_guard_lens_misses():
    """The real split, measured: the guard's lens reads rescued ``{}`` clean on
    HARD while the production lens the veto consults counts the GND glyph
    drawn inside C7. If the guard's lens ever learns the kind, the veto becomes
    redundant here — re-measure SR-2863 then, do not delete the veto blind."""
    from kicad_mcp.authoring.sch_gd.verification import golden as G
    spec = G.load_spec("tps61088")
    combo, res, _ = ship_guard._post_rescue(spec, {})
    guard = ship_guard.shipped_diag_lex(spec, combo, res)
    prod = ship_guard.shipped_prod_lex(spec, combo)
    assert guard is not None and prod is not None
    assert prod[:2] > guard[:2], (combo, guard, prod)


@pytest.mark.slow
def test_tps61088_guard_does_not_fall_back_to_a_production_hard(monkeypatch):
    """SR-2794's first head, re-staged on the recorded pick: give the pick's
    shipped sheet the one HARD the guard's lens filed on that head (the rest of
    every lens is measured for real). The guard fires, and ``{}`` as rescued is
    its only fallback. That sheet ships ``power_symbol_inside_body`` — production
    (0, 1, ...) against the pick's (0, 0, ...) — so the pick must ship. On main
    the fallback was taken."""
    from kicad_mcp.authoring.sch_gd.verification import golden as G
    spec = G.load_spec("tps61088")
    pick = {"align_decaps": True, "decap_anchor": True, "derake_body_ride": True}
    real = ship_guard.shipped_diag_lex

    def staged(spec_, combo, res=None):
        v = real(spec_, combo, res)
        if v is not None and dict(combo) == pick:
            return (v[0], v[1] + 1, *v[2:])
        return v

    monkeypatch.setattr(ship_guard, "shipped_diag_lex", staged)
    assert ship_guard.guard_fires(spec, pick)
    base = ({}, None, 0.0, (0, 0, 0, 0))
    chosen = (dict(pick), None, 0.0, (0, 0, 0, 0))
    out = ship_guard.guarded_fallback(spec, chosen, [base, chosen], base,
                                      family=lambda t: (0,))
    assert out is chosen, sorted(out[0])

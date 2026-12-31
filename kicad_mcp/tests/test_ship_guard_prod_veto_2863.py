"""SR-2863 — the SR-126 guard may not swap a refused pick for a sheet that is worse
in the PRODUCTION scorer.

The guard judges on ``diagnose(ink_overlaps=False)``, which prices a power
glyph on its own net's pin axis as the COSMETIC ``structural_pin_label`` however
deep inside the body it sits. The production scorer (``score_schematic`` at its
defaults, ink ON since SR-1536) applies SR-1552's rule: 3 mm² or more of glyph
inside the body is the HARD ``power_symbol_inside_body``. So on tps61088, when this
was measured, the guard's baseline — ``{}`` as rescued, ``{derake_body_ride,
power_glyph_avoid_pierce}`` — read (0, 0, 2, 10) while the sheet shipped GND
3.82 mm² inside C7, production (0, 1, 3, 9). On SR-2794's first head the guard
refused a pick at production (0, 0, 3, 6) (one HARD in its own lens) and fell
back to that sheet.

The stub tests pin the veto's shape; the slow tests pin the real lens split on a
recorded fixture. That was tps61088 until #1145; it is lm2662 now (see
``_SPLIT_FIXTURE``), whose split is another kind, ``label_on_connector_strip``. The
``power_symbol_inside_body`` form above is held by the stub tests alone.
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


#: The fixture of the two real-lens tests. They stood on tps61088 until #1145: its split was
#: a PWR_FLAG drawn inside C7, which #915 moved out, so its rescued default now reads no HARD
#: in either lens. Of the 97 recorded fixtures a script builds with the stock libraries alone
#: (three need vendor symbols, tps56a37 and tps61235 their test fixtures), four still
#: show a rescued default that is worse in production than the guard reads it: lm2662,
#: signal_chain_3block, tps546c23 and tps546c25. lm2662 is the smallest (4 parts, a second).
_SPLIT_FIXTURE = "lm2662"


def _recorded_pick(fixture):
    import json

    from kicad_mcp.authoring.sch_gd.verification import golden as G
    return G.load_spec(fixture), json.loads(
        (G.GOLDEN_DIR / f"{fixture}.combo.json").read_text())["combo"]


@pytest.mark.slow
def test_a_rescued_default_ships_a_production_hard_the_guard_lens_misses():
    """The real split, measured: the guard's lens reads rescued ``{}`` clean on HARD while
    the production lens the veto consults counts two (``label_on_connector_strip``, on
    lm2662). If the guard's lens ever learns the kind, the veto becomes redundant here:
    re-measure SR-2863 then, do not delete the veto blind."""
    import tempfile
    from pathlib import Path

    from kicad_mcp.authoring.sch.boundary_score import score_schematic
    from kicad_mcp.authoring.sch_gd.verification import golden as G

    spec, _pick = _recorded_pick(_SPLIT_FIXTURE)
    combo, res, _ = ship_guard._post_rescue(spec, {})
    guard = ship_guard.shipped_diag_lex(spec, combo, res)
    prod = ship_guard.shipped_prod_lex(spec, combo)
    assert guard is not None and prod is not None
    assert guard[:2] == (0, 0), (combo, guard)                 # clean to the guard
    assert prod[:2] > guard[:2], (combo, guard, prod)
    # The kind, so that a split of another kind does not pass for this one unseen.
    with tempfile.TemporaryDirectory() as td:
        sheet = Path(td) / "s.kicad_sch"
        sheet.write_text(G.emit_shipped(spec, combo))
        hard = score_schematic(sheet, spec=spec).hard
    assert sorted(v.kind.value for v in hard) == ["label_on_connector_strip"] * 2


def _staged_fallback(monkeypatch, *, production_veto):
    """Give the recorded pick's shipped sheet one HARD in the guard's lens, so the guard
    fires and ``{}`` as rescued is its only fallback. The ink veto is switched off: on
    lm2662 it refuses that fallback too, and would hide a production veto that did not
    work."""
    spec, pick = _recorded_pick(_SPLIT_FIXTURE)
    real = ship_guard.shipped_diag_lex

    def staged(spec_, combo, res=None):
        v = real(spec_, combo, res)
        return (v[0], v[1] + 1, *v[2:]) if v is not None and combo else v

    monkeypatch.setattr(ship_guard, "shipped_diag_lex", staged)
    monkeypatch.setattr(ship_guard, "shipped_ink_lex", lambda spec_, c, res=None: None)
    if not production_veto:
        monkeypatch.setattr(ship_guard, "shipped_prod_lex", lambda spec_, c, res=None: None)
    assert ship_guard.guard_fires(spec, pick)
    base = ({}, None, 0.0, (0, 0, 0, 0))
    chosen = (dict(pick), None, 0.0, (0, 0, 0, 0))
    out = ship_guard.guarded_fallback(spec, chosen, [base, chosen], base,
                                      family=lambda t: (0,))
    return out, chosen, base


@pytest.mark.slow
def test_the_guard_does_not_fall_back_to_a_production_hard(monkeypatch):
    """SR-2794's first head, re-staged on a recorded pick. The fallback ships two production
    HARDs against the pick's none, so the pick must ship. Before SR-2863 the fallback was
    taken, as the control below takes it with the production lens unread."""
    out, chosen, _base = _staged_fallback(monkeypatch, production_veto=True)
    assert out is chosen, sorted(out[0])


@pytest.mark.slow
def test_without_the_production_veto_the_same_staging_falls_back(monkeypatch):
    """The control: with the production lens unread the guard takes the fallback. So the
    test above is held by that veto and by nothing else."""
    out, _chosen, base = _staged_fallback(monkeypatch, production_veto=False)
    assert out is base, sorted(out[0])


@pytest.mark.slow
def test_tps61088_rescued_default_has_no_hard_in_either_lens():
    """What became of the fixture these tests stood on: since #915 its rescued default reads
    (0, 0, ...) to the guard and in production. If a HARD comes back in one lens only, this
    says so before anybody wonders why the guard's verdicts on it changed."""
    from kicad_mcp.authoring.sch_gd.verification import golden as G
    spec = G.load_spec("tps61088")
    combo, res, _ = ship_guard._post_rescue(spec, {})
    guard = ship_guard.shipped_diag_lex(spec, combo, res)
    prod = ship_guard.shipped_prod_lex(spec, combo)
    assert guard is not None and prod is not None
    assert (guard[:2], prod[:2]) == ((0, 0), (0, 0)), (combo, guard, prod)

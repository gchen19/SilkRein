"""SR-1596 — the lever selector must not SHIP a LETHAL it manufactured.

The seam. SR-1547 added ``power_glyph_on_label`` (a power glyph drawn over a net
label's text — it reads as that label belonging to the rail). The selector is
blind to it TWICE OVER, and the two blindnesses are independent:

* FRAME — ``_family``, the absolute floor's trigger, reads the CANDIDATE frame,
  and ``selection._build_candidate`` deliberately runs with
  ``glyph_pierce_refine`` / ``terminal_fuse_gate`` / ``dangling_label_gate`` /
  ``pin_tip_declash_gate`` OFF. Those actors MOVE power glyphs, so a glyph that
  lands on a label only exists downstream of the frame the trigger measures.
* RULER — ``scoring._serialized_lex`` pins ``detect_ink_overlaps=False`` and
  ``detect_overlay_short=False`` so selection stays byte-identical with the
  in-memory refine passes (SR-1548 is the lane that would flip it), and
  ``_final_frame_shorts`` pins the ink ruler off for the same reason.
  ``power_glyph_on_label`` needs BOTH flags — ink to be priced at all,
  overlay-short to be LETHAL rather than HARD.

Measured (issue SR-1596, one tree, combo the only variable): ``tps61088``'s pick
``{connection_aware_orient, pin_anchor, port_labels}`` ships ``(1, 0, 3, 21)``
— a GND glyph over 67 % of the ``COMP`` label — while
``{decap_anchor, derake_body_ride, port_labels}`` ships ``(0, 0, 2, 15)``.
``any(fam)`` was False, so not even the floor rescue looked.

The fix is the lethal twin of SR-997's whole-pick short floor: judge the pick on
the frame the user receives, with the ORACLE's ruler (bare ``score_schematic``
defaults = ``invariants.shipped_lex``, plus the ``wire_on_body`` edge-ride the
scorer never emits), and fall back to the default build when the default's emit
is STRICTLY CLEANER on the LETHAL tier — the issue's exit criterion is "ships a
lethal when a CLEAN candidate exists", and a bare "did the pick raise anything"
test also fires on a trade (see ``_lethal_kinds_cleaner``).

The SAME question has to be asked twice, because ``rescue_levers`` runs after
the selector and carries the identical blindness (``_final_frame_legibility``
scores through ``diagnose(..., ink_overlaps=False)``). Measured corpus-wide:
``ltm4644`` and ``timer_555_pwm`` reach a LETHAL-free registry pick and the
rescue's rung then composes a sheet that ships one.

Most of this file is hermetic (lenses monkeypatched, no emits). The real
fixtures are ``slow``.
"""
from __future__ import annotations

import copy
import inspect
import json
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.sch_gd import registry as reg
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from tests import _withheld_data
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)
from tests._tps61235_assets import tps61235_symbol  # noqa: F401  (autouse)
from tests.util.rebind import rebind_everywhere

# --- the predicate ----------------------------------------------------------

def _patch_lethals(monkeypatch, values):
    rebind_everywhere(monkeypatch, reg, "_final_frame_lethal_kinds",
        lambda spec, combo: values[frozenset(combo or {})])


def test_a_clean_default_beats_a_pick_that_ships_a_glyph_on_label(monkeypatch):
    """THE case the issue names: default ships no lethal, the pick ships one."""
    _patch_lethals(monkeypatch, {frozenset({"orient", "pin_anchor"}):
                                 {"power_glyph_on_label": 1},
                                 frozenset(): {}})
    assert reg._default_is_lethal_cleaner(
        {}, {"orient": True, "pin_anchor": True})


def test_a_TRADE_is_not_a_clean_candidate(monkeypatch):
    """``regulator_with_fb_and_indicator``, and the reason this predicate is
    strictly-cleaner rather than SR-997's bare "did the pick RAISE anything".

    The pick ships a ``power_glyph_on_label`` the default does not — a raise
    test fires — but the default's own emit rides a body edge, so swapping is a
    TRADE, not a repair. The train caught exactly that as a wire-body ratchet
    regression; the floor must not make it."""
    _patch_lethals(monkeypatch, {frozenset({"x"}): {"power_glyph_on_label": 1},
                                 frozenset(): {"wire_on_body": 1}})
    assert not reg._default_is_lethal_cleaner({}, {"x": True})


def test_a_lethal_the_default_already_carries_keeps_the_pick(monkeypatch):
    """The floor is about a CLEANER candidate existing. A defect the default
    build carries too is emitter work, not selection work — firing here would
    just swap one lethal sheet for another and churn the goldens."""
    _patch_lethals(monkeypatch, {frozenset({"x"}): {"power_glyph_on_label": 1},
                                 frozenset(): {"power_glyph_on_label": 1}})
    assert not reg._default_is_lethal_cleaner({}, {"x": True})


def test_a_partial_repair_still_counts(monkeypatch):
    """Per-kind ``<=`` with one strict ``<``: clearing one of two glyph-on-label
    lethals while adding nothing is a repair, and the floor takes it."""
    _patch_lethals(monkeypatch, {frozenset({"x"}): {"power_glyph_on_label": 2},
                                 frozenset(): {"power_glyph_on_label": 1}})
    assert reg._default_is_lethal_cleaner({}, {"x": True})


def test_a_pick_that_clears_lethals_keeps_the_pick(monkeypatch):
    _patch_lethals(monkeypatch, {frozenset({"x"}): {},
                                 frozenset(): {"power_glyph_on_label": 2}})
    assert not reg._default_is_lethal_cleaner({}, {"x": True})


def test_an_unmeasurable_side_skips_the_floor(monkeypatch):
    """Blind-oracle posture (SR-770's ``is not False``): a harness error must not
    flip picks corpus-wide."""
    _patch_lethals(monkeypatch, {frozenset({"x"}): None, frozenset(): {}})
    assert not reg._default_is_lethal_cleaner({}, {"x": True})
    _patch_lethals(monkeypatch, {frozenset({"x"}): {"power_glyph_on_label": 9},
                                 frozenset(): None})
    assert not reg._default_is_lethal_cleaner({}, {"x": True})


# --- the ORACLE's ruler -----------------------------------------------------

def test_the_lens_scores_with_the_oracle_ruler_not_the_selector_ruler(monkeypatch):
    """The root cause, asserted directly.

    ``_final_frame_shorts`` — the selector's other ship-frame lens — pins
    ``detect_ink_overlaps=False`` + ``detect_text_eclipse=False`` so it stays
    byte-identical with the in-memory refine frames. A lens that pins the ink
    ruler OFF cannot see ``power_glyph_on_label`` AT ALL, so the floor's lens
    must NOT copy that pinning: it asks the question the corpus lethal/HARD
    floor asks, with ``invariants.shipped_lex``'s bare defaults.

    Without this the fix regresses silently into a floor that always measures
    zero — a gate that passes without asserting its thing."""
    from kicad_mcp.authoring.sch import boundary_score as bs

    # The LAST call, not a merge of every call: building the emit runs the
    # in-pipeline scorers too, and those legitimately pin the emit frame's
    # flags. Merging would let one of their kwargs stand in for the lens's.
    calls: list[dict] = []
    real = bs.score_schematic

    def spy(path, **kw):
        calls.append(dict(kw))
        return real(path, **kw)

    monkeypatch.setattr(bs, "score_schematic", spy)
    rebind_everywhere(monkeypatch, reg, "_FINAL_LETHAL_CACHE", {})
    spec = gh.load_spec("current_source")
    assert reg._final_frame_lethal_kinds(spec, {}) is not None
    assert calls, "the lens never reached score_schematic"
    captured = calls[-1]

    # EFFECTIVE value, not "was it passed": an absent kwarg means the scorer's
    # own default applies, and asserting only "not pinned False" would go quietly
    # vacuous the day a default flips.
    params = inspect.signature(real).parameters
    for flag in ("detect_ink_overlaps", "detect_overlay_short",
                 "detect_text_eclipse"):
        effective = captured.get(flag, params[flag].default)
        assert effective is True, (
            f"the SR-1596 floor's lens scored with {flag}={effective!r} — it is on "
            f"the SELECTOR's ruler, which is exactly the blindness the floor "
            f"exists to close; power_glyph_on_label needs ink + overlay_short")


def test_the_selector_ink_switch_cannot_reach_the_floors_oracle():
    """SR-1660 (SR-1548 step 2) gave the SELECTION frame one named switch,
    ``scoring.SELECTOR_INK_RULER``, and routed all seven pinned scorer calls
    through ``selection_lens_kwargs()``. The floor's oracle must stay OFF that
    switch in both directions:

    * OFF (today's default, and SR-1660 measured the flip net-negative — it drops
      ``port_labels`` on 5 of 7 movers) the helper returns all three detectors
      False, so a lens routed through it would be blind to
      ``power_glyph_on_label`` and this whole floor would measure zero;
    * ON, the oracle must not silently change what it prices either — it is the
      corpus floor's question, not a selection ruler.

    Asserted structurally, because the failure mode is a REFACTOR: a future
    sweep that "unifies the pinned scorer calls" would take this one with it,
    and the floor would go quietly vacuous rather than red.
    (``tests/test_selector_ink_ruler_1548.py`` guards the opposite direction —
    that the seven pinned sites do NOT hardcode the flags.)"""
    import ast
    from pathlib import Path

    from kicad_mcp.authoring.sch_gd import scoring

    assert scoring.selection_lens_kwargs() == {"detect_ink_overlaps": False,
                                               "detect_text_eclipse": False,
                                               "detect_overlay_short": False}, (
        "the selection lens no longer pins the ink ruler off — re-read SR-1596's "
        "RULER half before deciding what this floor still buys")

    # the OWNING module's source (SR-1820 split registry.py; the façade holds no code)
    import inspect
    src = Path(inspect.getsourcefile(reg._final_frame_lethal_kinds)).read_text()
    fn = next(n for n in ast.walk(ast.parse(src))
              if isinstance(n, ast.FunctionDef)
              and n.name == "_final_frame_lethal_kinds")
    routed = [n.lineno for n in ast.walk(fn) if isinstance(n, ast.Call)
              and (getattr(n.func, "id", None)
                   or getattr(n.func, "attr", None)) == "selection_lens_kwargs"]
    assert not routed, (
        f"_final_frame_lethal_kinds routes through selection_lens_kwargs() at "
        f"{routed} — with SELECTOR_INK_RULER False that prices NOTHING this floor "
        f"exists to catch, and the floor would pass while measuring zero")


def test_the_lens_scores_the_ship_frame(monkeypatch):
    """Frame, not just ruler (SR-628): the lens must serialize with the exact
    final-emit args ``build_sch`` ships. Scoring the selector's intermediate
    frame would judge a sheet no user receives."""
    from kicad_mcp.authoring.sch_gd import serialize as ser_mod
    from kicad_mcp.authoring.sch_gd.verification.golden import SERIALIZE_KW

    calls: list[dict] = []
    real = ser_mod.serialize_to_file

    def spy(geometry, parts, catalog, out_path, **kw):
        calls.append(dict(kw))
        return real(geometry, parts, catalog, out_path, **kw)

    rebind_everywhere(monkeypatch, ser_mod, "serialize_to_file", spy)
    rebind_everywhere(monkeypatch, reg, "_FINAL_LETHAL_CACHE", {})
    spec = gh.load_spec("current_source")
    assert reg._final_frame_lethal_kinds(spec, {}) is not None
    assert calls, "the lens never serialized"
    captured = calls[-1]
    for k, v in SERIALIZE_KW.items():
        assert captured.get(k) == v, (
            f"the SR-1596 lens serialized with {k}={captured.get(k)!r}, ship frame "
            f"requires {v!r}")


# --- the floor is WIRED INTO the selector -----------------------------------
#
# The predicate existing is not the fix; the fix is the selector consulting it.
# ``current_source`` picks a NON-{} combo in ~2 s, so this drives the real
# ``select_lever_combo_registry`` with only the lens faked.

_WIRING_FX = "current_source"


def _select_with_lens(monkeypatch, lens):
    rebind_everywhere(monkeypatch, reg, "_REGISTRY_COMBO_CACHE", {})
    rebind_everywhere(monkeypatch, reg, "_final_frame_lethal_kinds", lens)
    return reg.select_lever_combo_registry(gh.load_spec(_WIRING_FX))


def test_the_selector_falls_back_when_a_cleaner_default_exists(monkeypatch):
    """A pick whose FINAL emit carries a lethal the default's does not must not
    survive the selector. Fails on the pre-SR-1596 selector, which had no lens
    that could see the class at all."""
    control = _select_with_lens(monkeypatch, lambda spec, combo: {})
    assert control, (
        f"{_WIRING_FX} no longer picks a non-{{}} combo — this test's control is "
        f"vacuous; move it to a fixture that does")

    picked = _select_with_lens(
        monkeypatch,
        lambda spec, combo: ({} if not combo else {"power_glyph_on_label": 1}))
    assert picked == {}, (
        f"the selector shipped {picked} whose final emit carries a "
        f"power_glyph_on_label the default build does not — the SR-1596 floor is "
        f"not wired into select_lever_combo_registry")


def test_the_selector_keeps_a_pick_the_default_cannot_beat(monkeypatch):
    """The other half of the contract: the floor is selection-PRESERVING where
    the pick manufactures nothing. Without this the wiring test above could be
    satisfied by a selector that always returns {}."""
    picked = _select_with_lens(
        monkeypatch, lambda spec, combo: {"power_glyph_on_label": 1})
    assert picked, (
        "the floor fired on a lethal the DEFAULT build carries too — it must "
        "only fire when a strictly cleaner candidate exists")


def test_the_selector_does_not_swap_one_lethal_for_another(monkeypatch):
    """The regulator_with_fb_and_indicator shape at the selector seam: the
    default is not clean either, so there is nothing to fall back TO."""
    picked = _select_with_lens(
        monkeypatch,
        lambda spec, combo: ({"wire_on_body": 1} if not combo
                             else {"power_glyph_on_label": 1}))
    assert picked, (
        "the floor traded a power_glyph_on_label for a body-edge ride — the "
        "default build is not a clean candidate")


# --- the SAME floor on the rescue side --------------------------------------
#
# `rescue_levers` runs AFTER `select_lever_combo_registry` (both
# `glue._auto_select_levers` and `golden.select_combo` call them in that order),
# so a floor that lives only in the selector is not the last word on what ships.
# And the rescue carries the identical blindness: `_final_frame_legibility`
# scores through `diagnose(..., ink_overlaps=False)`.
#
# Measured for SR-1596: `ltm4644` and `timer_555_pwm` reach a LETHAL-free registry
# pick, and the rescue's `interior_pin_labels` / `label_outward_justify` rung
# then composes a sheet that ships a `power_glyph_on_label` the pick did not —
# ltm4644 goes from a clean `{}` to `(2, 2, 83, 12)`.

#: rescue kind -> the ladder rung it triggers (a subset of
#: ``_LEGIBILITY_RESCUE_LADDER``, asserted against it below).
_RUNGS = {"label_inside_body": "interior_pin_labels",
          "wire_on_body": "derake_body_ride"}


def _rescue(monkeypatch, *, rungs, incumbent, lens, pinned=None):
    """Drive the real rescue ladder with `_try_rescue_rung` stubbed: every rung
    in ``rungs`` engages and composes its own flag, and only the SR-1596 clause
    decides which of them survive."""
    rebind_everywhere(monkeypatch, reg, "_RESCUE_COMBO_CACHE", {})
    rebind_everywhere(monkeypatch, reg, "_final_frame_lethal_kinds", lens)
    rebind_everywhere(monkeypatch, reg, "_final_frame_legibility",
        lambda res, circuit: {k: 1 for k, v in _RUNGS.items() if v in rungs})
    rebind_everywhere(monkeypatch, reg, "_shipped_tuple",
        lambda combo, res, circuit: (combo, res, 0.0,
                                                     (0, 0, 0, 0), 0, 0, 0))

    def _rung(spec, chosen, cur, flag, circuit, _ctx):
        if flag not in rungs:
            return None
        # tier tuple stays non-zero so the ladder keeps walking (a (0,0,0)
        # breaks out after the first accepted rung).
        return ((dict(chosen[0], **{flag: True}), chosen[1], 0.0,
                 (0, 0, 0, 0), 0, 0, 0), {}, (0, 0, 1))

    rebind_everywhere(monkeypatch, reg, "_try_rescue_rung", _rung)
    spec = gh.load_spec(_WIRING_FX)
    combo, _res = reg.rescue_levers(spec, dict(incumbent), SimpleNamespace(parts={}),
                                    pinned_refs=pinned)
    return combo


def test_the_stubbed_rungs_are_real_ladder_rungs():
    """Keeps the harness honest: if the ladder renames or drops one of these,
    the rescue tests below would stub a rung that can never fire and go vacuous
    (a kind absent from the counts is never attempted)."""
    ladder = {flag for kinds, flag in reg._LEGIBILITY_RESCUE_LADDER}
    kinds = {k for kinds, _ in reg._LEGIBILITY_RESCUE_LADDER for k in kinds}
    for kind, flag in _RUNGS.items():
        assert flag in ladder and kind in kinds, (kind, flag)


def test_the_rescue_cannot_compose_a_new_lethal(monkeypatch):
    """THE ltm4644 shape: a clean incumbent, a rung that ships a lethal."""
    got = _rescue(
        monkeypatch, incumbent={}, rungs={"interior_pin_labels"},
        lens=lambda spec, combo: ({"power_glyph_on_label": 2} if combo else {}))
    assert got == {}, (
        f"the rescue shipped {got}, whose final emit carries a "
        f"power_glyph_on_label the incumbent pick does not")


def test_the_rescue_keeps_a_rung_that_manufactures_nothing(monkeypatch):
    """Control — without this the test above is satisfied by a rescue that never
    engages at all."""
    got = _rescue(
        monkeypatch, incumbent={}, rungs={"interior_pin_labels"},
        lens=lambda spec, combo: {})
    assert got == {"interior_pin_labels": True}, got


def test_the_floor_declines_ONE_rung_not_the_whole_ladder(monkeypatch):
    """Kind-honest, the ladder's own contract: a rung that manufactures a lethal
    is declined and the ladder keeps walking, so a LATER rung that manufactures
    nothing still lands. A wholesale revert of the final result would throw away
    a legibility win that was never implicated."""
    got = _rescue(
        monkeypatch, incumbent={},
        rungs={"interior_pin_labels", "derake_body_ride"},
        lens=lambda spec, combo: ({"power_glyph_on_label": 2}
                                  if combo.get("interior_pin_labels") else {}))
    assert got == {"derake_body_ride": True}, got


@pytest.mark.parametrize("pinned", [
    ("C1",),                                  # a bare ref collection
    {"C1": ((100.0, 50.0), 0.0)},             # the SR-720 {ref: ((x, y), rot)} form
], ids=["refs", "poses"])
def test_the_rescue_floor_runs_and_declines_a_lethal_rung_on_a_pinned_build(
        monkeypatch, pinned):
    """SR-1927: a pinned build gets the floor too. It used to be skipped on the
    premise that the pin-free lens would score a different sheet, but
    ``pinned_refs`` is observational — the pinned and unpinned ship frames are
    byte-identical (``test_pinned_refs_does_not_change_the_emitted_sheet``) —
    so the skip only let a pinned rescue ship a rung that manufactures a
    LETHAL. The lens must be CONSULTED (not merely return a declining answer by
    accident) and the rung declined."""
    seen: list[dict] = []

    def lens(spec, combo, **kw):
        seen.append(dict(combo))
        return {"power_glyph_on_label": 2} if combo else {}

    got = _rescue(monkeypatch, incumbent={}, rungs={"interior_pin_labels"},
                  lens=lens, pinned=pinned)
    assert seen, "the SR-1596 floor never measured the pinned rung"
    assert {"interior_pin_labels": True} in seen, seen
    assert got == {}, (
        f"the pinned rescue shipped {got}, whose final emit carries a "
        f"power_glyph_on_label the incumbent pick does not")


def test_the_pinned_floor_still_keeps_a_rung_that_manufactures_nothing(
        monkeypatch):
    """Control for the test above: the pinned floor declines on the LENS's
    verdict, not wholesale."""
    got = _rescue(monkeypatch, incumbent={}, rungs={"interior_pin_labels"},
                  lens=lambda spec, combo, **kw: {},
                  pinned={"C1": ((100.0, 50.0), 0.0)})
    assert got == {"interior_pin_labels": True}, got


#: SR-1927's measured fixtures: an IC pinned at its seed (the SR-1926 pin), an IC
#: with no spec pose, and a connector-as-IC placeholder (the SR-720 fixture).
_PIN_BLIND = ["timer_555_pwm", "lm2662", "crystal_load_caps"]


@pytest.mark.parametrize("fx", _PIN_BLIND)
def test_pinned_refs_does_not_change_the_emitted_sheet(fx):
    """The premise the pinned floor stands on: ``pinned_refs`` does not steer
    the build, so the pin-free lens (``cached_run_once``) scores exactly the
    sheet a pinned caller ships. Byte-compared on the ship frame under the
    recorded combo, pinning EVERY part off its seed and rotated — the case a
    steering pin would move most. If this goes red, ``pinned_refs`` has started
    to steer placement and the SR-1596 lens must carry the pin set before the
    floor can judge a pinned build again."""
    from kicad_mcp.authoring.sch_gd.glue import _run_once

    spec = gh.load_spec(fx)
    combo = json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    pins = {}
    for i, p in enumerate(spec["parts"]):
        x, y = (p.get("at_mm") or (100.0 + 10 * i, 50.0))[:2]
        pins[p["ref"]] = ((x + 12.7, y + 5.08), 90.0)

    bare = _run_once(copy.deepcopy(spec), **combo)
    pinned = _run_once(copy.deepcopy(spec), **combo, pinned_refs=pins)
    # non-vacuity: the pin set really reached the build
    assert pinned.pinned_report.get("pinned") == sorted(pins), \
        pinned.pinned_report
    assert bare.pinned_report == {}
    assert gh.serialize_shipped(pinned) == gh.serialize_shipped(bare), (
        f"{fx}: pinned_refs changed the emitted sheet — the SR-1596 rescue floor's "
        f"pin-free lens no longer scores what a pinned build ships (SR-1927)")


# --- the fixtures the issue names -------------------------------------------

#: Fixtures whose RECORDED combo the floor moved (SR-1596's census), plus the
#: two the issue names. The contract asserted for ALL of them is the issue's
#: exit criterion, not "ships zero lethals": *no strictly cleaner candidate is
#: being left on the table*. ``lt8640`` and ``regulator_with_fb_and_indicator``
#: still ship a ``power_glyph_on_label`` BY DESIGN — their default build trades
#: it for a ``wire_on_body`` edge-ride, so nothing cleaner exists to fall back
#: to, and both keep their named ``KNOWN_LETHAL_CARRIERS`` entries.
_END_TO_END = ["tps61088", "lt8640", "bq25622_charger", "tps61235",
               "timer_555_pwm", "regulator_with_fb_and_indicator"]


@pytest.mark.slow
@pytest.mark.parametrize("fx", _END_TO_END)
def test_no_recorded_combo_leaves_a_cleaner_candidate_on_the_table(fx):
    """End to end, on the frame the user receives.

    ``tps61088`` is the fixture the issue proves the blindness on (its pick is
    already clean on ``main``; the floor is what keeps it clean when a lane
    moves the pick). ``bq25622_charger`` / ``tps61235`` / ``timer_555_pwm`` are
    movers — the floor declined a pick or a rescue rung that manufactured a
    ``power_glyph_on_label``. ``lt8640`` and
    ``regulator_with_fb_and_indicator`` are the counter-cases: they still carry
    one, and must, because the default build is not cleaner.

    ``slow``: two full ``_run_once`` builds per fixture, and tps61088 is one of
    the corpus's most expensive."""
    from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec

    spec = load_spec(fx)
    # tps61235 cites a vendor symbol the public repository leaves out (SR-3571):
    # its emit fails and scores None, which would read as a harness error.
    _withheld_data.require_spec(spec)
    recorded = json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    got = reg._final_frame_lethal_kinds(spec, recorded)
    base = reg._final_frame_lethal_kinds(spec, {})
    assert got is not None and base is not None, f"{fx}: emit failed to score"
    assert not reg._lethal_kinds_cleaner(spec, {}, recorded), (
        f"{fx}: the recorded combo {recorded} ships LETHAL {got} while the "
        f"default build ships {base}, which is strictly cleaner — SR-1596's floor "
        f"should have declined the pick")

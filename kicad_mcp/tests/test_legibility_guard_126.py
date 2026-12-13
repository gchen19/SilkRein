"""SR-126 / SR-200 — the legibility guard (``legibility_guard``, default ON).

The lens gap (SR-126, kickoff 2026-07-11 §1.5): the production serial lex
(``_serialized_lex``) is BLIND to diagnose-only kinds — ``detect_glyph_pierce``
(the ``wire_through_own_power_body`` producer) is a diagnose/eyeball opt-in,
deliberately OFF in candidate scoring. So the selector can pick a combo whose
sheet the diagnose lens rates worse than doing nothing.

The fix under test (``sch_gd.ship_guard``): the selection's last word takes the
combo the SR-102 rescue would SHIP for the pick, scores its shipped sheet — the
goldens' own serializer, ``golden.serialize_shipped`` — under the full diagnose
lex, and falls back to ``{}`` only when it is strictly worse than ``{}``'s
shipped sheet on the ``(lethal, hard)`` slice (**policy A**, 2026-09-28).
``legibility_guard=False`` is the explicit opt-out.

**Why the frame is pinned here** (option (a), 2026-10-02). The first policy-A
implementation judged ``registry._diag_lex_final`` — serialized with
``paper="A4"`` alone, and on the PRE-rescue pick. That lens charged HARDs the
shipped sheet does not carry, and moved ``dual_ic_star_ground``
(``{align_decaps}`` → ``{}``) and ``i2c_pullup_pair`` (``{decap_anchor,
decap_power_hop, label_outward_justify}`` → ``{}``) to sheets that look worse,
to the eye and on the shipped frame ((0,0,0,0) → (0,0,0,4) and → (0,0,0,2)).
``test_old_lens_moves_stay_unmade`` pins both, and
``test_guard_lens_is_the_shipped_sheet`` catches the drift that caused them.

On today's corpus the guard moves NO pick (census of all 101 routine fixtures,
2026-10-02): it is a safety net. So the tests that need it to fire stub the
lens — ``REPRO_FX`` is no longer a natural carrier, and pretending otherwise is
how the tlv70033 carrier sat stale for seven weeks (SR-1435).
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd import registry as reg
from kicad_mcp.authoring.sch_gd import ship_guard
from kicad_mcp.authoring.sch_gd.registry_rescue import _RESCUE_COMBO_CACHE
from kicad_mcp.authoring.sch_gd.ship_guard import GUARD_TIERS
from kicad_mcp.authoring.sch_gd.verification import emit_cache, golden
from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec


@pytest.fixture(autouse=True)
def _isolate_caches():
    """A cold, known memo state per test, cleared before AND after.

    The guard drives ``cached_run_once``; under xdist ``--dist=loadfile`` the
    smoke tier co-schedules this file with ``_run_once``-based tests, and a
    shared-emit state leaked across files once already (SR-219 smoke). The
    guard's own lens memo and the selector's combo memo are cleared for the
    same reason — a stubbed lens must never be served from a real one's
    cache, nor leave a stubbed answer behind."""
    def _clear():
        emit_cache.clear()
        ship_guard.SHIPPED_LEX_CACHE.clear()
        reg._REGISTRY_COMBO_CACHE.clear()
    _clear()
    yield
    _clear()


# A cheap fixture (~4 s) whose unguarded pick is non-empty — what the stubbed
# tests need. It was the old lens's repro carrier; on the shipped frame its
# pick reads (0,0,0,0) against {}'s (0,0,0,4), so the real guard holds it.
REPRO_FX = "dual_ic_star_ground"

# A genuine-win fixture the guard must HOLD: the pick clears two diagnose
# LETHALs ({} ships (2,0,0,3); the pick (0,0,0,3)). It was lm2662 until SR-3535:
# with crossings counted on the drawn line ({} then ships (0,0,0,6) there, the
# pick (0,0,0,1)) that sheet's {} carries no LETHAL for the pick to clear.
WIN_FX = "signal_bus_crossing"

# The two picks the PRE-rescue, short-kwarg lens wrongly moved to {}.
OLD_LENS_MOVERS = ("dual_ic_star_ground", "i2c_pullup_pair")


def _recorded(fx: str) -> dict:
    """The committed (post-rescue) combo golden for ``fx``."""
    return json.loads(golden._combo_path(fx).read_text())["combo"]


def _stub_lens(monkeypatch, pick_lex, base_lex):
    """Replace the guard's lens: ``{}`` reads ``base_lex``, anything else
    ``pick_lex``. Patched on the module the selector calls through."""
    def _lens(spec, combo, res=None):
        return base_lex if not combo else pick_lex
    monkeypatch.setattr(ship_guard, "shipped_diag_lex", _lens)


# NOT `slow` (SR-1469): the whole file measured 101 s serial at load ~20/24
# cores (2026-10-02), and `slow` kept
# this file out of every PR lane once already (SR-1435: red for seven weeks).
# Re-mark only on a MEASURED cost, and say the number.
def test_guard_default_is_on(monkeypatch):
    """A bare call is the guarded call, and the explicit opt-out never asks the
    lens. Non-vacuous by construction: the stubbed lens reports a HARD
    regression, so guarded and opt-out picks must DISAGREE."""
    spec = load_spec(REPRO_FX)
    _stub_lens(monkeypatch, (0, 1, 0, 0), (0, 0, 0, 0))
    assert reg.select_lever_combo_registry(spec) == {}, (
        "a bare call did not apply the SR-126 guard — it is no longer default ON")

    def _boom(*a, **k):  # pragma: no cover - failure path
        raise AssertionError("the guard ran on the opt-out path")
    monkeypatch.setattr(ship_guard, "guard_fires", _boom)
    off = reg.select_lever_combo_registry(spec, legibility_guard=False)
    assert off, f"{REPRO_FX}: the opt-out path picked nothing at all"


def test_opt_out_does_not_poison_the_memo():
    """The combo memo caches the DEFAULT (guarded) pick. An opt-out call must
    neither be served from it nor write into it, or a later bare caller could
    receive an unguarded pick."""
    spec = load_spec(REPRO_FX)
    reg.select_lever_combo_registry(spec, legibility_guard=False)
    assert not reg._REGISTRY_COMBO_CACHE, "opt-out wrote into the combo memo"
    guarded = reg.select_lever_combo_registry(spec)
    assert reg._REGISTRY_COMBO_CACHE, "the default pick was not memoised"
    assert reg.select_lever_combo_registry(spec) == guarded


# --- policy A, pinned on the comparison itself (no sweep) -------------------

@pytest.mark.parametrize("pick, base", [
    ((0, 3, 0, 0), (0, 2, 0, 4)),     # +1 HARD for -4 cosmetic
    ((0, 31, 7, 43), (0, 27, 9, 44)), # tps59124 shape (09-06 census)
    ((1, 0, 0, 0), (0, 9, 9, 9)),     # a LETHAL regression outranks any HARD win
])
def test_policy_a_hard_or_lethal_regression_falls_back(pick, base):
    assert ship_guard.guard_regresses(pick, base)


@pytest.mark.parametrize("pick, base", [
    ((0, 0, 0, 7), (0, 0, 0, 5)),     # cosmetic-only
    ((0, 0, 3, 7), (0, 0, 2, 5)),     # soft + cosmetic only
    ((0, 4, 2, 9), (0, 4, 1, 5)),     # HARD tie, soft/cosmetic worse
    ((0, 5, 0, 0), (1, 0, 0, 0)),     # clears a LETHAL, pays HARDs: held
    ((0, 2, 0, 3), (0, 2, 0, 3)),     # tie keeps the incumbent
    ((0, 1, 0, 0), (0, 2, 9, 9)),     # a genuine HARD win
])
def test_policy_a_soft_or_cosmetic_regression_does_not(pick, base):
    assert not ship_guard.guard_regresses(pick, base)


@pytest.mark.parametrize("pick, base", [(None, (0, 0, 0, 0)),
                                        ((9, 9, 9, 9), None), (None, None)])
def test_policy_a_unmeasurable_side_never_fires(pick, base):
    assert not ship_guard.guard_regresses(pick, base)


def test_policy_a_is_wired_into_the_selector(monkeypatch):
    """The comparison above is only the rule; this pins that the SELECTOR uses
    it. Feed the guard a soft/cosmetic-only regression and the pick must stand,
    then a HARD one and it must fall back to ``{}``."""
    spec = load_spec(REPRO_FX)
    off = reg.select_lever_combo_registry(spec, legibility_guard=False)
    assert off, f"{REPRO_FX}: the unguarded pick is {{}} — nothing to guard"

    _stub_lens(monkeypatch, (0, 2, 5, 9), (0, 2, 0, 0))
    reg._REGISTRY_COMBO_CACHE.clear()
    assert reg.select_lever_combo_registry(spec) == off, (
        "a soft/cosmetic-only regression moved the pick — policy A violated")

    _stub_lens(monkeypatch, (0, 3, 0, 0), (0, 2, 9, 9))
    reg._REGISTRY_COMBO_CACHE.clear()
    assert reg.select_lever_combo_registry(spec) == {}, (
        "a HARD-tier regression did not fall back to {} — policy A violated")


# --- the frame: the shipped sheet of the post-rescue pick -------------------

def _diagnose_text(text: str, spec) -> tuple:
    from kicad_mcp.authoring.sch_gd.scoring import selection_lens_kwargs
    ink = bool(selection_lens_kwargs()["detect_ink_overlaps"])
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "golden.kicad_sch"
        p.write_text(text)
        return tuple(diagnose(p, parse_spec(spec, strict=False),
                              ink_overlaps=ink)["lex"])


@pytest.mark.parametrize("combo_of", ["recorded", "empty"])
def test_guard_lens_is_the_shipped_sheet(combo_of):
    """Lens/ship drift lock: the guard's lex for a combo equals the diagnose of
    the sheet the GOLDEN harness emits for it (``golden.emit_fixed`` — its own
    build + serialize path, not the guard's). The guard once judged a sheet
    serialized with ``paper="A4"`` alone and charged HARDs no user receives;
    if the two paths ever part again, this goes red."""
    spec = load_spec(REPRO_FX)
    combo = _recorded(REPRO_FX) if combo_of == "recorded" else {}
    if combo_of == "recorded":
        assert combo, f"{REPRO_FX}: recorded combo is {{}} — pick another fixture"
    lens = ship_guard.shipped_diag_lex(spec, combo)
    assert lens is not None
    assert lens == _diagnose_text(golden.emit_fixed(REPRO_FX, combo), spec), (
        f"{REPRO_FX} {combo!r}: the guard's lens has drifted from the shipped "
        f"sheet")


#: SR-2580: the carrier where the ship step (SR-2209's struck-label flip) moves the
#: ink lens — measured on ae893279 / PYTHONHASHSEED=0: the guard read
#: (0,23,8,20), the emitted sheet diagnoses (0,8,7,23).
SHIP_STEP_FX = "tps546c23"


def test_guard_ink_lens_is_the_shipped_sheet():
    """SR-2580 drift lock: the guard's INK lens (``shipped_ink_lex``, which
    SR-2481's ``_worse_on_ink`` compares) equals the ink-on diagnose of the sheet
    ``golden.emit_shipped`` writes for the recorded combo — i.e. the lens takes
    ``selection.ship_build``'s step too, not just the serializer. It used to
    serialize the build as the selection held it and charged the struck labels
    the flip clears."""
    spec = load_spec(SHIP_STEP_FX)
    combo = _recorded(SHIP_STEP_FX)
    assert combo, f"{SHIP_STEP_FX}: recorded combo is {{}} — pick another fixture"
    lens = ship_guard.shipped_ink_lex(spec, combo)
    assert lens is not None
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "shipped.kicad_sch"
        p.write_text(golden.emit_shipped(spec, combo))
        shipped = tuple(diagnose(p, parse_spec(spec, strict=False),
                                 ink_overlaps=True)["lex"])
    # The guard's frame keeps its documented serializer differences
    # (``serialize_shipped``'s defaults: the invented cluster title and friends),
    # so the lethal + HARD slice is what must agree — it is what the guard reads.
    assert lens[:GUARD_TIERS] == shipped[:GUARD_TIERS], (
        f"{SHIP_STEP_FX} {combo!r}: the guard's ink lens {lens} has drifted "
        f"from the shipped sheet's {shipped}")


def test_guard_judges_the_post_rescue_combo(monkeypatch):
    """The guard asks about the combo users RECEIVE: on i2c_pullup_pair the
    rescue composes ``label_outward_justify`` onto the registry's pick (that is
    what clears its one real HARD), so ``post_rescue`` of the pick must equal
    the recorded (post-rescue) golden combo — and it must leave the rescue memo
    exactly as it found it, so ``_auto_select_levers``' own rescue (which runs
    with the caller's context) is not served the guard's answer."""
    fx = "i2c_pullup_pair"
    spec = load_spec(fx)
    # SR-3382: the recorded combo hangs R2 on its pin and then needs no rescue; the
    # ladder's answer is what this test holds, so the pose search is off here.
    from silkroute.schematic.authoring.sch_gd import pin_pose
    monkeypatch.setattr(pin_pose, "ENABLED", False)
    reg._REGISTRY_COMBO_CACHE.clear()
    pick = reg.select_lever_combo_registry(spec, legibility_guard=False)
    recorded = {**pick, "label_outward_justify": True}
    assert pick != recorded and not pick.get("pin_pose"), (
        f"{fx}: the rescue no longer composes onto the pick — re-pick a fixture "
        f"whose rescue fires (pick {pick!r}, recorded {recorded!r})")
    key = reg._spec_key(spec)
    _RESCUE_COMBO_CACHE.pop(key, None)
    shipped, _ = ship_guard.post_rescue(spec, pick)
    # SR-3166: ``open_lanes`` is written after the ladder, not by it.
    assert shipped == {k: v for k, v in recorded.items() if k != "open_lanes"}
    assert key not in _RESCUE_COMBO_CACHE, "the guard planted a rescue memo entry"


@pytest.mark.parametrize("fx", OLD_LENS_MOVERS)
def test_old_lens_moves_stay_unmade(fx):
    """The two moves the old lens made and the eye rejected (2026-10-02): on the
    shipped frame each pick is at least as clean as ``{}`` on (lethal, HARD),
    so the guarded production combo is the recorded, non-empty one."""
    recorded = _recorded(fx)
    assert recorded, f"{fx}: recorded combo is already {{}}"
    assert golden.select_combo(fx) == recorded


def test_guard_holds_genuine_wins():
    """A floor, not a re-optimizer: where the pick genuinely beats ``{}`` on
    the shipped sheet (it clears two LETHALs), guard ON == guard OFF."""
    spec = load_spec(WIN_FX)
    off = reg.select_lever_combo_registry(spec, legibility_guard=False)
    reg._REGISTRY_COMBO_CACHE.clear()
    on = reg.select_lever_combo_registry(spec)
    assert on == off
    assert on, f"{WIN_FX} unexpectedly picked {{}} — win fixture went stale"
    d_ship = ship_guard.shipped_diag_lex(spec, on)
    d_base = ship_guard.shipped_diag_lex(spec, {})
    assert d_ship is not None and d_base is not None
    assert d_ship[:2] < d_base[:2]


def test_shipped_diag_lex_unmeasurable_is_none():
    """An emit that can't be built/scored returns None (the guard skips rather
    than guessing — an unmeasurable side must never flip a pick)."""
    assert ship_guard.shipped_diag_lex({"parts": None, "nets": None}, {}) is None

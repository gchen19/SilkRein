"""SR-896: ``emit_cache.cached_run_once`` must not hand out a poisonable object.

The bug: the memo returned the SHARED ``RunResult`` and told callers to be
read-only, but the single most common thing a consumer does with a build is
SERIALIZE it — and ``serialize`` mutates the geometry it is handed
(``_relocate_crossing_stubs`` and ``_joint_relocate_boxed_ics`` move power
symbols in place; ``pierce_clear`` is ORed onto ``geometry`` and never cleared).
So ``golden.emit_fixed`` early in a pytest process silently changed what every
later consumer in that process measured, and emit-then-score disagreed with
score-then-emit inside one file.

The fix is at the cache seam: every read is a private ``copy.deepcopy``. Two of
these tests assert that seam directly and one asserts the user-visible symptom
(an order-dependent lex), because the seam is the reliable detector and the lex
is not: WHICH fixture's lex splits depends on which mutation species the emitter
happens to produce for it, and that moves under us.

Fixture choice keeps the file in the fast tier: ``rc_lowpass`` is the cheapest
corpus fixture (3 parts, ~170 ms) and already exhibits the memo mutation;
``diff_pair_mirror`` is the cheapest whose lex visibly splits. Whole file ~3 s.
"""

from __future__ import annotations

import copy
import json

import pytest

from kicad_mcp.authoring.sch_gd import registry
from kicad_mcp.authoring.sch_gd.verification import emit_cache, golden
from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once

# Cheapest corpus fixture that exhibits the memo mutation (3 parts, ~170 ms).
FX = "rc_lowpass"
# Cheapest fixture whose LEX visibly splits cold-vs-poisoned (see
# test_lex_is_order_independent for the measurement).
LEX_FX = "diff_pair_mirror"


@pytest.fixture(autouse=True)
def _cold_memo():
    """Clear the process-lifetime memo around each test — these assertions are
    about what the memo holds, so an entry inherited from another file (already
    serialized by it) would make them meaningless in either direction."""
    emit_cache.clear()
    yield
    emit_cache.clear()


def _combo(fixture: str = FX) -> dict:
    p = golden.GOLDEN_DIR / f"{fixture}.combo.json"
    return json.loads(p.read_text())["combo"]


def _geometry_fields(geom) -> dict:
    """Every public field of a ``Geometry``, by value. Deliberately NOT a
    hand-picked subset: the mutation species differs per fixture (rc_lowpass
    trips the sticky ``pierce_clear`` flag, fixtures with relocatable rails trip
    ``power_symbols``), so the assertion has to cover the whole object."""
    return {k: repr(v) for k, v in vars(copy.deepcopy(geom)).items()}


def test_memo_survives_a_serializing_consumer():
    """A serializing consumer must leave the memo byte-identical.

    THE control for SR-896. On the unfixed tree this fails on the very first
    field it checks: ``golden.emit_fixed`` serializes under ``SERIALIZE_KW``
    (``pierce_clear=True``), the flag is ORed onto the shared geometry and never
    cleared, so the memo goes ``pierce_clear: False -> True`` and every later
    consumer runs the pierce actor whether it asked for it or not.
    """
    spec, combo = golden.load_spec(FX), _combo()
    before = _geometry_fields(cached_run_once(spec, combo).geometry)

    golden.emit_fixed(FX, combo)          # the poisoner named in the issue

    after = _geometry_fields(cached_run_once(spec, combo).geometry)
    changed = {k: (before[k], after[k]) for k in before if before[k] != after[k]}
    assert not changed, (
        f"emit_fixed mutated the shared emit memo: {sorted(changed)} — every "
        f"later cached_run_once consumer in this process now scores a different "
        f"frame than a cold one would (SR-896). Detail: {changed}")


def test_two_readers_get_independent_objects():
    """Two reads of the same key are equal in VALUE and independent in IDENTITY.

    The general form of the contract, species-agnostic: whatever a consumer does
    to its handle cannot reach the next consumer. Fails on the unfixed tree at
    the ``is not`` — the memo hands both readers the same object.
    """
    spec, combo = golden.load_spec(FX), _combo()
    a = cached_run_once(spec, combo)
    b = cached_run_once(spec, combo)

    assert a is not b, "cached_run_once handed out the same RunResult twice"
    assert a.geometry is not b.geometry, "the geometry is still shared"
    assert _geometry_fields(a.geometry) == _geometry_fields(b.geometry), (
        "the two copies disagree — the memo is not returning a faithful copy")

    n = len(a.geometry.wires)
    a.geometry.wires.clear()
    a.geometry.pierce_clear = not a.geometry.pierce_clear
    assert len(cached_run_once(spec, combo).geometry.wires) == n, (
        "mutating one reader's copy changed what the memo hands the next one")


def test_lex_is_order_independent():
    """The issue's literal repro: one process, poisoned order vs cold order,
    same lex.

    The fixture is ``diff_pair_mirror``, not ``rc_lowpass``: whether the poison
    reaches the LEX is fixture-dependent, and rc_lowpass's species (the sticky
    ``pierce_clear`` flag) happens not to move its lex. Sweeping the whole routine
    corpus for a cold-vs-poisoned ``_diag_lex_final`` split on 2026-08-12 found
    ``diff_pair_mirror`` reading (0,1,4,3) cold and (0,0,4,5) after one
    ``emit_fixed`` — a HARD silently cleared and two cosmetics conjured, in one
    process, from nothing but call order. That is the issue's symptom exactly (it
    measured (1,1,1,6) -> (1,0,1,6) on ``i2c_bidir_ports`` at ``e89eb16f``, which
    no longer splits at this HEAD — which fixture shows it drifts with the
    emitter, so ``test_memo_survives_a_serializing_consumer`` remains the
    species- and fixture-independent control).
    """
    spec, combo = golden.load_spec(LEX_FX), _combo(LEX_FX)

    emit_cache.clear()
    cold = registry._diag_lex_final(spec, combo)

    emit_cache.clear()
    golden.emit_fixed(LEX_FX, combo)
    poisoned = registry._diag_lex_final(spec, combo)

    assert cold is not None
    assert cold == poisoned, (
        f"_diag_lex_final is order-dependent: cold={cold} but "
        f"{poisoned} after one emit_fixed in the same process (SR-896)")


# --- SR-2291: a build context is part of the key ---------------------------------

def test_a_build_context_is_keyed_and_memoised(monkeypatch):
    """The rescue rung and its SR-1596 lens each built the same rung under the
    caller's naming context, uncached (solar-hier: 39 builds per orient rung,
    twice). With ``ctx`` the memo builds it once, keeps it apart from the
    context-free entry, and still hands out private copies; a ``pinned_refs``
    context bypasses the memo."""
    from kicad_mcp.authoring.sch_gd import glue
    from kicad_mcp.authoring.sch_gd.verification.golden import load_spec

    calls = []
    real = glue._run_once

    def counting(spec, **kw):
        calls.append(tuple(sorted(kw)))
        return real(spec, **kw)

    monkeypatch.setattr(glue, "_run_once", counting)
    spec, combo = load_spec(FX), _combo()
    ctx = {"hex_label_nets": frozenset({"VOUT"})}
    a = cached_run_once(spec, combo, ctx)
    b = cached_run_once(spec, combo, dict(ctx))
    assert len(calls) == 1 and "hex_label_nets" in calls[0]
    assert a is not b and _geometry_fields(a.geometry) == _geometry_fields(b.geometry)
    cached_run_once(spec, combo)                       # context-free: its own entry
    assert len(calls) == 2 and "hex_label_nets" not in calls[1]
    pinned = {"pinned_refs": {"R1": ((0.0, 0.0), 0)}}
    cached_run_once(spec, combo, pinned)
    cached_run_once(spec, combo, pinned)
    assert len(calls) == 4                             # never keyed

"""Process-lifetime memo for the Phase-0 verification inner loop.

The fast gates each re-emit the SAME ``_run_once(spec, combo)`` per fixture, and
``invariants.cross_consumer_lethal`` alone calls ``_run_once`` TWICE per fixture
(once via ``serialized_lex``, once via ``score_schematic_lex``). Across the
combined fast gate (golden + netlist-equiv + (E) cross-consumer + determinism +
negative-controls) the same ``(fixture, combo)`` emit is paid many times over.

``_run_once`` is a pure function of ``(spec, combo)`` post-0a (the sole
output-reaching id()-ordered iteration — ``wire_cleanup._build_runs`` — was
fixed; same input ⇒ same emit), so memoizing it inside ONE pytest process is
safe and turns the gate's O(emits) into O(distinct (fixture, combo)).

Key = ``(json.dumps(spec, sort_keys=True), tuple(sorted(combo.items())))`` — a
CONTENT key over both the spec AND the combo, so two different specs or two
different combos never collide, and two fresh ``load_spec`` reads of the same
fixture (equal-but-distinct dicts) hit the same entry.

Cache contract (SR-896): the memo hands out a PRIVATE ``copy.deepcopy`` of the
stored build on every call, so a caller may mutate what it gets back freely and
the entry the next caller sees is unchanged. Callers need no discipline at all.

The contract used to be the opposite — "the returned ``RunResult`` is SHARED,
read-only consumers only" — and that was unenforceable, because the single most
common thing a consumer does with a build is SERIALIZE it, and ``serialize``
mutates the geometry it is handed. ``_relocate_crossing_stubs`` and
``_joint_relocate_boxed_ics`` move power symbols in place (the latter runs on a
plain ``serialize()`` with every optional flag off), and ``pierce_clear`` is ORed
onto ``geometry`` and never cleared. So 8 of the 9 production consumers were
mutating while believing themselves read-only, and one ``golden.emit_fixed`` early
in a pytest process silently changed what every later scorer in that process
measured. SR-896 is that bug; SR-628's hand-rolled deep copy in
``invariants.shipped_lex`` was the same bug caught once, at one call site.

Copy cost is why this is affordable at the cache seam rather than at each call
site. Measured on this corpus (2026-08-12): ``deepcopy(RunResult)`` is 0.26 ms
for a 3-part fixture and 1.34 ms for a 10-part one, against emits of 171 ms and
8246 ms — 0.15 % and 0.016 % of the work the memo exists to skip. The ratio only
IMPROVES with design size, because the copy is linear in parts/wires while the
emit is superlinear (SR-801 measured N^3.0), so the smallest fixture is the worst
case. Copying the ``catalog`` too costs 0.06-0.08 ms and is what keeps the
object graph internally consistent, so it is not excluded.

⚠ NEVER memoize the cross-PROCESS determinism subprocess — that test's whole
point is independent interpreter processes (allocation-address drift), which a
single-process memo would defeat. This module is in-process only.
"""

from __future__ import annotations

import copy
import json
from typing import Optional

from silkrein.parts.authoring.symbol_text import symbol_snapshot, with_generation

# key -> RunResult (process-lifetime). Unbounded by design: the corpus is 17
# fixtures × a handful of combos, so the working set is tiny and bounded.
#
# ⚠ The stored value is the PRISTINE build and is never handed out directly —
# every read goes through ``copy.deepcopy`` in ``cached_run_once``. Reaching into
# ``_RUN_CACHE`` from outside this module re-opens SR-896.
_RUN_CACHE: dict = {}

# Lightweight instrumentation so the speedup is measurable (hits/misses).
_STATS = {"hits": 0, "misses": 0}


def _key(spec: dict, combo: Optional[dict], ctx: dict | None = None) -> tuple:
    """Stable content key over BOTH the spec and the combo. ``sort_keys`` makes
    the spec key order-insensitive at the top level (and recursively for dicts);
    ``sorted(combo.items())`` does the same for the lever combo. A build context
    (SR-2291) adds a third slot; no context keeps the historical two-slot key."""
    spec_key = with_generation(json.dumps(spec, sort_keys=True, default=str))
    combo_key = tuple(sorted((combo or {}).items()))
    if not ctx:
        return (spec_key, combo_key)
    from silkrein.schematic.authoring.sch_gd.registry_frames import build_ctx_key
    return (spec_key, combo_key, build_ctx_key(ctx))


def cached_run_once(spec: dict, combo: Optional[dict] = None,
                    ctx: dict | None = None):
    """Memoized ``glue._run_once(spec, **combo, **ctx)`` keyed by ``(spec-content,
    sorted-combo[, ctx])``. Built ONCE per distinct key per process.

    Returns a PRIVATE deep copy of that build (SR-896) — mutate it however you like
    (serialize it, ``del`` its wires, set ``geometry.pierce_clear``); the memo and
    every other caller are unaffected. The copy is ~0.1 % of the emit it replaces;
    see the module docstring for the measurement and for why the seam is here
    rather than at each call site.

    SR-2291: ``ctx`` is a build CONTEXT (``hex_label_nets`` / ``wire_net_names``) —
    every multi-sheet build carries one, and the rescue ladder and its SR-1596 lens
    each built the same rung under it, uncached: on solar-hier one orient rung is
    39 builds (~35 min), paid twice. A context holding ``pinned_refs`` (a pose
    dict) is built fresh, as before, rather than keyed."""
    with symbol_snapshot():      # SR-3064: key and build see the same symbols
        return _cached_run_once(spec, combo, ctx)


def _cached_run_once(spec: dict, combo: dict | None, ctx: dict | None):
    from silkrein.schematic.authoring.sch_gd.glue import _run_once
    if ctx and "pinned_refs" in ctx:
        return _run_once(spec, **(combo or {}), **ctx)
    k = _key(spec, combo, ctx)
    if k in _RUN_CACHE:
        _STATS["hits"] += 1
        return copy.deepcopy(_RUN_CACHE[k])
    _STATS["misses"] += 1
    res = _run_once(spec, **(combo or {}), **(ctx or {}))
    _RUN_CACHE[k] = res
    # Copy on the MISS path too: handing the first caller the stored object would
    # let it poison the entry before the second caller ever arrives.
    return copy.deepcopy(res)


def remember(spec: dict, combo: dict | None, ctx: dict | None, res) -> None:
    """Store a build the caller already holds, so :func:`cached_run_once` answers with a
    copy of it. ``res`` must be ``_run_once(spec, **combo, **ctx)``, not yet serialized
    (that mutates it). A context with ``pinned_refs`` is not kept, as there."""
    if ctx and "pinned_refs" in ctx:
        return
    with symbol_snapshot():
        k = _key(spec, combo, ctx)
        if k not in _RUN_CACHE:
            _RUN_CACHE[k] = copy.deepcopy(res)


def held(spec: dict, combo: dict | None, diag=None):
    """:func:`cached_run_once` without the build: a private copy of the build the memo holds,
    or ``None``. ``diag`` gets the records that build wrote, as if it had been built under it
    (``build_memo.baseline`` does the same)."""
    with symbol_snapshot():
        res = copy.deepcopy(_RUN_CACHE.get(_key(spec, combo)))
    if res is not None and diag is not None:
        diag.records.extend(res.diag.records)
        res.diag = diag
    return res


def stats() -> dict:
    """Hit/miss counters (diagnostic — lets the gate report the speedup)."""
    return dict(_STATS)


def clear() -> None:
    """Drop the memo (test-isolation escape hatch; not used by the gates)."""
    _RUN_CACHE.clear()
    _STATS["hits"] = 0
    _STATS["misses"] = 0

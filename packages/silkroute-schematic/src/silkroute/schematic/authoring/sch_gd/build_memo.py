"""SR-1062 — a pristine memo of PLAIN ``_run_once`` builds, read by the orient gate.

``_gate_connection_aware_orient`` opens with a BASELINE build: ``_run_once``
under the caller's exact keywords minus the lever. Inside a selector sweep that
baseline is a build the sweep already paid for — the orient seed's baseline is
the ``{}`` candidate, and a fold candidate ``{pick, connection_aware_orient}``
has the incumbent pick as its baseline — but nothing could serve it:
``_BUILD_CACHE`` keys ``(spec, combo)`` on the combo as SPELLED by the selector,
the gate asks with the full 60-keyword passthru, and the cached candidate has
been serialized in place anyway (SR-896), so it is not the pristine object the
gate's one ``_orient_metrics`` call must see.

So ``_stage_result`` — the single exit of a plain build — STORES a deep copy of
the pristine ``RunResult`` keyed by ``(spec content, every keyword)``, and the
gate LOOKS UP its baseline by the same key before building it. A hit hands back
a fresh deep copy (the memo stays pristine, SR-896's contract), re-points the
copy's ``diag`` at the live collector and replays the records the stored build
appended, so the caller's diagnostics read exactly as a rebuild would have
written them. A miss builds, and that build stores itself for the next gate.

Decision-neutral by construction: ``_run_once`` is a pure function of
``(spec, keywords)`` (emit_cache, SR-1658), the key is the whole keyword set, and
the served object is a copy of what the rebuild would have produced. Measured
2026-11-06 on ``main`` (see the PR): a gate's baseline is one of ``2 + k + d``
builds (k proposed caps, d drops), 9-25 % of its wall.

Only PLAIN builds are stored — no ``_orient_overrides`` (a gate trial), no
``connection_aware_orient`` (the gate itself returns before ``_stage_result``),
no declash seed (a re-entry). A build context holding ``pinned_refs`` is keyed
like any other keyword (poses are plain data), unlike ``emit_cache`` whose keys
predate ``_freeze``.

Bounded: the newest ``BUILD_MEMO_MAX`` entries (a sweep stores ~10-25 plain
builds; a ``RunResult`` pickles to ~20-60 KB). ``KICAD_MCP_SCH_GD_BUILD_MEMO=0``
disables it; ``=verify`` additionally rebuilds on every hit and raises if the
served copy and the rebuild serialize differently (the purity check, for a gate
train run — it costs the build it saves).
"""
from __future__ import annotations

import copy
import json
import os
from collections import OrderedDict
from dataclasses import fields
from typing import Any

from silkroute.parts.authoring.symbol_text import with_generation

from . import work_bound

BUILD_MEMO_MAX = 64

_MODE = os.environ.get("KICAD_MCP_SCH_GD_BUILD_MEMO", "1").strip().lower()
ENABLED = _MODE not in ("0", "off", "false", "no")
VERIFY = _MODE == "verify"

# key -> (pristine RunResult with diag=None, [DecisionRecord, ...] it appended)
_MEMO: OrderedDict[tuple, tuple] = OrderedDict()
_STATS = {"hits": 0, "misses": 0, "stores": 0, "unkeyable": 0}


def _freeze(v: Any):
    """A hashable, order-free image of a keyword value (``None`` when a value
    cannot be frozen — the build is then simply not memoised)."""
    if isinstance(v, dict):
        return ("{}", tuple(sorted((str(k), _freeze(x)) for k, x in v.items())))
    if isinstance(v, (set, frozenset)):
        return ("set", tuple(sorted(map(repr, v))))
    if isinstance(v, (list, tuple)):
        return ("[]", tuple(_freeze(x) for x in v))
    if v is None or isinstance(v, (bool, int, float, str, bytes)):
        return v
    try:
        hash(v)
    except TypeError:
        raise _Unkeyable from None
    return v


class _Unkeyable(Exception):
    pass


def build_key(spec: dict, opts) -> tuple | None:
    """``(spec content, every _RunOptions field)`` — the identity of a plain
    build. ``None`` when a keyword value cannot be frozen."""
    try:
        kw = tuple((f.name, _freeze(getattr(opts, f.name))) for f in fields(opts))
    except _Unkeyable:
        _STATS["unkeyable"] += 1
        return None
    return (with_generation(json.dumps(spec, sort_keys=True, default=str)), kw)


def is_plain(opts) -> bool:
    """A build the gate could ask for as its baseline: no gate trial overrides,
    not the gate's own dispatch, not a declash re-entry."""
    return (opts._orient_overrides is None
            and not opts.connection_aware_orient
            and opts._declash_seed is None)


def store(spec: dict, opts, res, diag, mark: int) -> None:
    """Remember the pristine ``res`` of a plain build (called by
    ``_stage_result`` before anything can mutate it). ``mark`` is the length of
    ``diag.records`` when the build began — what follows it is what this build
    wrote, and what a hit replays."""
    if not ENABLED or not is_plain(opts):
        return
    try:
        key = build_key(spec, opts)
        if key is None:
            return
        # The copy's ``diag`` is detached (a hit re-points it at the live
        # collector); copying the caller's collector would drag every earlier
        # record of a long-lived Diagnostics into the memo.
        pristine = copy.deepcopy(res, {id(diag): None})
        records = copy.deepcopy(list(diag.records[mark:]))
    except Exception:
        # A build that cannot be remembered is simply not remembered; the
        # memo must never turn a good build into a failed one.
        _STATS["unkeyable"] += 1
        return
    _MEMO[key] = (pristine, records)
    _MEMO.move_to_end(key)
    _STATS["stores"] += 1
    while len(_MEMO) > BUILD_MEMO_MAX:
        _MEMO.popitem(last=False)


def baseline(spec: dict, passthru: dict, diag, build):
    """The orient gate's baseline: ``build(spec, **passthru, diag=diag)``, served
    from the memo when that exact build is already in hand."""
    from .glue_options import _RunOptions
    from .label_justify_guard import lever_on
    from .spec_canon import canonicalize_spec_order
    if not ENABLED:
        return build(spec, **passthru, diag=diag)
    # ⚠ Never raise out of here: the selector's candidate loops swallow an
    # exception as "candidate failed to build" and would silently drop every
    # orient candidate (SR-439's failure), which changes the pick.
    try:
        # ``_stage_result`` stored under the CANONICAL spec (``_run_once``
        # canonicalises at entry; the gate's spec already is) — key the same way,
        # so a direct caller with a raw spec finds the same entry. Idempotent.
        spec = canonicalize_spec_order(spec)
        # ``_run_once`` resolves ``label_outward_justify`` (SR-1866 AUTO) before it
        # captures its keywords, so the stored key holds the resolved bool; the
        # gate's passthru already does, a direct caller's ``None`` must too.
        resolved = {**passthru, "label_outward_justify": lever_on(spec, passthru)}
        key = build_key(spec, _RunOptions(**resolved))
    except Exception:
        key = None
    hit = _MEMO.get(key) if key is not None else None
    if hit is None:
        _STATS["misses"] += 1
        return build(spec, **passthru, diag=diag)   # stores itself at _stage_result
    _STATS["hits"] += 1
    _MEMO.move_to_end(key)
    pristine, records = hit
    res = copy.deepcopy(pristine)
    res.diag = diag
    work_bound.charge_served(res)                       # SR-3114: as if it had been built
    if diag is not None:
        diag.records.extend(copy.deepcopy(records))
    if VERIFY:
        _verify(res, build(spec, **passthru, diag=copy.deepcopy(diag)), key)
    return res


def _verify(served, rebuilt, key) -> None:
    """``verify`` mode: the served copy must serialize exactly as a rebuild."""
    import tempfile
    from pathlib import Path

    from .serialize import serialize_to_file
    texts = []
    for r in (copy.deepcopy(served), rebuilt):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "memo.kicad_sch"
            serialize_to_file(r.geometry, r.parts, r.catalog, out, paper="A4")
            texts.append(out.read_text())
    if texts[0] != texts[1]:
        msg = (f"build_memo: a served baseline differs from its rebuild for key "
               f"{key[1]!r} — _run_once is not pure in these keywords")
        raise AssertionError(msg)


def stats() -> dict:
    return dict(_STATS, size=len(_MEMO))


def clear() -> None:
    _MEMO.clear()
    for k in _STATS:
        _STATS[k] = 0

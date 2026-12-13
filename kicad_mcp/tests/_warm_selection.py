"""Build a big fixture's selection candidates in parallel before the search (SR-3573).

The auto-select tests on ``tps546c25`` (the registry lock, the selection golden,
the kicad-cli netlist on the production emit) each run the whole lever search,
2.5 h on one core of the old CI box and ~5.6 h estimated on a hosted runner: past
the hosted job cap, so they ran nowhere hosted. Nearly all of that time is builds
the search makes one after another: candidate builds (``registry_frames.
_BUILD_CACHE``) and full-default emits (``emit_cache._RUN_CACHE``). Both memos are
keyed on ``(spec content, combo)`` and both builds are pure functions of that key
(emit_cache SR-1658, build_memo SR-1062), so a build made in another process and
handed back is the build the search would have made.

So: a recorded list of the combos a cold search builds (``goldens/sch_gd_warm/
<fixture>.json``) is built ``workers`` at a time in forked children, put in the
two memos, and then the selection runs UNCHANGED. It looks its builds up as it
always does; a combo it needs that the record lacks is built in place, as cold. A
stale record therefore costs time, never the answer: an entry nobody asks for is
never read, and a missing one is built by the search itself.

What makes the served builds equal to the ones the search would make:

* the memo key is computed here, in the parent, by the memo's own key function;
* a candidate build's work units (``work_bound``) travel with it into
  ``_BUILD_COST``, so the search's work bound charges a served build what it cost
  to build, exactly as for a build it served itself from the memo;
* children are forked from the parent after the spec is loaded, so they share its
  hash seed and module state; the build crosses back by pickle, which keeps floats
  exact.

``test_warm_selection.py`` checks the claim on cheap fixtures every PR: the warm
search and a cold search ship byte-identical sheets and the same combo. The record
is rewritten by ``python -m tests._warm_selection <fixture> record <out.json>``
(from ``kicad_mcp/``), which runs the cold search and lists what it built.
"""
from __future__ import annotations

import hashlib
import json
import multiprocessing
import os
import time
from contextlib import contextmanager
from pathlib import Path

WARM_DIR = Path(__file__).resolve().parent / "goldens" / "sch_gd_warm"
#: The hosted runner has 4 vCPU; a shard that runs these tests gives each one a job.
DEFAULT_WORKERS = 4


def record_path(fixture: str) -> Path:
    return WARM_DIR / f"{fixture}.json"


def spec_sha(spec: dict) -> str:
    return hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:16]


def workers() -> int:
    return int(os.environ.get("SILKROUTE_WARM_WORKERS", DEFAULT_WORKERS))


# -- recording ---------------------------------------------------------------

def _plain(value):
    """A combo / context value as JSON keeps it (tuples become lists)."""
    return json.loads(json.dumps(value, default=str))


@contextmanager
def recording(fixture: str, spec: dict):
    """List every candidate build and full emit made inside, in order, with the
    seconds each took, and write the record for ``fixture`` on exit."""
    from silkroute.schematic.authoring.sch_gd import registry_frames as rf
    from silkroute.schematic.authoring.sch_gd.verification import emit_cache

    cands: dict[str, dict] = {}
    emits: dict[str, dict] = {}
    orig_cand, orig_emit = rf._build_candidate, emit_cache._cached_run_once

    def cand(sp, circuit, combo):
        t0 = time.monotonic()
        try:
            return orig_cand(sp, circuit, combo)
        finally:
            if sp is spec or sp == spec:
                k = json.dumps(_plain(combo), sort_keys=True)
                cands.setdefault(k, {"combo": _plain(combo),
                                     "s": round(time.monotonic() - t0, 1)})

    def emit(sp, combo, ctx):
        t0 = time.monotonic()
        try:
            return orig_emit(sp, combo, ctx)
        finally:
            if (sp is spec or sp == spec) and not (ctx and "pinned_refs" in ctx):
                k = json.dumps([_plain(combo or {}), _plain(ctx or {})], sort_keys=True)
                emits.setdefault(k, {"combo": _plain(combo or {}),
                                     "ctx": _plain(ctx or {}),
                                     "s": round(time.monotonic() - t0, 1)})

    rf._build_candidate, emit_cache._cached_run_once = cand, emit
    try:
        yield
    finally:
        rf._build_candidate, emit_cache._cached_run_once = orig_cand, orig_emit
    WARM_DIR.mkdir(parents=True, exist_ok=True)
    record_path(fixture).write_text(json.dumps({
        "fixture": fixture, "spec_sha": spec_sha(spec),
        "candidates": list(cands.values()), "emits": list(emits.values()),
    }, indent=1, sort_keys=True) + "\n")


# -- warming -----------------------------------------------------------------

# Set in the parent before the fork; the children read it.
_FORKED: dict = {}


def _from_json(value):
    """A recorded combo value back as the search spells it (JSON has no tuple)."""
    if isinstance(value, list):
        return tuple(_from_json(v) for v in value)
    return value


def _combo(rec: dict) -> dict:
    return {k: _from_json(v) for k, v in rec.items()}


def _build(task):
    kind, combo, ctx = task
    from silkroute.schematic.authoring.sch_gd import work_bound
    if kind == "cand":
        from silkroute.schematic.authoring.sch_gd import registry_frames as rf
        with work_bound.tally() as spent:
            try:
                t = rf._build_candidate(_FORKED["spec"], _FORKED["circuit"], combo)
            except Exception:
                return kind, combo, ctx, None, 0
        return kind, combo, ctx, t, spent[0]
    from silkroute.parts.authoring.symbol_text import symbol_snapshot
    from silkroute.schematic.authoring.sch_gd.glue import _run_once
    try:
        with symbol_snapshot():
            res = _run_once(_FORKED["spec"], **combo, **ctx)
    except Exception:
        return kind, combo, ctx, None, 0
    return kind, combo, ctx, res, 0


def warm(fixture: str, spec: dict, n_workers: int | None = None) -> dict:
    """Fill the two memos with ``fixture``'s recorded builds, ``n_workers`` at a
    time. Returns what it did (for the test's log). A missing record warms nothing."""
    path = record_path(fixture)
    out = {"record": path.exists(), "served": 0, "failed": 0, "s": 0.0,
           "stale_spec": None}
    if not path.exists():
        return out
    rec = json.loads(path.read_text())
    out["stale_spec"] = rec.get("spec_sha") != spec_sha(spec)

    from silkroute.parts.authoring.pcb.spec_parse import parse_spec
    from silkroute.schematic.authoring.sch_gd import registry_frames as rf
    from silkroute.schematic.authoring.sch_gd.selection import _spec_key
    from silkroute.schematic.authoring.sch_gd.verification import emit_cache

    key = _spec_key(spec)
    tasks = []
    for c in rec["candidates"]:
        combo = _combo(c["combo"])
        if key is None or (key, tuple(sorted(combo.items()))) not in rf._BUILD_CACHE:
            tasks.append((c.get("s", 0), ("cand", combo, {})))
    for e in rec["emits"]:
        combo, ctx = _combo(e["combo"]), _combo(e["ctx"])
        if emit_cache._key(spec, combo, ctx or None) not in emit_cache._RUN_CACHE:
            tasks.append((e.get("s", 0), ("emit", combo, ctx)))
    tasks = [t for _, t in sorted(tasks, key=lambda st: -st[0])]   # longest first
    if not tasks:
        return out

    _FORKED.update(spec=spec, circuit=parse_spec(spec, strict=False))
    t0 = time.monotonic()
    ctx_mp = multiprocessing.get_context("fork")
    try:
        with ctx_mp.Pool(n_workers or workers(), maxtasksperchild=1) as pool:
            for kind, combo, ctx, built, spent in pool.imap_unordered(_build, tasks):
                if built is None:
                    out["failed"] += 1      # the search builds (and skips) it itself
                    continue
                if kind == "cand":
                    if key is not None:
                        k = (key, tuple(sorted(combo.items())))
                        rf._BUILD_CACHE.setdefault(k, built)
                        rf._BUILD_COST.setdefault(k, spent)
                else:
                    emit_cache._RUN_CACHE.setdefault(
                        emit_cache._key(spec, combo, ctx or None), built)
                out["served"] += 1
    finally:
        _FORKED.clear()
    out["s"] = round(time.monotonic() - t0, 1)
    return out


# -- the three uses, as one run (record / measure / the equivalence check) --------

def run(fixture: str, mode: str) -> dict:
    """``select_combo`` then the bare ``run_on_spec`` emit — everything the three
    auto-select tests build — ``cold`` (recording what it built when ``record``)
    or ``warm``. Returns the combo, the canonical emit and the timings."""
    from silkroute.schematic.authoring.sch_gd.verification import golden as gh
    spec = gh.load_spec(fixture)
    out: dict = {"fixture": fixture, "mode": mode}
    t0 = time.monotonic()
    if mode == "warm":
        out["warm"] = warm(fixture, spec)
    cm = recording(fixture, spec) if mode == "record" else _nothing()
    with cm:
        t1 = time.monotonic()
        out["combo"] = gh.select_combo(fixture)
        out["select_s"] = round(time.monotonic() - t1, 1)
        t1 = time.monotonic()
        out["canon"] = gh.canonicalize(gh.emit_auto(fixture))
        out["emit_s"] = round(time.monotonic() - t1, 1)
    out["total_s"] = round(time.monotonic() - t0, 1)
    return out


@contextmanager
def _nothing():
    yield


if __name__ == "__main__":
    import sys

    import kicad_mcp  # noqa: F401  (puts packages/*/src on sys.path)
    fx, mode, dest = sys.argv[1], sys.argv[2], sys.argv[3]
    if os.environ.get("SILKROUTE_WARM_DIR"):
        WARM_DIR = Path(os.environ["SILKROUTE_WARM_DIR"])
    r = run(fx, mode)
    Path(dest).write_text(json.dumps(r, indent=1, sort_keys=True, default=str))
    print(json.dumps({k: v for k, v in r.items() if k != "canon"}, default=str))

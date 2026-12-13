"""SR-3447 item 5 — does the orient gate build the same thing twice?

Replays a SR-3260 case (``../build_latency_3260/cases/<id>.json``) in one process,
like ``replay.py``, and records every real sch_gd pipeline pass — every call of
``glue_stages_frame._stage_prepare``, which a pass served from ``build_memo`` never
reaches — with its identity: ``build_memo.build_key(spec, opts)``, the canonical
spec and every resolved keyword, ``_orient_overrides`` included. Beside it, the
stack of the callers that matter (lever selection, the rescue ladder, the ship
rebuild, the ship guard, the orient gate) and which kind of pass it was inside the
gate (``baseline`` / ``full`` / ``trial``).

A key seen before IN THE SAME PROCESS is a repeat: the pipeline is a pure function
of that key (``build_memo``'s contract, SR-1062 / SR-1658), so its result was already
known. Reports per build: passes, distinct keys, repeats, and the repeats split by
gate role and by caller.

    PYTHONPATH=... python orient_repeats.py CASE --out results/repeats_<label>
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "build_latency_3260"))
from replay import _rebind  # noqa: E402

_SCH_GD = "silkroute.schematic.authoring.sch_gd"
_CALLERS = {
    f"{_SCH_GD}.registry_select": ("select_lever_combo_registry",),
    f"{_SCH_GD}.registry_rescue": ("rescue_levers",),
    f"{_SCH_GD}.selection": ("ship_build",),
    f"{_SCH_GD}.ship_lethal_guard": ("guard_ship",),
    f"{_SCH_GD}.glue": ("_gate_connection_aware_orient",),
}


class Recorder:
    def __init__(self) -> None:
        self.stack: list[str] = []
        self.passes: list[dict] = []

    def caller(self, name, fn):
        @functools.wraps(fn)
        def wrapper(*a, **k):
            self.stack.append(name)
            try:
                return fn(*a, **k)
            finally:
                self.stack.pop()
        return wrapper

    def prepare(self, fn):
        from silkroute.schematic.authoring.sch_gd import build_memo

        @functools.wraps(fn)
        def wrapper(opts, *a, **k):
            spec = k.get("spec")
            key = build_memo.build_key(spec, opts) if spec is not None else None
            digest = (hashlib.sha256(repr(key).encode()).hexdigest()[:16]
                      if key is not None else None)
            in_gate = "_gate_connection_aware_orient" in self.stack
            role = None
            if in_gate:
                role = "trial" if opts._orient_overrides else "baseline"
            self.passes.append({"key": digest, "stack": [s for s in self.stack
                                                         if s != "_gate_connection_aware_orient"],
                                "in_gate": in_gate, "role": role,
                                "overrides": (sorted(opts._orient_overrides)
                                              if opts._orient_overrides else None),
                                "t": time.perf_counter()})
            return fn(opts, *a, **k)
        return wrapper


def install(rec: Recorder) -> None:
    import importlib

    from kicad_mcp.tools import authoring  # noqa: F401 — loads the graph
    for modname, names in _CALLERS.items():
        mod = importlib.import_module(modname)
        for n in names:
            orig = getattr(mod, n)
            _rebind(orig, rec.caller(n, orig))
    frame = importlib.import_module(f"{_SCH_GD}.glue_stages_frame")
    orig = frame._stage_prepare
    _rebind(orig, rec.prepare(orig))


def summarize(passes: list[dict]) -> dict:
    seen: set = set()
    rep = Counter()
    tot = Counter()
    for p in passes:
        kind = (p["role"] or "plain") + "@" + (p["stack"][0] if p["stack"] else "top")
        tot[kind] += 1
        if p["key"] is not None and p["key"] in seen:
            rep[kind] += 1
        seen.add(p["key"])
    return {"passes": len(passes), "distinct": len({p["key"] for p in passes}),
            "repeats": sum(rep.values()), "by_kind": dict(tot),
            "repeats_by_kind": dict(rep),
            "gate_passes": sum(p["in_gate"] for p in passes)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    case = json.load(open(os.path.join(HERE, "..", "build_latency_3260", "cases",
                                       f"{a.case}.json")))
    rec = Recorder()
    install(rec)
    from kicad_mcp.tools import authoring
    out = tempfile.mkdtemp(prefix=f"or3447_{a.case}_")
    rows = []
    all_passes: list[dict] = []
    for b in case["builds"]:
        rec.passes = []
        load0 = os.getloadavg()[0]
        t0 = time.perf_counter()
        try:
            res = authoring.build_project(b["spec"], out, **b["kwargs"])
        except Exception as exc:     # noqa: BLE001
            res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        s = summarize(rec.passes)
        # repeats against EVERY earlier build of the chain too (the server process
        # is long-lived, so an earlier build's pass is as good as this one's)
        earlier = {p["key"] for p in all_passes}
        s["repeats_of_earlier_builds"] = sum(p["key"] in earlier for p in rec.passes)
        all_passes += rec.passes
        rows.append({"n": b["n"], "ok": res.get("ok"), "wall_s": round(time.perf_counter() - t0, 1),
                     "load": load0, **s, "passes_detail": rec.passes})
        print(f"{a.case} #{b['n']}: {json.dumps({k: v for k, v in s.items()})}", flush=True)
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, f"{a.case}.json"), "w") as fh:
        json.dump({"id": a.case, "builds": rows}, fh, indent=1)


if __name__ == "__main__":
    main()

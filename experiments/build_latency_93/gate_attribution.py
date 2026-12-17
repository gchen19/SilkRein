"""#93 item 5, proposal 4 — who calls the orient gate, and with what keywords.

Replays an SR-3260 case (``../build_latency_3260/cases/<id>.json``) in one process,
like ``replay.py``, and records every call of ``glue._gate_connection_aware_orient``:

* the stack of sch_gd / authoring functions that led to it (innermost last),
* the gate's keyword set (``passthru``) as ``build_memo._freeze`` digests, the
  fields that tell two calls apart (``open_lanes``, ``_ship_member_body_repair``,
  ``pin_pose``, the levers that are on), and whether that exact key was seen
  before in the process (a repeat),
* the sch_gd pipeline passes (``glue_stages_frame._stage_prepare``) inside it.

Beside it: every ``open_lanes.search`` (combo in, combo out, the caller, the
trials it spent, read off ``open_lanes.TRACE``) and ``open_lanes.after_rescue``.
Instrumentation only; nothing the pipeline computes is changed.

    PYTHONPATH=<tree>/kicad_mcp:<tree>/packages/*/src \
        python gate_attribution.py CASE --out results/<label>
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

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "build_latency_3260"))
from replay import _rebind  # noqa: E402

_SCH_GD = "silkroute.schematic.authoring.sch_gd"
_KEEP = ("silkroute.schematic", "silkroute.authoring", "kicad_mcp.tools")


def _stack() -> list[str]:
    out = []
    f = sys._getframe(2)
    while f is not None:
        mod = f.f_globals.get("__name__", "")
        if mod.startswith(_KEEP) and not f.f_code.co_name.startswith("<"):
            out.append(f"{mod.rsplit('.', 1)[-1]}.{f.f_code.co_name}")
        f = f.f_back
    return out[::-1]


def _digest(v) -> str:
    return hashlib.sha256(repr(v).encode()).hexdigest()[:16]


class Rec:
    def __init__(self) -> None:
        self.gates: list[dict] = []
        self.searches: list[dict] = []
        self.after: list[dict] = []
        self.passes = 0
        self.depth = 0
        self.seen: dict[str, int] = {}

    def gate(self, fn):
        from silkroute.schematic.authoring.sch_gd import build_memo

        @functools.wraps(fn)
        def wrapper(spec, passthru, *a, **k):
            pt = {kk: vv for kk, vv in passthru.items() if kk != "diag"}
            key = _digest((build_memo._freeze(spec),
                           tuple(sorted((kk, build_memo._freeze(vv)) for kk, vv in pt.items()))))
            row = {"i": len(self.gates), "stack": _stack(), "key": key,
                   "repeat_of": self.seen.get(key),
                   "open_lanes": pt.get("open_lanes"),
                   "ship_repair": bool(pt.get("_ship_member_body_repair")),
                   "pin_pose": pt.get("pin_pose"),
                   "levers": sorted(kk for kk, vv in pt.items()
                                    if vv is True and not kk.startswith("_")),
                   "search": (len(self.searches) - 1 if self.depth_search else None)}
            self.seen.setdefault(key, row["i"])
            self.gates.append(row)
            p0, t0 = self.passes, time.process_time()
            self.depth += 1
            try:
                return fn(spec, passthru, *a, **k)
            finally:
                self.depth -= 1
                row["passes"] = self.passes - p0
                row["cpu_s"] = round(time.process_time() - t0, 2)
        return wrapper

    depth_search = 0

    def prepare(self, fn):
        @functools.wraps(fn)
        def wrapper(*a, **k):
            self.passes += 1
            return fn(*a, **k)
        return wrapper

    def search(self, fn):
        from silkroute.schematic.authoring.sch_gd import open_lanes

        @functools.wraps(fn)
        def wrapper(spec, circuit, combo, *a, **k):
            row = {"i": len(self.searches), "stack": _stack(), "combo_in": dict(combo),
                   "gate0": len(self.gates), "pass0": self.passes}
            self.searches.append(row)
            tr0 = len(open_lanes.TRACE)
            self.depth_search += 1
            try:
                out = fn(spec, circuit, combo, *a, **k)
            finally:
                self.depth_search -= 1
            row.update(combo_out=dict(out), trials=open_lanes.TRACE[tr0:],
                       gates=len(self.gates) - row["gate0"],
                       passes=self.passes - row["pass0"])
            return out
        return wrapper

    def after_rescue(self, fn):
        from silkroute.schematic.authoring.sch_gd import open_lanes

        @functools.wraps(fn)
        def wrapper(spec, combo, res, **k):
            memo = open_lanes._memo_key(spec, dict(combo or {}))
            row = {"combo_in": dict(combo or {}), "memo_hit": memo in open_lanes._AFTER_RESCUE,
                   "context": bool(k.get("context")), "metered": bool(k.get("metered")),
                   "gate0": len(self.gates), "pass0": self.passes,
                   "searches0": len(self.searches)}
            self.after.append(row)
            out = fn(spec, combo, res, **k)
            row.update(combo_out=dict(out[0] or {}), gates=len(self.gates) - row["gate0"],
                       passes=self.passes - row["pass0"],
                       searches=len(self.searches) - row["searches0"])
            return out
        return wrapper


def install(rec: Rec) -> None:
    import importlib

    from kicad_mcp.tools import authoring  # noqa: F401 — loads the graph
    glue = importlib.import_module(f"{_SCH_GD}.glue")
    frame = importlib.import_module(f"{_SCH_GD}.glue_stages_frame")
    ol = importlib.import_module(f"{_SCH_GD}.open_lanes")
    for mod, name, wrap in ((glue, "_gate_connection_aware_orient", rec.gate),
                            (frame, "_stage_prepare", rec.prepare),
                            (ol, "search", rec.search),
                            (ol, "after_rescue", rec.after_rescue)):
        orig = getattr(mod, name)
        n = _rebind(orig, wrap(orig))
        print(f"bound {name}: {n}", flush=True)
    ol.TRACE = []


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    case = json.load(open(os.path.join(HERE, "..", "build_latency_3260", "cases",
                                       f"{a.case}.json")))
    rec = Rec()
    install(rec)
    from kicad_mcp.tools import authoring
    out = tempfile.mkdtemp(prefix=f"ga93_{a.case}_")
    rows = []
    os.makedirs(a.out, exist_ok=True)
    for b in case["builds"]:
        rec.gates, rec.searches, rec.after, rec.passes = [], [], [], 0
        load0 = os.getloadavg()[0]
        t0, c0 = time.perf_counter(), time.process_time()
        try:
            res = authoring.build_project(b["spec"], out, **b["kwargs"])
        except Exception as exc:     # noqa: BLE001
            res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        files = {}
        for f in sorted(os.listdir(out)):
            if f.endswith((".kicad_sch", ".kicad_pcb")):
                files[f] = hashlib.sha256(open(os.path.join(out, f), "rb").read()).hexdigest()
                shutil.copy(os.path.join(out, f), os.path.join(a.out, f"{a.case}_{b['n']}_{f}"))
        row = {"n": b["n"], "ok": res.get("ok"), "wall_s": round(time.perf_counter() - t0, 1),
               "cpu_s": round(time.process_time() - c0, 1), "load": load0,
               "combo": (res.get("lever_selection") or {}).get("combo"),
               "passes": rec.passes, "files": files,
               "gates": rec.gates, "searches": rec.searches, "after_rescue": rec.after}
        rows.append(row)
        print(f"{a.case} #{b['n']}: passes={rec.passes} gates={len(rec.gates)} "
              f"searches={len(rec.searches)} wall={row['wall_s']}", flush=True)
        with open(os.path.join(a.out, f"{a.case}.json"), "w") as fh:
            json.dump({"id": a.case, "builds": rows}, fh, indent=1, default=repr)
    shutil.rmtree(out, ignore_errors=True)


if __name__ == "__main__":
    main()

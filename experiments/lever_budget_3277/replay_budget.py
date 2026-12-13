"""SR-3277 — replay a paid-panel ``build_project`` chain and time every candidate pass.

The cases are the seven chains SR-3260 cut out of the paid panel (``cases/``, copied
from ``experiments/build_latency_3260``): every build a run made into one
``out_dir``, replayed in order in ONE fresh process and a fresh directory.

For every build this records the wall and CPU seconds of each ``_build_candidate``
call (one candidate pass of lever selection: build + serialize + score) with the
sheet's part and connected-pin counts and the combo, and of each top-level
``_run_once`` outside a candidate (the pass that is emitted). ``uptime`` is beside
every build: the box is shared, and CPU seconds stretch under load too.

    PYTHONPATH=<tree>/kicad_mcp <venv>/bin/python replay_budget.py CASE --out results/<label>

``<tree>`` picks the revision (a control worktree at origin/main, or this one).
"""
from __future__ import annotations

import argparse
import functools
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def _cpu() -> float:
    return sum(os.times()[:4])


def _uptime() -> str:
    return subprocess.run(["uptime"], capture_output=True, text=True, check=False).stdout.strip()


def _pins(spec) -> int:
    return sum(len(n.get("nodes", ())) for n in spec.get("nets", ()))


def _rebind(orig, new) -> int:
    n = 0
    for mod in list(sys.modules.values()):
        name = getattr(mod, "__name__", "") or ""
        if not name.startswith(("kicad_mcp", "silkroute")):
            continue
        for attr, val in list(vars(mod).items()):
            if val is orig:
                setattr(mod, attr, new)
                n += 1
    return n


class Recorder:
    def __init__(self) -> None:
        self.rows: list[dict] = []
        self.depth = 0          # inside a candidate or a top-level pass

    def wrap(self, kind: str, fn):
        @functools.wraps(fn)
        def wrapper(spec, *a, **k):
            if self.depth:
                return fn(spec, *a, **k)
            self.depth += 1
            w0, c0 = time.perf_counter(), _cpu()
            try:
                return fn(spec, *a, **k)
            finally:
                self.depth -= 1
                combo = a[1] if kind == "candidate" else {
                    kk: vv for kk, vv in k.items()
                    if kk not in ("diag", "pinned_refs", "hex_label_nets", "wire_net_names")}
                self.rows.append({
                    "kind": kind, "parts": len(spec.get("parts", ())), "pins": _pins(spec),
                    "combo": sorted(combo), "wall_s": round(time.perf_counter() - w0, 3),
                    "cpu_s": round(_cpu() - c0, 3), "load": os.getloadavg()[0]})
        return wrapper


def install(rec: Recorder) -> str:
    import kicad_mcp
    from kicad_mcp.tools import authoring  # noqa: F401 — loads the authoring graph
    from silkroute.schematic.authoring.sch_gd import glue, registry, selection  # noqa: F401
    _rebind(selection._build_candidate, rec.wrap("candidate", selection._build_candidate))
    _rebind(glue._run_once, rec.wrap("pass", glue._run_once))
    return kicad_mcp.__path__[0]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", type=int, action="append",
                    help="time only this build number (earlier builds still run)")
    ap.add_argument("--budget", type=float,
                    help="override lever_budget_seconds on the builds that set one")
    a = ap.parse_args()
    case = json.load(open(os.path.join(HERE, "cases", f"{a.case}.json")))
    rec = Recorder()
    tree = install(rec)
    rev = subprocess.run(["git", "-C", tree, "rev-parse", "--short", "HEAD"],
                         capture_output=True, text=True, check=False).stdout.strip()
    print(f"== {a.case}  tree {tree} @ {rev}  {_uptime()}", flush=True)
    from kicad_mcp.tools import authoring
    out = tempfile.mkdtemp(prefix=f"lb3277_{a.case}_")
    shutil.rmtree(out, ignore_errors=True)
    builds = []
    for b in case["builds"]:
        kwargs = dict(b["kwargs"])
        if a.budget is not None and "lever_budget_seconds" in kwargs:
            kwargs["lever_budget_seconds"] = a.budget
        rec.rows = []
        row = {"n": b["n"], "eval_s": b["eval_s"], "kwargs": kwargs,
               "parts": len(b["spec"].get("parts", ())), "pins": _pins(b["spec"]),
               "uptime_before": _uptime()}
        w0, c0 = time.perf_counter(), _cpu()
        try:
            res = authoring.build_project(b["spec"], out, **kwargs)
        except Exception as exc:
            res = {"ok": False, "error": f"RAISED {type(exc).__name__}: {exc}"}
        row["wall_s"] = round(time.perf_counter() - w0, 2)
        row["cpu_s"] = round(_cpu() - c0, 2)
        row["uptime_after"] = _uptime()
        row["ok"] = res.get("ok")
        row["pipeline_runs"] = res.get("pipeline_runs")
        row["lever_selection"] = res.get("lever_selection")
        row["sub_sheets"] = [{"name": s.get("name"), "lever_selection": s.get("lever_selection")}
                             for s in (res.get("sub_sheets") or ()) if isinstance(s, dict)]
        row["warnings"] = [w for w in (res.get("warnings") or ())
                           if "lever" in str(w) or "budget" in str(w)]
        row["passes"] = rec.rows
        sch = os.path.join(out, f"{kwargs.get('project_name', 'project')}.kicad_sch")
        if os.path.isfile(sch):
            import hashlib
            row["sch_sha"] = hashlib.sha256(open(sch, "rb").read()).hexdigest()[:16]
        cands = [r for r in rec.rows if r["kind"] == "candidate"]
        print(f"  build {b['n']}: wall {row['wall_s']} s, cpu {row['cpu_s']} s, "
              f"{len(cands)} candidate passes, {len(rec.rows) - len(cands)} other passes, "
              f"ok={row['ok']}  [{row['uptime_after'].split('load average:')[-1].strip()}]",
              flush=True)
        if a.only is None or b["n"] in a.only:
            builds.append(row)
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, f"{a.case}.json"), "w") as fh:
        json.dump({"id": a.case, "tree": tree, "rev": rev, "builds": builds}, fh, indent=1)


if __name__ == "__main__":
    main()

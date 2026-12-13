"""SR-3260 — replay a paid-panel ``build_project`` chain with a stage timer.

Replays one case (``cases/<id>.json``, cut by ``extract_cases.py``): every build
the eval run made into one ``out_dir``, in order, in ONE fresh process and a fresh
directory — the way the long-lived MCP server saw them. Each build is timed in wall
seconds and in CPU seconds (user+sys of this process and of the kicad-cli children
it waited for), with ``uptime`` beside it: on a loaded box the wall time is an upper
bound and the CPU time is the cost.

The split is taken with plain timers around named functions, not cProfile (which
doubles to triples these builds):

* PHASES are exclusive. Each call is charged to the stack of phase functions it
  ran under (``build>_emit_schematic_single>select_lever_combo_registry>_run_once``),
  minus what nested phases took, so the phase rows of one build add up to it.
* PROBES are inclusive totals per function (every ``_stage_*`` of the sch_gd
  pipeline and a few known multipliers), counted once at the outermost call.

    PYTHONPATH=<tree>/kicad_mcp <venv>/bin/python replay.py CASE --out results/<label>

Writes ``<out>/<CASE>.json``.
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import importlib
import json
import os
import pkgutil
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))

# Functions whose time is split exclusively, looked up by name in these modules.
_PHASES = {
    "kicad_mcp.authoring.project_builder": (
        "_resolve_engine", "_parse_and_gate", "_compile_layout_recipes", "_project_rules",
        "_plan_sheets", "gate_authored_splits", "_emit_schematic_multi",
        "_emit_schematic_single", "_renumber_package_pins", "_emit_board",
        "_scan_and_grade", "_grade_antennas", "_single_sheet_result", "_multi_sheet_result"),
    "silkroute.schematic.authoring.sch_gd.glue": (
        "_run_once", "_gate_connection_aware_orient", "_gate_legibility_refine_final_frame"),
    "silkroute.schematic.authoring.sch_gd.selection": ("_auto_select_levers", "ship_build"),
    "silkroute.schematic.authoring.sch_gd.registry_select": ("select_lever_combo_registry",),
    "silkroute.schematic.authoring.sch_gd.registry_rescue": ("rescue_levers",),
    "silkroute.schematic.authoring.sch_gd.ship_lethal_guard": ("guard_ship",),
}
# Inclusive probes besides every ``_stage_*`` in the sch_gd package.
_PROBES = {
    "silkroute.schematic.authoring.sch_gd.layer1_geometry.legibility_refine": (
        "refine_for_legibility",),
    "silkroute.schematic.authoring.sch_gd.layer1_geometry.power_glyph_refine": (
        "refine_glyph_pierce",),
    "silkroute.schematic.authoring.sch_gd.serialize_emit": ("serialize",),
    "silkroute.schematic.authoring.sch.boundary_score_api": ("score_schematic",),
    "silkroute.schematic.authoring.sch.boundary_score_pool": ("score_pool",),
    "silkroute.schematic.authoring.sch_gd.selection": ("_build_candidate",),
}
_SCH_GD = "silkroute.schematic.authoring.sch_gd"


def _cpu() -> float:
    return sum(os.times()[:4])


def _calibrate() -> float:
    """CPU seconds for a fixed pure-Python workload. Under load a CPU second buys
    less (SMT siblings, frequency, cache), so CPU time is not load-free either;
    this is the yardstick: ``cpu_s / calib`` compares builds across loads."""
    c0 = time.process_time()
    acc = 0
    for i in range(3_000_000):
        acc += (i * i) % 7
    return round(time.process_time() - c0, 4)


def _uptime() -> str:
    return subprocess.run(["uptime"], capture_output=True, text=True, check=False).stdout.strip()


class Timer:
    """The phase stack and the probe totals for one build."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.stack: list[list] = []         # [name, child_wall, child_cpu]
        self.phases: dict[str, list] = {}   # path -> [calls, wall, cpu] (exclusive)
        self.probes: dict[str, list] = {}   # name -> [calls, wall, cpu] (inclusive)
        self.depth: dict[str, int] = {}

    def phase(self, name: str, fn):
        @functools.wraps(fn)
        def wrapper(*a, **k):
            frame = [name, 0.0, 0.0]
            self.stack.append(frame)
            path = ">".join(f[0] for f in self.stack)
            w0, c0 = time.perf_counter(), _cpu()
            try:
                return fn(*a, **k)
            finally:
                dw, dc = time.perf_counter() - w0, _cpu() - c0
                self.stack.pop()
                row = self.phases.setdefault(path, [0, 0.0, 0.0])
                row[0] += 1
                row[1] += dw - frame[1]
                row[2] += dc - frame[2]
                if self.stack:
                    self.stack[-1][1] += dw
                    self.stack[-1][2] += dc
        return wrapper

    def probe(self, name: str, fn):
        @functools.wraps(fn)
        def wrapper(*a, **k):
            outer = not self.depth.get(name)
            self.depth[name] = self.depth.get(name, 0) + 1
            w0, c0 = time.perf_counter(), _cpu()
            try:
                return fn(*a, **k)
            finally:
                self.depth[name] -= 1
                row = self.probes.setdefault(name, [0, 0.0, 0.0])
                row[0] += 1
                if outer:
                    row[1] += time.perf_counter() - w0
                    row[2] += _cpu() - c0
        return wrapper


def _rebind(orig, new) -> int:
    """Point every module-level name bound to ``orig`` at ``new`` (a ``from x import
    f`` copies the binding, so patching only ``x.f`` would miss the callers)."""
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


def install(timer: Timer) -> dict:
    """Import the pipeline and wrap the phases and probes. Returns what was bound."""
    import kicad_mcp
    from kicad_mcp.tools import authoring  # noqa: F401 — loads the authoring graph
    pkg = importlib.import_module(_SCH_GD)
    for info in pkgutil.walk_packages(pkg.__path__, _SCH_GD + "."):
        if ".verification" in info.name or ".tests" in info.name:
            continue
        try:
            importlib.import_module(info.name)
        except Exception as exc:            # an optional module is not a reason to stop
            print(f"  (not imported: {info.name}: {type(exc).__name__})", file=sys.stderr)
    bound = {"tree": kicad_mcp.__path__[0], "phases": {}, "probes": {}}
    from kicad_mcp.cli import KiCadCli
    KiCadCli._run = timer.phase("kicad-cli", KiCadCli._run)
    for modname, names in _PHASES.items():
        mod = importlib.import_module(modname)
        for name in names:
            orig = getattr(mod, name)
            bound["phases"][name] = _rebind(orig, timer.phase(name, orig))
    stage_fns = {}
    for modname, mod in list(sys.modules.items()):
        if modname.startswith(_SCH_GD) and mod is not None:
            for attr, val in vars(mod).items():
                if attr.startswith("_stage_") and callable(val) \
                        and getattr(val, "__module__", None) == modname:
                    stage_fns[attr] = val
    for modname, names in _PROBES.items():
        mod = importlib.import_module(modname)
        for name in names:
            stage_fns[name] = getattr(mod, name)
    for name, orig in stage_fns.items():
        bound["probes"][name] = _rebind(orig, timer.probe(name, orig))
    return bound


def _sheet_hashes(out: str) -> dict:
    hashes = {}
    for root, _dirs, files in os.walk(out):
        for f in sorted(files):
            if f.endswith((".kicad_sch", ".kicad_pcb")):
                p = os.path.join(root, f)
                hashes[os.path.relpath(p, out)] = hashlib.sha256(
                    open(p, "rb").read()).hexdigest()[:16]
    return hashes


def _pick(res: dict) -> dict:
    """The few result fields that say what the build did."""
    keep = {k: res.get(k) for k in ("ok", "refused", "gate", "stage", "violation_count")
            if k in res}
    if res.get("error"):
        keep["error"] = str(res["error"])[:300]
    for k in ("lever_selection", "work_bound", "schematic_reused"):
        if res.get(k) is not None:
            keep[k] = res[k]
    for k in ("erc", "drc"):
        v = res.get(k)
        if isinstance(v, dict):
            keep[k] = {kk: v.get(kk) for kk in ("errors", "warnings", "violations", "ok")
                       if kk in v}
    asp = res.get("auto_split")
    if isinstance(asp, dict):
        keep["auto_split_pages"] = len(asp.get("pages") or ())
    return keep


def replay(case: dict, timer: Timer, *, keep_dir: str | None = None,
           only_last: bool = False) -> list[dict]:
    from kicad_mcp.tools import authoring
    out = keep_dir or tempfile.mkdtemp(prefix=f"bl3260_{case['id']}_")
    shutil.rmtree(out, ignore_errors=True)
    rows = []
    builds = case["builds"][-1:] if only_last else case["builds"]
    for b in builds:
        timer.reset()
        row = {"n": b["n"], "eval_s": b["eval_s"], "eval_ok": b["eval_result_ok"],
               "kwargs": b["kwargs"], "parts": len(b["spec"].get("parts", ())),
               "nets": len(b["spec"].get("nets", ())),
               "pins": sum(len(n.get("nodes", ())) for n in b["spec"].get("nets", ())),
               "uptime_before": _uptime(), "load_before": os.getloadavg()[0],
               "calib_before": _calibrate()}
        w0, c0 = time.perf_counter(), _cpu()
        try:
            res = authoring.build_project(b["spec"], out, **b["kwargs"])
        except Exception as exc:
            res = {"ok": False, "error": f"RAISED {type(exc).__name__}: {exc}"}
        row["wall_s"] = round(time.perf_counter() - w0, 2)
        row["cpu_s"] = round(_cpu() - c0, 2)
        row["uptime_after"] = _uptime()
        row["load_after"] = os.getloadavg()[0]
        row["calib_after"] = _calibrate()
        row["result"] = _pick(res if isinstance(res, dict) else {"ok": False})
        row["phases"] = {k: [v[0], round(v[1], 3), round(v[2], 3)]
                         for k, v in sorted(timer.phases.items(), key=lambda kv: -kv[1][2])}
        row["probes"] = {k: [v[0], round(v[1], 3), round(v[2], 3)]
                         for k, v in sorted(timer.probes.items(), key=lambda kv: -kv[1][2])}
        row["run_once_calls"] = sum(v[0] for k, v in timer.phases.items()
                                    if k.endswith("_run_once"))
        row["files"] = _sheet_hashes(out)
        rows.append(row)
        print(f"  build {b['n']}: eval {b['eval_s']} s -> wall {row['wall_s']} s, "
              f"cpu {row['cpu_s']} s, load {row['load_before']:.1f}->{row['load_after']:.1f}, "
              f"_run_once x{row['run_once_calls']}, ok={row['result'].get('ok')} "
              f"{row['result'].get('error', '')[:110]}", flush=True)
    if not keep_dir:
        shutil.rmtree(out, ignore_errors=True)
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("--out", required=True)
    ap.add_argument("--keep-dir", help="build here and leave the files")
    ap.add_argument("--only-last", action="store_true",
                    help="replay only the chain's last build, into an empty directory")
    a = ap.parse_args()
    case = json.load(open(os.path.join(HERE, "cases", f"{a.case}.json")))
    timer = Timer()
    t0 = time.perf_counter()
    bound = install(timer)
    import_s = round(time.perf_counter() - t0, 2)
    print(f"== {a.case}  tree {bound['tree']}  import {import_s} s  {_uptime()}", flush=True)
    rev = subprocess.run(["git", "-C", HERE, "rev-parse", "--short", "HEAD"],
                         capture_output=True, text=True, check=False).stdout.strip()
    rows = replay(case, timer, keep_dir=a.keep_dir, only_last=a.only_last)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, f"{a.case}.json"), "w") as fh:
        json.dump({"id": a.case, "tree": bound["tree"], "rev": rev, "eval_rev": case["repo_rev"],
                   "import_s": import_s, "bound": bound, "builds": rows}, fh, indent=1)


if __name__ == "__main__":
    main()

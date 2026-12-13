"""SR-3260 — turn ``results/<label>/*.json`` (written by ``replay.py``) into the tables.

    python report.py results/run1 results/run2 > results/TABLE.md
    python report.py --compact results/run1 results/run2 > results/COMPACT.md

Columns are CPU seconds (user+sys, this process plus the kicad-cli children it
waited for); wall and load are beside them. ``quiet s`` rescales the CPU time by the
calibration loop (``replay._calibrate``: 0.13 s on this box at load 3-4, the mean of
the samples before and after the build otherwise) — a rough load-free figure.
``passes`` is how many times the sch_gd pipeline ran, beside the count the eval's own
result reported for the same call. The phase groups are exclusive and add up to the
build:

  sweep        lever selection (``select_lever_combo_registry``): candidate builds
  rescue       the legibility rescue ladder after the pick
  ship         the ship rebuild and the ship lethal guard
  final        the build that is emitted (or the one unselected pass above the gate)
  split probe  ``gate_authored_splits``: the authored sheets emitted whole, to measure
  sch other    the rest of the schematic stage (serialize, ERC, netlist, lock)
  board        ``_emit_board`` (board, pours, parity sync)
  scans        ``_scan_and_grade`` (the lethal scans and the refusal)
  other        parse, rules, sheet plan, result assembly
"""
from __future__ import annotations

import glob
import json
import os
import sys

QUIET_CALIB = 0.13      # the calibration loop at load 3-4 (run2, 09:17-09:26)
GROUPS = ("sweep", "rescue", "ship", "final", "split probe", "sch other", "board", "scans",
          "other")
ORDER = ("ne555_pwm_tht", "connector_constrained", "connector_elicited", "buck_5v_2a",
         "respin_change_request", "usb_hs_si", "soc_bringup_straps")


def group_of(path: str) -> str:
    parts = path.split(">")
    if "gate_authored_splits" in parts:
        return "split probe"
    if "select_lever_combo_registry" in parts:
        return "sweep"
    if "rescue_levers" in parts:
        return "rescue"
    if "ship_build" in parts or "guard_ship" in parts:
        return "ship"
    if "_run_once" in parts:
        return "final"
    if parts[0] in ("_emit_schematic_single", "_emit_schematic_multi"):
        return "sch other"
    if parts[0] == "_emit_board":
        return "board"
    if parts[0] == "_scan_and_grade":
        return "scans"
    return "other"


def split(build: dict, col: int = 2) -> dict:
    """Seconds per group (``col`` 1 = wall, 2 = CPU), plus the unattributed rest."""
    out = dict.fromkeys(GROUPS, 0.0)
    for path, row in build["phases"].items():
        out[group_of(path)] += row[col]
    total = build["cpu_s"] if col == 2 else build["wall_s"]
    out["other"] += max(0.0, total - sum(out.values()))
    return out


def run_once_by_group(build: dict) -> dict:
    out: dict = {}
    for path, row in build["phases"].items():
        if path.endswith("_run_once"):
            g = group_of(path)
            out[g] = out.get(g, 0) + row[0]
    return out


def _outcome(b: dict) -> str:
    r = b["result"]
    if r.get("refused"):
        return f"REFUSED {r.get('gate')}"
    if r.get("error"):
        return "REFUSED " + ("net merge" if "merges" in r["error"] else r["error"][:40])
    return "ok" if r.get("ok") else "ok=false"


def quiet_s(b: dict) -> float:
    calib = (b["calib_before"] + b["calib_after"]) / 2
    return b["cpu_s"] * min(1.0, QUIET_CALIB / calib)


def passes(b: dict) -> int:
    """Full pipeline passes: every pass runs the wire-hygiene stage exactly once."""
    return (b["probes"].get("_stage_wire_hygiene") or [0])[0]


def load(label_dir: str) -> dict:
    return {os.path.basename(f)[:-5]: json.load(open(f))
            for f in glob.glob(os.path.join(label_dir, "*.json"))}


def orient_s(b: dict) -> float:
    """CPU s inside the ``connection_aware_orient`` emit-and-score gate."""
    return sum(v[2] for k, v in b["phases"].items() if "_gate_connection_aware_orient" in k)


def compact(runs: list, cases: dict) -> None:
    """One row per build: both runs side by side, the split as the mean of the two."""
    print("| case #build | parts, pins | eval wall s | " + " | ".join(
        f"{label}: load, CPU s" for label, _r in runs)
        + " | passes | sweep | orient gate | rescue+ship | emitted build "
          "| board+scans | outcome |")
    print("|---|---|---|" + "---|" * len(runs) + "---|---|---|---|---|---|---|")
    for cid in ORDER:
        for i, b0 in enumerate(runs[0][1][cid]["builds"]):
            bs = [r[cid]["builds"][i] for _l, r in runs if cid in r]
            case = cases[cid][b0["n"]]
            pins = sum(len(n.get("nodes", ())) for n in case["spec"].get("nets", ()))

            def pct(fn, bs=bs):
                v = sum(fn(b) / max(b["cpu_s"], 1e-9) for b in bs) / len(bs)
                return f"{100 * v:.0f} %" if v >= 0.005 else "–"
            timing = " | ".join(f"{b['load_before']:.0f}→{b['load_after']:.0f}, "
                                f"{b['cpu_s']:.0f}" for b in bs)
            print(f"| {cid} #{b0['n']} | {b0['parts']}, {pins} | {b0['eval_s']} | {timing} "
                  f"| {passes(b0)} | {pct(lambda b: split(b)['sweep'])} | {pct(orient_s)} "
                  f"| {pct(lambda b: split(b)['rescue'] + split(b)['ship'])} "
                  f"| {pct(lambda b: split(b)['final'] + split(b)['sch other'])} "
                  f"| {pct(lambda b: split(b)['board'] + split(b)['scans'])} "
                  f"| {_outcome(b0)} |")


def main() -> None:
    if sys.argv[1] == "--compact":
        runs = [(os.path.basename(d.rstrip("/")), load(d)) for d in sys.argv[2:]]
        cases = {}
        for f in glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), "cases",
                                        "*.json")):
            c = json.load(open(f))
            cases[c["id"]] = {b["n"]: b for b in c["builds"]}
        compact(runs, cases)
        return
    runs = [(os.path.basename(d.rstrip("/")), load(d)) for d in sys.argv[1:]]
    cases = {}
    for f in glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), "cases",
                                    "*.json")):
        c = json.load(open(f))
        cases[c["id"]] = {b["n"]: b for b in c["builds"]}
    print("| case #build | parts, pins | eval wall s | run | load 1 min | wall s | CPU s "
          "| quiet s | passes (eval) | outcome | " + " | ".join(GROUPS) + " |")
    print("|---|---|---|---|---|---|---|---|---|---|" + "---|" * len(GROUPS))
    for cid in ORDER:
        n_builds = max((len(r[cid]["builds"]) for _l, r in runs if cid in r), default=0)
        for i in range(n_builds):
            for label, res in runs:
                if cid not in res or i >= len(res[cid]["builds"]):
                    continue
                b = res[cid]["builds"][i]
                s = split(b)
                cells = " | ".join(f"{100 * s[g] / max(b['cpu_s'], 1e-9):.0f} %"
                                   if s[g] >= 0.5 else "–" for g in GROUPS)
                case = cases.get(cid, {}).get(b["n"], {})
                ev = case.get("eval_pipeline_runs")
                pins = sum(len(n.get("nodes", ())) for n in case["spec"].get("nets", ()))
                print(f"| {cid} #{b['n']} | {b['parts']}, {pins} | {b['eval_s']} "
                      f"| {label} | {b['load_before']:.0f}→{b['load_after']:.0f} "
                      f"| {b['wall_s']:.0f} | {b['cpu_s']:.0f} | {quiet_s(b):.0f} "
                      f"| {passes(b)} ({'?' if ev is None else ev}) | {_outcome(b)} | {cells} |")
    print()
    print("Top pipeline stages, inclusive CPU s over every `_run_once` of the build "
          "(first run listed):")
    print()
    label, res = runs[0]
    for cid in ORDER:
        if cid not in res:
            continue
        for b in res[cid]["builds"]:
            top = [(k, v) for k, v in b["probes"].items() if k.startswith("_stage_")][:5]
            cells = ", ".join(f"`{k[7:]}` {v[2]:.0f} s x{v[0]}" for k, v in top)
            print(f"- {cid} #{b['n']} ({b['cpu_s']:.0f} s): {cells}")


if __name__ == "__main__":
    main()

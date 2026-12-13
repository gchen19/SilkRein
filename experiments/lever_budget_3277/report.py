"""SR-3277 — predicted against measured seconds per candidate pass.

Reads ``results/<label>/*.json`` (``replay_budget.py``) and prints, per sheet of every
replayed build that ran a lever search: the old part-count price
(``selection.estimated_pass_seconds``), the pin-model price
(``lever_budget.prior_pass_seconds``), the measured baseline pass (the first, ``{}``),
and the plain passes after it. Candidates carrying ``connection_aware_orient`` are
listed apart: they are priced as a multiple of a plain pass.

    PYTHONPATH=<tree>/kicad_mcp <venv>/bin/python report.py results/<label>
"""
from __future__ import annotations

import glob
import json
import os
import statistics
import sys

import kicad_mcp  # noqa: F401 — puts the silkroute packages on the path
from silkroute.schematic.authoring.sch_gd.lever_budget import prior_pass_seconds
from silkroute.schematic.authoring.sch_gd.selection import (
    candidate_cost_units,
    estimated_pass_seconds,
)

ORDER = ("ne555_pwm_tht", "connector_constrained", "connector_elicited", "buck_5v_2a",
         "respin_change_request", "usb_hs_si", "soc_bringup_straps")


def _load(a: str) -> str:
    return a.split("load average:")[-1].split(",")[0].strip()


def rows(folder: str):
    for case in ORDER:
        path = os.path.join(folder, f"{case}.json")
        if not os.path.isfile(path):
            continue
        for b in json.load(open(path))["builds"]:
            sheets: dict[tuple, list] = {}
            for p in b["passes"]:
                if p["kind"] == "candidate":
                    sheets.setdefault((p["parts"], p["pins"]), []).append(p)
            load = f"{_load(b['uptime_before'])}→{_load(b['uptime_after'])}"
            if not sheets:
                one = [p for p in b["passes"] if p["kind"] == "pass"]
                yield (case, b["n"], b["parts"], b["pins"], load, None, one, b)
            for (parts, pins), cands in sheets.items():
                yield (case, b["n"], parts, pins, load, cands, None, b)


def main() -> None:
    folder = sys.argv[1]
    print("| case #build | sheet parts, pins | load 1 min | old price s | pin model s | "
          "baseline s | pin model / baseline | later plain passes: n, median s, "
          "min-max s | slowest plain / baseline | orient passes: n, median s, "
          "priced s |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    ratios = []
    for case, n, parts, pins, load, cands, one, _b in rows(folder):
        old, prior = estimated_pass_seconds(parts), prior_pass_seconds(pins)
        if cands is None:
            took = ", ".join(f"{p['wall_s']:.1f}" for p in one)
            print(f"| {case} #{n} | {parts}, {pins} | {load} | {old:.1f} | {prior:.1f} | "
                  f"no search (emitted pass {took} s) | – | – | – | – |")
            continue
        base = next((c for c in cands if not c["combo"]), None)
        plain = [c["wall_s"] for c in cands
                 if c["combo"] and "connection_aware_orient" not in c["combo"]]
        orient = [c["wall_s"] for c in cands if "connection_aware_orient" in c["combo"]]
        bs = base["wall_s"] if base else float("nan")
        if base:
            ratios.append((prior / bs, pins, bs))
        later = (f"{len(plain)}, {statistics.median(plain):.1f}, "
                 f"{min(plain):.1f}-{max(plain):.1f}" if plain else "–")
        worst = f"{max(plain) / bs:.2f}" if plain and base else "–"
        units = candidate_cost_units(parts, {"connection_aware_orient": True})
        ori = (f"{len(orient)}, {statistics.median(orient):.1f}, {bs * units:.0f}"
               if orient else "–")
        print(f"| {case} #{n} | {parts}, {pins} | {load} | {old:.1f} | {prior:.1f} | "
              f"{bs:.1f} | {prior / bs:.2f} | {later} | {worst} | {ori} |")
    if ratios:
        rs = sorted(r for r, _, _ in ratios)
        print(f"\npin model / measured baseline over {len(rs)} sheets: median "
              f"{statistics.median(rs):.2f}, range {rs[0]:.2f}-{rs[-1]:.2f}")
        big = sorted(r for r, _, s in ratios if s >= 5.0)
        if big:
            print(f"sheets whose baseline is 5 s or more ({len(big)}): median "
                  f"{statistics.median(big):.2f}, range {big[0]:.2f}-{big[-1]:.2f}")


if __name__ == "__main__":
    main()

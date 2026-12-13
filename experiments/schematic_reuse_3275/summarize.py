"""SR-3275 — the tables: ``results/goldens.jsonl``, ``results/panel/``, ``results/saving/``.

    python summarize.py > results/SUMMARY.md
"""
from __future__ import annotations

import glob
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
R = os.path.join(HERE, "results")


def goldens() -> None:
    path = os.path.join(R, "goldens.jsonl")
    if not os.path.exists(path):
        return
    rows = [json.loads(ln) for ln in open(path) if ln.strip()]
    done = [r for r in rows if "builds" in r]
    pinned = [r for r in done if r["builds"][1]["how"] == "pinned"]
    single = [r for r in done if r["builds"][1]["how"] != "pinned"]
    print("## Goldens\n")
    print(f"{len(rows)} fixtures; {len(done)} completed, "
          f"{len(rows) - len(done)} did not (timeout or error: "
          f"{sorted(r['fixture'] for r in rows if 'builds' not in r)}).\n")
    print("| | fixtures | sheet byte-identical across search / rebuild / kept "
          "| result dict identical | passes: search | rebuild | kept | CPU s: search "
          "| rebuild | kept |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for label, group in (("selection ran: rebuilt from the recorded combo", pinned),
                         ("size- or pin-gated: rebuilt by its one pass", single)):
        if not group:
            continue
        cols = [sum(r["builds"][i][k] for r in group) for k in ("passes", "cpu_s")
                for i in range(3)]
        print(f"| {label} | {len(group)} | {sum(r['same_bytes'] for r in group)} "
              f"| {sum(r['same_result'] for r in group)} | {cols[0]} | {cols[1]} "
              f"| {cols[2]} | {cols[3]:.0f} | {cols[4]:.0f} | {cols[5]:.0f} |")
    bad = [r["fixture"] for r in done if not (r["same_bytes"] and r["same_result"])]
    print(f"\nNot identical: {bad or 'none'}.\n")


def panel() -> None:
    files = sorted(glob.glob(os.path.join(R, "panel", "*.json")))
    if not files:
        return
    print("## The 16 replayed panel builds\n")
    print("| case #build | chain build = main's bytes | = forced search | repeat = search "
          "| rebuilt from combo = search | kept = search | how: chain, repeat, rebuilt, kept "
          "| passes: chain, repeat, rebuilt, kept (forced search: chain, repeat) |")
    print("|---|---|---|---|---|---|---|---|")
    n = ok = 0
    for f in files:
        case = json.load(open(f))
        for b in case["builds"]:
            a = [s for s in b["steps"] if s["dir"] == "auto"]
            r = [s for s in b["steps"] if s["dir"] == "ref"]
            flags = [b[k] for k in ("chain_matches_main", "chain_matches_search",
                                    "repeat_matches_search", "pinned_matches_search",
                                    "kept_matches_search")]
            n += 1
            ok += all(flags)
            how = ", ".join(str(s["how"] or ("reused SR-1231" if s["reused_1231"] else
                                             "refused" if s["error"] else "-")) for s in a)
            print(f"| {case['id']} #{b['n']} | " + " | ".join("yes" if x else "**NO**"
                                                             for x in flags)
                  + f" | {how} | {', '.join(str(s['passes']) for s in a)} "
                    f"({', '.join(str(s['passes']) for s in r)}) |")
    print(f"\n{ok} of {n} builds identical at every step.\n")


def saving() -> None:
    files = sorted(glob.glob(os.path.join(R, "saving", "auto_*.json")))
    if not files:
        return
    print("## The whole panel, replayed with and without reuse\n")
    print("| run | calls | passes: forced search | with reuse | CPU s: forced search "
          "| with reuse | kept / pinned / searched (sheets) | load |")
    print("|---|---|---|---|---|---|---|---|")
    tot = [0, 0, 0.0, 0.0, 0]
    hows_all = {"kept": 0, "pinned": 0, "searched": 0}
    for f in files:
        auto = json.load(open(f))
        other = f.replace("auto_", "search_")
        if not os.path.exists(other):
            continue
        search = json.load(open(other))
        hows = {"kept": 0, "pinned": 0, "searched": 0}
        for c in auto["calls"]:
            for h in (c["sheets"] or {"": c["how"]}).values():
                if h in hows:
                    hows[h] += 1
        pa = sum(c["passes"] or 0 for c in auto["calls"])
        ps = sum(c["passes"] or 0 for c in search["calls"])
        ca = sum(c["cpu_s"] for c in auto["calls"])
        cs = sum(c["cpu_s"] for c in search["calls"])
        loads = [c["load"] for c in auto["calls"] + search["calls"]]
        tot = [tot[0] + ps, tot[1] + pa, tot[2] + cs, tot[3] + ca, tot[4] + len(auto["calls"])]
        for k in hows:
            hows_all[k] += hows[k]
        print(f"| {os.path.basename(f)[5:-5]} | {len(auto['calls'])} | {ps} | {pa} "
              f"| {cs:.0f} | {ca:.0f} | {hows['kept']} / {hows['pinned']} / "
              f"{hows['searched']} | {min(loads):.0f}-{max(loads):.0f} |")
    print(f"| **total** | {tot[4]} | {tot[0]} | {tot[1]} | {tot[2]:.0f} | {tot[3]:.0f} "
          f"| {hows_all['kept']} / {hows_all['pinned']} / {hows_all['searched']} | |")
    if tot[0]:
        print(f"\nPasses {tot[0]} -> {tot[1]} ({100 * (1 - tot[1] / tot[0]):.0f} % fewer); "
              f"CPU {tot[2]:.0f} s -> {tot[3]:.0f} s "
              f"({100 * (1 - tot[3] / max(tot[2], 1e-9)):.0f} % less).\n")


if __name__ == "__main__":
    goldens()
    panel()
    saving()

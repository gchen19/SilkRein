"""#93 (after SR-3463) — compare variant runs against base: passes, CPU, sheet hashes.

    python compare.py RUN_ROOT base skip_prior [--json out.json] [--md out.md]

A golden fixture or panel build a variant did not run (it was run only where base
ran at least one open-lanes trial in that fixture / chain) is taken from base: the
switch acts only inside ``open_lanes._next_shift``'s trial loop, so with no trial
the build is the same code path. Such rows are counted as ``same (not run)``.
"""
from __future__ import annotations

import argparse
import glob
import json
import os


def load(root: str, label: str) -> dict:
    out = {}
    for p in glob.glob(os.path.join(root, label, "golden", "*.json")):
        r = json.load(open(p))
        out[("golden", r["fixture"])] = {"passes": r["passes"], "cpu_s": r["cpu_s"],
                                         "trials": len(r["trace"]), "combo": r.get("combo"),
                                         "sch": {"sheet": r.get("sha", "ERR")},
                                         "error": r.get("error"),
                                         "golden": (r.get("golden_sheet_match"),
                                                    r.get("golden_combo_match")),
                                         "trace": r["trace"]}
    for p in glob.glob(os.path.join(root, label, "panel", "*.json")):
        r = json.load(open(p))
        for b in r["builds"]:
            out[("panel", f"{r['case']}#{b['n']}")] = {
                "passes": b["passes"], "cpu_s": b["cpu_s"], "trials": len(b["trace"]),
                "combo": b["combo"], "sch": b["sch"], "error": b.get("error"),
                "ok": b.get("ok"), "trace": b["trace"]}
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("labels", nargs="+")
    ap.add_argument("--json")
    ap.add_argument("--md")
    a = ap.parse_args()
    runs = {lb: load(a.root, lb) for lb in a.labels}
    base = runs[a.labels[0]]
    lines = []
    summary = {}
    for corpus in ("golden", "panel"):
        keys = sorted(k for k in base if k[0] == corpus)
        if not keys:
            continue
        lines.append(f"\n### {corpus}: {len(keys)} builds\n")
        lines.append("| variant | passes | Δ passes | CPU s | Δ CPU s | builds run | builds with trials"
                     " | trials | sheets changed | combos changed |")
        lines.append("|---|---|---|---|---|---|---|---|---|---|")
        for lb in a.labels:
            run = runs[lb]
            tot_p = tot_c = trials = n_tr = ran = 0
            changed, combo_changed = [], []
            for k in keys:
                row = run.get(k)
                if row is not None:
                    ran += 1
                row = row or base[k]
                tot_p += row["passes"]
                tot_c += row["cpu_s"]
                trials += row["trials"]
                n_tr += bool(row["trials"])
                if row["sch"] != base[k]["sch"]:
                    changed.append(k[1])
                if row["combo"] != base[k]["combo"]:
                    combo_changed.append(k[1])
            bp = sum(base[k]["passes"] for k in keys)
            bc = sum(base[k]["cpu_s"] for k in keys)
            summary[(corpus, lb)] = {"passes": tot_p, "cpu_s": round(tot_c, 1),
                                     "changed": changed, "combo_changed": combo_changed}
            lines.append(f"| {lb} | {tot_p} | {tot_p - bp:+d} | {tot_c:.0f} | {tot_c - bc:+.0f} | "
                         f"{ran} | {n_tr} | {trials} | {len(changed)} {changed if changed else ''} | "
                         f"{len(combo_changed)} |")
        lines.append("\nPer build with trials in any run (passes / trials):\n")
        lines.append("| build | " + " | ".join(a.labels) + " | sheet = base? |")
        lines.append("|---|" + "---|" * (len(a.labels) + 1))
        for k in keys:
            if not any((runs[lb].get(k) or {}).get("trials") for lb in a.labels):
                continue
            cells = []
            same = []
            for lb in a.labels:
                row = runs[lb].get(k) or base[k]
                cells.append(f"{row['passes']} / {row['trials']}")
                same.append("=" if row["sch"] == base[k]["sch"] else "**≠**")
            lines.append(f"| {k[1]} | " + " | ".join(cells) + " | " + " ".join(same) + " |")
    if a.labels[0] in runs:
        g = [v["golden"] for k, v in base.items() if k[0] == "golden"]
        lines.append(f"\nBase vs committed goldens: sheet match {sum(1 for s, _ in g if s)}/{len(g)}, "
                     f"combo match {sum(1 for _, c in g if c)}/{len(g)}; errors "
                     f"{[k[1] for k, v in base.items() if v.get('error') and k[0] == 'golden']}")
    text = "\n".join(lines)
    print(text)
    if a.md:
        open(a.md, "w").write(text + "\n")
    if a.json:
        json.dump({f"{c}:{lb}": v for (c, lb), v in summary.items()}, open(a.json, "w"), indent=1)


if __name__ == "__main__":
    main()

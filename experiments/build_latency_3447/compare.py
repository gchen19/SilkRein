"""SR-3447 — the SR-3260 replay again: old split, main's split, this branch's split.

    python compare.py OLD_DIR [OLD_DIR ...] -- BASE_DIR -- HEAD_DIR

``OLD_DIR`` are ``../build_latency_3260/results/run1`` / ``run2`` (8a01d3c30,
2026-12-06); ``BASE_DIR`` is ``replay.py`` on ``origin/main`` today, ``HEAD_DIR`` on
this branch. The phase groups and ``orient gate`` are ``report.py``'s, unchanged.
Per build: passes (load-free), CPU s with the load beside it, the share of CPU in
lever selection and in the orient gate, the outcome — and whether every
``.kicad_sch`` / ``.kicad_pcb`` the head build left is byte-identical to the base
build's (``replay.py`` hashes them after every build).
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                                "build_latency_3260"))
from report import ORDER, _outcome, load, orient_s, passes, split  # noqa: E402


def _pct(x: float, tot: float) -> str:
    return f"{100 * x / tot:.0f} %" if tot and x / tot >= 0.005 else "–"


def _cell(b: dict | None) -> str:
    if b is None:
        return "– | – | – | –"
    s = split(b)
    return (f"{passes(b)} | {b['load_before']:.0f}→{b['load_after']:.0f}, {b['cpu_s']:.0f} "
            f"| {_pct(s['sweep'], b['cpu_s'])} | {_pct(orient_s(b), b['cpu_s'])}")


def _totals(runs: list[dict], ids) -> tuple[float, float, float, int]:
    cpu = sw = orient = 0.0
    n_pass = 0
    for r in runs:
        for cid in ids:
            for b in r.get(cid, {}).get("builds", ()):
                cpu += b["cpu_s"]
                sw += split(b)["sweep"]
                orient += orient_s(b)
                n_pass += passes(b)
    return cpu, sw, orient, n_pass


def main() -> None:
    args = sys.argv[1:]
    i = args.index("--")
    j = args.index("--", i + 1)
    olds = [load(d) for d in args[:i]]
    base = load(args[i + 1])
    head = load(args[j + 1]) if j + 1 < len(args) else {}
    print("| case #build | SR-3260 passes | SR-3260 CPU s (run1 / run2) | SR-3260 orient "
          "| main: passes | load, CPU s | sweep | orient gate "
          "| head: passes | load, CPU s | sweep | orient gate | files head = main | outcome |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    same_all = True
    for cid in ORDER:
        if cid not in base:
            continue
        for k, b in enumerate(base[cid]["builds"]):
            o = [r[cid]["builds"][k] for r in olds if cid in r]
            h = head.get(cid, {}).get("builds", [None] * (k + 1))
            h = h[k] if k < len(h) else None
            o_or = (sum(orient_s(x) / x["cpu_s"] for x in o) / len(o)) if o else 0
            same = "–" if h is None else ("yes" if h["files"] == b["files"] else "**NO**")
            same_all &= same != "**NO**"
            print(f"| {cid} #{b['n']} | {passes(o[0]) if o else '–'} "
                  f"| {' / '.join(str(round(x['cpu_s'])) for x in o)} "
                  f"| {100 * o_or:.0f} % | {_cell(b)} | {_cell(h)} | {same} | {_outcome(b)} |")
    print()
    ids = [c for c in ORDER if c in base]
    for label, runs in (("SR-3260 (mean of run1, run2)", olds), ("main", [base]),
                        ("head", [head] if head else [])):
        if not runs:
            continue
        cpu, sw, orient, n = _totals(runs, ids)
        k = len(runs)
        print(f"- {label}: {n / k:.0f} passes, {cpu / k:.0f} CPU s; sweep "
              f"{100 * sw / cpu:.0f} %, orient gate {100 * orient / cpu:.0f} % of CPU")
    if head:
        print(f"- every head file byte-identical to main's: {same_all}")


if __name__ == "__main__":
    main()

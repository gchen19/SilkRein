"""SR-2081 — does "ratsnest crossings far above the norm" separate gross
placements from capable ones, under which normaliser, and across circuits?

usage: crossings_calibration.py [data/crossings_calibration.jsonl]

Reads the rows ``crossings_collect.py`` wrote and prints the tables
``RESULTS_CROSSINGS_2081.md`` quotes. Nothing is routed or built.

Row classes are fixed here, before any threshold is looked at:

* ``automatic`` — the poses came from ``place_board`` (arms B / B_retry / Br,
  ``E_haiku_rebuilt`` = a spec with no pose constraints, the five SR-1883 tool
  boards, and rp2040_min arm C: ``place_board`` under agent-drawn regions, its
  poses read back and locked — that arm's ``notes.md``);
* ``agent`` — an agent wrote every pose (arms A*, E*, blind / oracle / tools,
  and afe4ch arm C: "I had to hand-place everything via constraints");
* dropped: ``D`` / ``D2`` (arm A's placement again, routed differently — one
  placement is one row), the two ``A_haiku`` boards (not boards of the circuit:
  0 pads, 2 parts), and — reported apart — two ``E_haiku`` boards whose parts
  are stacked on each other (199 courtyard overlaps, pads missing), which the
  legality sections of ``check_placement`` reject before any ratsnest question.

``bad`` = unconnected + DRC errors >= 10 after routing (5 and 15 are printed as
sensitivity).
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
AUTOMATIC = {"B", "B_retry", "Br", "E_haiku_rebuilt"}
AUTOMATIC_CELLS = {("rp2040_min", "C")}
DUPLICATE = {"D", "D2"}
STACKED = {("1792/runs_r3", "afe4ch", "E_haiku"), ("1792/runs_r4", "rp2040_min", "E_haiku")}
BAD_AT = 10
NORMALISERS = {
    "per part": lambda r: r["crossings"] / r["parts"],
    "per net": lambda r: r["crossings"] / r["nets"],
    "per edge": lambda r: r["crossings"] / r["edges"],
    "per edge pair %": lambda r: 100.0 * r["crossings"] / (r["edges"] * (r["edges"] - 1) / 2),
}


def classify(r: dict) -> str:
    if "crossings" not in r or r["parts"] < 8:
        return "not a board"
    if (r["source"], r["circuit"], r["arm"]) in STACKED:
        return "stacked"
    if r["arm"] in DUPLICATE:
        return "duplicate"
    if (r["source"] == "1883/place_board" or r["arm"] in AUTOMATIC
            or (r["circuit"], r["arm"]) in AUTOMATIC_CELLS):
        return "automatic"
    return "agent"


def load(path: Path) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    for r in rows:
        r["class"] = classify(r)
        r["primary"] = (r.get("unconnected") or 0) + (r.get("drc_errors") or 0)
    return rows


def auc(pos: list[float], neg: list[float]) -> float | None:
    if not pos or not neg:
        return None
    return sum((p > n) + 0.5 * (p == n) for p in pos for n in neg) / (len(pos) * len(neg))


def midpoint(agent: list[float], auto: list[float]) -> float:
    """The rule a threshold is fitted by: geometric mean of the highest agent
    value and the lowest automatic value."""
    return math.sqrt(max(agent) * min(auto))


def main(path: Path) -> None:
    rows = load(path)
    used = [r for r in rows if r["class"] in ("agent", "automatic")]
    circuits = sorted({r["circuit"] for r in used})
    print(f"rows {len(rows)}; placements used {len(used)}: "
          + ", ".join(f"{c} {sum(r['circuit'] == c and r['class'] == 'agent' for r in used)} agent"
                      f" + {sum(r['circuit'] == c and r['class'] == 'automatic' for r in used)} automatic"
                      for c in circuits))
    print("dropped: " + ", ".join(f"{k} {sum(r['class'] == k for r in rows)}"
                                  for k in ("duplicate", "not a board", "stacked")))

    print("\n== every placement ==")
    for r in sorted(rows, key=lambda r: (r["circuit"], r["class"], r.get("crossings", 0))):
        if r["class"] == "not a board":
            continue
        vals = "  ".join(f"{f(r):6.2f}" for f in NORMALISERS.values())
        print(f"{r['circuit']:11s} {r['class']:11s} {r['source'][5:]:12s} {r['arm'][:34]:34s} "
              f"P{r['parts']:3d} N{r['nets']:3d} E{r['edges']:4d} x{r['crossings']:5d}  {vals}  "
              f"unc {r['unconnected']:3d} drc {r['drc_errors']:5d}")

    print("\n== ranges per circuit: agent [min, median, max] | automatic [min, max] ==")
    for name, f in NORMALISERS.items():
        print(name)
        meds, maxes = [], []
        for c in circuits:
            a = sorted(f(r) for r in used if r["circuit"] == c and r["class"] == "agent")
            t = sorted(f(r) for r in used if r["circuit"] == c and r["class"] == "automatic")
            med = a[len(a) // 2] if len(a) % 2 else (a[len(a) // 2 - 1] + a[len(a) // 2]) / 2
            if len(a) >= 3:
                meds.append(med)
                maxes.append(a[-1])
            print(f"  {c:11s} agent n={len(a):2d} [{a[0]:.2f}, {med:.2f}, {a[-1]:.2f}]   automatic n={len(t)} "
                  + (f"[{t[0]:.2f}, {t[-1]:.2f}]" if t else "—"))
        print(f"  spread across circuits (n>=3): agent median x{max(meds) / min(meds):.2f}, "
              f"agent max x{max(maxes) / min(maxes):.2f}")

    print("\n== separation, all circuits pooled ==")
    for name, f in NORMALISERS.items():
        a = [f(r) for r in used if r["class"] == "agent"]
        t = [f(r) for r in used if r["class"] == "automatic"]
        gross = [v for v in t if v > max(a)]
        bad = [f(r) for r in used if r["primary"] >= BAD_AT]
        good = [f(r) for r in used if r["primary"] < BAD_AT]
        print(f"{name:16s} agent max {max(a):6.2f} | automatic above every agent {len(gross)}/{len(t)}, "
              f"lowest of those {min(gross):6.2f} (gap x{min(gross) / max(a):.2f}) | "
              f"AUC automatic-vs-agent {auc(t, a):.3f} | AUC bad-vs-good {auc(bad, good):.3f}")

    print("\n== thresholds: confusion on provenance and on outcome ==")

    def confusion(label: str, f, thr: float, subset=None) -> None:
        rs = subset if subset is not None else used
        fired = [r for r in rs if f(r) > thr]
        quiet = [r for r in rs if f(r) <= thr]
        tp_o = [r for r in fired if r["primary"] >= BAD_AT]
        print(f"{label}: fires on {len(fired)}/{len(rs)} — automatic {sum(r['class'] == 'automatic' for r in fired)}"
              f"/{sum(r['class'] == 'automatic' for r in rs)}, agent {sum(r['class'] == 'agent' for r in fired)}"
              f"/{sum(r['class'] == 'agent' for r in rs)} | outcome: bad flagged {len(tp_o)}"
              f"/{sum(r['primary'] >= BAD_AT for r in rs)}, good flagged {len(fired) - len(tp_o)}"
              f"/{sum(r['primary'] < BAD_AT for r in rs)}")
        for r in fired:
            if r["primary"] < BAD_AT:
                print(f"      fired on a board that routed: {r['circuit']} {r['arm']} primary {r['primary']}")
        for r in quiet:
            if r["primary"] >= BAD_AT:
                print(f"      silent on a board that routed badly: {r['circuit']} {r['arm']} ({r['class']}) "
                      f"value {f(r):.2f} primary {r['primary']}")

    confusion("shipped: > 5.0 per part", NORMALISERS["per part"], 5.0)
    for name, f in NORMALISERS.items():
        a = [f(r) for r in used if r["class"] == "agent"]
        t = [f(r) for r in used if r["class"] == "automatic" and f(r) > max(a)]
        print(f"{name}: pooled midpoint {midpoint(a, t):.2f}")

    print("\n== holdout across circuits ==")
    print("threshold = geometric mean of (highest agent, lowest automatic above it) on the TRAINING circuits")
    with_auto = [c for c in circuits
                 if any(r["circuit"] == c and r["class"] == "automatic" for r in used)]
    folds = [([c for c in with_auto if c != held], held) for held in with_auto]
    folds += [(["rp2040_min"], c) for c in circuits if c != "rp2040_min"]
    for name, f in NORMALISERS.items():
        print(name)
        for train, held in folds:
            a = [f(r) for r in used if r["circuit"] in train and r["class"] == "agent"]
            t = [f(r) for r in used if r["circuit"] in train and r["class"] == "automatic"]
            t = [v for v in t if v > max(a)]
            thr = midpoint(a, t)
            test = [r for r in used if r["circuit"] == held]
            ag = [r for r in test if r["class"] == "agent"]
            au = [r for r in test if r["class"] == "automatic"]
            margin_a = thr / max(f(r) for r in ag)
            line = (f"  train {'+'.join(train):22s} thr {thr:6.2f} -> {held:11s} agent flagged "
                    f"{sum(f(r) > thr for r in ag)}/{len(ag)} (highest agent is x{1 / margin_a:.2f} of thr)")
            if au:
                line += (f", automatic flagged {sum(f(r) > thr for r in au)}/{len(au)} "
                         f"(lowest automatic is x{min(f(r) for r in au) / thr:.2f} of thr)")
            print(line)

    print("\n== sensitivity of 'bad' ==")
    for cut in (5, 10, 15):
        f = NORMALISERS["per part"]
        fired = [r for r in used if f(r) > 5.0]
        print(f"bad = primary >= {cut:2d}: {sum(r['primary'] >= cut for r in used)} bad; shipped rule flags "
              f"{sum(r['primary'] >= cut for r in fired)} of them and {sum(r['primary'] < cut for r in fired)} "
              f"of the {sum(r['primary'] < cut for r in used)} others")

    print("\n== within the agent class: do crossings order the outcome? ==")
    for c in circuits:
        ag = [r for r in used if r["circuit"] == c and r["class"] == "agent"]
        bad = [r["crossings"] for r in ag if r["primary"] >= BAD_AT]
        good = [r["crossings"] for r in ag if r["primary"] < BAD_AT]
        print(f"  {c:11s} agent boards {len(ag)}, bad {len(bad)}: AUC {auc(bad, good)}")
    arms = [r for r in used if r["source"] == "1883/round4"]
    xs, ys = [r["crossings"] for r in arms], [r["primary"] for r in arms]

    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        out = [0.0] * len(v)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                out[order[k]] = (i + j) / 2 + 1
            i = j + 1
        return out
    rx, ry = ranks(xs), ranks(ys)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    rho = (sum((a - mx) * (b - my) for a, b in zip(rx, ry))
           / math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry)))
    print(f"  the twelve SR-1883 agent boards (one outline, one main, one router): crossings {min(xs)}–{max(xs)}, "
          f"primary {min(ys)}–{max(ys)}, Spearman rho {rho:+.2f}")

    print("\n== the two stacked boards (rejected by legality, shown for completeness) ==")
    for r in rows:
        if r["class"] == "stacked":
            print(f"  {r['circuit']} {r['arm']}: {r['crossings']} crossings, "
                  f"{NORMALISERS['per part'](r):.2f} per part, primary {r['primary']}")
    print("\n== one placement, two pour sets (daq_node arm A vs its D2 re-route) ==")
    for r in rows:
        if r["circuit"] == "daq_node" and r["arm"] in ("A", "D2"):
            print(f"  {r['arm']:3s} excluded {r['excluded_nets']} edges {r['edges']} crossings {r['crossings']}: "
                  + "  ".join(f"{n} {f(r):.2f}" for n, f in NORMALISERS.items()))


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "data" / "crossings_calibration.jsonl")

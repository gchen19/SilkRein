"""Ratios, intervals and permutation p.  usage: analyse.py SCORES.json [ARM,ARM]

Everything is the second arm against the first; `mcp,cli` unless named."""
import json
import math
import random
import sys
from collections import defaultdict
from pathlib import Path

from tasks import NEW

ROWS = json.loads(Path(sys.argv[1]).read_text())
ARMS = tuple(sys.argv[2].split(",")) if len(sys.argv) > 2 else ("mcp", "cli")
BASE, OTHER = ARMS
N = 4000


def mean(x):
    return sum(x) / len(x)


def cells(rows, key):
    out = defaultdict(lambda: {a: [] for a in ARMS})
    for r in rows:
        out[r["model"], r["task"]][r["arm"]].append(r[key])
    return list(out.values())


def effect(cs, ratio):
    """Every task and model weighs the same."""
    if ratio:
        return math.exp(mean([mean([math.log(max(v, 1e-6)) for v in c[OTHER]])
                              - mean([math.log(max(v, 1e-6)) for v in c[BASE]]) for c in cs]))
    return mean([mean(c[OTHER]) - mean(c[BASE]) for c in cs])


def report(name, rows, rng):
    print(f"\n{name}: {len(rows)} runs")
    for key, ratio in (("score", False), ("wall_s", True), ("model_s", True), ("cost", True),
                       ("turns", True)):
        cs = cells(rows, key)
        est, null = effect(cs, ratio), 1.0 if ratio else 0.0
        boot = sorted(effect([{a: rng.choices(c[a], k=len(c[a])) for a in ARMS} for c in cs], ratio)
                      for _ in range(N))
        size = (lambda x: abs(math.log(x))) if ratio else abs
        hits = 0
        for _ in range(N):
            shuffled = []
            for c in cs:
                pool = c[BASE] + c[OTHER]
                rng.shuffle(pool)
                shuffled.append({BASE: pool[:len(c[BASE])], OTHER: pool[len(c[BASE]):]})
            hits += size(effect(shuffled, ratio)) >= size(est) - 1e-12
        by = {a: mean([r[key] for r in rows if r["arm"] == a]) for a in ARMS}
        print(f"  {key:8} {BASE} {by[BASE]:8.3f}  {OTHER} {by[OTHER]:8.3f}  "
              f"{'ratio' if ratio else 'diff '} {est:6.3f}  "
              f"[{boot[int(.025 * N)]:.3f}, {boot[int(.975 * N)]:.3f}]  "
              f"p {(hits + 1) / (N + 1):.4f}  (none = {null:g})")


rng = random.Random(875)
report("all", ROWS, rng)
for model in sorted({r["model"] for r in ROWS}):
    report(f"model {model}", [r for r in ROWS if r["model"] == model], rng)
report("new tasks", [r for r in ROWS if r["task"] in NEW], rng)
report("old tasks", [r for r in ROWS if r["task"] not in NEW], rng)

print(f"\ntask, model: score {BASE} {OTHER} | wall s {BASE} {OTHER} | USD {BASE} {OTHER}")
for model, task in sorted({(r["model"], r["task"]) for r in ROWS}):
    pick = {a: [r for r in ROWS if (r["model"], r["task"], r["arm"]) == (model, task, a)] for a in ARMS}
    print(f"  {task:8} {model:7}", *(" ".join(f"{mean([r[k] for r in pick[a]]):7.3f}" for a in ARMS) + " |"
                                     for k in ("score", "wall_s", "cost")))
print("\nread-only runs that changed a design file / lost a report; runs not ended normally")
for a in ARMS:
    x = [r for r in ROWS if r["arm"] == a]
    print(f"  {a}: {sum(r['design_changed'] for r in x)} / {sum(r['reports_lost'] for r in x)}; "
          f"{sum(r['ended'] != 'success' for r in x)} of {len(x)}")
print(f"\ntotal {sum(r['cost'] for r in ROWS):.2f} USD")

# Looked at after the runs, not planned: a run that never called SilkRein cannot be changed by its replies.
used = defaultdict(list)
for r in ROWS:
    used[r["model"], r["task"]].append(r["tool_calls"] > 0)
EVERY = [r for r in ROWS if all(used[r["model"], r["task"]])]
report("cells where all six runs called SilkRein", EVERY, rng)
for model in sorted({r["model"] for r in EVERY}):
    report(f"  of these, model {model}", [r for r in EVERY if r["model"] == model], rng)
report("the other cells", [r for r in ROWS if not all(used[r["model"], r["task"]])], rng)
report("cells where no run did", [r for r in ROWS if not any(used[r["model"], r["task"]])], rng)
print("\nmodel, arm: runs that called SilkRein | per such run: calls, characters returned | opened a full-result file")
for model in sorted({r["model"] for r in ROWS}):
    for a in ARMS:
        x = [r for r in ROWS if (r["model"], r["arm"]) == (model, a)]
        y = [r for r in x if r["tool_calls"]]
        print(f"  {model:6} {a:6} {len(y)} of {len(x)} | {mean([r['tool_calls'] for r in y]):5.1f} "
              f"{mean([r['tool_chars'] for r in y]):8.0f} | {sum(r['full_opened'] > 0 for r in y)}")

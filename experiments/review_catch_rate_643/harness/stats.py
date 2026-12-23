"""The pre-registered statistics: paired bootstrap by board, verdict, power (#643).

``catches`` is ``{board: {defect: {arm: 0 or 1}}}``. The primary effect is
silkrein's catch rate minus the BETTER of the other two arms. The better arm is
chosen again inside every resample, so the interval pays for that choice.
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

ARMS = ("bare", "silkrein", "happy")
MIN_EFFECT = 0.20
MAX_EXTRA_FALSE = 0.5
N_BOOT = 10_000
SEED = 643


def rates(boards: list[dict]) -> dict[str, float]:
    n = sum(len(b) for b in boards)
    return {a: sum(d[a] for b in boards for d in b.values()) / n for a in ARMS} if n else dict.fromkeys(ARMS, 0.0)


def effect(boards: list[dict]) -> float:
    r = rates(boards)
    return r["silkrein"] - max(r["bare"], r["happy"])


def bootstrap(catches: dict, n: int = N_BOOT, seed: int = SEED) -> tuple[float, float]:
    boards, rng = [b for b in catches.values() if b], random.Random(seed)
    xs = sorted(effect(rng.choices(boards, k=len(boards))) for _ in range(n))
    return xs[int(0.025 * n)], xs[int(0.975 * n) - 1]


def verdict(catches: dict, false_per_clean: dict[str, float]) -> dict:
    """The decision rule of PREREGISTRATION.md for one set of defects."""
    boards = list(catches.values())
    r, e, (lo, hi) = rates(boards), effect(boards), bootstrap(catches)
    # Against the better arm on catches; on a tie, the one with fewer false alarms.
    best = max(("bare", "happy"), key=lambda a: (r[a], -false_per_clean[a]))
    extra = false_per_clean["silkrein"] - false_per_clean[best]
    ok = e >= MIN_EFFECT - 1e-9 and lo > 0 and extra <= MAX_EXTRA_FALSE + 1e-9
    return {"rates": r, "comparator": best, "effect": e, "ci95": [lo, hi],
            "extra_false_per_clean_board": extra, "holds": ok}


def decide(catches_all: dict, catches_calc: dict, false_per_clean: dict[str, float]) -> dict:
    full, calc = verdict(catches_all, false_per_clean), verdict(catches_calc, false_per_clean)
    label = "SUPPORTED" if full["holds"] else (
        "NARROW (exploratory)" if calc["holds"] else "NOT SUPPORTED")
    return {"verdict": label, "all": full, "calculation_half": calc}


def power(true: dict[str, float], boards: int = 8, defects: int = 4, sims: int = 400,
          board_sd: float = 0.15, seed: int = 1) -> float:
    """Chance the catch rule holds when the arms' true rates are ``true``.

    Each board shifts all arms by a shared normal amount; each defect has one
    difficulty shared by the arms, so outcomes are paired the way real ones are.
    """
    rng, hits = random.Random(seed), 0
    for _ in range(sims):
        c = {}
        for b in range(boards):
            shift = rng.gauss(0, board_sd)
            c[b] = {}
            for d in range(defects):
                shared, u = rng.random() < 0.5, rng.random()
                c[b][d] = {a: int((u if shared else rng.random()) < true[a] + shift) for a in ARMS}
        if effect(list(c.values())) >= MIN_EFFECT - 1e-9 and bootstrap(c, 400, rng.random())[0] > 0:
            hits += 1
    return hits / sims


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--power", action="store_true")
    ap.add_argument("scores", nargs="?", type=Path, help="scores.json from grade.py")
    a = ap.parse_args()
    if a.power:
        print("| bare | happy | silkrein | chance the catch rule holds |\n|---|---|---|---|")
        for base, other in ((0.3, 0.3), (0.5, 0.5), (0.3, 0.5)):
            for gain in (0.0, 0.1, 0.2, 0.3, 0.4):
                t = {"bare": base, "happy": other, "silkrein": max(base, other) + gain}
                print(f"| {base:.0%} | {other:.0%} | {t['silkrein']:.0%} | {power(t):.0%} |", flush=True)
        return
    s = json.loads(a.scores.read_text())
    print(json.dumps(decide(s["catches_all"], s["catches_calc"], s["false_per_clean"]), indent=1))


if __name__ == "__main__":
    main()

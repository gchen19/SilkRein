"""How many faults x repeats show a gain? A simulation for the development set (#643).

    python harness/dev_power.py

THE PAID LOOP CANNOT JUDGE ONE NEW CHECK ON THE WHOLE SET. One check fixes one or two faults, not
the 60 % of all faults that a gain of 30 points means at a baseline of 50 %. On the
whole set that shows in 11 to 21 % of runs, against 8 or 9 % when nothing changed (first table). So:

- one new check: ``tool_replay.py``, free. It says whether the check flags the fault at all.
- then, do agents use it: the few faults that it should flag, 4 or more repeats. Even then a real
  effect on half of 4 faults shows only about every second time, and a false alarm in 14 %.
- 16 faults x 2 repeats: only for a large change, such as whether the tools get used at all (second table).

Each fault has its own bare catch rate, drawn from a Beta distribution with the baseline as its
mean and ``KAPPA`` = a + b: 2 is flat at a baseline of 50 %, so some faults are nearly always caught and
some nearly never. The mean gain is the same in both shapes: ``even`` closes the same share of every fault's gap,
``focused`` fixes that share of the faults completely and leaves the others alone (43, 60 or 100 %
of all faults for +30 at a baseline of 30, 50 or 70 %). A gain shows when the one-sided 90 % bootstrap bound over faults (``dev_report.low_bound``)
is above zero. Faults of one board are treated as independent. A gain above 100 % minus the baseline cannot exist.
"""
from __future__ import annotations

import numpy as np

SIMS, BOOT, KAPPA = 4000, 1000, 2.0
BASES, GAINS, SIZES, REPEATS = (0.30, 0.50, 0.70, 0.85), (0.30, 0.40), (8, 12, 16, 22), (1, 2, 3, 4)
#: (faults fixed, faults in the set, repeats)
FEW = ((1, 22, 1), (2, 22, 2), (2, 16, 2), (4, 16, 2), (1, 4, 4), (2, 4, 4), (2, 4, 6), (2, 2, 4), (4, 4, 4))


def drawn(rng: np.random.Generator, base: float, n: int) -> np.ndarray:
    return rng.beta(KAPPA * base, KAPPA * (1 - base), (SIMS, n))


def chance(rng: np.random.Generator, base: float, gain: float, n: int, reps: int, focused: bool) -> float:
    """Share of simulated sets of ``n`` faults whose bound is above zero."""
    p = drawn(rng, base, n)
    share = min(1.0, gain / (1 - base))
    return shown(rng, p, rng.random(p.shape) < share if focused else share, reps)


def shown(rng: np.random.Generator, p: np.ndarray, helped: np.ndarray | float, reps: int) -> float:
    """``helped`` is the share of each fault's gap that is closed."""
    n, q = p.shape[1], p + (1 - p) * helped
    diff = (rng.binomial(reps, np.clip(q, 0, 1)) - rng.binomial(reps, p)) / reps
    weights = rng.multinomial(n, np.full(n, 1 / n), BOOT) / n
    low = np.partition(diff @ weights.T, BOOT // 10, axis=1)[:, BOOT // 10]
    return float((low > 1e-9).mean())


def row(rng: np.random.Generator, base: float, gain: float, reps: int) -> str:
    cells = [[chance(rng, base, gain, n, reps, f) for f in (False, True)] for n in SIZES]
    return f"| {base:.0%} | {gain:+.0%} | {reps} | " + " | ".join(f"{a:.0%} / {b:.0%}" for a, b in cells) + " |"


def few(rng: np.random.Generator) -> None:
    """Exactly ``fixed`` of ``n`` faults are always caught now, and the rest do not change."""
    print("chance that a few fixed faults show, bare 50 %\n| faults fixed | of | repeats | shows | with none fixed |\n" + "|---" * 5 + "|")
    for fixed, n, reps in FEW:
        p = drawn(rng, 0.5, n)
        got = [shown(rng, p, np.arange(n) < k, reps) for k in (fixed, 0)]
        print(f"| {fixed} | {n} | {reps} | {got[0]:.0%} | {got[1]:.0%} |")
    print("One new check fixes 1 or 2 faults: measure it with tool_replay.py, not with the paid loop on the whole set.\n")


def main() -> None:
    rng = np.random.default_rng(643)
    few(rng)
    print("chance that a large gain shows, even / focused, by number of faults")
    print("| bare | gain | repeats | " + " | ".join(map(str, SIZES)) + " |\n" + "|---" * (3 + len(SIZES)) + "|")
    for gain in (*GAINS, 0.15, 0.0):
        for base in BASES:
            if base + gain > 1 + 1e-9 or (gain == 0.15 and base != 0.85):
                continue
            for reps in REPEATS:
                print(row(rng, base, gain, reps), flush=True)
    print("gain +0 % is the false alarm rate. +30 % at 85 % and +40 % at 70 or 85 % cannot exist; "
          "+15 % at 85 % is all there is.")


if __name__ == "__main__":
    main()

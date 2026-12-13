"""SR-2547 — shared pieces of the second engineer ballot: where a judged side's board lives, how a
pre-registered pair finds its judge ballots, and the exact binomial interval.

A pair in `pairs.json` names its two sides by the arm names of the committed judge key it was
drawn from (`A` / `E7`, `x` / `y`, `ref` / `E6_fable`, `clean` / `defect`), so a judge's LEFT /
RIGHT translates to a side without a second mapping. Ballots are looked up by (fixture, arms),
never by pair id, so a re-judge under another seed (SR-2559) is read by pointing the scorer at it.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
AB = REPO / "experiments/authoring_ab_1792"
PLANTED = REPO / "experiments/judge_planted_defects_2542"
NATURAL_BALLOTS = AB / "judging/stimulus_2541"          # pairs/<set>/key.json, ballots/<set>/{std,mir}
PLANTED_BALLOTS = PLANTED / "judging/stack_v1"          # <board>/{key.json,std,mir}
FIRST_ANCHOR = (AB / "judging/r4_api/anchor_human", f"{AB / 'judging/r4_api/run_a'}+{AB / 'judging/r4_api/d1_m'}")
JUDGES = {"j1": "opus", "j2": "sonnet", "j3": "fable"}
sys.path.insert(0, str(AB / "harness"))


def arm_dir(circuit: str, arm: str, caller: str) -> str:
    """Repo-relative project dir of one graded arm (judging/stimulus_2541/judge_pipeline.sh)."""
    if arm == "A":      # daq_node's A is one build shared by every caller
        if circuit == "daq_node":
            return f"experiments/authoring_ab_1792/runs_r3/{circuit}/A"
        return (f"experiments/authoring_ab_1792/runs/{circuit}/A" if caller == "fable"
                else f"experiments/authoring_ab_1792/runs_r3/{circuit}/A_{caller}")
    return f"experiments/authoring_ab_1792/{ {'E7': 'runs_r7', 'E6': 'runs_r6', 'E5': 'runs_r5'}[arm]}/{circuit}/E_{caller}"


def natural_sides(set_name: str, fixture: str) -> dict:
    """{arm name in the set's key: (round arm, caller)} for one stimulus_2541 fixture."""
    circuit, _, rest = fixture.partition("__")
    if set_name == "r7_primary_pcb":
        return {"A": ("A", rest), "E7": ("E7", rest)}
    if set_name == "r7_secondary_pcb":
        return {"E6": ("E6", rest), "E7": ("E7", rest)}
    if set_name == "xcaller_pcb":
        arm, a, b = rest.split("~")
        return {"x": (arm, a), "y": (arm, b)}
    if set_name == "r6_daq_fable":
        other = rest.split("_")[0]
        return {"ref": (other, "fable"), "E6_fable": ("E6", "fable")}
    raise KeyError(set_name)


def eval_summary(rel: str) -> dict:
    """The committed fab verdict of an arm: DRC errors, unconnected items, netlist exactness."""
    s = json.loads((REPO / rel / "eval_summary.json").read_text())
    return {"drc_errors": s["drc_errors"], "unconnected": s["unconnected"], "netlist_exact": s["netlist_exact"]}


def fab_clean(s: dict) -> bool:
    return s["drc_errors"] == 0 and s["unconnected"] == 0 and s.get("netlist_exact", True)


def find_pid(key: dict, fixture: str, arms) -> str | None:
    """The non-control pair of `fixture` whose two sides are `arms`, in a compose_pairs key."""
    hits = [p for p, k in sorted(key.items())
            if k["fixture"] == fixture and not k["control"] and {k["left"], k["right"]} == set(arms)]
    return hits[0] if len(hits) == 1 else None


def judge_root(judge: dict, natural: Path, planted: Path):
    """(key.json path, 'std+mir' run spec) for a pair's `judge` record."""
    kind, _, name = judge["set"].partition("/")
    if kind == "planted":
        return planted / name / "key.json", f"{planted / name / 'std'}+{planted / name / 'mir'}"
    return natural / "pairs" / name / "key.json", f"{natural / 'ballots' / name / 'std'}+{natural / 'ballots' / name / 'mir'}"


_CACHE: dict = {}


def judge_votes(pair: dict, natural: Path = NATURAL_BALLOTS, planted: Path = PLANTED_BALLOTS) -> dict | None:
    """{'panel': side, 'opus': side, ...} with side = one of the pair's arm names or 'TIE';
    None when the pair has no judge ballots under these roots. Both orders: a judge whose two
    ballots disagree is a TIE; the panel is >= 2 judges, else TIE (judge-schematic skill)."""
    from analyze_designs import judge_vote, load_design, panel_vote
    if not pair.get("judge"):
        return None
    key_f, spec = judge_root(pair["judge"], Path(natural), Path(planted))
    if not key_f.exists():
        return None
    if spec not in _CACHE:
        _CACHE[spec] = (json.loads(key_f.read_text()), load_design(spec)[0])
    key, ballots = _CACHE[spec]
    pid = find_pid(key, pair["judge"]["fixture"], pair["sides"])
    if pid is None or not ballots or any(pid not in ballots[j] for j in ballots):
        return None
    side = {"LEFT": key[pid]["left"], "RIGHT": key[pid]["right"], "TIE": "TIE"}
    out = {"panel": side[panel_vote(ballots, pid)]}
    for j in sorted(ballots):
        out[JUDGES.get(j, j)] = side[judge_vote(ballots, j, pid)]
    out["ballots"] = {JUDGES.get(j, j): [side[v] for _, v in ballots[j][pid]] for j in sorted(ballots)}
    return out


def clopper_pearson(k: int, n: int, conf: float = 0.95) -> tuple:
    """Exact two-sided binomial interval for k successes of n (bisection on the binomial CDF)."""
    if n == 0:
        return (0.0, 1.0)

    def cdf(x, p):          # P(X <= x)
        return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(x + 1))

    def solve(f):           # f is decreasing in p; the p with f(p) = 0
        lo, hi = 0.0, 1.0
        for _ in range(60):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if f(mid) > 0 else (lo, mid)
        return (lo + hi) / 2
    a = (1 - conf) / 2
    low = 0.0 if k == 0 else solve(lambda p: a - (1 - cdf(k - 1, p)))      # P(X >= k | p) = a
    high = 1.0 if k == n else solve(lambda p: cdf(k, p) - a)               # P(X <= k | p) = a
    return (low, high)


def rate(k: int, n: int) -> str:
    if n == 0:
        return "0/0"
    lo, hi = clopper_pearson(k, n)
    return f"{k}/{n} = {k / n:.2f} [{lo:.2f}, {hi:.2f}]"

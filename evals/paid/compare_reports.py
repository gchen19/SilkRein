#!/usr/bin/env python
"""The keep rule of the description hill-climb (SR-3181): compare two tool-selection reports.

``BEFORE`` is the report on the current descriptions, ``AFTER`` the report with
a proposed rewrite applied. Both are graded on the cases they share, each
case's side taken from ``case_split.split_of`` (never from the report), and:

    keep  iff  held-out passes(after) >= held-out passes(before)
          and  train passes(after)    >  train passes(before)

i.e. the rewrite fixed something it was shown, and paid for it with nothing it
was not shown. Per-profile held-out counts and every flipped case are printed
too: the gate is the overall count, but a profile that lost a held-out case is
worth a look before committing. A flip marked ``resampled`` is a case the AFTER
run re-asked (its request changed); a flip on a response read from the cache
cannot be caused by the rewrite.

    python3 evals/paid/compare_reports.py BEFORE.json AFTER.json [--json OUT]

Exit 0 keep, 1 reject, 2 not comparable (different model or surface, a partial
report, a report run on one side of the split only, or no shared train or no
shared held-out case). Stdlib only.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from case_split import split_of  # noqa: E402


class NotComparableError(ValueError):
    """The two reports cannot be compared case for case."""


def _tally(rows: list[dict]) -> dict:
    by_profile: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in rows:
        by_profile[r["profile"]][0] += r["outcome"] == "pass"
        by_profile[r["profile"]][1] += 1
    return {"passed": sum(p for p, _ in by_profile.values()), "n": len(rows),
            "by_profile": {k: {"passed": p, "n": n} for k, (p, n) in sorted(by_profile.items())}}


def compare(before: dict, after: dict) -> dict:
    for key in ("model", "surface"):
        if before.get(key) != after.get(key):
            msg = f"{key} differs: {before.get(key)!r} vs {after.get(key)!r}"
            raise NotComparableError(msg)
    if before.get("partial") or after.get("partial"):
        msg = "a partial report (stopped at --max-usd) is not a fair comparison"
        raise NotComparableError(msg)
    # A report written before SR-3181 has no ``split`` key and covered every case.
    for name, rep in (("before", before), ("after", after)):
        if rep.get("split", "all") != "all":
            msg = (f"{name} was run with --split {rep['split']}; the keep rule needs "
                   "both sides, so run both reports with --split all")
            raise NotComparableError(msg)
    b = {r["id"]: r for r in before.get("results", [])}
    a = {r["id"]: r for r in after.get("results", [])}
    shared = sorted(b.keys() & a.keys())
    if not shared:
        msg = "the reports share no case"
        raise NotComparableError(msg)
    sides: dict[str, dict] = {}
    for side in ("train", "heldout"):
        ids = [i for i in shared if split_of(i) == side]
        tb, ta = _tally([b[i] for i in ids]), _tally([a[i] for i in ids])
        flips = [{"id": i, "profile": a[i]["profile"],
                  "before": b[i]["picked"] or b[i]["outcome"],
                  "after": a[i]["picked"] or a[i]["outcome"],
                  "now": a[i]["outcome"], "resampled": not a[i].get("cached", False)}
                 for i in ids if (b[i]["outcome"] == "pass") != (a[i]["outcome"] == "pass")]
        sides[side] = {"before": tb, "after": ta, "delta": ta["passed"] - tb["passed"],
                       "flips": flips}
    # Without this, a train-only overlap makes held-out 0/0 -> 0/0, delta 0, and
    # the gate passes having compared no held-out case at all.
    for side in ("train", "heldout"):
        if not sides[side]["before"]["n"]:
            msg = f"the reports share no {side} case"
            raise NotComparableError(msg)
    held_ok = sides["heldout"]["delta"] >= 0
    train_up = sides["train"]["delta"] > 0
    reasons = []
    if not train_up:
        reasons.append(f"train did not improve ({sides['train']['delta']:+d})")
    if not held_ok:
        reasons.append(f"held-out fell ({sides['heldout']['delta']:+d})")
    profiles_down = sorted(
        p for p, v in sides["heldout"]["after"]["by_profile"].items()
        if v["passed"] < sides["heldout"]["before"]["by_profile"][p]["passed"])
    return {"keep": held_ok and train_up, "reasons": reasons, "shared": len(shared),
            "only_before": sorted(b.keys() - a.keys()),
            "only_after": sorted(a.keys() - b.keys()),
            "heldout_profiles_down": profiles_down, **sides}


def render(res: dict) -> str:
    lines = [f"{'KEEP' if res['keep'] else 'REJECT'} on {res['shared']} shared cases"
             + (f": {'; '.join(res['reasons'])}" if res["reasons"] else "")]
    for side in ("train", "heldout"):
        s = res[side]
        lines.append(f"  {side:<8} {s['before']['passed']}/{s['before']['n']} -> "
                     f"{s['after']['passed']}/{s['after']['n']} ({s['delta']:+d})")
        if side == "heldout":
            lines += [f"    {p:<10} {v['passed']}/{v['n']} -> "
                      f"{s['after']['by_profile'][p]['passed']}/{v['n']}"
                      for p, v in s["before"]["by_profile"].items()]
        lines += [f"    {'+' if f['now'] == 'pass' else '-'} {f['id']}: {f['before']} -> "
                  f"{f['after']}{' (resampled)' if f['resampled'] else ''}"
                  for f in s["flips"]]
    if res["heldout_profiles_down"]:
        lines.append(f"  held-out fell in: {', '.join(res['heldout_profiles_down'])}")
    if res["only_before"] or res["only_after"]:
        lines.append(f"  not compared: only before {res['only_before']}, "
                     f"only after {res['only_after']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("before", type=Path)
    ap.add_argument("after", type=Path)
    ap.add_argument("--json", type=Path, default=None, help="also write the result here")
    a = ap.parse_args(argv)
    try:
        res = compare(json.loads(a.before.read_text()), json.loads(a.after.read_text()))
    except NotComparableError as e:
        print(f"not comparable: {e}")
        return 2
    print(render(res))
    if a.json:
        a.json.write_text(json.dumps(res, indent=2))
    return 0 if res["keep"] else 1


if __name__ == "__main__":
    sys.exit(main())

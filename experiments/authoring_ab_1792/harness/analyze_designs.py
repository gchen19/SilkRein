"""SR-2108 — score judge DESIGNS on the same pairs with the same metrics, so designs compare directly.

usage: analyze_designs.py [--verdicts judging/r4/verdicts.json] [--insession judging/r4]
                          [--reasons] NAME=RUN[+RUN...][:j1,j3] ...

A design is one or more runs (dirs holding batch*/<judge>.json as judge_api.py writes them, or the
in-session layout) and optionally the judges it keeps. Every ballot is put in the ORIGINAL frame
(a judge named *_mirrored saw <pair>_m.png; its LEFT/RIGHT is flipped here), then:

  judge vote  = the strict plurality of that judge's ballots across the design's runs, else TIE
                (both orders: agree or TIE; x3: 2-of-3 or TIE; one run: the ballot itself);
  panel vote  = >= 2 judges agree, else TIE (the analyzers' rule); a one-judge panel is that judge.

Metrics per design, all over the SAME pairs (the intersection every design judged):
  1. majority agreement with every other design (test-retest when two designs are replicates);
  2. control false preferences, per judge and for the panel (controls = pairs absent from verdicts);
  3. position consistency, per judge: of the pairs it saw in both orientations, how many agree;
  4. agreement with the in-session panel (reported, not ground truth);
  5. gate effect: finals vs verdicts.json (the recorded veto kept) and the 14 gate cells;
  6. $ per pair from the runs' api_run.json (a run with no log is priced "n/a").
"""
import argparse
import collections
import glob
import itertools
import json
import os
import re
from pathlib import Path

FLIP = {"LEFT": "RIGHT", "RIGHT": "LEFT", "TIE": "TIE"}
NOT_BALLOTS = ("api_run", "api_state", "manifest", "key", "forfeits", "verdicts", "arms", "metrics")
JITTER_WORDS = re.compile(r"compact|tight|spacing|spread|smaller|larger|scale|shrunk|size|dens", re.I)


def ballot_files(run):
    for b in sorted(glob.glob(f"{run}/batch*")) or [run]:
        d = f"{b}/judges" if os.path.isdir(f"{b}/judges") else b
        for f in sorted(glob.glob(f"{d}/*.json")):
            stem = Path(f).stem
            if "." in stem or stem in NOT_BALLOTS:
                continue
            yield stem, f


def load_design(spec):
    """{judge: {pair: [(orientation, vote in the original frame), ...]}}, reasons, runs."""
    runs, _, keep = spec.partition(":")
    keep = set(keep.split(",")) if keep else None
    ballots = collections.defaultdict(lambda: collections.defaultdict(list))
    reasons = collections.defaultdict(dict)
    for run in runs.split("+"):
        for stem, f in ballot_files(run):
            mirrored = stem.endswith("_mirrored")
            judge = stem.removesuffix("_mirrored")
            if keep and judge not in keep:
                continue
            for pid, vote in json.loads(Path(f).read_text()).items():
                ballots[judge][pid].append(("m" if mirrored else "o", FLIP[vote] if mirrored else vote))
            rf = f[:-5] + ".reasons.json"
            if os.path.exists(rf):
                for pid, why in json.loads(Path(rf).read_text()).items():
                    reasons[judge].setdefault(pid, []).append(("m" if mirrored else "o", why))
    return ballots, reasons, runs.split("+")


def plurality(votes):
    c = collections.Counter(votes).most_common()
    if not c or (len(c) > 1 and c[0][1] == c[1][1]):
        return "TIE"
    return c[0][0]


def judge_vote(ballots, judge, pid):
    return plurality([v for _, v in ballots[judge].get(pid, [])])


def panel_vote(ballots, pid):
    votes = [judge_vote(ballots, j, pid) for j in ballots]
    if len(votes) == 1:
        return votes[0]
    top, n = collections.Counter(votes).most_common(1)[0]
    return top if n >= 2 else "TIE"


def usd_per_pair(runs, pairs, judges):
    """Only the kept judges' ballots are priced (a :j1 design is one third of its run's bill)."""
    total, n = 0.0, 0
    for run in runs:
        for f in glob.glob(f"{run}/**/api_run.json", recursive=True):
            log = json.loads(Path(f).read_text())
            for b in log["ballots"]:
                # a context ballot covers a whole batch ("pairs"); an absolute ballot is one SIDE of a pair
                judged = set(b["pairs"]) if "pairs" in b else {b["pair"]}
                if judged & pairs and b["judge"].replace("_mirrored", "") in judges:
                    total += b["usd"]
                    n += 1
    return (total, total / len(pairs)) if n else None


def gate_cells(rows):
    """The 14 round-4 gate cells: E4 vs the same capable caller's A (fable = no suffix)."""
    def caller(arm):
        return arm.split("_", 1)[1] if "_" in arm else "fable"
    cells = []
    for r in rows:
        arms = {r["left"], r["right"]}
        e4 = next((a for a in arms if a.split("_")[0] == "E4"), None)
        a_ = next((a for a in arms if a.split("_")[0] == "A"), None)
        if e4 and a_ and caller(e4) == caller(a_) and caller(e4) != "haiku":
            cells.append((r["pair"], e4, a_))
    return cells


def finals(ballots, rows):
    out = {}
    for r in rows:
        side = {"LEFT": r["left"], "RIGHT": r["right"], "TIE": "TIE"}
        out[r["pair"]] = r["veto"] or side[panel_vote(ballots, r["pair"])]
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--verdicts", default="judging/r4/verdicts.json")
    ap.add_argument("--insession", default="judging/r4")
    ap.add_argument("--reasons", action="store_true", help="print every non-TIE control ballot's reason")
    ap.add_argument("--unstable", action="store_true", help="list pairs whose panel vote differs across designs")
    ap.add_argument("designs", nargs="+", metavar="NAME=RUN[+RUN][:judges]")
    a = ap.parse_args(argv)

    rows = json.loads(Path(a.verdicts).read_text()) if a.verdicts else []
    by_pair = {r["pair"]: r for r in rows}
    designs = {}
    for item in a.designs:
        name, spec = item.split("=", 1)
        designs[name] = load_design(spec)
    insession = load_design(a.insession)[0] if a.insession else None
    pairs = sorted(set.intersection(*(set.intersection(*(set(b[j]) for j in b)) for b, _, _ in designs.values())))
    controls = [p for p in pairs if p not in by_pair]
    scored = [p for p in pairs if p in by_pair]
    cells = gate_cells([by_pair[p] for p in scored])
    print(f"{len(pairs)} pairs judged by every design ({len(scored)} scored, {len(controls)} controls); "
          f"{len(cells)} gate cells")

    # 1. majority agreement between designs
    pv = {n: {p: panel_vote(b, p) for p in pairs} for n, (b, _, _) in designs.items()}
    print("\n## 1. panel-vote agreement between designs (of %d)" % len(pairs))
    names = list(designs)
    print("| | " + " | ".join(names) + " |")
    print("|---|" + "---|" * len(names))
    for x in names:
        cells_ = []
        for y in names:
            if x == y:
                cells_.append("—")
            else:
                same = sum(pv[x][p] == pv[y][p] for p in pairs)
                flips = sum({pv[x][p], pv[y][p]} == {"LEFT", "RIGHT"} for p in pairs)
                cells_.append(f"{same} ({flips} flips)")
        print(f"| {x} | " + " | ".join(cells_) + " |")

    # 2-6 per design
    print("\n## 2-6. per design")
    print("| design | judges | ballots/pair | control false prefs per judge | panel false prefs (of %d) | "
          "position consistency per judge | vs in-session (of %d) | TIEs | finals changed (of %d) | "
          "gate E>=A (of %d) | $ total | $/pair |" % (len(controls), len(pairs), len(scored), len(cells)))
    print("|---|" + "---|" * 11)
    recorded_gate = sum(by_pair[p]["final"] != a_ for p, e4, a_ in cells)
    for name, (b, reasons, runs) in designs.items():
        judges = sorted(b)
        bpp = "/".join(str(round(sum(len(b[j][p]) for p in pairs) / len(pairs), 1)) for j in judges)
        fp = "/".join(str(sum(judge_vote(b, j, p) != "TIE" for p in controls)) for j in judges)
        pfp = sum(pv[name][p] != "TIE" for p in controls)
        pos = []
        for j in judges:
            both = [p for p in pairs if {o for o, _ in b[j][p]} == {"o", "m"}]
            if not both:
                pos.append("n/a")
                continue
            same = sum(plurality([v for o, v in b[j][p] if o == "o"]) == plurality([v for o, v in b[j][p] if o == "m"])
                       for p in both)
            pos.append(f"{same}/{len(both)}")
        vs = sum(pv[name][p] == panel_vote(insession, p) for p in pairs) if insession else "n/a"
        ties = sum(pv[name][p] == "TIE" for p in scored)
        fin = finals(b, [by_pair[p] for p in scored])
        changed = sum(fin[p] != by_pair[p]["final"] for p in scored)
        gate = sum(fin[p] != a_ for p, e4, a_ in cells)
        cost = usd_per_pair(runs, set(pairs), set(judges))
        cost_s = f"${cost[0]:.2f} | ${cost[1]:.3f}" if cost else "n/a | n/a"
        print(f"| {name} | {','.join(judges)} | {bpp} | {fp} | {pfp} | {'/'.join(pos)} | {vs} | {ties} | "
              f"{changed} | {gate} | {cost_s} |")
    print(f"\nrecorded verdicts: gate {recorded_gate} of {len(cells)}; in-session panel vs itself n/a")

    if a.unstable:
        print("\n## unstable pairs (panel vote differs across designs)")
        for p in pairs:
            votes = {n: pv[n][p] for n in names}
            if len(set(votes.values())) > 1:
                r = by_pair.get(p)
                tag = f"{r['circuit']} {r['modality']} {r['left']} vs {r['right']}" if r else "CONTROL"
                print(f"- {p} [{tag}]: " + ", ".join(f"{n}={v}" for n, v in votes.items()))

    if a.reasons:
        print("\n## non-TIE control ballots and their reasons (J = jitter-like wording)")
        for name, (b, reasons, _) in designs.items():
            for j in sorted(b):
                for p in controls:
                    for (o, v), (_, why) in zip(b[j][p], reasons[j].get(p, [("", "")] * len(b[j][p]))):
                        if v != "TIE":
                            print(f"- {name} {j}{'(m)' if o == 'm' else ''} {p} {v}"
                                  f"{' J' if JITTER_WORDS.search(why) else ''}: {why[:160]}")


if __name__ == "__main__":
    main()

"""SR-2082 — agreement between judge panels that saw the SAME ballots (e.g. in-session vs API, or
two API runs for the test-retest rate).

usage: compare_judges.py [--verdicts judging/<round>/verdicts.json] NAME=DIR NAME=DIR [...]
Each DIR holds batch*/judges/{j1,j2_mirrored,j3}.json, or batch*/{j1,...}.json as committed under
judging/<round>/. Needs no key: ballots are compared as LEFT/RIGHT/TIE on the image each judge
saw, and the panel majority after un-mirroring j2 (>= 2 of 3, else TIE — the analyzers' rule).

With --verdicts (the analyzer's committed output for the FIRST panel), also reports what each
other panel would have decided: per non-control pair, final = the recorded fab-legal veto, else
that panel's majority. Pairs absent from verdicts.json are the controls (a TIE is the right
answer); their false preferences are counted per judge.
"""
import collections
import glob
import itertools
import json
import os
import sys
from pathlib import Path

JUDGES = ("j1", "j2_mirrored", "j3")
FLIP = {"LEFT": "RIGHT", "RIGHT": "LEFT", "TIE": "TIE"}


def load(root):
    """{judge: {pair: vote}} over every batch under root."""
    votes = collections.defaultdict(dict)
    for b in sorted(glob.glob(f"{root}/batch*")):
        d = f"{b}/judges" if os.path.isdir(f"{b}/judges") else b
        for j in JUDGES:
            votes[j].update(json.loads(Path(f"{d}/{j}.json").read_text()))
    return votes


def majority(votes, pid):
    seen = [FLIP[votes[j][pid]] if j.endswith("_mirrored") else votes[j][pid] for j in JUDGES]
    top, n = collections.Counter(seen).most_common(1)[0]
    return top if n >= 2 else "TIE"


def against_verdicts(panels, pairs, rows):
    by_pair = {r["pair"]: r for r in rows}
    controls = [p for p in pairs if p not in by_pair]
    print(f"\ncontrols ({len(controls)} pairs) — false preferences j1/j2/j3: " + ", ".join(
        f"{n} " + "/".join(str(sum(v[j][p] != "TIE" for p in controls)) for j in JUDGES)
        for n, v in panels.items()))
    for name, votes in list(panels.items())[1:]:
        moved, flipped = [], []
        for p, r in sorted(by_pair.items()):
            if p not in votes["j1"]:
                continue
            side = {"LEFT": r["left"], "RIGHT": r["right"], "TIE": "TIE"}
            new = r["veto"] or side[majority(votes, p)]
            if new != r["final"]:
                (flipped if "TIE" not in (new, r["final"]) else moved).append(
                    f"{p} {r['circuit']} {r['modality']} {r['left']} vs {r['right']}: "
                    f"{r['final']} -> {new}")
        print(f"\n{name}: {len(moved) + len(flipped)} of {len(by_pair)} finals differ from the"
              f" recorded verdicts ({len(flipped)} winner flips, {len(moved)} to/from TIE)")
        for line in flipped + moved:
            print(f"- {line}")


def main(argv):
    rows = None
    if argv and argv[0] == "--verdicts":
        rows, argv = json.loads(Path(argv[1]).read_text()), argv[2:]
    panels = {name: load(root) for name, root in (a.split("=", 1) for a in argv)}
    pairs = sorted(set.intersection(*(set(v["j1"]) for v in panels.values())))
    print(f"{len(pairs)} pairs judged by every panel")
    print("| panels | j1 | j2_mirrored | j3 | panel majority | majority flips (L<->R) |")
    print("|---|---|---|---|---|---|")
    for a, b in itertools.combinations(panels, 2):
        cells = [f"{sum(panels[a][j][p] == panels[b][j][p] for p in pairs)}/{len(pairs)}"
                 for j in JUDGES]
        ma, mb = ({p: majority(panels[n], p) for p in pairs} for n in (a, b))
        same = sum(ma[p] == mb[p] for p in pairs)
        flips = [p for p in pairs if {ma[p], mb[p]} == {"LEFT", "RIGHT"}]
        print(f"| {a} vs {b} | {' | '.join(cells)} | {same}/{len(pairs)} | {len(flips)}"
              f"{' (' + ', '.join(flips) + ')' if flips else ''} |")
    print("\nTIE share per panel: " + ", ".join(
        f"{n} " + "/".join(str(sum(v[j][p] == 'TIE' for p in pairs)) for j in JUDGES)
        for n, v in panels.items()) + f" (j1/j2/j3 of {len(pairs)})")
    if rows is not None:
        against_verdicts(panels, pairs, rows)


if __name__ == "__main__":
    main(sys.argv[1:])

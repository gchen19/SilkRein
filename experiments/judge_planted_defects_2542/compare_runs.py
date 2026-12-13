"""SR-2803 — two judged runs of the planted set side by side, per variant and per judge.

usage: compare_runs.py <judging/RUN_A> <judging/RUN_B> [--boards daq_node ...]

Reads each run's committed `reasons_coded.json` + `detection.json` (written by `planted.py report
--reasons --json`) and every `api_run.json`. Prints, as markdown: detected ballots per variant and
judge with the panel verdict, the per-judge totals of the outer- and inner-layer cells, order
consistency, the controls, and the measured $ per pair per judge. No API, no key.json.
"""
import argparse
import collections
import json
from pathlib import Path

JUDGES = {"j1": "Opus", "j2": "Sonnet", "j3": "Fable"}
INNER = {"gnd_pour_removed__all", "gnd_cut_usb__slot", "signal_on_plane__4_tracks"}   # on daq_node: In1


def load(run: Path):
    det = json.loads((run / "detection.json").read_text())
    coded = json.loads((run / "reasons_coded.json").read_text())
    usd = collections.defaultdict(lambda: collections.defaultdict(lambda: [0, 0.0, 0, 0]))   # board, judge
    for f in sorted(run.glob("*/*/batch1/api_run.json")):
        for b in json.loads(f.read_text())["ballots"]:
            if b["failure"]:
                continue
            c = usd[f.parts[-4]][b["judge"].removesuffix("_mirrored")]
            c[0] += 1; c[1] += b["usd"]; c[2] += b["input_tokens"]; c[3] += b["output_tokens"]
    return det, coded, usd


def cell(coded, key, judge):
    """(detected, ballots) of one judge on one variant; None when the judge has not both orders."""
    bs = [b for bid, b in coded.get(key, {}).get("ballots", {}).items() if bid.split("/")[0] == judge]
    return (sum(b["category"] == "detected" for b in bs), len(bs)) if len(bs) == 2 else None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("a"); ap.add_argument("b")
    ap.add_argument("--boards", nargs="*")
    a = ap.parse_args(argv)
    runs = [(Path(p).name, *load(Path(p))) for p in (a.a, a.b)]
    keys = [k for k in runs[1][2] if not a.boards or k.split("/")[0] in a.boards]
    head = " | ".join(f"{n}: {' / '.join(JUDGES.values())} (panel)" for n, *_ in runs)
    print(f"| board | variant | {head} |\n|---|---|---|---|")
    tot = collections.defaultdict(lambda: collections.defaultdict(lambda: [0, 0]))   # (run, group) -> judge
    panels = collections.defaultdict(collections.Counter)
    for key in keys:
        board, vid = key.split("/")
        group = (board, "inner" if board == "daq_node" and vid in INNER else "outer")
        cols = []
        for n, det, coded, _ in runs:
            row = next((r for r in det["rows"] if r["board"] == board and r["id"] == vid), None)
            if row is None:
                cols.append("not judged"); continue
            cs = [cell(coded, key, j) for j in JUDGES]
            for j, c in zip(JUDGES, cs):
                if c:
                    tot[(n, group)][j][0] += c[0]; tot[(n, group)][j][1] += c[1]
            panels[(n, group)][row["panel"]] += 1
            cols.append(" / ".join("-" if c is None else str(c[0]) for c in cs) + f" ({row['panel'].lower()})")
        print(f"| {board} | {vid} | " + " | ".join(cols) + " |")
    print()
    print("| run | board, cell | detected: " + " / ".join(JUDGES.values()) + " | all | panel clean / tie / defect |\n|---|---|---|---|---|")
    for (n, group), per in tot.items():
        d, t = sum(v[0] for v in per.values()), sum(v[1] for v in per.values())
        p = panels[(n, group)]
        print(f"| {n} | {group[0]}, {group[1]} layer | " + " / ".join(f"{per[j][0]}/{per[j][1]}" if per[j][1] else "-" for j in JUDGES)
              + f" | {d}/{t} | {p['clean']} / {p['TIE']} / {p['defect']} |")
    print()
    print("| run | board | planted pairs | order-consistent: " + " / ".join(JUDGES.values()) + " | controls | panel false prefs | per-judge both-order prefs | single ballots off TIE |\n|---|---|---|---|---|---|---|---|")
    for n, det, _, _ in runs:
        for board in sorted({r["board"] for r in det["rows"]} | {c["board"] for c in det["controls"]}):
            if a.boards and board not in a.boards:
                continue
            rows = [r for r in det["rows"] if r["board"] == board]
            cs = [c for c in det["controls"] if c["board"] == board]
            oc = " / ".join(f"{sum(len(r['ballots'].get(j, '')) == 2 and len(set(r['ballots'][j])) == 1 for r in rows)}"
                            f" of {sum(len(r['ballots'].get(j, '')) == 2 for r in rows)}" for j in JUDGES)
            off = sum(ch != "T" for c in cs for b in c["per_judge_ballots"].values() for ch in b)
            nb = sum(len(b) for c in cs for b in c["per_judge_ballots"].values())
            pj = " / ".join(str(sum(c["per_judge"].get(j, "TIE") != "TIE" for c in cs)) for j in JUDGES)
            print(f"| {n} | {board} | {len(rows)} | {oc} | {len(cs)} | {sum(c['panel'] != 'TIE' for c in cs)} | {pj} | {off} of {nb} |")
    print()
    print("| run | board | judge | ballots | input tok / ballot | output tok / ballot | $ / ballot | $ / pair, both orders |\n|---|---|---|---|---|---|---|---|")
    for n, _, _, usd in runs:
        for board, per in sorted(usd.items()):
            if a.boards and board not in a.boards:
                continue
            for j in JUDGES:
                if j in per:
                    k, u, i, o = per[j]
                    print(f"| {n} | {board} | {JUDGES[j]} | {k} | {i / k:.0f} | {o / k:.0f} | {u / k:.4f} | {2 * u / k:.4f} |")
            print(f"| {n} | {board} | all three | | | | | {sum(2 * per[j][1] / per[j][0] for j in JUDGES if j in per):.4f} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

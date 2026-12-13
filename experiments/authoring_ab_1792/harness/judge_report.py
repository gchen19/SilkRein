"""SR-2108 — unseal a compose_pairs.py batch set and report what the judges decided, per fixture.

usage: judge_report.py <pairs_root> [--runs DIR ...] [--head NAME]
<pairs_root> holds key.json and batch*/; each --runs DIR holds batch*/<judge>.json from judge_api.py
(default: <pairs_root>'s own batch*/judges/). Several runs of the same panel are pooled per judge, so
a x3 protocol shows its vote split. Ballots are put in the original frame (a *_mirrored judge saw
<pair>_m.png), each judge's vote is the strict plurality of its ballots (else TIE), the panel vote is
>= 2 judges agreeing (else TIE). Prints: the tally for --head (wins / ties / losses), the control
false preferences per judge, and one line per pair with every judge's ballots. Exit 1 when a control
drew a panel preference (the panel is not to be trusted on this batch), else 0.

SR-3584: a pair compose_pairs.py kept out of the batches because its difference is below the salience
floor (key.json `below_salience`) has no ballots by design; it is tallied as a TIE and listed as
"below salience" with its score, and the headline says how many of the ties are those.

SR-3180: when the runs hold judge_api.py --targeted answers (<judge>.targeted.json), each targeted field
(crystal, connector) is tallied on its own over the PCB pairs, by exactly the holistic rules: mirrored
ballots flipped into the original frame, the judge vote a strict plurality, the panel >= 2 judges, and a
panel preference on an identical control fails the batch (exit 1) just as a holistic one does.
"""
import argparse
import collections
import glob
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from analyze_designs import FLIP, load_design, judge_vote, panel_vote  # noqa: E402

TARGETED_FIELDS = ("crystal", "connector")     # judge_api.TARGETED_FIELDS (not imported: it needs pcb_stimulus)


def load_targeted(runs):
    """({field: {judge: {pair: [(orientation, vote in the original frame), ...]}}}, {field: reasons}) from
    the <judge>.targeted.json files, found where load_design finds the holistic ones."""
    ballots = {f: collections.defaultdict(lambda: collections.defaultdict(list)) for f in TARGETED_FIELDS}
    reasons = {f: collections.defaultdict(dict) for f in TARGETED_FIELDS}
    for run in runs:
        for b in sorted(glob.glob(f"{run}/batch*")) or [run]:
            d = f"{b}/judges" if os.path.isdir(f"{b}/judges") else b
            for f in sorted(glob.glob(f"{d}/*.targeted.json")):
                stem = os.path.basename(f).removesuffix(".targeted.json")
                mirrored = stem.endswith("_mirrored")
                judge, o = stem.removesuffix("_mirrored"), "m" if mirrored else "o"
                why = json.loads(Path(f[:-5] + ".reasons.json").read_text()) if os.path.exists(
                    f[:-5] + ".reasons.json") else {}
                for pid, fields in json.loads(Path(f).read_text()).items():
                    for field in TARGETED_FIELDS:
                        vote = fields.get(field)
                        if vote in FLIP:
                            ballots[field][judge][pid].append((o, FLIP[vote] if mirrored else vote))
                            reasons[field][judge].setdefault(pid, []).append((o, why.get(pid, {}).get(field, "")))
    return ballots, reasons


def report_targeted(key, judges, head, base, runs):
    """Print each targeted field's tally; returns the number of fields whose controls drew a panel
    preference (each fails the batch, as the holistic rule does)."""
    tb, treasons = load_targeted(runs)
    if not any(tb[f] for f in TARGETED_FIELDS):
        return 0
    failed = 0
    pcb = {p: k for p, k in sorted(key.items()) if k.get("modality", "pcb") == "pcb"}
    for field in TARGETED_FIELDS:
        tally, control_fp, panel_fp, lines = collections.Counter(), collections.Counter(), 0, []
        for pid, k in pcb.items():
            if any(pid not in tb[field].get(j, {}) for j in judges):
                lines.append(f"- {pid} {k['fixture']}: MISSING {field} ballots")
                continue
            side = {"LEFT": k["left"], "RIGHT": k["right"], "TIE": "TIE"}
            pv = side[panel_vote({j: tb[field][j] for j in judges}, pid)]
            per = " ".join(f"{j}=" + "".join(v[0] for _, v in tb[field][j][pid]) for j in judges)
            if k["control"]:
                for j in judges:
                    control_fp[j] += judge_vote(tb[field], j, pid) != "TIE"
                panel_fp += pv != "TIE"
                lines.append(f"- {pid} {k['fixture']} CONTROL: panel {pv} [{per}]")
            else:
                tally["win" if pv == head else "tie" if pv == "TIE" else "loss"] += 1
                why = next((r for _, r in treasons[field][judges[0]].get(pid, [])), "")
                lines.append(f"- {pid} {k['fixture']} {k['left']} vs {k['right']}: panel {pv} [{per}] — {why[:140]}")
        n_ctrl = sum(k["control"] for k in pcb.values())
        print(f"\ntargeted {field}: {head} wins {tally['win']}, ties {tally['tie']}, {base} wins {tally['loss']} "
              f"(of {sum(tally.values())} scored PCB pairs)")
        print(f"targeted {field} controls ({n_ctrl}): panel false preferences {panel_fp}; per judge "
              + ", ".join(f"{j} {control_fp[j]}" for j in judges))
        print("\n".join(lines))
        failed += panel_fp > 0
    return failed


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("pairs_root")
    ap.add_argument("--runs", nargs="*", help="judge output roots (default: the batches' own judges/ dirs)")
    ap.add_argument("--head", help="the arm whose tally to headline (default: the second arm in the key)")
    a = ap.parse_args(argv)
    key = json.loads(Path(a.pairs_root, "key.json").read_text())
    runs = a.runs or [a.pairs_root]
    judged = {p: k for p, k in key.items() if not k.get("below_salience")}
    ballots, reasons, _ = load_design("+".join(runs)) if judged else ({}, {}, None)
    judges = sorted(ballots)
    if judged and not judges:
        raise SystemExit(f"no ballots under {runs}")
    arms = sorted({k["left"] for k in key.values()} | {k["right"] for k in key.values()})
    head = a.head or arms[-1]
    base = next((x for x in arms if x != head), head)

    tally = collections.Counter()
    control_fp = collections.Counter()
    panel_control_fp = 0
    lines = []
    n_below = 0
    for pid, k in sorted(key.items()):
        if k.get("below_salience"):
            n_below += 1
            tally["tie"] += 1
            sal = k.get("salience", {})
            lines.append(f"- {pid} {k['fixture']} {k['left']} vs {k['right']}: below salience — TIE, not judged "
                         f"(score {sal.get('score')} < floor {k.get('salience_floor')})")
            continue
        if any(pid not in ballots[j] for j in judges):
            lines.append(f"- {pid} {k['fixture']}: MISSING ballots")
            continue
        side = {"LEFT": k["left"], "RIGHT": k["right"], "TIE": "TIE"}
        pv = side[panel_vote(ballots, pid)]
        per = " ".join(f"{j}=" + "".join(v[0] for _, v in ballots[j][pid]) for j in judges)
        if k["control"]:
            for j in judges:
                control_fp[j] += judge_vote(ballots, j, pid) != "TIE"
            panel_control_fp += pv != "TIE"
            lines.append(f"- {pid} {k['fixture']} CONTROL: panel {pv} [{per}]")
        else:
            tally["win" if pv == head else "tie" if pv == "TIE" else "loss"] += 1
            why = next((r for _, r in reasons[judges[0]].get(pid, [])), "")
            lines.append(f"- {pid} {k['fixture']} {k['left']} vs {k['right']}: panel {pv} [{per}] — {why[:140]}")
    n_ctrl = sum(k["control"] for k in key.values())
    per = len(next(iter(ballots[judges[0]].values()))) if judges else 0
    print(f"{head} vs {base}: {head} wins {tally['win']}, ties {tally['tie']}, {base} wins {tally['loss']} "
          f"(of {sum(tally.values())} scored pairs; judges {', '.join(judges) or 'none'}, "
          f"{per} ballots per judge per pair)")
    if n_below:
        print(f"below the salience floor: {n_below} of the ties were not judged (SR-3584)")
    print(f"controls ({n_ctrl}): panel false preferences {panel_control_fp}; per judge "
          + ", ".join(f"{j} {control_fp[j]}" for j in judges))
    print("\n".join(lines))
    targeted_failed = report_targeted(judged, judges, head, base, runs) if judges else 0
    return 1 if panel_control_fp or targeted_failed else 0


if __name__ == "__main__":
    sys.exit(main())

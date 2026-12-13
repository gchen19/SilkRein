"""SR-2540 — the same PCB pairs judged under two stimuli: which panel verdicts moved.

usage: compare_stimulus.py --old ROOT:RUN[+RUN...]:NAMING [...] --new ROOT:RUN[+RUN...]:NAMING [...]

ROOT holds a compose_pairs.py key.json; the RUNs hold batch*/<judge>.json (judge_api.py). A pair is
matched across the two sides by (circuit, the two arms), whatever set, seed or pair id it had, so the
old and the new sets need not be cut the same way. NAMING says how a set spells an arm, given the
fixture name `<circuit>__<tag>` (or `<circuit>`) and the key's arm name:

    arm_tag   fixture daq_node__fable, arms A / E7        -> A_fable, E7_fable
    tag_arm   fixture daq_node__E7, arms fable / opus     -> E7_fable, E7_opus
    set=E7    fixture daq_node, arms fable / opus         -> E7_fable, E7_opus
    ref_tag   fixture daq_node__A_fable, arms E6_fable / ref  -> E6_fable, A_fable (`ref` = the tag)
    xy        fixture daq_node__E7~fable~opus, arms x / y     -> E7_fable, E7_opus

Votes are the analyzers' (analyze_designs.py): a judge's vote is its two orders agreeing, else TIE;
the panel is >= 2 judges, else TIE. Prints a markdown table of the pairs both sides judged, the moved
count by kind (to TIE / from TIE / opposite), and each side's control false preferences. Exit 1 when
a control on the NEW side drew a panel preference.
"""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from analyze_designs import load_design, judge_vote, panel_vote  # noqa: E402


def arm_name(naming, arm, tag):
    if naming == "arm_tag":
        return f"{arm}_{tag}"
    if naming == "tag_arm":
        return f"{tag}_{arm}"
    if naming == "ref_tag":
        return tag if arm == "ref" else arm
    if naming == "xy":
        which, first, second = tag.split("~")
        return f"{which}_{first if arm == 'x' else second}"
    if naming.startswith("set="):
        return f"{naming[4:]}_{arm}"
    raise SystemExit(f"unknown naming {naming!r}")


def short_names(left, right):
    """What tells the two arms apart, for the ballot strings: A / E7, or fable / opus."""
    parts = [left.split("_"), right.split("_")]
    differ = [i for i in range(min(map(len, parts))) if parts[0][i] != parts[1][i]] or [0]
    return {"LEFT": parts[0][differ[0]], "RIGHT": parts[1][differ[0]], "TIE": "T"}


def load_side(specs):
    """({(circuit, arm pair): row}, [control rows]) over every ROOT:RUNS:NAMING of one side."""
    pairs, controls = {}, []
    for spec in specs:
        root, runs, naming = spec.rsplit(":", 2)
        key = json.loads(Path(root, "key.json").read_text())
        ballots, reasons, _ = load_design(runs)
        judges = sorted(ballots)
        for pid, k in sorted(key.items()):
            if any(pid not in ballots[j] for j in judges) or not judges:
                continue
            circuit, _, tag = k["fixture"].partition("__")
            left, right = (arm_name(naming, k[s], tag) for s in ("left", "right"))
            side = {"LEFT": left, "RIGHT": right, "TIE": "TIE"}
            short = short_names(left, right)
            row = {"set": Path(root).name, "pid": pid, "circuit": circuit,
                   "panel": side[panel_vote(ballots, pid)],
                   "judges": {j: side[judge_vote(ballots, j, pid)] for j in judges},
                   "ballots": " ".join(f"{j}=" + "/".join(short[v]
                                                         for _, v in ballots[j][pid]) for j in judges),
                   "reason": next((r for _, r in reasons[judges[0]].get(pid, [])), "")}
            if k["control"]:
                controls.append(row)
            else:
                pairs[(circuit, frozenset((left, right)))] = row
    return pairs, controls


def control_line(name, controls):
    judges = sorted({j for c in controls for j in c["judges"]})
    per = ", ".join(f"{j} {sum(c['judges'][j] != 'TIE' for c in controls)}" for j in judges)
    panel = sum(c["panel"] != "TIE" for c in controls)
    return panel, f"{name} controls ({len(controls)}): panel false preferences {panel}; per judge {per}"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--old", nargs="+", required=True, metavar="ROOT:RUNS:NAMING")
    ap.add_argument("--new", nargs="+", required=True, metavar="ROOT:RUNS:NAMING")
    a = ap.parse_args(argv)
    old, old_ctrl = load_side(a.old)
    new, new_ctrl = load_side(a.new)
    moved = {"same": 0, "to TIE": 0, "from TIE": 0, "opposite": 0}
    print("| new set | circuit | arms | old panel [ballots] | new panel [ballots] | moved |")
    print("|---|---|---|---|---|---|")
    for ident in sorted(new, key=lambda i: (new[i]["set"], i[0], sorted(i[1]))):
        if ident not in old:
            continue
        o, n = old[ident], new[ident]
        kind = ("same" if o["panel"] == n["panel"] else "to TIE" if n["panel"] == "TIE"
                else "from TIE" if o["panel"] == "TIE" else "opposite")
        moved[kind] += 1
        print(f"| {n['set']} | {ident[0]} | {' vs '.join(sorted(ident[1]))} | {o['panel']} [{o['ballots']}] "
              f"| {n['panel']} [{n['ballots']}] | {'' if kind == 'same' else kind} |")
    total = sum(moved.values())
    print(f"\n{total} pairs judged under both stimuli: {moved['same']} same, {total - moved['same']} moved "
          f"({moved['to TIE']} to TIE, {moved['from TIE']} from TIE, {moved['opposite']} opposite)")
    unmatched = sorted(f"{i[0]} {' vs '.join(sorted(i[1]))}" for i in new if i not in old)
    if unmatched:
        print("new pairs with no old verdict: " + "; ".join(unmatched))
    print(control_line("old", old_ctrl)[1])
    bad, line = control_line("new", new_ctrl)
    print(line)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

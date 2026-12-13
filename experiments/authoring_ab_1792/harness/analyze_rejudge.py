"""SR-2131 — rounds 1-3 of SR-1792 re-judged under D1 (three judges, both orders): what the new instrument says
about the ballots the in-session panel cast, pair by pair and per matchup.

usage: analyze_rejudge.py ROUND [ROUND ...]        (main | d2 | r3 | r3_supp; from experiments/authoring_ab_1792)

Per round, reads judging/<round>/{verdicts.json, ballots} (in-session) and judging/<round>_api/{d1_std,d1_mir}
(D1) plus judging/<round>_api/{ctrl_std,ctrl_mir} (pixel-identical controls). Every ballot is put in the
original frame by analyze_designs.load_design. Prints, per round:
  1. in-session panel vs D1 panel on the real pairs: agree / TIE on one side / flips;
  2. per judge, in-session ballot vs D1 vote (same model, same pair);
  3. D1 per-judge position consistency and control false preferences (jittered and identical);
  4. finals: the recorded final (veto kept) vs the D1 final, and every pair that changed;
  5. matchups: for each (modality, arm pair) the recorded winner and the D1 winner, with the vote split;
  6. $ for the round.
"""

import glob
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import analyze_designs as A

JUDGE_MODEL = {"j1": "opus", "j2": "sonnet", "j3": "fable"}


def usd(runs):
    t = 0.0
    for r in runs:
        for f in glob.glob(f"{r}/**/api_run.json", recursive=True):
            t += sum(b["usd"] for b in json.loads(Path(f).read_text())["ballots"])
    return t


def side_arm(row, vote):
    return {"LEFT": row["left"], "RIGHT": row["right"], "TIE": "TIE"}[vote]


def analyze(rnd):
    base = f"judging/{rnd}"
    rows = json.loads(Path(base, "verdicts.json").read_text())
    key = json.loads(Path(base, "key.json").read_text())
    by_pair = {r["pair"]: r for r in rows}
    ins, _, _ = A.load_design(base)
    d1, _, _ = A.load_design(f"{base}_api/d1_std+{base}_api/d1_mir")
    ctrl, _, _ = A.load_design(f"{base}_api/ctrl_std+{base}_api/ctrl_mir")
    real = [p for p in sorted(key) if not key[p]["control"]]
    jit = [p for p in sorted(key) if key[p]["control"]]
    pairs_d1 = set.intersection(*(set(d1[j]) for j in d1))
    missing = [p for p in real + jit if p not in pairs_d1]
    print(
        f"\n# round `{rnd}`: {len(real)} real pairs, {len(jit)} jittered controls, "
        f"{len(set.intersection(*(set(ctrl[j]) for j in ctrl))) if ctrl else 0} identical controls"
        + (f"; D1 MISSING {missing}" if missing else "")
    )

    # 1. panel vs panel
    agree = flips = ties = 0
    for p in real:
        a, b = A.panel_vote(ins, p), A.panel_vote(d1, p)
        if a == b:
            agree += 1
        elif "TIE" in (a, b):
            ties += 1
        else:
            flips += 1
    print(f"\n## 1. in-session panel vs D1 panel (of {len(real)} real pairs)")
    print(
        f"agree {agree}, one side TIE {ties}, flips {flips}; "
        f"in-session TIEs {sum(A.panel_vote(ins, p) == 'TIE' for p in real)}, D1 TIEs {sum(A.panel_vote(d1, p) == 'TIE' for p in real)}"
    )

    # 2. per judge
    print("\n## 2. per judge: in-session ballot vs D1 both-orders vote (same model)")
    print("| judge | agree | one side TIE | flips | D1 TIEs |\n|---|---|---|---|---|")
    for j in ("j1", "j2", "j3"):
        if j not in ins or j not in d1:
            continue
        ag = ti = fl = 0
        for p in real:
            a, b = A.judge_vote(ins, j, p), A.judge_vote(d1, j, p)
            if a == b:
                ag += 1
            elif "TIE" in (a, b):
                ti += 1
            else:
                fl += 1
        print(
            f"| {j} {JUDGE_MODEL[j]} | {ag} | {ti} | {fl} | {sum(A.judge_vote(d1, j, p) == 'TIE' for p in real)} |"
        )

    # 3. D1 position consistency + controls
    print(
        "\n## 3. D1 per judge: position consistency (both orders agree) and control false preferences"
    )
    print(
        "| judge | consistent | jittered ctrl false prefs | identical ctrl false prefs |\n|---|---|---|---|"
    )
    for j in ("j1", "j2", "j3"):
        both = [p for p in real + jit if len(d1[j].get(p, [])) == 2]
        cons = sum(d1[j][p][0][1] == d1[j][p][1][1] for p in both)
        fj = sum(1 for p in jit for _, v in d1[j].get(p, []) if v != "TIE")
        fi = sum(1 for p in ctrl.get(j, {}) for _, v in ctrl[j][p] if v != "TIE")
        nj = sum(len(d1[j].get(p, [])) for p in jit)
        ni = sum(len(v) for v in ctrl.get(j, {}).values())
        print(
            f"| {j} {JUDGE_MODEL[j]} | {cons}/{len(both)} | {fj}/{nj} ballots | {fi}/{ni} ballots |"
        )
    pj = sum(A.panel_vote(d1, p) != "TIE" for p in jit)
    pi = sum(A.panel_vote(ctrl, p) != "TIE" for p in ctrl["j1"]) if ctrl else 0
    print(
        f"panel false preferences: jittered {pj}/{len(jit)}, identical {pi}/{len(ctrl['j1']) if ctrl else 0}"
    )

    # 4. finals
    changed = []
    d1_final = {}
    for p in real:
        r = by_pair[p]
        veto = r.get("veto") or r.get("fab_veto_winner")
        d1_final[p] = veto or side_arm(r, A.panel_vote(d1, p))
        if d1_final[p] != r["final"]:
            changed.append(p)
    print(f"\n## 4. finals (veto kept): {len(changed)} of {len(real)} changed")
    for p in changed:
        r = by_pair[p]
        split = "/".join(
            side_arm(r, A.judge_vote(d1, j, p)) for j in ("j1", "j2", "j3")
        )
        print(
            f"- {p} [{r['circuit']} {r['modality']} {r['left']} vs {r['right']}]: recorded {r['final']} -> D1 {d1_final[p]} (opus/sonnet/fable {split})"
        )

    # 5. matchups
    print(
        "\n## 5. matchups: recorded final -> D1 final (vote split opus/sonnet/fable as arms)"
    )
    print(
        "| circuit | modality | pair | recorded | D1 | split |\n|---|---|---|---|---|---|"
    )
    for p in real:
        r = by_pair[p]
        split = "/".join(
            side_arm(r, A.judge_vote(d1, j, p)) for j in ("j1", "j2", "j3")
        )
        mark = "" if d1_final[p] == r["final"] else " **"
        print(
            f"| {r['circuit']} | {r['modality']} | {' vs '.join(sorted((r['left'], r['right'])))} | {r['final']} | {d1_final[p]}{mark} | {split} |"
        )

    # 6. cost
    print(
        f"\n## 6. cost: D1 ${usd([f'{base}_api/d1_std', f'{base}_api/d1_mir']):.2f}, "
        f"identical controls ${usd([f'{base}_api/ctrl_std', f'{base}_api/ctrl_mir']):.2f}"
    )
    return {
        "round": rnd,
        "real": len(real),
        "agree": agree,
        "ties": ties,
        "flips": flips,
        "changed": len(changed),
    }


def main(argv=None):
    rounds = (argv or sys.argv[1:]) or ["main", "d2", "r3", "r3_supp"]
    summary = [analyze(r) for r in rounds]
    print(
        "\n# summary\n| round | real pairs | panel agree | one TIE | flips | finals changed |\n|---|---|---|---|---|---|"
    )
    for s in summary:
        print(
            f"| {s['round']} | {s['real']} | {s['agree']} | {s['ties']} | {s['flips']} | {s['changed']} |"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())

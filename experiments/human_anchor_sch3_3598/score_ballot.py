"""SR-3598 — score the defect-kind salience ballot, then unseal the judge.

usage (repo root): kicad_mcp/.venv/bin/python experiments/human_anchor_sch3_3598/score_ballot.py [--answers FILE]

Reads the answers file the page downloaded, maps A/B back to clean/defect through sealed/key.json and
prints what PREREGISTRATION.md names, in its order:
  1. controls (a preference on an identical pair is a false preference; > 1 voids the ballot);
  2. per kind: the human picked the clean side / TIE / the defect side, detection share = clean picks / n,
     and the pre-registered flag against the kind's current tier;
  3. salience vs detection, REPORTED ONLY: every pair's changed_frac and whether the human detected it,
     and the detection rate above and below the SR-3584 floor;
  4. reasons, per kind;
  5. the sealed Opus judge (STORE/sealed/judge/verdicts.json, both orders, written before any answer
     existed): its verdict per pair and per kind next to the human's. Read only here, after the answers.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
STORE = Path.home() / "silkroute-eval-data/sch_ballot3_3598"
DEFAULT_ANSWERS = STORE / "kit/answers/sch_ballot3_answers.json"
JUDGE = STORE / "sealed/judge/verdicts.json"
DOWN = {"lethal", "hard"}


def current_tier(pairs: list) -> str:
    """KIND_TIER's tier for the kind; a kind outside the tier map takes the scorer's (diagnose) tier."""
    p = pairs[0]
    return p["floor_tier"] or f"untiered ({max((q['scorer_tier'] for q in pairs), key=['cosmetic', 'soft', 'hard', 'lethal'].index)} in diagnose)"


def flag(tier: str, share: float) -> str:
    t = tier.split(" ")[0]
    if t in DOWN and share <= 1 / 3:
        return "RE-TIER DOWN"
    if t not in DOWN and share >= 2 / 3:
        return "RE-TIER UP"
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--answers", default=str(DEFAULT_ANSWERS))
    ap.add_argument("--no-judge", action="store_true", help="do not unseal the judge")
    a = ap.parse_args()
    doc = json.loads((HERE / "pairs.json").read_text())
    key = json.loads((HERE / "sealed/key.json").read_text())
    ans = json.loads(Path(a.answers).read_text())
    if ans.get("ballot_id") != doc["ballot_id"]:
        raise SystemExit(f"answers are for ballot {ans.get('ballot_id')!r}, not {doc['ballot_id']!r}")
    by_id = {p["id"]: p for p in doc["pairs"]}
    judge = {} if a.no_judge or not JUDGE.exists() else json.loads(JUDGE.read_text())["pairs"]
    rows, missing = [], []
    for pid, k in key.items():
        a_ = ans["answers"].get(pid)
        if not a_:
            missing.append(pid)
            continue
        p = by_id[k["pair"]]
        human = "TIE" if a_["vote"] == "TIE" else k[a_["vote"]]
        if p["class"] == "control":
            human = "TIE" if human == "TIE" else "pref"
        rows.append({"pid": pid, "p": p, "human": human, "reason": a_.get("reason", ""), "s": a_.get("seconds", 0),
                     "judge": judge.get(p["id"], {}).get("verdict", "-")})
    print(f"{len(rows)} of {len(key)} answered" + (f"; missing {missing}" if missing else ""))

    ctl = [r for r in rows if r["p"]["class"] == "control"]
    fp = sum(r["human"] != "TIE" for r in ctl)
    print(f"\n## 1. controls\n\n{len(ctl) - fp} of {len(ctl)} TIE; {fp} false preference(s) -> "
          f"ballot {'VALID' if fp <= 1 else 'VOID (more than one control preferred)'}")

    dfx = [r for r in rows if r["p"]["class"] == "defect"]
    kinds = {}
    for r in dfx:
        kinds.setdefault(r["p"]["kind"], []).append(r)
    print("\n## 2. per kind (human)\n")
    print("| kind | current tier | n | clean / TIE / defect | detection | flag | changed_frac | judge clean / TIE / defect |")
    print("|---|---|---|---|---|---|---|---|")
    for kind, rs in kinds.items():
        tier = current_tier([r["p"] for r in rs])
        c = {v: sum(r["human"] == v for r in rs) for v in ("clean", "TIE", "defect")}
        j = {v: sum(r["judge"] == v for r in rs) for v in ("clean", "TIE", "defect")}
        share = c["clean"] / len(rs)
        fr = sorted(r["p"]["salience"]["changed_frac"] for r in rs)
        print(f"| {kind} | {tier} | {len(rs)} | {c['clean']} / {c['TIE']} / {c['defect']} | {share:.2f} | "
              f"{flag(tier, share)} | {fr[0]:.3f}–{fr[-1]:.3f} | "
              + (f"{j['clean']} / {j['TIE']} / {j['defect']}" if judge else "sealed") + " |")
    tot = {v: sum(r["human"] == v for r in dfx) for v in ("clean", "TIE", "defect")}
    print(f"\npooled: clean {tot['clean']} / TIE {tot['TIE']} / defect {tot['defect']} of {len(dfx)}")

    print("\n## 3. salience vs detection (reported only)\n")
    print("| page | pair | kind | changed_frac | below floor | human | judge |\n|---|---|---|---|---|---|---|")
    for r in sorted(dfx, key=lambda r: r["p"]["salience"]["changed_frac"]):
        s = r["p"]["salience"]
        print(f"| {r['pid']} | {r['p']['id']} | {r['p']['kind']} | {s['changed_frac']:.4f} | "
              f"{'yes' if s['below_floor'] else ''} | {r['human']} | {r['judge']} |")
    for below in (True, False):
        rs = [r for r in dfx if r["p"]["salience"]["below_floor"] == below]
        if rs:
            d = sum(r["human"] == "clean" for r in rs)
            print(f"\n{'below' if below else 'at/above'} the floor ({doc['salience']['floor']}): "
                  f"human detected {d} of {len(rs)} ({d / len(rs):.2f})")

    print("\n## 4. reasons\n")
    for kind, rs in kinds.items():
        print(f"- **{kind}**")
        for r in rs:
            print(f"  - {r['pid']} {r['p']['circuit']}: human {r['human']} — {r['reason'] or '(none)'}"
                  + (f"; judge {r['judge']} — {judge.get(r['p']['id'], {}).get('reason', '')}" if judge else ""))

    if judge:
        jc = [r for r in ctl if judge.get(r["p"]["id"], {}).get("verdict", "TIE") != "TIE"]
        agree = sum(r["human"] == r["judge"] for r in dfx)
        print(f"\n## 5. judge (unsealed)\n\njudge control false preferences: {len(jc)} of {len(ctl)}; "
              f"human = judge on {agree} of {len(dfx)} defect pairs")
    print(f"\ntime: {sum(r['s'] for r in rows) / 60:.0f} min")


if __name__ == "__main__":
    main()

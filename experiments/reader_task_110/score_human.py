"""#110 part C — score the human reader-task sessions: accuracy and reading time, shipped vs label soup.

usage (repo root): PYTHONPATH=kicad_mcp kicad_mcp/.venv/bin/python experiments/reader_task_110/score_human.py
                   [--store DIR] [--json OUT]

Reads STORE/kit_s<n>/answers/reader_answers_s<n>.json and STORE/kit_s<n>/sealed/key.json for each session
whose answers exist, refusing answers whose build does not match the key. Every answer is graded twice
(`reader_questions.grade`): `strict` is the original grade, `lenient` reads past annotation, and a value
question answered with reference designators is `misread` and left out of the lenient count.

Per session: accuracy (strict and lenient), median seconds per question and per (lenient) correct answer,
by condition, by sheet and by family. When session 2's answers exist too, the AB/BA crossover is scored on
the questions both sessions asked of a circuit: per circuit Δseconds = median(soup) − median(shipped), the
period effect estimated from the two order groups and removed, and a one-sided sign test across circuits.
Time is the primary measure (PREREGISTRATION.md).

Nothing here is written into the repo; `--json` writes the coded rows where it is told to.
"""
from __future__ import annotations

import argparse
import json
import math
import statistics as st
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import reader_questions as Q

STORE = Path.home() / "silkroute-eval-data/reader_task_110"
CONDITIONS = ("shipped", "soup")


def _names(sk: dict, store: Path) -> dict:
    """The sheet's refs and net names as the reader saw them: the key's own record, or (session 1 kits,
    built before keys carried it) the netlist of the work sheet with the key's relabel map applied."""
    if "names" in sk:
        return sk["names"]
    nl = Q.load_netlist(store / "work" / sk["circuit"] / f"{sk['condition']}.kicad_sch")
    names = Q.sheet_names(nl)
    refs, nets = sk.get("relabel", {}).get("refs", {}), sk.get("relabel", {}).get("nets", {})
    return {"refs": sorted(refs.get(r, r) for r in names["refs"]),
            "nets": sorted(nets.get(n, n) for n in names["nets"])}


def _survives(q: dict, sk: dict, store: Path, cache: dict) -> bool:
    """Whether the current rules still ask this question (session 1 rows; a newer kit drops in advance)."""
    if q["family"] != "value" or "dropped" in sk:
        return True
    fx = sk["circuit"]
    if fx not in cache:
        cache[fx] = Q.load_netlist(store / "work" / fx / "shipped.kicad_sch")
    return Q.value_without_locating(q["spec"], cache[fx]) is None


def session_rows(store: Path, session: int) -> list | None:
    kit = store / f"kit_s{session}"
    ans_p, key_p = kit / f"answers/reader_answers_s{session}.json", kit / "sealed/key.json"
    if not ans_p.exists():
        return None
    ans, key = json.loads(ans_p.read_text()), json.loads(key_p.read_text())
    if ans["build"] != key["build"]:
        raise SystemExit(f"session {session}: answers are for build {ans['build']}, the key is {key['build']}")
    rows, cache = [], {}
    for sid, sk in sorted(key["sheets"].items()):
        names = _names(sk, store)
        for q in sk["questions"]:
            a = ans["answers"].get(sid, {}).get(q["id"])
            row = {"session": session, "sheet": sid, "circuit": sk["circuit"], "condition": sk["condition"],
                   "id": q["id"], "family": q["family"], "survives": _survives(q, sk, store, cache)}
            if a is None:
                rows.append({**row, "missing": True, "seconds": None, "strict": False, "lenient": False,
                             "misread": False, "hedge": True})
                continue
            g = Q.grade(q, Q.CANT_TELL if a["cant_tell"] else a["answer"], names)
            rows.append({**row, "missing": False, "seconds": a["seconds"], "strict": g["correct"],
                         "lenient": g["lenient"], "misread": g["misread"], "hedge": g["hedge"],
                         "answer": a["answer"], "key": q["key"]})
    return rows


def summarise(rows: list) -> dict:
    """n, strict k/n, lenient k/(n − misread), median s per question and per lenient-correct answer."""
    secs = [r["seconds"] for r in rows if r["seconds"] is not None]
    graded = [r for r in rows if not r["misread"]]
    ok = [r["seconds"] for r in graded if r["lenient"] and r["seconds"] is not None]
    return {"n": len(rows), "strict": sum(r["strict"] for r in rows), "lenient": sum(r["lenient"] for r in graded),
            "lenient_n": len(graded), "misread": len(rows) - len(graded),
            "median_s": st.median(secs) if secs else None, "median_s_correct": st.median(ok) if ok else None,
            "mean_s": st.mean(secs) if secs else None}


def _fmt(s: dict) -> str:
    def f(x):
        return "  n/a" if x is None else f"{x:5.1f}"
    return (f"n={s['n']:2d}  strict {s['strict']:2d}/{s['n']:<2d}  lenient {s['lenient']:2d}/{s['lenient_n']:<2d}"
            f" (misread {s['misread']})  median s/q {f(s['median_s'])}  median s/correct {f(s['median_s_correct'])}")


def report_session(rows: list) -> dict:
    out = {"by_condition": {}, "by_sheet": {}, "by_family": {}}
    for c in CONDITIONS:
        rs = [r for r in rows if r["condition"] == c]
        if rs:
            out["by_condition"][c] = summarise(rs)
    for sid in sorted({r["sheet"] for r in rows}):
        rs = [r for r in rows if r["sheet"] == sid]
        out["by_sheet"][sid] = {"circuit": rs[0]["circuit"], "condition": rs[0]["condition"], **summarise(rs)}
    for fam in sorted({r["family"] for r in rows}):
        out["by_family"][fam] = {c: summarise(rs) for c in CONDITIONS
                                 if (rs := [r for r in rows if r["family"] == fam and r["condition"] == c])}
    return out


def sign_test(k: int, n: int) -> float:
    """One-sided P(X >= k) for X ~ Binomial(n, 1/2)."""
    return sum(math.comb(n, i) for i in range(k, n + 1)) / 2 ** n if n else 1.0


def crossover(per_circuit: dict) -> dict:
    """AB/BA analysis of per-circuit times.

    `per_circuit` = {circuit: {1: (condition, seconds), 2: (condition, seconds)}}. With d = t(period 1) −
    t(period 2), the shipped-first group has d = π − τ and the soup-first group d = π + τ, where τ is the
    soup − shipped effect and π the period effect (period 1 slower when π > 0, i.e. learning). So
    π = (mean d_AB + mean d_BA) / 2 and τ = (mean d_BA − mean d_AB) / 2; each circuit's corrected Δ is its
    raw soup − shipped minus π when soup came first, plus π when it came second."""
    groups = {"shipped_first": [], "soup_first": []}
    raw = {}
    for fx, p in sorted(per_circuit.items()):
        (c1, t1), (c2, t2) = p[1], p[2]
        if {c1, c2} != set(CONDITIONS):
            raise ValueError(f"{fx}: periods are {c1} and {c2}")
        groups["soup_first" if c1 == "soup" else "shipped_first"].append(t1 - t2)
        raw[fx] = {"soup_first": c1 == "soup", "delta": (t1 - t2) if c1 == "soup" else (t2 - t1)}
    if groups["shipped_first"] and groups["soup_first"]:
        ab, ba = st.mean(groups["shipped_first"]), st.mean(groups["soup_first"])
        period, tau = (ab + ba) / 2, (ba - ab) / 2
    else:                       # one order only: the period effect cannot be told from the treatment
        period, tau = None, None
    for r in raw.values():
        r["corrected"] = None if period is None else r["delta"] - (period if r["soup_first"] else -period)
    vals = [r["corrected"] for r in raw.values() if r["corrected"] is not None and r["corrected"] != 0]
    k = sum(v > 0 for v in vals)
    return {"circuits": raw, "period_effect_s": period, "soup_minus_shipped_s": tau,
            "soup_slower": k, "n": len(vals), "sign_p_one_sided": sign_test(k, len(vals)) if vals else None}


def crossover_rows(s1: list, s2: list) -> dict:
    """Per circuit, the median seconds of the questions BOTH sessions asked (same id, every survivor)."""
    per = {}
    for fx in sorted({r["circuit"] for r in s1} & {r["circuit"] for r in s2}):
        a = {r["id"]: r for r in s1 if r["circuit"] == fx and r["seconds"] is not None}
        b = {r["id"]: r for r in s2 if r["circuit"] == fx and r["seconds"] is not None}
        common = sorted(set(a) & set(b))
        if not common:
            continue
        per[fx] = {1: (a[common[0]]["condition"], st.median(a[i]["seconds"] for i in common)),
                   2: (b[common[0]]["condition"], st.median(b[i]["seconds"] for i in common)),
                   "questions": len(common)}
    return per


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", default=str(STORE))
    ap.add_argument("--json", default=None, help="write the coded rows and summaries here")
    a = ap.parse_args()
    store = Path(a.store)
    sessions = {s: rows for s in (1, 2) if (rows := session_rows(store, s)) is not None}
    if not sessions:
        raise SystemExit(f"no answers under {store}")
    doc = {"sessions": {}}
    for s, rows in sessions.items():
        rep = report_session(rows)
        doc["sessions"][s] = {"report": rep, "rows": rows}
        print(f"=== session {s}")
        for c, x in rep["by_condition"].items():
            print(f"  {c:8s} {_fmt(x)}")
        if s == 1:
            surv = [r for r in rows if r["survives"]]
            print("  questions the current rules still ask:")
            for c in CONDITIONS:
                if rs := [r for r in surv if r["condition"] == c]:
                    print(f"    {c:8s} {_fmt(summarise(rs))}")
        print("  by sheet:")
        for sid, x in rep["by_sheet"].items():
            print(f"    {sid} {x['circuit']:26s} {x['condition']:8s} {_fmt(x)}")
        print("  by family (median s/q, lenient):")
        for fam, by in rep["by_family"].items():
            cells = [f"{c} n={x['n']} {x['median_s']:5.1f}s {x['lenient']}/{x['lenient_n']}" for c, x in by.items()]
            print(f"    {fam:15s} " + " | ".join(cells))
        print("  not lenient-correct:")
        for r in rows:
            if not r["lenient"]:
                tag = "misread" if r["misread"] else ("hedge" if r["hedge"] else "wrong")
                print(f"    {r['sheet']} {r['condition']:8s} {r['id']} {r['family']:14s} {tag}")
    if 1 in sessions and 2 in sessions:
        per = crossover_rows(sessions[1], sessions[2])
        x = crossover({fx: {1: p[1], 2: p[2]} for fx, p in per.items()})
        doc["crossover"] = {**x, "questions": {fx: p["questions"] for fx, p in per.items()}}
        print("=== crossover (median s over the questions both sessions asked)")
        for fx, r in x["circuits"].items():
            corr = "n/a" if r["corrected"] is None else f"{r['corrected']:+6.1f}"
            print(f"  {fx:26s} {'soup first' if r['soup_first'] else 'shipped first':13s} "
                  f"q={per[fx]['questions']:2d}  raw Δ {r['delta']:+6.1f}s  corrected Δ {corr}s")
        pe, tau = x["period_effect_s"], x["soup_minus_shipped_s"]
        if pe is None:
            print("  period effect: n/a (one order group only)")
        else:
            print(f"  period effect (P1 − P2): {pe:+.1f}s; soup − shipped: {tau:+.1f}s")
        print(f"  soup slower on {x['soup_slower']}/{x['n']} circuits, sign test p = {x['sign_p_one_sided']}")
    if a.json:
        Path(a.json).write_text(json.dumps(doc, indent=1, default=str) + "\n")


if __name__ == "__main__":
    main()

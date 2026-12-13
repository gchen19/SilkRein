"""SR-1814 — pre-registered analysis (committed before any TEST verdict is read).

    python analyze.py judging/test

Per pair: un-swap J2 (it saw pair_NN_m.png), map LEFT/RIGHT to arms through
key.json, majority of 3 judges (no majority => tie). A pair with a missing E
side (E failed parity / produced nothing) counts as a LOSS for E; a missing R
side drops the pair (reported). Primary: E vs R, one-sided exact sign test on
decided pairs, alpha 0.05. Secondary (two-sided, report only): E vs H, R vs H.
Control: false-preference rate on the jittered identical pairs; > 25 % of
control votes flags the run UNRELIABLE.
"""
import json
import sys
from math import comb
from pathlib import Path


def sign_p(w, l, two_sided=False):
    n = w + l
    if not n:
        return 1.0
    one = sum(comb(n, i) for i in range(w, n + 1)) / 2 ** n
    if not two_sided:
        return one
    lo = sum(comb(n, i) for i in range(0, w + 1)) / 2 ** n
    return min(1.0, 2 * min(one, lo))


def main(root: Path):
    res = {"E-R": [], "E-H": [], "R-H": []}
    ctrl = [0, 0]
    dropped = []
    for bdir in sorted(root.glob("b*")):
        key = json.loads((bdir / "key.json").read_text())
        votes = {}
        for jn in ("J1", "J2", "J3"):
            f = bdir / f"{jn}.json"
            if not f.exists():
                continue
            for pid, v in json.loads(f.read_text()).items():
                v = v.upper()
                if jn == "J2" and v in ("LEFT", "RIGHT"):
                    v = "RIGHT" if v == "LEFT" else "LEFT"
                votes.setdefault(pid, []).append(v)
        for pid, k in key.items():
            if "missing" in k:
                if "E" in k["missing"] and k["kind"].startswith("E-"):
                    other = k["kind"].split("-")[1]
                    res[k["kind"]].append((k["fixture"], other, "E missing"))
                else:
                    dropped.append((k["fixture"], k["kind"], k["missing"]))
                continue
            vs = [k[v] if v in ("LEFT", "RIGHT") else "TIE" for v in votes.get(pid, [])]
            if k["kind"] == "control":
                ctrl[0] += sum(1 for x in vs if x != "TIE")
                ctrl[1] += len(vs)
                continue
            a, b = k["kind"].split("-")
            na, nb = vs.count(a), vs.count(b)
            win = a if na >= 2 else b if nb >= 2 else "TIE"
            res[k["kind"]].append((k["fixture"], win, vs))
    out = []
    for kind, rows in res.items():
        a, b = kind.split("-")
        w = sum(1 for r in rows if r[1] == a)
        l = sum(1 for r in rows if r[1] == b)
        t = sum(1 for r in rows if r[1] == "TIE")
        p = sign_p(w, l, two_sided=(kind != "E-R"))
        out.append(f"{kind}: {a} {w} / {b} {l} / tie {t}   "
                   f"{'one' if kind == 'E-R' else 'two'}-sided sign p = {p:.4f}")
    rate = ctrl[0] / ctrl[1] if ctrl[1] else 0.0
    out.append(f"controls: {ctrl[0]}/{ctrl[1]} false preferences ({rate:.0%})"
               + ("  -> UNRELIABLE" if rate > 0.25 else ""))
    out.append(f"dropped (missing R/H): {dropped}")
    w = sum(1 for r in res["E-R"] if r[1] == "E")
    l = sum(1 for r in res["E-R"] if r[1] == "R")
    out.append("PRIMARY (E preferred over R, alpha 0.05): "
               + ("SUPPORTED" if sign_p(w, l) < 0.05 and rate <= 0.25 else "NOT SUPPORTED"))
    print("\n".join(out))
    for kind, rows in res.items():
        for r in sorted(rows):
            print(f"  {kind} {r[0]:60s} {r[1]:5s} {r[2]}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))

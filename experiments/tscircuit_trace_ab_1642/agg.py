"""Aggregate the SR-1642 census arms."""
import json
import os
import re
import sys
from pathlib import Path

A = Path(os.environ.get("TS1642_OUT", Path(__file__).parent))
CTL = Path(os.environ["TS1642_CTL"])  # dir of control <fixture>.kicad_sch


def strip_ic(fixture):
    t = (CTL / f"{fixture}.kicad_sch").read_text()
    return bool(re.search(r'\(lib_id "Connector_Generic:Conn_[^"]+"\)\s*\n(?:.*\n){0,12}?\s*\(property "Reference" "U', t))


def lexlt(a, b):
    return tuple(a) < tuple(b)


def summarise(rows, label):
    ok = [r for r in rows if r.get("parity")]
    err = [r for r in rows if r.get("error")]
    out = {"arm": label, "n": len(rows), "parity_ok": len(ok), "errors": len(err)}
    for lens in ("prod", "eye"):
        for arm in ("ctl", "ts"):
            s = [0, 0, 0, 0]
            for r in ok:
                for i, v in enumerate(r[arm][lens]):
                    s[i] += v
            out[f"{arm}_{lens}_LHSC"] = s
        b = sum(1 for r in ok if lexlt(r["ts"][lens], r["ctl"][lens]))
        w = sum(1 for r in ok if lexlt(r["ctl"][lens], r["ts"][lens]))
        out[f"{lens}_better_worse_same"] = [b, w, len(ok) - b - w]
    for k in ("wire_mm", "labels", "x", "segs"):
        out[f"ctl_{k}"] = round(sum(r["ctl"][k] for r in ok), 1)
        out[f"ts_{k}"] = round(sum(r["ts"][k] for r in ok), 1)
    out["solve_s_total"] = round(sum(r.get("solve_s", 0) for r in rows), 1)
    return out


def main():
    arms = sys.argv[1:] or ["cap1", "cap2", "capinf"]
    table = []
    per = {}
    for arm in arms:
        rows = [json.loads(l) for l in (A / f"{arm}.jsonl").read_text().splitlines() if l.strip()]
        per[arm] = rows
        for r in rows:
            r["strip"] = strip_ic(r["fixture"])
        table.append(summarise(rows, arm))
        table.append(summarise([r for r in rows if r["strip"]], arm + ":strip"))
        table.append(summarise([r for r in rows if not r["strip"]], arm + ":real"))
    for t in table:
        print(json.dumps(t))
    # parity failures + errors, per arm
    for arm, rows in per.items():
        bad = [(r["fixture"], (r.get("error") or r.get("parity_diff") or "")[:160]) for r in rows if not r.get("parity")]
        print(f"\n{arm} non-parity ({len(bad)}):")
        for b in bad:
            print("   ", b)


if __name__ == "__main__":
    main()

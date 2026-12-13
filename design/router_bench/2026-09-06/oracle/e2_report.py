#!/usr/bin/env python3
"""Tables for E1 (route_bench) and E2 (oracle_bench)."""
from __future__ import annotations

import itertools
import json
import sys
from collections import defaultdict
from pathlib import Path


def rows(p):
    return [json.loads(l) for l in Path(p).read_text().splitlines() if l.strip()]


def e1(p):
    by = defaultdict(dict)
    for r in rows(p):
        if "router" in r:
            by[r["board"]].setdefault(r["router"], []).append(r)
    routers = ["fr", "fr241", "krt_pin", "krt_up"]
    print("| board | " + " | ".join(routers) + " |")
    print("|---|" + "---|" * len(routers))
    for b, d in by.items():
        cells = []
        for rt in routers:
            rs = d.get(rt)
            if not rs:
                cells.append("—")
                continue
            parts = []
            for r in rs:
                if "error" in r or not r.get("ok"):
                    parts.append("ERR:" + str(r.get("error") or r.get("reason") or r.get("stage"))[:40])
                    continue
                k = ",".join(f"{t}×{n}" for t, n in (r.get("drc_kinds") or {}).items())
                parts.append(f"{r['unconnected']}u/{r['drc_errors']}e{'('+k+')' if k else ''} "
                             f"{r.get('vias')}v {r.get('track_mm')}mm {r.get('route_secs')}s")
            cells.append("; ".join(parts))
        print(f"| {b} | " + " | ".join(cells) + " |")


def _spearman(xs, ys):
    def rk(v):
        s = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(s):
            j = i
            while j + 1 < len(s) and v[s[j + 1]] == v[s[i]]:
                j += 1
            for k in range(i, j + 1):
                r[s[k]] = (i + j) / 2 + 1
            i = j + 1
        return r
    rx, ry = rk(xs), rk(ys)
    n = len(xs)
    mx, my = sum(rx) / n, sum(ry) / n
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = (sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry)) ** 0.5
    return None if den == 0 else num / den


def e2(p, regrade=None, board_arm=None, fr_fresh=None):
    by = defaultdict(list)
    idx = {}
    for r in rows(p):
        if "arm" in r and "duplicate_of" not in r and "build_error" not in r:
            by[r["board"]].append(r)
            idx[(r["board"], r["arm"].replace(":", "_"))] = r
    # regraded (refilled) metrics replace the un-refilled ones
    for r in (rows(regrade) if regrade else []):
        f = r["file"]
        if not f.endswith(".kicad_pcb") or "error" in r:
            continue
        stem = f[:-len(".kicad_pcb")]
        arm, _, kind = stem.rpartition(".")
        tgt = idx.get((r["board"], arm))
        if tgt is not None and isinstance(tgt.get(kind), dict):
            tgt[kind].update({k: r[k] for k in ("unconnected", "drc_errors", "drc_kinds", "floor", "unc_nets", "vias", "track_mm") if k in r})
    for r in (rows(board_arm) if board_arm else []):
        if "board" not in r or "arm" not in r:
            continue
        tgt = idx.get((r["board"], r["arm"].replace(":", "_")))
        if tgt is not None:
            tgt["krt_up_board"] = r["krt_up_board"]
    for r in (rows(fr_fresh) if fr_fresh else []):
        if "board" not in r or "arm" not in r:
            continue
        tgt = idx.get((r["board"], r["arm"].replace(":", "_")))
        if tgt is not None and "fr" in r:
            tgt["fr"] = r["fr"]
    keys = {
        "pin_diag_failed": lambda r: (r.get("pin_diag") or {}).get("failed"),
        "pin_diag_pb": lambda r: (r.get("pin_diag") or {}).get("pb"),
        "krt_pin_floor": lambda r: (r.get("krt_pin") or {}).get("floor"),
        "krt_up_failed": lambda r: ((r.get("krt_up") or {}).get("krt_summary") or {}).get("failed"),
        "krt_up_floor": lambda r: (r.get("krt_up") or {}).get("floor"),
        "krt_up_unc": lambda r: (r.get("krt_up") or {}).get("unconnected"),
        "krt_board_floor": lambda r: (r.get("krt_up_board") or {}).get("floor"),
        "krt_board_failed": lambda r: ((r.get("krt_up_board") or {}).get("krt_summary") or {}).get("failed"),
        "krt_board_unc": lambda r: (r.get("krt_up_board") or {}).get("unconnected"),
        "hpwl": lambda r: r.get("hpwl"),
    }
    fr_floor = lambda r: (r.get("fr") or {}).get("floor")
    fr_len = lambda r: ((r.get("fr") or {}).get("vias"), (r.get("fr") or {}).get("track_mm"))
    print("## E2 — per-board arms and matched FR floors")
    for b, rs in by.items():
        matched = [r for r in rs if fr_floor(r) is not None]
        print(f"- {b}: {len(rs)} unique arms, {len(matched)} with an FR floor; FR floors "
              f"{sorted(fr_floor(r) for r in matched)}")
    print()
    print("## Pairwise concordance vs the FR oracle (floor first, then vias, then track)")
    print("| key | pairs kind | agree | disagree | tied | acc |")
    print("|---|---|---|---|---|---|")
    for kname, kf in keys.items():
        for kind in ("floor", "length"):
            ag = dis = tie = 0
            for b, rs in by.items():
                ms = [r for r in rs if fr_floor(r) is not None and kf(r) is not None]
                for a, c in itertools.combinations(ms, 2):
                    fa, fc = fr_floor(a), fr_floor(c)
                    if kind == "floor":
                        if fa == fc:
                            continue
                        oracle = -1 if fa < fc else 1
                    else:
                        if fa != fc:
                            continue
                        la, lc = fr_len(a), fr_len(c)
                        if la == lc:
                            continue
                        oracle = -1 if la < lc else 1
                    ka, kc = kf(a), kf(c)
                    if ka == kc:
                        tie += 1
                    elif (ka < kc) == (oracle < 0):
                        ag += 1
                    else:
                        dis += 1
            tot = ag + dis
            print(f"| {kname} | {kind} | {ag} | {dis} | {tie} | {ag/tot:.3f} |" if tot else
                  f"| {kname} | {kind} | {ag} | {dis} | {tie} | — |")
    print()
    print("## Per-board Spearman rho (key vs FR floor; positive = useful)")
    for kname, kf in keys.items():
        cells = []
        for b, rs in by.items():
            ms = [r for r in rs if fr_floor(r) is not None and kf(r) is not None]
            if len(ms) < 3:
                cells.append(f"{b}: n<3")
                continue
            rho = _spearman([kf(r) for r in ms], [fr_floor(r) for r in ms])
            cells.append(f"{b}: {'—' if rho is None else f'{rho:+.2f}'} (n={len(ms)})")
        print(f"- {kname}: " + " · ".join(cells))
    print()
    print("## Raw arms")
    print("| board | arm | FR floor (u/e) | FR vias/mm | pin diag failed/pb | krt_pin floor | krt_up failed | krt_up floor (u/e) | krt_board floor (u/e) | krt_board vias/mm | hpwl |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for b, rs in by.items():
        for r in rs:
            fr = r.get("fr") or {}
            pd = r.get("pin_diag") or {}
            kp = r.get("krt_pin") or {}
            ku = r.get("krt_up") or {}
            kb = r.get("krt_up_board") or {}
            print(f"| {b} | {r['arm']} | {fr.get('floor','—')} ({fr.get('unconnected','—')}/{fr.get('drc_errors','—')}) | "
                  f"{fr.get('vias','—')}/{fr.get('track_mm','—')} | {pd.get('failed','—')}/{pd.get('pb','—')} | "
                  f"{kp.get('floor','—')} | {(ku.get('krt_summary') or {}).get('failed','—')} | "
                  f"{ku.get('floor','—')} ({ku.get('unconnected','—')}/{ku.get('drc_errors','—')}) | "
                  f"{kb.get('floor','—')} ({kb.get('unconnected','—')}/{kb.get('drc_errors','—')}) | "
                  f"{kb.get('vias','—')}/{kb.get('track_mm','—')} | {r.get('hpwl')} |")


if __name__ == "__main__":
    which, path = sys.argv[1], sys.argv[2]
    if which == "e1":
        e1(path)
    else:
        kw = dict(a.split("=", 1) for a in sys.argv[3:])
        e2(path, **kw)

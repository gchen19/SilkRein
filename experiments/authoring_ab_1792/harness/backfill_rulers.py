"""SR-2546 — back-fill the layout rulers over the committed round-6/7 boards, and line each
ruler up against the judge panel and against the planted-defect set (SR-2542).

usage (from the repo root, PYTHONPATH=kicad_mcp, kicad_mcp/.venv/bin/python):
  backfill_rulers.py measure [--out rows.json] [--jobs 3]
        harness/layout_rulers.py on every board a round-6 or round-7 PCB pair shows
  backfill_rulers.py planted --boards DIR [--out planted_rows.json] [--jobs 3]
        the same on DIR/boards/<board>/<variant>/ as `planted.py build --out DIR` leaves them
  backfill_rulers.py report [--rows rows.json] [--planted planted_rows.json] [--md FILE]
        the tables: one row per board, each ruler against the panel, each ruler against
        each planted defect

No API call anywhere, no router, no judging: the verdicts are read from the committed
`judging/r6/analysis.md` and `judging/r7/analysis.md` ("Every scored pair"). The panel's
pick is the judges' vote BEFORE the fab-legal veto.

There is no composite. A ruler "agrees" on a pair when its column is strictly better
(`layout_rulers.SENSE`) on the side the panel picked; equal values are "same". No
materiality floor is applied, so a float column counts as moved on any difference.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
AB = HERE.parent
REPO = AB.parents[1]
sys.path.insert(0, str(HERE))
import layout_rulers as LR  # noqa: E402

OUT = AB / "judging" / "rulers_2546"
CIRCUITS = ("rp2040_min", "afe4ch", "daq_node")
CALLERS = ("fable", "opus", "sonnet")
PLANTED = REPO / "experiments" / "judge_planted_defects_2542"


def arm_dir(arm: str, circuit: str, caller: str) -> Path:
    """Where the committed project of one judged arm lives (judging/r7/README.md)."""
    if arm in ("E5", "E6", "E7"):
        return AB / f"runs_r{arm[1]}" / circuit / f"E_{caller}"
    if circuit == "daq_node":                       # every caller's row is judged against Fable's A
        return AB / "runs_r3" / "daq_node" / "A"
    return AB / "runs" / circuit / "A" if caller == "fable" else AB / "runs_r3" / circuit / f"A_{caller}"


def board_id(arm, circuit, caller) -> str:
    return str(arm_dir(arm, circuit, caller).relative_to(AB))


PAIR_RE = re.compile(r"^- (\S+) (\S+) (\w+) (\w+) pcb (\w+) vs (\w+): (\w+)(?: \(veto; judges (\w+)\))? \[([^\]]*)\]")


def pairs() -> list[dict]:
    """Every scored PCB pair of rounds 6 and 7, from the committed analysis output."""
    out = []
    for rnd in ("r6", "r7"):
        for line in (AB / "judging" / rnd / "analysis.md").read_text().splitlines():
            m = PAIR_RE.match(line)
            if not m:
                continue
            root, pid, caller, circuit, left, right, final, judges, split = m.groups()
            out.append({"round": rnd, "root": root, "pair": pid, "caller": caller, "circuit": circuit,
                        "left": left, "right": right, "final": final, "panel": judges or final,
                        "veto": bool(judges) and judges != final, "split": split.split(";")[0].strip(),
                        "kind": "E vs A" if "A" in (left, right) else "E vs earlier E"})
    for p in out:
        p["a"], p["b"] = (board_id(x, p["circuit"], p["caller"]) for x in (p["left"], p["right"]))
        p["pick"] = "TIE" if p["panel"] == "TIE" else p["a"] if p["panel"] == p["left"] else p["b"]
    return out


STIM_RE = re.compile(r"^\| (\w+) \| (\w+) \| (\w+)_(\w+) vs (\w+)_(\w+) \| [^|]* \| (\w+) \[([^\]]*)\] \|")


def pairs_stack() -> list[dict]:
    """The recorded PCB pairs that were re-judged under the panel-stack stimulus (SR-2541,
    `pcb_stack_v1`, what the judge is shown since SR-2560): the "new panel" column of
    `judging/stimulus_2541/analysis.md`. Rounds 6/7 pairs plus the cross-caller ones."""
    out = []
    for line in (AB / "judging" / "stimulus_2541" / "analysis.md").read_text().splitlines():
        m = STIM_RE.match(line)
        if not m:
            continue
        root, circuit, la, lc, ra, rc, new, split = m.groups()
        a, b = board_id(la, circuit, lc), board_id(ra, circuit, rc)
        kind = "same arm, two callers" if la == ra else "E vs A" if "A" in (la, ra) else "E vs earlier E"
        out.append({"root": root, "circuit": circuit, "left": f"{la}_{lc}", "right": f"{ra}_{rc}", "panel": new,
                    "a": a, "b": b, "pick": "TIE" if new == "TIE" else a if new == f"{la}_{lc}" else b,
                    "split": split, "kind": kind})
    return out


def _run(job):
    key, pcb, spec = job
    env = {**os.environ, "PYTHONPATH": str(REPO / "kicad_mcp")}
    r = subprocess.run([sys.executable, str(HERE / "layout_rulers.py"), str(pcb), str(spec)],
                       capture_output=True, text=True, env=env, timeout=3600)
    try:
        return key, json.loads(r.stdout)
    except Exception:
        return key, {"error": (r.stderr or r.stdout)[-400:]}


def _measure_all(jobs, n):
    rows = {}
    with concurrent.futures.ThreadPoolExecutor(n) as ex:
        for key, row in ex.map(_run, jobs):
            rows[key] = row
            f = LR.flat(row)
            print(f"{key}: drc {f.get('veto.drc_errors')} open {f.get('veto.unconnected')} "
                  f"errors-in-rulers {[s for s, v in row.items() if isinstance(v, dict) and 'error' in v]}", flush=True)
    return rows


def cmd_measure(a):
    want = {}
    for p in pairs():
        for arm in (p["left"], p["right"]):
            d = arm_dir(arm, p["circuit"], p["caller"])
            want[board_id(arm, p["circuit"], p["caller"])] = (d / f"{p['circuit']}.kicad_pcb", p["circuit"])
    jobs = [(k, pcb, AB / "specs" / f"{c}.spec.json") for k, (pcb, c) in sorted(want.items()) if pcb.exists()]
    missing = sorted(k for k, (pcb, _) in want.items() if not pcb.exists())
    rows = _measure_all(jobs, a.jobs)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps({"rows": rows, "missing": missing}, indent=1, sort_keys=True, default=str) + "\n")
    print(f"{len(rows)} boards -> {a.out}; no board file for {missing}")


def cmd_planted(a):
    man = json.loads((PLANTED / "manifest.json").read_text())
    jobs = []
    for b, rec in man["boards"].items():
        for vid in ["clean"] + [v["id"] for v in rec["variants"]]:
            pcb = Path(a.boards) / "boards" / b / vid / f"{b}.kicad_pcb"
            if pcb.exists():
                jobs.append((f"{b}/{vid}", pcb, AB / "specs" / f"{b}.spec.json"))
    rows = _measure_all(jobs, a.jobs)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps({"rows": rows}, indent=1, sort_keys=True, default=str) + "\n")
    print(f"{len(rows)} planted boards -> {a.out}")


# ----------------------------------------------------------------------------- report
def _v(x):
    if x is None:
        return "–"
    if isinstance(x, bool):
        return "yes" if x else "no"
    if isinstance(x, float):
        return f"{x:g}" if abs(x) >= 100 else f"{round(x, 3):g}"
    return str(x)


def better(col, a, b):
    """'a' | 'b' | 'same' | None (a value is missing). Strict, no floor."""
    if a is None or b is None or isinstance(a, str) or isinstance(b, str):
        return None
    if a == b:
        return "same"
    return "a" if (a < b) == (LR.SENSE[col] < 0) else "b"


BOARD_COLS = [  # (header, column)
    ("DRC err", "veto.drc_errors"), ("open", "veto.unconnected"),
    ("cy ovl", "placement.courtyard_overlaps"), ("pad cnf", "placement.pad_conflicts"),
    ("over edge", "placement.outside_outline"), ("pad off brd", "placement.outside_outline_errors"),
    ("pth in cy", "placement.pth_in_courtyard"),
    ("rats x/edge", "placement.ratsnest_crossings_per_edge"), ("area mm2", "placement.board_area_mm2"),
    ("pwr pin no cap", "craft.power_pins_without_cap"), ("decap med mm", "craft.decap_dist_mm_median"),
    ("decap max mm", "craft.decap_dist_mm_max"), ("off-angle", "craft.off_angle_segments"),
    ("90 corners", "craft.corners_90"), ("vias", "craft.vias"), ("foreign via under part", "craft.vias_foreign_under_parts"),
    ("pads not escaped", "craft.pads_not_escaped"), ("sig seg on plane", "craft.signal_segments_on_planes"),
    ("track mm", "craft.track_mm"),
]
BOARD_COLS2 = [
    ("recipes", "recipes.matched"), ("comp in budget", "recipes.companions_within_budget"),
    ("pours", "recipes.pours_present"), ("consid mean", "recipes.considerations_mean"),
    ("consid misses", "recipes.considerations_misses"), ("route cont mean", "recipes.route_mean_continuity"),
    ("route cont worst", "recipes.route_worst_continuity"),
    ("plane cover", "plane.coverage"), ("nets continuous", "plane.nets_continuous_fraction"),
    ("plane crossings", "plane.crossings"),
    ("fab viol", "fab.violations"), ("fab warn", "fab.warnings"), ("mark findings", "marks.findings"),
    ("dft uncovered", "dft.uncovered"), ("dft must-cover dark", "dft.must_cover_uncovered"),
    ("dft viol", "dft.violations"),
    ("rails >10C @1A", "ampacity.over_budget_nets"), ("rail segs >10C @1A", "ampacity.over_budget_segments"),
    ("worst rise C", "ampacity.worst_temp_rise_c"),
    ("min rail width", "ampacity.min_width_mm"),
]


def _table(rows, keys, cols, label):
    out = [f"| {label} | " + " | ".join(h for h, _ in cols) + " |", "|---|" + "---|" * len(cols)]
    for name, key in keys:
        r = rows.get(key)
        if r is None:
            out.append(f"| {name} | " + " | ".join("no board" for _ in cols) + " |")
            continue
        f = LR.flat(r)
        f["recipes.matched"] = "+".join(r.get("recipes", {}).get("matched", [])) or "none"
        out.append(f"| {name} | " + " | ".join(_v(f.get(c)) for _, c in cols) + " |")
    return out


def _agreement(rows, plist, kinds) -> list[str]:
    L = ["| column | better is | measured on | moved | agree | disagree | panel TIE, moved | "
         + " | ".join(f"{k}: agree / disagree" for k in kinds) + " |", "|---|---|---|---|---|---|---|" + "---|" * len(kinds)]
    never = []
    for col in LR.SENSE:
        st = {"n": 0, "moved": 0, "agree": 0, "dis": 0, "tie_moved": 0, **{k: [0, 0] for k in kinds}}
        for p in plist:
            ra, rb = rows.get(p["a"]), rows.get(p["b"])
            if ra is None or rb is None:
                continue
            w = better(col, LR.flat(ra).get(col), LR.flat(rb).get(col))
            if w is None:
                continue
            st["n"] += 1
            if w == "same":
                continue
            st["moved"] += 1
            if p["pick"] == "TIE":
                st["tie_moved"] += 1
            elif p["pick"] == (p["a"] if w == "a" else p["b"]):
                st["agree"] += 1; st[p["kind"]][0] += 1
            else:
                st["dis"] += 1; st[p["kind"]][1] += 1
        if st["n"] and not st["moved"]:
            never.append(col)
        L.append(f"| `{col}` | {'lower' if LR.SENSE[col] < 0 else 'higher'} | {st['n']} | {st['moved']} | {st['agree']} | "
                 f"{st['dis']} | {st['tie_moved']} | " + " | ".join(f"{st[k][0]} / {st[k][1]}" for k in kinds) + " |")
    tied = sum(p["pick"] == "TIE" for p in plist)
    L.append(f"\nColumns that never move on these {len(plist)} pairs: " + (", ".join(f"`{c}`" for c in never) or "none") + ".")
    L.append(f"Panel picked a side on {len(plist) - tied} pairs and tied on {tied}.")
    return L


def report(rows, planted_rows) -> str:
    L = []
    ps = pairs()
    keys = []
    for arm in ("E7", "E6", "E5", "A"):
        for c in CIRCUITS:
            for caller in CALLERS:
                k = board_id(arm, c, caller)
                if any(k == board_id(x, p["circuit"], p["caller"]) for p in ps for x in (p["left"], p["right"])) \
                        and (f"{arm} {c}", k) not in [(n.rsplit(" ", 1)[0], kk) for n, kk in keys] \
                        and k not in [kk for _, kk in keys]:
                    keys.append((f"{arm} {c} {caller}", k))
    L.append(f"## Back-fill: one row per board ({len(keys)} boards)\n")
    L.append("Arm, circuit, caller. `A` on daq_node is Fable's (the one A every caller's daq_node row is judged against). "
             "Every column is a count or a measurement off the refilled board; `–` means the ruler had nothing to measure.\n")
    L += _table(rows, keys, BOARD_COLS, "board")
    L.append("")
    L += _table(rows, keys, BOARD_COLS2, "board")
    errs = [(n, s, v["error"]) for n, k in keys if k in rows for s, v in rows[k].items() if isinstance(v, dict) and "error" in v]
    L.append("")
    L.append("Rulers that returned an error instead of a row: " + ("none." if not errs else ""))
    L += [f"- {n} `{s}`: {e}" for n, s, e in errs]

    L.append(f"\n## Each ruler against the panel, as recorded ({len(ps)} PCB pairs: rounds 6 and 7, gate + cross-caller + direction sets)\n")
    L.append("The verdicts the rounds were scored on: the composite-only stimulus of rounds 5-7 (SR-2540/SR-2541/SR-2544 "
             "describe what it hid). `moved` = pairs where the two boards differ on the column. `agree` / `disagree` "
             "are counted on the pairs where the panel picked a side AND the column moved. `panel TIE, moved` = the "
             "column separates two boards the panel could not. Pre-veto panel pick.\n")
    L += _agreement(rows, ps, ("E vs A", "E vs earlier E"))
    L.append(f"{sum(p['veto'] for p in ps)} pairs had the veto overrule the panel.")
    st = pairs_stack()
    L.append(f"\n## Each ruler against the panel under the panel-stack stimulus ({len(st)} pairs re-judged in SR-2541)\n")
    L.append("The same boards as the judge is shown them since SR-2560 (`pcb_stack_v1`: front view + one labelled panel "
             "per copper layer, inner layers included): 18 round-7 pairs, round 6's two Fable daq_node pairs, and the "
             "15 cross-caller pairs (the same arm built by two callers).\n")
    L += _agreement(rows, st, ("E vs A", "E vs earlier E", "same arm, two callers"))

    L.append("\n### The pairs\n")
    L.append("| round | set | caller | circuit | left | right | panel (pre-veto) | final | votes |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    for p in ps:
        L.append(f"| {p['round']} | {p['root']} | {p['caller']} | {p['circuit']} | {p['left']} | {p['right']} | "
                 f"{p['panel']} | {p['final']}{' (veto)' if p['veto'] else ''} | {p['split']} |")

    L.append("\n### The re-judged pairs (panel-stack stimulus)\n")
    L.append("| set | circuit | left | right | panel | ballots (std/mirrored per judge) |")
    L.append("|---|---|---|---|---|---|")
    for p in st:
        L.append(f"| {p['root']} | {p['circuit']} | {p['left']} | {p['right']} | {p['panel']} | {p['split']} |")

    if planted_rows:
        man = json.loads((PLANTED / "manifest.json").read_text())
        L.append("\n## Each ruler against the planted defects (SR-2542)\n")
        L.append("One defect per board, planted in a fab-clean base; `worse` lists the columns that moved in the worse "
                 "direction against that board's clean original, `better` the ones that moved the other way. "
                 "A column not in `layout_rulers.SENSE` is not compared. Values are `clean → planted`.\n")
        L.append("| board | variant | worse | better |")
        L.append("|---|---|---|---|")
        caught = {}
        nvar = {}
        for b, rec in man["boards"].items():
            clean = planted_rows.get(f"{b}/clean")
            for v in rec["variants"]:
                row = planted_rows.get(f"{b}/{v['id']}")
                if clean is None or row is None:
                    L.append(f"| {b} | {v['id']} | not built | |")
                    continue
                nvar.setdefault(v["defect"], []).append(f"{b}/{v['id']}")
                fa, fb = LR.flat(clean), LR.flat(row)
                worse, good = [], []
                for col in LR.SENSE:
                    w = better(col, fa.get(col), fb.get(col))
                    if w in ("a", "b"):
                        (worse if w == "a" else good).append(f"`{col}` {_v(fa.get(col))}→{_v(fb.get(col))}")
                        if w == "a":
                            caught.setdefault(col, {}).setdefault(v["defect"], []).append(f"{b}/{v['id']}")
                L.append(f"| {b} | {v['id']} | {'; '.join(worse) or 'nothing'} | {'; '.join(good) or '–'} |")
        defects = list(nvar)
        L.append("\n### Which planted defect each ruler catches\n")
        L.append("Cell = variants of that defect class on which the column got worse / variants built. "
                 "Empty = the column did not get worse on any.\n")
        L.append("| column | " + " | ".join(f"{d} ({len(nvar[d])})" for d in defects) + " |")
        L.append("|---|" + "---|" * len(defects))
        for col in LR.SENSE:
            if col in caught:
                L.append(f"| `{col}` | " + " | ".join(
                    f"{len(caught[col][d])}/{len(nvar[d])}" if d in caught[col] else "" for d in defects) + " |")
        blind = [c for c in LR.SENSE if c not in caught]
        L.append(f"\nColumns that got worse on no planted variant: {', '.join(f'`{c}`' for c in blind) or 'none'}.")
        missed = [d for d in defects if not any(d in caught[c] for c in caught if not c.startswith("veto."))]
        L.append(f"Defect classes no layout ruler (the `veto.*` columns aside) got worse on: {', '.join(missed) or 'none'}.")
    return "\n".join(L) + "\n"


def cmd_report(a):
    rows = json.loads(Path(a.rows).read_text())["rows"]
    planted_rows = json.loads(Path(a.planted).read_text())["rows"] if a.planted and Path(a.planted).exists() else None
    md = report(rows, planted_rows)
    if a.md:
        Path(a.md).write_text(md)
    else:
        print(md)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("measure", "planted", "report"))
    ap.add_argument("--out")
    ap.add_argument("--rows", default=str(OUT / "rows.json"))
    ap.add_argument("--planted", default=str(OUT / "planted_rows.json"))
    ap.add_argument("--boards", help="planted: the work dir `planted.py build --out` wrote")
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--md")
    a = ap.parse_args(argv)
    if a.cmd == "measure":
        a.out = a.out or str(OUT / "rows.json")
        return cmd_measure(a)
    if a.cmd == "planted":
        if not a.boards:
            ap.error("planted needs --boards")
        a.out = a.out or str(OUT / "planted_rows.json")
        return cmd_planted(a)
    return cmd_report(a)


if __name__ == "__main__":
    sys.exit(main())

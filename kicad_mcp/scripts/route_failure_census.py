"""#434: why the router_bench misses miss.

Reads a ``router_bench.py run`` work directory (``<work>/<board>/pre.*`` and
``<engine>.rep<n>.drc.json``) and puts every net-new DRC error on routed copper
in one class:

``rule_gap``
    the board's own rules permit the copper and still flag it: a track that keeps
    its net-class clearance to a pad and sits inside that pad's wider solder-mask
    opening, or a via built to its net class whose ring is under the board's
    minimum annular width. No router can avoid these from the rules it is given.
``router_defect``
    the router (or the adapter that feeds it) broke a rule the board states:
    clearance, hole clearance, edge clearance, drill size, a via smaller than
    its net class.
``open``
    an unconnected item.

    route_failure_census.py census --work <bench work dir> [--json out.json]
    route_failure_census.py probe  --work <bench work dir> --out <dir> \
        --boards 0004,0376 [--engines krt,trouting]

``probe`` re-routes boards through ``route_with_intent`` twice per engine: with
an empty intent, and with one that closes the two rule gaps a net class can
express (clearance raised to the mask margin, via ring raised to the board
minimum). Both are graded by ``router_bench.grade`` under the board's ORIGINAL
rules, net of the stripped board. Pad-local mask margins above
``LOCAL_MARGIN_CAP_MM`` (a 3 mm battery-clip opening) are left alone: a net-class
clearance that wide routes nothing.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import kicad_mcp  # noqa: E402,F401  (puts the silkrein packages on the path)
from silkrein.route.explain_errors import (  # noqa: E402
    ALSO_CLEARANCE,
    LOCAL_MARGIN_CAP_MM,
    board_rules,
    classify,
    item_key,
    on_routed_copper,
    rule_fix_intent,
)


def _key(v: dict) -> tuple:
    return (v["type"], item_key(v))


def pre_report(bdir: Path) -> Path:
    """The pre-route DRC report: with the pours filled (#658) where the bench has one."""
    filled = bdir / "pre.filled.drc.json"
    return filled if filled.exists() else bdir / "pre.drc.json"


def census(work: Path) -> dict:
    rows, boards = [], {}
    for bdir in sorted(p for p in work.iterdir() if pre_report(p).exists()):
        rules = board_rules(bdir / "pre.kicad_pcb")
        boards[bdir.name] = {k: rules[k] for k in
                             ("mask_margin", "mask_min_width", "local_margins", "min_annular")}
        boards[bdir.name]["min_clearance"] = min(c["clearance"] or 0.0 for c in rules["classes"])
        pre = {_key(v) for v in json.loads(pre_report(bdir).read_text())["violations"]}
        for rep_path in sorted(bdir.glob("*.rep*.drc.json")):
            if rep_path.name.endswith(".refill.drc.json"):
                continue
            engine = rep_path.name.split(".rep")[0]
            rep = json.loads(rep_path.read_text())
            viol = [v for v in rep.get("violations", []) if v.get("severity") == "error"]
            pairs = {_key(v)[1] for v in viol if v["type"] in ALSO_CLEARANCE}
            tally: Counter = Counter()
            for v in viol:
                if _key(v) in pre or not on_routed_copper(v):
                    continue
                cls, cause = classify(v, rules, pairs)
                tally[(cls, v["type"], cause)] += 1
            rows.append({"board": bdir.name, "engine": engine,
                         "open": len(rep.get("unconnected_items", []) or []),
                         "errors": [{"class": c, "type": t, "cause": why, "n": n}
                                    for (c, t, why), n in sorted(tally.items())]})
    return {"boards": boards, "rows": rows}


def _n(row: dict, cls: str) -> int:
    return sum(e["n"] for e in row["errors"] if e["class"] == cls)


def print_census(data: dict) -> None:
    by_board = defaultdict(dict)
    for r in data["rows"]:
        by_board[r["board"]][r["engine"]] = r
    engines = sorted({r["engine"] for r in data["rows"]})
    print("| board | " + " | ".join(engines) + " |\n|---|" + "---|" * len(engines))
    unsolved = []
    for b, per in sorted(by_board.items()):
        dirty = [e for e in engines if e in per and (per[e]["open"] or per[e]["errors"])]
        if not dirty:
            continue
        if len(dirty) == len(engines):
            unsolved.append(b)
        cells = []
        for e in engines:
            r = per.get(e)
            if r is None:
                cells.append("-")
            elif not (r["open"] or r["errors"]):
                cells.append("clean")
            else:
                cells.append(f"gap {_n(r, 'rule_gap')}, defect {_n(r, 'router_defect')}, "
                             f"open {r['open']}")
        print(f"| {b[:44]} | " + " | ".join(cells) + " |")
    print(f"\nboards no arm routes clean: {len(unsolved)}")
    for b in unsolved:
        per, info = by_board[b], data["boards"][b]
        only_gap = [e for e in engines
                    if not per[e]["open"] and not _n(per[e], "router_defect")]
        big = [m for m in info["local_margins"] if m > LOCAL_MARGIN_CAP_MM]
        print(f"  {b[:44]}: mask margin {info['mask_margin']:.3f}, min clearance "
              f"{info['min_clearance']:.4f}, pad-local margins {info['local_margins']} "
              f"({len(big)} above {LOCAL_MARGIN_CAP_MM}); rule gaps are the ONLY miss for "
              f"{only_gap or 'no arm'}")
    print("\n| arm | class | type | cause | errors | boards |\n|---|---|---|---|---|---|")
    tot: Counter = Counter()
    where = defaultdict(set)
    for r in data["rows"]:
        for e in r["errors"]:
            k = (r["engine"], e["class"], e["type"], e["cause"])
            tot[k] += e["n"]
            where[k].add(r["board"])
        if r["open"]:
            k = (r["engine"], "open", "unconnected", "")
            tot[k] += r["open"]
            where[k].add(r["board"])
    for k, n in sorted(tot.items()):
        print("| " + " | ".join(k) + f" | {n} | {len(where[k])} |")


# --- probe --------------------------------------------------------------------

def probe(work: Path, out: Path, boards: list[str], engines: list[str],
          timeout_s: float) -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import router_bench as rb
    from silkrein.server.tools.routing import route_with_intent

    cli = rb.KiCadCli()
    out.mkdir(parents=True, exist_ok=True)
    log = (out / "rows.jsonl").open("a")
    for bdir in sorted(p for p in work.iterdir()
                       if any(p.name.startswith(b) for b in boards)):
        rules = board_rules(bdir / "pre.kicad_pcb")
        stage = out / bdir.name
        stage.mkdir(exist_ok=True)
        for ext in (".kicad_pcb", ".kicad_pro"):
            shutil.copy2(bdir / f"pre{ext}", stage / f"pre{ext}")
        pre = stage / "pre.kicad_pcb"
        ctx = {"pre": pre, "recipe": SimpleNamespace(),
               "baseline": rb.census(json.loads(pre_report(bdir).read_text()))}
        fix = rule_fix_intent(rules)
        for engine in engines:
            for arm, intent in (("base", {}), ("rulefix", fix)):
                tag = f"{engine}.{arm}"
                routed = stage / "routed" / f"{tag}.kicad_pcb"
                routed.parent.mkdir(exist_ok=True)
                t0 = time.time()
                try:
                    res = route_with_intent(str(pre), intent, engine=engine,
                                            out_pcb=str(routed), timeout_s=timeout_s)
                except Exception as exc:
                    res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
                row = {"board": bdir.name, "engine": engine, "arm": arm,
                       "secs": round(time.time() - t0, 1), "ok": res.get("ok"),
                       "error": res.get("error") or res.get("reason"),
                       "intent": [{k: v for k, v in c.items() if k != "nets"}
                                  for c in intent.get("net_classes", [])],
                       "ignored": sorted({str(e.get("field")) for e in
                                          res.get("intent_ignored") or []})}
                if routed.exists():
                    # graded under the ORIGINAL rules: a copy with no project
                    # beside it, so ``rules_from=pre`` supplies the designer's.
                    graded = stage / f"{tag}.kicad_pcb"
                    shutil.copy2(routed, graded)
                    row.update(rb.grade(graded, ctx, cli))
                log.write(json.dumps(row, default=str) + "\n")
                log.flush()
                print(bdir.name[:30], tag, row.get("ok"), "unc", row.get("unconnected"),
                      "new", row.get("net_new_errors"), row.get("drc_kinds"),
                      f"{row['secs']} s", flush=True)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("census")
    c.add_argument("--work", type=Path, required=True)
    c.add_argument("--json", type=Path)
    p = sub.add_parser("probe")
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--boards", required=True, help="comma-separated board-id prefixes")
    p.add_argument("--engines", default="krt,trouting")
    p.add_argument("--timeout-s", type=float, default=600.0)
    a = ap.parse_args()
    if a.cmd == "census":
        data = census(a.work.resolve())
        if a.json:
            a.json.write_text(json.dumps(data, indent=1))
        print_census(data)
        return 0
    return probe(a.work.resolve(), a.out.resolve(), a.boards.split(","),
                 a.engines.split(","), a.timeout_s)


if __name__ == "__main__":
    raise SystemExit(main())

"""SR-3031 — the planted set across every judged stimulus, per pair and per class. No API, no key.json.

usage: table_3031.py [--md OUT.md]

Reads the committed `detection.json` of each run (written by `planted.py report --json`) and puts
the 47 pairs in three columns that are never added together:

  old 3-panel   judging/panel3_old                                  (47 pairs)
  v1 stack      judging/stack_v1 + judging/stack_v1_rest            (13 + the 26 two-layer pairs)
  stack + tiles judging/stack_v1_tiles + judging/stack_v1_tiles_rest (13 + the 8 daq_node pairs)

A pair a judge did not see in both orders has no three-judge panel: it is shown as its judges'
verdicts and left out of the panel counts. The guard reading (SR-3031 section 3.7) is Opus in both
orders on the stimulus recommended for the layer count: the plain stack for 2 layers, tiles for 4.
"""
import argparse
import collections
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
J = HERE / "judging"
COLS = (("old 3-panel", ("panel3_old",)), ("v1 stack", ("stack_v1", "stack_v1_rest")),
        ("stack + tiles", ("stack_v1_tiles", "stack_v1_tiles_rest")))
LAYERS = {"afe4ch": 2, "rp2040_min": 2, "daq_node": 4}
GUARD_COL = {2: "v1 stack", 4: "stack + tiles"}
SHORT = {"clean": "C", "TIE": "t", "defect": "D"}


def load():
    """{column: {(board, variant id): row}} and {column: [control rows with their run]}."""
    rows, controls = {}, {}
    for col, runs in COLS:
        rows[col], controls[col] = {}, []
        for run in runs:
            f = J / run / "detection.json"
            if not f.exists():
                continue
            d = json.loads(f.read_text())
            for r in d["rows"]:
                assert (r["board"], r["id"]) not in rows[col], f"{col}: {r['board']}/{r['id']} judged twice"
                rows[col][(r["board"], r["id"])] = {**r, "run": run}
            controls[col] += [{**c, "run": run} for c in d["controls"]]
    return rows, controls


def full(r):
    """Three judges, both orders."""
    return all(len(r["ballots"].get(j, "")) == 2 for j in ("j1", "j2", "j3"))


def cell(r):
    if r is None:
        return "—"
    pj = r["per_judge"]
    js = "".join(SHORT[pj[j]] if len(r["ballots"].get(j, "")) == 2 else "-" for j in ("j1", "j2", "j3"))
    panel = {"clean": "**clean**", "TIE": "tie", "defect": "**DEFECT**"}[r["panel"]] if full(r) else "no panel"
    return f"{panel} {js} {r['ballots_naming_defect']}/{r['ballots_total']}"


def tally(rs):
    fl = [r for r in rs if full(r)]
    pc = collections.Counter(r["panel"] for r in fl)
    oc = collections.Counter(r["per_judge"]["j1"] for r in rs if len(r["ballots"].get("j1", "")) == 2)
    return (f"{len(rs)}" + (f" ({len(fl)} with a panel)" if len(fl) != len(rs) else ""),
            f"{pc['clean']} / {pc['TIE']} / {pc['defect']}", f"{oc['clean']} / {oc['TIE']} / {oc['defect']}",
            f"{sum(r['ballots_naming_defect'] for r in rs)}/{sum(r['ballots_total'] for r in rs)}")


def render():
    man = json.loads((HERE / "manifest.json").read_text())
    rows, controls = load()
    var = [(b, v) for b in LAYERS for v in man["boards"][b]["variants"]]
    var.sort(key=lambda bv: (bv[1]["priority"], bv[1]["defect"], bv[1]["magnitude"], -LAYERS[bv[0]], bv[0]))
    L = ["### Per pair (47)", "",
         "Cell: panel verdict, then Opus / Sonnet / Fable each in both orders (C = prefers the clean board, "
         "t = TIE, D = prefers the defect, - = not judged in both orders), then ballots naming the defect.", "",
         "| defect | magnitude | prio | board | " + " | ".join(c for c, _ in COLS) + " |", "|---|---|---|---|---|---|---|"]
    for b, v in var:
        L.append(f"| {v['defect']} | {v['magnitude']} | {v['priority']} | {b} ({LAYERS[b]}L) | "
                 + " | ".join(cell(rows[c].get((b, v["id"]))) for c, _ in COLS) + " |")
    L += ["", "### Per class", "",
          "Per stimulus: pairs judged; three-judge panel clean / tie / prefers-defect; Opus alone in both orders "
          "clean / tie / defect; ballots naming the defect of ballots bought. Columns are separate instruments, "
          "never summed.", "",
          "| defect | prio | layers | " + " | ".join(f"{c}: pairs | panel | Opus | named" for c, _ in COLS) + " |",
          "|---|---|---|" + "---|" * (4 * len(COLS))]
    classes = list(dict.fromkeys((v["priority"], v["defect"]) for _, v in var))
    for prio, defect in classes + [(None, "ALL")]:
        for layers in (2, 4, None):
            cells = []
            for c, _ in COLS:
                rs = [r for (b, _), r in rows[c].items() if (defect == "ALL" or r["defect"] == defect)
                      and (layers is None or LAYERS[b] == layers)]
                cells += list(tally(rs)) if rs else ["0", "—", "—", "—"]
            if cells[0] == "0" and cells[4] == "0" and cells[8] == "0":
                continue
            L.append(f"| {defect} | {prio or ''} | {layers or 'all'} | " + " | ".join(cells) + " |")
    L += ["", "### Order consistency (a judge's two orders agree), per stimulus and board", "",
          "| stimulus | board | pairs | Opus | Sonnet | Fable |", "|---|---|---|---|---|---|"]
    for c, _ in COLS:
        for b in LAYERS:
            rs = [r for (bb, _), r in rows[c].items() if bb == b]
            if not rs:
                continue
            per = []
            for j in ("j1", "j2", "j3"):
                have = [r for r in rs if len(r["ballots"].get(j, "")) == 2]
                per.append(f"{sum(len(set(r['ballots'][j])) == 1 for r in have)}/{len(have)}" if have else "—")
            L.append(f"| {c} | {b} | {len(rs)} | " + " | ".join(per) + " |")
    L += ["", "### Identical controls, per stimulus and board", "",
          "| stimulus | board | run | controls | judges on every control | panel false preferences | "
          "a judge on a side in both orders | single ballots off TIE |", "|---|---|---|---|---|---|---|---|"]
    for c, _ in COLS:
        by = collections.defaultdict(list)
        for x in controls[c]:
            by[(x["board"], x["run"])].append(x)
        for (b, run), cs in sorted(by.items()):
            js = [j for j in ("j1", "j2", "j3") if all(len(x["per_judge_ballots"].get(j, "")) == 2 for x in cs)]
            names = " + ".join({"j1": "Opus", "j2": "Sonnet", "j3": "Fable"}[j] for j in js)
            bal = [ch for x in cs for s in x["per_judge_ballots"].values() for ch in s]
            L.append(f"| {c} | {b} | {run} | {len(cs)} | {names} | {sum(x['panel'] != 'TIE' for x in cs)} | "
                     f"{sum(v != 'TIE' for x in cs for v in x['per_judge'].values())} | "
                     f"{sum(ch != 'T' for ch in bal)} of {len(bal)} |")
    L += ["", "### Guard reading (Opus in both orders; plain stack on 2 layers, stack + tiles on 4)", "",
          "| defect | prio | 2-layer pairs: Opus clean / of | 4-layer pairs: Opus clean / of | reading | Opus misses | "
          "panel clean / of (pairs with a panel) |", "|---|---|---|---|---|---|---|"]
    for prio, defect in classes:
        got, miss, unsafe, panel = {2: [0, 0], 4: [0, 0]}, [], False, [0, 0]
        for b, v in var:
            if v["defect"] != defect:
                continue
            r = rows[GUARD_COL[LAYERS[b]]].get((b, v["id"]))
            if r is None or len(r["ballots"].get("j1", "")) != 2:
                miss.append(f"{b} {v['magnitude']} (not judged)")
                continue
            o = r["per_judge"]["j1"]
            got[LAYERS[b]][1] += 1
            got[LAYERS[b]][0] += o == "clean"
            unsafe |= o == "defect" or (full(r) and r["panel"] == "defect")
            if o != "clean":
                miss.append(f"{b} {v['magnitude']}" + (" (prefers the defect)" if o == "defect" else ""))
            if full(r):
                panel[1] += 1
                panel[0] += r["panel"] == "clean"
        n, k = got[2][1] + got[4][1], got[2][0] + got[4][0]
        reading = "UNSAFE" if unsafe else "caught" if k == n else "not caught" if k == 0 else "partly"
        L.append(f"| {defect} | {prio} | {got[2][0]} / {got[2][1]} | "
                 + (f"{got[4][0]} / {got[4][1]}" if got[4][1] else "—")
                 + f" | **{reading}** | {'; '.join(miss) or '—'} | {panel[0]} / {panel[1]} |")
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--md")
    a = ap.parse_args(argv)
    text = render()
    print(text)
    if a.md:
        Path(a.md).write_text(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())

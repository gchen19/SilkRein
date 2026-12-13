"""SR-2547 / SR-3113 — agreement per criterion on the second engineer ballot.

usage: criteria_table.py [--planted-ballots DIR]

Reads the committed `reasons_coded.json` (the engineer's answer and one-line reason per pair, coded
into criteria after the ballot, not blind) and the committed judge ballots, and prints: one row per
pair, then agree / tie-move / flip against the panel for the pairs that carry each code. A pair
carries every code its reason touches, so a pair is counted under more than one code and the rows
do not add up to the 19 judged pairs. The unjudged pair and the two controls are in no count.
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import anchor_lib as L  # noqa: E402
from score_ballot import classify  # noqa: E402

# code: (what the engineer's reason says, has prompts/judge_pcb.md words for it?, which words)
CODES = {
    "ORDER": ("compact / organised / cleaner layout", "yes", "3: compact, orderly placement"),
    "TRACE": ("45-degree or rounded bends", "yes", "3: bend at 45° or in curves rather than orthogonal jogs"),
    "WIDTH": ("track width sized to the current", "yes", "2: power paths wide"),
    "OPEN": ("a connection is missing", "yes", "1: anything that looks unrouted"),
    "PLANE": ("signal track or gap in an inner plane", "yes", "2: a solid ground return"),
    "VIAS": ("unnecessary vias", "yes", "3: few unnecessary vias"),
    "ROUTE": ("jagged connection to a part", "yes", "3: short direct tracks"),
    "SAME": ("the two boards cannot be told apart by eye", "yes", "If there is no real difference, answer TIE"),
    "POUR": ("ground pour as an emissions / noise measure", "against", "3: A ground pour is not a merit in itself"),
    "ACCESS": ("debug header reachable at the board side", "partly", "3: connectors on the board edge"),
    "MECH": ("compact only if the housing allows it", "no", ""),
    "DSIDE": ("decoupling caps on top or bottom makes no difference", "no", ""),
    "THIEV": ("copper thieving where copper is sparse", "no", ""),
    "NUM": ("asks for EM / PDN numbers instead of, or to confirm, the artwork", "no", ""),
}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--planted-ballots", default=str(L.PLANTED_BALLOTS))
    a = ap.parse_args(argv)
    coded = json.loads((HERE / "reasons_coded.json").read_text())
    by_id = {p["id"]: p for p in json.loads((HERE / "pairs.json").read_text())["pairs"]}
    rows = []
    for c in coded["pairs"]:
        unknown = set(c["codes"]) - set(CODES)
        if unknown:
            raise SystemExit(f"{c['pid']}: unknown codes {sorted(unknown)}")
        pair = by_id[c["pair"]]
        j = L.judge_votes(pair, L.NATURAL_BALLOTS, Path(a.planted_ballots))
        rows.append({**c, "class": pair["class"], "panel": j["panel"] if j else None,
                     "vs": classify(j["panel"], c["human"]) if j else ""})

    print("| pair | class | engineer | panel | vs panel | codes | prompt has words for | engineer's reason (verbatim) |")
    print("|---|---|---|---|---|---|---|---|")
    for r in rows:
        if r["class"] == "control":
            continue
        has = ", ".join(f"{c}: {CODES[c][1]}" for c in r["codes"])
        print(f"| {r['pid']} | {r['class']} | {r['human']} | {r['panel'] or '—'} | {r['vs'] or 'not judged'} | "
              f"{' '.join(r['codes'])} | {has} | {r['reason']} |")

    print()
    print("| code | the engineer's reason says | prompt has words | pairs | judged | agree / tie-move / flip | engineer TIE | pairs |")
    print("|---|---|---|---|---|---|---|---|")
    for code, (what, has, words) in CODES.items():
        rs = [r for r in rows if code in r["codes"]]
        judged = [r for r in rs if r["panel"]]
        c = collections.Counter(r["vs"] for r in judged)
        print(f"| {code} | {what} | {has}{' — ' + words if words else ''} | {len(rs)} | {len(judged)} | "
              f"{c['agree']} / {c['tie-move']} / {c['flip']} | {sum(r['human'] == 'TIE' for r in judged)} | "
              f"{' '.join(r['pid'] for r in rs)} |")
    for name, pick in (("every code the prompt has words for (yes)", lambda r: r["codes"] and all(CODES[c][1] == "yes" for c in r["codes"])),
                       ("at least one code the prompt lacks, or words against", lambda r: any(CODES[c][1] != "yes" for c in r["codes"]))):
        judged = [r for r in rows if r["panel"] and pick(r)]
        c = collections.Counter(r["vs"] for r in judged)
        print(f"| pairs with {name} | | | | {len(judged)} | {c['agree']} / {c['tie-move']} / {c['flip']} | "
              f"{sum(r['human'] == 'TIE' for r in judged)} | {' '.join(r['pid'] for r in judged)} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())

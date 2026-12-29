"""Turn the builds of ``run.py`` into the results: one row per build, one per failure (#812).

    python collect.py OUT RESULTS

Writes ``RESULTS/results.json`` (no paths, no circuit) and prints the tables. A failure is what
PROTOCOL.md section 6 says: a scorer row above its original's, or a build with no schematic. A build
folder without ``build.json`` (a run cut off, or still going) stops the collection, and so does a
delivered build without ``score.json``.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

DRAWING = ("body_body", "text_body", "text_text", "wire_text", "wire_body", "crossings", "wire_overlap")
SLOTS, ARMS = ("S", "M1", "M2", "L", "H"), ("shipped", "relaxed", "open")


def _load(path: Path) -> dict:
    return json.loads(path.read_text()) if path.is_file() else {}


def failures(score: dict) -> dict[str, int]:
    """``{kind: how many more than the original}``; an unchecked section is a failure too."""
    net, erc, drawing = (score.get(k) or {} for k in ("netlist", "erc", "drawing"))
    out = {}
    if not net.get("checked"):
        out["netlist_unchecked"] = 1
    for kind in ("parts_missing", "parts_extra", "pins_missing", "pins_extra", "values_changed"):
        out[kind] = len(net.get(kind) or ())
    out |= {kind: net.get(kind) or 0 for kind in ("shorts", "opens")}
    if not erc.get("checked"):
        out["erc_unchecked"] = 1
    out["new_errors"] = erc.get("new_errors") or 0
    out["new_warnings"] = erc.get("new_warnings") or 0
    if not drawing.get("delta"):
        out["drawing_unchecked"] = 1
    out |= {k: max(0, (drawing.get("delta") or {}).get(k) or 0) for k in DRAWING}
    return {k: n for k, n in out.items() if n}


def row(home: Path) -> dict:
    """One build, as plain numbers."""
    build, score, result = (_load(home / f) for f in ("build.json", "score.json", "result.json"))
    arm, repeat = home.name.rsplit("_", 1)
    delivered = build.get("stage") == "done"
    refusal = build.get("error") or (build.get("intake") or {}).get("reason") or ""
    said = {"slot": home.parent.name, "arm": arm, "repeat": int(repeat), "delivered": delivered,
            "stage": build.get("stage"), "seconds": build.get("seconds"),
            "refusal": " ".join(re.sub(r"/\S*/", "", refusal)[:300].split()) or None,
            "drawn_by": (result.get("sheet_layout") or {}).get("drawn_by")}
    if not score:
        return said
    kinds = failures(score)
    clean_checks = not any(k.endswith("_unchecked") for k in kinds)
    return {**said, "failures": kinds,
            "faithful": delivered and clean_checks and bool(score["netlist"].get("equivalent"))
            and not kinds.get("new_errors"),
            "as_clean": delivered and clean_checks and not any(k in kinds for k in DRAWING),
            "original": {k: score["drawing"]["original"].get(k) for k in DRAWING}
            if "drawing_unchecked" not in kinds else None,
            "candidate": {k: score["drawing"]["candidate"].get(k) for k in DRAWING}
            if "drawing_unchecked" not in kinds else None}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out", type=Path)
    parser.add_argument("results", type=Path)
    a = parser.parse_args()
    homes = [h for s in SLOTS for arm in ARMS for h in sorted((a.out / s).glob(f"{arm}_*"))]
    unfinished = [f"{h.parent.name}/{h.name}" for h in homes if not (h / "build.json").is_file()]
    if unfinished:
        raise SystemExit(f"no build.json in {', '.join(unfinished)}: the results would leave them out")
    rows = [row(h) for h in homes]
    unscored = [f"{r['slot']}/{r['arm']}_{r['repeat']}" for r in rows if r["delivered"] and "failures" not in r]
    if unscored:
        raise SystemExit(f"no score.json for the delivered {', '.join(unscored)}: `run.py score` makes it from the sheet")
    a.results.mkdir(parents=True, exist_ok=True)
    (a.results / "results.json").write_text(json.dumps(rows, indent=1) + "\n")
    print("| project | run | sheet | by | seconds | faithful | as clean | above the original |")
    print("|---|---|---|---|---|---|---|---|")
    for r in rows:
        more = ", ".join(f"{k} +{n}" for k, n in r.get("failures", {}).items()) or "-"
        print(f"| {r['slot']} | {r['arm']} {r['repeat']} | {'yes' if r['delivered'] else 'no'} | "
              f"{r['drawn_by'] or '-'} | {r['seconds']} | {r.get('faithful', False)} | "
              f"{r.get('as_clean', False)} | {more if r['delivered'] else (r['refusal'] or more)[:110]} |")


if __name__ == "__main__":
    main()

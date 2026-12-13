#!/usr/bin/env python3
"""SR-1548 — put the picks the ruler flip MOVED in front of the blind judges.

The probe (``probe_1548_flip.py``) says which fixtures change pick and what the two
frames think of the change. Whether the new sheet actually reads better is a
preference question, so it goes to the same instrument as SR-1554's baseline: both
emits rendered at one scale, composed side by side in a reproducible coin-flip
order, exported blind (key-only file names), judged by two independent judges with
the second seeing the pair mirrored.

    python scripts/adjudicate_1548_movers.py sheet --rows probe.jsonl --out <dir>
    python scripts/adjudicate_1548_movers.py judge <dir>/movers.jsonl --export [--slot vlm_b]
    python scripts/adjudicate_1548_movers.py judge <dir>/movers.jsonl --ingest a.jsonl ...
    python scripts/adjudicate_1548_movers.py report <dir>/movers.jsonl

``off`` is the recorded pick (what ships today), ``on`` the pick under the adopted
ruler. Accept a mover only where the judges do not prefer ``off``.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
for p in (str(PKG), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import audit_selector_vlm as A  # noqa: E402  (the shared render/judge machinery)


def build(args) -> int:
    from kicad_mcp.authoring.sch_gd.verification.golden import emit_fixed

    out_dir = Path(args.out)
    sheets, panels, pairs = out_dir / "sheets", out_dir / "panels", out_dir / "pairs"
    rows_in = [json.loads(line) for line in Path(args.rows).read_text().splitlines() if line.strip()]
    movers = [r for r in rows_in if r.get("moved") and not r.get("error")]
    rows = []
    for r in movers:
        fx = r["fixture"]
        arms = {}
        for arm, combo in (("off", r["off_combo"]), ("on", r["on_combo"])):
            sch = sheets / fx / f"{arm}.kicad_sch"
            sch.parent.mkdir(parents=True, exist_ok=True)
            if not sch.exists():
                sch.write_text(emit_fixed(fx, combo))
            arms[arm] = sch
        key = A.row_key(fx, "off_vs_on", A._sha(arms["off"]), A._sha(arms["on"]))
        left, right = A.side_order(key, "off", "on")
        lp, rp = (A.render_panel(arms[s], panels / fx / f"{s}.png", dpi=args.dpi)
                  for s in (left, right))
        img = pairs / f"{fx}__off_vs_on__{key}.png"
        if not img.exists():
            A.compose_pair(lp, rp, img)
        rows.append({"key": key, "fixture": fx, "comparison": "off_vs_on",
                     "left": left, "right": right,
                     "off_combo": r["off_combo"], "on_combo": r["on_combo"],
                     "lex": {"off": {"pinned": r["off_lex_pinned"], "ruler": r["off_lex_ruler"]},
                             "on": {"pinned": r["on_lex_pinned"], "ruler": r["on_lex_ruler"]}},
                     "image": str(img), "panels": {"left": str(lp), "right": str(rp)},
                     "vlm": None, "vlm_b": None})
        print(f"{fx:<34} {left}|{right}  {img.name}", flush=True)
    sheet = out_dir / "movers.jsonl"
    A._write_jsonl(sheet, rows)
    print(f"\n{len(rows)} movers -> {sheet}")
    return 0


def report(args) -> int:
    rows = A._read_jsonl(Path(args.sheet))
    print("| fixture | ruler lex off -> on | judges | confidence | reason |")
    print("|---|---|---|---|---|")
    counts = {"on": 0, "off": 0, "tie": 0, "contested": 0, "unjudged": 0}
    for r in sorted(rows, key=lambda r: r["fixture"]):
        c = A.consensus(r)
        if c is None:
            verdict, conf, reason = "unjudged", "", ""
            counts["unjudged"] += 1
        elif c.get("contested"):
            verdict, conf, reason = "contested", "", " / ".join(str(x) for x in c["reasons"])
            counts["contested"] += 1
        else:
            verdict = {"left": r["left"], "right": r["right"], "tie": "tie"}[c["prefer"]]
            conf, reason = c["confidence"], c["reason"]
            counts[verdict] += 1
        print(f"| {r['fixture']} | {r['lex']['off']['ruler']} -> {r['lex']['on']['ruler']} "
              f"| **{verdict}** | {conf} | {reason} |")
    print(f"\njudges prefer the NEW pick on {counts['on']}, the OLD pick on {counts['off']}, "
          f"tie {counts['tie']}, contested {counts['contested']}, unjudged {counts['unjudged']}")
    print("\nAccept the flip where the judges do not prefer `off`; a preferred `off` is a "
          "regression the flip must fix or the record must name.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("sheet", help="emit + render the moved picks")
    b.add_argument("--rows", required=True, help="probe_1548_flip.py JSONL")
    b.add_argument("--out", required=True)
    b.add_argument("--dpi", type=int, default=A.DEFAULT_DPI)
    j = sub.add_parser("judge", help="blind export / ingest (shared with SR-1554)")
    j.add_argument("sheet")
    j.add_argument("--export", action="store_true")
    j.add_argument("--batch", type=int, default=20)
    j.add_argument("--ingest", nargs="+")
    j.add_argument("--slot", choices=A.SLOTS, default="vlm")
    j.add_argument("--model", default="claude-opus-5")
    j.add_argument("--limit", type=int, default=0)
    r = sub.add_parser("report", help="per-mover verdicts")
    r.add_argument("sheet")
    a = ap.parse_args(argv)
    return {"sheet": build, "judge": A.judge, "report": report}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())

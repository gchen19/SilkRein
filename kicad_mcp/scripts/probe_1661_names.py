#!/usr/bin/env python3
"""SR-1661 — does the ink ruler's pick actually LOSE net names?

SR-1548 step 2 showed ``port_labels`` dropped from 5 of 7 moved picks, and a blind
judge noticing a missing SCL label on one of them. That is a judgement. This asks
the selector's OWN metric: ``_dropped_port_nets`` — the external-interface nets a
build emitted no label for.

For each fixture, emit the combo that ships today and the combo the ink ruler picks
(both from SR-1548's recorded probe rows) and report the dropped-port set of each. A
name the old pick carries and the new one does not is the defect this issue is about,
measured without a judge::

    python scripts/probe_1661_names.py --rows design/sch_gd_1548_flip_2026-09-19/probe_full.jsonl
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


def dropped_for(fixture: str, combo: dict) -> tuple[set, int]:
    """``(dropped port nets, label count)`` for ``fixture`` built under ``combo``."""
    from kicad_mcp.authoring.sch_gd.layer3_judgment.detectors import _dropped_port_nets
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    from kicad_mcp.authoring.sch_gd.verification.golden import load_spec

    spec = load_spec(fixture)
    from kicad_mcp.authoring.sch_gd.glue import parse_spec
    circuit = parse_spec(spec, strict=False)
    res = cached_run_once(spec, combo)
    labels = sum(1 for lb in getattr(res.geometry, "labels", []) or [])
    return set(_dropped_port_nets(res, circuit)), labels


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", required=True, help="SR-1548 probe_full.jsonl")
    ap.add_argument("--fixture", help="just this one")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    rows = [json.loads(line) for line in Path(a.rows).read_text().splitlines() if line.strip()]
    movers = [r for r in rows if r.get("moved") and not r.get("error")
              and (not a.fixture or r["fixture"] == a.fixture)]
    out_rows = []
    print(f"{'fixture':<34}{'names lost by the ink pick':<44}off/on labels")
    for r in movers:
        fx = r["fixture"]
        try:
            off_drop, off_n = dropped_for(fx, r["off_combo"])
            on_drop, on_n = dropped_for(fx, r["on_combo"])
        except Exception as e:  # one fixture's crash is one row
            print(f"{fx:<34}ERROR {type(e).__name__}: {e}")
            continue
        lost = sorted(on_drop - off_drop)
        row = {"fixture": fx, "off_dropped": sorted(off_drop), "on_dropped": sorted(on_drop),
               "lost_names": lost, "off_labels": off_n, "on_labels": on_n,
               "off_combo": r["off_combo"], "on_combo": r["on_combo"]}
        out_rows.append(row)
        print(f"{fx:<34}{(', '.join(lost) or '—'):<44}{off_n}/{on_n}")
    if a.out:
        Path(a.out).write_text("".join(json.dumps(r) + "\n" for r in out_rows))
    lost_total = sum(len(r["lost_names"]) for r in out_rows)
    print(f"\n{len(out_rows)} movers; {sum(1 for r in out_rows if r['lost_names'])} lose a port "
          f"name; {lost_total} net name(s) lost in total")
    return 0


if __name__ == "__main__":
    sys.exit(main())

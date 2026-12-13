#!/usr/bin/env python3
"""SR-1698 — WHICH selection stage moved the pick, and which net NAMES it cost.

`probe_1661_why.py` traces the lever fold. This traces everything AFTER it: the
tail of ``select_lever_combo_registry`` has four stages that can still move the
pick — the family rescue, the (opt-in) diagnose guard, the SR-997 short floor and
the SR-1596/SR-1679 ship-frame LETHAL floor — and an issue that blames the wrong one
sends its fix to the wrong module (SR-1698 blamed the rescue; the stage was the
LETHAL floor, and it was right to fire).

Every event is logged with the combos on both sides, plus ``_dropped_port_nets``
of every combo the selection BUILT, measured on the SHIPPED build
(``cached_run_once``) rather than the sweep's candidate frame — a name is only
lost if the reader does not get it.

    python scripts/probe_1698_stages.py --fixture lm2662 --ruler ink

Cost is one full selection (seconds to ~1 h, fixture- and load-dependent; see
``design/sch_gd_selector_naming_kickoff_2026-09-20.md`` §4).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
for p in (str(PKG), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

#: Tail stages worth tracing, by the registry attribute that implements each.
#: Absent names are skipped, so this runs against a tree where a stage has been
#: renamed or moved out (e.g. SR-1692's `lethal_floor` split) instead of crashing.
TRACED = ("_fold", "_pick_raises_shorts", "_default_is_lethal_cleaner",
          "_ship_shorts_cleaner")


def run(fixture: str, ruler: str) -> dict:
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd import registry, scoring
    from kicad_mcp.authoring.sch_gd.layer3_judgment.detectors import _dropped_port_nets
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    from kicad_mcp.authoring.sch_gd.verification.golden import load_spec, select_combo

    if ruler == "ink":
        # NB the flag also changes the SHIPPED build, not just the selector's
        # scoring (in-pipeline scorer passes read it) — set it before building.
        scoring.SELECTOR_INK_RULER = True
    spec = load_spec(fixture)
    circuit = parse_spec(spec, strict=False)
    events: list[dict] = []

    def names(combo) -> list | str:
        try:
            return sorted(_dropped_port_nets(cached_run_once(spec, combo), circuit))
        except Exception as e:                      # a probe never decides a pick
            return f"error {e!r}"

    def wrap(name: str) -> None:
        real = getattr(registry, name)

        def traced(*args, **kw):
            r = real(*args, **kw)
            ev = {"fn": name}
            if name == "_fold":
                ev["seed"] = sorted(args[4][0])
                ev["out"] = sorted(r[0])
            elif name == "_ship_shorts_cleaner":
                ev["alt"] = sorted(args[1])
                ev["chosen"] = sorted(args[2])
                ev["ret"] = r
            else:
                ev["combo"] = sorted(args[1])
                ev["ret"] = r
            events.append(ev)
            return r
        setattr(registry, name, traced)

    real_pick = registry._pick_best_lever_run

    def pick_traced(runs):
        events.append({"fn": "base_runs", "combos": [sorted(t[0]) for t in runs],
                       "lex": [list(t[3]) for t in runs]})
        return real_pick(runs)

    registry._pick_best_lever_run = pick_traced
    for n in TRACED:
        if hasattr(registry, n):
            wrap(n)

    t0 = time.time()
    reg_pick = registry.select_lever_combo_registry(spec)
    final = select_combo(fixture)                # + the SR-102 rescue (memo hit)
    secs = round(time.time() - t0)

    combos = {tuple(sorted(e["out"])) for e in events if e["fn"] == "_fold"}
    for e in events:
        if e["fn"] == "base_runs":
            combos |= {tuple(c) for c in e["combos"]}
    combos |= {(), tuple(sorted(reg_pick)), tuple(sorted(final))}
    return {"fixture": fixture, "ruler": ruler, "secs": secs,
            "registry_pick": sorted(reg_pick), "final": sorted(final),
            "events": events,
            "dropped": {"+".join(c) or "{}": names({k: True for k in c})
                        for c in sorted(combos)},
            "dropped_final": names(final)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixture", required=True)
    ap.add_argument("--ruler", choices=("off", "ink"), default="ink")
    ap.add_argument("--out", help="append the row as JSONL")
    a = ap.parse_args(argv)
    row = run(a.fixture, a.ruler)
    print(json.dumps(row, indent=1, default=str))
    if a.out:
        with open(a.out, "a") as fh:
            fh.write(json.dumps(row, default=str) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

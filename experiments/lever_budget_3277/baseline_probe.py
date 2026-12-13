"""SR-3277 — time ONE baseline candidate pass (``{}``) per case build, nothing else.

A quick calibration point for the pin model: ``_build_candidate(spec, circuit, {})``
on each build's spec, in a fresh process per case, without the rest of the search.

    PYTHONPATH=<tree>/kicad_mcp <venv>/bin/python baseline_probe.py [case ...]
"""
from __future__ import annotations

import json
import os
import sys
import time

import kicad_mcp  # noqa: F401 — puts the silkroute packages on the path
from silkroute.parts.authoring.pcb.spec_parse import parse_spec
from silkroute.schematic.authoring.sch_gd.selection import _build_candidate
from silkroute.parts.authoring.symbol_text import symbol_snapshot

HERE = os.path.dirname(os.path.abspath(__file__))
for case in sys.argv[1:]:
    seen = set()
    for b in json.load(open(os.path.join(HERE, "cases", f"{case}.json")))["builds"]:
        spec = b["spec"]
        parts = len(spec["parts"])
        pins = sum(len(n.get("nodes", ())) for n in spec["nets"])
        if (parts, pins) in seen or len({p.get("sheet") for p in spec["parts"]}) > 1:
            continue
        seen.add((parts, pins))
        t0 = time.perf_counter()
        with symbol_snapshot():
            _build_candidate(spec, parse_spec(spec, strict=False), {})
        print(f"{case} #{b['n']}: parts {parts}, pins {pins}, baseline pass "
              f"{time.perf_counter() - t0:.1f} s, load {os.getloadavg()[0]:.1f}", flush=True)

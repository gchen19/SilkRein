"""#93 (after SR-3463) — count ``glue._run_once`` calls and CPU, and collect the open-lanes trace.

Imported by ``golden_one.py`` and ``panel_chain.py`` after ``kicad_mcp`` (which puts
the tree's ``packages/*/src`` on the path). The counter rebinds every module-level
name bound to ``glue._run_once`` (the same method as the SR-3463 bisect probe and
``experiments/build_latency_3260/replay.py``'s ``run_once_calls``), so nested passes
count too. CPU is user+sys of this process and its children (kicad-cli).
"""
from __future__ import annotations

import os
import sys

STATE = {"n": 0}


def variant() -> dict:
    from silkroute.schematic.authoring.sch_gd import open_lanes as ol
    return {"skip_prior": getattr(ol, "SKIP_PRIOR_REFUSED", None)}


def install() -> None:
    from kicad_mcp.tools import authoring  # noqa: F401 — import the whole surface first
    from silkroute.schematic.authoring.sch_gd import (  # noqa: F401
        glue, open_lanes, registry, registry_select, selection)
    from silkroute.schematic.authoring.sch_gd.verification import golden  # noqa: F401
    orig = glue._run_once

    def counted(*a, **k):
        STATE["n"] += 1
        return orig(*a, **k)

    for mod in list(sys.modules.values()):
        name = getattr(mod, "__name__", "") or ""
        if not name.startswith(("kicad_mcp", "silkroute")):
            continue
        for attr, val in list(vars(mod).items()):
            if val is orig:
                setattr(mod, attr, counted)
    open_lanes.TRACE = []


def cpu() -> float:
    t = os.times()
    return t[0] + t[1] + t[2] + t[3]


def take_trace() -> list:
    from silkroute.schematic.authoring.sch_gd import open_lanes
    out = list(open_lanes.TRACE or [])
    open_lanes.TRACE = []
    return out

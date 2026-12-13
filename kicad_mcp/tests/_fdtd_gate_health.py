"""Is an FDTD gate's solve one to grade at all? (SR-3352)

A solver-tier gate reads a number off a spectrum. Before that number means
anything the RUN has to be one. The stub-notch gate used to infer that from
the S-parameters alone (``max <= +0.5 dB``) and passed a run whose energy had
climbed 40.75 dB back to the excitation peak, because its spectrum cleared
the ceiling by 0.28 dB; with laminate loss in, a diverging run's spectrum
does not come near 0 dB at all.

:func:`run_health_misses` is the check both distributed-element gates make
first: the product's own trust rule
(:func:`kicad_mcp.openems.sparams.health_verdict` — passivity, a parsed
engine log, the excitation covered, and an energy tail under
``RISING_TAIL_MAX_DB`` = 18 dB) plus a refusal of the verdicts that are no
evidence about the tail at all.

**Why not "any ``rising`` verdict fails".** That was tried (SR-3352) and is a
coin flip on these boards. The engine calls a tail ``rising`` above +1 dB,
from energy samples taken on a wall-clock cadence. These resonant boards do
not ring down inside their windows: the energy sits at -25..-30 dB and
wobbles by 2-3 dB, so the same solve — same spectrum to the last printed
digit — read -1.06 dB one time and +2.99 dB the next. Across 23 healthy PML
solves of the stub notch the tail ran -3.3..+3.0 dB and 7 were flagged
``rising``; across the 4 diverging MUR solves it ran +27.2..+40.8 dB. The
18 dB line (calibrated in ``sparams`` on other boards: benign up to 14.25,
broken from 21.3) sits in the middle of that gap.
"""
from __future__ import annotations

#: Engine verdicts that say nothing was measured about the energy tail.
NO_EVIDENCE = ("undersampled", "coverage_unknown", "no_samples", "aborted")


def run_health_misses(result: dict) -> list[str]:
    """Why ``result`` (a ``simulate_ports`` / ``run_two_port`` dict) is not a
    run to grade — empty when it is."""
    from kicad_mcp.openems.sparams import health_verdict

    hv = health_verdict(result)
    misses = list(hv["reasons"])
    verdict = hv["engine_verdict"]
    if verdict in NO_EVIDENCE and not any("engine" in m for m in misses):
        engine = result.get("engine_health") or {}
        misses.append(
            f"engine verdict {verdict!r} (stopped at step "
            f"{engine.get('last_timestep')}) — nothing was measured about "
            "the energy tail, and a gate that cannot tell is not a pass")
    return misses


def health_record(result: dict) -> dict:
    """The few figures of a run worth printing beside a gate's reading."""
    engine = result.get("engine_health") or {}
    mesh = result.get("mesh") or {}
    s_db = result.get("s_db") or {}
    return {
        "verdict": engine.get("verdict"),
        "tail_slope_db": engine.get("tail_slope_db"),
        "final_energy_db": engine.get("final_energy_db"),
        "last_timestep": engine.get("last_timestep"),
        "max_s_db": {k: round(float(max(v)), 3) for k, v in s_db.items() if v},
        "mesh_lines": mesh.get("lines"),
        "cells": mesh.get("estimated_cells"),
        "engine_s": engine.get("engine_s"),
    }

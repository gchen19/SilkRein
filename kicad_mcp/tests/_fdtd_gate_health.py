"""Is an FDTD gate's solve one to grade at all? (SR-3352)

A solver-tier gate reads a number off a spectrum. Before that number means
anything the RUN has to be one. The stub-notch gate used to infer that from
the S-parameters alone (``max <= +0.5 dB``) and passed a run whose energy had
climbed 40.75 dB back to the excitation peak, because its spectrum cleared
the ceiling by 0.28 dB; with laminate loss in, a diverging run's spectrum
does not come near 0 dB at all.

:func:`run_health_misses` is the check every solver-tier gate makes first
(#257; it started on the two distributed-element gates): the product's own
gate rule (:func:`silkroute.em.openems.run_health.run_misses` — passivity of
every S-parameter sample the result keeps, a parsed engine log, the
excitation covered, an energy that did not end at its peak, a tail under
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
18 dB line (broken from 21.3 on another board) sits in that gap.
"""
from __future__ import annotations

#: Engine verdicts that say nothing was measured about the energy tail.
#: (The product's tuple, :data:`silkroute.em.openems.run_health.NO_EVIDENCE`.)
NO_EVIDENCE = ("undersampled", "coverage_unknown", "no_samples", "aborted")


def run_health_misses(result: dict, *, resonator: bool = False) -> list[str]:
    """Why ``result`` (any solver result carrying ``engine_health``) is not a
    run to grade — empty when it is.

    Since #257 this is the product's own gate rule,
    :func:`silkroute.em.openems.run_health.run_misses`: passivity of every
    S-parameter sample the result carries (``s_db``, ``s11_db`` / ``s21_db``,
    the mixed-mode blocks, a far-field rig's ``s11_lin``) plus the engine's
    energy trace, refusing the verdicts that measured nothing. Every
    ``@pytest.mark.openems`` gate calls it before its reading
    (``test_openems_gate_health_257.py`` holds them to that). ``resonator``
    is for a closed cavity read for its poles (``run_cavity_point``): no
    passivity ceiling, the rest stands (``ended_at_peak`` too, since #284).
    """
    from silkroute.em.openems.run_health import run_misses

    return run_misses(result, refuse_no_evidence=True, resonator=resonator)


def assert_run_healthy(result: dict, *, resonator: bool = False) -> None:
    """Fail a gate whose run is not one to grade (#257), naming why and the
    run's figures — call it before the gate reads anything off ``result``."""
    misses = run_health_misses(result, resonator=resonator)
    assert not misses, {"run_health": misses, **health_record(result)}


def health_record(result: dict) -> dict:
    """The few figures of a run worth printing beside a gate's reading."""
    engine = result.get("engine_health") or {}
    mesh = result.get("mesh") or {}
    from silkroute.em.openems.run_health import spectrum_db

    s_db = spectrum_db(result)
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


def grade_every_run(monkeypatch) -> list[dict]:
    """Grade every engine run a tool makes, as it is made; returns the list the runs
    are added to. For a tool whose answer does not carry the raw run."""
    from silkroute.em.openems import run_ports
    real, seen = run_ports.simulate_ports, []

    def graded(*a, **k):
        out = real(*a, **k)
        assert_run_healthy(out)
        seen.append(out)
        return out
    monkeypatch.setattr(run_ports, "simulate_ports", graded)
    return seen

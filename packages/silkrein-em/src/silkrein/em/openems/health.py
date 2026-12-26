"""Issue SR-288 — first-class numeric health from the openEMS engine log.

The measured lesson behind this module (four full-length solar_charger runs,
each with a *clean solver exit* and wrong-or-NaN S-params): exit codes say
nothing, and the ±2 dB passivity tripwire on the final S-params is a blunt
instrument — it fires long after the run stopped being trustworthy and says
nothing about *why*. The engine itself already tells the story: openEMS
prints an energy sample every few seconds (``Energy: ~4.07e-17 (-38.66dB)``,
dB relative to the run's peak energy) and stops early when the decay reaches
``EndCriteria``. A healthy absorbing-boundary run decays monotonically to the
criteria; a borderline MUR run rings without decaying; an unstable one grows.

Two pieces:

* :func:`run_engine_logged` — run ``FDTD.Run`` with the C++ engine's
  stdout/stderr captured to ``<sim_path>/openems_engine.log`` (fd-level
  redirect: the engine writes from C++, ``sys.stdout`` games don't see it),
  then parse the log. The file stays on disk next to the field dumps, so a
  long run can be watched with ``tail -f`` and post-mortemed after.
* :func:`parse_engine_log` — pure text → health dict (unit-testable without
  the solver). Verdicts: ``"decayed"`` (reached the end criteria),
  ``"ringing"`` (ran out of timesteps still above criteria but not growing —
  resonant structures do this honestly), ``"under_integrated"`` (the
  timestep budget didn't even cover 3× the excitation — the S-params are
  source tail, not physics; the measured first-SR-288-run failure), and
  ``"rising"`` (late-time energy trend upward). Two verdicts exist purely to
  say *not enough evidence* rather than guess — ``"coverage_unknown"`` and
  ``"undersampled"``, both ``healthy: None`` (issue SR-871). Rising is a *flag*,
  not a conviction (``healthy: None``): a resonant board that has not rung down
  wobbles by up to +3 dB between samples on a healthy run (SR-3352). Growth
  that ends the run at its peak energy is ``ended_at_peak``, which the gates
  refuse, resonators included (#284). A rising verdict means *ask the gate
  rule* (:mod:`.run_health`), an under_integrated one means *discard*.

Scope honesty: parsing is tolerant of format drift (returns
``parsed: False`` rather than raising) and the tail-trend threshold is a
gross tripwire (+1 dB of raw-energy growth over the final quarter), tuned to
catch tens-of-dB divergence, not to grade marginal runs.
"""
from __future__ import annotations

import contextlib
import math
import os
import re
import sys
from pathlib import Path
from typing import Optional

from .solve_lock import ABORT_FILE, SolveAborted, engine_run
from .workdir import EnergyNeverDecayed, preserve_cwd

__all__ = ["ENERGY_SAMPLE_SLACK_DB", "EnergyNeverDecayed", "budget_timesteps",
           "conductor_fallback", "ended_at_peak", "engine_call",
           "measure_excitation_timesteps", "never_decayed_refusal",
           "parse_engine_log", "parse_excitation_probe", "run_engine_logged"]

#: Slack on a printed energy figure, in dB, for the interval between two
#: progress samples. It is the allowance ``reached_end_criteria`` has always
#: had (a run within 0.5 dB of ``EndCriteria`` at its last sample reached it),
#: and since SR-3499 also how close to its peak a run's last sample has to be to
#: count as "ended at its peak". One number, not a second tunable.
ENERGY_SAMPLE_SLACK_DB = 0.5

# One engine progress sample, e.g. (note the space the engine prints
# between the sign and the digits — "(- 0.00dB)"; the first measured real
# log had zero matches without it):
# [@    16m43s] Timestep:        18928 || Speed:  100.3 MC/s
#     (4.402e-02 s/TS) || Energy: ~4.76e-16 (- 0.00dB)   <- one physical line
_ENERGY_RE = re.compile(
    r"Timestep:\s*(\d+).*?Energy:\s*~?\s*([0-9.eE+-]+)\s*"
    r"\(\s*(-?)\s*([0-9.]+)\s*dB\)")
# "Excitation signal length is: 54241 timesteps (1.14594e-09s)" — the trap
# that burned the first SR-288 run: dt collapsed, the excitation alone ate
# 54k of 60k timesteps, and the S-params were source tail, not physics.
_EXCITE_RE = re.compile(r"Excitation signal length is:\s*(\d+)\s*timesteps")
# The engine's warning (cerr, excitation.cpp — "pusle" is its spelling) when
# the pulse is longer than the run's nr_timesteps and is cut to it; the
# "signal length" line above then states the CUT length (#430).
_EXCITE_CUT_RE = re.compile(
    r"Requested excitation pu(?:ls|sl)e would be\s*(\d+)\s*timesteps or\s*"
    r"([0-9.eE+-]+)\s*s long")

# How far the run ACTUALLY integrated. The progress lines above are printed on
# a wall-clock cadence (~4 s), so on a short run the last one lands wherever
# the clock happened to tick — it is a *lower bound* on the integration
# length, never the end of it (issue SR-871: a 7.9 s run printed one sample at
# timestep 31360 of the 60000 it actually ran). These two lines are the
# engine's own statements of fact and do not move with machine load:
#   "Time for 60000 iterations with 31152.00 cells : 7.86 sec"   (on completion)
#   "Max. number of timesteps: 60000 ( --> 5.33 * Excitation signal length)"
#     + "RunFDTD: Warning: Max. number of timesteps was reached ..."
_ITERATIONS_RE = re.compile(r"Time for\s+(\d+)\s+iterations")
# The same completion line read for its TIME, plus the engine's mean speed
# (SR-2366): "Time for 60000 iterations with 31152.00 cells : 7.86 sec" and
# "Speed: 237.75 MCells/s". A tune prunes the losing solves' folders and logs
# (SR-2199), so these are copied onto the history row while the log exists.
_ENGINE_TIME_RE = re.compile(
    r"Time for\s+(\d+)\s+iterations with\s+([0-9.eE+]+)\s+cells\s*:\s*"
    r"([0-9.eE+]+)\s*sec")
_ENGINE_SPEED_RE = re.compile(r"Speed:\s*([0-9.eE+]+)\s*MCells/s")
_MAX_TS_RE = re.compile(r"Max\. number of timesteps:\s*(\d+)")
_MAX_TS_HIT_RE = re.compile(r"Max\. number of timesteps was reached")
# What the engine prints when it finds the ABORT file (openems.cpp,
# CheckAbortCond) — the cooperative stop :mod:`.solve_lock` uses (SR-2191).
_ABORT_RE = re.compile(r'Found file "ABORT", aborting simulation')

# openEMS drops a primitive that catches no field component and says so once,
# during setup: "Unused primitive (type: Box) detected in property: patch!".
# It then simulates the structure WITHOUT it and exits perfectly cleanly —
# issue SR-583's far-field control lost its whole radiator this way and still
# returned a plausible-looking pattern.
_UNUSED_PRIM_RE = re.compile(
    r"Unused primitive \(type: (\w+)\) detected in property: (\S+?)!")
#: The material of clearances that others cover but for a hair (#659): such a primitive
#: with no cell is no loss, and is not listed.
SLIVER_PREFIX = "covered_clearance_"
#: Solder-mask detail as :mod:`.mask_coat` names it: the coat over a piece of copper, or
#: an opening. One narrower than the mesh gets no cell; the copper under it is in the
#: solve, so it is listed apart (#717). The coat over the laminate is not one: it covers
#: the board, and a solve without it is a solve without the mask.
MASK_DETAIL_RE = re.compile(r"mask_\w+_(?:copper_[ab]|opening)")

# Issue SR-1613: openEMS's conducting-sheet extension is a SURFACE-impedance
# model — it applies only to a 2-D primitive and, handed a 3-D one, silently
# grades that primitive as PEC. It says so once per Yee edge the primitive
# covers (93,516 lines on one SR-767 gate solve), then exits clean; before this
# nothing read it, so a σ = 5.8e7 verdict was a PEC verdict that said "lossy".
#   "Operator_Ext_ConductingSheet::BuildExtension: A conducting sheet primitive
#    (ID: 1) with dimension: 3 found, fallback to PEC!"
# and the extension's other two fallbacks, which it prints the same way:
#   "...: Warning: Zero conductivity or thickness detected... fallback to PEC!"
#   "...(): Error, conductor thickness, conductivity or max. simulation
#    frequency of interest is too high! Check parameter!"
_SHEET_DIM_FALLBACK_RE = re.compile(
    r"A conducting sheet primitive \(ID: (\d+)\) with dimension: (\d+) found, "
    r"fallback to PEC")
_SHEET_ZERO_FALLBACK_RE = re.compile(
    r"ConductingSheet::BuildExtension: Warning: Zero conductivity or thickness")
_SHEET_PARAM_ERROR_RE = re.compile(
    r"ConductingSheet::BuildExtension\(\): Error, conductor thickness")


def conductor_fallback(text: str) -> dict:
    """How much declared conducting-sheet copper the engine graded as PEC
    (issue SR-1613) — pure text → counts, solver-free.

    ``lines`` is the number of fallback messages (one per affected Yee edge),
    ``primitives`` the number of distinct primitive IDs that fell back on
    dimension, ``dimensions`` the dimensions the engine saw on them (``[3]`` is
    the extruded-copper bug), ``zero_param_lines`` the edges that fell back on
    a zero σ or thickness, and ``param_error_lines`` the edges whose
    σ·thickness·f_max left the extension's fitted range (clamped, not PEC — but
    the loss it applies there is extrapolated). ``fell_back`` is True when any
    edge fell back to PEC; a run with no conducting sheet at all reads zeros.
    """
    dim_hits = _SHEET_DIM_FALLBACK_RE.findall(text)
    zero = len(_SHEET_ZERO_FALLBACK_RE.findall(text))
    ids = sorted({int(i) for i, _dim in dim_hits})
    return {
        "lines": len(dim_hits) + zero,
        "primitives": len(ids),
        "primitive_ids": ids,
        "dimensions": sorted({int(d) for _i, d in dim_hits}),
        "zero_param_lines": zero,
        "param_error_lines": len(_SHEET_PARAM_ERROR_RE.findall(text)),
        "fell_back": bool(dim_hits) or zero > 0,
    }


@contextlib.contextmanager
def _redirect_fds_to(log_path: Path):
    """Redirect OS-level stdout+stderr (fds 1/2) into ``log_path``.

    The openEMS engine writes progress from C++ ``cout`` — Python-level
    ``sys.stdout`` redirection never sees it. Restores the original fds on
    exit, exception or not.

    Under the MCP server fd 1 is NOT the transport (SR-2257,
    :mod:`kicad_mcp.stdio_guard` moves it to a private descriptor before
    serving); before that the redirect took the client's pipe with it and
    every progress notification and reply sent during a solve went into
    this log."""
    sys.stdout.flush()
    sys.stderr.flush()
    saved_out, saved_err = os.dup(1), os.dup(2)
    with open(log_path, "wb") as f:
        os.dup2(f.fileno(), 1)
        os.dup2(f.fileno(), 2)
        try:
            yield
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            os.dup2(saved_out, 1)
            os.dup2(saved_err, 2)
            os.close(saved_out)
            os.close(saved_err)


def _verdict(aborted: bool, excitation_covered: bool | None, reached: bool,
             tail_slope: float | None) -> str:
    """The one-word reading of an engine log, worst evidence first."""
    if aborted:
        # SR-2191: stopped on the ABORT file — whatever follows is truncated.
        return "aborted"
    # under_integrated outranks rising: while the source is still injecting,
    # growing energy is expected, not an instability signature.
    if excitation_covered is False:
        return "under_integrated"
    if reached:
        return "decayed"
    if excitation_covered is None:
        return "coverage_unknown"
    if tail_slope is None:
        # Ran to the end of its budget, but the wall-clock cadence printed a
        # single progress line: nothing was measured about the decay. Not
        # "ringing" (that is a claim of a flat tail) — just unmeasured.
        return "undersampled"
    return "rising" if tail_slope > 1.0 else "ringing"


def ended_at_peak(ts: list, db: list, excite_ts: int | None) -> bool | None:
    """Did the run END with its field energy at its peak — never decayed, or
    diverged (SR-3499)? Pure, from the progress samples the engine printed.

    The printed dB is the energy relative to the largest sample so far, so a
    last sample within :data:`ENERGY_SAMPLE_SLACK_DB` of 0 dB is a run whose
    energy at the end was the most it ever held: nothing left the box after
    the source stopped, or it grew.

    * ``False`` — the last sample is below that: the run lost energy.
    * ``True`` — it is at the peak, and at least TWO samples were taken after
      the excitation had ended. The engine samples on a wall-clock cadence
      (SR-871), so a lone sample is always its own peak ("0.00 dB"), and one
      taken while the source is still injecting is expected to be; neither
      says anything. Two past the excitation, with the later one the largest
      of the whole trace, is the energy not falling with the source off.
    * ``None`` — at the peak, but on fewer than two such samples, or the log
      never stated the excitation length: not measured.
    """
    if not db:
        return None
    if db[-1] < -ENERGY_SAMPLE_SLACK_DB:
        return False
    if excite_ts is None:
        return None
    return True if sum(1 for t in ts if t > excite_ts) >= 2 else None


def never_decayed_refusal(health: dict) -> dict | None:
    """The structured refusal for a run whose engine health says it ended at
    its peak energy (``ended_at_peak is True``), else ``None`` (SR-3499).

    Until SR-3499 such a run came back as S-parameters with a "rising" warning
    beside them (``healthy: None``): the stub-notch fixture with two more z
    lines ended at 0 dB of its peak with |S21| up to +6.5 dB and no notch,
    and returned 1001 points of it. A run that merely stopped short of
    ``EndCriteria`` (-30 dB where -40 was asked) is not this and keeps its
    numbers and its verdict.
    """
    if health.get("ended_at_peak") is not True:
        return None
    tail = health.get("tail_slope_db")
    tail_txt = "unmeasured" if tail is None else f"{tail:+.2f}"
    return {
        "ok": False,
        "refused": "energy_never_decayed",
        "error": (
            f"the run ended at {health.get('final_energy_db')} dB of its peak "
            f"field energy after {health.get('run_timesteps') or health.get('last_timestep')} "
            f"timesteps ({health.get('post_excitation_samples')} energy samples "
            f"past the {health.get('excite_timesteps')}-step excitation, tail "
            f"{tail_txt} dB, engine "
            f"verdict {health.get('verdict')!r}): the energy never decayed, so "
            "there are no S-parameters to read off it — this is the rig "
            "(an absorber too close to the copper, an unstable boundary or "
            "mesh), not the board. Give the absorber room (z_air_above_mm / "
            "z_air_below_mm / air_margin_mm) or change the boundary; "
            f"engine log: {health.get('log_path')}"),
        "engine_health": health,
    }


def engine_timing(text: str) -> dict:
    """The engine's own account of what a solve cost (SR-2366): ``engine_s``
    (seconds of time-stepping), ``engine_cells`` and ``engine_mcells_per_s``,
    from the completion lines. Each is ``None`` when the log never printed it
    (an aborted or truncated run). Pure, solver-free."""
    t = _ENGINE_TIME_RE.search(text)
    v = _ENGINE_SPEED_RE.search(text)
    return {"engine_s": float(t.group(3)) if t else None,
            "engine_cells": int(float(t.group(2))) if t else None,
            "engine_mcells_per_s": float(v.group(1)) if v else None}


def _dropped(text: str) -> tuple[list[str], list[str]]:
    """The primitives the engine found no cell for, and those that are only
    solder-mask detail, each as ``"property (kind)"``."""
    found = sorted({(prop, kind) for kind, prop in _UNUSED_PRIM_RE.findall(text)
                    if not prop.startswith(SLIVER_PREFIX)})
    rows = [(f"{prop} ({kind})", MASK_DETAIL_RE.fullmatch(prop) is not None)
            for prop, kind in found]
    return [r for r, mask in rows if not mask], [r for r, mask in rows if mask]


def parse_engine_log(
    text: str,
    *,
    end_criteria: float = 1e-4,
    nr_timesteps: Optional[int] = None,
) -> dict:
    """Engine-log text → numeric-health dict (pure, solver-free).

    Returns ``{parsed, n_samples, last_timestep, final_energy_db,
    min_energy_db, tail_slope_db, reached_end_criteria, verdict, healthy}``.
    The printed dB is the engine's own energy-relative-to-peak-so-far measure
    (its ``EndCriteria`` compare), so ``reached_end_criteria`` is
    ``final ≤ 10·log10(end_criteria)`` with 0.5 dB slack for the sampling
    interval. ``tail_slope_db`` is computed from the **raw** energy values
    across the final quarter of samples — the printed dB is useless for
    divergence detection because a growing run *is* its own peak and pins at
    ~0.0 dB there. Positive raw-tail growth (> +1 dB) means late-time energy
    gain (``verdict: "rising"`` — an indeterminate flag, ``healthy: None``:
    healthy resonant boards wobble by up to +3 dB, so the caller's gate rule,
    :mod:`.run_health`, is the decider). ``verdict: "ringing"`` (timesteps exhausted, flat tail) is
    honest physics on high-Q structures — trustworthy peaks, under-resolved
    decay.

    ``excite_timesteps`` / ``excitation_covered`` surface the
    under-integration trap (measured on the first SR-288 solar run): when the
    CFL timestep collapses, the Gaussian excitation alone can eat nearly the
    whole timestep budget — the run exits cleanly and every S-parameter is
    source tail, not physics. ``excitation_covered`` is the engine's own
    ≥3× rule; a run that fails it gets ``verdict: "under_integrated"``
    (``healthy: False``) regardless of the energy tail.

    That rule is graded against ``run_timesteps`` — the engine's own
    end-of-run count — and **not** against ``last_timestep``, which is the
    last *printed* progress sample. Progress lines are emitted on a wall-clock
    cadence, so on a short run the last one lands wherever the ~4 s tick
    happened to fall: issue SR-871's crop cavity ran 60000 timesteps (5.33× its
    excitation, as the engine itself printed) in 7.9 s, printed a single
    sample at timestep 31360, and was condemned ``under_integrated`` on a
    machine-load artifact. Coverage is therefore tri-state — a sampled
    timestep is a *lower bound*, so it can prove coverage but never disprove
    it. ``False`` (condemn) requires the authoritative count;
    ``None`` (``verdict: "coverage_unknown"``, ``healthy: None``) is what a
    truncated log gets. Likewise a lone sample yields
    ``tail_slope_db: None`` and ``verdict: "undersampled"``
    (``healthy: None``): one point is not a slope, and reporting 0.0 dB would
    dress no evidence up as a flat, healthy tail.

    ``dropped_primitives`` lists geometry openEMS discarded as "unused" —
    caught no field component, so it was not simulated. The run then exits
    *clean*: issue SR-583's patch control lost its entire radiator to a
    femtometre of mesh drift and still returned a smooth pattern with a
    believable 15-17 dB front-to-back. It is reported, not gated (see the
    comment on the field). ``dropped_mask`` lists solder-mask detail apart from it
    (:data:`MASK_DETAIL_RE`): mask missing there, not copper.
    """
    samples = [(int(m.group(1)), float(m.group(2)),
                float(m.group(3) + m.group(4)))
               for m in _ENERGY_RE.finditer(text)]
    excite = _EXCITE_RE.search(text)
    excite_ts = int(excite.group(1)) if excite else None
    dropped, dropped_mask = _dropped(text)
    fallback = conductor_fallback(text)
    aborted = bool(_ABORT_RE.search(text))
    if not samples:
        return {"parsed": False, "n_samples": 0,
                "verdict": "aborted" if aborted else "no_samples",
                "aborted": aborted, "excite_timesteps": excite_ts,
                "dropped_primitives": dropped, "dropped_mask": dropped_mask,
                "conductor_fallback": fallback, "healthy": None}
    ts = [s[0] for s in samples]
    raw = [s[1] for s in samples]
    db = [s[2] for s in samples]
    criteria_db = 10.0 * math.log10(end_criteria)
    reached = db[-1] <= criteria_db + ENERGY_SAMPLE_SLACK_DB
    # A slope needs two points. One sample makes tail[0] is tail[-1] and the
    # ratio is identically 1.0 — that is "not measured", not "flat", and
    # reporting 0.0 dB would launder no evidence into a clean bill of health.
    tail = raw[max(0, len(raw) - max(2, len(raw) // 4)):]
    if len(samples) < 2:
        tail_slope = None
    elif tail[0] > 0 and tail[-1] > 0:
        tail_slope = 10.0 * math.log10(tail[-1] / tail[0])
    else:
        tail_slope = 0.0

    # How many timesteps the run really integrated, best evidence first. The
    # sampled ts[-1] is only ever a lower bound (see _ITERATIONS_RE).
    m_iter = _ITERATIONS_RE.search(text)
    m_max = _MAX_TS_RE.search(text)
    run_timesteps = int(m_iter.group(1)) if m_iter else None
    max_timesteps = int(m_max.group(1)) if m_max else None
    if run_timesteps is None and max_timesteps and _MAX_TS_HIT_RE.search(text):
        # The engine says it exhausted the budget, so the budget IS the end.
        run_timesteps = max_timesteps

    # Excitation coverage (the engine's own ≥3× rule) is tri-state, because
    # the two directions need different strengths of evidence (issue SR-871):
    #   True  — PROVEN covered. Any lower bound clearing 3x proves it, so the
    #           sampled ts[-1] is admissible here.
    #   False — PROVEN short. Only the engine's authoritative end-of-run count
    #           can establish this; a sampled lower bound cannot.
    #   None  — unprovable either way (truncated log, no completion line).
    #           Insufficient evidence must read indeterminate, never condemn.
    proven_end = max(ts[-1], run_timesteps or 0)
    if excite_ts is None or reached or proven_end >= 3 * excite_ts:
        excitation_covered = True
    elif run_timesteps is not None:
        excitation_covered = False
    else:
        excitation_covered = None

    verdict = _verdict(aborted, excitation_covered, reached, tail_slope)
    out = {
        "parsed": True,
        "n_samples": len(samples),
        "last_timestep": ts[-1],
        "final_energy_db": round(db[-1], 2),
        "min_energy_db": round(min(db), 2),
        "tail_slope_db": None if tail_slope is None else round(tail_slope, 2),
        "end_criteria_db": round(criteria_db, 2),
        "reached_end_criteria": reached,
        # SR-3499: the run ended with its energy at its peak — it never decayed
        # (or diverged). True is refused by every solver entry point
        # (:func:`never_decayed_refusal`); None = at the peak on too few
        # samples to say. Beside the verdict, not folded into it: "rising" /
        # "ringing" keep their meaning for a run that DID lose energy.
        "ended_at_peak": ended_at_peak(ts, db, excite_ts),
        "post_excitation_samples": (None if excite_ts is None
                                    else sum(1 for t in ts if t > excite_ts)),
        "excite_timesteps": excite_ts,
        # The engine's authoritative end-of-run timestep count (None if the
        # log was truncated before it said). `last_timestep` above is the last
        # *printed* sample and can sit far short of this one.
        "run_timesteps": run_timesteps,
        "excitation_covered": excitation_covered,
        # Reported, deliberately NOT folded into `healthy`: on an exported
        # board a primitive can fall outside the meshed extent for benign
        # reasons, and flipping every such run to unhealthy is a judgement
        # this function has not earned. Callers who know a dropped primitive
        # is fatal — the antenna controls, where it means the radiator is
        # gone — gate on it themselves.
        "dropped_primitives": dropped,
        "dropped_mask": dropped_mask,
        # SR-1613: declared lossy copper the engine graded as PEC. The fields
        # are physically sound PEC fields, so this does not DISCARD the run —
        # it FLAGS it (a clean run becomes `healthy: None`), and the caller
        # must record the conductor model the run actually used
        # (:func:`~.conductor_model.effective_loss_model`), not the request.
        "conductor_fallback": fallback,
        # SR-2191: the engine stopped on the ABORT file — a truncated run.
        "aborted": aborted,
        "verdict": verdict,
        # False = discard (measured: source-tail S-params); None = flag,
        # let the caller's gate rule decide (measured: healthy resonant
        # boards read up to +3 dB, SR-3352); True = clean.
        "healthy": (False if verdict in ("under_integrated", "aborted")
                    else None if verdict in ("rising", "coverage_unknown",
                                             "undersampled")
                    or fallback["fell_back"]
                    else True),
    }
    if nr_timesteps:
        out["timesteps_budget"] = int(nr_timesteps)
        out["timesteps_used_frac"] = round(ts[-1] / nr_timesteps, 3)
    return out


def run_engine_logged(
    fdtd,
    sim_path: str | Path,
    *,
    end_criteria: float = 1e-4,
    nr_timesteps: Optional[int] = None,
    verbose: int = 0,
    cleanup: bool = True,
    refuse_never_decayed: bool = True,
) -> dict:
    """``FDTD.Run`` with the engine log captured, kept, and parsed.

    The log lands at ``<sim_path>/openems_engine.log`` (watch a long run with
    ``tail -f``). With ``verbose > 0`` the captured text is replayed to real
    stdout after the run — buffered, not live, the price of parsing it.
    Returns :func:`parse_engine_log`'s dict plus ``log_path``.

    Raises :class:`EnergyNeverDecayed` when the run ended at its peak energy
    (SR-3499, :func:`never_decayed_refusal`) — there is nothing to post-process.
    ``refuse_never_decayed=False`` is for a solve that is meant to ring: a
    closed plane-pair cavity read for its resonances (``run_cavity_point``),
    not for a decayed response. The health still carries ``ended_at_peak``.

    ``cleanup`` reproduces ``FDTD.Run(cleanup=True)`` semantics *here* (rmtree
    the sim dir first) because ``Run`` would otherwise delete the freshly
    opened log file along with the dir.

    Issue SR-942: ``FDTD.Run`` ``chdir``'s into ``sim_path`` and never chdirs
    back, on any exit path. Guarded with :func:`~.workdir.preserve_cwd` so
    the caller's CWD survives the call — load-bearing now that
    ``@manages_sim_workdir`` (SR-867) removes the fallback sim dir on return,
    which would otherwise leave the process standing in a directory about
    to be unlinked.
    """
    import shutil

    sim_path = Path(sim_path)
    if cleanup and sim_path.exists():
        shutil.rmtree(sim_path)
    sim_path.mkdir(parents=True, exist_ok=True)
    log_path = sim_path / "openems_engine.log"
    with _redirect_fds_to(log_path):
        rec = engine_call(fdtd, sim_path, log_path=log_path, verbose=verbose)
    text = log_path.read_text(errors="replace")
    if verbose:
        sys.stdout.write(text)
    health = parse_engine_log(text, end_criteria=end_criteria,
                              nr_timesteps=nr_timesteps)
    health.update(engine_timing(text))
    health["log_path"] = str(log_path)
    if rec.get("abort_requested_at"):
        # SR-2191: the client cancelled this call. The engine was stopped on
        # purpose; what it left is not a result to post-process into a
        # verdict, and the tool call should unwind instead of going on to
        # its next solve.
        msg = (f"solve in {sim_path} was stopped at the client's request "
               f"({rec['abort_requested_at']}; engine aborted="
               f"{health.get('aborted')}) — see {log_path}")
        raise SolveAborted(msg)
    refusal = never_decayed_refusal(health) if refuse_never_decayed else None
    if refusal is not None:
        # SR-3499: no caller post-processes this run. The entry point's
        # decorator (:func:`~.workdir.manages_sim_workdir`) returns the refusal.
        raise EnergyNeverDecayed(refusal)
    return health


def engine_call(fdtd, sim_path: str | Path, *, cleanup: bool = False,
                log_path: str | Path | None = None, **run_kw) -> dict:
    """Every ``FDTD.Run`` in this package goes through here.

    It carries the two guards a bare ``Run`` lacks: :func:`~.workdir.preserve_cwd`
    (SR-942 — ``Run`` chdirs into ``sim_path`` and never back) and
    :func:`~.solve_lock.engine_run` (SR-2191 — records where the engine is
    running so a client cancellation can drop the ``ABORT`` file there, and
    refuses to start once the call has been cancelled). ``cleanup`` is the
    engine's own (whitelisted output files only); a stale ``ABORT`` left by
    a cancelled run is cleared first so it cannot stop the new run at its
    first check. ``log_path`` is the live engine log, when the caller
    captures one, so progress can be read off it. Returns the in-flight
    record (``abort_requested_at`` set if the client cancelled mid-run).

    ``sim_path`` is made absolute first (#290): ``Run`` chdirs into it and
    then checks ``Path(os.getcwd()).resolve() == Path(sim_path).resolve()``,
    and a relative path, resolved from inside itself, names a different
    directory — openEMS raises "Current working directory is different from
    `sim_path`".
    """
    sim_path = Path(sim_path).absolute()
    sim_path.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(FileNotFoundError):
        (sim_path / ABORT_FILE).unlink()
    with engine_run(sim_path, log_path=log_path) as rec, preserve_cwd():
        fdtd.Run(str(sim_path), cleanup=cleanup, **run_kw)
    return rec


def measure_excitation_timesteps(fdtd, sim_path: str | Path) -> dict:
    """Ask the engine how long its excitation is — BEFORE spending the run.

    Issue SR-1095. The Gaussian pulse length in timesteps depends on the
    excitation bandwidth (∝ 1/f_max) AND the CFL timestep (the mesh), and the
    engine's own ≥3× coverage rule is graded against it — so a fixed
    ``nr_timesteps`` is a budget chosen blind. MEASURED: the SR-651 recipe's
    90 000 steps covered a 2.45 GHz tag 5.7× (excitation 15 666) and a
    915 MHz board at 0.6 mm only **2.2×** (excitation 40 573), condemning a
    matched antenna as ``under_integrated``. A ``setup_only`` pass builds
    the operator and prints ``Excitation signal length is: N timesteps``
    without timestepping (~1 min on a 4 M-cell model); this runs it and
    reads the number.

    Returns ``{excite_timesteps, excite_seconds, clipped_to, log_path}`` —
    ``excite_timesteps`` is ``None`` when the engine did not print it (the
    caller keeps its requested budget and says so). ``clipped_to`` is the
    length the probe's engine cut the pulse to (its ``nr_timesteps``), or
    ``None`` when it did not cut it — see :func:`parse_excitation_probe`.
    """
    sim_path = Path(sim_path)
    sim_path.mkdir(parents=True, exist_ok=True)
    log_path = sim_path / "setup_probe.log"
    with _redirect_fds_to(log_path):
        engine_call(fdtd, sim_path, log_path=log_path, setup_only=True)
    return {**parse_excitation_probe(log_path.read_text(errors="replace")),
            "log_path": str(log_path)}


def parse_excitation_probe(text: str) -> dict:
    """The excitation length a setup log states (pure). Returns
    ``{excite_timesteps, excite_seconds, clipped_to}``.

    #430: openEMS builds the Gaussian pulse against the run's
    ``nr_timesteps`` and CUTS it to that length when it is longer, warning
    ``Requested excitation pusle would be N timesteps or T s long. Cutting to
    max number of timesteps!``; the "signal length" line then prints the cut
    length, which is the budget itself. Read off that line, the probe asked
    for 3 × 30 000 on the 7c microstrip at 4 GHz, whose pulse is 31 593 — the
    run covered it 2.85× and was condemned ``under_integrated``. The pulse's
    real length is the warning's N; the cut length goes in ``clipped_to``.
    """
    m = _EXCITE_RE.search(text)
    secs = re.search(r"Excitation signal length is:\s*\d+\s*timesteps\s*"
                     r"\(([0-9.eE+-]+)s\)", text)
    cut = _EXCITE_CUT_RE.search(text)
    if cut:
        return {"excite_timesteps": int(cut.group(1)),
                "excite_seconds": float(cut.group(2)),
                "clipped_to": int(m.group(1)) if m else None}
    return {"excite_timesteps": int(m.group(1)) if m else None,
            "excite_seconds": float(secs.group(1)) if secs else None,
            "clipped_to": None}


def budget_timesteps(requested: int, excite_timesteps: int | None,
                     multiple: float) -> dict:
    """The run length that covers the excitation ``multiple`` times over,
    never less than ``requested``. Pure, so it is testable without an
    engine; the engine's own rule is 3×, and 4 leaves the ring-down room a
    resonator needs after the source stops."""
    need = math.ceil(multiple * excite_timesteps) if excite_timesteps else None
    used = max(int(requested), need) if need else int(requested)
    return {
        "requested": int(requested),
        "excite_timesteps": excite_timesteps,
        "multiple": float(multiple),
        "required": need,
        "used": used,
        "raised": bool(need and used > requested),
    }


def worst_engine_health(healths: list) -> Optional[dict]:
    """The least trustworthy of several engine-health dicts.

    For a multi-excitation run (full-matrix ``simulate_net``) the merged
    S-matrix is only as good as its worst column, so the headline
    ``engine_health`` must be the worst run's. Badness order on ``healthy``:
    ``False`` (discard) > ``None`` (indeterminate flag / unparsed) > ``True``
    (clean); ties keep the first occurrence.
    """
    rank = {False: 0, None: 1, True: 2}
    healths = [h for h in healths if h is not None]
    if not healths:
        return None
    return min(healths, key=lambda h: rank.get(h.get("healthy"), 1))

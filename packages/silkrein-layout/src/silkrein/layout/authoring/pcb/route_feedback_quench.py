"""Router-in-the-loop placement repair WITH the recipe as constraints (SR-1452).

:func:`route_feedback.refine_pcb_by_routability` (SR-1044) nudges one small part
at a time and accepts iff KRT's ``placement_bound`` set shrinks — a local
un-boxing repair. Upstream KiCadRoutingTools shipped the fuller loop
(``py_placer/place_route_loop.py``): route, read the **failed and blocker**
nets off the router's frontier analysis, micro-quench the parts that own their
pads (nudge / 90° / same-footprint swap, failed nets weighted 3×), re-route,
keep the round only if it helped, else revert and widen the cap 1.5×.

Measured 2026-09-06 on the bq25622 recipe placement (``design/routing_placement_
strategy_2026-09-06.md`` §4): that loop closed the net FR and KRT both leave
open (SDA, 1 → 0 in five rounds, 56 k → 35 k router iterations) — by moving L1
8 mm with a 90° turn plus five passives, and the datasheet grade fell
``placement_mean`` 1.000 → 0.968 (``path_short`` SYS↔VBUS 14.7 → 20.5 mm). The
mechanism works; it has no idea what a hot loop is. This module gives it one:

* **locks** — every IC (by pad count, ``lock_min_pads``) plus any refs the
  caller names, passed as ``--lock``; the recipe's rules are NOT turned into
  locks (that would freeze the very caps the loop exists to move);
* **the accept gate** — :mod:`route_feedback_accept` as ``--accept-cmd``: a
  round is kept only if DRC in place (against the ORIGINAL project rules) does
  not rise above the input's floor AND the recipe grade does not drop below the
  input's, then ranked by the M5 floor. The E3 L1 move is rejected by that gate;
* **bounds** — rounds, displacement cap, KRT's own route timeout; reported as
  ``rounds_run`` / ``stopped_because`` / per-round verdicts.

The board handed in is the EMITTED one (``build_project`` output, recipe copper
stamped) because that is the board the router sees (SR-1044's finding). Placement
moves footprints and not copper, so the loop runs with ``--allow-routed``; the
stamped escapes it detaches are re-stamped by the caller's normal route flow.

**KRT removed the loop after 0.23.1**, so on the 0.25 line this repair cannot run and
answers ``available=False`` with that reason (#908). Nothing here replaces it yet.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from silkrein.core.cli import KiCadCli
from silkrein.core.run_report import NoReportError
from silkrein.route.autorouter.routability import KiCadRoutingToolsBackend, _version_tuple

from . import route_feedback_accept as accept

#: Why the repair is unavailable on a checkout without the loop script (#908).
NO_LOOP_REASON = (
    "has no py_placer/place_route_loop.py, the place-and-route loop this repair runs. "
    "KRT removed it after 0.23.1 and ships no loop like it since, so the quench repair "
    "cannot run on this KRT. route_feedback's default strategy 'nudge' does not need it.")

DEFAULT_ROUTE_ARGS = "--grid-step 0.05 --max-ripup 8 --escalation board"


@dataclass
class QuenchRepairResult:
    ok: bool
    available: bool = True
    reason: str | None = None
    out_pcb: str | None = None
    rounds_run: int = 0
    stopped_because: str = "not_run"
    locked_refs: list[str] = field(default_factory=list)
    baseline: dict = field(default_factory=dict)          # floor / mean / failed nets on the input
    final: dict = field(default_factory=dict)             # the same on the output
    failed_before: list[str] = field(default_factory=list)
    failed_after: list[str] = field(default_factory=list)
    iterations_before: int | None = None
    iterations_after: int | None = None
    verdicts: list[dict] = field(default_factory=list)    # one per accept-cmd call, + round/kept
    moved: dict[str, dict] = field(default_factory=dict)  # ref -> {from, to}
    krt_version: str | None = None
    secs: float = 0.0
    log_tail: str = ""

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


# --------------------------------------------------------------------------
# board readers (text-level; the board is the truth, not the spec)
# --------------------------------------------------------------------------

_FP_RE = re.compile(r'\(footprint "[^"]*"(.*?)\n\t\)\n', re.DOTALL)
_REF_RE = re.compile(r'\(property "Reference" "([^"]+)"')
_AT_RE = re.compile(r'\n\t\t\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)')


def footprint_poses(pcb: Path) -> dict[str, tuple[float, float, float]]:
    out: dict[str, tuple[float, float, float]] = {}
    for m in _FP_RE.finditer(pcb.read_text(errors="replace")):
        blk = m.group(1)
        ref = _REF_RE.search(blk)
        at = _AT_RE.search(blk)
        if ref and at:
            out[ref.group(1)] = (float(at.group(1)), float(at.group(2)),
                                 float(at.group(3)) if at.group(3) else 0.0)
    return out


def pad_counts(pcb: Path) -> dict[str, int]:
    out: dict[str, int] = {}
    for m in _FP_RE.finditer(pcb.read_text(errors="replace")):
        blk = m.group(1)
        ref = _REF_RE.search(blk)
        if ref:
            out[ref.group(1)] = len(re.findall(r'\n\t\t\(pad "', blk))
    return out


def lock_set(pcb: Path, *, lock_min_pads: int, extra: list[str] | None) -> list[str]:
    """ICs by pad count plus the caller's refs — what the quench may not move.
    The recipe's anchored companions are deliberately NOT locked: they are the
    parts a routability repair legitimately moves, and the accept gate's grade
    check is what keeps that move honest."""
    counts = pad_counts(pcb)
    locked = {r for r, n in counts.items() if n >= lock_min_pads}
    locked |= {r for r in (extra or []) if r in counts}
    return sorted(locked)


def _has_copper(pcb: Path) -> bool:
    txt = pcb.read_text(errors="replace")
    return "(segment" in txt or "\t(via\n" in txt


# --------------------------------------------------------------------------
# the driver
# --------------------------------------------------------------------------

def repair_placement_quench(
    pcb: Path | str,
    spec: dict,
    recipe: Any,
    *,
    out_pcb: Path | str | None = None,
    rounds: int = 5,
    max_displacement_mm: float = 3.0,
    lock_min_pads: int = 12,
    lock_refs: list[str] | None = None,
    grade_tolerance: float = 0.005,
    route_args: str = DEFAULT_ROUTE_ARGS,
    time_budget_s: float = 1800.0,
    krt_backend: KiCadRoutingToolsBackend | None = None,
    cli: KiCadCli | None = None,
    work_dir: Path | str | None = None,
) -> QuenchRepairResult:
    """Run upstream KRT's router-in-the-loop repair on ``pcb`` under our locks
    and our accept gate; write the repaired placement to ``out_pcb``.

    ``spec`` is the circuit spec dict and ``recipe`` a library name / dict —
    both go to the grader inside the accept gate. Returns a
    :class:`QuenchRepairResult`; ``available=False`` (not an error) when the
    resolved KRT has no ``py_placer/place_route_loop.py``.
    """
    t0 = time.time()
    pcb = Path(pcb).resolve()
    out_pcb = Path(out_pcb) if out_pcb else pcb.with_name(pcb.stem + ".repaired.kicad_pcb")
    krt = krt_backend or KiCadRoutingToolsBackend()
    ok, why = krt.available()
    if not ok:
        return QuenchRepairResult(ok=False, available=False, reason=why)
    loop = krt.script("place_route_loop.py")
    if loop is None:
        return QuenchRepairResult(
            ok=False, available=False, krt_version=krt.version,
            reason=f"{krt.dir} (KRT {krt.version}) {NO_LOOP_REASON}")
    cli = cli or KiCadCli()
    work = Path(work_dir) if work_dir else out_pcb.parent / f".{pcb.stem}.quench"
    staged, spec_path, recipe_arg = _stage(pcb, work, spec, recipe)
    try:
        baseline = _baseline(pcb, staged, work, spec, recipe, krt, cli, time_budget_s)
    except NoReportError as exc:                 # no floor, so no round could be judged by it
        return QuenchRepairResult(ok=False, krt_version=krt.version, reason=str(exc),
                                  secs=round(time.time() - t0, 1))
    locked = lock_set(pcb, lock_min_pads=lock_min_pads, extra=lock_refs)
    verdict_log = work / "accept_verdicts.jsonl"
    accept_str = _accept_command(pcb, spec_path, recipe_arg, verdict_log,
                                 grade_tolerance, baseline)
    loop_out = work / f"{pcb.stem}.loop.kicad_pcb"
    rc, log = _run_loop(krt, loop, staged, loop_out, work, route_args=route_args,
                        rounds=rounds, max_displacement_mm=max_displacement_mm,
                        accept_str=accept_str, locked=locked, time_budget_s=time_budget_s)
    res = QuenchRepairResult(ok=False, krt_version=krt.version, locked_refs=locked,
                             baseline=baseline, log_tail=log[-1500:])
    _read_summary(res, log, verdict_log, rc)
    if not loop_out.exists():
        res.reason = res.reason or "the loop wrote no board"
        res.secs = round(time.time() - t0, 1)
        return res
    _finish(res, pcb, loop_out, out_pcb, spec, recipe, baseline)
    res.secs = round(time.time() - t0, 1)
    return res


def _copy_sidecars(src: Path, dst: Path) -> None:
    for ext in (".kicad_pro", ".kicad_dru"):
        s = src.with_suffix(ext)
        if s.exists():
            shutil.copy(s, dst.with_suffix(ext))


def _stage(pcb: Path, work: Path, spec: dict, recipe: Any) -> tuple[Path, Path, str]:
    """A fresh work dir with the board + project beside it, the spec as JSON,
    and the recipe as a name or a JSON path — what the loop and the gate read."""
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    staged = work / pcb.name
    shutil.copy(pcb, staged)
    _copy_sidecars(pcb, staged)
    spec_path = work / "spec.json"
    spec_path.write_text(json.dumps(spec))
    recipe_arg = recipe
    if isinstance(recipe, dict):
        recipe_arg = str(work / "recipe.json")
        Path(recipe_arg).write_text(json.dumps(recipe))
    return staged, spec_path, str(recipe_arg)


def _baseline(pcb: Path, staged: Path, work: Path, spec: dict, recipe: Any,
              krt: KiCadRoutingToolsBackend, cli: KiCadCli, time_budget_s: float) -> dict:
    """The INPUT's grade, and its KRT floor under the loop's own route args —
    so the gate compares like with like (KRT rounds against a KRT baseline)."""
    base_mean = accept.grade(pcb, spec, recipe)
    base_routed = work / f"{pcb.stem}.baseline_routed.kicad_pcb"
    shutil.copy(staged, base_routed)
    _copy_sidecars(staged, base_routed)
    br = krt.route_pcb(staged, base_routed, options={"grid_step": 0.05, "max_ripup": 8},
                       timeout_s=min(600.0, time_budget_s))
    base_census = accept.census(base_routed, pcb, cli=cli) if br.ok else None
    return {"placement_mean": base_mean,
            "floor": base_census["floor"] if base_census else None,
            "census": base_census,
            "krt_failed": list((br.stats or {}).get("failed_single") or [])}


def _accept_command(pcb: Path, spec_path: Path, recipe_arg: str, verdict_log: Path,
                    grade_tolerance: float, baseline: dict) -> str:
    """The ``--accept-cmd`` string; the loop appends ``<placed> <routed> <route.json>``."""
    cmd = [sys.executable, "-m", "silkrein.layout.authoring.pcb.route_feedback_accept",
           "--spec", str(spec_path), "--recipe", recipe_arg,
           "--rules-from", str(pcb), "--grade-tolerance", str(grade_tolerance),
           "--log", str(verdict_log)]
    if baseline["floor"] is not None:
        cmd += ["--baseline-floor", str(baseline["floor"])]
    if baseline["placement_mean"] is not None:
        cmd += ["--baseline-mean", str(baseline["placement_mean"])]
    return " ".join(f'"{a}"' if " " in a else a for a in cmd)


def _run_loop(krt: KiCadRoutingToolsBackend, loop: Path, staged: Path, loop_out: Path,
              work: Path, *, route_args: str, rounds: int, max_displacement_mm: float,
              accept_str: str, locked: list[str], time_budget_s: float) -> tuple[int, str]:
    cmd = [krt.python, str(loop), str(staged), str(loop_out),
           "--route-args", route_args, "--rounds", str(rounds),
           "--max-displacement", str(max_displacement_mm),
           "--accept-cmd", accept_str, "--work-dir", str(work / "rounds"), "--no-movie"]
    if _has_copper(staged):
        cmd.append("--allow-routed")
    if locked:
        cmd += ["--lock", *locked]
    env = dict(os.environ)
    # the accept gate runs as -m silkrein.layout...: put every silkrein-*
    # package's src root on the path, as the old kicad_mcp root was (SR-3091)
    import silkrein
    roots = os.pathsep.join(str(Path(p).resolve().parent) for p in silkrein.__path__)
    env["PYTHONPATH"] = roots + (
        (os.pathsep + env["PYTHONPATH"]) if env.get("PYTHONPATH") else "")
    try:
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, cwd=str(krt.dir),
                              timeout=time_budget_s, env=env, check=False)
        log = (proc.stdout or "") + (proc.stderr or "")
        rc = proc.returncode
    except subprocess.TimeoutExpired as e:
        so = e.stdout
        log = (so.decode(errors="replace") if isinstance(so, bytes) else (so or "")) + "\n[timeout]"
        rc = -9
    (work / "loop.log").write_text(log)
    return rc, log


def _read_summary(res: QuenchRepairResult, log: str, verdict_log: Path, rc: int) -> None:
    summ: dict = {}
    for line in log.splitlines():
        if "JSON_SUMMARY" in line:
            with contextlib.suppress(json.JSONDecodeError):
                summ = json.loads(line.split("JSON_SUMMARY", 1)[1].lstrip(": "))
    res.failed_before = list(summ.get("failed_nets_before") or [])
    res.failed_after = list(summ.get("failed_nets_after") or [])
    res.iterations_before = summ.get("iterations_before")
    res.iterations_after = summ.get("iterations_after")
    if verdict_log.exists():
        res.verdicts = [_mark_kept(json.loads(line)) for line in
                        verdict_log.read_text().splitlines() if line.strip()]
    accepted = _kept(res.verdicts)
    res.rounds_run = len(res.verdicts)
    if rc == -9:
        res.stopped_because = "time_budget"
    elif rc != 0:
        res.stopped_because = "loop_error"
        # argparse's `error:` line is what says why; the tail alone is often
        # just the echo of a long --accept-cmd (measured: a stale KRT pin
        # without --accept-cmd read as a bare command line, SR-2162)
        errs = [ln for ln in log.splitlines() if "error:" in ln.lower()]
        res.reason = ((errs[-1][:300] + "\n") if errs else "") + log[-600:]
    elif summ and not res.failed_before:
        # the initial route already closed every net: the loop has no target
        # set and stops before round 1 (measured: bq25622 built from main after
        # SR-1463 — KRT routes it clean, SDA included). The one verdict on file is
        # the round-0 self-evaluation, not a move.
        res.stopped_because = "nothing_to_repair"
    elif not accepted:
        res.stopped_because = "no_round_accepted"
    elif (accepted[-1].get("census") or {}).get("unconnected") == 0:
        # KiCad's DRC after a refill is the verdict, not KRT's own `failed`
        # list (measured: SDA "failed" for KRT, connected for KiCad).
        res.stopped_because = "converged"
    else:
        res.stopped_because = "rounds_exhausted"


def _mark_kept(v: dict) -> dict:
    """Tag a gate verdict with the ``round`` it graded and whether KRT ``kept``
    it (SR-2162). The gate's ``accept`` is NOT that: the loop calls the gate on
    round 0 too (the baseline it scores so later rounds have an incumbent), and
    a round the gate passes is still reverted unless its score is strictly
    below the incumbent's. KRT's own ``loop_round{N}.json`` sidecar beside the
    graded board records what it decided; without one, fall back to the gate."""
    m = re.search(r"loop_round(\d+)\.kicad_pcb$", str(v.get("placed") or ""))
    if not m:
        v.setdefault("kept", bool(v.get("accept")))
        return v
    v["round"] = int(m.group(1))
    side = Path(v["placed"]).with_suffix(".json")
    try:
        v["kept"] = v["round"] > 0 and bool(json.loads(side.read_text())["accepted"])
    except (OSError, ValueError, KeyError, TypeError):
        v["kept"] = v["round"] > 0 and bool(v.get("accept"))
    return v


def _kept(verdicts: list[dict]) -> list[dict]:
    """The rounds KRT actually kept — never the round-0 self-evaluation."""
    return [v for v in verdicts if v.get("kept") and v.get("round") != 0]


def _finish(res: QuenchRepairResult, pcb: Path, loop_out: Path, out_pcb: Path,
            spec: dict, recipe: Any, baseline: dict) -> None:
    """The loop's final placement to ``out_pcb`` (byte-identical poses to the
    input when every round was rejected), graded, with what moved."""
    out_pcb.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(loop_out, out_pcb)
    _copy_sidecars(pcb, out_pcb)
    before, after = footprint_poses(pcb), footprint_poses(out_pcb)
    res.moved = {r: {"from": before[r], "to": after[r]} for r in before
                 if r in after and before[r] != after[r]}
    accepted = _kept(res.verdicts)
    res.final = {"placement_mean": accept.grade(out_pcb, spec, recipe),
                 "floor": (accepted[-1]["floor"] if accepted else baseline["floor"]),
                 "moved_refs": sorted(res.moved)}
    res.out_pcb = str(out_pcb)
    res.ok = True


def loop_version_ok(krt: KiCadRoutingToolsBackend | None = None) -> bool:
    krt = krt or KiCadRoutingToolsBackend()
    return krt.script("place_route_loop.py") is not None and _version_tuple(krt.version) >= (0, 19)

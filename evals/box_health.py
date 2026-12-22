"""Was the box, not the model, what a run measured? (#117)

Round 9's brief A timed out inside a gate solve running at 21 MCells/s on a
loaded machine, and graded as a FAIL like any other; on a quiet box the same
scenario passed with the gate at 183. Three pieces make that visible:

* :class:`BoxSampler` — ``run_scenario.py`` samples the 1-minute load and the
  number of openEMS solves while the agent session runs, and writes the
  summary to ``meta.json`` as ``box_load``.
* :func:`solver_speed` — every openEMS solve the run left evidence of, from
  its engine logs, JSON sidecars and tool results, as
  ``scorecard.harness.solver_speed``.
* :func:`infra_suspect` — the reasons to distrust the run. A flag beside the
  verdict, never a change to it.

:func:`openems_solves` is also the check a driver makes before it starts:
``python evals/box_health.py --watch 60`` exits 0 when no solve was seen, 1 when
one is running and 2 when this box cannot tell (#516).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import threading
import time
from pathlib import Path

SAMPLE_PERIOD_S = 60.0
#: A solve at or above SPEED_MIN_CELLS cells slower than this is suspect.
#: Measured on the recorded solves of rounds 3-9 (24-core box). The size
#: matters: under 0.5 M cells, passing runs read 28-47 MCells/s, because
#: set-up dominates, so a flat floor would flag healthy boards. At 1 M cells
#: and up the slowest is 38, except round 9 A's gate at 21. Round 9 D, the
#: other scenario that passed on a quiet re-run, is NOT caught: its slow solves
#: (18, 26) were 0.4 M cells and its full-size ones ran at 38 and up.
SPEED_FLOOR_MCELLS = 30.0
SPEED_MIN_CELLS = 1_000_000

_CELLS_RE = re.compile(r"-->\s*([\d.]+)\s*FDTD cells")
_FINAL_RE = re.compile(r"^Speed:\s*([\d.]+)\s*MCells/s", re.M)
_TICK_RE = re.compile(r"Speed:\s*([\d.]+)\s*MC/s")


# --- the box, while the session runs -------------------------------------------

#: The logs ``openems.health`` points fds 1 and 2 at for exactly as long as
#: ``FDTD.Run`` is on the stack. The engine's own port files are no evidence:
#: it keeps them open until the openEMS object is destroyed, which is after the
#: post-processing.
_ENGINE_LOGS = ("openems_engine.log", "setup_probe.log")
_ENGINE_LIB = b"libopenEMS"
#: Total CPU seconds below which an unreadable process is taken as an idle one.
_IDLE_CPU_S = 5.0


def _proc_state(d: Path) -> str | None:
    """``solving`` / ``loaded`` / ``unreadable`` for one ``/proc/<pid>``, or
    ``None``: no engine in it, or it exited while being read."""
    try:
        if (d / "comm").read_text().strip().lower().startswith("openems"):
            return "solving"                    # the stand-alone binary
        if _ENGINE_LIB not in (d / "maps").read_bytes():
            return None
        in_run = any(Path(os.readlink(d / "fd" / n)).name in _ENGINE_LOGS
                     for n in "12" if (d / "fd" / n).is_symlink())
        return "solving" if in_run else "loaded"
    except PermissionError:
        return "unreadable" if _could_be_solving(d) else None
    except OSError:
        return None


def _could_be_solving(d: Path) -> bool:
    """Whether another user's process, whose maps are closed to us, might host
    a solve: a Python one that has used more CPU than an idle daemon does.
    Without the CPU test a root service that never works (Ubuntu ships one)
    would leave every box "unknown" for ever."""
    try:
        if b"python" not in (d / "cmdline").read_bytes():
            return False
        # Fields 14 and 15 of stat, counted after the parenthesised name.
        utime, stime = (d / "stat").read_text().rpartition(")")[2].split()[11:13]
        return (int(utime) + int(stime)) / os.sysconf("SC_CLK_TCK") > _IDLE_CPU_S
    except (OSError, ValueError):
        return False


def openems_solves(proc: Path = Path("/proc")) -> dict | None:
    """The openEMS solves running on this box now, anyone's (#516).

    The engine runs inside the Python process that called it, so there is no
    process named openEMS to count. A solve is a process that has the engine
    library mapped AND its output going to an engine log, which every engine
    call in the product arranges. The library alone proves only an import (an
    MCP server keeps it for the rest of its life), and CPU use cannot tell a
    solve from the same process doing something else. The kernel drops both
    facts when the process dies, so a crash leaves nothing to clean up, and it
    sees solves from any checkout. A script that calls ``FDTD.Run`` itself,
    without the log, reads as ``loaded``.

    Returns ``{"solving": [pid], "loaded": [pid], "unreadable": [pid]}``:
    ``loaded`` has the engine but is not in a solve, ``unreadable`` is another
    user's working Python process, which may or may not be. ``None`` means
    unknown: there is no Linux ``/proc`` here. A tuning loop reads as
    ``loaded`` between two solves, so one sample is not proof that the box is
    quiet; see :func:`first_solve_within`.
    """
    if not (proc / "self" / "maps").exists():
        return None
    out: dict = {"solving": [], "loaded": [], "unreadable": []}
    for d in proc.iterdir():
        if d.name.isdigit() and (state := _proc_state(d)):
            out[state].append(int(d.name))
    return out


def first_solve_within(seconds: float, period_s: float = 5.0) -> dict | None:
    """Watch the box for ``seconds``: the first sample that saw a solve, or the
    last one taken. What a driver calls before it starts a run of its own."""
    end = time.monotonic() + seconds
    while True:
        seen = openems_solves()
        left = end - time.monotonic()
        if seen is None or seen["solving"] or left <= 0:
            return seen
        time.sleep(min(period_s, left))


class BoxSampler:
    """Context manager: samples at entry, every ``period_s``, and at exit. A
    sample that fails is dropped — measuring the box must not end a paid run."""

    def __init__(self, period_s: float = SAMPLE_PERIOD_S):
        self.period_s = period_s
        self._rows: list[tuple[float, dict | None]] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _sample(self) -> None:
        try:
            self._rows.append((os.getloadavg()[0], openems_solves()))
        except OSError:
            return

    def _loop(self) -> None:
        while not self._stop.wait(self.period_s):
            self._sample()

    def __enter__(self) -> BoxSampler:
        self._sample()
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join(timeout=5)
        self._sample()

    def summary(self) -> dict:
        loads = [r[0] for r in self._rows]
        engines = [r[1] for r in self._rows if r[1] is not None]
        return {"samples": len(loads), "period_s": self.period_s,
                "cores": os.cpu_count(),
                "max": round(max(loads), 2) if loads else None,
                "p50": round(statistics.median(loads), 2) if loads else None,
                # None: this box cannot tell. `unreadable` > 0: another user's
                # Python processes were there, so the count is a lower bound.
                "openems_max": max((len(e["solving"]) for e in engines), default=None),
                "openems_unreadable_max": max((len(e["unreadable"]) for e in engines),
                                              default=None)}


# --- how fast the solver ran ---------------------------------------------------

def _from_log(text: str) -> dict | None:
    """One engine log. A run killed before its summary line still printed its
    speed as it went: the median of those is used."""
    cells = _CELLS_RE.search(text)
    final = _FINAL_RE.search(text)
    ticks = [float(x) for x in _TICK_RE.findall(text)]
    if final:
        speed = float(final.group(1))
    elif ticks:
        speed = round(statistics.median(ticks), 2)
    else:
        return None
    return {"mcells_per_s": speed, "cells": int(float(cells.group(1))) if cells else None,
            "complete": final is not None}


def _from_json(obj) -> list[dict]:
    """Every solve recorded anywhere in a tool result or sidecar."""
    out: list[dict] = []
    if isinstance(obj, dict):
        speed = obj.get("engine_mcells_per_s")
        if isinstance(speed, (int, float)):
            cells = obj.get("engine_cells") or obj.get("cells")
            out.append({"mcells_per_s": float(speed),
                        "cells": int(cells) if cells else None, "complete": True})
        for v in obj.values():
            out.extend(_from_json(v))
    elif isinstance(obj, list):
        for v in obj:
            out.extend(_from_json(v))
    return out


def _load(text: str):
    try:
        return json.loads(text)
    except ValueError:
        return None


def _transcript_results(transcript: Path):
    """The JSON bodies of the run's tool results that mention a solve."""
    with transcript.open(errors="replace") as fh:
        for line in fh:
            if "engine_mcells_per_s" not in line:
                continue
            content = ((_load(line) or {}).get("message") or {}).get("content")
            for block in content if isinstance(content, list) else []:
                if not isinstance(block, dict) or block.get("type") != "tool_result":
                    continue
                body = block.get("content")
                texts = ([body] if isinstance(body, str) else
                         [b.get("text", "") for b in body or [] if isinstance(b, dict)])
                yield from (_load(t) for t in texts)


def solver_speed(run_dir: Path) -> dict | None:
    """The run's openEMS solves, slowest first, or ``None`` when it ran none.
    The same solve is usually in two or three places (log, sidecar, tool
    result), so one reported speed counts once."""
    workdir, transcript = run_dir / "workdir", run_dir / "transcript.jsonl"
    found: list[dict] = []
    for log in sorted(workdir.rglob("openems_engine.log")):
        row = _from_log(log.read_text(errors="replace"))
        if row:
            found.append({**row, "source": str(log.relative_to(workdir))})
    for pattern in ("*.antenna_verdict.json", "*.ifa_result.json"):
        for p in sorted(workdir.rglob(pattern)):
            found += [{**r, "source": p.name}
                      for r in _from_json(_load(p.read_text(errors="replace")))]
    if transcript.is_file():
        found += [{**r, "source": "transcript"}
                  for body in _transcript_results(transcript) for r in _from_json(body)]
    solves: dict[float, dict] = {}
    for row in found:
        seen = solves.get(row["mcells_per_s"])
        if seen is None:
            solves[row["mcells_per_s"]] = row
        elif seen["cells"] is None:
            seen["cells"] = row["cells"]
    if not solves:
        return None
    rows = sorted(solves.values(), key=lambda r: r["mcells_per_s"])
    slow = [r for r in rows if r["mcells_per_s"] < SPEED_FLOOR_MCELLS
            and (r["cells"] or 0) >= SPEED_MIN_CELLS]
    return {"n_solves": len(rows), "min": rows[0]["mcells_per_s"],
            "p50": round(statistics.median(r["mcells_per_s"] for r in rows), 2),
            "floor": SPEED_FLOOR_MCELLS, "floor_min_cells": SPEED_MIN_CELLS,
            "slow": slow}


# --- the flag ------------------------------------------------------------------

def infra_suspect(speed: dict | None, box_load: dict | None) -> dict:
    """``{suspect, reasons}``: a full-size solve under the speed floor, or a
    median load at or above the core count. The load rule is a judgement, not a
    fit: no recorded run has both a load series and an outcome yet."""
    reasons = [
        f"a {r['cells'] / 1e6:.1f} M cell openEMS solve ran at "
        f"{r['mcells_per_s']:g} MCells/s, under {SPEED_FLOOR_MCELLS:g} ({r['source']})"
        for r in (speed or {}).get("slow", [])]
    p50, cores = (box_load or {}).get("p50"), (box_load or {}).get("cores")
    if p50 is not None and cores and p50 >= cores:
        reasons.append(f"median load {p50:g} on {cores} cores during the session")
    return {"suspect": bool(reasons), "reasons": reasons}


def attach(harness: dict, run_dir: Path, box_load: dict | None = None) -> dict:
    """Add ``solver_speed`` and ``infra_suspect`` to a scorecard's harness
    block. A re-grade reads the load the run recorded in ``meta.json``."""
    meta = run_dir / "meta.json"
    if box_load is None and meta.is_file():
        box_load = (_load(meta.read_text(errors="replace")) or {}).get("box_load")
    speed = solver_speed(run_dir)
    return {**harness, "solver_speed": speed,
            "infra_suspect": infra_suspect(speed, box_load)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Is an openEMS solve running on this box? Exit 0 none seen, "
                    "1 one is running, 2 unknown.")
    ap.add_argument("--watch", type=float, default=0.0, metavar="SECONDS",
                    help="keep looking for this long; a tuning loop shows "
                         "nothing between two of its solves (default: one look)")
    seen = first_solve_within(ap.parse_args(argv).watch)
    print(json.dumps(seen))
    if seen is None or (seen["unreadable"] and not seen["solving"]):
        return 2
    return 1 if seen["solving"] else 0


if __name__ == "__main__":
    sys.exit(main())

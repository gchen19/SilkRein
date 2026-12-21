"""Was the box, not the model, what a run measured? (#117)

Round 9's brief A timed out inside a gate solve running at 21 MCells/s on a
loaded machine, and graded as a FAIL like any other; on a quiet box the same
scenario passed with the gate at 183. Three pieces make that visible:

* :class:`BoxSampler` — ``run_scenario.py`` samples the 1-minute load and the
  number of openEMS processes while the agent session runs, and writes the
  summary to ``meta.json`` as ``box_load``.
* :func:`solver_speed` — every openEMS solve the run left evidence of, from
  its engine logs, JSON sidecars and tool results, as
  ``scorecard.harness.solver_speed``.
* :func:`infra_suspect` — the reasons to distrust the run. A flag beside the
  verdict, never a change to it.
"""
from __future__ import annotations

import json
import os
import re
import statistics
import threading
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

def _openems_processes() -> int | None:
    """openEMS engines running now, anyone's; ``None`` without ``/proc``."""
    proc = Path("/proc")
    if not (proc / "self" / "comm").exists():
        return None
    n = 0
    for d in proc.iterdir():
        if d.name.isdigit():
            try:
                n += (d / "comm").read_text().strip().lower().startswith("openems")
            except OSError:
                continue            # it exited between the listing and the read
    return n


class BoxSampler:
    """Context manager: samples at entry, every ``period_s``, and at exit. A
    sample that fails is dropped — measuring the box must not end a paid run."""

    def __init__(self, period_s: float = SAMPLE_PERIOD_S):
        self.period_s = period_s
        self._rows: list[tuple[float, int | None]] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _sample(self) -> None:
        try:
            self._rows.append((os.getloadavg()[0], _openems_processes()))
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
                "openems_max": max(engines) if engines else None}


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

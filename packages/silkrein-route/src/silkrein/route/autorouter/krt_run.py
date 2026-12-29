"""Drive a KRT ``route.py`` run so a timeout still leaves something to read (SR-2186).

``subprocess.run(..., timeout=...)`` buffers KRT's stdout and, when the clock
runs out, kills the process and hands back nothing but a 1000-character tail:
no board, no idea how far the run got. Measured on rp2040_min (40 parts, a
QFN-56, KRT 0.22.1): the main pass is done in ~18 s, the multipoint taps by
~78 s, and then the per-net fine-parameter rescue (#331/#371) works through
41 candidate nets at 5-35 s each, 26 of them by the 600 s wall. KRT writes the
output board only after that rescue, so the run died with nothing on disk.

This runner changes how we drive KRT, not KRT:

* stdout streams to a log file and is read while the run is live;
* each time KRT reports a finished write of the board (``Successfully wrote``
  / ``Output written to`` — printed AFTER the write completes) the board is
  copied aside as a **checkpoint** — only when the copy is a whole
  s-expression (:func:`complete_board`), since KRT may already be rewriting
  it. KRT writes the board after its main pass and again after each
  final-reconciliation sub-run, so a run killed in the reconciliation still
  has a consistent board on disk;
* on the deadline ``subprocess.run`` kills the run and, when a checkpoint
  exists, it is put back at ``pcb_out`` (a write in flight at the kill can
  leave ``pcb_out`` truncated; the checkpoint never is);
* :func:`krt_progress` turns the log into the phase the run was in and how far
  it got, so a timeout with no board still says *where* it was stuck.

**A stop before the kill (SR-2566).** ``KICAD_STOP_FILE`` is KRT's own
checkpoint abort: once the file exists KRT skips every remaining routing pass
and WRITES the board as it stands. KRT 0.22.1 polled it only between nets of
the single-ended pass (on rp2040_min a stop touched at 150 s was never read),
so a run past its main pass could only be killed — and on the TFBGA-216 board
the kill came in the multi-point taps with 56 of 64 nets routed and nothing on
disk. SilkRein's KRT patch 03 (``krt_patches``) also polls it in the plan of all
nets that 0.25.1+ makes before its main pass, at every later phase boundary, and
inside Phase 3 / the rescue / the terminal escalation at net boundaries. With
``stop_after_s`` the watcher touches the file that long into
the run, leaving the rest of ``timeout_s`` (:func:`stop_after_s` sizes it) for
KRT to finish the net it is on and write; the kill stays as the backstop. A
run that exits after the stop is ``stopped`` — a PARTIAL board, not a
finished one.

**A deadline that moves once the main pass is timed (SR-2731).** A caller that
holds back part of its budget for a second run (``engines.route_krt``'s
fallback) used to fix this run's deadline before it started. With
``extend_budget`` the run starts on ``timeout_s`` as before, and the moment the
main pass is over (``main_pass_s``) :func:`extended_budget_s` decides whether
it may have more: the caller keeps only what a second run of that main pass
needs, and this run gets the rest — its deadline, and the stop's, move out
once. A run whose main pass is slow keeps the deadline it started with.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

#: Lines KRT prints once the board file is fully written.
WRITE_MARKERS = ("Successfully wrote ", "Output written to ")

# KRT 0.25 adds a count of nets waiting to be routed again: "[4/11 (1 failed)
# (2 ripped)] Routing …" (#908). Without it the main pass reads as stuck.
_MAIN_NET = re.compile(r"^\[(\d+)/(\d+)(?: \((\d+) failed\))?(?: \(\d+ ripped\))?\]"
                       r" Routing (\S+)")
# KRT 0.25.1 plans the run's nets together before the main pass (#980): minutes on a
# dense board (~230 s on rp2040_min), with none of the lines above.
_PLANNING = re.compile(r"^(?:  plan (?:round (\d+)|placing |placed)|Plan: )")
_PLANNED = re.compile(r"^Plan: (\d+) of (\d+) net\(s\) routed by a plan")
_PLAN_CUT = "Plan: ended by the stop file"
# The seconds a planning line says the plan has taken: "  plan round 1: … , 24.3 s)"
_PLAN_SECONDS = re.compile(r", ([\d.]+) s\)?$")
_RESCUE_HEAD = re.compile(r"Per-net fine-parameter rescue .*?: (\d+) candidate net")
_RESCUING = re.compile(r"^\s+Rescuing (\S+) \(")
_RECONCILE = re.compile(r"Final reconciliation: retrying (\d+)")
_TERMINAL = re.compile(r"terminal escalation: (\S+)")
_CKPT_STOP = re.compile(r"CHECKPOINT STOP \(KICAD_STOP_FILE\): \S+ exists(?: before (.*?);)?")

#: SR-2566 — how long before the kill the stop file is touched: this share of
#: the run's budget, clamped. The grace has to cover the net KRT is on when it
#: looks (a terminal-escalation rung is ~2 s, a rescue candidate 5-35 s on
#: rp2040_min) plus the write. A budget under STOP_MIN_BUDGET_S gets no stop.
STOP_GRACE_SHARE = 0.1
STOP_GRACE_MIN_S = 20.0
STOP_GRACE_MAX_S = 120.0
STOP_MIN_BUDGET_S = 3 * STOP_GRACE_MIN_S


def stop_after_s(timeout_s: float) -> float | None:
    """Seconds into a ``timeout_s`` run at which to touch KRT's stop file, or
    None when the budget is too small to leave a grace (SR-2566)."""
    if timeout_s < STOP_MIN_BUDGET_S:
        return None
    grace = min(max(STOP_GRACE_SHARE * timeout_s, STOP_GRACE_MIN_S), STOP_GRACE_MAX_S)
    return round(timeout_s - grace, 1)


def extended_budget_s(spec: dict | None, main_pass_s: float,
                      current_s: float) -> float | None:
    """The run's new ``timeout_s`` once its main pass took ``main_pass_s``, or
    None to keep ``current_s`` (SR-2731).

    ``spec`` is the caller's ``extend_budget``: ``total_s`` (everything the
    caller holds, this run's budget plus what it held back), and the share it
    still keeps back for a second run — ``keep_mult`` x ``main_pass_s``, at
    least ``keep_min_s`` and at most ``total_s - current_s`` (never less time
    than the run started with)."""
    if not spec or main_pass_s is None:
        return None
    total = float(spec["total_s"])
    held = total - current_s
    keep = max(float(spec.get("keep_min_s", 0.0)),
               float(spec.get("keep_mult", 1.0)) * main_pass_s)
    if keep >= held:
        return None
    new = round(total - keep, 1)
    return new if new > current_s else None

#: (substring, phase) in run order. Phases only move forward: the final
#: reconciliation re-runs the router and reprints ``[k/n] Routing`` lines, and
#: the multipoint pass prints indented ``[k/n] Routing MST edge`` lines.
_PHASES = (
    ("Building base obstacle map", "setup"),
    ("Multi-point Phase 3", "multipoint_taps"),
    ("Per-net fine-parameter rescue", "net_rescue"),
    ("terminal escalation:", "terminal_escalation"),
    ("Routing complete", "main_pass_complete"),
    ("Final reconciliation:", "final_reconcile"),
)


def _bare_stop_before(phase: str | None) -> str:
    """What a stop line with no ``before ...;`` clause was taken before.

    KRT's single-ended loop prints the bare form. In the main pass that is the
    next main-pass net, but the final reconciliation re-runs ``batch_route``,
    whose own single-ended loop prints the same bare line, so a stop that lands
    there is a late-phase stop and must not read as a main-pass one.
    """
    if phase in (None, "setup", "planning", "single_ended"):
        return "the next main-pass net"
    return f"the next net of a sub-run in {phase}"


def krt_progress(log: str, *, tail_lines: int = 8) -> dict:
    """How far a (possibly killed) ``route.py`` run got, read off its stdout.

    ``phase`` is the last phase banner seen; ``plan`` the plan of the nets
    together before the main pass (its last ``round``; ``planned`` of ``nets``
    once it is made; ``cut`` if the stop file ended it), None in a run without
    one; ``single_ended`` counts the main pass (``attempted`` of ``total``,
    ``failed`` so far); ``net_rescue`` the rescue pass (``attempted`` of
    ``candidates``, ``current`` net); ``writes``
    how many times the board was written; ``tail`` the last non-blank lines.
    """
    phase, rank = None, -1
    order = ["setup", "planning", "single_ended", *(name for _, name in _PHASES[1:])]
    se = {"attempted": 0, "total": None, "failed": 0, "last_net": None}
    rescue = {"candidates": None, "attempted": 0, "current": None}
    plan = None
    reconcile = None
    terminal_net = None
    ckpt_stop = None
    writes = 0
    lines = log.splitlines()
    for raw in lines:
        line = raw.rstrip()
        m = _MAIN_NET.match(line)            # column 0: the single-ended pass
        hits = [name for token, name in _PHASES if token in line]
        if m:
            hits.append("single_ended")
        if (p := _PLANNING.match(line)):
            hits.append("planning")
            plan = plan or {"round": 0, "planned": None, "nets": None}
            plan["round"] = int(p.group(1) or plan["round"])
            if line.startswith(_PLAN_CUT):
                plan["cut"] = True
        if (p := _PLANNED.match(line)):
            plan.update(planned=int(p.group(1)), nets=int(p.group(2)))
        for name in hits:
            if order.index(name) > rank:
                phase, rank = name, order.index(name)
        if m and phase == "single_ended":
            se.update(attempted=int(m.group(1)), total=int(m.group(2)),
                      failed=int(m.group(3) or 0), last_net=m.group(4))
        if (m := _RESCUE_HEAD.search(line)):
            rescue["candidates"] = int(m.group(1))
        if (m := _RESCUING.match(line)):
            rescue["attempted"] += 1
            rescue["current"] = m.group(1)
        if (m := _RECONCILE.search(line)):
            reconcile = {"nets": int(m.group(1))}
        if (m := _TERMINAL.search(line)):
            terminal_net = m.group(1)
        if ckpt_stop is None and (m := _CKPT_STOP.search(line)):
            ckpt_stop = {"before": m.group(1) or _bare_stop_before(phase)}
        if any(k in line for k in WRITE_MARKERS):
            writes += 1
    tail = [ln.strip() for ln in lines if ln.strip()][-tail_lines:]
    return {"phase": phase, "plan": plan, "single_ended": se, "net_rescue": rescue,
            "final_reconcile": reconcile, "terminal_escalation_net": terminal_net,
            "checkpoint_stop": ckpt_stop, "board_writes": writes, "tail": tail}


def main_pass_order(log: str) -> list[str]:
    """The nets in the order a run's main pass took them up, a net that was ripped up and
    routed again included, up to the final reconciliation, which starts a pass of its own."""
    out = []
    for line in log.splitlines():
        if _RECONCILE.search(line):
            break
        if (m := _MAIN_NET.match(line)):
            out.append(m.group(4))
    return out


def describe_progress(p: dict) -> str:
    """One line for a ``reason`` string."""
    se, rs = p.get("single_ended") or {}, p.get("net_rescue") or {}
    bits = [f"phase {p.get('phase') or 'unknown'}"]
    if (plan := p.get("plan")):
        cut = " cut short by the stop," if plan.get("cut") else ""
        bits.append(f"plan of the nets together{cut} {plan['planned']}/{plan['nets']} nets"
                    if plan["nets"] else
                    f"plan of the nets together not finished (round {plan['round']})")
    if se.get("total"):
        bits.append(f"main pass {se['attempted']}/{se['total']} nets "
                    f"({se['failed']} failed)")
    if rs.get("candidates"):
        bits.append(f"rescue {rs['attempted']}/{rs['candidates']} candidates"
                    + (f" (on {rs['current']})" if rs.get("current") else ""))
    if p.get("terminal_escalation_net"):
        bits.append(f"terminal escalation on {p['terminal_escalation_net']}")
    if p.get("checkpoint_stop"):
        bits.append(f"checkpoint stop before {p['checkpoint_stop']['before']}")
    bits.append(f"{p.get('board_writes', 0)} board write(s)")
    return ", ".join(bits)


@dataclass
class KrtRun:
    """What :func:`run_streamed` saw. ``returncode`` is None after a kill."""
    returncode: int | None
    stdout: str
    stderr: str
    seconds: float
    timed_out: bool = False
    checkpoints: int = 0
    torn_copies: int = 0
    restored_checkpoint: bool = False
    progress: dict = field(default_factory=dict)
    #: SR-2566: seconds into the run the stop file was touched (None: never),
    #: and whether the run then exited on its own — a written PARTIAL board.
    stop_requested_s: float | None = None
    stopped: bool = False
    #: seconds into the run the first post-main-pass line appeared (None: the main
    #: pass never ended), less the joint plan's (#980) — start-up plus main pass.
    main_pass_s: float | None = None
    #: SR-2731: the deadline the run ended under (``timeout_s``, or the later one
    #: ``extend_budget`` granted at the end of the main pass, then also in
    #: ``extended_to_s``), and when the stop file was then due.
    budget_s: float | None = None
    extended_to_s: float | None = None
    stop_due_s: float | None = None


def complete_board(text: str) -> bool:
    """Whether ``text`` is a whole s-expression: one top-level form, parens
    balanced outside quoted strings. A board copied while KRT was rewriting it
    is torn, and fails this."""
    depth, in_str, esc, closed = 0, False, False, False
    for ch in text:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "(":
            if closed:
                return False
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return False
            closed = depth == 0
    return closed and not in_str


#: Lines that only appear once the single-ended main pass is over.
_AFTER_MAIN_PASS = (*(token for token, _ in _PHASES[1:]), "CHECKPOINT STOP",
                    "[REROUTE ", "Reroute cancelled", "Sync pcb_data")


class _Watcher(threading.Thread):
    """Tails the run's stdout file while ``subprocess.run`` blocks, and copies
    the board to the checkpoint each time KRT reports a finished write."""

    def __init__(self, log: Path, pcb_out: Path, ckpt: Path, poll_s: float,
                 stop_file: Path | None = None, stop_at_s: float | None = None,
                 stop_on_main_pass: bool = False, budget_s: float | None = None,
                 extend_budget: dict | None = None):
        super().__init__(daemon=True)
        self.log, self.pcb_out, self.ckpt, self.poll_s = log, pcb_out, ckpt, poll_s
        self.stop_file, self.stop_at_s = stop_file, stop_at_s
        self.stop_on_main_pass = stop_on_main_pass
        self.budget_s, self.extend_budget = budget_s, extend_budget
        self.extended_to_s: float | None = None
        self.t0 = time.monotonic()
        self.done = threading.Event()
        self.checkpoints = 0
        self.torn = 0
        self.stop_requested_s: float | None = None
        self.main_pass_s: float | None = None
        self.plan_s: float | None = None     # None until the plan is over
        self._plan_t0: float | None = None
        self._buf = ""

    def elapsed(self) -> float:
        return round(time.monotonic() - self.t0, 1)

    def maybe_stop(self) -> None:
        """Touch KRT's stop file once ``stop_at_s`` has passed, or (with
        ``stop_on_main_pass``) as soon as the main pass is over (SR-2566)."""
        if self.stop_file is None or self.stop_requested_s is not None:
            return
        due_at = None if self.stop_at_s is None else round(self.stop_at_s - self._plan_lead(), 1)
        due = due_at is not None and self.elapsed() >= due_at
        if not (due or (self.stop_on_main_pass and self.main_pass_s is not None)):
            return
        if due:
            self.stop_at_s = due_at          # what the caller is told
        self.stop_file.write_text("")
        self.stop_requested_s = self.elapsed()

    def _plan_lead(self) -> float:
        """How much sooner a run still planning is stopped: twice the usual grace in all.
        It has every planned route left to lay, 67 s for 116 routes on a 139-net board (#980)."""
        planning = self._plan_t0 is not None and self.plan_s is None and self.main_pass_s is None
        return max(0.0, self.budget_s - self.stop_at_s) if planning and self.budget_s else 0.0

    def maybe_extend(self) -> None:
        """Once, at the end of the main pass: move the deadline (and the stop
        due before it) out to what :func:`extended_budget_s` grants (SR-2731).
        Not once a stop has been touched — the run is already writing — nor
        on the last read after the run has ended."""
        spec, self.extend_budget = self.extend_budget, None
        if (spec is None or self.budget_s is None or self.stop_requested_s is not None
                or self.done.is_set()):
            return
        new = extended_budget_s(spec, self.main_pass_s, self.budget_s)
        if new is None:
            return
        self.budget_s = self.extended_to_s = new
        if self.stop_at_s is not None:
            self.stop_at_s = stop_after_s(new) or self.stop_at_s

    def _time_plan(self, line: str) -> None:
        """Set ``plan_s``, the wall of KRT's joint plan up to the first main-pass net
        (#980): the second run a reserve is kept for does without it. The first line the
        plan prints ends its round 1, so the start is that line less the seconds it names."""
        if self._plan_t0 is None and _PLANNING.match(line):
            m = _PLAN_SECONDS.search(line)
            self._plan_t0 = max(0.0, self.elapsed() - (float(m.group(1)) if m else 0.0))
        elif self._plan_t0 is not None and self.plan_s is None and _MAIN_NET.match(line):
            self.plan_s = round(self.elapsed() - self._plan_t0, 1)

    def scan(self, reader) -> None:
        self._buf += reader.read()
        *lines, self._buf = self._buf.split("\n")
        for line in lines:
            if self.main_pass_s is None:
                self._time_plan(line)
            if self.main_pass_s is None and any(tok in line for tok in _AFTER_MAIN_PASS):
                self.main_pass_s = round(self.elapsed() - (self.plan_s or 0.0), 1)
                self.maybe_extend()
            if any(k in line for k in WRITE_MARKERS) and self.pcb_out.exists():
                # the file may already be mid-rewrite by the time we look: keep
                # the previous checkpoint unless this copy is a whole board
                text = self.pcb_out.read_text(errors="replace")
                if complete_board(text):
                    tmp = self.ckpt.with_suffix(".tmp")
                    tmp.write_text(text)
                    tmp.replace(self.ckpt)
                    self.checkpoints += 1
                else:
                    self.torn += 1

    def run(self) -> None:
        with open(self.log, errors="replace") as reader:
            while not self.done.is_set():
                self.scan(reader)
                self.maybe_stop()
                self.done.wait(self.poll_s)
            self.scan(reader)


def _run_to_moving_deadline(cmd: list, watcher: _Watcher, **popen_kw) -> int:
    """``subprocess.run(cmd, timeout=...)`` where the timeout is
    ``watcher.budget_s`` as it stands, read again every half second, since
    :meth:`_Watcher.maybe_extend` can move it while the run is live (SR-2731).
    Counted from the watcher's start, like everything it reports. Returns the
    exit code, or raises ``TimeoutExpired`` after the kill."""
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, **popen_kw)
    returncode: int | None = None
    try:
        while returncode is None:
            left = watcher.budget_s - (time.monotonic() - watcher.t0)
            if left <= 0:
                break
            try:
                returncode = proc.wait(timeout=min(left, 0.5))
            except subprocess.TimeoutExpired:
                continue
    finally:
        if proc.poll() is None:          # the deadline, or an interrupt
            proc.kill()
            proc.wait()
    if returncode is None:
        raise subprocess.TimeoutExpired(cmd, watcher.budget_s)
    return returncode


def run_streamed(cmd: list, *, timeout_s: float, pcb_out: Path, cwd: str | None,
                 env_extra: dict | None = None, workdir: Path | None = None,
                 poll_s: float = 0.25, stop_after_s: float | None = None,
                 stop_on_main_pass: bool = False,
                 extend_budget: dict | None = None) -> KrtRun:
    """Run ``cmd`` (a ``route.py`` that routes ``pcb_out`` in place) until it
    exits or ``timeout_s`` passes; see the module docstring. With
    ``stop_after_s`` the run gets ``KICAD_STOP_FILE`` and the file is touched
    that many seconds in; with ``stop_on_main_pass`` also as soon as the main
    pass is over — a run that only has to bring back the main pass's board
    (SR-2566). With ``extend_budget`` the deadline may move out once, at the
    end of the main pass (:func:`extended_budget_s`, SR-2731); without it the
    run is the plain ``subprocess.run`` it always was. Logs, the checkpoint
    and the stop file live in ``workdir`` (default: beside ``pcb_out``) and
    are removed afterwards."""
    pcb_out = Path(pcb_out)
    work = Path(workdir) if workdir else pcb_out.parent
    stem = f".{pcb_out.stem}.krt_run.{os.getpid()}.{threading.get_ident()}"
    out_path, err_path = work / f"{stem}.stdout", work / f"{stem}.stderr"
    ckpt = work / f"{stem}.checkpoint.kicad_pcb"
    stop_file = (work / f"{stem}.stop" if stop_after_s is not None or stop_on_main_pass
                 else None)
    env = dict(os.environ, PYTHONUNBUFFERED="1", **(env_extra or {}))
    if stop_file is not None:
        stop_file.unlink(missing_ok=True)
        env["KICAD_STOP_FILE"] = str(stop_file)
    t0 = time.monotonic()
    timed_out, returncode, extra_out, extra_err = False, None, "", ""
    out_path.write_text("")
    watcher = _Watcher(out_path, pcb_out, ckpt, poll_s, stop_file, stop_after_s,
                       stop_on_main_pass, budget_s=timeout_s, extend_budget=extend_budget)
    try:
        watcher.start()
        try:
            with open(out_path, "a") as fo, open(err_path, "w") as fe:
                if extend_budget:
                    returncode = _run_to_moving_deadline(
                        cmd, watcher, stdout=fo, stderr=fe, text=True, cwd=cwd, env=env)
                else:
                    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL,
                                          stdout=fo, stderr=fe, text=True, cwd=cwd,
                                          env=env, timeout=timeout_s, check=False)
                    returncode = proc.returncode
                    # a caller-supplied runner may hand the text back instead
                    extra_out = proc.stdout if isinstance(proc.stdout, str) else ""
                    extra_err = proc.stderr if isinstance(proc.stderr, str) else ""
        except subprocess.TimeoutExpired as e:
            timed_out = True
            extra_out = e.stdout.decode("utf-8", "replace") if isinstance(
                e.stdout, bytes) else (e.stdout or "")
        finally:
            watcher.done.set()
            watcher.join()
        stdout = out_path.read_text(errors="replace") + extra_out
        stderr = (err_path.read_text(errors="replace") if err_path.exists() else "") + extra_err
        restored = False
        if timed_out and ckpt.exists():
            shutil.copy(ckpt, pcb_out)
            restored = True
        progress = krt_progress(stdout)
        return KrtRun(returncode=returncode, stdout=stdout, stderr=stderr,
                      seconds=round(time.monotonic() - t0, 1), timed_out=timed_out,
                      checkpoints=watcher.checkpoints, torn_copies=watcher.torn,
                      restored_checkpoint=restored,
                      progress=progress,
                      stop_requested_s=watcher.stop_requested_s,
                      # KRT said it took the stop, and then exited on its own
                      stopped=bool(watcher.stop_requested_s is not None and not timed_out
                                   and returncode == 0 and progress["checkpoint_stop"]),
                      main_pass_s=watcher.main_pass_s,
                      budget_s=watcher.budget_s, extended_to_s=watcher.extended_to_s,
                      stop_due_s=watcher.stop_at_s)
    finally:
        watcher.done.set()
        for p in (out_path, err_path, ckpt, ckpt.with_suffix(".tmp"), stop_file):
            if p is None:
                continue
            p.unlink(missing_ok=True)

"""Stop a cycling Freerouting run on its FIRST occurrence, through 2.5.0's API server (SR-2746).

SR-2700 learns a pass cap from a run's pass log (:mod:`fr_pass_cap`) and applies
it to the next run of the same job — only a repeat benefits, because the CLI
has no in-run stop channel. Freerouting 2.5.0 also ships an HTTP API server
(``--api_server.enabled=true``), and a job routed through it can be watched
pass by pass and cancelled. This module drives the jar that way:

1. launch the jar as a server bound to ``127.0.0.1:<free port>`` with the SAME
   load-bearing flags the CLI path uses (``--user_data_path`` with the headless
   ``freerouting.json``, ``-host``, ``-mt 1``, the optimiser thread cap, the
   neck-down settings — :func:`freerouting.freerouting_cli_args` minus
   ``-de``/``-do``), plus a one-job, no-auth API (``authentication.enabled=false``;
   the server listens on loopback only);
2. session → enqueue → upload the DSN → post the board-load settings
   (:func:`load_time_settings`, SR-2891) → start;
3. poll the job record and its log; every completed pass is parsed with
   :func:`fr_budget.passes_from_log` and checked with :func:`periodic_cycle`;
   a cycle — or the budget's self-stop point — cancels the job.

**Why not SR-2700's detector (:func:`fr_pass_cap.cycle_cap`), measured on bga100
(2026-11-23, API job):** it fires once three passes after the best fail to beat
it while any score repeats — on pass 4 of ``725.46, 286.21, 725.46, 292.44``
— and pass 5 then IMPROVED to 737.92 (21 unrouted vs 22). Run to its own end
that job shipped 21 unconnected; stopped by ``cycle_cap`` it shipped 22.
Freerouting alternates a good board with a ripped-up one and still improves
the good one now and then, so "a score repeated" is not "the run is
cycling". :func:`periodic_cycle` waits for the scores since the best pass to
repeat a whole period (``A B A B`` for period 2, ``A A A A`` for 1, two full
copies for 3-4): on that job it fires at pass 10, after the improvement.

**What cancel returns, measured on bga100 (2026-11-23):** the job ends
``CANCELLED`` and ``GET /output`` then REFUSES (400, "has no valid output") —
but Freerouting has restored its best board first (it logs a 0.00 s pseudo-pass
with the best score) and the job record still names that board's ``crc32`` and
``size``. ``GET /output`` while the job runs serves the LIVE board (it changes
every few seconds mid-pass, throttled), so the driver keeps every distinct
board it has been served, keyed by ``zlib.crc32`` of its bytes, and ships the
one whose CRC the job record names at the end. Two feeds fill that store: the
polled ``GET /output``, and the SSE stream ``GET /output/stream``, which the
server ticks every 200 ms, sends a board whenever its CRC changed, and closes
only AFTER the tick that sees ``COMPLETED``/``CANCELLED`` — so the restored
board reaches the driver even when it differs from every board served while the
job ran. (A 1 s poll alone missed the restored board once on bga100: the pass
whose board was restored ended between two polls and its board was replaced
before the next.) A board the driver never saw is not guessed at: the run fails
with that reason.

**Same board as the CLI (SR-2891).** Freerouting's scheduler loads a job's board
with the settings the job holds AT THAT MOMENT and applies the board-level
overrides (copper-to-edge clearance, hole clearance, clearance tolerance, plane
nets, plane-as-obstacle) only then; the defaults/DSN/CLI merge comes after. A
CLI job is queued holding its merged settings, an API job held a bare
``RouterSettings`` — so the API board was loaded without the jar's default
250 µm copper-to-edge clearance, and routed differently from the first pass.
Posting :func:`load_time_settings` before start makes the two boards one:
measured on bga100 the fanout board hash goes from the API's own to the CLI's.

Opt-in: ``options["cycle_stop"] = True`` or ``SILKROUTE_FR_CYCLE_STOP=1``;
jars older than :data:`MIN_VERSION` keep the CLI path. If the server does not
come up the backend falls back to the CLI path. The result is graded by KiCad's
DRC like any other route; what happened is ``stats["cycle_stop"]``.
"""
from __future__ import annotations

import base64
import contextlib
import json
import os
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .fr_budget import passes_from_log
from .fr_watchdog import WatchedRun

ENV = "SILKROUTE_FR_CYCLE_STOP"
#: The oldest jar with the job API this driver was measured against.
MIN_VERSION = (2, 5)
#: The zero UUID the headless ``freerouting.json`` uses as its profile id; the
#: API refuses a session without a profile header even with auth off.
PROFILE_ID = "00000000-0000-0000-0000-000000000000"
READY_TIMEOUT_S = 60.0
POLL_S = 1.0
#: Job states after which nothing changes.
TERMINAL = frozenset({"COMPLETED", "CANCELLED", "TIMED_OUT", "TERMINATED", "INVALID"})
#: A silent SSE connection is dropped after this long (the poll still runs).
STREAM_TIMEOUT_S = 600.0
#: How long the stream may take to deliver its last board after the job ends.
STREAM_DRAIN_S = 5.0


#: Longest repeating score period looked for, in passes.
MAX_PERIOD = 4
#: A period must fill at least this many passes (twice, at least) to count.
MIN_WINDOW = 4


def periodic_cycle(passes: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The run is cycling when the scores from its best pass on end in a
    period of 1..:data:`MAX_PERIOD` passes repeated ``max(2, ceil(4 / k))``
    times; ``None`` otherwise. Same record shape as
    :func:`fr_pass_cap.cycle_cap` (``cap`` = the best pass), plus ``period``."""
    scored = [p for p in passes if p.get("score") is not None]
    if not scored:
        return None
    best = max(scored, key=lambda p: p["score"])          # max() keeps the first
    tail = [round(p["score"], 2) for p in scored if p["pass"] >= best["pass"]]
    for k in range(1, MAX_PERIOD + 1):
        reps = max(2, -(-MIN_WINDOW // k))
        window = tail[-k * reps:]
        if len(window) == k * reps and window == window[:k] * reps:
            after = [p for p in scored if p["pass"] > best["pass"]]
            return {"cap": best["pass"], "best_score": best["score"],
                    "best_unrouted": best.get("unrouted"), "passes_seen": len(scored),
                    "after_best": len(after), "period": k,
                    "wasted_s": round(sum(p["seconds"] for p in after), 1)}
    return None


def wants_api(options: dict, version_tuple: tuple) -> bool:
    """Is the API path asked for, on a jar that has it?"""
    flag = options.get("cycle_stop")
    if flag is None:
        flag = os.environ.get(ENV, "").strip().lower() in ("1", "true", "on", "yes")
    return bool(flag) and tuple(version_tuple[:2]) >= MIN_VERSION


def server_args(cli_args: list[str], port: int) -> list[str]:
    """The CLI argv with ``-de``/``-do`` and any job timeout dropped (the driver
    stops the job itself) and the API server switched on."""
    out, skip = [], False
    for a in cli_args:
        if skip:
            skip = False
            continue
        if a in ("-de", "-do"):
            skip = True
            continue
        if a.startswith("--router.job_timeout="):
            continue
        out.append(a)
    return [*out, "--api_server.enabled=true",
            f"--api_server.endpoints=http://127.0.0.1:{port}",
            "--api_server.max_parallel_jobs=1",
            "--api_server.authentication.enabled=false"]


#: SR-2891 — the settings Freerouting 2.5.0 applies to the BOARD at load time
#: (``HeadlessBoardManager.applyRouterSettingsForLoadedBoard``: copper-to-edge
#: and hole clearance, clearance tolerance, plane nets, plane-as-obstacle), with
#: the values ``DefaultSettings`` gives them. See :func:`load_time_settings`.
LOAD_TIME_DEFAULTS: dict[str, Any] = {
    "copper_to_edge_clearance_um": 250.0,
    "hole_clearance_um": 0.0,
    "clearance_tolerance_um": 1.0,
    "plane_nets": [],
    "plane_as_obstacle": False,
}


def load_time_settings(cli_args: list[str]) -> dict[str, Any]:
    """SR-2891: the board-load settings the CLI job has and the API job lacks.

    Both paths go through ``RoutingJobScheduler``, which loads the board with
    the job's CURRENT ``routerSettings`` and merges defaults + DSN + CLI only
    afterwards — and the board-level overrides are applied only at that load.
    The CLI job (``CliRunner``) holds the merged settings before it is queued,
    so its board gets them; an API job holds a bare ``RouterSettings`` (set by
    ``POST /input``), so its board is loaded WITHOUT them — on bga100 a
    different board and a different pass 1. Posting these as job settings
    before start puts them in place at load. The values follow the CLI job's
    merge order: ``DefaultSettings`` < the ``router`` section of the
    ``--user_data_path`` ``freerouting.json`` < ``--router.<key>=`` argv."""
    out = {k: (list(v) if isinstance(v, list) else v)
           for k, v in LOAD_TIME_DEFAULTS.items()}
    for a in cli_args:
        if a.startswith("--user_data_path="):
            out.update(_json_router_keys(Path(a.partition("=")[2]) / "freerouting.json"))
    for a in cli_args:
        key, _, val = a.removeprefix("--router.").partition("=")
        if a.startswith("--router.") and key in out:
            out[key] = _cli_value(key, val)
    return out


def _json_router_keys(path: Path) -> dict[str, Any]:
    try:
        router = json.loads(path.read_text()).get("router") or {}
    except (OSError, ValueError, AttributeError):
        return {}
    return {k: v for k, v in router.items() if k in LOAD_TIME_DEFAULTS and v is not None}


def _cli_value(key: str, val: str) -> Any:
    if key == "plane_nets":
        return [n.strip() for n in val.split(",") if n.strip()]
    if key == "plane_as_obstacle":
        return val.strip().lower() in ("1", "true", "yes", "on")
    return float(val)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ApiError(RuntimeError):
    """An API call answered with a non-2xx status."""

    def __init__(self, method: str, path: str, code: int, data: Any):
        super().__init__(f"{method} {path} -> {code}: {data}")


class FrApiClient:
    """The few v1 endpoints the driver needs, over ``urllib``."""

    def __init__(self, base: str, timeout_s: float = 30.0, host: str = "kicad-mcp"):
        self.base = base.rstrip("/")
        self.timeout_s = timeout_s
        self.started: str | None = None
        self.headers = {"Content-Type": "application/json",
                        # 2.5.0 refuses a value that is not "<Tool>/<Version>"
                        "Freerouting-Environment-Host": host if host.count("/") == 1
                        else f"{host.replace('/', '-')}/1.0",
                        "Freerouting-Profile-ID": PROFILE_ID}

    def call(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        req = urllib.request.Request(
            self.base + path, method=method, headers=self.headers,
            data=None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                code, raw = r.status, r.read()
        except urllib.error.HTTPError as e:
            code, raw = e.code, e.read()
        try:
            return code, (json.loads(raw) if raw else None)
        except ValueError:
            return code, raw.decode("utf-8", "replace")

    def _ok(self, method: str, path: str, body: Any = None) -> Any:
        code, data = self.call(method, path, body)
        if code >= 300:
            raise ApiError(method, path, code, data)
        return data

    def ready(self) -> bool:
        try:
            return self.call("GET", "/v1/system/status")[0] == 200
        except (OSError, urllib.error.URLError):
            return False

    def start_job(self, dsn: bytes, name: str,
                  settings: dict[str, Any] | None = None) -> str:
        sid = self._ok("POST", "/v1/sessions/create", {})["id"]
        jid = self._ok("POST", "/v1/jobs/enqueue",
                       {"session_id": sid, "name": name, "priority": "NORMAL"})["id"]
        self._ok("POST", f"/v1/jobs/{jid}/input",
                 {"filename": f"{name}.dsn", "data": base64.b64encode(dsn).decode()})
        if settings:        # SR-2891: before start, so they are there at board load
            self._ok("POST", f"/v1/jobs/{jid}/settings", settings)
        self._ok("PUT", f"/v1/jobs/{jid}/start")
        self.started = jid
        return jid

    def job(self, jid: str) -> dict:
        return self._ok("GET", f"/v1/jobs/{jid}") or {}

    def logs(self, jid: str) -> list[str]:
        data = self._ok("GET", f"/v1/jobs/{jid}/logs") or []
        return [str(e.get("message", "")) if isinstance(e, dict) else str(e) for e in data]

    def output(self, jid: str) -> bytes | None:
        """The board the job serves now (202 while running), ``None`` when it
        serves none (204, or 400 after a cancel)."""
        code, data = self.call("GET", f"/v1/jobs/{jid}/output")
        if code in (200, 202) and isinstance(data, dict) and data.get("data"):
            return base64.b64decode(data["data"])
        return None

    def stream_outputs(self, jid: str, sink: Callable[[bytes], None]) -> None:
        """Feed every board the SSE output stream sends to ``sink`` until the
        server closes it (after the job ends) or the connection fails."""
        req = urllib.request.Request(f"{self.base}/v1/jobs/{jid}/output/stream",
                                     headers={**self.headers, "Accept": "text/event-stream"})
        with contextlib.suppress(OSError, ValueError), \
                urllib.request.urlopen(req, timeout=STREAM_TIMEOUT_S) as r:
            data: list[str] = []
            for raw in r:
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                if line.startswith("data:"):
                    data.append(line[5:].lstrip())
                elif not line and data:
                    payload = json.loads("\n".join(data))
                    data = []
                    if isinstance(payload, dict) and payload.get("data"):
                        sink(base64.b64decode(payload["data"]))

    def cancel(self, jid: str) -> None:
        self._ok("PUT", f"/v1/jobs/{jid}/cancel")


@dataclass
class _Watch:
    """One job's state as the driver has seen it."""
    boards: dict[int, bytes] = field(default_factory=dict)
    log: list[str] = field(default_factory=list)
    passes: list[dict] = field(default_factory=list)
    cancelled: str | None = None          # "cycle" | "budget"
    cycle: dict | None = None
    cancel_at_pass: int | None = None
    job: dict = field(default_factory=dict)
    jid: str = ""

    def see_board(self, data: bytes | None) -> None:
        if data:
            self.boards.setdefault(zlib.crc32(data), data)

    def see_logs(self, lines: list[str]) -> None:
        if len(lines) > len(self.log):
            self.log = list(lines)
            self.passes = passes_from_log("\n".join(self.log))


def _crc(job: dict) -> int | None:
    out = job.get("output") or {}
    return int(out["crc32"]) if out.get("crc32") is not None else None


def _poll_once(client: FrApiClient, jid: str, w: _Watch) -> None:
    w.job = client.job(jid)
    crc = _crc(w.job)
    if crc is not None and crc not in w.boards:
        w.see_board(client.output(jid))
    w.see_logs(client.logs(jid))


def _maybe_cancel(client: FrApiClient, jid: str, w: _Watch, elapsed: float,
                  stop_s: float | None) -> None:
    if w.cancelled:
        return
    if (found := periodic_cycle(w.passes)) is not None:
        w.cancelled, w.cycle = "cycle", found
    elif stop_s is not None and elapsed >= stop_s:
        w.cancelled = "budget"
    else:
        return
    w.cancel_at_pass = len(w.passes)
    client.cancel(jid)


def drive_job(client: FrApiClient, dsn: bytes, name: str, *, timeout_s: float,
              stop_s: float | None, poll_s: float = POLL_S,
              settings: dict[str, Any] | None = None,
              clock: Callable[[], float] = time.monotonic,
              sleep: Callable[[float], None] = time.sleep) -> tuple[_Watch, bool]:
    """Run one job to its end; ``(watch, hard_timeout)``. Cancels on a cycle or
    at ``stop_s``; gives up (``hard_timeout``) at ``timeout_s``."""
    t0 = clock()
    jid = client.start_job(dsn, name, settings)
    w = _Watch(jid=jid)
    stream = threading.Thread(target=client.stream_outputs, args=(jid, w.see_board),
                              name="fr-api-output-stream", daemon=True)
    stream.start()
    while True:
        _poll_once(client, jid, w)
        if w.job.get("state") in TERMINAL:
            stream.join(STREAM_DRAIN_S)
            return w, False
        elapsed = clock() - t0
        if elapsed >= timeout_s:
            return w, True
        _maybe_cancel(client, jid, w, elapsed, stop_s)
        sleep(poll_s)


def shipped_board(client: FrApiClient, w: _Watch) -> tuple[bytes | None, str]:
    """The board to ship and why: the board whose CRC the final job record
    names (the best Freerouting restored), fetched now if the job still serves
    it (COMPLETED), else matched among the boards served while it ran."""
    crc = _crc(w.job)
    if crc is None:
        return None, "the job names no output board"
    if crc not in w.boards and w.job.get("state") == "COMPLETED":
        w.see_board(client.output(w.jid))
    if crc in w.boards:
        return w.boards[crc], "the job's final board (matched by crc32)"
    return None, (f"the job's final board (crc32 {crc}) was never served while it ran "
                  f"({len(w.boards)} boards seen)")


def _record(w: _Watch, why: str, elapsed: float, data: bytes | None) -> dict:
    last = w.passes[-1] if w.passes else {}
    return {"engine": "api", "reason": w.cancelled or w.job.get("state", "").lower(),
            "state": w.job.get("state"), "stopped_after_pass": w.cancel_at_pass,
            "cycle": w.cycle, "completed_passes": len(w.passes[:w.cancel_at_pass]),
            "shipped": bool(data), "shipped_how": why,
            "shipped_score": last.get("score"), "shipped_unrouted": last.get("unrouted"),
            "boards_seen": len(w.boards), "elapsed_s": round(elapsed, 1)}


def _stop(proc: subprocess.Popen) -> None:
    """End OUR server child by its handle — never anything else."""
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=30)


def _wait_ready(proc: subprocess.Popen, client: FrApiClient, ready_s: float) -> bool:
    t0 = time.monotonic()
    while time.monotonic() - t0 < ready_s:
        if proc.poll() is not None:
            return False
        if client.ready():
            return True
        time.sleep(0.25)
    return False


def run_api(java_jar: list[str], cli_args: list[str], dsn_path: Path, ses_path: Path,
            timeout_s: float, stop_s: float | None, *, host: str = "kicad-mcp",
            poll_s: float | None = None,
            ready_s: float = READY_TIMEOUT_S) -> WatchedRun | None:
    """Route ``dsn_path`` through a private API server; ``None`` when the
    server never came up or refused the job before it started (the caller
    falls back to the CLI)."""
    t0 = time.monotonic()
    poll_s = POLL_S if poll_s is None else poll_s
    port = free_port()
    log_path = Path(ses_path).with_suffix(".api_server.log")
    client = FrApiClient(f"http://127.0.0.1:{port}", host=host)
    with open(log_path, "w") as fh:
        proc = subprocess.Popen([*java_jar, *server_args(cli_args, port)],
                                stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT)
        try:
            if not _wait_ready(proc, client, ready_s):
                return None
            try:
                w, hard = drive_job(client, Path(dsn_path).read_bytes(), Path(dsn_path).stem,
                                    timeout_s=max(timeout_s - (time.monotonic() - t0), 1.0),
                                    stop_s=stop_s, poll_s=poll_s,
                                    settings=load_time_settings(cli_args))
            except (ApiError, OSError, KeyError, TypeError) as e:
                if not client.started:      # nothing routed yet: the CLI can
                    return None
                return _failed_run(log_path, t0, f"API job failed: {e}")
            data, why = (None, "hard timeout") if hard else shipped_board(client, w)
        finally:
            _stop(proc)
    if data:
        Path(ses_path).write_bytes(data)
    server_log = log_path.read_text(errors="replace") if log_path.exists() else ""
    rec = _record(w, why, time.monotonic() - t0, data)
    return WatchedRun(returncode=0 if data else 1,
                      # the server's stdout already carries every job log line;
                      # the job log stands in only when it is empty (no double count)
                      stdout=server_log if server_log.strip() else "\n".join(w.log) + "\n",
                      stderr="",
                      timed_out=hard, elapsed_s=round(time.monotonic() - t0, 1),
                      stats={"cycle_stop": rec, "budget_cancel": w.cancelled == "budget"})


def _failed_run(log_path: Path, t0: float, why: str) -> WatchedRun:
    log = log_path.read_text(errors="replace") if log_path.exists() else ""
    return WatchedRun(returncode=1, stdout=log, stderr=why, elapsed_s=round(
        time.monotonic() - t0, 1), stats={"cycle_stop": {"engine": "api", "error": why}})

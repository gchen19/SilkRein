"""What a running ``build_project`` is doing, for a caller who asks (#498).

A build can run for many minutes and has no default time limit, so an agent must be able
to tell a build that is working from one that is stuck or dead. :func:`recording` opens
a :class:`Record` for one build; the code it runs reports through :func:`enter`,
:func:`doing`, :func:`count`, :func:`best`, :func:`ship_check` and :func:`note`. The
record is held in this process's registry and written, atomically, to
``<project>.kicad_mcp.build_status.json`` beside the output, so another process can read it
too. :func:`status` reads both.

* **Only between builds.** The search calls in at the points it already visits between
  candidate builds, never inside one. ``last_update_seconds_ago`` is therefore up to one
  candidate build old while a build is healthy.
* **It never steers a build.** Nothing here returns anything the build reads. With no
  record open every call returns at once; a status that cannot be written is dropped.
* **A build refused before it did anything leaves no file.** The file appears with the
  first stage after ``reading_spec``; until then only this process knows the build.
* **A dead build reads as dead.** The file names the process that wrote it by pid and
  start time. ``state: "running"`` in a file whose process is gone is reported as
  ``"dead"``: a killed build cannot say so itself. A file from another machine or
  container cannot be checked and reads ``process_alive: null``.
"""
from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import os
import platform
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path

from . import inflight

__all__ = ["LOCK", "SUFFIX", "Record", "best", "count", "doing", "enter", "note", "now",
           "open_record", "process_alive", "recording", "records", "sheet", "ship_check",
           "stage_held", "status", "status_path"]

SCHEMA = 1
SUFFIX = ".kicad_mcp.build_status.json"
#: The least time between two writes of the file. A change of stage is always written.
WRITE_EVERY_SECONDS = 1.0
#: How many finished builds the registry remembers.
KEEP_FINISHED = 8
BUNDLE_SUFFIXES = (".kicad_pro", ".kicad_pcb", ".kicad_dru", ".kicad_sch")

_clock = time.time
_LOCK = LOCK = threading.RLock()
_RECORDS: list[Record] = []            # this process's builds, oldest first
_OPEN: ContextVar[Record | None] = ContextVar("build_status_record", default=None)


def status_path(out_dir, project_name: str) -> Path:
    return Path(out_dir).expanduser() / f"{project_name}{SUFFIX}"


class Record:
    """One build's status: ``data`` is what the file holds."""

    def __init__(self, out_dir, project_name: str):
        now = _clock()
        self.path = status_path(out_dir, project_name)
        self.token = inflight.current()
        self.last_write = 0.0
        self.held = False                  # inside :func:`stage_held`
        self.under_way = False             # past reading the spec: the file may be written
        self.data = {
            "schema": SCHEMA, "project": project_name, "state": "running",
            "started_at": now, "updated_at": now, "finished_at": None,
            "stage": "reading_spec", "stage_started_at": now, "doing": None,
            "stages_done": [], "counts": {}, "best_so_far": None, "notes": {},
            "stop": None,                  # #619: set by ``build_stop``
            "process": _this_process(), "files_before": _stamps(self.path.parent)}

    def change(self, *, force: bool = False, **fields) -> None:
        with _LOCK:
            self.data.update(fields, updated_at=_clock())
            self.write(force=force)

    def enter(self, name: str) -> None:
        with _LOCK:
            now = _clock()
            self.data["stages_done"].append({
                "stage": self.data["stage"],
                "seconds": round(now - self.data["stage_started_at"], 1)})
            self.change(force=True, stage=name, stage_started_at=now, doing=None)

    def write(self, *, force: bool) -> None:
        """The file, unless the build is still reading its spec, the file was just
        written, its directory does not exist yet (the build creates it), or a later
        build of the same project has taken it over."""
        now = time.monotonic()
        too_soon = not force and now - self.last_write < WRITE_EVERY_SECONDS
        if not self.under_way or too_soon or _newest(self.path) is not self:
            return
        tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
        with contextlib.suppress(OSError):
            if self.path.parent.is_dir():
                self.last_write = now
                tmp.write_text(json.dumps(self.data, indent=1, default=str) + "\n",
                               encoding="utf-8")
                os.replace(tmp, self.path)

    def snapshot(self) -> dict:
        with _LOCK:
            return json.loads(json.dumps(self.data, default=str))

    def progress(self) -> dict:
        """The message of the server's progress heartbeat (:mod:`.inflight`)."""
        return {"message": summary(_view(self.snapshot(), self.path, alive=True))}


def _newest(path: Path) -> Record | None:
    return next((r for r in reversed(_RECORDS) if r.path == path), None)


def now() -> float:
    return _clock()


def open_record() -> Record | None:
    """The record of the build this code runs in."""
    return _OPEN.get()


def records() -> list[Record]:
    """This process's builds, newest first."""
    with _LOCK:
        return list(reversed(_RECORDS))


def _stamps(folder: Path) -> dict[str, int]:
    """``{file name: mtime_ns}`` of the KiCad files in ``folder``."""
    out = {}
    with contextlib.suppress(OSError):
        for p in folder.iterdir():
            if p.suffix in BUNDLE_SUFFIXES:
                with contextlib.suppress(OSError):
                    out[p.name] = p.stat().st_mtime_ns
    return out


# -- what a build reports ----------------------------------------------------------

@contextlib.contextmanager
def recording(out_dir, project_name: str) -> Iterator[Record]:
    """Record one build. The caller sets the final state with :meth:`Record.change`; left
    unset it is ``finished``, or ``failed`` when an exception leaves the block."""
    rec = Record(out_dir, project_name)
    with _LOCK:
        _RECORDS.append(rec)
        done = [r for r in _RECORDS if r.data["state"] != "running"]
        for old in done[:max(0, len(done) - KEEP_FINISHED)]:
            _RECORDS.remove(old)
    if rec.token is not None:
        rec.token.set_progress_source(rec.progress)
    opened = _OPEN.set(rec)
    try:
        yield rec
    except BaseException as exc:
        rec.change(state="failed", reason=f"{type(exc).__name__}: {exc}"[:500])
        raise
    finally:
        _OPEN.reset(opened)
        state = rec.data["state"]
        rec.enter("ended")
        rec.change(force=True, finished_at=_clock(),
                   state="finished" if state == "running" else state)


def enter(name: str) -> None:
    """The build has entered ``name``."""
    rec = _OPEN.get()
    if rec is not None and not rec.held and rec.data["stage"] != name:
        rec.under_way = True
        rec.enter(name)


@contextlib.contextmanager
def stage_held(name: str) -> Iterator[None]:
    """``name`` for the whole block: a stage entered inside it is part of it."""
    enter(name)
    rec = _OPEN.get()
    if rec is None or rec.held:
        yield
        return
    rec.held = True
    try:
        yield
    finally:
        rec.held = False


def doing(text: str) -> None:
    """What the stage is on now, in a few words."""
    rec = _OPEN.get()
    if rec is not None:
        rec.change(doing=text)


def count(name: str, n: int, limit: int | None = None, unit: str = "") -> None:
    """``n`` units of ``name`` spent, of ``limit``."""
    rec = _OPEN.get()
    if rec is not None:
        with _LOCK:
            rec.data["counts"][name] = {"count": n, "limit": limit, "unit": unit}
            rec.change()


def best(combo: dict, tiers, *, cost: float | None = None, displaced_by: str = "") -> None:
    """The best sheet reached so far: its lever combo, its defect counts by tier, and
    the area-weighted legibility cost the search ranks equals by. No ``tiers``: not
    scored in the search's frame (the rescue ladder and the lane search judge in others).

    ``ship_checked`` is false until :func:`ship_check` says the sheet drawn for the pick
    passed: the counts here are the search's, and that check can still refuse the pick.
    ``displaced_by``: what refused the pick this one replaces, when a check did."""
    rec = _OPEN.get()
    if rec is not None:
        names = ("lethal", "hard", "soft", "cosmetic")
        before = rec.data["best_so_far"]
        same = bool(before) and before["levers"] == dict(combo)
        replaced = before.get("replaced") if before and (same or not tiers) else None
        if displaced_by and before and not same:
            replaced = {"levers": before["levers"], "refused": displaced_by}
        rec.change(best_so_far={
            "levers": dict(combo), **dict(zip(names, tiers, strict=False)),
            **({} if cost is None else {"legibility_cost": round(float(cost), 1)}),
            "ship_checked": False,
            **({"replaced": replaced} if replaced else {})})


def ship_check(combo: dict, *, refused: str = "") -> None:
    """The verdict of the check on the sheet as it ships, for ``combo``: passed, or
    ``refused`` and why. Reported by the check the build makes anyway. When it follows a
    refusal of another pick, that one is named in ``replaced``."""
    rec = _OPEN.get()
    if rec is None:
        return
    before = rec.data["best_so_far"] or {}
    row = before if before.get("levers") == dict(combo) else {"levers": dict(combo)}
    row = {k: v for k, v in row.items() if k != "refused"}
    if before.get("refused") and "levers" in before and before["levers"] != dict(combo):
        row["replaced"] = {"levers": before["levers"], "refused": before["refused"]}
    rec.change(force=True, best_so_far={
        **row, "ship_checked": not refused, **({"refused": refused} if refused else {})})


def sheet(name: str, number: int, of: int) -> None:
    """The build has started sheet ``number`` of ``of``: a search of its own, with its
    own counts and its own best."""
    rec = _OPEN.get()
    if rec is not None:
        with _LOCK:
            rec.under_way = True
            rec.data.update(counts={}, best_so_far=None)
            rec.data["notes"]["sheet"] = {"name": name, "number": number, "of": of}
            rec.enter("schematic")


def note(**fields) -> None:
    """Facts that hold for the rest of the build (``board_first``, ...)."""
    rec = _OPEN.get()
    if rec is not None:
        with _LOCK:
            rec.data["notes"].update(fields)
            rec.change()


# -- is the process that wrote it still there ----------------------------------------

def _short_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


@functools.lru_cache(maxsize=1)
def _machine() -> str:
    """An opaque key for "the same process table": the host and, on Linux, the pid
    namespace. Hashed: the file sits in a project folder that may be published."""
    space = ""
    with contextlib.suppress(OSError):
        space = os.readlink("/proc/self/ns/pid")
    return _short_hash(f"{platform.node()}|{space}")


def _this_process() -> dict:
    pid = os.getpid()
    return {"pid": pid, "started": _process_start(pid), "machine": _machine()}


def _process_start(pid: int) -> str | None:
    """When process ``pid`` started, as text to compare; ``""`` when there is no such
    process, ``None`` when this platform cannot say."""
    if sys.platform.startswith("linux"):
        try:
            stat = Path(f"/proc/{pid}/stat").read_text()
            boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        except FileNotFoundError:
            return "" if Path("/proc/self/stat").exists() else None
        except OSError:
            return None
        state, *rest = stat.rsplit(")", 1)[1].split()      # the name may hold spaces
        return "" if state in "ZX" else f"{_short_hash(boot)}:{rest[18]}"
    if sys.platform == "win32":
        return _windows_process_start(pid)
    try:
        got = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], text=True,
                             capture_output=True, timeout=5, check=False,
                             stdin=subprocess.DEVNULL, env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError):
        return None
    return got.stdout.strip()


def _windows_process_start(pid: int) -> str | None:
    import ctypes
    from ctypes import wintypes
    query_limited, invalid_parameter, still_active = 0x1000, 87, 259
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(query_limited, False, pid)
    if not handle:
        return "" if ctypes.get_last_error() == invalid_parameter else None
    try:
        code, times = wintypes.DWORD(), [wintypes.FILETIME() for _ in range(4)]
        at = wintypes.HANDLE(handle)
        if not (kernel.GetExitCodeProcess(at, ctypes.byref(code))
                and kernel.GetProcessTimes(at, *map(ctypes.byref, times))):
            return None
        if code.value != still_active:
            return ""
        return f"{times[0].dwHighDateTime}:{times[0].dwLowDateTime}"
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))


def process_alive(process: dict) -> bool | None:
    """Is the process that wrote a status still running? ``None``: cannot be told."""
    if process.get("machine") != _machine() or not process.get("started"):
        return None
    now = _process_start(int(process["pid"]))
    return None if now is None else now == process["started"]


# -- reading ------------------------------------------------------------------------

def _files(data: dict, folder: Path) -> dict:
    """The project's KiCad files on disk, and whether this build wrote each."""
    before, project = data.get("files_before") or {}, data["project"]
    now = _stamps(folder)
    return {name: {"written_by_this_build": before.get(name) != stamp}
            for name, stamp in sorted(now.items())
            if before.get(name) != stamp or Path(name).stem == project}


def _view(data: dict, path: Path, *, alive: bool | None) -> dict:
    """A record as a caller reads it: durations, the verdict on the process, the files."""
    state, now = data["state"], _clock()
    running = state == "running"
    if running and alive is False:
        state = "dead"
    # A dead build's clock stopped at the last thing it said.
    end = data["finished_at"] or (now if state == "running" else data["updated_at"])
    began = datetime.fromtimestamp(data["started_at"], timezone.utc)
    out = {"project": data["project"], "state": state,
           "started_at": began.isoformat(timespec="milliseconds"),
           "stage": data["stage"], "doing": data["doing"],
           "seconds_total": round(end - data["started_at"], 1),
           "seconds_in_stage": round(end - data["stage_started_at"], 1),
           "last_update_seconds_ago": round(now - data["updated_at"], 1),
           "process_alive": alive, "counts": data["counts"],
           "best_so_far": data["best_so_far"], **data["notes"],
           "files_on_disk": _files(data, path.parent),
           "stages_done": data["stages_done"], "status_file": str(path)}
    if not running:
        for key in ("stage", "doing", "seconds_in_stage"):
            del out[key]
    if data.get("reason"):
        out["reason"] = data["reason"]
    if data.get("stop"):
        out["stop"] = _stop_view(data["stop"], now if state == "running" else end)
    return out


def _stop_view(stop: dict, until: float) -> dict:
    """#619: when the build was asked to stop, and what it did about it."""
    asked = datetime.fromtimestamp(stop["requested_at"], timezone.utc)
    return {**stop, "requested_at": asked.isoformat(timespec="milliseconds"),
            "seconds_since_request": round(until - stop["requested_at"], 1)}


def summary(view: dict) -> str:
    """One line for a person: the stage, the time, the candidate count."""
    if "stage" not in view:
        return f"{view['project']}: {view['state']} after {view['seconds_total']:.0f} s"
    now = (f"{view['project']}: {view['state']}, {view['stage']} for "
           f"{view['seconds_in_stage']:.0f} s of {view['seconds_total']:.0f} s")
    parts = [now]
    if view["doing"]:
        parts.append(str(view["doing"]))
    parts += [f"{c['count']} of at most {c['limit']} {c['unit']}"
              for name, c in view["counts"].items() if name == "lever_candidates"]
    if view.get("stop"):
        parts.append(f"asked to stop {view['stop']['seconds_since_request']:.0f} s ago")
    return "; ".join(parts)


def _of_process(rec: Record) -> dict:
    view = _view(rec.snapshot(), rec.path, alive=True)
    if view["state"] == "running" and getattr(rec.token, "cancelled", False):
        view["client_cancelled"] = True
    return view


def _of_file(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return _view(data, path, alive=process_alive(data["process"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def status(out_dir=None, project_name: str | None = None) -> list[dict]:
    """The builds known for ``out_dir`` (and ``project_name``), newest first. Without
    ``out_dir``: the builds this process ran or is running."""
    with _LOCK:
        mine = list(reversed(_RECORDS))
    if out_dir is None:
        return [{**v, "summary": summary(v)} for v in map(_of_process, mine)
                if project_name in (None, v["project"])]
    folder = Path(out_dir).expanduser()
    paths = ([status_path(folder, project_name)] if project_name
             else sorted(folder.glob(f"*{SUFFIX}")))
    paths += [r.path for r in mine if r.path not in paths and r.path.parent == folder
              and project_name in (None, r.data["project"])]
    views = []
    for path in paths:
        here = [r for r in mine if r.path == path]
        # an older build of the same project the client gave up on may still be running
        here = [r for i, r in enumerate(here) if i == 0 or r.data["state"] == "running"]
        views += map(_of_process, here) if here else filter(None, [_of_file(path)])
    views.sort(key=lambda v: (v["state"] == "running", v["started_at"]), reverse=True)
    return [{**v, "summary": summary(v)} for v in views]

"""Ask a running ``build_project`` to finish with the best sheet it has (#619).

A build has no default time limit, and :mod:`.build_status` says what a running one is
doing. This is the other half: :func:`request` leaves a request with the build, and the
build reads it with :func:`asked` at the points where it already asks whether a deadline
has passed, between candidate builds. The request changes nothing by itself: what a
search does about it is the search's own code.

Two ways to a build, one answer:

* **a build of this process** (the MCP server that runs both tools): the request is set
  on its status record;
* **a build of another process**: the request is a small file beside the build's status
  file, ``<project>.kicad_mcp.stop_request.json``. It names the build by its process and
  start time, so a request that arrives after its build ended is never obeyed by the
  next one. The build reads it at its next check and removes it when it ends
  (:func:`listening`).

Not covered: a build with no status record (a direct library call of ``build_project``).
"""
from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

from . import build_status

__all__ = ["SUFFIX", "asked", "listening", "request", "request_path", "seconds_since"]

SUFFIX = ".kicad_mcp.stop_request.json"


def request_path(status_file: Path) -> Path:
    """Where a request for the build that writes ``status_file`` goes."""
    return status_file.with_name(
        status_file.name.removesuffix(build_status.SUFFIX) + SUFFIX)


def _read(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _identity(data: dict) -> dict:
    """Which build a status record is: its process and its start time."""
    return {"started_at": data.get("started_at"), "process": data.get("process")}


# -- the build's side ----------------------------------------------------------------

def asked() -> bool:
    """Has the build this code runs in been asked to stop? False with no record open."""
    rec = build_status.open_record()
    if rec is None:
        return False
    if rec.data["stop"] is None:
        got = _read(request_path(rec.path))
        if got and _identity(got) == _identity(rec.data):
            _set(rec, got.get("requested_at"))
    return rec.data["stop"] is not None


def seconds_since() -> float | None:
    """How long ago the build this code runs in was asked to stop."""
    rec = build_status.open_record()
    stop = rec.data["stop"] if rec is not None else None
    return None if stop is None else round(build_status.now() - stop["requested_at"], 1)


@contextlib.contextmanager
def listening(rec: build_status.Record) -> Iterator[None]:
    """Remove the build's request file when the build ends, and one left by an earlier
    build. A request for another build of the project that is still running stays."""
    try:
        yield
    finally:
        path = request_path(rec.path)
        got = _read(path)
        if got is not None and (got.get("started_at") or 0) <= rec.data["started_at"]:
            with contextlib.suppress(OSError):
                path.unlink()


def _set(rec: build_status.Record, when: float | None = None) -> None:
    rec.change(force=True, stop={"requested_at": when or build_status.now(),
                                 "requested_in_stage": rec.data["stage"],
                                 "best_at_request": rec.data["best_so_far"]})


# -- the caller's side ---------------------------------------------------------------

def request(out_dir, project_name: str | None = None) -> dict:
    """Ask the running build(s) of one project under ``out_dir`` to stop.

    ``{ok: True, asked: [{project, how, stage, best_so_far, process_alive}]}``, or
    ``ok: False`` with a ``reason``: nothing is running there, or several projects are
    and no name picks one. Asking twice is asking once."""
    folder = Path(out_dir).expanduser()
    here, elsewhere = _running(folder, project_name)
    names = sorted({r.data["project"] for r in here} | {d["project"] for _, d, _ in elsewhere})
    if not names:
        return {"ok": False, "reason": f"no running build under {folder}"
                + (f" for project {project_name!r}" if project_name else "")}
    if len(names) > 1:
        return {"ok": False, "projects": names,
                "reason": "more than one project is being built there; pass project_name"}
    rows = [_ask_record(r) for r in here]
    for path, data, alive in elsewhere:
        try:
            _write_request(path, data)
        except OSError as exc:
            return {"ok": False, "reason": "the build runs in another process and the "
                                           f"request file could not be written: {exc}"}
        rows.append(_row(data, "request_file", alive))
    return {"ok": True, "asked": rows}


def _running(folder: Path, project_name: str | None) -> tuple[list, list]:
    """``(records, files)``: this process's running builds in ``folder``, and
    ``(status file, its data, process alive?)`` of those other processes run."""
    mine = [r for r in build_status.records() if r.path.parent == folder
            and project_name in (None, "", r.data["project"])]
    known = {r.path for r in mine}
    paths = ([build_status.status_path(folder, project_name)] if project_name
             else sorted(folder.glob(f"*{build_status.SUFFIX}")))
    files = []
    for path in paths:
        data = None if path in known else _read(path)
        if not data or data.get("state") != "running" or not data.get("project"):
            continue
        alive = build_status.process_alive(data.get("process") or {})
        if alive is not False:
            files.append((path, data, alive))
    return [r for r in mine if r.data["state"] == "running"], files


def _ask_record(rec: build_status.Record) -> dict:
    with build_status.LOCK:
        if rec.data["stop"] is None:
            _set(rec)
        return _row(rec.snapshot(), "in_process", True)


def _row(data: dict, how: str, alive: bool | None) -> dict:
    return {"project": data["project"], "how": how, "stage": data.get("stage"),
            "best_so_far": data.get("best_so_far"), "process_alive": alive}


def _write_request(status_file: Path, data: dict) -> None:
    path = request_path(status_file)
    if (_read(path) or {}).get("started_at") == data.get("started_at"):
        return                                    # asked already
    now = build_status.now()
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps({
        "schema": 1, "project": data["project"], **_identity(data), "requested_at": now,
        "requested": datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds"),
    }, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)

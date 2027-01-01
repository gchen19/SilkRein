"""How the tools that write a record keep its index entry (#471).

``build_project``, ``verify`` and ``record_part_selection`` are here, the other writers in
``design_record_writers``; ``design/design_record_index_471.md`` lists the few that are not
wired.

An index that cannot be written never fails the tool: the work is done and the files are
there. That holds for a bug in this module too (#1174), so every failure is caught. The result
then says ``design_records: {recorded: false, reason}``, and ``check_design_records`` reports
the drift.
"""
from __future__ import annotations

import functools
import inspect
import re
from collections.abc import Callable
from pathlib import Path

from silkrein.analysis import design_records as dr
from silkrein.analysis.traceability import design_inputs
from silkrein.core.ignored_checks import FIELDS, unclean_fields
from silkrein.core.parity_grade import Parity
from silkrein.core.run_report import read_report
from silkrein.core.workspace import confine, workspace_root
from silkrein.schematic.authoring.lockfile import lock_path_for

KEY = "design_records"


def cleared(project: dr.Project) -> dr.Project:
    """``project``, once it and every file its index names are inside the workspace root
    (when one is set). An index, a trace and an origin record are files anyone can edit."""
    if workspace_root() is not None:
        confine(project.home)
        for path in dr.referenced_files(project):
            confine(path)
    return project


def _not_recorded(exc: Exception) -> dict:
    return {"recorded": False, "reason": f"{type(exc).__name__}: {exc}"}


# --- build_project ----------------------------------------------------------------

def _fab_profile(project: dr.Project, spec: dict, before: dict, tool: str) -> list[dict]:
    """The fab profile the spec's board names, resolved as the build resolves it. A spec
    that names none gets an entry only to replace one that did."""
    from silkrein.core.authoring.board_spec_fabs import get_fab_profile
    board = spec.get("board")
    name = board.get("fab_profile") if isinstance(board, dict) else None
    if not name:
        if before["fab_profile"]["indexed"] is None:
            return []
        return [dr.entry(project, "fab_profile", path=None, written_by=tool, value=None)]
    key = get_fab_profile(name, layers=board.get("layers", 2)).key
    return [dr.entry(project, "fab_profile", path=None, written_by=tool, value=key,
                     sha256=dr.fab_profile_sha256(key))]


def _sub_sheets(files: dict) -> list[dict]:
    """The ``{path, lock}`` rows of ``files["sub_sheets"]``. A refused build lists bare paths
    there (#1174); the lock then is the one beside the sheet, when there is one."""
    return [_beside_lock(sub) if isinstance(sub, str) else sub
            for sub in files.get("sub_sheets") or ()]


def _beside_lock(sheet: str) -> dict:
    lock = lock_path_for(sheet)
    return {"path": sheet, "lock": str(lock) if lock.is_file() else None}


def _locks(files: dict) -> dict[str, str]:
    """``{record: path}`` of the lock, or of each sub-sheet's."""
    out = {"lock": files.get("lock")}
    for sub in _sub_sheets(files):
        path = sub.get("lock")
        if path:
            sheet = Path(path).name.partition(".")[0]
            out["lock." + re.sub(r"[^A-Za-z0-9_-]", "_", sheet)] = path
    return {k: v for k, v in out.items() if v}


def sheet_record(project: dr.Project, path: Path) -> str:
    """The record a sheet file is: ``schematic``, or ``schematic.<sheet>`` below the root."""
    if path.resolve() == project.conventional("schematic").resolve():
        return "schematic"
    return "schematic." + re.sub(r"[^A-Za-z0-9_-]", "_", path.name.partition(".")[0])


def _sheets(project: dr.Project, files: dict) -> dict[str, str]:
    """``{record: path}`` of every sheet the build left. Always recorded, not only once
    somebody edited one: the build is what writes a sheet most often, and without its entry
    an edit by hand would show nowhere until ERC had graded the sheet."""
    paths = [files.get("sch"), *(sub.get("path") for sub in _sub_sheets(files))]
    return {sheet_record(project, Path(p)): p for p in paths if p}


def _build_entries(project: dr.Project, spec: dict, spec_sha: str, result: dict,
                   before: dict) -> list[dict]:
    tool, files = "build_project", result["files"]
    kept = (dr.read_index(project)[0].get("spec") or {}).get("path")
    out = [dr.entry(project, "spec", written_by=tool, sha256=spec_sha,
                    path=project.resolve(kept) if kept else None)]
    out += _fab_profile(project, spec, before, tool)
    written = {"project_rules": files.get("pro"), "custom_rules": files.get("dru"),
               **_locks(files), **_sheets(project, files)}
    out += [dr.entry(project, name, path=path, written_by=tool)
            for name, path in written.items() if path and Path(path).is_file()]
    if (before["custom_rules"]["indexed"]
            and not project.conventional("custom_rules").exists()):
        # the build took its last rule out, and the file with it
        out.append(dr.entry(project, "custom_rules", path=None, written_by=tool))
    out.append(dr.entry(
        project, "build", path=(result.get("full_report") or {}).get("result"),
        written_by=tool,
        outcome={"ok": bool(result.get("ok")), "warnings": len(result.get("warnings") or ())},
        computed_from={"records": {"spec": spec_sha,
                                   "constraints": before["constraints"]["on_disk"]}}))
    return out


def _start_build(call: dict) -> tuple:
    project = cleared(dr.Project(Path(call["out_dir"]), call["project_name"]))
    return project, dr.spec_sha256(call["spec"]), dr.snapshot(project)


def _finish_build(call: dict, started: tuple, result: dict) -> dict:
    project, spec_sha, before = started
    entries = _build_entries(project, call["spec"], spec_sha, result, before)
    return dr.record_run(project, entries, before, "build_project")


def indexes_build(tool: Callable) -> Callable:
    """Wrap the ``build_project`` tool: index what it wrote. The spec, the constraints and
    the old hashes are taken before the build, so an edit made while it runs shows as
    one. A build that left no project file indexes nothing."""
    signature = inspect.signature(tool)

    @functools.wraps(tool)
    def wrapped(*args, **kwargs):
        bound = signature.bind(*args, **kwargs)
        bound.apply_defaults()
        call = bound.arguments
        started, why = None, None
        try:
            started = _start_build(call)
        except Exception as exc:
            why = _not_recorded(exc)
        result = tool(*args, **kwargs)
        if not isinstance(result, dict) or not (result.get("files") or {}).get("pro"):
            return result
        try:
            result[KEY] = why or _finish_build(call, started, result)
        except Exception as exc:
            result[KEY] = _not_recorded(exc)
        return result

    return wrapped


# --- verify -----------------------------------------------------------------------

class VerifyRun:
    """One ``verify`` call. The design is hashed at construction, before kicad-cli reads
    it. Only a project that has an index is recorded: verifying a board somebody else
    drew starts none, and leaves the result as it was."""

    def __init__(self, project_path: str, sch: Path | None, pcb: Path | None):
        self.why: dict | None = None
        self.design: dict[str, dict | None] = {}
        self.pcb = pcb
        self.project = dr.project_of(project_path)
        self.indexed = self.project.index.is_dir()
        if not self.indexed:
            return
        try:
            cleared(self.project)
            self.before = dr.snapshot(self.project)
            if sch:
                self.design["erc"] = self._inputs([sch])
            if pcb:     # DRC also compares the board with its schematic (parity)
                self.design["drc"] = self._inputs([pcb, *([sch] if sch else [])])
        except Exception as exc:
            self.why = _not_recorded(exc)

    def _inputs(self, files: list[Path]) -> dict | None:
        return design_inputs.collect({}, self.project.home / "index", None,
                                     [str(f) for f in files])

    def _entry(self, record: str, run, outcome: dict) -> list[dict]:
        if run is None or not run.report or not run.artifacts:
            return []                       # kicad-cli wrote no report: nothing to point at
        return [dr.entry(self.project, record, path=run.artifacts[0], written_by="verify",
                         outcome=outcome, computed_from={"design": self.design.get(record)})]

    def record(self, erc, drc, completeness: dict, parity: Parity | None = None) -> dict:
        """``{"design_records": …}`` for the result: the ERC and DRC reports indexed, each
        with its counts and the design files it graded. ``{}`` without an index."""
        if not self.indexed:
            return {}
        if self.why is None:
            try:
                self.why = dr.record_run(self.project, [
                    *self._entry("erc", erc, _erc_outcome(completeness)),
                    *self._entry("drc", drc, _drc_outcome(drc, self.pcb, parity=parity))],
                    self.before, "verify")
            except Exception as exc:
                self.why = _not_recorded(exc)
        return {KEY: self.why}


def _erc_outcome(completeness: dict) -> dict:
    """The verdict of ``erc_completeness``, and why it is not clean when the count of
    errors does not say it."""
    return {"errors": completeness.get("errors"), "clean": completeness.get("clean"),
            **{k: completeness[k] for k in FIELDS if k in completeness}}


def _drc_outcome(drc, pcb: Path | None = None, waivers: list[dict] | None = None,
                 parity: Parity | None = None) -> dict:
    """``parity``: how the board compares with its schematic; None for a run that was not
    asked to compare them, whose count is then null and not zero."""
    report = read_report(drc)
    if report is None:                      # not graded: no counts, not zeros
        return dict.fromkeys(("errors", "violations", "unconnected", "parity"))
    rows = report.get("violations") or []
    return {"errors": sum(r.get("severity") == "error" for r in rows),
            "violations": len(rows), "unconnected": len(report.get("unconnected_items") or []),
            **(parity.fields() if parity else {"parity": None}),
            # a weakened check is on the record too
            **unclean_fields(report, pcb, waivers, parity)}


# --- part selections (#597) -------------------------------------------------------

def start_selection(project_path: str) -> tuple[dr.Project, dict] | dict:
    """The project a selection is recorded for and its records before that, or why its
    index cannot be used. Give either to :func:`index_selection`."""
    from silkrein.parts.footprints.compare.selection import project_of
    try:
        project = cleared(dr.Project(*project_of(project_path)))
        return project, dr.snapshot(project)
    except Exception as exc:
        return _not_recorded(exc)


def index_selection(started: tuple | dict, result: dict) -> dict:
    """``result`` of a recorded selection with its index entry written. A choice of a part
    is intent, so it starts the index of a project that has none."""
    if not result.get("ok"):
        return result
    if isinstance(started, dict):
        return {**result, KEY: started}
    project, before = started
    said = result["index_entry"]
    try:
        new = dr.entry(project, said["record"], path=result["path"], sha256=said["sha256"],
                       written_by="record_part_selection")
        return {**result, KEY: dr.record_run(project, [new], before, "record_part_selection")}
    except Exception as exc:
        return {**result, KEY: _not_recorded(exc)}


def _apart(project: dr.Project, name: str, row: dict) -> str | None:
    """What to say of an entry that names another file than the one the check compares."""
    here = project.conventional(name)
    if not row["path"] or project.resolve(row["path"]) == here:
        return None
    if row["state"] != "missing":
        return (f"{name} is kept in {row['path']}, not beside the project, and was not "
                f"compared with the design")
    if here is None or not here.is_file():
        return None                             # gone: the index check says so
    return (f"the index entry of {name} names {row['path']}, which is not there; {here.name} "
            f"was compared with the design. record_design_change with record_files="
            f"{{{name!r}: <that file>}} corrects the entry")


def with_part_selections(project: dr.Project, report: dict) -> dict:
    """``report`` of ``dr.check`` with whether the design still uses the parts that were
    chosen. Only when a selection is recorded; that part reads the schematic. An index
    entry nobody can read, or none at all, does not hide a selection."""
    mark = "part_selection."
    rows = {r["record"]: r for r in report.get("records") or () if r["record"].startswith(mark)}
    broken = any(Path(p.get("file") or "").name.startswith(mark)
                 for p in report.get("problems") or ())
    if not (rows or broken or any(name.startswith(mark) for name in project.slotted())):
        return report
    from silkrein.parts.footprints.compare.selection import check_selections
    pro = project.home / f"{project.stem}.kicad_pro"
    got = check_selections(str(pro if pro.is_file() else pro.with_suffix(".kicad_sch")))
    said = [text for name, row in rows.items() if (text := _apart(project, name, row))]
    if said:
        got = {**got, "ok": False, "messages": [*got.get("messages", ()), *said]}
    return {**report, "ok": report["ok"] and got["ok"], "part_selections": got}

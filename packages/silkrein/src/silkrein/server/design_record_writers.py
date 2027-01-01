"""The tools beside ``build_project`` and ``verify`` that keep a design record (#471).

One decorator, :func:`keeps`, and one ``start`` function per kind of record. ``start`` runs
before the tool: it finds the project, hashes what the tool is about to read, and returns
the function that records the result. The rules are ``design_record_hooks``'s:

* a tool records only into an index that exists, so a board somebody else drew gets none.
  Two write intent BEFORE the first build (constraints, a trace that names its project);
  they start the index when the project has no ``.kicad_pro`` yet, or the build after them
  would report their file as ``not_indexed``;
* an index that cannot be read or written never fails the tool;
* a tool called by a tool records nothing: the outer one does, on the files that stay.

``design/design_record_index_471.md`` has the table of records and their writers.
"""
from __future__ import annotations

import contextlib
import functools
import inspect
import json
import re
import shutil
from collections.abc import Callable
from contextvars import ContextVar
from pathlib import Path

from silkrein.analysis import design_records as dr
from silkrein.analysis.traceability import design_inputs, model
from silkrein.core.check_waivers import WAIVED
from silkrein.core.report_folder import REPORTS, report_path
from silkrein.server import check_waiver_record
from silkrein.server.design_record_hooks import (
    KEY,
    _build_entries,
    _drc_outcome,
    _erc_outcome,
    _not_recorded,
    cleared,
    sheet_record,
)
from silkrein.server.design_review_table import check_waivers

#: What ``start`` returns: result -> the ``design_records`` value, or None for nothing.
Finish = Callable[[dict], "dict | None"]

_INSIDE: ContextVar[bool] = ContextVar("inside_a_recorded_tool", default=False)


def keeps(start: Callable[[dict, str], Finish | None]) -> Callable:
    """Decorate a tool with the records ``start(call arguments, tool name)`` keeps."""
    def decorate(tool: Callable) -> Callable:
        signature = inspect.signature(tool)

        @functools.wraps(tool)
        def wrapped(*args, **kwargs):
            if _INSIDE.get():
                return tool(*args, **kwargs)
            bound = signature.bind(*args, **kwargs)
            bound.apply_defaults()
            token = _INSIDE.set(True)
            try:
                finish, why = _attempt(start, bound.arguments, tool.__name__)
                result = tool(*args, **kwargs)
                if isinstance(result, dict):
                    if finish is not None:
                        got, why = _attempt(finish, result)
                        why = why or got
                    if why is not None:
                        result[KEY] = why
                return result
            finally:
                _INSIDE.reset(token)

        return wrapped
    return decorate


def _attempt(fn: Callable, *args) -> tuple:
    """``(fn(*args), None)``, or ``(None, why it was not recorded)``: a routed board is not
    lost to a bug in its bookkeeping."""
    try:
        return fn(*args), None
    except Exception as exc:
        return None, _not_recorded(exc)


# --- shared pieces ------------------------------------------------------------------

def _open(project: dr.Project, *, may_start: bool = False) -> dr.Project | None:
    """``project`` when this run is to be recorded in it, else None."""
    new = may_start and project.home.is_dir() and not (
        project.home / f"{project.stem}.kicad_pro").exists()
    return cleared(project) if project.index.is_dir() or new else None


def _into(project: dr.Project, tool: str,
          entries: Callable[[dict], list[dict]]) -> Finish:
    """The ``Finish`` that records ``entries(result)`` in ``project``."""
    before = dr.snapshot(project)

    def finish(result: dict) -> dict | None:
        rows = entries(result)
        return dr.record_run(project, rows, before, tool) if rows else None
    return finish


def _design(project: dr.Project, files: list[Path]) -> dict | None:
    """``files`` and the sheets and rules they lead to, hashed now."""
    return design_inputs.collect({}, project.home / "index", None, [str(f) for f in files])


def _same(a: Path | str, b: Path | str) -> bool:
    return Path(a).resolve() == Path(b).resolve()


def _rules_entry(project: dr.Project, path: Path, tool: str) -> dict:
    """The entry of a rule file. One beside another board of the project (a routed copy)
    is ``custom_rules.<board stem>``, as a sub-sheet's lock is ``lock.<sheet>``."""
    record = "project_rules" if path.suffix == ".kicad_pro" else "custom_rules"
    if not _same(path, project.conventional(record)):
        record += "." + re.sub(r"[^A-Za-z0-9_.-]", "_", path.stem)
    return dr.entry(project, record, path=path, written_by=tool)


class _RuleFiles:
    """The two rule files of ``board`` before the tool; :meth:`changed` indexes those the
    tool wrote. One it left alone keeps its entry, so an edit by hand still shows."""

    def __init__(self, project: dr.Project, board: Path, tool: str):
        self.project, self.tool = project, tool
        self.was = {p: self._sha(p) for p in (board.with_suffix(".kicad_pro"),
                                              board.with_suffix(".kicad_dru"))}

    @staticmethod
    def _sha(path: Path) -> str | None:
        return design_inputs.file_row(path, path.parent)["sha256"] if path.is_file() else None

    def changed(self) -> list[dict]:
        return [_rules_entry(self.project, p, self.tool) for p, was in self.was.items()
                if self._sha(p) not in (None, was)]


class _Reports:
    """The ERC / DRC report files a tool may overwrite. ``verify`` indexed them, so a tool
    that writes one says what it now holds."""

    def __init__(self, *folders: Path):
        self.folders = {f.resolve() for f in folders}
        self.was = self._stamps()

    def _stamps(self) -> dict[Path, tuple[int, int]]:
        found = [p for f in self.folders if f.is_dir()
                 for kind in ("erc", "drc") for p in f.glob(f"*.{kind}.json")]
        return {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in found}

    def entry(self, project: dr.Project, record: str, graded: list[Path], tool: str, *,
              parity: bool = True, waivers: list[dict] | None = None,
              place: Path | None = None, gap: str | None = None) -> list[dict]:
        """The entry for the report on ``graded[0]`` when the tool wrote one, else ``[]``.
        A report older than a file it graded grades something else by now: it is left as
        the drift it is. ``waivers``: those given to a review, not on record before it.
        ``place``: where the report is, when not beside the design. ``gap``: why the run
        compared the board with no schematic; the report itself does not say so."""
        report = (place or graded[0].with_suffix(f".{record}.json")).resolve()
        now = self._stamps().get(report)
        if now is None or now == self.was.get(report):
            return []
        design = _design(project, graded)
        newest = max(project.resolve(r["path"]).stat().st_mtime_ns for r in design["files"])
        if newest > now[0]:
            return []
        if place is not None:
            report = _kept(project, report)
        doc = json.loads(report.read_text(encoding="utf-8"))
        return [dr.entry(project, record, path=report, written_by=tool,
                         outcome=_outcome(record, doc, graded[0], parity=parity, waivers=waivers,
                                          gap=gap),
                         computed_from={"design": design})]


def _kept(project: dr.Project, report: Path) -> Path:
    """``report`` in the project's records. A review that starts the index (a waiver) wrote
    it to the cache, and an entry must name a file that travels with the project."""
    folder = project.root / REPORTS
    if _same(report.parent, folder):
        return report
    folder.mkdir(parents=True, exist_ok=True)
    return Path(shutil.copy2(report, folder / report.name))


def _outcome(record: str, doc: dict, design: Path, *, parity: bool,
             waivers: list[dict] | None = None, gap: str | None = None) -> dict:
    if record == "erc":
        from silkrein.core.erc_severity import erc_completeness
        return _erc_outcome(erc_completeness(doc, design, waivers))

    class _Drc:
        report = doc
    if not parity:                              # not run: no count, not zero
        return _drc_outcome(_Drc, design, waivers)
    from silkrein.core.parity_grade import grade, not_compared
    from silkrein.core.schematic import origin_schematic
    sch = origin_schematic(design)
    return _drc_outcome(_Drc, design, waivers,
                        grade(doc, design, sch, gap=not_compared(None, sch, gap)))


# --- a routing step's board ---------------------------------------------------------

def _unconnected(result: dict) -> int | None:
    if "unconnected_after" in result:
        return result["unconnected_after"]
    report = result.get("drc_after")
    rows = report.get("unconnected_items") if isinstance(report, dict) else None
    return len(rows) if isinstance(rows, list) and not report.get("truncated") else None


def _errors(result: dict) -> int | None:
    by_type = result.get("drc_errors_by_type")
    if isinstance(by_type, dict):
        return sum(by_type.values())
    report = result.get("drc_after")
    rows = report.get("violations") if isinstance(report, dict) else None
    if not isinstance(rows, list) or report.get("truncated"):
        return None
    return sum(r.get("severity") == "error" for r in rows)


def _route_basis(project: dr.Project, src: Path) -> dict[str, dict]:
    """``{stored path: row}`` of the design ``src`` is: its own files and, when ``src`` is
    the board the last routing step left, what that step started from. A chain of steps
    then still goes stale with the placed board it began with."""
    rows: dict[str, dict] = {}
    last = dr.read_index(project)[0].get("route")
    if last and last["path"] and _same(project.resolve(last["path"]), src) \
            and dr.current_sha256(project, "route", last) == last["sha256"]:
        design = (last.get("computed_from") or {}).get("design") or {}
        rows.update({r["path"]: r for r in design.get("files", [])})
    rows.update({r["path"]: r for r in _design(project, [src])["files"]})
    return rows


def _stay_findable(project: dr.Project, out: Path, src: Path, result: dict) -> None:
    """Give a board whose name does not lead back to the project the origin record
    ``autoroute`` writes, so the next tool on it finds this index."""
    if not _same(dr.project_of(out).root, project.root):
        from silkrein.core.schematic import record_origin_schematic
        rec = record_origin_schematic(out, src)
        if rec is not None:
            result["origin_record"] = str(rec)


def routes(source: str | Callable[[dict], Path | None] = "pcb_path",
           target: str = "out_pcb") -> Callable:
    """A tool that reads the board ``source`` and writes a board: ``route`` is the last.
    ``source`` names the argument, or finds the board from the call's arguments."""
    def start(call: dict, tool: str) -> Finish | None:
        src = source(call) if callable(source) else Path(call[source])
        if src is None:
            return None
        project = _open(dr.project_of(src)) if src.is_file() else None
        if project is None:
            return None
        basis = _route_basis(project, src)
        folders = [src.parent, *([Path(call[target]).parent] if call[target] else [])]
        reports = _Reports(*folders)
        sheets = dr.snapshot(project)

        def entries(result: dict) -> list[dict]:
            index = dr.read_index(project)[0]
            made = result.get("pcb_out") or result.get("out_pcb")
            out = Path(made) if made and Path(made).is_file() else None
            rows = []
            if out is not None:
                _stay_findable(project, out, src, result)
                rows = [_route_entry(project, out, basis, result, call, tool)]
                rows += reports.entry(project, "drc", [out], tool, parity=False)
                rows += _known_rules(project, index, out, tool)
            rows += _edited_sheets(project, index, sheets, tool)
            drc = index.get("drc")
            own = src.with_suffix(".drc.json")
            if all(r["record"] != "drc" for r in rows) and drc and drc["path"] \
                    and _same(project.resolve(drc["path"]), own):
                rows += reports.entry(project, "drc", [src], tool, parity=False)
            return rows
        return _into(project, tool, entries)
    return keeps(start)


def _edited_sheets(project: dr.Project, index: dict, was: dict, tool: str) -> list[dict]:
    """The indexed sheets a routing step rewrote (a differential pair's polarity swap)."""
    return [dr.entry(project, name, path=project.resolve(e["path"]), written_by=tool)
            for name, e in index.items()
            if name.partition(".")[0] == "schematic" and e["path"]
            and dr.current_sha256(project, name, e) not in (None, was[name]["on_disk"])]


def _known_rules(project: dr.Project, index: dict, board: Path, tool: str) -> list[dict]:
    """The rule files a routing step copied beside ``board``, when the index already
    follows them. A copy nobody recorded is the input's rules again and gets no entry."""
    found = [_rules_entry(project, p, tool) for s in (".kicad_pro", ".kicad_dru")
             if (p := board.with_suffix(s)).is_file()]
    return [e for e in found if "." in e["record"] and e["record"] in index]


def _route_entry(project: dr.Project, out: Path, basis: dict[str, dict], result: dict,
                 call: dict, tool: str) -> dict:
    # A board is not computed from itself: its own hash is the entry's. Routed in place,
    # what is left is the design it was routed from before, if the index knew it.
    own = {project.stored(out.with_suffix(s)) for s in (".kicad_pcb", ".kicad_pro", ".kicad_dru")}
    files = list(basis.values())
    if project.stored(out) in basis:
        files = [r for p, r in basis.items() if p not in own]
    design = {"source": "design_files", "roots": [], "covers": list(design_inputs.COVERS),
              "files": files}
    outcome = {"ok": bool(result.get("ok", True)), "drc_clean": result.get("drc_clean"),
               "errors": _errors(result), "unconnected": _unconnected(result)}
    engine = result.get("engine_chosen") or call.get("engine") or result.get("engine")
    return dr.entry(project, "route", path=out, written_by=tool,
                    outcome=outcome | ({"engine": engine} if engine else {}),
                    computed_from={"design": design} if files else {})


# --- the fab package and the sign-off table ------------------------------------------

def _fab_package(call: dict, tool: str) -> Finish | None:
    from silkrein.fab.manufacturing import _resolve_project
    _home, sch, pcb = _resolve_project(call["project"])
    project = _open(dr.project_of(pcb))
    if project is None:
        return None
    design = _design(project, [pcb, sch])

    def entries(result: dict) -> list[dict]:
        manifest = result.get("manifest_path")
        if not manifest or not Path(manifest).is_file():
            return []
        return [dr.entry(project, "fab_package", path=manifest, written_by=tool, outcome={
            "ok": bool(result.get("ok")), "errors": len(result.get("errors") or ()),
            "warnings": len(result.get("warnings") or ()),
            "drc": (drc := result.get("drc") or {}).get("verdict"),
            **{k: drc[k] for k in (WAIVED,) if k in drc}},
            computed_from={"design": design})]
    return _into(project, tool, entries)


def _design_review(call: dict, tool: str) -> Finish | None:
    from silkrein.server.mcp_app import _resolve_sch_pcb
    from silkrein.server.review_entry import project_file
    if not Path(call["project_path"]).exists():
        return None
    path = project_file(call["project_path"])
    sch, pcb = _resolve_sch_pcb(path)
    graded = [f for f in (pcb, sch) if f]
    project = check_waiver_record.project_for(call, path, sch, pcb) or _open(dr.project_of(path))
    if project is None or not graded:
        return None
    basis: dict = {"design": _design(project, graded)}
    if call["spec"]:
        basis["records"] = {"spec": dr.spec_sha256(call["spec"])}
    places = {kind: report_path(f, kind) for kind, f in (("erc", sch), ("drc", pcb)) if f}
    reports = _Reports(*{p.parent for p in places.values()})

    def entries(result: dict) -> list[dict]:
        if "checks" not in result:
            return []
        rows = [dr.entry(project, "design_review", path=None, written_by=tool, outcome={
            "verdict": result["verdict"], "with_findings": result["with_findings"],
            "not_assessed": sorted(result["not_assessed"]),
            **{k: result[k] for k in ("partly_assessed", "waived", "waived_items") if k in result},
            **check_waiver_record.accepted_checks(call, result, {"erc": sch, "drc": pcb}),
            "failed": result.get("failed", [])}, computed_from=basis)]
        if sch:
            rows += reports.entry(project, "erc", [sch], tool, place=places["erc"],
                                  waivers=check_waivers(call["waivers"], "erc"))
        if pcb:
            drc = result["checks"].get("drc") or {}
            rows += reports.entry(project, "drc", graded, tool, place=places["drc"],
                                  waivers=check_waivers(call["waivers"], "drc"),
                                  gap=drc.get("reason") if drc.get("parity", 0) is None else None)
        return rows
    return _into(project, tool, entries)


# --- rules ----------------------------------------------------------------------------

def writes_rules(argument: str) -> Callable:
    """A tool that may write the ``.kicad_pro`` / ``.kicad_dru`` beside ``argument``."""
    def start(call: dict, tool: str) -> Finish | None:
        board = Path(call[argument])
        project = _open(dr.project_of(board))
        if project is None:
            return None
        rules = _RuleFiles(project, board, tool)
        return _into(project, tool, lambda _result: rules.changed())
    return keeps(start)


def _antenna_keepout(call: dict, tool: str) -> Finish | None:
    src = Path(call["pcb_path"])
    project = _open(dr.project_of(src))
    if project is None:
        return None

    def entries(result: dict) -> list[dict]:
        out = result.get("pcb_out")
        if not out or not Path(out).is_file():
            return []
        _stay_findable(project, Path(out), src, result)
        return [_rules_entry(project, Path(p), tool)
                for p in (result.get("pro_out"), result.get("dru_path"))
                if p and Path(p).is_file()]
    return _into(project, tool, entries)


# --- the schematic ----------------------------------------------------------------------

def _sheet_project(path: Path) -> dr.Project:
    """The project whose index has the sheet ``path``, else the one KiCad's root sheet
    names (which a routed copy's second ``.kicad_pro`` in the directory hides)."""
    from silkrein.schematic.schematic_rename_project import root_of_path
    for folder in sorted(path.parent.glob(f"*{dr.DIR_SUFFIX}")):
        project = dr.Project(path.parent, folder.name.removesuffix(dr.DIR_SUFFIX))
        if any(name.partition(".")[0] == "schematic" and e["path"]
               and _same(project.resolve(e["path"]), path)
               for name, e in dr.read_index(project)[0].items()):
            return project
    root = root_of_path(path)
    return dr.Project(root.parent, root.stem)


def _schematic(call: dict, tool: str) -> Finish | None:
    """A tool that edits sheets in place. A copy written elsewhere is no sheet of the
    project, and is not recorded."""
    path = Path(call["sch_path"])
    project = _open(_sheet_project(path)) if path.is_file() else None
    if project is None or call.get("out_dir") or (
            call.get("out_path") and not _same(call["out_path"], path)):
        return None

    def entries(result: dict) -> list[dict]:
        written = result.get("written") or []
        return [dr.entry(project, sheet_record(project, Path(p)), path=p, written_by=tool)
                for p in ([written] if isinstance(written, str) else written)]
    return _into(project, tool, entries)


# --- constraints and the placement plan -------------------------------------------------

def _constraints(call: dict, tool: str) -> Finish | None:
    path = Path(call["constraints_out"] or "")
    suffix = dr.KNOWN["constraints"].suffix
    if not path.name.endswith(suffix):
        return None                         # under another name, no build reads it either
    project = _open(dr.Project(path.parent, path.name.removesuffix(suffix)), may_start=True)
    if project is None:
        return None

    def entries(result: dict) -> list[dict]:
        written = result.get("constraints_path")
        return [dr.entry(project, "constraints", path=written, written_by=tool)
                ] if written else []
    return _into(project, tool, entries)


def _placement_plan(call: dict, tool: str) -> Finish | None:
    suffix = dr.KNOWN["placement_plan"].suffix
    if "plan_path" in call:
        path = Path(call["plan_path"])
        board = path.with_name(path.name.removesuffix(suffix) + ".kicad_pcb")
    else:
        board = Path(call["out_path"])
    project = _open(dr.project_of(board))
    if project is None:
        return None
    index = dr.read_index(project)[0]
    used = {"constraints": dr.current_sha256(project, "constraints", index.get("constraints"))}
    if "spec" in index:
        used["spec"] = dr.spec_sha256(call["spec"])

    def entries(result: dict) -> list[dict]:
        written = result.get("path")
        if not call["write"] or not written or not Path(written).is_file():
            return []
        return [dr.entry(project, "placement_plan", path=written, written_by=tool, outcome={
            k: result.get(k) for k in ("ok", "errors", "warnings", "placed")
            if isinstance(result.get(k), (bool, int))}, computed_from={"records": used})]
    return _into(project, tool, entries)


# --- the requirements trace ---------------------------------------------------------------

def _trace_project(path: Path, project_path: str | None) -> tuple[dr.Project, bool]:
    """``(the project a trace belongs to, whether it names one)``: the one in the trace,
    else the caller's, else the trace's own name (``<project>.trace.json``)."""
    named: dict = {}
    if path.is_file():
        with contextlib.suppress(OSError, ValueError):
            named = json.loads(path.read_text(encoding="utf-8")).get("project") or {}
    elif project_path:
        named = {"path": project_path, "name": Path(project_path).stem}
    if not named.get("path"):
        return dr.Project(path.parent, model.trace_stem(path)), False
    where = Path(named["path"])             # as given then: from the cwd, or the trace
    if not where.is_absolute() and not where.exists():
        where = model.resolve_path(named["path"], path.parent)
    if where.suffix.startswith(".kicad_"):
        return dr.project_of(where), True
    pros = sorted(where.glob("*.kicad_pro"))
    stem = pros[0].stem if len(pros) == 1 else named.get("name") or where.name
    return dr.Project(where, stem), True


def _trace_entry(project: dr.Project, path: Path, tool: str) -> list[dict]:
    """The trace's entry. A second trace of the project gets a record of its own."""
    record = "requirements_trace"
    old = dr.read_index(project)[0].get(record)
    if old and old["path"] and not _same(kept := project.resolve(old["path"]), path) \
            and kept.is_file():
        record += "." + re.sub(r"[^A-Za-z0-9_.-]", "_", model.trace_stem(path))
    return [dr.entry(project, record, path=path, written_by=tool)] if path.is_file() else []


def _trace(call: dict, tool: str) -> Finish | None:
    path = Path(call["trace_path"])
    project, named = _trace_project(path, call.get("project_path"))
    project = _open(project, may_start=named)
    if project is None:
        return None
    return _into(project, tool, lambda _result: _trace_entry(project, path, tool))


# --- synthesize_design: a build, its ERC and the trace ---------------------------------------

def _synthesis(call: dict, tool: str) -> Finish | None:
    if not call["out_dir"]:
        return _trace(call, tool) if call["trace_path"] else None
    home, name = Path(call["out_dir"]), call["project_name"]
    # each retry is a project of its own, <name>_r2, <name>_r3 …; the last one is returned
    stems = [name, *(f"{name}_r{n}" for n in range(2, int(call["max_attempts"]) + 1))]
    before = {s: dr.snapshot(cleared(dr.Project(home, s))) for s in stems}
    reports = _Reports(home)

    def finish(result: dict) -> dict | None:
        files = result.get("files") or {}
        if not files.get("pro") or not Path(files["pro"]).is_file():
            return None
        project = dr.Project(home, Path(files["pro"]).stem)
        was = before[project.stem]
        rows = _build_entries(project, result["circuit_spec"],
                              dr.spec_sha256(result["circuit_spec"]), {"files": files}, was)
        rows = [{**r, "written_by": tool} for r in rows]
        rows[-1]["outcome"] = {"ok": bool(result.get("ok")), "status": result.get("status")}
        rows += reports.entry(project, "erc", [Path(files["sch"])], tool)
        if call["trace_path"]:
            path = Path(call["trace_path"])
            if _same(_trace_project(path, None)[0].root, project.root):
                rows += _trace_entry(project, path, tool)
        return dr.record_run(project, rows, was, tool)
    return finish


# --- the antenna gate --------------------------------------------------------------------------

def _antenna_verdict(call: dict, tool: str) -> Finish | None:
    pcb = Path(call["pcb_path"])
    project = _open(dr.project_of(pcb)) if pcb.is_file() else None
    if project is None:
        return None
    design = _design(project, [pcb])

    def entries(result: dict) -> list[dict]:
        written = result.get("verdict_path")
        if not written or not Path(written).is_file():
            return []
        return [dr.entry(project, "antenna_verdict", path=written, written_by=tool, outcome={
            "antenna_ref": call["antenna_ref"], "passed": result.get("passed"),
            # false: one failed, which `passed` does not say; null: not all have a verdict
            **({"corners_passed": at["passed"]} if (at := result.get("corners")) else {}),
            **({"corners_required": True} if result.get("corners_required") else {}),
            **({"bands": [{k: b[k] for k in ("band_hz", "passed")} for b in rows]}
               if (rows := result.get("bands")) else {})},
            computed_from={"design": design})]
    return _into(project, tool, entries)


# --- the firmware exports ------------------------------------------------------------------------

#: Formats firmware goes on to edit: what matters is what they were made from, not
#: whether they are still as written.
_TO_FILL_IN = frozenset({"zephyr", "linux_dts"})


def _pin_map(call: dict, tool: str) -> Finish | None:
    """An export written to ``out_dir``. One only returned is a look, and is not recorded."""
    from silkrein.firmware.firmware.pin_map import root_schematic
    if not call["out_dir"]:
        return None
    sch = root_schematic(call["project_path"])
    project = _open(dr.project_of(sch))
    if project is None:
        return None
    # the pins come from the sheets and pin_data alone: a changed ERC severity or net
    # class in the .kicad_pro does not make the export old
    collected = _design(project, [sch])
    given = [design_inputs.file_row(Path(p).resolve(), project.home)
             for p in (call["pin_data"] or {}).values() if Path(p).is_file()]
    design = {**collected, "covers": [], "files": [
        *(r for r in collected["files"] if r["category"] == "design"), *given]}

    def entries(result: dict) -> list[dict]:
        written = result.get("written") or []
        if not written:
            return []
        kind = call["format"]
        one = written[0] if len(written) == 1 and kind not in _TO_FILL_IN else None
        rows = result.get("mcus") or []
        outcome: dict = {"files": [project.stored(p) for p in written],
                         "mcus": [m["ref"] for m in rows]}
        if kind == "zephyr":
            outcome |= {k: sum(len(m[k]) for m in rows) for k in ("derived", "gpio", "todo")}
        return [dr.entry(project, f"pin_map.{kind}", path=one, written_by=tool, outcome=outcome,
                         computed_from={"design": design})]
    return _into(project, tool, entries)


keeps_fab_package = keeps(_fab_package)
keeps_design_review = check_waiver_record.kept_or_refused(keeps(_design_review))
keeps_antenna_rules = keeps(_antenna_keepout)
keeps_constraints = keeps(_constraints)
keeps_placement_plan = keeps(_placement_plan)
keeps_trace = keeps(_trace)
keeps_synthesis = keeps(_synthesis)
keeps_schematic = keeps(_schematic)
keeps_pin_map = keeps(_pin_map)


def keeps_openems_records(tool: Callable) -> Callable:
    """The openEMS tools are registered by their own package, which cannot import this
    one: it hands each body here first."""
    return (keeps(_antenna_verdict)(tool) if tool.__name__ == "openems_antenna_gate"
            else tool)

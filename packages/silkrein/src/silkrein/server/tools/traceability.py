"""MCP tools — requirements traceability (SR-2591, SR-2644).

Importing this module REGISTERS its tools on the shared ``mcp`` instance.
Three tools over one JSON trace file (``kicad_mcp/traceability``): write the
requirements, record a check somebody ran, report coverage and export.
"""
from __future__ import annotations

from pathlib import Path

from silkrein.server import design_record_writers as records
from silkrein.server import path_names
from silkrein.server.mcp_app import _cli, _confine, _workspace_root, mcp


def _registered() -> set[str]:
    return {t.name for t in mcp._tool_manager.list_tools()}


def _tool_version() -> dict:
    from silkrein.server import release_manifest, server_provenance
    version = release_manifest.manifest()["release"] or "unknown"
    prov = server_provenance.provenance()
    try:
        kicad = _cli.version()
    except Exception:      # a missing kicad-cli must not block a record
        kicad = None
    return {"package": "kicad_mcp", "version": version, "git_sha": prov.get("git_sha"),
            "dirty": prov.get("dirty"), "kicad_cli": kicad}


def _settle_reimported_retirements(delta: dict, still_retired: set[str]) -> None:
    """An import row for a requirement the source still marks retired is
    given (so its content updates) and then retired again; it was never
    reactivated, so do not report it as reactivated-and-retired."""
    for rid in still_retired:
        for key in ("reactivated", "retired"):
            if rid in delta[key]:
                delta[key].remove(rid)
        if not any(rid in delta[k] for k in ("changed", "revised")):
            delta["unchanged"].append(rid)


# Decisions behind it: SR-2591, SR-2674
@mcp.tool()
@records.keeps_trace
def trace_requirements(
    trace_path: str,
    requirements: list[dict] | None = None,
    design_requirements: dict | None = None,
    title: str | None = None,
    project_path: str | None = None,
    retire: list[str] | None = None,
    id_prefix: str = "REQ",
    reqif_path: str | None = None,
    reqif_default_method: str | None = None,
    doorstop_dir: str | None = None,
    default_method: str | None = None,
) -> dict:
    """Start or update a requirements trace: the ONE JSON file that links requirement -> check ->
    evidence. Creates ``trace_path`` (name it ``<name>.trace.json``) if absent, else updates it.
    Validated on read and write against the schema returned as ``schema_path``.

    ``requirements``: ``[{id, text, verification_method, rationale?, source?,
    parent?, kind?, parameters?}]``. ``id`` is stable — never renumber or
    reuse one. ``verification_method`` is ``test`` | ``analysis`` |
    ``inspection`` | ``demonstration``. ``kind`` (``impedance``, ``isolation``,
    ``esd``, ``tolerance``, ``drc`` …) only drives the report's SUGGESTED check.
    Each entry is the whole requirement and is matched by id; one the call
    omits is left alone. ``retire=[ids]`` marks a requirement retired; nothing
    is ever deleted.

    ``design_requirements``: the dict ``synthesize_design`` /
    ``decide_architecture`` take (Bode mask, gain, SNR, constraints); each
    checkable key becomes one requirement with a derived id
    (``<id_prefix>-FILTER-MASK``, ``-GAIN`` …) and the value under
    ``parameters``; ``cost_sensitivity`` comes back in ``skipped``.

    ``reqif_path``: import ReqIF (DOORS, StrictDoc, our export): ``ReqIF.ForeignID`` → id,
    ``ReqIF.Text`` → text, hierarchy → parent. ``doorstop_dir``: a Doorstop tree (``.doorstop.yml``
    documents, YAML items): uid → id, ``links[0]`` → parent, ``active: false`` → retired,
    ``normative: false`` skipped; extended attribute ``verification_method``. A requirement with no
    method needs ``default_method`` (for ReqIF, also ``reqif_default_method``).

    Changing a requirement's text, parameters or method bumps its
    ``revision``; evidence recorded before that is reported stale until the
    check is run again.

    Returns ``{ok, trace_path, schema_path, schema_version, created, delta:
    {added, changed, revised, unchanged, retired, reactivated}, requirements:
    [{id, status, revision}], skipped}``. Record evidence with
    ``record_trace_check``; read coverage with ``report_requirements_trace``.
    """
    from silkrein.analysis import traceability as tr
    path = Path(trace_path)
    created = not path.exists()
    if created:
        project = None
        if project_path:
            project = {"name": Path(project_path).stem, "path": str(Path(project_path))}
        trace = tr.new_trace(title or tr.model.trace_stem(path), project=project,
                             generator=_tool_version())
    else:
        trace = tr.load(path)
        if title:
            trace["title"] = title
    rows = list(requirements or [])
    skipped: list[dict] = []
    if design_requirements is not None:
        from silkrein.authoring.authoring.design_architect import validate_requirements
        mapped = tr.requirements_from_design_intake(design_requirements, prefix=id_prefix,
                                                    validate=validate_requirements)
        rows = mapped["requirements"] + rows
        skipped = mapped["skipped"]
    retire_after: list[str] = []
    imports: dict = {}
    if reqif_path is not None:
        from silkrein.analysis.traceability.reqif_import import read_reqif_file
        imports["reqif"] = tr.import_reqif(
            read_reqif_file(reqif_path), id_prefix=id_prefix,
            default_method=default_method or reqif_default_method)
    if doorstop_dir is not None:
        imports["doorstop"] = tr.import_doorstop(doorstop_dir, id_prefix=id_prefix,
                                                 default_method=default_method)
    for imported in reversed(imports.values()):
        rows = imported["requirements"] + rows
        retire_after += [r for r in imported["retired"] if r not in (retire or ())]
    if "doorstop" in imports:
        skipped += [{"doorstop": s["uid"], "reason": s["reason"]}
                    for s in imports["doorstop"]["skipped"]]
    was_retired = {r["id"] for r in trace["requirements"] if r["status"] == "retired"}
    delta = tr.upsert_requirements(trace, rows, retire or ())
    if retire_after:
        delta["retired"] += tr.upsert_requirements(trace, (), retire_after)["retired"]
        _settle_reimported_retirements(delta, set(retire_after) & was_retired)
    tr.save(trace, path)
    return {"ok": True, "trace_path": str(path), "schema_path": str(tr.SCHEMA_PATH),
            "schema_version": tr.SCHEMA_VERSION, "created": created, "delta": delta,
            "requirements": [{"id": r["id"], "status": r["status"],
                              "revision": r["revision"]} for r in trace["requirements"]],
            "skipped": skipped,
            **({"doorstop_extra_links": imports["doorstop"]["extra_links"]}
               if imports.get("doorstop", {}).get("extra_links") else {})}


# Decisions behind it: SR-2591, #208, #589, SR-2644
@mcp.tool()
@records.keeps_trace
def record_trace_check(
    trace_path: str,
    tool: str,
    result: dict,
    verdict_field: str,
    requirement_ids: list[str] | None = None,
    parameters: dict | None = None,
    pass_when: dict | None = None,
    key_fields: list[str] | None = None,
    artifacts: list[str] | None = None,
    note: str | None = None,
    save_result: bool = True,
    design_files: list[str] | None = None,
) -> dict:
    """Record a check you ALREADY RAN as evidence against requirements in a trace. ``tool`` is the
    MCP tool's name, ``parameters`` its arguments, ``result`` the dict it returned, whole.

    **You cannot assert a verdict.** The verdict is ``result`` at ``verdict_field`` — a dotted path
    (``drc.unconnected_count``; a number indexes a list; a final ``len()`` counts:
    ``unprotected.len()``). A path not in the result is an error naming the keys. A boolean decides
    by itself. Anything else needs ``pass_when`` — ``{"op": "eq" | "ne" | "lt" | "le" | "gt" | "ge"
    | "in" | "truthy" | "falsy", "value": …}`` — stored beside the value; without it the outcome is
    ``inconclusive``, not pass. ``key_fields`` are more paths into the same result. ``len()`` of a
    list the result's ``truncated`` names is the count before the cut, or is refused.

    ``ok`` often means only "it ran": for ``triage_parts`` read ``selection_ok``, for ``autoroute``
    ``drc_clean``. A pass read off such an ``ok``, an ``ok`` beside a false ``within_target`` /
    ``passed`` / …, or a result with an ``error`` is refused.

    **Evidence is files with SHA-256.** With ``save_result`` (default) the
    result is written to ``<trace>.evidence/<check id>_<tool>.json``.
    ``artifacts`` adds files the tool produced; every file an
    ``export_fab_package`` ``manifest.json`` lists is re-verified too.

    **The design is hashed**: ``design_files`` (sch / pcb / pro / dir), else paths in
    ``parameters``, else the trace's project; a later edit (sub-sheets and rules too) stales the
    check (``design_changed``).

    ``requirement_ids`` may be empty. The same tool with the same parameters
    supersedes its earlier record; both stay.

    Returns ``{ok, check_id, outcome, verdict, key_numbers, artifacts,
    design_files, requirement_ids, tool_registered, warnings}``. ``ok`` = the
    record was written; ``outcome`` is the verdict.
    """
    from silkrein.analysis import traceability as tr
    path = Path(trace_path)
    trace = tr.load(path)
    if isinstance(parameters, dict):
        # #874: one record whichever name of a path argument the call used, so a check that
        # is run again supersedes the one recorded under the older name.
        parameters = path_names.to_parameters(parameters, path_names.of(tool))
    files = list(artifacts or [])
    if _workspace_root() is not None:
        files = [str(_confine(f)) for f in files]
    design = tr.design_inputs.collect(trace, path, parameters, design_files)
    if design and _workspace_root() is not None:
        for row in design["files"]:
            _confine(str(tr.model.resolve_path(row["path"], path.parent)))
    registered = tool in _registered()
    check = tr.record_check(
        trace, path, tool=tool, result=result, verdict_field=verdict_field,
        requirement_ids=requirement_ids or (), parameters=parameters,
        pass_when=pass_when, key_fields=key_fields or (), artifacts=files, note=note,
        save_result=save_result, tool_version=_tool_version(), tool_registered=registered,
        design_inputs=design)
    tr.save(trace, path)
    ev = check["evidence"]
    warnings = []
    if not registered:
        warnings.append(f"{tool!r} is not a tool this server registers; recorded as given")
    if ev["verdict"]["outcome"] == "inconclusive":
        warnings.append(
            f"{verdict_field} = {ev['verdict']['value']!r} decides nothing by itself: "
            "pass pass_when to state the criterion (the requirement stays unverified)")
    warnings += tr.model.cut_count_warnings(result, [verdict_field, *(key_fields or ())])
    if result.get("ok") is False and ev["verdict"]["outcome"] == "pass":
        warnings.append(f"{tool}'s own ok is false; the pass rests on {verdict_field} alone")
    if not check["requirement_ids"]:
        warnings.append("tied to no requirement; the report will list it")
    if design is None:
        warnings.append("no design file named (parameters, design_files, trace project): "
                        "a later design edit cannot stale this check")
    if not ev["artifacts"]:
        why = ("Mouser's API terms forbid storing the result"
               if save_result and tr.display_only.holds(result) else "save_result=False")
        warnings.append(f"no file retained ({why}, no artifacts): only the "
                        "result hash is kept and it cannot be re-checked later")
    return {"ok": True, "trace_path": str(path), "check_id": check["id"],
            "outcome": ev["verdict"]["outcome"], "verdict": ev["verdict"],
            "key_numbers": ev["key_numbers"], "artifacts": ev["artifacts"],
            "requirement_ids": check["requirement_ids"], "tool_registered": registered,
            "design_files": [r["path"] for r in (design or {}).get("files", [])],
            "warnings": warnings}


# Decisions behind it: SR-2591, SR-2674
@mcp.tool()
def report_requirements_trace(
    trace_path: str,
    out_dir: str | None = None,
    formats: list[str] | None = None,
) -> dict:
    """Report a requirements trace's coverage both ways, with every evidence file re-hashed.

    Optionally exported. Read-only on the trace; runs no check.

    * ``uncovered`` — active requirements with no check. Each may carry
      ``suggested_checks`` from a table of requirement kinds (``basis:
      "keyword"`` = guessed from its text). A SUGGESTION: nothing ran.
    * ``orphan_checks`` — checks with no requirement.
    * ``failed`` — the verdict field did not meet ``pass_when``.
    * ``stale`` — evidence that no longer holds, with ``problems``:
      ``modified`` (a file's SHA-256 on disk differs from the recorded one),
      ``missing``, the same for any file a recorded fab ``manifest.json``
      lists (``listed_in``), ``requirement_changed`` (revised after the
      check), ``design_changed`` (design edited since; see ``design_changed``).
    * ``inconclusive`` — non-boolean verdict, no criterion; or an ``ok`` that
      says only that the tool ran.
    * ``requirements`` — each with ``status`` (``verified`` | ``failed`` |
      ``stale`` | ``inconclusive`` | ``unverified`` | ``retired``), ``basis``
      and current ``checks``. It takes the WORST of its checks, or with none
      the worst of its children (``basis: "children"``).
    * ``design_rules_not_recorded`` — older records a rule edit does not
      stale; record them again.
    * ``evidence_not_retained``, ``unknown_tools``, ``check_states``.

    ``ok`` only when every active requirement is ``verified``.

    ``out_dir`` writes exports named after the trace: ``csv`` (requirement × check matrix), ``html``
    (the same as one page), ``reqif`` (ReqIF 1.2 for DOORS / Polarion / Jama: requirements and
    checks as spec objects, ``verifies`` relations, ``parent`` as hierarchy) and ``reqifz`` (zip).
    Only if named in ``formats``: ``junit`` (failed / stale = failure, inconclusive / uncovered =
    skipped) and ``xlsx`` (the CSV matrix). The JSON is the source of truth.
    """
    from silkrein.analysis import traceability as tr
    path = Path(trace_path)
    trace = tr.load(path)
    if _workspace_root() is not None:
        # A trace is a file anyone can edit: do not hash what it points at
        # outside the workspace.
        for check in trace["checks"]:
            design = check["evidence"].get("design_inputs") or {}
            for art in [*check["evidence"]["artifacts"], *design.get("files", [])]:
                _confine(str(tr.model.resolve_path(art["path"], path.parent)))
            for root in design.get("roots", []):
                _confine(str(tr.model.resolve_path(root, path.parent)))
            if design:
                for found in tr.design_inputs.watched_files(design, path.parent):
                    _confine(str(found))
    evaluation = tr.evaluate(trace, path, registered_tools=_registered())
    out = {"trace_path": str(path), "title": trace["title"],
           "schema_version": trace["schema_version"], **evaluation}
    if out_dir is not None:
        out["exports"] = tr.write_exports(
            trace, evaluation, out_dir, tr.model.trace_stem(path),
            tuple(formats) if formats else tr.DEFAULT_FORMATS)
    return out

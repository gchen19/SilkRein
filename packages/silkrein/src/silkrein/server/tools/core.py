"""MCP tools — core.

Split out of ``server.py`` in SR-604; the bodies moved verbatim. Importing this
module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from silkrein.core.ignored_checks import unclean_fields
from silkrein.core.legacy_schematic import legacy_erc, legacy_sibling
from silkrein.core.netclass_patterns import unmatched_patterns
from silkrein.core.report_folder import no_local_settings, report_path
from silkrein.fab import fab_drawings, fab_interchange
from silkrein.server import design_record_hooks, verify_summary
from silkrein.server import design_record_writers as records
from silkrein.server.mcp_app import (
    _cli,
    _erc_completeness,
    _resolve_sch_pcb,
    describe_project,
    mcp,
)
from silkrein.server.result_detail import VERIFY_DEFAULT_ROWS, summarize_verify


@mcp.tool()
def kicad_version() -> str:
    """Return the kicad-cli version string. For the MCP server's OWN code version
    (git SHA, branch, commits behind ``origin/main``) call ``server_info``."""
    return _cli.version()


# Decisions behind it: SR-1795, SR-2584, SR-3086
@mcp.tool()
def server_info() -> dict:
    """Report where this MCP server's code came from: ``package_dir``, ``git_sha``, ``branch``
    (``None`` when detached), ``dirty``, ``behind_main`` / ``ahead_main`` (commits vs
    ``origin/main`` at the last fetch), whether the checkout's HEAD has moved since the server
    started (``head_moved`` — restart to load it), the kicad-cli version, and ``staleness`` — the
    warning every tool result carries as ``server_staleness`` when the server is more than
    ``stale_commits_threshold`` commits behind main or its checkout moved. ``None`` means current
    enough. ``tool_profile``: which tool surface this server registered — ``name`` (``all`` unless
    started with ``KICAD_MCP_TOOL_PROFILE``), ``tool_count``, how many tools the profile
    ``withheld``, its ``groups`` and the ``available`` profile names. A tool you expected but cannot
    see is in another profile. ``release``: the release manifest — ``release`` (the bundle version
    an MCP client pins), every ``silkrein-*`` package's own ``packages`` version, the ``legacy``
    kicad-mcp version, and ``source`` (``checkout`` or ``installed``)."""
    from silkrein.core.cli import KiCadCliNotFoundError
    from silkrein.server import release_manifest, server_provenance, tool_profiles
    try:
        kicad: dict = {"kicad_cli": _cli.version()}
    except KiCadCliNotFoundError as exc:
        # SR-3332 — this is the tool that says what the server is running on, so
        # a box with no KiCad gets an answer, not a refusal.
        kicad = {"kicad_cli": None, "kicad_cli_error": str(exc)}
    return {**server_provenance.provenance(), **kicad,
            "staleness": server_provenance.staleness_warning(),
            "tool_profile": tool_profiles.report(mcp),
            "release": release_manifest.manifest()}


# Decisions behind it: SR-2410
@mcp.tool()
@records.writes_rules("pcb_path")
def ensure_project_file(pcb_path: str, rules_from: str | None = None,
                        fab_profile: str | None = None) -> dict:
    """Write the ``<stem>.kicad_pro`` (+ ``.kicad_dru``) that a board with no project needs for DRC.
    Every DRC surface refuses such a board (``error: "detached_board"``) rather than grade it under
    KiCad's built-in rules. ``rules_from``: the board / ``.kicad_pro`` / project dir the board came
    from (its sidecars are copied). ``fab_profile``: a ``list_fab_profiles`` key; the project gets
    that fab's floors and default net class, as ``build_project`` writes them. Neither: the generic
    default profile. Never overwrites; a damaged ``.kicad_pro`` there is ``error:
    "unreadable_project"``: restore it or move it away. Returns ``{ok, project, source, written}``.
    """
    from silkrein.authoring.project_file import ensure_project_file as _ensure
    return _ensure(pcb_path, rules_from=rules_from, fab_profile=fab_profile)


@mcp.tool()
def verify(project_path: str, allow_builtin_rules: bool = False,
           max_rows: int = VERIFY_DEFAULT_ROWS) -> dict:
    """Run ERC on the schematic and DRC on the PCB, and summarise the bring-up
    checks and legibility.

    ``project_path``: the folder, .kicad_pro, .kicad_sch or .kicad_pcb.

    ``bring_up``: straps, boot order, power cycles, floating control pins,
    voltages, open supply pins, USB-C CC, crystal load, I2C addresses, bus lines, LEDs; each with
    ``status``, counts, ``worst`` rows and the ``tool`` with all. ``not_assessed``: nothing
    recognised (pins go by NAME), not a pass. ``legibility``: LETHAL / HARD
    counts and kinds over all sheets, as ``score_schematic``, ``lens="eyeball"``.
    Neither changes ERC / DRC.

    ``max_rows`` (default 5): rows kept of each violation / unconnected list
    (``max_rows=0``: all). Count with ``report.counts``,
    never ``len()``. ``truncated`` / ``omitted`` name what was cut,
    ``full_report`` the kicad-cli JSON files with every row.

    ``erc_completeness``: KiCad calls ``multiple_net_names`` a *warning*, but a
    declared net was lost, a short. ``errors`` = KiCad's own PLUS every
    net-merging violation; ``clean``: none exist. Gate on that.
    ``project_*``, there and in ``drc``: checks the project turned down: no
    pass (``clean`` false). ``waived_checks``: accepted in ``design_review``;
    ``verdict``: ``pass_with_waivers``.

    A KiCad 5 project (``.pro`` / ``.sch``): ERC sees only wires.
    ``erc_completeness.legacy_schematic``: which violations are artifacts;
    ``trustworthy: false``: ERC proves nothing. DRC skips
    schematic parity there (``drc.parity_skipped``).

    A board with no ``.kicad_pro`` is not graded: ``drc`` is ``{ok: false,
    error: "detached_board", reason}``. Make one with ``ensure_project_file``, or
    ``allow_builtin_rules=True``.
    Nor is one whose ``.kicad_pro`` (``"unreadable_project"``) or ``.kicad_dru``
    (``"rules_file_not_loaded"``; ``reason`` has the line) KiCad would drop.
    ``drc.design_rules.dru_warnings``: rules naming a net or class the board lacks;
    ``netclass_note``: net class patterns or assignments that match no net.
    ``design_records``: its index, if any.
    """
    # Distinguish "the path doesn't exist" from "the project has no schematic":
    # a nonexistent .kicad_pro otherwise resolves to (None, None) and reports a
    # misleading "no schematic found".
    if not Path(project_path).exists():
        return {"ok": False, "reason": f"path does not exist: {project_path}"}
    # A KiCad 5 project (SR-2296): its schematic is a legacy .sch, which kicad-cli 10
    # opens without linking a single symbol — ERC then grades the wires alone.
    legacy = legacy_sibling(project_path)
    if Path(project_path).suffix in (".sch", ".pro"):
        board = Path(project_path).with_suffix(".kicad_pcb")
        sch, pcb = None, (board if board.exists() else None)
    else:
        sch, pcb = _resolve_sch_pcb(project_path)
    from silkrein.core.drc import (
        DesignRulesError,
        UnreadableProjectError,
        detached_board_result,
    )
    from silkrein.core.erc_project import refused_erc
    from silkrein.core.run_report import read_report
    index = design_record_hooks.VerifyRun(project_path, sch, pcb)    # before the checks read
    with no_local_settings(sch, pcb, legacy):
        legacy_diag = erc = unread = None
        try:
            if sch:
                erc = _cli.erc(sch, report_path=report_path(sch, "erc"))
            elif legacy:
                erc, legacy_diag = legacy_erc(_cli, legacy, report_path(legacy, "erc"))
        except UnreadableProjectError as exc:       # #1061
            unread = refused_erc(sch or legacy, exc)
        # rules_from=pcb (SR-1202): grade the board where it lives — under whatever
        # .kicad_pro/.kicad_dru sit beside it; with none, refuse (SR-2410).
        try:
            drc = (_cli.drc(pcb, report_path=report_path(pcb, "drc"), rules_from=pcb,
                            allow_builtin_rules=allow_builtin_rules)
                   if pcb else None)
        except DesignRulesError as exc:
            drc = None
            drc_out = detached_board_result(pcb, exc)
        else:
            drc_out = ({**drc.to_dict(), **unclean_fields(read_report(drc), pcb)} if drc
                       else {"skipped": "no PCB found"})
            if drc:                                     # #1244: a note beside the rules
                drc_out["design_rules"] = {**(drc.design_rules or {}), **unmatched_patterns(pcb)}
        completeness = (_erc_completeness(read_report(erc), sch) if erc
                        else {"skipped": "no schematic found"})
        if unread:
            completeness = {**_erc_completeness(None), "reason": unread["reason"]}
        if legacy_diag is not None:
            completeness["legacy_schematic"] = legacy_diag
            if not legacy_diag["erc_trustworthy"]:
                # Neither clean nor dirty: the report does not grade the design.
                completeness["clean"] = False
                completeness["trustworthy"] = False
        summary = summarize_verify({
            "erc": unread or (erc.to_dict() if erc else {"skipped": "no schematic found"}),
            "erc_completeness": completeness,
            "bring_up": verify_summary.bring_up(
                sch, lambda path: describe_project(path, cli=_cli), legacy=bool(legacy)),
            "legibility": verify_summary.legibility(sch, legacy=bool(legacy)),
            "drc": drc_out,
        }, max_rows)
        return summary | index.record(erc if sch else None, drc, completeness)


@mcp.tool()
@records.keeps_design_review
def design_review(project_path: str, fab_profile: str | None = None,
                  fab_dir: str | None = None, spec: dict | None = None,
                  impedance_targets: dict | None = None,
                  inputs: dict | None = None, waivers: dict | None = None,
                  rail_voltages: dict | None = None) -> dict:
    """Review a KiCad board before fabrication: CALL THIS FIRST. One call runs
    every check the project's files allow, writes only design records, and
    says for each it could not run which call and input unlock it.

    ``project_path``: the project folder, or its .kicad_pro / .kicad_sch /
    .kicad_pcb. Nothing else is needed.

    ``checks``: a row per check, ``pass`` / ``findings`` (count, up to 3
    ``worst``) / ``partly_assessed`` / ``not_assessed`` / ``failed`` /
    ``waived``; ``tool`` has the full result. A finding is that tool's
    heuristic: confirm it on the design.

    ``not_assessed`` and ``partly_assessed`` are never a pass. Their ``unlock``
    is the next step: ``call`` with the project path and ``args``, filled
    with this board's nets and parts, each ``<...>`` a figure from ``source``
    or the user (do not guess one), or the missing ``file``.
    ``other_checks``: same, for checks with no row.

    Optional: ``fab_profile``, ``fab_dir`` (an ``export_fab_package`` out_dir;
    ``from_records`` names those read from its records), ``spec``
    (spec with part ratings and isolation domains),
    ``impedance_targets`` (net -> ohm), ``rail_voltages`` ({"VBAT": 8.4} or
    [min, max], for every row: a name like VBAT is read as 3.7 V without it;
    ``unmatched`` lists names of no net), and ``inputs`` = {row: {arguments of
    the row's tool}} for thermal, pdn_drop, spice {benches: [{source,
    analysis, probes, limits: [{probe, figure | measured, at_least,
    at_most}]}]}, length_match, pin_voltage, connector_protection, derating, ampacity.
    ``waivers`` = {row: {by, reason}}: a named person accepts what a row did
    not check. Only on the user's word, never a finding. ``erc``, ``drc``:
    [{check, by, reason}], one check the project turned down (recorded).

    ``verdict``: ``findings`` if a row has one; ``incomplete`` if one neither
    passed nor is waived; ``pass_with_waivers`` if anything is waived (say
    what); else ``pass``.
    """
    from silkrein.server import design_review as dr
    from silkrein.server import review_entry
    if not Path(project_path).exists():
        return {"ok": False, "reason": f"path does not exist: {project_path}"}
    project_path = review_entry.project_file(project_path)
    given = {"fab_profile": fab_profile, "fab_dir": fab_dir}
    recorded = {k: v for k, v in review_entry.recorded_inputs(project_path).items()
                if not given[k]}
    fab_profile = fab_profile or recorded.get("fab_profile")
    fab_dir = fab_dir or recorded.get("fab_dir")
    sch, pcb = _resolve_sch_pcb(project_path)
    review = dr.Review(
        sch=sch, pcb=pcb, fab_profile=fab_profile,
        fab_dir=Path(fab_dir) if fab_dir else None, spec=spec,
        impedance_targets=impedance_targets, cli=_cli,
        inputs=inputs or {}, waivers=waivers or {}, rail_voltages=rail_voltages or {},
        describe=lambda path: describe_project(path, cli=_cli))
    with no_local_settings(sch, pcb):
        return review_entry.with_unlocks(dr.run(review), review, recorded)


# Decisions behind it: SR-2588, SR-2589
@mcp.tool()
def export(
    project_path: str,
    out_dir: str,
    kinds: Optional[list[str]] = None,
    fab_profile: str | None = None,
    on_escaping_models: str = "refuse",
) -> dict:
    """Generate manufacturing + review artifacts.

    ``kinds`` (default all): gerbers, drill, step, pcb_pdf, bom, netlist,
    sch_pdf. ``gerbers`` is the fab layers only and ``drill`` separate PTH and
    NPTH files; ``export_fab_package`` can add layers.
    ``step`` takes ``on_escaping_models`` as ``export_pcb_3d`` does.

    Opt-in kinds, never part of the default: ``ipcd356`` (IPC-D-356 bare-board electrical-test
    netlist, ``<stem>.d356``), ``ipc2581`` (``<stem>.ipc2581.xml``) and ``odb`` (ODB++ job,
    ``<stem>.odb.zip``). Each result carries a ``check`` of the written file — for ``ipcd356`` the
    file's ``net_count`` against the board's ``board_net_count`` — and ``ok`` is False when the file
    is malformed. An unknown kind is reported as ``skipped``.

    Also opt-in: ``assembly_drawing`` — ``<stem>-assembly_top.pdf`` / ``_bottom.pdf``, one per
    populated side (bottom mirrored): Fab outlines, every reference, pad numbers, DNP parts crossed
    out; the result lists ``missing`` references per side and where board and schematic disagree on
    DNP. ``fab_drawing`` — ``<stem>-fab_drawing.pdf``: dimensioned outline, holes, drill table,
    stackup, finish, as-designed minimums, and with ``fab_profile`` (a ``list_fab_profiles`` key)
    that fab's floors.
    """
    kinds = kinds or ["gerbers", "drill", "step", "pcb_pdf", "bom", "netlist", "sch_pdf"]
    if not Path(project_path).exists():
        return {"ok": False, "reason": f"path does not exist: {project_path}"}
    sch, pcb = _resolve_sch_pcb(project_path)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    # #194: the board's own stem — a routed board's schematic is its origin's.
    stem = (pcb or sch).stem if (pcb or sch) else "project"

    results: dict[str, dict] = {}
    for kind in kinds:
        if kind == "gerbers" and pcb:
            results[kind] = _cli.export_gerbers(pcb, out / "gerbers").to_dict()
        elif kind == "drill" and pcb:
            results[kind] = _cli.export_drill(pcb, out / "drill").to_dict()
        elif kind == "step" and pcb:
            results[kind] = _cli.export_pcb_3d(
                pcb, out / f"{stem}.step", on_escaping_models=on_escaping_models,
            ).to_dict()
        elif kind == "pcb_pdf" and pcb:
            results[kind] = _cli.export_pcb_pdf(pcb, out / f"{stem}-pcb.pdf").to_dict()
        elif kind == "bom" and sch:
            results[kind] = _cli.export_bom(sch, out / f"{stem}-bom.csv").to_dict()
        elif kind == "netlist" and sch:
            results[kind] = _cli.export_netlist(sch, out / f"{stem}.net").to_dict()
        elif kind in fab_interchange.KINDS and pcb:
            results[kind] = fab_interchange.export_kind(
                _cli, kind, pcb, out / fab_interchange.default_filename(kind, stem))
        elif kind == "assembly_drawing" and pcb:
            results[kind] = fab_drawings.assembly_drawing(
                _cli, pcb, sch, out, stem=f"{stem}-assembly")
        elif kind == "fab_drawing" and pcb:
            results[kind] = fab_drawings.fab_drawing(
                _cli, pcb, out, filename=f"{stem}-fab_drawing.pdf",
                fab_profile=fab_profile)
        elif kind == "sch_pdf" and sch:
            results[kind] = _cli.export_sch_pdf(sch, out / f"{stem}-sch.pdf").to_dict()
        else:
            results[kind] = {"skipped": f"no source for {kind}"}
    return results


@mcp.tool()
def describe_schematic(project_path: str) -> dict:
    """Return hierarchical schematic contents as JSON: sheets, components, nets."""
    return describe_project(project_path)



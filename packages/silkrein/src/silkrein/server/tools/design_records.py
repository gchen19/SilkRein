"""MCP tools — the design-record index (#471).

Importing this module REGISTERS its tools on the shared ``mcp`` instance: one that
reads the index and says where it disagrees with the disk, one that appends the change
somebody asked for. The tools that write a record keep its entry themselves
(``design_record_hooks``, ``design_record_writers``).
"""
from __future__ import annotations

from pathlib import Path

from silkrein.analysis import design_records as dr
from silkrein.server.design_record_hooks import cleared, with_part_selections
from silkrein.server.mcp_app import mcp


def _project(project_path: str) -> dr.Project:
    path = Path(project_path)
    if path.suffix not in (".kicad_pro", ".kicad_sch", ".kicad_pcb"):
        msg = f"project_path must be a .kicad_pro, .kicad_sch or .kicad_pcb, got {path.name!r}"
        raise ValueError(msg)
    if not path.parent.is_dir():
        msg = f"no such directory: {path.parent}"
        raise FileNotFoundError(msg)
    return cleared(dr.project_of(path))


@mcp.tool()
def check_design_records(project_path: str) -> dict:
    """Check that a project's records agree, and that its last results still hold. Read-only; runs
    no ERC or DRC.

    ``<project>.kicad_mcp.records/index/`` holds one entry per record: the spec,
    constraints, requirements trace, schematic, project and custom rules, fab profile,
    lock, part selections, and the last build, ERC, DRC, placement plan, route, design
    review, antenna verdict, fab package and pin map exports. Each says where the record
    is, its hash, and which tool wrote it when. This compares them with the disk.

    * ``drift``: ``modified`` (the record changed without its entry), ``missing`` (an
      entry with no file), ``not_indexed`` (a file with no entry). If the edit was
      meant, ``record_design_change`` records why; a tool that is not wired to the index
      also shows here.
    * ``stale``: a result whose inputs changed since. ``problems`` names each:
      ``record_changed`` (the spec or constraints a build used) or ``design_changed`` (a
      sheet, board or rule file the tool read). Run its ``written_by`` tool again.
    * ``no_result``: of ``build``, ``erc``, ``drc``, those never recorded here.
    * ``records``: every row with its ``state``. ``not_on_disk`` = kept in no file, only
      its hash is known (a spec passed inline, a full build result): not drift.
    * ``changes``: ``count``, and ``without_request``: ids a tool wrote that no request
      explains yet.
    * ``problems``: index files that cannot be read.
    * ``part_selections``: only where a chosen part is recorded: what
      ``check_part_selections`` says (reads the schematic with kicad-cli).

    ``ok`` = no drift, nothing stale, no problems, every chosen part still used. It is not
    a verdict on the design: read each result's ``outcome``. Evidence inside the requirements
    trace is ``report_requirements_trace``'s to judge.
    """
    project = _project(project_path)
    return with_part_selections(project, dr.check(project))


@mcp.tool()
def record_design_change(
    project_path: str,
    request: str,
    records: list[str] | None = None,
    record_files: dict[str, str] | None = None,
    covers: list[str] | None = None,
) -> dict:
    """Append one engineering change to the project: what was asked for, the records it
    changed (hash before and after), and the checks as they stand now. Call it after the
    change is built and verified. Each call writes a new file under
    ``<project>.kicad_mcp.records/changes/``; none is ever edited, so agents working in
    parallel do not collide. Starts the index if the project has none.

    * ``request``: what was asked for, in words.
    * ``covers``: ids of the changes the tools returned
      (``design_records.change``) that this request explains.
    * ``records``: records edited by hand or by a tool that does not keep its entry,
      brought in line with the disk: ``constraints``, ``requirements_trace``,
      ``schematic``, ``project_rules``, ``custom_rules``, ``lock``, ``fab_profile``,
      ``spec``, ``part_selection.<slot>``. Name only what this change edited. A record
      whose file is gone loses its entry.
    * ``record_files``: ``{record: path}`` for a record kept under another name, e.g.
      ``{"spec": "board.spec.json"}``; later builds keep that pointer. A new record name
      is accepted.

    The checks are read from the index, so a pass cannot be asserted here: a result
    (``build``, ``erc``, ``route`` …) is refused in ``records``. ``checks_not_current`` names
    those whose inputs changed since; run them again before the change is recorded.

    Returns ``{ok, index, change, records, checks, checks_not_current}``.
    """
    return dr.record_request(
        _project(project_path), request, records=records or (),
        files={k: Path(v) for k, v in (record_files or {}).items()}, covers=covers or ())

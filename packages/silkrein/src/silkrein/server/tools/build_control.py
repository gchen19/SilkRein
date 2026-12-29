"""MCP tools — control of a running ``build_project`` (#619).

Importing this module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from silkrein.server.build_recording import stop_report
from silkrein.server.mcp_app import mcp


@mcp.tool()
def stop_build(out_dir: str, project_name: str = "") -> dict:
    """Ask a running ``build_project`` to finish now with the best sheet it has found.

    Call it once ``build_status`` shows a ``best_so_far``. The build stops searching at its next
    check, repairs and checks the sheet, and returns a normal result from its own call: one to four
    minutes on 15 parts. While ``best_so_far.ship_checked`` is false those checks can still refuse
    the pick.

    ⚠ With ``best_so_far`` null the build is REFUSED instead (``error.code: "stopped_on_request"``):
    a first build leaves its board and project files, a rebuild the old bundle. A sheet drawn by the
    drafting rules needs no pick: it is finished and checked, but refused too if none passes.

    ``out_dir`` is the build's; ``project_name`` only when several projects build in it. It also
    reaches a build that another process runs there (``how: "request_file"``).

    Returns ``{ok, asked: [{project, how, stage, best_so_far, process_alive}], note}``, or ``ok:
    false`` with a ``reason`` when nothing is running.

    The build's own result then has ``stopped_on_request`` (stage, what was cut short, seconds to
    finish), ``lever_selection.reason: "stop_requested"`` and what was left untried in
    ``lever_selection.stopped_early``. Sheets of a hierarchy not yet searched are drawn without a
    search. A sheet cut short is never reused by a rebuild. Asked after the search was over, the
    build completes as usual (``search_cut_short: false``).
    """
    return stop_report(out_dir, project_name)

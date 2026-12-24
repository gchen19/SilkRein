"""MCP tools — control of a running ``build_project`` (#619).

Importing this module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from silkrein.server.build_recording import stop_report
from silkrein.server.mcp_app import mcp


@mcp.tool()
def stop_build(out_dir: str, project_name: str = "") -> dict:
    """Ask a running ``build_project`` to finish now with the best sheet it has found.

    Call it once ``build_status`` shows a ``best_so_far`` and waiting is not worth it. The
    build stops searching at its next check, between candidate builds, repairs and checks
    the sheet it will write, and returns a normal result from its own call. Expect one
    to four minutes on a 15-part board. While ``best_so_far.ship_checked`` is false
    those checks can still refuse the pick (a short as drawn), so look at the sheet.

    ``out_dir`` is the build's; ``project_name`` is needed only when several projects are
    being built in it. Returns ``{ok, asked: [{project, how, stage, best_so_far,
    process_alive}], note}``, or ``ok: false`` with a ``reason`` when nothing is running.

    The build's result then carries ``stopped_on_request``: the stage it was in, what was
    cut short, the pick at the request, the seconds to finish. ``lever_selection.reason`` is
    ``stop_requested`` and ``lever_selection.stopped_early`` lists what was left untried.
    ``build_status`` shows the same under ``stop``. On a hierarchy the sheets not yet
    searched are drawn without a search. A sheet cut short is never reused by a rebuild.

    Stopped while ``best_so_far`` is still null, the build is refused instead
    (``error.code: "stopped_on_request"``): a first build leaves its board and project
    files, a rebuild leaves the old bundle. Asked when the search is already over, the
    build completes as usual (``search_cut_short: false``).

    A sheet the drafting rules draw needs no pick: what they have is finished, checked and
    written (``sheet_layout.cut_short``). If a check drops it and 45 s from the stop leave
    time, they go on for up to 20 s for a second check. With no good sheet the build is
    refused (same code) without a search; the message names the check. A build without a
    stop goes on to the search. A rebuild keeps the old sheet.

    It reaches a build of this server, and one another process runs in the same
    ``out_dir`` (``how: "request_file"``, read at that build's next check).
    """
    return stop_report(out_dir, project_name)

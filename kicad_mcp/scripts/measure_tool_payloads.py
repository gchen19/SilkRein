#!/usr/bin/env python3
"""Measure the serialized size of five MCP tool results on one small board (#165).

The board is ``sensor_node``: 17 parts on 3 sheets (power / mcu / sensor),
``tests/fixtures/payload_165/``. Each tool is called through its MCP tool
function, once for the complete result (an explicit ``max_rows=0``: it is the
default of every tool but ``verify``) and once for the summary form
(``max_rows=N``), and the result is measured as the JSON
an MCP client receives, with the scratch directory's path replaced by ``.``
and the temp directory's by ``/tmp``, so the number does not depend on where
the script ran.

* ``build_project``: built from the spec into the scratch directory. This is
  the slow step (minutes); ``--no-build`` skips it and ``verify`` with it.
  The summary call is a rebuild into the same directory, which keeps the
  sheets the first call drew (SR-3275), so only the first call is slow.
* ``verify``: the project that build wrote (unrouted: 46 unconnected items).
* ``recommend_stackup``: the spec.
* ``autoroute``: the fixture's board. No router runs: a stand-in backend
  returns the session file a Freerouting 2.5.0 route of that board produced,
  and the tool imports it and grades it with KiCad's DRC as it would a live
  route. The stand-in has no router log, so a live result is larger than the
  number here by its log.
* ``analyze_all_power_rails_tool``: the board that route wrote, with
  ``discover`` over +3V3 and VBUS.

A tree whose tools have no ``max_rows`` (before #165) is measured for the
complete result only, so the same script gives the "before" column.

    python scripts/measure_tool_payloads.py                 # markdown table
    python scripts/measure_tool_payloads.py --max-rows 3 --json
    python scripts/measure_tool_payloads.py --no-build
"""
from __future__ import annotations

import argparse
import contextlib
import inspect
import json
import shutil
import sys
import tempfile
from pathlib import Path

FIXTURE = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "payload_165"
NAME = "sensor_node"
MAX_ROWS = 5
DISCOVER = {"net_pattern": r"^\+3V3$|^VBUS$", "total_current_a": 0.2}


def spec() -> dict:
    return json.loads((FIXTURE / f"{NAME}.spec.json").read_text())


def size(result, workdir: Path | str | None = None) -> int:
    """Bytes of ``result`` as the JSON text an MCP client receives."""
    text = json.dumps(result, default=str)
    if workdir is not None:
        text = text.replace(str(workdir), ".")
    # a route names a file in its own temp dir, wherever $TMPDIR puts that
    text = text.replace(tempfile.gettempdir(), "/tmp")
    return len(text.encode())


@contextlib.contextmanager
def recorded_route(routing_tools):
    """Swap the Freerouting backend of the ``autoroute`` tool for one that hands
    back the fixture's recorded session file."""
    from silkroute.route.autorouter.base import AutorouterResult

    ses_text = (FIXTURE / f"{NAME}.recorded.ses").read_text()

    class Recorded:
        name = "recorded"
        version = "2.5.0"

        def available(self):
            return (True, None)

        def route(self, dsn_path, out_dir, options=None, timeout_s=600.0):
            ses = Path(out_dir) / (Path(dsn_path).stem + ".ses")
            ses.write_text(ses_text)
            return AutorouterResult(ok=True, backend=self.name, ses_path=ses,
                                    log="recorded session; no router ran", stats={})

    real = routing_tools.FreeroutingJarBackend
    routing_tools.FreeroutingJarBackend = Recorded
    try:
        yield
    finally:
        routing_tools.FreeroutingJarBackend = real


def _has_knob(fn) -> bool:
    return "max_rows" in inspect.signature(fn).parameters


def _both(fn, max_rows: int, *args, **kwargs) -> dict:
    """``{"full": result, "summary": result | None}`` of one tool."""
    if not _has_knob(fn):
        return {"full": fn(*args, **kwargs), "summary": None}
    # the complete form is asked for by name: ``verify`` is capped by default
    out = {"full": fn(*args, **kwargs, max_rows=0), "summary": None}
    if max_rows > 0:
        out["summary"] = fn(*args, **kwargs, max_rows=max_rows)
    return out


def stage_board(workdir: Path) -> Path:
    """Copy the fixture's unrouted board and its project into ``workdir/board``."""
    dst = workdir / "board"
    dst.mkdir(parents=True, exist_ok=True)
    for suffix in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):
        shutil.copy(FIXTURE / f"{NAME}{suffix}", dst / f"{NAME}{suffix}")
    return dst / f"{NAME}.kicad_pcb"


def results(workdir: Path, max_rows: int = MAX_ROWS, build: bool = True) -> dict:
    """``{tool: {"full": result, "summary": result | None}}`` on the fixture."""
    from silkroute.server.tools import authoring, core, fab, routing, signal_integrity

    workdir = Path(workdir)
    out: dict = {}
    if build:
        # #498: no wall-clock budget — a sheet a deadline cut is not kept for the
        # summary rebuild, and the two forms must describe the same build.
        out["build_project"] = _both(authoring.build_project, max_rows, spec(),
                                     str(workdir / "build"), NAME, build_budget_seconds=None)
        out["verify"] = _both(core.verify, max_rows,
                              str(workdir / "build" / f"{NAME}.kicad_pro"))
    out["recommend_stackup"] = _both(fab.recommend_stackup, max_rows, spec())
    board = stage_board(workdir)
    with recorded_route(routing):
        out["autoroute"] = _both(routing.autoroute, max_rows, str(board), cooperative=False)
    routed = out["autoroute"]["full"].get("pcb_out")
    if routed:
        out["analyze_all_power_rails_tool"] = _both(
            signal_integrity.analyze_all_power_rails_tool, max_rows, routed,
            discover=DISCOVER)
    return out


def sizes(found: dict, workdir: Path) -> dict:
    """``{tool: {"full": bytes, "summary": bytes | None}}``."""
    return {tool: {form: (None if res is None else size(res, workdir))
                   for form, res in pair.items()}
            for tool, pair in found.items()}


def table(measured: dict, max_rows: int) -> str:
    rows = ["| tool | complete (bytes) | `max_rows=%d` (bytes) | summary / complete |" % max_rows,
            "|---|---:|---:|---:|"]
    for tool, m in measured.items():
        if m["summary"] is None:
            rows.append(f"| `{tool}` | {m['full']} | - | - |")
        else:
            rows.append(f"| `{tool}` | {m['full']} | {m['summary']} | "
                        f"{100 * m['summary'] / m['full']:.0f} % |")
    return "\n".join(rows)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--max-rows", type=int, default=MAX_ROWS)
    ap.add_argument("--no-build", action="store_true",
                    help="skip build_project and verify (the slow half)")
    ap.add_argument("--json", action="store_true", help="print JSON, not a table")
    args = ap.parse_args(argv)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import kicad_mcp  # noqa: F401  (puts the silkroute packages of this tree on the path)

    with tempfile.TemporaryDirectory(prefix="payload_165_") as tmp:
        measured = sizes(results(Path(tmp), args.max_rows, build=not args.no_build), tmp)
    print(json.dumps(measured, indent=1) if args.json else table(measured, args.max_rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

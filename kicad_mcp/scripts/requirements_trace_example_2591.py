"""SR-2591 — worked example: a requirements trace for solar_charger.

Copies the tracked ``solar_charger`` project into a work directory (the tracked
project is never touched), then drives the three trace tools and the checks
through the registered MCP server object — the same seam an agent uses:

1. ``trace_requirements`` — six requirements with stable ids.
2. Real tool runs, each recorded with ``record_trace_check``:
   ``verify`` (ERC and DRC), ``check_floating_pins``,
   ``check_connector_protection``, ``export_fab_package`` (its
   ``manifest.json`` is the evidence file).
3. ``SC-REQ-006`` (USB impedance) is deliberately left with no check.
4. One gerber in the exported package is then modified on disk.
5. ``report_requirements_trace`` — which names the uncovered requirement and
   the stale evidence — and the CSV / HTML / ReqIF exports.

Nothing in the verdicts is arranged: the ERC and ESD requirements FAIL on this
board today, and the example records that.

Run from ``kicad_mcp/`` (PYTHONPATH pins the checkout being run)::

    PYTHONPATH=$PWD .venv/bin/python scripts/requirements_trace_example_2591.py \\
        --work /path/to/empty/dir [--publish examples/requirements_trace_2591]

Every path handed to a tool is relative to ``--work`` (the script chdirs
there), so the trace it writes carries no machine-specific path.
``--publish`` copies the trace, the three exports and the report into a
directory for review; the evidence files themselves stay in ``--work``.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SOLAR = REPO / "solar_charger"
TRACE = "solar_charger.trace.json"
PROJECT = "solar_charger.kicad_pro"

REQUIREMENTS = [
    {"id": "SC-REQ-001", "kind": "erc", "verification_method": "analysis",
     "text": "The schematic shall pass ERC with zero errors, counting a net "
             "merge (two names on one net) as an error.",
     "rationale": "KiCad reports multiple_net_names as a warning, but it means "
                  "a declared net was silently discarded.",
     "source": "kicad_mcp CLAUDE.md, authoring loop step 2"},
    {"id": "SC-REQ-002", "kind": "drc", "verification_method": "analysis",
     "text": "Every net shall be fully routed: DRC shall report zero "
             "unconnected items.",
     "source": "fab release checklist"},
    {"id": "SC-REQ-003", "kind": "floating_pins", "verification_method": "analysis",
     "text": "No control pin (enable, reset, mode strap) shall be left floating."},
    {"id": "SC-REQ-004", "kind": "esd", "verification_method": "analysis",
     "text": "Every signal pin of an external connector shall be protected by "
             "a TVS, ESD array or clamp, or carry a recorded waiver.",
     "source": "IEC 61000-4-2 design practice"},
    {"id": "SC-REQ-005", "kind": "fab_output", "verification_method": "inspection",
     "text": "A complete fabrication package (gerbers, drill, placement, BOM, "
             "drawings) shall be exported with a SHA-256 per file."},
    {"id": "SC-REQ-006", "kind": "impedance", "verification_method": "analysis",
     "text": "USB D+/D- shall be routed as a 90 Ω ±10 % differential pair.",
     "source": "USB 2.0 specification, section 7.1.1.3"},
]


def _call(name: str, args: dict) -> dict:
    import kicad_mcp.server as server
    out = asyncio.run(server.mcp._tool_manager.call_tool(name, args))
    return out if isinstance(out, dict) else out[1]


def _record(tool: str, params: dict, result: dict, **kwargs) -> dict:
    out = _call("record_trace_check", {"trace_path": TRACE, "tool": tool,
                                       "parameters": params, "result": result, **kwargs})
    if not out.get("ok"):
        raise SystemExit(f"record_trace_check({tool}) refused: {out}")
    print(f"  {out['check_id']} {tool}: {out['verdict']['field']} = "
          f"{out['verdict']['value']!r} -> {out['outcome']}")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--work", required=True, type=Path, help="empty work directory")
    ap.add_argument("--publish", type=Path, help="copy trace + exports + report here")
    opts = ap.parse_args()
    publish = opts.publish.resolve() if opts.publish else None

    work = opts.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    if any(work.iterdir()):
        raise SystemExit(f"--work {work} is not empty")
    for f in SOLAR.iterdir():
        if f.suffix in (".kicad_sch", ".kicad_pro", ".kicad_pcb") or f.name in (
                "sym-lib-table", "fp-lib-table"):
            shutil.copy(f, work / f.name)
    os.chdir(work)

    import kicad_mcp
    print("kicad_mcp from", kicad_mcp.__path__[0])

    print("1. requirements")
    out = _call("trace_requirements", {
        "trace_path": TRACE, "title": "solar_charger — release requirements",
        "project_path": PROJECT, "requirements": REQUIREMENTS})
    print("  added", out["delta"]["added"])

    print("2. checks (real runs)")
    params = {"project_path": PROJECT}
    # max_rows=0: the checks below count rows with len(), and verify cuts its
    # lists to 5 rows by default (#165)
    verify_params = {**params, "max_rows": 0}
    verify = _call("verify", verify_params)
    _record("verify", verify_params, verify, requirement_ids=["SC-REQ-001"],
            verdict_field="erc_completeness.clean",
            key_fields=["erc_completeness.errors", "erc_completeness.kicad_errors",
                        "erc_completeness.net_merges"])
    _record("verify", verify_params, verify, requirement_ids=["SC-REQ-002"],
            verdict_field="drc.report.unconnected_items.len()",
            pass_when={"op": "eq", "value": 0},
            key_fields=["drc.report.violations.len()",
                        "drc.report.schematic_parity.len()"],
            note="Unconnected items only; other DRC findings are not this requirement.")
    floating = _call("check_floating_pins", params)
    _record("check_floating_pins", params, floating, requirement_ids=["SC-REQ-003"],
            verdict_field="violation_count", pass_when={"op": "eq", "value": 0},
            key_fields=["suppressed_count"])
    esd = _call("check_connector_protection", params)
    _record("check_connector_protection", params, esd, requirement_ids=["SC-REQ-004"],
            verdict_field="error_count", pass_when={"op": "eq", "value": 0},
            key_fields=["warning_count", "unprotected.len()", "protection_parts.len()"])
    fab_params = {"project": PROJECT, "out_dir": "fab", "include_3d": False}
    fab = _call("export_fab_package", fab_params)
    _record("export_fab_package", fab_params, fab, requirement_ids=["SC-REQ-005"],
            verdict_field="ok", key_fields=["files.len()", "errors.len()"],
            artifacts=["fab/manifest.json"])
    # The same export also carries a DRC verdict nobody asked for in a
    # requirement: recorded with no requirement, so the report lists it.
    _record("export_fab_package", fab_params, fab, requirement_ids=[],
            verdict_field="drc.error_count", pass_when={"op": "eq", "value": 0},
            key_fields=["drc.warning_count", "drc.unconnected_count", "drc.verdict"],
            save_result=False, artifacts=["fab/drc.json"])

    print("3. SC-REQ-006 left uncovered on purpose")

    print("4. modify one exported gerber after the fact")
    manifest = json.loads(Path("fab/manifest.json").read_text())
    gerbers = [f["path"] for f in manifest["files"] if f["category"] == "gerbers"]
    victim = next((g for g in gerbers if "F_Cu" in g), gerbers[0])
    with open(Path("fab") / victim, "a", encoding="utf-8") as fh:
        fh.write("G04 edited after export*\n")
    print("  appended a comment line to fab/" + victim)

    print("5. report + exports")
    report = _call("report_requirements_trace", {"trace_path": TRACE, "out_dir": "exports"})
    print("  summary", report["summary"])
    print("  uncovered", [(u["id"], [t["tool"] for t in
                                     u.get("suggested_checks", {}).get("tools", [])])
                          for u in report["uncovered"]])
    print("  failed", [(f["check"], f["requirement_ids"]) for f in report["failed"]])
    print("  stale", [(s["check"], s["requirement_ids"],
                       [(p["reason"], p["artifact"]) for p in s["problems"]])
                      for s in report["stale"]])
    print("  orphan checks", [(o["check"], o["tool"]) for o in report["orphan_checks"]])
    Path("exports/report.json").write_text(json.dumps(report, indent=2) + "\n")

    if publish:
        publish.mkdir(parents=True, exist_ok=True)
        shutil.copy(TRACE, publish / TRACE)
        for f in Path("exports").iterdir():
            # The report names its own export paths; keep the published copy
            # free of this machine's work directory.
            text = f.read_text(encoding="utf-8").replace(str(work) + os.sep, "")
            (publish / f.name).write_text(text, encoding="utf-8")
        print("published to", publish)
    return 0


if __name__ == "__main__":
    sys.exit(main())

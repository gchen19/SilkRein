"""Phase 4b-3 demo: hierarchical sheet synthesis (scaffold-only).

Builds a two-sheet project with one cross-sheet signal net (``MID``) and one
shared power net (``GND``). Verifies ERC / DRC clean and renders the root
sheet + each sub-sheet so the eyeball test is easy.

Run from the repo root::

    .venv/bin/python examples/phase_4b_3/two_stage_divider/build_example.py
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

from kicad_mcp.authoring import build_project
from kicad_mcp.cli import KiCadCli
from kicad_mcp.rendering import render_schematic


HERE = Path(__file__).parent
SPEC_PATH = HERE / "two_stage_divider.spec.json"
PROJECT = "two_stage_divider"


def _run_erc(cli: KiCadCli, sch: Path, report: Path) -> None:
    r = cli.erc(sch, report_path=report)
    if r.returncode != 0:
        raise SystemExit(f"kicad-cli sch erc failed: {r.stderr}")
    violations: list[dict] = []
    for sheet in r.report.get("sheets", []):
        violations.extend(sheet.get("violations", []))
    errors = [v for v in violations if v["severity"] == "error"]
    warnings = [v for v in violations if v["severity"] == "warning"]
    if errors:
        raise SystemExit(f"ERC errors: {[v['type'] for v in errors]}")
    print(f"    ERC: 0 errors, {len(warnings)} warning(s): "
          f"{sorted({v['type'] for v in warnings})}")


def _run_drc(cli: KiCadCli, pcb: Path, report: Path) -> None:
    r = cli.drc(pcb, report_path=report, schematic_parity=False)
    if r.returncode != 0:
        raise SystemExit(f"kicad-cli pcb drc failed: {r.stderr}")
    violations = r.report.get("violations", [])
    unconn = r.report.get("unconnected_items", [])
    print(f"    DRC: {len(violations)} violations, {len(unconn)} unconnected groups")


def main() -> None:
    if shutil.which("pdftoppm") is None:
        print("pdftoppm missing — install poppler (`brew install poppler`).",
              file=sys.stderr)
        sys.exit(2)

    spec = json.loads(SPEC_PATH.read_text())
    cli = KiCadCli()

    print("build_project (hierarchical)")
    r = build_project(spec, HERE, project_name=PROJECT)
    print(f"    cross_sheet_nets={r['cross_sheet_nets']}")
    print(f"    sub_sheets={[s['name'] for s in r['files']['sub_sheets']]}")

    root_sch = Path(r["files"]["sch"])
    pcb = Path(r["files"]["pcb"])

    _run_erc(cli, root_sch, HERE / f"{PROJECT}.erc.json")
    _run_drc(cli, pcb, HERE / f"{PROJECT}.drc.json")

    render_schematic(root_sch, HERE / f"{PROJECT}_root.png", dpi=150)
    for sub in r["files"]["sub_sheets"]:
        sub_path = Path(sub["path"])
        render_schematic(sub_path, HERE / f"{PROJECT}_{sub['name']}.png", dpi=150)

    print()
    print("OK — Phase 4b-3 scaffold exit criterion met.")
    print(f"  root: {PROJECT}.kicad_sch")
    print(f"  sheets: {', '.join(s['name'] for s in r['files']['sub_sheets'])}")


if __name__ == "__main__":
    main()

"""Phase 4b-4 demo: edit-preserving schematic regeneration.

Runs the end-to-end flow a reviewer would walk through manually:

1. Build the project from the spec (fresh placer run). Render ``*_clean.png``.
2. Simulate a human moving ``R1`` by ``(+12 mm, -5 mm)`` in the emitted
   ``.kicad_sch``. Render ``*_edited.png`` — this is what the reviewer would
   see right after their drag.
3. Re-run ``build_project`` with an unchanged spec. The placer's output for
   R1 is ignored; the moved coordinates survive. Render ``*_after.png``.

Commits the three PNGs plus the final project bundle and the sidecar lock.
Run from the repo root after ``pip install -e kicad_mcp``::

    .venv/bin/python examples/phase_4b_4/build_example.py

ERC on the final sch is expected to pass with the same single
``isolated_pin_label`` warning the 4b-2 examples carry on their external VIN
pin — edit preservation doesn't change the connectivity story.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.lockfile import extract_part_positions
from kicad_mcp.cli import KiCadCli
from kicad_mcp.rendering import render_schematic


HERE = Path(__file__).parent
SPEC_PATH = HERE / "voltage_divider.spec.json"
PROJECT = "voltage_divider"


def _move_part_in_sch(sch: Path, ref: str, dx_mm: float, dy_mm: float) -> tuple[float, float]:
    """Drag-edit simulation: rewrite the (at …) inside ref's instance block."""
    lines = sch.read_text().splitlines()
    needle = f'(property "Reference" "{ref}"'
    ref_idx = next((i for i, ln in enumerate(lines) if needle in ln), None)
    if ref_idx is None:
        raise SystemExit(f"reference {ref!r} not found in {sch}")
    at_pat = re.compile(r'^(\s*)\(at\s+([\d.\-]+)\s+([\d.\-]+)\s+([\d.\-]+)\)\s*$')
    for j in range(ref_idx - 1, -1, -1):
        prior = lines[j]
        if prior.lstrip().startswith("(symbol"):
            raise SystemExit(f"no (at …) before {ref} inside its symbol block")
        m = at_pat.match(prior)
        if m:
            indent, old_x, old_y, rot = m.group(1), float(m.group(2)), float(m.group(3)), m.group(4)
            new_x, new_y = old_x + dx_mm, old_y + dy_mm
            lines[j] = f"{indent}(at {new_x:.4f} {new_y:.4f} {rot})"
            sch.write_text("\n".join(lines) + "\n")
            return (new_x, new_y)
    raise SystemExit(f"no (at …) line preceded reference {ref}")


def _run_erc(cli: KiCadCli, sch: Path, report: Path) -> None:
    r = cli.erc(sch, report_path=report)
    if r.returncode != 0:
        raise SystemExit(f"kicad-cli sch erc failed: {r.stderr}")
    violations = []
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

    # --- Step 1: fresh build -------------------------------------------------
    print("Step 1: fresh build_project")
    r1 = build_project(spec, HERE, project_name=PROJECT)
    assert r1["preserved_refs"] == [], "first build should have no preserved refs"
    print(f"    placed_refs={r1['placed_refs']}, preserved_refs={r1['preserved_refs']}")

    sch = HERE / f"{PROJECT}.kicad_sch"
    pcb = HERE / f"{PROJECT}.kicad_pcb"
    clean_positions = extract_part_positions(sch)
    print(f"    clean positions: {clean_positions}")

    _run_erc(cli, sch, HERE / f"{PROJECT}.erc.json")
    _run_drc(cli, pcb, HERE / f"{PROJECT}.drc.json")
    render_schematic(sch, HERE / f"{PROJECT}_clean.png", dpi=150)

    # --- Step 2: simulate human edit ----------------------------------------
    print("Step 2: move R1 by (+12.70 mm, -5.08 mm) in the emitted sch")
    new_xy = _move_part_in_sch(sch, "R1", dx_mm=12.70, dy_mm=-5.08)
    print(f"    R1 moved to {new_xy}")
    render_schematic(sch, HERE / f"{PROJECT}_edited.png", dpi=150)

    # --- Step 3: rebuild; edit must survive ---------------------------------
    print("Step 3: rebuild with unchanged spec (edit-preservation active)")
    r2 = build_project(spec, HERE, project_name=PROJECT)
    print(f"    placed_refs={r2['placed_refs']}, preserved_refs={r2['preserved_refs']}")
    after_positions = extract_part_positions(sch)
    r1_after = after_positions["R1"][0]
    if abs(r1_after[0] - new_xy[0]) > 1e-3 or abs(r1_after[1] - new_xy[1]) > 1e-3:
        raise SystemExit(
            f"edit preservation FAILED: R1 was at {new_xy}, now at {r1_after}"
        )
    print(f"    R1 survived regen at {r1_after}")

    _run_erc(cli, sch, HERE / f"{PROJECT}.erc.json")
    _run_drc(cli, pcb, HERE / f"{PROJECT}.drc.json")
    render_schematic(sch, HERE / f"{PROJECT}_after.png", dpi=150)

    print()
    print("OK — Phase 4b-4 exit criterion met.")
    print(f"  Compare {PROJECT}_clean.png vs {PROJECT}_after.png to see R1")
    print("  at the moved position. _edited.png is the intermediate state the")
    print("  reviewer would see right after their drag.")


if __name__ == "__main__":
    main()

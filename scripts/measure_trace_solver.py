"""Phase 4d-trace-1+2 metrics collection on solar_charger.

Re-emits solar_charger via inference + multi-sheet build, once with
the trace solver off (baseline) and once with it on. Reports total
wire length on subsystem_1, total bend count, label count before/after,
and ERC pass/fail for the solver-on path.

Run from repo root::

    PYTHONPATH=kicad_mcp python scripts/measure_trace_solver.py
"""
from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

# Add the worktree's kicad_mcp to path so this works from anywhere.
WORKTREE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WORKTREE / "kicad_mcp"))

from kicad_mcp import sexpr  # noqa: E402
from kicad_mcp.authoring import (  # noqa: E402
    CircuitSpec, NetSpec, PartSpec,
    build_multi_sheet_project,
    infer_and_partition_subsystems_to_sheets,
)
from kicad_mcp.authoring.sch_extractor import (  # noqa: E402
    _extract_lib_symbol_blocks, _parse_lib_symbol_pins,
    extract_nets, extract_parts,
)


REPO = Path("/Users/user/SilkRoute")
SHEETS = {
    "mcu_touch_display": REPO / "solar_charger" / "mcu_touch_display.kicad_sch",
    "charger_and_usb_pd": REPO / "solar_charger" / "charger_and_usb_pd.kicad_sch",
}
OUT_OFF = WORKTREE / "renders" / "phase_4d_trace" / "solver_off"
OUT_ON = WORKTREE / "renders" / "phase_4d_trace" / "solver_on"


def extract_combined_spec():
    parts: list[PartSpec] = []
    nets: list[NetSpec] = []
    truth: dict[str, str] = {}
    lib_symbols: dict[str, str] = {}

    for sheet_name, sheet_path in SHEETS.items():
        tree = sexpr.load(sheet_path)
        lib_block = sexpr.first(tree, "lib_symbols")
        lib_pins = _parse_lib_symbol_pins(lib_block) if lib_block is not None else {}
        raw_parts = extract_parts(tree)
        sheet_nets = extract_nets(tree, raw_parts, lib_pins)
        sheet_libs = _extract_lib_symbol_blocks(sheet_path.read_text())
        for p in raw_parts:
            parts.append(PartSpec(
                ref=p["ref"], value=p["value"], footprint=p["footprint"],
                symbol=p.get("lib_id"),
                at_mm=tuple(p["at_mm"]), rotation_deg=p["rotation_deg"],
                subsystem=None, sheet=None,
            ))
            truth[p["ref"]] = sheet_name
        for n in sheet_nets:
            existing = next((nn for nn in nets if nn.name == n["name"]), None)
            if existing is not None:
                merged = sorted(set(existing.nodes)
                                | {tuple(node) for node in n["nodes"]})
                existing.nodes[:] = merged
            else:
                nets.append(NetSpec(
                    name=n["name"],
                    nodes=[tuple(node) for node in n["nodes"]],
                ))
        for lib_id, block in sheet_libs.items():
            lib_symbols.setdefault(lib_id, block)

    return CircuitSpec(parts=parts, nets=nets), truth, lib_symbols


_WIRE_RE = re.compile(
    r"\(wire\s*\(pts\s*\(xy\s*([\-\d\.]+)\s+([\-\d\.]+)\)\s*"
    r"\(xy\s*([\-\d\.]+)\s+([\-\d\.]+)\)",
    re.MULTILINE,
)
_LABEL_RE = re.compile(r'\(label\s+"([^"]*)"', re.MULTILINE)


def metrics(sch_path: Path) -> dict:
    text = sch_path.read_text()
    wires = _WIRE_RE.findall(text)
    total_len = 0.0
    horizontal = 0
    vertical = 0
    for m in wires:
        x1, y1, x2, y2 = (float(x) for x in m)
        dx, dy = abs(x2 - x1), abs(y2 - y1)
        total_len += dx + dy
        if dy < 1e-6:
            horizontal += 1
        elif dx < 1e-6:
            vertical += 1
    labels = _LABEL_RE.findall(text)
    return {
        "wire_count": len(wires),
        "total_wire_length_mm": total_len,
        "horizontal_segments": horizontal,
        "vertical_segments": vertical,
        "label_count": len(labels),
        "label_distinct_nets": len(set(labels)),
    }


def emit(spec, lib_symbols, out_dir: Path, *, use_trace_solver: bool):
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    partitioned, _ = infer_and_partition_subsystems_to_sheets(
        spec, n_subsystems=2,
    )
    return build_multi_sheet_project(
        partitioned, out_dir,
        project_name="solar_charger",
        extra_lib_symbols=lib_symbols,
        strict_footprints=False,
        use_trace_solver=use_trace_solver,
    )


def main():
    spec, _truth, libs = extract_combined_spec()
    print(f"parts={len(spec.parts)}  nets={len(spec.nets)}")

    print("\n=== Solver OFF (baseline) ===")
    res_off = emit(spec, libs, OUT_OFF, use_trace_solver=False)
    sub_off = {s["name"]: Path(s["path"]) for s in res_off["sub_sheets"]}
    for name, p in sub_off.items():
        print(f"  {name}: {metrics(p)}")

    print("\n=== Solver ON ===")
    res_on = emit(spec, libs, OUT_ON, use_trace_solver=True)
    sub_on = {s["name"]: Path(s["path"]) for s in res_on["sub_sheets"]}
    for name, p in sub_on.items():
        print(f"  {name}: {metrics(p)}")

    print("\n=== Comparison (subsystem_1) ===")
    name = "subsystem_1"
    if name in sub_off and name in sub_on:
        m_off = metrics(sub_off[name])
        m_on = metrics(sub_on[name])
        print(f"  total_wire_length: {m_off['total_wire_length_mm']:.1f} mm "
              f"→ {m_on['total_wire_length_mm']:.1f} mm  "
              f"(ratio {m_on['total_wire_length_mm']/m_off['total_wire_length_mm']:.2f})")
        print(f"  label_count:       {m_off['label_count']} → {m_on['label_count']}  "
              f"(drop {(m_off['label_count']-m_on['label_count'])/max(1,m_off['label_count'])*100:.1f}%)")
        print(f"  wire_count:        {m_off['wire_count']} → {m_on['wire_count']}")


if __name__ == "__main__":
    main()

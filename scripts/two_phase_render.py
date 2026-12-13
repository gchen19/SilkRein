"""Render solar_charger through the placement pipeline for visual review.

Modes:
    baseline   — current single-phase placer (the reference point)
    phase_a    — two-phase: subsystem slots packed, parts in slot grids
    phase_b    — two-phase: subsystem slots packed + per-slot FR/K-series

Each run writes:
    renders/phase_4d_two_phase/<YYYY-MM-DD>_<mode>/
        ├─ <root>.kicad_sch + sub-sheets    (the project)
        ├─ <root>.png + <sub>.png            (eyeball images)
        └─ metrics.json                      (overlap counts, etc.)
"""
from __future__ import annotations

import argparse
import json
import shutil
import warnings
from pathlib import Path

from kicad_mcp import sexpr
from kicad_mcp.authoring import (
    CircuitSpec, NetSpec, PartSpec,
    build_multi_sheet_project,
    infer_and_partition_subsystems_to_sheets,
)
from kicad_mcp.authoring.project_writer import build_pro
from kicad_mcp.authoring.sch_extractor import (
    extract_parts, extract_nets, _parse_lib_symbol_pins,
    _extract_lib_symbol_blocks,
)
from kicad_mcp.rendering import render_schematic
from kicad_mcp.render_dir import datetimed_label, render_dir


REPO = Path("/Users/user/SilkRoute")
SHEETS = {
    "mcu_touch_display": REPO / "solar_charger" / "mcu_touch_display.kicad_sch",
    "charger_and_usb_pd": REPO / "solar_charger" / "charger_and_usb_pd.kicad_sch",
}


def extract_combined_spec() -> tuple[CircuitSpec, dict[str, str]]:
    parts: list[PartSpec] = []
    nets: list[NetSpec] = []
    lib_symbols: dict[str, str] = {}

    for _sheet_name, sheet_path in SHEETS.items():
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
                at_mm=tuple(p["at_mm"]),
                rotation_deg=p["rotation_deg"],
                subsystem=None,  # inference fills these in
                sheet=None,
            ))
        for n in sheet_nets:
            existing = next((nn for nn in nets if nn.name == n["name"]), None)
            if existing is not None:
                merged = sorted(set(existing.nodes) | {tuple(node) for node in n["nodes"]})
                existing.nodes[:] = merged
            else:
                nets.append(NetSpec(
                    name=n["name"],
                    nodes=[tuple(node) for node in n["nodes"]],
                ))
        for lib_id, block in sheet_libs.items():
            lib_symbols.setdefault(lib_id, block)

    return CircuitSpec(parts=parts, nets=nets), lib_symbols


def _capture_placement_warnings(records: list[warnings.WarningMessage]) -> dict:
    """Bucket the warnings the placer emits so we can count residual overlaps."""
    keepout_residual = []
    intra_residual = []
    trace_fallback = []
    for w in records:
        msg = str(w.message)
        if "could not satisfy keepout" in msg:
            keepout_residual.append(msg)
        elif "intra-subsystem keepout did not converge" in msg:
            intra_residual.append(msg)
        elif "couldn't avoid hard obstacles; falling back to labels" in msg:
            trace_fallback.append(msg)
    return {
        "keepout_residual_count": len(keepout_residual),
        "keepout_residual_samples": keepout_residual[:3],
        "intra_residual_count": len(intra_residual),
        "intra_residual_samples": intra_residual[:3],
        "trace_fallback_count": len(trace_fallback),
    }


def emit_and_render(
    spec: CircuitSpec,
    lib_symbols: dict[str, str],
    out_dir: Path,
    *,
    project_name: str = "solar_charger_two_phase",
    placement_kwargs: dict | None = None,
) -> dict:
    """Run inference → partition → emit → render. Returns metrics dict."""
    if out_dir.exists():
        for child in out_dir.iterdir():
            if child.is_file():
                child.unlink()
            elif child.is_dir():
                shutil.rmtree(child)
    out_dir.mkdir(parents=True, exist_ok=True)

    partitioned, _inference = infer_and_partition_subsystems_to_sheets(
        spec, n_subsystems=2,
    )

    # Pull out the debug_overlay flag — not a build_multi_sheet_project kwarg.
    placement_kwargs = dict(placement_kwargs or {})
    debug_overlay = placement_kwargs.pop("debug_overlay", False)

    with warnings.catch_warnings(record=True) as captured:
        warnings.simplefilter("always")
        # use_trace_solver=True turns on:
        #  - A* router around body keepouts (wires don't cross components)
        #  - annotation_collisions (labels shift to clear bodies + other labels)
        #  - smart-label policy (labels only where needed)
        # direction_aware_labels=True emits each label in the pin's outward
        # direction so left-side pins don't get +X-default stubs that
        # plunge back into the body.
        ms = build_multi_sheet_project(
            partitioned, out_dir,
            project_name=project_name,
            extra_lib_symbols=lib_symbols,
            strict_footprints=False,
            use_trace_solver=True,
            direction_aware_labels=True,
            label_aware_placement=True,
            use_stub_stagger=True,
            use_trace_optimizer=True,
            **(placement_kwargs or {}),
        )
        sub_sheets_for_pro = [
            (sub["instance_uuid"], sub["name"]) for sub in ms["sub_sheets"]
        ]
        build_pro(
            out_dir / f"{project_name}.kicad_pro",
            sheet_uuid=ms["root_uuid"],
            project_name=project_name,
            sub_sheets=sub_sheets_for_pro,
        )
        warning_metrics = _capture_placement_warnings(captured)

    # Render every emitted .kicad_sch
    rendered = []
    for sch_path in [ms["root_path"]] + [Path(sub["path"]) for sub in ms["sub_sheets"]]:
        png_path = out_dir / f"{Path(sch_path).stem}.png"
        try:
            render_schematic(sch_path, png_path, dpi=150)
            rendered.append(str(png_path))
        except Exception as e:
            rendered.append(f"FAILED: {sch_path.name}: {e}")

    debug_overlays: list[str] = []
    if debug_overlay:
        from kicad_mcp.authoring.sch.obstacle_pool_parser import (
            build_pool_from_sch,
        )
        from kicad_mcp.authoring.sch.obstacle_pool_debug import (
            draw_overlay, draw_legend,
        )
        from kicad_mcp.authoring.sch.annotation_collisions import (
            LABEL_CONNECTION_PAD_MM, GLOBAL_LABEL_LATERAL_MM,
            GLOBAL_LABEL_ARROW_LENGTH_MM, _bboxes_for_label_rotations,
        )
        # Render a legend once.
        legend_png = out_dir / "_overlay_legend.png"
        draw_legend(legend_png, scale=2)
        for sch_path in [ms["root_path"]] + [Path(sub["path"]) for sub in ms["sub_sheets"]]:
            stem = Path(sch_path).stem
            png_path = out_dir / f"{stem}.png"
            overlay_path = out_dir / f"{stem}.overlay.png"
            if not png_path.exists():
                continue
            pool = build_pool_from_sch(sch_path)
            res = draw_overlay(png_path, pool, overlay_path, dpi=150,
                               label_kinds=False)
            if res.get("ok"):
                debug_overlays.append(str(overlay_path))

    metrics = {
        "project_name": project_name,
        "part_count": len(partitioned.parts),
        "net_count": len(partitioned.nets),
        "sub_sheets": [s["name"] for s in ms["sub_sheets"]],
        "rendered": rendered,
        "debug_overlays": debug_overlays,
        **warning_metrics,
    }
    (out_dir / "metrics.json").write_text(json.dumps(metrics, indent=2))
    return metrics


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["baseline", "phase_a", "phase_b"],
                        default="baseline")
    parser.add_argument("--label", default=None,
                        help="Override the suffix on the snapshot dir. "
                             "The timestamp is ALWAYS prepended, so "
                             "``--label foo`` produces "
                             "``<YYYYMMDD-HHMMSS>_foo``. Default is "
                             "``<YYYYMMDD-HHMMSS>_<mode>``.")
    parser.add_argument("--debug-overlay", action="store_true",
                        help="Draw resolver bboxes on each rendered PNG "
                             "(saved as <stem>.overlay.png next to the PNG). "
                             "Use to inspect what the dedup actually sees.")
    args = parser.parse_args()

    # Always prepend the timestamp so snapshot dirs sort chronologically
    # in ``ls`` / Finder. ``--label foo`` becomes ``<timestamp>_foo``;
    # default is ``<timestamp>_<mode>``.
    label = datetimed_label(args.label or args.mode)
    out_dir = render_dir("phase_4d_two_phase", label)

    print(f"[mode={args.mode}] extracting solar_charger spec ...")
    spec, lib_symbols = extract_combined_spec()
    print(f"  parts={len(spec.parts)}  nets={len(spec.nets)}  "
          f"lib_symbols={len(lib_symbols)}")

    placement_kwargs: dict = {}
    if args.mode == "phase_a":
        placement_kwargs["use_two_phase_placement"] = True
        placement_kwargs["two_phase_stop_after_a"] = True
    elif args.mode == "phase_b":
        placement_kwargs["use_two_phase_placement"] = True
    if args.debug_overlay:
        placement_kwargs["debug_overlay"] = True

    print(f"[mode={args.mode}] emitting + rendering to {out_dir} ...")
    metrics = emit_and_render(
        spec, lib_symbols, out_dir,
        project_name=f"solar_charger_{args.mode}",
        placement_kwargs=placement_kwargs,
    )

    print(f"\n=== {args.mode} metrics ===")
    print(json.dumps(metrics, indent=2))
    print(f"\nRenders in: {out_dir}")


if __name__ == "__main__":
    main()

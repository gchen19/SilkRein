#!/usr/bin/env python3
"""Generate viewable KiCad files (+ PNGs) from the sch_gd pipeline's placement.

Honest scope: the new pipeline's headline contribution is PLACEMENT (Step-6
IPSep-CoLa + Step-8 grouping + Step-5 template motifs). This script pins those
positions into the proven ``build_sch`` emitter (which writes valid .kicad_sch
with lib_symbols, wiring, power symbols) and renders each to PNG. So the PNGs
show the **new placer's layout, wired by the existing emitter** — the new
pipeline's OWN Step-7 routing isn't serialized yet (that's the Geometry→.kicad_sch
serializer, a separate piece). Compare each <name>.png to the sibling
hand_wired.png / autoplaced.png in the fixture dir.

Usage:  python scripts/render_sch_gd.py [--dpi 150]
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from datetime import date
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
_PKG = _REPO / "kicad_mcp"
if str(_PKG) not in sys.path:
    sys.path.insert(0, str(_PKG))

from kicad_mcp.authoring import pcb_writer            # noqa: E402
from kicad_mcp.authoring.sch_writer import build_sch   # noqa: E402
from kicad_mcp.authoring.sch_gd.glue import run_on_spec  # noqa: E402
from kicad_mcp import rendering                         # noqa: E402

FIXTURES = _PKG / "tests" / "datasets" / "hand_authored_references"
NAMES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]


def _erc_counts(out_sch):
    """Return (errors, warnings) from kicad-cli sch erc, or (None, None)."""
    try:
        from kicad_mcp.cli import KiCadCli
        d = KiCadCli().erc(out_sch).to_dict()
        viols = [v for sh in d.get("report", {}).get("sheets", [])
                 for v in sh.get("violations", [])]
        errs = sum(1 for v in viols if v.get("severity") == "error")
        warns = sum(1 for v in viols if v.get("severity") == "warning")
        return errs, warns
    except Exception:
        return None, None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dpi", type=int, default=150)
    ap.add_argument("--self-emit", dest="self_emit", action="store_true",
                    help="emit the new pipeline's OWN geometry via sch_gd.serialize "
                         "(its wires/labels), not build_sch; runs ERC")
    args = ap.parse_args()

    suffix = "selfemit" if args.self_emit else "viabuildsch"
    outdir = _REPO / "renders" / f"sch_gd_render_{date.today():%Y%m%d}_{suffix}"
    outdir.mkdir(parents=True, exist_ok=True)
    print(f"output dir: {outdir}  (mode: {'self-emit' if args.self_emit else 'build_sch'})\n")

    for name in NAMES:
        spec_path = FIXTURES / name / "spec.json"
        if not spec_path.exists():
            print(f"{name:22} (no spec.json)")
            continue
        spec = json.loads(spec_path.read_text())
        res = run_on_spec(spec)
        out_sch = outdir / f"{name}.kicad_sch"
        erc = ""

        if args.self_emit:
            # Emit the new pipeline's OWN geometry (placement + wires + labels +
            # power) — the redesign's actual output, not build_sch's.
            from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
            try:
                serialize_to_file(res.geometry, res.parts, res.catalog, out_sch, paper="A4",
                                  driven_power_nets=res.driven_power_nets)
            except Exception as e:  # noqa: BLE001
                print(f"{name:22} serialize ERROR: {type(e).__name__}: {e}")
                continue
            e, w = _erc_counts(out_sch)
            erc = f"  ERC: {e} err / {w} warn" if e is not None else "  ERC: n/a"
        else:
            # Pin the new placement into build_sch (placement only; build_sch wires).
            circuit = pcb_writer.parse_spec(spec, strict=False)
            new_parts = [
                dataclasses.replace(p, at_mm=res.positions[p.ref][0],
                                    rotation_deg=res.positions[p.ref][1])
                if p.ref in res.positions else p
                for p in circuit.parts
            ]
            circuit = dataclasses.replace(circuit, parts=new_parts)
            try:
                build_sch(circuit, out_sch, preserve_edits=False, strict_footprints=False,
                          extra_lib_symbols=spec.get("_lib_symbols", {}),
                          honor_spec_positions=True, allow_wires_in_honor_mode=True)
            except Exception as e:  # noqa: BLE001
                print(f"{name:22} build_sch ERROR: {type(e).__name__}: {e}")
                continue

        out_png = outdir / f"{name}.png"
        r = rendering.render_schematic(out_sch, out_png, dpi=args.dpi)
        lex = res.score.lex_tuple() if res.score is not None else None
        status = out_png.name if r.get("ok") else f"{out_sch.name} (PNG failed: {r.get('reason')})"
        print(f"{name:22} lex={lex}  ->  {status}{erc}")

    print(f"\nDone. Files in {outdir}")


if __name__ == "__main__":
    main()

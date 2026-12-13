"""Run the cluster autoplacer on a hand-authored reference fixture.

Loads ``spec.json`` from a fixture directory, builds the initial
schematic, runs ``optimize_cluster_multirestart`` on every cluster,
and emits the optimized result alongside as ``autoplaced.kicad_sch``
(+ ``autoplaced.png``). Compares score + wirelength against the
user's ``hand_wired.kicad_sch`` if present.

Usage:

    python scripts/run_autoplacer_on_fixture.py <fixture_name>
    python scripts/run_autoplacer_on_fixture.py --all
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from dataclasses import replace as _replace
from pathlib import Path

from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.pcb_writer import CircuitSpec
from kicad_mcp.authoring.sch.boundary_score import score_schematic
from kicad_mcp.authoring.sch.cluster_autoplacer import (
    AutoplacerConfig,
    compute_emitted_wire_length,
    compute_hpwl,
    optimize_cluster_multirestart,
)
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch_writer import build_sch
from kicad_mcp.rendering import render_schematic


_REPO_ROOT = Path(__file__).resolve().parent.parent
_FIXTURES = (
    _REPO_ROOT / "kicad_mcp" / "tests" / "datasets" / "hand_authored_references"
)


def _emit_pro_stub(path: Path) -> None:
    if not path.exists():
        path.write_text("{}\n")


def run_one(name: str, *, max_iters: int = 1500, restarts: int = 4) -> None:
    fixture_dir = _FIXTURES / name
    spec_path = fixture_dir / "spec.json"
    if not spec_path.exists():
        raise SystemExit(f"spec not found: {spec_path}")
    spec = json.loads(spec_path.read_text())
    extra_libs = spec.get("_lib_symbols", {})

    initial_sch = fixture_dir / "initial.kicad_sch"
    out_sch = fixture_dir / "autoplaced.kicad_sch"
    out_png = fixture_dir / "autoplaced.png"

    circuit = pcb_writer.parse_spec(spec, strict=False)
    catalog = SymbolCatalog(preloaded=extra_libs)

    def emit_callback(c: CircuitSpec, path: Path) -> None:
        build_sch(
            c, path,
            preserve_edits=False, strict_footprints=False,
            extra_lib_symbols=extra_libs,
            honor_spec_positions=True,
            use_cluster_architecture=True,
            allow_wires_in_honor_mode=True,
            use_wire_keepout=True,
            avoid_pin_raking=True,
            pin_aware_decouplers=True,
            orient_decouplers=True,
            wire_decouplers_to_pins=True,
        )

    print(f"\n=== {name} ===")

    # Score the initial (placer-only) as a baseline.
    if not initial_sch.exists():
        emit_callback(circuit, initial_sch)
    # Gap-2: score proximity-aware (spec=) so the reported lex matches
    # the optimizer's now-proximity-aware acceptance objective.
    initial_score = score_schematic(initial_sch, spec=circuit, detect_net_merge=True)
    initial_drawn = compute_emitted_wire_length(initial_sch)
    initial_hpwl = compute_hpwl(circuit, catalog)
    print(
        f"  initial:    lex={initial_score.lex_tuple()}  "
        f"hpwl={initial_hpwl:.1f} mm  drawn={initial_drawn:.1f} mm"
    )

    # Run the autoplacer per cluster, sequentially.
    clusters = sorted({
        p.subsystem for p in circuit.parts
        if p.subsystem and p.subsystem != "_unassigned"
    })
    work_dir = fixture_dir / "_autoplacer_work"
    working = circuit
    for cname in clusters:
        cluster_refs = [
            p.ref for p in working.parts if p.subsystem == cname
        ]
        if len(cluster_refs) < 2:
            continue
        result = optimize_cluster_multirestart(
            cluster_name=cname,
            cluster_refs=cluster_refs,
            circuit=working,
            catalog=catalog,
            emit_callback=emit_callback,
            work_dir=work_dir / cname,
            config=AutoplacerConfig(
                max_iters=max_iters,
                stall_iters=max_iters // 5,
            ),
            n_restarts=restarts,
        )
        new_parts = []
        for p in working.parts:
            if p.ref in result.positions:
                new_parts.append(_replace(
                    p,
                    at_mm=result.positions[p.ref],
                    rotation_deg=result.rotations.get(p.ref, p.rotation_deg),
                ))
            else:
                new_parts.append(p)
        working = _replace(working, parts=new_parts)
        print(
            f"  cluster {cname!r}: {result.total_evals} evals, "
            f"{result.accepted_moves} accepts  "
            f"final_key={result.final_key}"
        )

    emit_callback(working, out_sch)
    _emit_pro_stub(fixture_dir / "autoplaced.kicad_pro")
    try:
        render_schematic(str(out_sch), str(out_png))
    except Exception as exc:
        print(f"  (render failed: {exc})", file=sys.stderr)

    final_score = score_schematic(out_sch, spec=working, detect_net_merge=True)
    final_drawn = compute_emitted_wire_length(out_sch)
    final_hpwl = compute_hpwl(working, catalog)
    print(
        f"  autoplaced: lex={final_score.lex_tuple()}  "
        f"hpwl={final_hpwl:.1f} mm  drawn={final_drawn:.1f} mm"
    )

    hand = fixture_dir / "hand_wired.kicad_sch"
    if hand.exists():
        hand_spec = json.loads(spec_path.read_text())
        # Re-extract circuit from hand-wired sch so positions reflect
        # what the user actually polished, not the spec's starter ats.
        from kicad_mcp.authoring.sch_extractor import extract_spec
        hand_extracted = extract_spec(hand)
        hand_circuit = pcb_writer.parse_spec(hand_extracted, strict=False)
        hand_score = score_schematic(hand, spec=hand_circuit, detect_net_merge=True)
        hand_drawn = compute_emitted_wire_length(hand)
        hand_hpwl = compute_hpwl(hand_circuit, catalog)
        print(
            f"  hand_wired: lex={hand_score.lex_tuple()}  "
            f"hpwl={hand_hpwl:.1f} mm  drawn={hand_drawn:.1f} mm"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("name", nargs="?")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--max-iters", type=int, default=1500)
    parser.add_argument("--restarts", type=int, default=4)
    args = parser.parse_args()
    if not args.name and not args.all:
        parser.error("name or --all required")
    if args.all:
        names = sorted(d.name for d in _FIXTURES.iterdir() if d.is_dir())
    else:
        names = [args.name]
    for n in names:
        run_one(n, max_iters=args.max_iters, restarts=args.restarts)
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Toy fixture: one cluster, one asymmetric-body IC (BQ25622) + 5 decouplers.

Reproduces the cluster_u3 dense-knot bug in isolation. See
``project_asymmetric_keepout_root_cause`` memory for diagnosis.

Run:

    python scripts/toy_asymmetric_ic.py [--label LABEL]

Produces:

    renders/toy_asymmetric_ic/<label>/toy_asymmetric_ic.kicad_sch
    renders/toy_asymmetric_ic/<label>/toy_asymmetric_ic.png
    renders/toy_asymmetric_ic/<label>/toy_asymmetric_ic.overlay.png

Default ``LABEL`` is the current date (YYYYMMDD). When iterating on a
fix, pass ``--label after-fix-1`` etc. so each render snapshot lives
in its own subdir (per CLAUDE.md's "date-stamp every render folder"
rule). Each run prints:

- The position of U1 (anchor coords from the emitted .kicad_sch).
- ``boundary_score`` lex tuple + per-kind breakdown.
- Cluster bbox dims.

The bug signature: U1 ends up at a y-coord WELL outside the sheet
area (negative or > sheet_bottom) because K30 pushes it away from
phantom-keepout collisions with C1-C5. A successful fix should keep
U1 on-page with caps tightly packed around its right-edge VBUS pin.
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from datetime import date
from pathlib import Path

from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.pcb_writer import CircuitSpec
from kicad_mcp.authoring.sch.boundary_score import (
    Tier,
    score_schematic,
)
from kicad_mcp.authoring.sch.boundary_score_overlay import (
    render_with_violation_overlay,
)
from kicad_mcp.authoring.sch.cluster_autoplacer import (
    AutoplacerConfig,
    compute_emitted_wire_length,
    compute_hpwl,
    optimize_cluster,
    optimize_cluster_multirestart,
)
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch_extractor import extract_spec
from kicad_mcp.authoring.sch_writer import build_sch
from kicad_mcp.rendering import render_schematic


_REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_bq25622_lib_block() -> dict[str, str]:
    """Borrow the BQ25622 lib_symbol block from solar_charger's source.

    Returns ``{lib_id: block_text}`` suitable for ``extra_lib_symbols``.
    Keeping the borrow narrow (one symbol) means the toy doesn't drag
    in the rest of solar_charger's per-project library.
    """
    src = _REPO_ROOT / "solar_charger" / "charger_and_usb_pd.kicad_sch"
    sc_spec = extract_spec(src)
    sc_lib = sc_spec.get("_lib_symbols", {})
    blocks = {k: v for k, v in sc_lib.items() if "BQ25622" in k}
    if not blocks:
        raise SystemExit(
            "BQ25622 lib_symbol not found in solar_charger source — "
            "toy fixture needs an asymmetric-body symbol to reproduce."
        )
    return blocks


def _toy_spec(lib_symbols: dict[str, str]) -> dict:
    """Spec for the asymmetric-IC toy.

    Two clusters so the cluster-first path is eligible (it requires
    ≥ 2 named clusters with ≥ 2 multi-part each — see
    ``cluster_placer.can_use_cluster_first``):

    - ``charger`` (8 parts): BQ25622 (U1) + 5 decoupling caps + 2 I2C
      pullups. The asymmetric-body cluster the bug lives in.
    - ``led`` (2 parts): an LED + current-limit resistor. Just enough
      to satisfy the cluster-first eligibility check; lives in a
      separate corner of the sheet so it doesn't interfere.

    Footprint set to ``QFN-20`` because the catalog has it; the
    schematic ``symbol`` field overrides anyway and uses the
    BQ25622-shape lib block from ``_lib_symbols``.
    """
    return {
        "_lib_symbols": lib_symbols,
        "parts": [
            {"ref": "U1", "value": "BQ25622",
             "symbol": "BQ25622RYKR:BQ25622RYKR",
             "footprint": "QFN-20",
             "subsystem": "charger", "sheet": "main"},
            {"ref": "C1", "value": "1uF",
             "symbol": "Device:C", "footprint": "0402",
             "subsystem": "charger", "sheet": "main"},
            {"ref": "C2", "value": "1uF",
             "symbol": "Device:C", "footprint": "0402",
             "subsystem": "charger", "sheet": "main"},
            {"ref": "C3", "value": "10uF",
             "symbol": "Device:C", "footprint": "0603",
             "subsystem": "charger", "sheet": "main"},
            {"ref": "C4", "value": "100nF",
             "symbol": "Device:C", "footprint": "0402",
             "subsystem": "charger", "sheet": "main"},
            {"ref": "C5", "value": "100nF",
             "symbol": "Device:C", "footprint": "0402",
             "subsystem": "charger", "sheet": "main"},
            {"ref": "R1", "value": "10K",
             "symbol": "Device:R", "footprint": "0402",
             "subsystem": "charger", "sheet": "main"},
            {"ref": "R2", "value": "10K",
             "symbol": "Device:R", "footprint": "0402",
             "subsystem": "charger", "sheet": "main"},
            # Second cluster — minimum 2 parts to make cluster-first
            # eligible.
            {"ref": "D1", "value": "LED",
             "symbol": "Device:LED", "footprint": "0603",
             "subsystem": "led", "sheet": "main"},
            {"ref": "R3", "value": "1K",
             "symbol": "Device:R", "footprint": "0402",
             "subsystem": "led", "sheet": "main"},
        ],
        "nets": [
            # Five caps spread across U1's power-bearing pins (VBUS,
            # PMID, SYS, REGN). Mix matches a real charger schematic
            # where each rail needs its own bypass cap.
            {"name": "VBUS",
             "nodes": [["U1", "18"], ["C1", "1"], ["C2", "1"]]},
            {"name": "PMID",
             "nodes": [["U1", "17"], ["C3", "1"]]},
            {"name": "SYS",
             "nodes": [["U1", "9"], ["C4", "1"]]},
            {"name": "REGN",
             "nodes": [["U1", "2"], ["C5", "1"]]},
            {"name": "GND", "nodes": [
                ["U1", "15"],
                ["C1", "2"], ["C2", "2"], ["C3", "2"],
                ["C4", "2"], ["C5", "2"],
            ]},
            # I2C pullups — give U1 some neighbor-resistor pressure.
            {"name": "+3V3",
             "nodes": [["R1", "1"], ["R2", "1"], ["R3", "1"]]},
            {"name": "SCL", "nodes": [["U1", "13"], ["R1", "2"]]},
            {"name": "SDA", "nodes": [["U1", "12"], ["R2", "2"]]},
            # STAT (pin 10) is open-drain: it sinks the LED current, so the
            # LED sits between R3 and STAT (Device:LED pin 1 = K, 2 = A).
            {"name": "STAT_DRV",
             "nodes": [["U1", "10"], ["D1", "1"]]},
            {"name": "LED_A",
             "nodes": [["R3", "2"], ["D1", "2"]]},
        ],
    }


def _dump_u1_position(sch_path: Path) -> None:
    """Print U1's emitted ``(at ...)`` so we can see whether it landed
    on-page or off."""
    import sexpdata
    data = sexpdata.loads(sch_path.read_text())
    for item in data:
        if not (isinstance(item, list) and item
                and getattr(item[0], "value", lambda: None)() == "symbol"):
            continue
        has_instances = any(
            isinstance(s, list) and s
            and getattr(s[0], "value", lambda: None)() == "instances"
            for s in item[1:]
        )
        if not has_instances:
            continue
        at = None
        ref = None
        for sub in item[1:]:
            if isinstance(sub, list) and sub:
                tag = getattr(sub[0], "value", lambda: None)()
                if tag == "at":
                    at = (float(sub[1]), float(sub[2]))
                elif (tag == "property" and len(sub) >= 3
                      and isinstance(sub[1], str)
                      and sub[1] == "Reference"):
                    ref = sub[2]
        if ref:
            print(f"  {ref:>4}  anchor=({at[0]:7.2f}, {at[1]:7.2f})")


def _hand_authored_spec(lib_symbols: dict[str, str]) -> dict:
    """A target "good" layout for the same circuit.

    Manually pinned positions place each decoupler at its consumer
    pin's outward direction with ~6 mm of breathing room from U1's
    body. The body sits at lib (+7.6, -5.1) → (+38.1, +25.4) relative
    to U1.anchor, so:

    - VBUS / PMID (right-side pins 17/18) → caps at U1.x + 50 mm
    - SYS / STAT (left-side pins 9-10) → caps at U1.x - 10 mm
    - REGN (left-side pin 2, near top) → cap at U1.x - 10 mm

    R1/R2 I2C pullups sit to the right with +3V3 at the top. D1/R3
    LED branch lives in a separate cluster at the upper-right corner.
    Run with ``honor_spec_positions=True`` so the placer respects
    these and we get a like-for-like render.
    """
    spec = _toy_spec(lib_symbols)
    pins: dict[str, tuple[float, float]] = {
        "U1": (100.0, 70.0),
        # VBUS (pin 18, lib 45.72, 0): right of body, top
        "C1": (158.0, 70.0),
        "C2": (158.0, 78.0),
        # PMID (pin 17, lib 45.72, -2.54): right of body, just below
        "C3": (158.0, 86.0),
        # SYS (pin 9, lib 0, -20.32): below U1.anchor
        "C4": (92.0, 91.0),
        # REGN (pin 2, lib 0, -2.54): left of body, top area
        "C5": (92.0, 73.0),
        # I2C pullups (SCL pin 13, SDA pin 12): right of body, middle
        "R1": (170.0, 78.0),
        "R2": (170.0, 86.0),
        # LED branch — separate corner
        "D1": (210.0, 60.0),
        "R3": (210.0, 68.0),
    }
    for p in spec["parts"]:
        if p["ref"] in pins:
            x, y = pins[p["ref"]]
            p["at_mm"] = [x, y]
            p["placement_hint"] = "x_hard,y_hard"
    return spec


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--label", default=date.today().strftime("%Y%m%d"),
        help="Subdirectory label under renders/toy_asymmetric_ic/. "
             "Default: today's date (YYYYMMDD).",
    )
    parser.add_argument(
        "--reference", action="store_true",
        help="Emit the hand-authored 'good' reference layout instead "
             "of the placer-driven one. Drops files under "
             "renders/toy_asymmetric_ic/<label>/reference/ for "
             "side-by-side comparison with the placer output.",
    )
    parser.add_argument(
        "--optimize", action="store_true",
        help="After the placer-driven emit, run the cluster autoplacer "
             "(hill-climb with emit+score on the 'charger' cluster) "
             "and re-emit. Drops the optimized files alongside "
             "(toy_asymmetric_ic.optimized.{kicad_sch,png,overlay.png}).",
    )
    parser.add_argument(
        "--max-iters", type=int, default=200,
        help="Max optimizer evaluations (default 200).",
    )
    parser.add_argument(
        "--stall-iters", type=int, default=40,
        help="Stop after this many iterations without an accepted "
             "move (default 40).",
    )
    parser.add_argument(
        "--restarts", type=int, default=1,
        help="Number of seed restarts. Each restart is an "
             "independent hill-climb; we keep the best. >1 helps "
             "escape local minima (default 1, single run).",
    )
    args = parser.parse_args()

    base = _REPO_ROOT / "renders" / "toy_asymmetric_ic" / args.label
    if args.reference:
        out_dir = base / "reference"
        spec = _hand_authored_spec(_load_bq25622_lib_block())
        honor = True
        cluster_arch = False
    else:
        out_dir = base
        spec = _toy_spec(_load_bq25622_lib_block())
        honor = False
        cluster_arch = True
    out_dir.mkdir(parents=True, exist_ok=True)

    sch_path = out_dir / "toy_asymmetric_ic.kicad_sch"
    png_path = out_dir / "toy_asymmetric_ic.png"
    overlay_path = out_dir / "toy_asymmetric_ic.overlay.png"

    # Use ``build_sch`` directly (not ``build_project``) so the auto-
    # split sheet planner doesn't shunt the asymmetric-body cluster
    # onto its own page (which would defeat the toy — cluster-first
    # placement needs ≥ 2 named clusters on the same sheet to engage).
    circuit = pcb_writer.parse_spec(spec, strict=False)
    build_sch(
        circuit, sch_path,
        preserve_edits=False, strict_footprints=False,
        extra_lib_symbols=spec.get("_lib_symbols", {}),
        use_cluster_architecture=cluster_arch,
        honor_spec_positions=honor,
    )

    render_schematic(str(sch_path), str(png_path))
    score = score_schematic(sch_path)
    pool = build_pool_from_sch(sch_path)
    render_with_violation_overlay(
        score, pool, png_path, overlay_path,
        tiers={Tier.LETHAL, Tier.HARD},
    )

    print(f"label    = {args.label}")
    print(f"sch_path = {sch_path}")
    print(f"png_path = {png_path}")
    print()
    print("Part positions:")
    _dump_u1_position(sch_path)
    print()
    print(f"lex_tuple = {score.lex_tuple()}")
    kinds: Counter = Counter()
    for v in score.all():
        kinds[(v.tier.name, v.kind.value)] += 1
    if kinds:
        print("Per-kind:")
        for (tier, kind), n in sorted(kinds.items()):
            print(f"  {tier:8s} {kind:36s} {n:3d}")
    else:
        print("(no violations)")

    if args.optimize and not args.reference:
        # Read the placer-emitted positions back from the .kicad_sch
        # so the optimizer starts from EXACTLY what the placer
        # produced (not the seed positions, which may have been
        # snapped / shifted by the placer's K-series).
        post_placer_circuit = _circuit_with_emitted_positions(
            circuit, sch_path,
        )
        catalog = SymbolCatalog(preloaded=spec.get("_lib_symbols", {}))
        # Run the autoplacer once per cluster, sequentially. Each
        # cluster sees the FROZEN positions of other clusters as
        # context; only its own refs may move. By-cluster ordering
        # is what the design note ("by cluster to enable a high
        # level of parallelization") set up for. Sequential today —
        # ProcessPoolExecutor.map over this loop is the natural
        # parallel speedup once emit_callback is made pickleable.
        clusters_to_optimize: list[str] = sorted({
            p.subsystem for p in post_placer_circuit.parts
            if p.subsystem and p.subsystem != "_unassigned"
        })
        print()
        initial_drawn = compute_emitted_wire_length(sch_path)
        print(f"  initial: lex={score.lex_tuple()}  drawn={initial_drawn:.1f} mm")
        print(f"  clusters to optimize: {clusters_to_optimize}")

        work_dir = out_dir / "optimizer_work"
        extra_libs = spec.get("_lib_symbols", {})

        def emit_callback(c: CircuitSpec, path: Path) -> None:
            # IMPORTANT: identical flags to the placer's initial emit
            # so the score the optimizer sees == the score the user
            # sees at the same positions. ``honor_spec_positions=True``
            # tells the placer to use the at_mm in the spec verbatim
            # (no FR / K-series re-run); ``use_cluster_architecture``
            # stays True so cluster bboxes / labels / ports are
            # generated the same way as the baseline. Mismatching
            # either flag is the predictive-divergence trap that
            # made cluster_optimizer's Seam E2 fail twice.
            #
            # ``allow_wires_in_honor_mode=True`` reverses the default
            # round-trip-safety policy that forces every 2-node net
            # to label when honor_spec_positions is on. The autoplacer
            # is the FINAL emit (not an extract → re-emit cycle), so
            # the round-trip concern doesn't apply; real wires for
            # short clean nets are more legible than labeled stubs.
            build_sch(
                c, path,
                preserve_edits=False, strict_footprints=False,
                extra_lib_symbols=extra_libs,
                use_cluster_architecture=True,
                honor_spec_positions=True,
                allow_wires_in_honor_mode=True,
                use_wire_keepout=True,
            )

        from dataclasses import replace as _replace
        # Working circuit accumulates each cluster's optimized
        # positions so the next cluster sees the latest layout. By
        # cluster ordering preserves the autorouter discipline:
        # cluster B's accept gate scores the schematic with cluster
        # A's already-improved positions in place.
        working_circuit = post_placer_circuit
        last_result = None
        for cname in clusters_to_optimize:
            cluster_refs = [
                p.ref for p in working_circuit.parts
                if p.subsystem == cname
            ]
            if len(cluster_refs) < 2:
                # 1-part "clusters" have nothing to optimize.
                continue
            print()
            print(f"Optimizing cluster {cname!r} ({len(cluster_refs)} parts)…")
            result = optimize_cluster_multirestart(
                cluster_name=cname,
                cluster_refs=cluster_refs,
                circuit=working_circuit,
                catalog=catalog,
                emit_callback=emit_callback,
                work_dir=work_dir / cname,
                config=AutoplacerConfig(
                    max_iters=args.max_iters,
                    stall_iters=args.stall_iters,
                ),
                n_restarts=args.restarts,
            )
            print(f"  evals={result.total_evals}  accepted={result.accepted_moves}")
            print(f"  initial_key = {result.initial_key}")
            print(f"  final_key   = {result.final_key}")
            last_result = result
            # Commit this cluster's new positions into working_circuit
            # for the next cluster's optimization.
            new_parts = []
            for p in working_circuit.parts:
                if p.ref in result.positions:
                    new_parts.append(_replace(
                        p,
                        at_mm=result.positions[p.ref],
                        rotation_deg=result.rotations.get(
                            p.ref, p.rotation_deg,
                        ),
                    ))
                else:
                    new_parts.append(p)
            working_circuit = _replace(working_circuit, parts=new_parts)

        opt_circuit = working_circuit
        result = last_result

        opt_sch = out_dir / "toy_asymmetric_ic.optimized.kicad_sch"
        opt_png = out_dir / "toy_asymmetric_ic.optimized.png"
        opt_overlay = out_dir / "toy_asymmetric_ic.optimized.overlay.png"
        emit_callback(opt_circuit, opt_sch)
        render_schematic(str(opt_sch), str(opt_png))
        opt_score = score_schematic(opt_sch)
        opt_pool = build_pool_from_sch(opt_sch)
        render_with_violation_overlay(
            opt_score, opt_pool, opt_png, opt_overlay,
            tiers={Tier.LETHAL, Tier.HARD},
        )
        opt_drawn = compute_emitted_wire_length(opt_sch)
        print()
        print(f"Optimized: lex={opt_score.lex_tuple()}  "
              f"drawn={opt_drawn:.1f} mm  png={opt_png}")

    return 0


def _circuit_with_emitted_positions(
    base_circuit: CircuitSpec, sch_path: Path,
) -> CircuitSpec:
    """Read part anchors out of the emitted ``.kicad_sch`` and project
    them onto a copy of ``base_circuit``.

    The placer's ``at_mm`` values are post-snap / post-K-series — what
    the user actually sees. The optimizer should hill-climb from
    there, not from whatever the spec's pre-placement seed contained.
    """
    import sexpdata
    from dataclasses import replace
    raw = sexpdata.loads(sch_path.read_text())
    emitted: dict[str, tuple[float, float, float]] = {}
    for item in raw:
        if not (isinstance(item, list) and item
                and getattr(item[0], "value", lambda: None)() == "symbol"):
            continue
        has_instances = any(
            isinstance(s, list) and s
            and getattr(s[0], "value", lambda: None)() == "instances"
            for s in item[1:]
        )
        if not has_instances:
            continue
        at = None
        ref = None
        for sub in item[1:]:
            if isinstance(sub, list) and sub:
                tag = getattr(sub[0], "value", lambda: None)()
                if tag == "at":
                    at = (
                        float(sub[1]), float(sub[2]),
                        float(sub[3]) if len(sub) > 3 else 0.0,
                    )
                elif (tag == "property" and len(sub) >= 3
                      and isinstance(sub[1], str)
                      and sub[1] == "Reference"):
                    ref = sub[2]
        if ref and at:
            emitted[ref] = at
    new_parts = []
    for p in base_circuit.parts:
        if p.ref in emitted:
            x, y, rot = emitted[p.ref]
            new_parts.append(replace(p, at_mm=(x, y), rotation_deg=rot))
        else:
            new_parts.append(p)
    return replace(base_circuit, parts=new_parts)


if __name__ == "__main__":
    sys.exit(main())

"""Within-cluster wire-length minimization corpus.

Measures placement-quality HPWL (half-perimeter wirelength) on
multi-cluster fixtures under two build modes:

  - ``honor`` — ``honor_spec_positions=True``; layout locked to the
    spec's ``at_mm``. The spec deliberately pre-seeds parts in a
    scrambled order so this baseline is intentionally bad.
  - ``cluster_arch`` — ``honor_spec_positions=False`` +
    ``use_cluster_architecture=True``; the placer probes each cluster
    and packs it. This is the "current production" build for
    cluster-arch.

**Why HPWL and not drawn-wire length.** The trace solver routinely
falls back to per-pin labels on dense clusters, producing zero drawn
wires. We want a metric that measures *placement quality* independent
of what the emitter chose to draw — so we compute HPWL ourselves over
the placed pin positions. HPWL = sum over each net of
``(max_x - min_x) + (max_y - min_y)`` over the net's pin positions —
the standard placement objective: it's a lower bound on Manhattan
routing length and is what every modern placer optimizes.

For each fixture we report HPWL per cluster + total. Cross-cluster
nets are excluded — they're labels by construction in cluster-arch
and don't count toward within-cluster wire complexity. Power nets
(power_symbol-emitted) are also excluded.

The test currently asserts only loose ceilings so it documents the
**current baseline** before the cluster_optimizer is re-coupled to
the cluster-arch path (Seam E2). Once re-coupling lands and the
optimizer runs in-line with cluster_arch, this test is the
regression-tracker — tighten ceilings as the optimizer improves
things.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

import pytest

from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.sch_extractor import extract_spec
from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch.power_symbols import power_symbol_for
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog

from .util.fixture_pool import build_and_pool


_FIXTURE_DIR = Path(__file__).parent / "datasets" / "wire_length_min"


def _collect_placed_parts(
    sheet_paths: list[Path],
) -> tuple[dict[str, object], SymbolCatalog]:
    """Walk every sheet, merge into one ``{ref: PartSpec}`` map.

    The auto-split planner can fragment a fixture's parts across
    multiple sub-sheets; we want HPWL across the fixture as a whole,
    so we collect refs from every sheet that has them.
    """
    merged_refs: dict[str, object] = {}
    catalog: SymbolCatalog | None = None
    for sheet in sheet_paths:
        placed_spec = extract_spec(sheet)
        if catalog is None:
            catalog = SymbolCatalog(
                preloaded=placed_spec.get("_lib_symbols", {}),
            )
        circuit = pcb_writer.parse_spec(placed_spec, strict=False)
        for p in circuit.parts:
            merged_refs[p.ref] = p
    assert catalog is not None
    return merged_refs, catalog


def _hpwl_per_cluster(
    sheet_paths: list[Path],
    spec_nets: list[dict],
    spec_subsystems: dict[str, str],
) -> dict[str, float]:
    """Compute total HPWL per cluster from the placed sheets.

    ``spec_nets`` is the ``nets`` list from the original spec.json (the
    extractor strips back to wires/labels, so we drive net-membership
    from the spec rather than the parsed sch).

    Returns ``{cluster_name: total_hpwl_mm}``. Cross-cluster nets
    (pins span >1 cluster) and power-symbol nets are excluded.
    """
    placed_by_ref, catalog = _collect_placed_parts(sheet_paths)
    per_cluster: dict[str, float] = defaultdict(float)
    for net in spec_nets:
        net_name = net["name"]
        if power_symbol_for(net_name):
            continue
        clusters = {
            spec_subsystems.get(ref) for ref, _pad in net["nodes"]
        }
        clusters.discard(None)
        clusters.discard("")
        if len(clusters) != 1:
            continue
        cluster_name = next(iter(clusters))
        xs: list[float] = []
        ys: list[float] = []
        for ref, pad in net["nodes"]:
            part = placed_by_ref.get(ref)
            if part is None:
                continue
            try:
                x, y = pin_world_position(part, pad, catalog)
            except Exception:
                continue
            xs.append(x)
            ys.append(y)
        if len(xs) < 2:
            continue
        hpwl = (max(xs) - min(xs)) + (max(ys) - min(ys))
        per_cluster[cluster_name] += hpwl
    return dict(per_cluster)


def _all_sheet_paths(root_sch: Path) -> list[Path]:
    """Return root + every sibling .kicad_sch (auto-split sub-sheets)."""
    return sorted(root_sch.parent.glob("*.kicad_sch"))


# Baselines measured 2026-05-19 PM, ceilings = baseline × 1.20.
#
# Format: (fixture_stem, honor_baseline_mm, cluster_arch_baseline_mm).
# Ceilings applied in the test = baseline × 1.20. **The right direction
# of change is DOWN** for both columns; cluster_arch column tightening
# tracks Seam E2 (cluster_optimizer coupling to use_cluster_architecture).
#
# ⚠ F1 currently *regresses* under cluster_arch (101.6 → 193.0,
# +91 mm). The scrambled spec is actually shorter than the auto-
# placed result — the cluster_placer's shelf-pack puts the chain in
# vertical rows for these tiny clusters, inflating HPWL. Documented
# as a finding the optimizer-coupling work needs to fix.
_FIXTURES: tuple[tuple[str, float, float], ...] = (
    # (fixture_stem,             honor_baseline,  cluster_arch_baseline)
    ("F1_two_chain_clusters",    101.6,           193.0),
    ("F2_star_two_clusters",     416.6,           223.5),
    ("F3_pin_order_bus",         375.9,           320.0),
    ("F4_cross_cluster_signal",   80.0,            44.4),
)

_CEILING_SLACK = 1.20


@pytest.fixture(scope="module")
def out_root(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("wire_length_min")


@pytest.mark.parametrize("fixture,honor_baseline,cluster_baseline", _FIXTURES)
def test_within_cluster_hpwl(
    fixture: str, honor_baseline: float, cluster_baseline: float, out_root: Path,
) -> None:
    honor_ceiling = honor_baseline * _CEILING_SLACK
    cluster_ceiling = cluster_baseline * _CEILING_SLACK
    spec_path = _FIXTURE_DIR / f"{fixture}.spec.json"
    assert spec_path.exists(), f"missing fixture: {spec_path}"
    spec = json.loads(spec_path.read_text())
    spec_subsystems = {
        p["ref"]: p.get("subsystem", "")
        for p in spec["parts"]
    }

    honor_dir = out_root / f"{fixture}_honor"
    honor_sch, _pool = build_and_pool(
        spec_path, project_name=fixture, out_dir=honor_dir,
        honor_spec_positions=True, use_cluster_architecture=False,
    )
    honor_hpwl = _hpwl_per_cluster(
        _all_sheet_paths(honor_sch), spec["nets"], spec_subsystems,
    )
    honor_total = sum(honor_hpwl.values())

    cluster_dir = out_root / f"{fixture}_cluster"
    cluster_sch, _pool = build_and_pool(
        spec_path, project_name=fixture, out_dir=cluster_dir,
        honor_spec_positions=False, use_cluster_architecture=True,
    )
    cluster_hpwl = _hpwl_per_cluster(
        _all_sheet_paths(cluster_sch), spec["nets"], spec_subsystems,
    )
    cluster_total = sum(cluster_hpwl.values())

    print(
        f"\n[{fixture}]\n"
        f"  honor:        total={honor_total:6.1f}mm  "
        f"(baseline {honor_baseline}, ceiling {honor_ceiling:.1f})  "
        f"per-cluster={honor_hpwl}\n"
        f"  cluster_arch: total={cluster_total:6.1f}mm  "
        f"(baseline {cluster_baseline}, ceiling {cluster_ceiling:.1f})  "
        f"per-cluster={cluster_hpwl}\n"
        f"  delta:        {(cluster_total - honor_total):+.1f}mm "
        f"({'WORSE' if cluster_total > honor_total else 'better'} "
        f"than scrambled honor-spec)"
    )

    assert honor_total <= honor_ceiling, (
        f"{fixture}: honor-spec HPWL {honor_total:.1f}mm exceeds "
        f"ceiling {honor_ceiling}mm. Baseline regressed."
    )
    assert cluster_total <= cluster_ceiling, (
        f"{fixture}: cluster_arch HPWL {cluster_total:.1f}mm exceeds "
        f"ceiling {cluster_ceiling}mm. Auto-placement regressed."
    )

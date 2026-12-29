"""Build a fixture spec into a .kicad_sch + ObstaclePool for audit.

Single shared entry point for every ``test_audit_<concern>.py`` module
in the toy-fixture corpus. Wraps:

  spec.json → build_project → (optional render to PNG) → build_pool_from_sch

so a test file just calls :func:`build_and_pool` and asserts on the
pool. See ``design/phase_4_toy_test_fixtures_scope.md`` for context.

**Frozen since SR-1732.** The toys were built by the legacy schematic writer (it pinned every
part at its spec ``at_mm`` through ``honor_spec_positions`` and drove the legacy-only knobs
these audits measure). SR-1732 deletes that writer, so its output for every (spec, knobs,
project name) combination the suite uses was generated ONCE and committed under
``tests/fixtures/frozen_legacy/<key>/`` with a ``manifest.json`` saying what made it. The
helpers now copy those files instead of building. The key hashes the spec's CONTENT, so an
edited spec has no frozen build and fails loudly rather than auditing stale geometry: these
fixtures can no longer be regenerated (the writer is gone), only replaced by hand-authored
``.kicad_sch`` files.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import warnings
from pathlib import Path
from typing import Optional

from kicad_mcp.authoring.sch.obstacle_pool import ObstaclePool
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch


FROZEN_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "frozen_legacy"
_TESTS_ROOT = Path(__file__).resolve().parents[1]


def _frozen_key(kind: str, spec_path: Path, project_name: str, knobs: dict) -> tuple[str, dict]:
    """The frozen build's directory name and its manifest (SR-1732)."""
    spec_path = Path(spec_path).resolve()
    try:
        rel = spec_path.relative_to(_TESTS_ROOT).as_posix()
    except ValueError:
        rel = spec_path.name
    manifest = {
        "kind": kind,
        "spec": rel,
        "spec_sha256": hashlib.sha256(spec_path.read_bytes()).hexdigest(),
        "project_name": project_name,
        "knobs": dict(sorted(knobs.items())),
    }
    key = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()[:16]
    return key, manifest


def _load_frozen(kind: str, spec_path, project_name: str, knobs: dict, out_dir: Path) -> None:
    """Copy the frozen build into ``out_dir``. They were recorded with the legacy writer
    (``FIXTURE_POOL_FREEZE=1``, commit 586c8313 of SR-1732) just before it was deleted."""
    key, manifest = _frozen_key(kind, spec_path, project_name, knobs)
    store = FROZEN_ROOT / key
    if not store.is_dir():
        raise FileNotFoundError(
            f"no frozen legacy build for {manifest} (looked for {store}). The legacy "
            "writer that made these fixtures was deleted in SR-1732, so a changed spec or "
            "knob set cannot be rebuilt — replace the fixture with a hand-authored "
            ".kicad_sch instead.")
    for f in sorted(store.iterdir()):
        if f.name != "manifest.json":
            shutil.copy2(f, out_dir / f.name)


def build_and_pool(
    spec_path: Path | str,
    *,
    project_name: str,
    out_dir: Path,
    use_trace_solver: bool = True,
    honor_spec_positions: bool = True,
    strict_footprints: bool = False,
    direction_aware_labels: bool = True,
    use_bus_recognition: bool = True,
    use_keepout_aware_power_placement: bool = True,
    use_trace_optimizer: bool = False,
    use_cluster_local_routing: bool = False,
    use_iterative_emit_refinement: bool = False,
    use_cluster_architecture: Optional[bool] = None,
    render_to: Optional[Path] = None,
    dpi: int = 200,
) -> tuple[Path, ObstaclePool]:
    """Build the fixture, optionally render PNG, return ``(sch_path, pool)``.

    ``honor_spec_positions`` defaults to ``True`` so toy fixtures that
    pin ``at_mm`` get a deterministic layout (test FR placement
    separately under ``test_audit_placement`` once that suite lands).

    Rendering is best-effort: if ``kicad-cli`` or ``pdftoppm`` aren't
    installed, the test still produces the pool + assertions but a
    warning explains why the PNG is missing.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    # The env-var override that flipped the cluster-architecture flag corpus-wide is part of
    # the key, so a frozen build records which way it was made.
    if use_cluster_architecture is None:
        use_cluster_architecture = os.environ.get("KICAD_MCP_CLUSTER_ARCHITECTURE") == "1"
    knobs = {
        "use_trace_solver": use_trace_solver,
        "honor_spec_positions": honor_spec_positions,
        "strict_footprints": strict_footprints,
        "direction_aware_labels": direction_aware_labels,
        "use_bus_recognition": use_bus_recognition,
        "use_keepout_aware_power_placement": use_keepout_aware_power_placement,
        "use_trace_optimizer": use_trace_optimizer,
        "use_cluster_local_routing": use_cluster_local_routing,
        "use_iterative_emit_refinement": use_iterative_emit_refinement,
        "use_cluster_architecture": use_cluster_architecture}
    _load_frozen("single", spec_path, project_name, knobs, out_dir)
    sch_path = out_dir / f"{project_name}.kicad_sch"

    if render_to is not None:
        _render_or_warn(sch_path, render_to, dpi=dpi)

    pool = build_pool_from_sch(sch_path)
    return sch_path, pool


def build_sch_gd_and_pool(
    spec_path: Path | str,
    *,
    project_name: str,
    out_dir: Path,
    render_to: Path | None = None,
    dpi: int = 200,
) -> tuple[Path, ObstaclePool]:
    """Build ``spec_path`` with TODAY's schematic engine and return ``(sch_path, pool)``.

    For audits of the obstacle-pool PARSER rather than of the legacy writer (SR-2277): any
    engine's ``.kicad_sch`` exercises :func:`build_pool_from_sch`, so these build live
    through ``build_project`` instead of needing a frozen legacy build that was never
    recorded. ``strict_footprints=False`` because the toy specs pair symbols with
    placeholder footprints; the build itself must still come back ``ok``.
    """
    from kicad_mcp.authoring.project_builder import build_project

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    spec = json.loads(Path(spec_path).read_text())
    # #877: the toy specs pair symbols with placeholder footprints, so a wired pin may
    # have no pad; #693 refuses that only under strict_net_merge, which this audit of
    # the schematic obstacle pool does not need.
    res = build_project(spec, out_dir, project_name=project_name, strict_footprints=False,
                        strict_net_merge=False)
    if not res.get("ok"):
        msg = f"build_project refused {Path(spec_path).name}: {res}"
        raise AssertionError(msg)
    # strict_net_merge=False also lets a short or an open through with ok=True, so check
    # those here: only a node with no pad is allowed.
    partition = res.get("netlist_partition") or {}
    lethal = (res.get("lethal_net_merge") or {}).get("total") or 0
    if partition.get("merged") or partition.get("split") or lethal:
        msg = (f"{Path(spec_path).name} built with a merged or split net: "
               f"merged={partition.get('merged')} split={partition.get('split')} "
               f"lethal_net_merge={lethal}")
        raise AssertionError(msg)
    sch_path = out_dir / f"{project_name}.kicad_sch"
    if render_to is not None:
        _render_or_warn(sch_path, render_to, dpi=dpi)
    return sch_path, build_pool_from_sch(sch_path)


def build_and_pool_multi(
    spec_path: Path | str,
    *,
    project_name: str,
    out_dir: Path,
    use_trace_solver: bool = True,
    honor_spec_positions: bool = True,
    strict_footprints: bool = False,
    direction_aware_labels: bool = True,
    use_bus_recognition: bool = True,
    use_keepout_aware_power_placement: bool = True,
    use_trace_optimizer: bool = False,
    render_to_dir: Optional[Path] = None,
    dpi: int = 200,
) -> tuple[Path, dict[str, ObstaclePool]]:
    """Multi-sheet sibling of :func:`build_and_pool`.

    Returns ``(root_sch_path, {sheet_name: ObstaclePool})``. The dict
    has one entry per sub-sheet keyed by the sheet's spec name. The
    root schematic is not pooled here (its content is just
    ``(sheet …)`` boxes + sheet-pin declarations — the per-sub-sheet
    pools carry the audit-relevant obstacles).

    For flat specs (no ``sheet`` field on any part), the dict has a
    single ``"root"`` entry pointing at the root sheet's pool — keeps
    the caller signature uniform.

    See ``design/phase_4_suite_e_cross_sheet_scope.md`` for context.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    knobs = {
        "use_trace_solver": use_trace_solver,
        "honor_spec_positions": honor_spec_positions,
        "strict_footprints": strict_footprints,
        "direction_aware_labels": direction_aware_labels,
        "use_bus_recognition": use_bus_recognition,
        "use_keepout_aware_power_placement": use_keepout_aware_power_placement,
        "use_trace_optimizer": use_trace_optimizer,
        "use_cluster_architecture": os.environ.get("KICAD_MCP_CLUSTER_ARCHITECTURE") == "1"}
    _load_frozen("multi", spec_path, project_name, knobs, out_dir)
    root_sch = out_dir / f"{project_name}.kicad_sch"
    # the sub-sheets are every other schematic the frozen build holds, named by sheet
    sub_sheets = [{"name": _sheet_name(f), "path": str(f)}
                  for f in sorted(out_dir.glob("*.kicad_sch")) if f != root_sch]
    pools: dict[str, ObstaclePool] = {}
    if sub_sheets:
        for sub in sub_sheets:
            sub_path = Path(sub["path"])
            pools[sub["name"]] = build_pool_from_sch(sub_path)
            if render_to_dir is not None:
                png = Path(render_to_dir) / f"{sub['name']}.png"
                _render_or_warn(sub_path, png, dpi=dpi)
    else:
        pools["root"] = build_pool_from_sch(root_sch)
        if render_to_dir is not None:
            png = Path(render_to_dir) / "root.png"
            _render_or_warn(root_sch, png, dpi=dpi)
    return root_sch, pools


def _sheet_name(sub_sch: Path) -> str:
    """The hierarchy writes each sub-sheet as ``<sheet name>.kicad_sch`` (hierarchy.py)."""
    return sub_sch.stem


def _render_or_warn(sch_path: Path, png_path: Path, *, dpi: int) -> None:
    """Render ``sch_path`` → ``png_path``; emit a warning on tooling gaps."""
    png_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        from kicad_mcp.rendering import render_schematic
    except Exception as exc:
        warnings.warn(f"render skipped (import error): {exc}")
        return
    res = render_schematic(sch_path, png_path, dpi=dpi)
    if not res.get("ok"):
        warnings.warn(
            f"render skipped for {sch_path.name}: {res.get('reason')} "
            "— install kicad-cli + pdftoppm to capture review PNGs."
        )

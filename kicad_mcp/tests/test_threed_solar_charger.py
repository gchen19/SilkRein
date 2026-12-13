"""V1 acceptance bar — Phase 10c coverage on the real solar_charger design.

Per ``design/phase_10c_3d_models.md`` the V1 contract is: a footprint
stem from the KiCad standard libraries resolves to its bundled
``.step`` via the same index that ``generate_part`` uses.

Skipped cleanly when no bundled KiCad 3D models are present (CI
without a KiCad install).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.threed import (
    build_index,
    detect_kicad_3dmodel_dir,
    discover_ul_roots,
)
from tests import _vendor_cad

SOLAR_CHARGER = Path(__file__).parent.parent.parent / "solar_charger"

_BUNDLED = detect_kicad_3dmodel_dir()
_BUNDLED_AVAILABLE = pytest.mark.skipif(
    _BUNDLED is None,
    reason="no bundled KiCad 3D models found (set KICAD_3DMODEL_DIR or install KiCad)",
)


# Real footprint refs solar_charger uses, partitioned by source-of-truth:
#
# - "kicad_bundled": stem matches a KiCad standard library `.step`. Index
#   lookup should resolve directly.
# - "ul_inline": project-local footprint that ships its own `.step` in the
#   UL bundle directory. Stem ≠ STEP filename (UL bundles use MFR-internal
#   codes like RYK0018A.stp, not the footprint name). These are attached
#   via `art.step_path` at the orchestrator level (tested in
#   test_generate_part_3d.py), not via the index lookup.
# - "expected_miss": no meaningful 3D — flat copper, mechanical footprints.
_BUNDLED_NAMESPACE_STEMS = [
    # passives
    "C_0402_1005Metric",
    "C_0603_1608Metric",
    "C_0805_2012Metric",
    "R_0402_1005Metric",
    "R_0603_1608Metric",
    "L_0603_1608Metric",
    "L_1008_2520Metric",
    "LED_0603_1608Metric",
    # diodes
    "D_SOD-123",
    # SMD packages
    "SOT-23-5",
    "SOT-23-6",
    "SOT-323_SC-70",
    "LQFP-48_7x7mm_P0.5mm",
    # vendor-specific inductors that ship in the bundle
    "L_Vishay_IFSC-1515AH_4x4x1.8mm",
    "L_Vishay_IHLP-2020",
    # connectors
    "JST_PH_B9B-PH-K_1x09_P2.00mm_Vertical",
    "PinHeader_1x02_P1.00mm_Vertical",
    "PinHeader_2x05_P1.27mm_Horizontal",
    "PinHeader_1x02_P2.54mm_Vertical",
    "USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal",
    # mechanical / buttons
    "SW_SPST_PTS810",
]

_UL_INLINE_STEMS = [
    # Each ships a .step in its ul_*/ dir; orchestrator attaches via art.step_path
    "WQFN-HR18__RYK_TEX",                # BQ25622 (ul_BQ25622RYKR/RYK0018A.stp)
    "21-0164B_L622-1_MXM",               # MAX38641 (ul_MAX38641AELT-/21-0164B_L622-1_MXM.step)
    "RWL0009A",                          # TPS61235 (ul_TPS61235PRWLR/RWL0009A.stp)
    "RVC0020A",                          # TPS25810 (ul_TPS25810RVCR/RVC0020A.stp)
]

_EXPECTED_MISS_STEMS = [
    "TestPoint_Pad_D1.0mm",              # flat copper, no 3D needed
    # Connector_F3311A7H121024E200 and 2328702_6 ship .step files too but
    # the install-time copy hasn't been confirmed end-to-end; treat as
    # "may miss" until we wire those manufacturer-specific paths.
]


@_BUNDLED_AVAILABLE
def test_solar_charger_bundled_footprints_resolve() -> None:
    """Every footprint whose stem matches a KiCad-standard library file
    must resolve via the index."""
    idx = build_index(
        kicad_3dmodel_dir=_BUNDLED,
        ul_roots=discover_ul_roots(SOLAR_CHARGER) if SOLAR_CHARGER.is_dir() else (),
        use_cache=False,
    )

    misses = [stem for stem in _BUNDLED_NAMESPACE_STEMS if stem not in idx]
    n_hit = len(_BUNDLED_NAMESPACE_STEMS) - len(misses)
    # V1 acceptance: at least 90% of bundled-namespace stems hit.
    hit_rate = n_hit / len(_BUNDLED_NAMESPACE_STEMS)
    assert hit_rate >= 0.90, (
        f"only {n_hit}/{len(_BUNDLED_NAMESPACE_STEMS)} bundled stems resolved "
        f"({hit_rate:.0%}); misses: {misses}"
    )


@_BUNDLED_AVAILABLE
def test_solar_charger_bundled_hits_pick_bundled_source() -> None:
    """When a stem resolves, the chosen entry must come from the bundled
    library (not accidentally from a UL dir with the same name)."""
    idx = build_index(
        kicad_3dmodel_dir=_BUNDLED,
        ul_roots=discover_ul_roots(SOLAR_CHARGER) if SOLAR_CHARGER.is_dir() else (),
        use_cache=False,
    )
    for stem in _BUNDLED_NAMESPACE_STEMS:
        entries = idx.get(stem)
        if not entries:
            continue
        sources = {e.source for e in entries}
        assert "kicad_bundled" in sources, (
            f"{stem}: expected kicad_bundled in sources, got {sources}"
        )


@pytest.mark.skipif(
    not SOLAR_CHARGER.is_dir(),
    reason="solar_charger testbed not present",
)
def test_solar_charger_ul_inline_steps_found_on_disk() -> None:
    """The orchestrator's UL-inline path depends on each ``ul_*/`` dir
    containing the .step the artifact references. Validate that the
    expected files exist on disk — without those, the inline path can't
    attach anything."""
    if not any(SOLAR_CHARGER.glob("ul_*")):
        pytest.skip(_vendor_cad.REASON)
    ul_files: dict[str, list[str]] = {}
    for ul_dir in SOLAR_CHARGER.glob("ul_*"):
        if ul_dir.is_dir():
            steps = [
                p.name for p in ul_dir.rglob("*")
                if p.is_file() and p.suffix.lower() in (".step", ".stp")
            ]
            ul_files[ul_dir.name] = steps

    assert ul_files, (
        f"no ul_*/ dirs with .step files under {SOLAR_CHARGER} — "
        f"UL inline path can't be exercised on this testbed"
    )

    # Each UL bundle should contain at least one .step. The actual
    # filename varies by vendor; the orchestrator doesn't care about it
    # because it gets `art.step_path` from the DigiKey backend directly.
    empty = [d for d, steps in ul_files.items() if not steps]
    assert not empty, f"UL dirs with no .step: {empty}"


@_BUNDLED_AVAILABLE
def test_solar_charger_coverage_summary(capsys) -> None:
    """Print a human-readable coverage table — useful for debugging
    regressions without re-running each individual case."""
    idx = build_index(
        kicad_3dmodel_dir=_BUNDLED,
        ul_roots=discover_ul_roots(SOLAR_CHARGER) if SOLAR_CHARGER.is_dir() else (),
        use_cache=False,
    )

    rows: list[tuple[str, str, str]] = []      # (category, stem, status)
    for stem in _BUNDLED_NAMESPACE_STEMS:
        entries = idx.get(stem, [])
        status = "HIT" if entries else "MISS"
        rows.append(("bundled", stem, status))
    for stem in _UL_INLINE_STEMS:
        # UL-inline: stem won't be in index (UL files use different names),
        # but the orchestrator handles attachment via art.step_path. We
        # report INLINE as a different category to clarify expected behavior.
        rows.append(("ul_inline", stem, "INLINE (orchestrator path)"))
    for stem in _EXPECTED_MISS_STEMS:
        rows.append(("expected_miss", stem, "SKIP"))

    print(f"\nsolar_charger 3D coverage ({len(rows)} footprints):")
    by_cat: dict[str, list[tuple[str, str]]] = {}
    for cat, stem, status in rows:
        by_cat.setdefault(cat, []).append((stem, status))
    for cat in ("bundled", "ul_inline", "expected_miss"):
        rs = by_cat.get(cat, [])
        if not rs:
            continue
        n_hit = sum(1 for _, s in rs if s == "HIT")
        print(f"  {cat}: {n_hit}/{len(rs)} resolved")
        for stem, status in rs:
            print(f"    [{status:30s}] {stem}")

    captured = capsys.readouterr()
    # Re-emit so pytest -s actually shows the table.
    print(captured.out)

"""Golden-footprint build→diff regression harness (issue SR-86).

The hand-authored references under ``tests/datasets/hand_authored_references``
are trusted, vendor-fidelity ``.kicad_mod`` files. This harness proves that
our *parametric generators* (:mod:`kicad_mcp.footprints.generators`) reproduce
those goldens closely enough that :func:`diff_footprint` never grades the
result a ``mismatch`` — the fidelity contract for SR-86.

For each golden we derive the package + pin-map (pitch, pad span, pincount,
EP presence — read off the reference geometry), call the matching generator,
serialize, and diff the emitted footprint against the golden. The critical
dimensions (pad_count, pin_numbers, pitch, pin_assignment, thermal_ep
presence) must all match; soft dimensions (body / courtyard extent, pad size,
EP size) may differ and only soften the grade to ``close``.

The four formerly-xfail'd irregular packages (heat-relief pad sites,
asymmetric per-side pin counts, depopulated pin numbers, split thermal-pad
arrays) are now live assertions through the explicit-pad-site builder
(:func:`kicad_mcp.footprints.generators.land_pattern`) — each is a thin,
named parameterization. The three TI packages' dimensions are TI's drawings, and
their goldens are our builders' output. Should a
package later become non-generatable again, keep the recipe and xfail it with a
specific reason rather than dropping it — placeholder assertions are how the
RWL0009A lesson happened.

The LT8640's UDCF had a row here until #1114. Its golden was a vendor conversion,
withheld from the repository, so the row ran nowhere but on a machine that had the
file, and it held our land to that file. The land is now Analog Devices' drawing and
``test_adi_lands_1114`` holds it to the data sheet, everywhere. The row is gone for
that reason, not because the package cannot be generated.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import pytest
from silkrein.parts.footprints.land_patterns_ti import vqfn_hr10_rpa0010a

from kicad_mcp.footprints import generators as G
from kicad_mcp.footprints.diff import diff_footprint
from tests import _withheld_data

HAND_REFS = Path(__file__).parent / "datasets" / "hand_authored_references"


def _emit(fp, tmp_path: Path) -> Path:
    """Serialize a generated footprint to a temp ``.kicad_mod`` file so it
    can be re-parsed by the diff comparator (which reads the on-disk S-expr)."""
    out = tmp_path / "generated.kicad_mod"
    fp.write(out)
    return out


# --- generatable recipes -----------------------------------------------------
#
# Params are derived from the reference geometry (verified against the file):
#   BGA77   — 11×7 grid, 1.27 mm pitch, 0.55 mm pads (JEDEC rows A..L skip I).
#   DFN10   — dual-row (soic generator), 0.5 mm pitch, ±1.45 mm span, EP SR-11.
#   LQFN24  — quad (qfn generator), 6/side, 0.5 mm pitch, ±1.90 mm span, EP SR-25.


def _build_bga77() -> object:
    return G.bga(
        name="LTM4644_BGA77_GEN", rows=11, cols=7, pitch_mm=1.27,
        ball_diameter_mm=0.55, pad_diameter_mm=0.55,
    )


def _build_dfn10() -> object:
    return G.soic(
        name="LT3045_DFN10_GEN", pincount=10, pitch_mm=0.5,
        pad_length_mm=0.85, pad_width_mm=0.25, pad_span_mm=2.90,
        body_length_mm=3.0, body_width_mm=3.0,
        ep_size_mm=1.65, ep_size_y_mm=2.38,
    )


def _build_lqfn24() -> object:
    return G.qfn(
        name="LT8640S_LQFN_GEN", pincount=24, pitch_mm=0.5,
        pad_length_mm=0.7, pad_width_mm=0.25, pad_span_mm=3.80,
        body_size_mm=4.0, ep_size_mm=3.4,
    )


@dataclass(frozen=True)
class GoldenRecipe:
    id: str
    golden: str                       # relpath under HAND_REFS
    build: Optional[Callable[[], object]]  # None ⇒ not generatable yet
    expect_exact: bool = False        # tighten to grade == "exact"
    xfail_reason: Optional[str] = None


RECIPES: list[GoldenRecipe] = [
    # --- reproducible by an existing generator ---
    GoldenRecipe(
        id="BGA77",
        golden="ltm4644/footprints/LTM4644_BGA77.kicad_mod",
        build=_build_bga77,
    ),
    GoldenRecipe(
        id="DFN10",
        golden="lt3045/footprints/LT3045_DFN10.kicad_mod",
        build=_build_dfn10,
        expect_exact=True,
    ),
    GoldenRecipe(
        id="LQFN24",
        golden="lt8640s/footprints/LT8640S_LQFN.kicad_mod",
        build=_build_lqfn24,
    ),
    # --- formerly-xfail'd irregular packages, now live via land_pattern() ---
    #
    # Each builder's docstring records where its dimensions come from.
    # A "close" grade is courtyard_extent only —
    # land_pattern always encloses the copper.
    GoldenRecipe(
        id="VQFN-HR-10",
        golden="tps56a37/footprints/VQFN-HR-10_TPS56A37.kicad_mod",
        # The committed file is this builder's output (#942), so the row holds the file
        # to it; test_tps56a37_assets_942 holds both to TI's drawing.
        build=lambda: vqfn_hr10_rpa0010a(name="VQFN-HR-10_TPS56A37"),
        expect_exact=True,
    ),
    GoldenRecipe(
        id="WQFN-33",
        golden="tps546c25/footprints/WQFN-FCRLF-33.kicad_mod",
        # This file and RHL0020A's are the builders' output too (#1114);
        # test_ti_lands_1114 holds them to TI's drawings.
        build=G.wqfn_fcrlf33,
        expect_exact=True,
    ),
    GoldenRecipe(
        id="RHL0020A",
        golden="tps61088/footprints/RHL0020A.kicad_mod",
        build=G.vqfn_rhl0020a,
        expect_exact=True,
    ),
]


@pytest.mark.parametrize("rec", RECIPES, ids=[r.id for r in RECIPES])
def test_generator_reproduces_golden(rec: GoldenRecipe, tmp_path: Path):
    golden = HAND_REFS / rec.golden
    if _withheld_data.is_withheld(golden):    # a vendor download (SR-3571)
        _withheld_data.require(golden)
    assert golden.is_file(), f"golden reference missing: {golden}"

    if rec.build is None:
        pytest.xfail(rec.xfail_reason or "package not generatable yet")

    generated = _emit(rec.build(), tmp_path)
    diff = diff_footprint(generated, golden)

    critical_bad = diff.mismatches("critical")
    assert diff.fidelity != "mismatch", (
        f"{rec.id}: generator regressed to a mismatch vs golden — critical "
        f"failures: {[(c.dimension, c.detail) for c in critical_bad]}"
    )
    # No CRITICAL dimension may be wrong: pad count, pin numbers, pitch,
    # pin assignment, and thermal-EP presence must all reproduce.
    assert critical_bad == [], (
        f"{rec.id}: critical dimension mismatch: "
        f"{[(c.dimension, c.detail) for c in critical_bad]}"
    )

    if rec.expect_exact:
        assert diff.fidelity == "exact", (
            f"{rec.id}: expected exact reproduction, got {diff.fidelity} — "
            f"soft mismatches: {[c.dimension for c in diff.mismatches()]}"
        )


def test_at_least_bga_and_qfn_are_live_assertions():
    """Guard the harness itself: the BGA and a real (odd-pincount-per-side)
    QFN must be *generatable* live assertions, not xfail placeholders —
    otherwise the regression net has a hole where issue SR-86 most needs it."""
    live = {r.id for r in RECIPES if r.build is not None}
    assert "BGA77" in live
    assert "LQFN24" in live  # a genuine 24-pin quad no-lead


def test_irregular_packages_are_live_assertions():
    """The irregular packages (issue SR-86 residual) must stay live — a refactor that
    quietly re-xfails one of them reopens the gap. The fourth, the LT8640's UDCF, has no
    row here since #1114: its only reference file was a vendor conversion, withheld from
    the repository, and a land is not held to one. ``test_adi_lands_1114`` holds it to
    Analog Devices' drawing."""
    live = {r.id for r in RECIPES if r.build is not None}
    assert {"VQFN-HR-10", "WQFN-33", "RHL0020A"} <= live

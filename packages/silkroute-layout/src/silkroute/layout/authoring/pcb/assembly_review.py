"""The opt-in assembly reviews of ``validate_against_fab`` (SR-763, SR-761, SR-3087).

``stencil_review`` reads :mod:`kicad_mcp.analysis.stencil` and
``check_test_coverage`` reads :mod:`kicad_mcp.authoring.pcb.dft`. The board-spec
validator is core and may import neither, so the two reviews moved here, one
layer up, and :func:`validate_against_fab` below is the whole check: it runs
the core one (spec floors, stackup, routed widths and drills, fiducials) and
then folds the reviews into the same result. Every flag, key and item order is
what the single function returned before the split.

The core function, ``kicad_mcp.authoring.board_spec.validate_against_fab``,
no longer takes ``stencil_review``, ``check_test_coverage`` or ``test_method``;
passing one raises ``TypeError`` rather than skipping the review.
"""
from __future__ import annotations

from pathlib import Path

from silkroute.core.authoring.board_spec_fabs import get_fab_profile
from silkroute.core.authoring.board_spec_model import BoardSpec, DesignRules
from silkroute.core.authoring.board_spec_profiles import FabProfile
from silkroute.core.authoring.board_spec_validate import validate_against_fab as _validate_core


def validate_against_fab(
    board: BoardSpec,
    *,
    design_rules: DesignRules | None = None,
    routed_pcb: Path | str | None = None,
    passive_packages: list[str] | None = None,
    check_fiducials: bool = False,
    stencil_review: bool = False,
    check_test_coverage: bool = False,
    test_method: str | None = None,
) -> dict:
    """Check a board against its fab profile, assembly reviews included.

    Everything but the two reviews is
    :func:`kicad_mcp.authoring.board_spec_validate.validate_against_fab`; read
    its docstring for the result shape, ``stackup_check``,
    ``passive_packages`` and ``check_fiducials``.

    ``stencil_review`` (SR-763, epic SR-758) — **opt-in**, needs ``routed_pcb``.
    Adds the assembly-side stencil/paste + tombstoning review from
    :mod:`kicad_mcp.analysis.stencil`: SMD pads with no ``*.Paste`` layer
    (error — the board cannot be stencilled), IPC-7525B aperture area/aspect
    ratios, window-pane suggestions *with segment geometry* for large exposed
    pads, and thermal/paste imbalance on 0402-and-below chip passives. The
    full review lands on the result as ``stencil``.

    It is off by default on purpose. Measured on the in-tree
    ``solar_charger/solar_charger.kicad_pcb`` (115 footprints, 377 placed SMD
    pads): 2 errors and 37 warnings — the errors are real vendor-footprint
    defects (SMD lands carrying copper + mask but no paste) and the warnings
    are genuine IPC advice, but turning them on unconditionally would fail
    every board in the tree at the fab gate. Ask for the review when you are
    reviewing for assembly, not on every pre-flight.
    ``check_test_coverage`` (SR-761) — **opt-in**, needs ``routed_pcb``. Runs the
    DFT probe-access report (:func:`kicad_mcp.authoring.pcb.dft.dft_coverage`)
    under ``test_method`` (default: the fab profile's) and folds its findings —
    dark must-cover nets, sub-floor test-point pitch, probe shadowing — into
    ``violations``/``warnings``, with the whole report under a
    ``test_coverage`` key. Default-off on purpose: essentially every board that
    predates SR-761 has dark power rails, and a fab pre-flight that reddens for
    all of them is a pre-flight nobody reads (same reason ``check_fiducials``
    is opt-in). Absent the flag the result shape is unchanged.
    """
    result = _validate_core(
        board, design_rules=design_rules, routed_pcb=routed_pcb,
        passive_packages=passive_packages, check_fiducials=check_fiducials)
    _apply_assembly_reviews(
        result, result["violations"], result["warnings"], routed_pcb,
        get_fab_profile(board.fab_profile),
        stencil_review=stencil_review,
        check_test_coverage=check_test_coverage, test_method=test_method)
    return result


def _stencil_items(routed_pcb: Path | str, profile: FabProfile
                   ) -> tuple[list[dict], list[dict], dict]:
    """Run the SR-763 stencil/paste review and split it into the item shape.

    Returns ``(violations, warnings, review)`` — the review dict is attached
    whole so the caller gets the full finding list (segment geometry included),
    not just the two graded buckets.
    """
    from silkroute.analysis.analysis import stencil  # lazy: only when a board is being scanned

    review = stencil.review_stencil_paste(routed_pcb, profile=profile)
    violations: list[dict] = []
    warnings: list[dict] = []
    for finding in review["findings"]:
        item = {
            "rule": finding["kind"],
            "severity": finding["severity"],
            "message": finding["message"],
            "ref": finding["ref"],
            "pads": finding["pads"],
            "detail": finding["detail"],
        }
        (violations if finding["severity"] == "error" else warnings).append(item)
    return violations, warnings, review


def _apply_assembly_reviews(
    result: dict,
    violations: list[dict],
    warnings: list[dict],
    routed_pcb: Path | str | None,
    profile: FabProfile,
    *,
    stencil_review: bool,
    check_test_coverage: bool,
    test_method: str | None,
) -> None:
    """Fold the opt-in assembly reviews (SR-763, SR-761) into an existing result.

    Split out of :func:`validate_against_fab` when the SR-758 lanes landed
    together: each opt-in block was small on its own, but four of them in one
    function pushed it past the statement ceiling. Mutates ``result`` /
    ``violations`` / ``warnings`` in place — same contract as the routed-board
    scan. Order matters only in that ``ok`` is recomputed after each block.
    """
    # SR-763 — opt-in assembly-side stencil review. Runs after the geometry
    # checks so its findings never mask a violation, and only with a board.
    if stencil_review:
        if routed_pcb is None:
            warnings.append({
                "rule": "stencil review",
                "severity": "warning",
                "message": (
                    "stencil_review=True but no routed_pcb was given — the "
                    "paste/tombstoning checks read a written .kicad_pcb, so "
                    "nothing was scanned"),
            })
        else:
            s_violations, s_warnings, review = _stencil_items(routed_pcb, profile)
            violations.extend(s_violations)
            warnings.extend(s_warnings)
            result["stencil"] = review
            result["ok"] = not violations

    # SR-761 DFT: opt-in, appended last so the historical keys keep their meaning
    # and an unflagged call returns the byte-identical dict shape.
    if check_test_coverage:
        report = _test_coverage_block(routed_pcb, profile, test_method,
                                      violations, warnings)
        if report is not None:
            result["test_coverage"] = report
        result["ok"] = not violations


def _test_coverage_block(routed_pcb: Path | str | None,
                         profile: FabProfile,
                         test_method: str | None,
                         violations: list[dict],
                         warnings: list[dict]) -> dict | None:
    """Run the DFT coverage report and fold its findings into the fab result.

    Returns the full report (or ``None`` when there is no board to read).
    Mutates ``violations``/``warnings`` in place — same contract as the
    routed-board scan above.
    """
    if routed_pcb is None:
        warnings.append({
            "rule": "test_coverage",
            "severity": "warning",
            "message": ("check_test_coverage=True needs routed_pcb — probe "
                        "access is board geometry, not spec configuration"),
        })
        return None
    from .dft import dft_coverage  # lazy: pulls sexpr + height machinery

    try:
        report = dft_coverage(routed_pcb, test_method=test_method,
                              fab_profile=profile.key)
    except ValueError as exc:
        violations.append({
            "rule": "test_method",
            "severity": "error",
            "message": str(exc),
        })
        return None
    violations.extend(report["violations"])
    warnings.extend(report["warnings"])
    return report

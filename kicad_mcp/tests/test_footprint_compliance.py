"""Courtyard-presence + silk-over-pad validator checks and the structured
compliance verdict (issue SR-86).

Two layers under test:

* :func:`validate_footprint(..., include_graphics_checks=True)` gains two
  graphics-layer issue kinds — ``courtyard_missing`` (no F.CrtYd geometry)
  and ``silk_over_pad`` (an F.SilkS graphic's bbox intersects a copper pad).
  Both are opt-in so the copper-only fetch-path validators are unaffected.

* :func:`validate_footprint(..., include_mask_paste_checks=True)` (issue SR-86
  stretch) grades explicit solder-mask / solder-paste expansions against
  IPC-7351 / IPC-7525 nominal ranges — ``mask_covers_pad`` (error),
  ``mask_expansion_excessive`` and ``paste_expansion_positive`` (warnings).
  Also opt-in, for the same fetch-path reason.

* :func:`kicad_mcp.extraction.generate_part.build_footprint_compliance`
  aggregates those validator findings and kicad-cli DRC hard violations into
  one typed ``{"ok": bool, "checks": [...]}`` block, in addition to the
  flattened ``warnings`` lines generate_part already emits.

Fixtures are minimal hand-authored ``.kicad_mod`` strings so the geometry
under test is readable at a glance.
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from kicad_mcp.footprints import validate_footprint
from kicad_mcp.footprints.drc_runner import DrcResult, DrcViolation
from kicad_mcp.extraction.generate_part import build_footprint_compliance


# --- fixture builders --------------------------------------------------------


def _two_pads() -> str:
    return (
        '  (pad "1" smd rect (at -1 0) (size 0.6 0.6) (layers "F.Cu" "F.Mask"))\n'
        '  (pad "2" smd rect (at 1 0) (size 0.6 0.6) (layers "F.Cu" "F.Mask"))\n'
    )


def _courtyard_rect() -> str:
    return (
        '  (fp_line (start -1.5 -1) (end 1.5 -1) (stroke (width 0.05)) (layer "F.CrtYd"))\n'
        '  (fp_line (start 1.5 -1) (end 1.5 1) (stroke (width 0.05)) (layer "F.CrtYd"))\n'
        '  (fp_line (start 1.5 1) (end -1.5 1) (stroke (width 0.05)) (layer "F.CrtYd"))\n'
        '  (fp_line (start -1.5 1) (end -1.5 -1) (stroke (width 0.05)) (layer "F.CrtYd"))\n'
    )


def _write(path: Path, name: str, body: str) -> Path:
    path.write_text(
        f'(footprint "{name}"\n'
        f'  (version 20241229)\n'
        f'  (generator test_compliance)\n'
        f'  (layer "F.Cu")\n'
        f'{body}'
        f')\n'
    )
    return path


def _clean(path: Path) -> Path:
    """Two pads, a full courtyard, and a silk line well clear of the pads."""
    body = (
        _two_pads()
        + _courtyard_rect()
        + '  (fp_line (start -1.5 -1) (end 1.5 -1) (stroke (width 0.12)) (layer "F.SilkS"))\n'
    )
    return _write(path, "CLEAN", body)


def _no_courtyard(path: Path) -> Path:
    """Two pads, no F.CrtYd geometry at all; silk clear of pads."""
    body = (
        _two_pads()
        + '  (fp_line (start -1.5 -1.2) (end 1.5 -1.2) (stroke (width 0.12)) (layer "F.SilkS"))\n'
    )
    return _write(path, "NO_CRTYD", body)


def _silk_over_pad(path: Path) -> Path:
    """Has a courtyard (so ONLY the silk check fires), plus a diagonal silk
    line whose bbox crosses copper pad 1 at (-1, 0)."""
    body = (
        _two_pads()
        + _courtyard_rect()
        + '  (fp_line (start -1.3 -0.3) (end -0.7 0.3) (stroke (width 0.12)) (layer "F.SilkS"))\n'
    )
    return _write(path, "SILK_ON_PAD", body)


# --- validator: new issue kinds ---------------------------------------------


def test_courtyard_missing_is_flagged_when_opted_in(tmp_path: Path):
    rep = validate_footprint(
        _no_courtyard(tmp_path / "nc.kicad_mod"), include_graphics_checks=True
    )
    kinds = {i.kind for i in rep.issues}
    assert "courtyard_missing" in kinds
    issue = next(i for i in rep.issues if i.kind == "courtyard_missing")
    assert issue.severity == "warning"
    # Warning, not error — the file is still usable.
    assert rep.ok is True


def test_silk_over_pad_is_flagged_and_names_the_pad(tmp_path: Path):
    rep = validate_footprint(
        _silk_over_pad(tmp_path / "sop.kicad_mod"), include_graphics_checks=True
    )
    silk_issues = [i for i in rep.issues if i.kind == "silk_over_pad"]
    assert silk_issues, "silk-over-pad not detected"
    assert silk_issues[0].pad_a == "1"
    # The courtyard IS present here, so that check must NOT fire.
    assert "courtyard_missing" not in {i.kind for i in rep.issues}


def test_graphics_checks_are_opt_in(tmp_path: Path):
    """Default (fetch-path) behaviour: the two new kinds stay silent so the
    copper-only validators and their exact-empty assertions don't regress."""
    rep = validate_footprint(_no_courtyard(tmp_path / "nc.kicad_mod"))
    kinds = {i.kind for i in rep.issues}
    assert "courtyard_missing" not in kinds
    assert "silk_over_pad" not in kinds


def test_clean_footprint_has_no_graphics_issues(tmp_path: Path):
    rep = validate_footprint(
        _clean(tmp_path / "clean.kicad_mod"), include_graphics_checks=True
    )
    kinds = {i.kind for i in rep.issues}
    assert "courtyard_missing" not in kinds
    assert "silk_over_pad" not in kinds


# --- structured compliance verdict ------------------------------------------


def test_compliance_block_surfaces_missing_courtyard(tmp_path: Path):
    block = build_footprint_compliance(
        _no_courtyard(tmp_path / "nc.kicad_mod"), include_drc=False
    )
    assert block["ok"] is False
    checks = {c["check"]: c for c in block["checks"]}
    assert "courtyard_missing" in checks
    assert checks["courtyard_missing"]["source"] == "validator"
    assert checks["courtyard_missing"]["ok"] is False


def test_compliance_block_surfaces_silk_over_pad(tmp_path: Path):
    block = build_footprint_compliance(
        _silk_over_pad(tmp_path / "sop.kicad_mod"), include_drc=False
    )
    assert block["ok"] is False
    checks = {c["check"]: c for c in block["checks"]}
    assert "silk_over_pad" in checks
    assert checks["silk_over_pad"]["pad_a"] == "1"
    # Courtyard present ⇒ that check is absent from the verdict.
    assert "courtyard_missing" not in checks


def test_compliance_block_clean_footprint_is_ok(tmp_path: Path):
    block = build_footprint_compliance(
        _clean(tmp_path / "clean.kicad_mod"), include_drc=False
    )
    assert block["ok"] is True
    assert block["checks"] == []


def test_compliance_aggregates_drc_hard_violations(tmp_path: Path):
    """A DRC hard violation lands in the same structured block, tagged
    source='drc' — proving the verdict fuses both signal sources."""
    clean = _clean(tmp_path / "clean.kicad_mod")
    fake = DrcResult(
        ok=False, pcb_path=None, report=None,
        violations=[
            DrcViolation(
                severity="error", kind="clearance",
                description="Pad 1 too close to Pad 2 (0.05 mm < 0.20 mm)",
            ),
            DrcViolation(
                severity="warning", kind="silk_over_copper",
                description="cosmetic — must NOT appear (not a hard violation)",
            ),
        ],
    )
    with patch("silkroute.parts.footprints.run_drc", return_value=fake):
        block = build_footprint_compliance(clean, include_drc=True)

    assert block["ok"] is False
    drc_checks = [c for c in block["checks"] if c["source"] == "drc"]
    assert len(drc_checks) == 1
    assert drc_checks[0]["check"] == "clearance"
    assert drc_checks[0]["severity"] == "error"


def test_compliance_never_raises_on_junk(tmp_path: Path):
    junk = tmp_path / "junk.kicad_mod"
    junk.write_text("(not_a_footprint)")
    block = build_footprint_compliance(junk, include_drc=False)
    assert block["ok"] is False
    assert block["checks"]  # a structured error check, not an exception


# --- mask / paste expansion sanity (issue SR-86 stretch) ------------------------
#
# Nominal ranges under test (sources in validate.py): solder-mask expansion
# 0-0.1 mm/side per IPC-7351 practice → flag > 0.127 mm; solder-paste
# aperture 1:1 to ~-10% per IPC-7525 → flag any positive margin/ratio;
# a mask margin ≤ -half the pad size closes the aperture → error.


def _paste_pads(paste_attr: str = "", mask_attr: str = "") -> str:
    """Two full SMT-stack pads; optional per-pad attribute S-exprs on pad 1."""
    return (
        f'  (pad "1" smd rect (at -1 0) (size 0.6 0.6) '
        f'(layers "F.Cu" "F.Paste" "F.Mask"){paste_attr}{mask_attr})\n'
        f'  (pad "2" smd rect (at 1 0) (size 0.6 0.6) '
        f'(layers "F.Cu" "F.Paste" "F.Mask"))\n'
    )


def test_positive_paste_margin_is_flagged(tmp_path: Path):
    p = _write(
        tmp_path / "pp.kicad_mod", "PASTE_POS",
        _paste_pads(paste_attr=" (solder_paste_margin 0.05)") + _courtyard_rect(),
    )
    rep = validate_footprint(p, include_mask_paste_checks=True)
    issues = [i for i in rep.issues if i.kind == "paste_expansion_positive"]
    assert issues and issues[0].severity == "warning"
    assert issues[0].pad_a == "1"


def test_positive_paste_ratio_footprint_level_is_flagged(tmp_path: Path):
    """A footprint-level (solder_paste_ratio 0.1) applies to every pad that
    doesn't override it — both pads flagged, one aggregated issue."""
    p = tmp_path / "ppr.kicad_mod"
    p.write_text(
        '(footprint "PASTE_RATIO_POS"\n'
        '  (version 20241229)\n'
        '  (generator test_compliance)\n'
        '  (layer "F.Cu")\n'
        '  (solder_paste_ratio 0.1)\n'
        + _paste_pads() + _courtyard_rect() +
        ')\n'
    )
    rep = validate_footprint(p, include_mask_paste_checks=True)
    issues = [i for i in rep.issues if i.kind == "paste_expansion_positive"]
    assert len(issues) == 1  # aggregated, not per-pad spam
    assert "2 pad(s)" in issues[0].description


def test_negative_paste_reduction_is_in_range(tmp_path: Path):
    """The IPC-7525 stencil nominal — a 10% paste REDUCTION — must not fire."""
    p = _write(
        tmp_path / "pn.kicad_mod", "PASTE_NEG",
        _paste_pads(paste_attr=" (solder_paste_margin_ratio -0.1)")
        + _courtyard_rect(),
    )
    rep = validate_footprint(p, include_mask_paste_checks=True)
    assert "paste_expansion_positive" not in {i.kind for i in rep.issues}


def test_excessive_mask_expansion_is_flagged(tmp_path: Path):
    p = _write(
        tmp_path / "mx.kicad_mod", "MASK_WIDE",
        _paste_pads(mask_attr=" (solder_mask_margin 0.2)") + _courtyard_rect(),
    )
    rep = validate_footprint(p, include_mask_paste_checks=True)
    issues = [i for i in rep.issues if i.kind == "mask_expansion_excessive"]
    assert issues and issues[0].severity == "warning"
    assert issues[0].pad_a == "1"
    # 0.2 mm is excessive but doesn't bury the pad — no error, still usable.
    assert rep.ok is True


def test_mask_covering_pad_is_an_error(tmp_path: Path):
    """margin -0.3 on a 0.6 mm pad ⇒ aperture width 0.6 - 2*0.3 = 0 — the
    mask swallows the pad entirely. That's an unsolderable part: error."""
    p = _write(
        tmp_path / "mb.kicad_mod", "MASK_BURIED",
        _paste_pads(mask_attr=" (solder_mask_margin -0.3)") + _courtyard_rect(),
    )
    rep = validate_footprint(p, include_mask_paste_checks=True)
    issues = [i for i in rep.issues if i.kind == "mask_covers_pad"]
    assert issues and issues[0].severity == "error"
    assert rep.ok is False


def test_nominal_mask_expansion_is_in_range(tmp_path: Path):
    """The IPC-7351 nominal 0.05 mm expansion must not fire anything."""
    p = _write(
        tmp_path / "mn.kicad_mod", "MASK_NOM",
        _paste_pads(mask_attr=" (solder_mask_margin 0.05)") + _courtyard_rect(),
    )
    rep = validate_footprint(p, include_mask_paste_checks=True)
    kinds = {i.kind for i in rep.issues}
    assert "mask_expansion_excessive" not in kinds
    assert "mask_covers_pad" not in kinds


def test_unspecified_margins_are_skipped_not_assumed(tmp_path: Path):
    """Pads with no explicit mask/paste values inherit board settings the
    validator can't see — they must be skipped, not graded."""
    p = _write(
        tmp_path / "un.kicad_mod", "UNSPEC",
        _paste_pads() + _courtyard_rect(),
    )
    rep = validate_footprint(p, include_mask_paste_checks=True)
    kinds = {i.kind for i in rep.issues}
    assert not kinds & {
        "mask_covers_pad", "mask_expansion_excessive", "paste_expansion_positive",
    }


def test_mask_paste_checks_are_opt_in(tmp_path: Path):
    """Fetch-path default: third-party CAD margins aren't ours to grade."""
    p = _write(
        tmp_path / "oi.kicad_mod", "OPT_IN",
        _paste_pads(paste_attr=" (solder_paste_margin 0.05)") + _courtyard_rect(),
    )
    rep = validate_footprint(p)
    assert "paste_expansion_positive" not in {i.kind for i in rep.issues}


def test_compliance_block_surfaces_mask_paste_findings(tmp_path: Path):
    p = _write(
        tmp_path / "cmp.kicad_mod", "CMP_MASK_PASTE",
        _paste_pads(
            paste_attr=" (solder_paste_margin 0.05)",
            mask_attr=" (solder_mask_margin 0.2)",
        ) + _courtyard_rect(),
    )
    block = build_footprint_compliance(p, include_drc=False)
    assert block["ok"] is False
    checks = {c["check"]: c for c in block["checks"]}
    assert "paste_expansion_positive" in checks
    assert "mask_expansion_excessive" in checks
    assert all(c["source"] == "validator" for c in block["checks"])

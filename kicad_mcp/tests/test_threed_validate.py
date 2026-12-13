"""Tests for kicad_mcp.threed.validate — pure-Python STEP AABB extractor."""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.threed.index import build_index, detect_kicad_3dmodel_dir
from kicad_mcp.threed.validate import (
    courtyard_aabb,
    step_aabb,
    validate_aabb,
)


# --- minimal hand-crafted STEP -------------------------------------------


def _step_with_points(points: list[tuple[float, float, float]]) -> str:
    """Build a minimal STEP file body with the given CARTESIAN_POINTs.

    Not a valid STEP for any CAD kernel — but the AABB extractor only
    needs the CARTESIAN_POINT lines, so it's a true unit-level fixture.
    """
    header = (
        "ISO-10303-21;\n"
        "HEADER;\n"
        "FILE_DESCRIPTION(('test'),'2;1');\n"
        "ENDSEC;\n"
        "DATA;\n"
    )
    body = "".join(
        f"#{i+10}=CARTESIAN_POINT('',({x},{y},{z}));\n"
        for i, (x, y, z) in enumerate(points)
    )
    footer = "ENDSEC;\nEND-ISO-10303-21;\n"
    return header + body + footer


# --- step_aabb ------------------------------------------------------------


def test_step_aabb_extracts_correct_extents(tmp_path: Path) -> None:
    step = tmp_path / "box.step"
    step.write_text(_step_with_points([
        (-1.0, -2.0, 0.0),
        (3.0, 5.0, 4.0),
        (0.0, 0.0, 2.0),
    ]))
    aabb = step_aabb(step)
    assert aabb is not None
    assert aabb.extents == pytest.approx((4.0, 7.0, 4.0))


def test_step_aabb_handles_scientific_notation(tmp_path: Path) -> None:
    step = tmp_path / "sci.step"
    step.write_text(_step_with_points([
        (-1.5e-1, 0.0, 0.0),
        (2.5E+0, 1.0, 1.0),
    ]))
    aabb = step_aabb(step)
    assert aabb is not None
    assert aabb.extents[0] == pytest.approx(2.65, rel=0.001)


def test_step_aabb_returns_none_on_empty(tmp_path: Path) -> None:
    step = tmp_path / "empty.step"
    step.write_text("ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n")
    assert step_aabb(step) is None


def test_step_aabb_returns_none_on_missing_file(tmp_path: Path) -> None:
    assert step_aabb(tmp_path / "nope.step") is None


# --- courtyard_aabb ------------------------------------------------------


def test_courtyard_aabb_extracts_fp_line_extents(tmp_path: Path) -> None:
    mod = tmp_path / "x.kicad_mod"
    mod.write_text(
        "(footprint \"X\"\n"
        "  (fp_line (start -1.5 -0.7) (end 1.5 -0.7) (layer F.CrtYd) (width 0.05))\n"
        "  (fp_line (start 1.5 -0.7) (end 1.5 0.7) (layer F.CrtYd) (width 0.05))\n"
        "  (fp_line (start 1.5 0.7) (end -1.5 0.7) (layer F.CrtYd) (width 0.05))\n"
        "  (fp_line (start -1.5 0.7) (end -1.5 -0.7) (layer F.CrtYd) (width 0.05))\n"
        ")\n"
    )
    aabb = courtyard_aabb(mod)
    assert aabb is not None
    assert aabb.extents == pytest.approx((3.0, 1.4))


def test_courtyard_aabb_ignores_non_crtyd_layers(tmp_path: Path) -> None:
    mod = tmp_path / "x.kicad_mod"
    mod.write_text(
        "(footprint \"X\"\n"
        "  (fp_line (start -1 -1) (end 1 1) (layer F.SilkS) (width 0.1))\n"
        "  (fp_line (start -10 -10) (end 10 10) (layer F.Fab) (width 0.1))\n"
        ")\n"
    )
    assert courtyard_aabb(mod) is None


def test_courtyard_aabb_handles_layer_before_start(tmp_path: Path) -> None:
    """Some emitters put (layer …) before (start …) / (end …)."""
    mod = tmp_path / "x.kicad_mod"
    mod.write_text(
        "(footprint \"X\"\n"
        "  (fp_line (layer F.CrtYd) (width 0.05) (start 0 0) (end 5 3))\n"
        ")\n"
    )
    aabb = courtyard_aabb(mod)
    assert aabb is not None
    assert aabb.extents == pytest.approx((5.0, 3.0))


# --- validate_aabb -------------------------------------------------------


def _mod_with_courtyard(path: Path, w: float, h: float) -> Path:
    """Write a minimal kicad_mod whose courtyard is `w` x `h` mm."""
    hx, hy = w / 2, h / 2
    path.write_text(
        "(footprint \"X\"\n"
        f"  (fp_line (start {-hx} {-hy}) (end {hx} {-hy}) (layer F.CrtYd) (width 0.05))\n"
        f"  (fp_line (start {hx} {-hy}) (end {hx} {hy}) (layer F.CrtYd) (width 0.05))\n"
        f"  (fp_line (start {hx} {hy}) (end {-hx} {hy}) (layer F.CrtYd) (width 0.05))\n"
        f"  (fp_line (start {-hx} {hy}) (end {-hx} {-hy}) (layer F.CrtYd) (width 0.05))\n"
        ")\n"
    )
    return path


def _step_with_box(path: Path, w: float, h: float, z: float = 1.0) -> Path:
    hx, hy, hz = w / 2, h / 2, z / 2
    path.write_text(_step_with_points([
        (-hx, -hy, -hz),
        (hx, hy, hz),
    ]))
    return path


def test_validate_ok_when_model_matches_courtyard(tmp_path: Path) -> None:
    mod = _mod_with_courtyard(tmp_path / "x.kicad_mod", 4.0, 4.0)
    step = _step_with_box(tmp_path / "x.step", 4.0, 4.0)
    r = validate_aabb(step, mod)
    assert r.ok
    assert r.warnings == ()


def test_validate_ok_when_model_smaller_than_courtyard(tmp_path: Path) -> None:
    """The bundled-libs convention: STEP is the body, courtyard adds the
    pad lands. The body-smaller-than-courtyard case is normal."""
    mod = _mod_with_courtyard(tmp_path / "x.kicad_mod", 3.0, 1.4)   # 0603 with pads
    step = _step_with_box(tmp_path / "x.step", 1.6, 0.8)             # 0603 body only
    r = validate_aabb(step, mod)
    assert r.ok
    assert r.warnings == ()


def test_validate_flags_oversize_model(tmp_path: Path) -> None:
    """Wrong-part attempt — large STEP attached to small footprint."""
    mod = _mod_with_courtyard(tmp_path / "x.kicad_mod", 3.0, 1.5)    # 0603
    step = _step_with_box(tmp_path / "x.step", 6.0, 9.0)              # SOIC-14
    r = validate_aabb(step, mod)
    assert not r.ok
    assert any("wrong part" in w for w in r.warnings)


def test_validate_flags_placeholder_step(tmp_path: Path) -> None:
    """STEP dwarfed by courtyard (>90% smaller in any axis) — likely
    a placeholder cube that doesn't match the real package."""
    mod = _mod_with_courtyard(tmp_path / "x.kicad_mod", 50.0, 50.0)
    step = _step_with_box(tmp_path / "x.step", 0.5, 0.5)
    r = validate_aabb(step, mod)
    assert not r.ok
    assert any("placeholder" in w for w in r.warnings)


def test_validate_skips_when_no_courtyard(tmp_path: Path) -> None:
    mod = tmp_path / "x.kicad_mod"
    mod.write_text("(footprint \"X\")\n")
    step = _step_with_box(tmp_path / "x.step", 4.0, 4.0)
    r = validate_aabb(step, mod)
    assert r.ok
    assert any("no F.CrtYd" in w for w in r.warnings)
    assert r.courtyard_bbox_mm is None


def test_validate_skips_when_no_step_points(tmp_path: Path) -> None:
    mod = _mod_with_courtyard(tmp_path / "x.kicad_mod", 4.0, 4.0)
    step = tmp_path / "x.step"
    step.write_text("ISO-10303-21;\nEND-ISO-10303-21;\n")
    r = validate_aabb(step, mod)
    assert r.ok
    assert any("no CARTESIAN_POINT" in w for w in r.warnings)


# --- live bundled-tree cross-check ----------------------------------------


_BUNDLED = detect_kicad_3dmodel_dir()
_BUNDLED_AVAILABLE = pytest.mark.skipif(
    _BUNDLED is None,
    reason="no bundled KiCad 3D models found",
)


@_BUNDLED_AVAILABLE
def test_live_step_aabb_on_bundled_soic8() -> None:
    """SOIC-8 body should be roughly 3.9 x 4.9 x (1-2) mm per the package
    family geometry. Tolerance is loose — bundled STEPs often include
    lead extents (gull-wing tips) which bump the X dim by ~1 mm."""
    idx = build_index(kicad_3dmodel_dir=_BUNDLED, use_cache=False)
    entry = idx.get("SOIC-8_3.9x4.9mm_P1.27mm")
    if not entry:
        pytest.skip("no SOIC-8 in this bundled tree")
    aabb = step_aabb(entry[0].path)
    assert aabb is not None
    x, y, z = aabb.extents
    # SOIC-8 body width including gull-wing leads ~6mm; length stays ~5mm.
    assert 3.0 <= x <= 7.0, f"X extent {x} outside plausible SOIC-8 range"
    assert 3.0 <= y <= 6.0, f"Y extent {y} outside plausible SOIC-8 range"
    assert z > 0

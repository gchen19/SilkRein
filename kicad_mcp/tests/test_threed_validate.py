"""Tests for kicad_mcp.threed.validate — pure-Python STEP AABB extractor."""
from __future__ import annotations

from pathlib import Path

import pytest
from silkrein.parts.threed.footprint_outline import read_outline

from kicad_mcp.threed.index import build_index, detect_kicad_3dmodel_dir
from kicad_mcp.threed.validate import (
    courtyard_aabb,
    step_aabb,
    validate_aabb,
)


# --- minimal hand-crafted STEP -------------------------------------------


_MM = "#1=( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );\n"
_METRE = "#1=( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT($,.METRE.) );\n"
_INCH = ("#1=( CONVERSION_BASED_UNIT('INCH',#2) LENGTH_UNIT() NAMED_UNIT(#3) );\n"
         "#4=( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );\n")


def _step_with_points(points: list[tuple[float, float, float]], unit: str = _MM) -> str:
    """Build a minimal STEP file body with the given CARTESIAN_POINTs.

    Not a valid STEP for any CAD kernel — but the AABB extractor only
    needs the CARTESIAN_POINT lines, so it's a true unit-level fixture.
    """
    header = (
        "ISO-10303-21;\n"
        "HEADER;\n"
        "FILE_DESCRIPTION(('test'),'2;1');\n"
        "ENDSEC;\n"
        "DATA;\n" + unit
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


def test_validate_without_a_courtyard_is_unchecked_not_ok(tmp_path: Path) -> None:
    mod = tmp_path / "x.kicad_mod"
    mod.write_text("(footprint \"X\")\n")
    step = _step_with_box(tmp_path / "x.step", 4.0, 4.0)
    r = validate_aabb(step, mod)
    assert (r.ok, r.checked, r.status) == (False, False, "unchecked")
    assert any("no F.CrtYd" in w for w in r.warnings)
    assert r.courtyard_bbox_mm is None


def test_validate_without_step_points_is_unchecked_not_ok(tmp_path: Path) -> None:
    mod = _mod_with_courtyard(tmp_path / "x.kicad_mod", 4.0, 4.0)
    step = tmp_path / "x.step"
    step.write_text("ISO-10303-21;\nEND-ISO-10303-21;\n")
    r = validate_aabb(step, mod)
    assert (r.ok, r.checked, r.status) == (False, False, "unchecked")
    assert any("no CARTESIAN_POINT" in w for w in r.warnings)


def test_an_unreadable_footprint_is_unchecked(tmp_path: Path) -> None:
    mod = tmp_path / "x.kicad_mod"
    mod.write_text("not a footprint")
    r = validate_aabb(_step_with_box(tmp_path / "x.step", 4.0, 4.0), mod)
    assert r.status == "unchecked"
    assert any("cannot be read" in w for w in r.warnings)
    assert courtyard_aabb(mod) is None


# --- every primitive a courtyard is drawn with ----------------------------


@pytest.mark.parametrize(("graphic", "box"), [
    ("(fp_rect (start -2 -1) (end 3 4) LAYER)", (-2, 3, -1, 4)),
    ("(fp_poly (pts (xy 0 0) (xy 5 1) (xy 2 -3)) LAYER)", (0, 5, -3, 1)),
    ("(fp_circle (center 1 2) (end 4 2) LAYER)", (-2, 4, -1, 5)),
    # three quarters of a circle: the box reaches past start, mid and end
    ("(fp_arc (start 3 0) (mid -2.12132 2.12132) (end 0 -3) LAYER)", (-3, 3, -3, 3)),
    # start == end is a whole circle on the diameter start-mid
    ("(fp_arc (start 3 0) (mid -3 0) (end 3 0) LAYER)", (-3, 3, -3, 3)),
    # KiCad 5: start is the centre, end the arc's start
    ("(fp_arc (start 0 0) (end 3 0) (angle 270) LAYER)", (-3, 3, -3, 3)),
    ("(fp_poly (pts (xy 0 0) (arc (start 2 0) (mid 0 2) (end -2 0))) LAYER)", (-2, 2, 0, 2)),
])
def test_courtyard_reads_every_primitive(tmp_path: Path, graphic: str, box: tuple) -> None:
    mod = tmp_path / "x.kicad_mod"
    mod.write_text(f'(footprint "X" {graphic.replace("LAYER", chr(40) + "layer F.CrtYd)")})')
    c = courtyard_aabb(mod)
    assert c is not None
    assert (c.xmin, c.xmax, c.ymin, c.ymax) == pytest.approx(box, abs=1e-4)


# --- KiCad's own footprints ------------------------------------------------

_STOCK = next((p for p in (
    Path("/usr/share/kicad/footprints"),
    Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints"),
) if p.is_dir()), None)
_needs_stock = pytest.mark.skipif(_STOCK is None, reason="KiCad's footprints are not installed")


@_needs_stock
def test_a_sample_of_stock_courtyards_is_read_and_holds_its_own_body(tmp_path: Path) -> None:
    """One stock footprint in 40. Each courtyard the file names is read, and a
    body of the drawn package's size, where it is drawn, is not called
    displaced or turned."""
    files = sorted(_STOCK.glob("*.pretty/*.kicad_mod"))[::40]
    assert len(files) > 200
    kinds, unread, accused, placed = set(), [], [], 0
    for mod in files:
        text = mod.read_text()
        if '"F.CrtYd"' not in text:
            assert courtyard_aabb(mod) is None
            continue
        kinds |= {k for k in ("fp_line", "fp_rect", "fp_circle", "fp_arc") if k in text}
        if courtyard_aabb(mod) is None:
            unread.append(mod.name)
            continue
        package = read_outline(mod).package
        if not package or min(package[0].extents) <= 0:
            continue
        b = package[0].in_model_frame()
        step = tmp_path / "body.step"
        step.unlink(missing_ok=True)
        step.write_text(_step_with_points([(b.xmin, b.ymin, 0), (b.xmax, b.ymax, 1)]))
        placed += 1
        if any("displaced" in w or "quarter turn" in w
               for w in validate_aabb(step, mod).warnings):
            accused.append(mod.name)
    assert unread == []
    assert accused == []
    assert placed > 200
    assert kinds == {"fp_line", "fp_rect", "fp_circle", "fp_arc"}


# --- place, turn, seat, unit -----------------------------------------------

_SOIC8 = """(footprint "SOIC-8"
  (fp_rect (start -3.7 -2.7) (end 3.7 2.7) (layer "F.CrtYd"))
  (fp_rect (start -1.95 -2.45) (end 1.95 2.45) (layer "F.Fab"))
  (pad "1" smd rect (at -2.475 -1.905) (size 1.95 0.6) (layers "F.Cu"))
  (pad "8" smd rect (at 2.475 -1.905) (size 1.95 0.6) (layers "F.Cu"))
  PADS)"""


def _soic8(tmp_path: Path, extra: str = "") -> Path:
    mod = tmp_path / "SOIC-8.kicad_mod"
    mod.write_text(_SOIC8.replace("PADS", extra))
    return mod


def _box(tmp_path: Path, lo: tuple, hi: tuple, unit: str = _MM) -> Path:
    step = tmp_path / "box.step"
    step.write_text(_step_with_points([lo, hi], unit))
    return step


_LEADED = ((-3, -2.45, 0), (3, 2.45, 1.75))          # body and gull-wing leads
_BODY = ((-1.95, -2.45, 0.1), (1.95, 2.45, 1.75))    # the body alone


@pytest.mark.parametrize("corners", [_LEADED, _BODY])
def test_a_right_model_is_ok_with_or_without_its_leads(tmp_path: Path, corners) -> None:
    r = validate_aabb(_box(tmp_path, *corners), _soic8(tmp_path))
    assert (r.status, r.warnings) == ("ok", ())


@pytest.mark.parametrize("corners", [_LEADED, _BODY])
def test_a_model_turned_a_quarter_is_named(tmp_path: Path, corners) -> None:
    step, mod = _box(tmp_path, *corners), _soic8(tmp_path)
    r = validate_aabb(step, mod, rotate_xyz=(0, 0, 90))
    assert r.status == "mismatch"
    assert any("quarter turn" in w for w in r.warnings)
    assert validate_aabb(step, mod, rotate_xyz=(0, 0, 180)).ok


def test_a_displaced_model_is_named_and_the_offset_puts_it_right(tmp_path: Path) -> None:
    lo, hi = _LEADED
    step = _box(tmp_path, (lo[0] + 30, *lo[1:]), (hi[0] + 30, *hi[1:]))
    mod = _soic8(tmp_path)
    r = validate_aabb(step, mod)
    assert r.status == "mismatch"
    assert any("displaced" in w and "(-30.00, 0.00)" in w for w in r.warnings)
    assert validate_aabb(step, mod, offset_xyz=(-30, 0, 0)).status == "ok"


def test_a_models_y_is_up_and_a_footprints_is_down(tmp_path: Path) -> None:
    """A pin header hangs below its origin in the file (y 0..10 down), so its
    model runs to y = -10. Read in one frame, a right model is displaced."""
    mod = tmp_path / "header.kicad_mod"
    mod.write_text('(footprint "H" (fp_rect (start -2 -2) (end 2 12) (layer "F.CrtYd")))')
    assert validate_aabb(_box(tmp_path, (-1, -11, 0), (1, 1, 5)), mod).ok
    r = validate_aabb(_box(tmp_path, (-1, 9, 0), (1, 21, 5)), mod)
    assert any("displaced" in w for w in r.warnings)


def test_an_edge_connectors_overhanging_body_is_not_displaced(tmp_path: Path) -> None:
    mod = tmp_path / "edge.kicad_mod"
    mod.write_text('(footprint "E" (fp_rect (start -5 -2) (end 5 2) (layer "F.CrtYd"))'
                   '(fp_rect (start -5 0) (end 5 9) (layer "F.Fab")))')
    r = validate_aabb(_box(tmp_path, (-5, -9, 0), (5, 0, 3)), mod)
    assert not any("displaced" in w for w in r.warnings)


_PIN = '(pad "2" thru_hole circle (at 0 0) (size 2 2) (drill 1) (layers "*.Cu"))'
_THERMAL_VIA = '(pad "1" thru_hole circle (at 0 0) (size 0.5 0.5) (drill 0.2) (layers "*.Cu"))'


@pytest.mark.parametrize(("z", "extra", "says"), [
    ((3.0, 4.7), "", "floats 3.00mm"),
    ((3.0, 4.7), _PIN, "floats 3.00mm"),
    ((-3.0, 1.7), "", "3.00mm below"),
    ((-3.0, 1.7), _THERMAL_VIA, "3.00mm below"),
    ((-3.0, 1.7), _PIN, None),
    ((-30.0, 1.7), _PIN, "30.00mm below"),
    ((-3.0, 0.0), _PIN, "entirely below"),
    ((-0.1, 1.7), "", None),
])
def test_the_models_base_is_compared_with_the_board(tmp_path: Path, z, extra, says) -> None:
    (x0, y0, _), (x1, y1, _) = _LEADED
    r = validate_aabb(_box(tmp_path, (x0, y0, z[0]), (x1, y1, z[1])), _soic8(tmp_path, extra))
    if says is None:
        assert (r.status, r.warnings) == ("ok", ())
    else:
        assert r.status == "mismatch"
        assert any(says in w for w in r.warnings)


@pytest.mark.parametrize(("unit", "per_mm", "name"), [
    (_MM, 1.0, "mm"), (_METRE, 1e-3, "m"), (_INCH, 1 / 25.4, "inch")])
def test_the_steps_length_unit_is_read(tmp_path: Path, unit, per_mm, name) -> None:
    lo, hi = (tuple(v * per_mm for v in p) for p in _LEADED)
    r = validate_aabb(_box(tmp_path, lo, hi, unit), _soic8(tmp_path))
    assert (r.status, r.length_unit) == ("ok", name)
    assert r.model_bbox_mm == pytest.approx((6.0, 4.9, 1.75))


def test_a_step_without_a_unit_is_read_as_mm_and_says_so(tmp_path: Path) -> None:
    r = validate_aabb(_box(tmp_path, *_LEADED, ""), _soic8(tmp_path))
    assert r.ok
    assert any("no length unit" in w for w in r.warnings)


def _placement(dx: float) -> str:
    """An assembly placement that moves its part ``dx`` mm along x."""
    return ("#90=ITEM_DEFINED_TRANSFORMATION('','',#91,#95);\n"
            "#91=AXIS2_PLACEMENT_3D('',#92,#93,#94);\n"
            "#92=CARTESIAN_POINT('',(0.,0.,0.));\n"
            "#93=DIRECTION('',(0.,0.,1.));\n#94=DIRECTION('',(1.,0.,-0.));\n"
            "#95=AXIS2_PLACEMENT_3D('',#96,#97,#98);\n"
            f"#96=CARTESIAN_POINT('',({dx},0.,0.));\n"
            "#97=DIRECTION('',(0.,0.,1.));\n#98=DIRECTION('',(1.,0.,0.));\n")


def test_a_position_the_point_scan_cannot_settle_is_not_a_pass(tmp_path: Path, monkeypatch) -> None:
    """The file's own coordinates sit on the footprint; its placement moves them."""
    from silkrein.parts.threed import solids

    monkeypatch.setattr(solids, "solids_available", lambda: False)
    mod = _soic8(tmp_path)
    moved = validate_aabb(_box(tmp_path, *_LEADED, _MM + _placement(0.5)), mod)
    assert (moved.ok, moved.status) == (False, "unchecked")
    assert any("3D viewer" in w for w in moved.warnings)
    far = validate_aabb(_box(tmp_path, (30, -2, 0), (36, 2, 1), _MM + _placement(0.5)), mod)
    assert far.status == "unchecked"
    assert any("read without those placements" in w and "displaced" in w for w in far.warnings)
    still = validate_aabb(_box(tmp_path, *_LEADED, _MM + _placement(0.0)), mod)
    assert (still.status, still.warnings) == ("ok", ())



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

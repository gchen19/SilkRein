"""Tests for kicad_mcp.threed V2 — parametric body generation + attach.

Covers:
- each body primitive emits valid WRL with the requested bounding box,
- output is deterministic (byte-identical across two runs),
- the emitter round-trips through its own offline WRL parser,
- the spec → primitive mapping (rect / cyl / fallback),
- generate_and_attach hangs a (model …) block on a real .kicad_mod,
- STEP is an honest stub (raises), not invalid geometry,
- a skip-guarded FreeCAD/DriftPin oracle check when available.

Offline / CI-safe: no FreeCAD, no network, no clock.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from kicad_mcp.threed.attach import attach_model  # noqa: F401  (smoke import)
from kicad_mcp.threed.bodies import (
    BodyGeometry,
    StepNotImplemented,
    cylindrical_body,
    extruded_prism,
    parse_wrl,
    rectangular_body,
    validate_wrl_geometry,
    write_step,
    write_wrl,
)
from kicad_mcp.threed.generate import (
    body_for_spec,
    generate_and_attach,
    generate_body,
)
from kicad_mcp.threed.resolve import FootprintSpec


TOL = 1e-4


# --- fixtures -------------------------------------------------------------


_MOD_TWOSPACE = """\
(footprint "U1_SOIC8" (version 20240108) (generator pcbnew)
  (layer F.Cu)
  (attr smd)
  (fp_line (start -2.5 -2.0) (end 2.5 2.0) (layer F.CrtYd) (width 0.05))
  (pad 1 smd rect (at -2.5 -1.905) (size 0.6 1.5) (layers F.Cu F.Mask F.Paste))
  (pad 8 smd rect (at 2.5 1.905) (size 0.6 1.5) (layers F.Cu F.Mask F.Paste))
)
"""


@pytest.fixture
def soic_mod(tmp_path: Path) -> Path:
    p = tmp_path / "U1_SOIC8.kicad_mod"
    p.write_text(_MOD_TWOSPACE)
    return p


# --- primitive bbox correctness -------------------------------------------


def test_extruded_prism_box_bbox():
    # A 2x4 rectangle extruded 1mm, standoff 0.1.
    prism = extruded_prism(
        [(-1, -2), (1, -2), (1, 2), (-1, 2)],
        height_mm=1.0,
        standoff_mm=0.1,
    )
    (x0, y0, z0), (x1, y1, z1) = prism.bbox
    assert abs((x1 - x0) - 2.0) < TOL
    assert abs((y1 - y0) - 4.0) < TOL
    assert abs((z1 - z0) - 1.0) < TOL
    assert abs(z0 - 0.1) < TOL
    # 4 bottom + 4 top verts; 1 bottom + 1 top + 4 side faces.
    assert len(prism.vertices) == 8
    assert len(prism.faces) == 6


def test_rectangular_body_bbox_no_leads():
    g = rectangular_body(
        body_length_mm=4.9,
        body_width_mm=3.9,
        body_height_mm=1.5,
        standoff_mm=0.1,
        pin1_chamfer_mm=0.0,
    )
    ex, ey, ez = g.extents
    assert abs(ex - 4.9) < TOL
    assert abs(ey - 3.9) < TOL
    assert abs(ez - 1.5) < TOL
    assert g.shape == "rect"


def test_rectangular_body_chamfer_adds_vertex():
    plain = rectangular_body(body_length_mm=5, body_width_mm=4, body_height_mm=1)
    chamf = rectangular_body(
        body_length_mm=5, body_width_mm=4, body_height_mm=1, pin1_chamfer_mm=0.5
    )
    # Chamfer turns the 4-gon profile into a 5-gon: +1 vertex per ring.
    assert len(chamf.vertices) == len(plain.vertices) + 2
    # Bbox is unchanged by a corner chamfer.
    assert all(abs(a - b) < TOL for a, b in zip(plain.extents, chamf.extents))


def test_rectangular_body_leads_extend_y_bbox():
    g = rectangular_body(
        body_length_mm=4.9,
        body_width_mm=3.9,
        body_height_mm=1.5,
        lead_count_per_side=4,
        lead_pitch_mm=1.27,
        lead_width_mm=0.5,
        lead_length_mm=0.6,
    )
    ex, ey, ez = g.extents
    # X/Z unchanged; Y grows by lead_length on each side.
    assert abs(ex - 4.9) < TOL
    assert abs(ey - (3.9 + 2 * 0.6)) < TOL


def test_cylindrical_body_bbox_matches_diameter():
    g = cylindrical_body(diameter_mm=8.0, height_mm=10.0, standoff_mm=0.1)
    ex, ey, ez = g.extents
    assert abs(ex - 8.0) < TOL
    assert abs(ey - 8.0) < TOL
    assert abs(ez - 10.0) < TOL
    assert g.shape == "cyl"
    # segments rounded up to a multiple of 4.
    assert g.params["segments"] % 4 == 0


def test_cylindrical_segments_floor_and_round():
    g = cylindrical_body(diameter_mm=2.0, height_mm=1.0, segments=5)
    assert g.params["segments"] == 8  # floored to min 8


# --- WRL emit + round-trip self-validation --------------------------------


@pytest.mark.parametrize(
    "geom",
    [
        rectangular_body(body_length_mm=4.9, body_width_mm=3.9, body_height_mm=1.5),
        rectangular_body(
            body_length_mm=4.9, body_width_mm=3.9, body_height_mm=1.5,
            pin1_chamfer_mm=0.3, lead_count_per_side=4, lead_pitch_mm=1.27,
            lead_width_mm=0.5, lead_length_mm=0.6,
        ),
        cylindrical_body(diameter_mm=8.0, height_mm=10.0),
        extruded_prism([(-1, -1), (1, -1), (1, 1), (-1, 1)], height_mm=2.0),
    ],
    ids=["soic", "soic-leads", "cyl", "prism"],
)
def test_wrl_roundtrip_self_validates(geom: BodyGeometry):
    ok, warns = validate_wrl_geometry(geom, expected_extents=geom.extents)
    assert ok, f"self-validation failed: {warns}"


def test_wrl_header_and_indexedfaceset():
    g = cylindrical_body(diameter_mm=4.0, height_mm=2.0)
    text = g.to_wrl()
    assert text.startswith("#VRML V2.0 utf8")
    assert "IndexedFaceSet" in text
    assert "coordIndex" in text
    assert text.endswith("\n")


def test_parse_wrl_recovers_vertices_and_faces():
    g = rectangular_body(body_length_mm=5, body_width_mm=4, body_height_mm=1)
    parsed = parse_wrl(g.to_wrl())
    assert len(parsed.vertices) == len(g.vertices)
    assert len(parsed.faces) == len(g.faces)
    for a, b in zip(parsed.extents, g.extents):
        assert abs(a - b) < TOL


def test_face_indices_in_range():
    g = rectangular_body(
        body_length_mm=4.9, body_width_mm=3.9, body_height_mm=1.5,
        lead_count_per_side=4, lead_pitch_mm=1.27, lead_width_mm=0.5, lead_length_mm=0.6,
    )
    n = len(g.vertices)
    for face in g.faces:
        assert len(face) >= 3
        for idx in face:
            assert 0 <= idx < n


# --- determinism ----------------------------------------------------------


def test_wrl_byte_identical_across_runs(tmp_path: Path):
    spec = FootprintSpec(
        family_canonical="SOIC-8", pincount=8, pitch_mm=1.27,
        body_l_mm=4.9, body_w_mm=3.9, body_h_mm=1.5,
    )
    a = tmp_path / "a.wrl"
    b = tmp_path / "b.wrl"
    r1 = generate_body(spec, a)
    r2 = generate_body(spec, b)
    assert r1.ok and r2.ok
    assert a.read_bytes() == b.read_bytes()


def test_cylindrical_deterministic():
    g1 = cylindrical_body(diameter_mm=6.0, height_mm=4.0)
    g2 = cylindrical_body(diameter_mm=6.0, height_mm=4.0)
    assert g1.to_wrl() == g2.to_wrl()


# --- spec → primitive mapping ---------------------------------------------


@pytest.mark.parametrize(
    "family,expected_shape",
    [
        ("SOIC-8", "rect"),
        ("QFN-20", "rect"),
        ("QFP-44", "rect"),
        ("SOT-23", "rect"),
        ("TSSOP-16", "rect"),
        ("D_SOD-123", "rect"),
        ("TO-92", "cyl"),
        ("CP_Radial_D8.0mm", "cyl"),
        ("D_Radial_D5.0mm", "cyl"),
    ],
)
def test_spec_shape_mapping(family: str, expected_shape: str):
    spec = FootprintSpec(
        family_canonical=family, body_l_mm=5.0, body_w_mm=5.0, body_h_mm=2.0
    )
    g = body_for_spec(spec)
    assert g.shape == expected_shape


def test_spec_without_dims_uses_fallback():
    g = body_for_spec(FootprintSpec(family_canonical="WHATSIT-99"))
    ex, ey, ez = g.extents
    # Falls back to the small placeholder box (non-zero, finite).
    assert ex > 0 and ey > 0 and ez > 0
    assert g.shape == "rect"


def test_soic_spec_emits_leads():
    spec = FootprintSpec(
        family_canonical="SOIC-8", pincount=8, pitch_mm=1.27,
        body_l_mm=4.9, body_w_mm=3.9, body_h_mm=1.5,
    )
    g = body_for_spec(spec)
    # With leads the Y extent exceeds the bare body width.
    assert g.extents[1] > 3.9


# --- generate + attach integration ----------------------------------------


def test_generate_body_self_valid(tmp_path: Path):
    spec = FootprintSpec(
        family_canonical="QFN-20", pincount=20, pitch_mm=0.5,
        body_l_mm=4.0, body_w_mm=4.0, body_h_mm=0.9,
    )
    r = generate_body(spec, tmp_path / "qfn.wrl")
    assert r.ok
    assert r.self_valid, r.warnings
    assert r.wrl_path.is_file()
    assert r.wrl_path.read_text().startswith("#VRML V2.0 utf8")


def test_generate_and_attach_writes_model_block(soic_mod: Path):
    spec = FootprintSpec(
        family_canonical="SOIC-8", pincount=8, pitch_mm=1.27,
        body_l_mm=4.9, body_w_mm=3.9, body_h_mm=1.5,
    )
    r = generate_and_attach(spec, soic_mod)
    assert r.ok, r.error
    assert r.self_valid, r.warnings
    assert r.attach is not None and r.attach.ok
    # The .wrl was written next to the footprint.
    wrl = soic_mod.with_suffix(".wrl")
    assert wrl.is_file()
    # And the footprint now references it via a (model …) block.
    text = soic_mod.read_text()
    assert "(model " in text
    assert "U1_SOIC8.wrl" in text
    # Footprint S-expr stays balanced.
    assert text.count("(") == text.count(")")


def test_generate_and_attach_idempotent(soic_mod: Path):
    spec = FootprintSpec(family_canonical="SOIC-8", body_l_mm=4.9, body_w_mm=3.9, body_h_mm=1.5)
    generate_and_attach(spec, soic_mod)
    once = soic_mod.read_text()
    r2 = generate_and_attach(spec, soic_mod)
    assert r2.attach is not None and r2.attach.replaced_existing
    twice = soic_mod.read_text()
    # Idempotent: re-running replaces, doesn't duplicate.
    assert once.count("(model ") == 1
    assert twice.count("(model ") == 1


# --- STEP stub honesty -----------------------------------------------------


def test_write_step_is_honest_stub(tmp_path: Path):
    g = cylindrical_body(diameter_mm=4.0, height_mm=2.0)
    with pytest.raises(StepNotImplemented):
        write_step(g, tmp_path / "x.step")
    # Crucially: no invalid .step file left behind.
    assert not (tmp_path / "x.step").exists()


# --- validation rejects bad expectations -----------------------------------


def test_validate_flags_wrong_expected_extents():
    g = rectangular_body(body_length_mm=5, body_width_mm=4, body_height_mm=1)
    ok, warns = validate_wrl_geometry(g, expected_extents=(99.0, 4.0, 1.0))
    assert not ok
    assert any("extent != requested" in w for w in warns)


# --- FreeCAD / DriftPin oracle (skip-guarded) ------------------------------


def _freecad_available() -> bool:
    # The oracle imports FreeCAD + Mesh IN-PROCESS, so only an importable
    # module qualifies. A `freecadcmd` binary on PATH is NOT sufficient:
    # it can't make `import FreeCAD` work in this interpreter, and the
    # subprocess route was probed (2026-06-10, FreeCAD 1.1.0 AppImage)
    # and its Mesh module rejects WRL ("File format not supported") —
    # so the binary alone can't run this oracle either.
    return importlib.util.find_spec("FreeCAD") is not None


@pytest.mark.skipif(not _freecad_available(), reason="FreeCAD/DriftPin oracle not installed")
def test_freecad_oracle_bbox_matches(tmp_path: Path):  # pragma: no cover - env-dependent
    import FreeCAD  # type: ignore
    import Mesh  # type: ignore

    g = rectangular_body(body_length_mm=4.9, body_width_mm=3.9, body_height_mm=1.5)
    wrl = write_wrl(g, tmp_path / "oracle.wrl")
    doc = FreeCAD.newDocument("oracle")
    Mesh.insert(str(wrl), doc.Name)
    bb = doc.Objects[0].Mesh.BoundBox
    assert abs(bb.XLength - 4.9) < 1e-2
    assert abs(bb.YLength - 3.9) < 1e-2
    assert abs(bb.ZLength - 1.5) < 1e-2


# --- SR-93 session 3: generated-vs-vendor provenance --------------------------


def test_generate_and_attach_provenance_generated(soic_mod: Path):
    """Default path (no index, no STEP): the WRL is attached and provenance
    says so — the result proves the model is a parametric approximation."""
    spec = FootprintSpec(
        family_canonical="SOIC-8", body_l_mm=4.9, body_w_mm=3.9, body_h_mm=1.5,
    )
    r = generate_and_attach(spec, soic_mod)
    assert r.ok
    assert r.step_path is None
    assert r.provenance is not None
    assert r.provenance.source == "generated"
    assert r.provenance.model_path == r.wrl_path
    assert r.provenance.detail["formats"] == ("wrl",)


def test_generate_and_attach_vendor_wins(soic_mod: Path, tmp_path: Path):
    """A model-index hit resolves the VENDOR model: it is attached directly,
    nothing is synthesised, and provenance records the index entry."""
    from kicad_mcp.threed.index import ModelEntry

    vendor = tmp_path / "vendor" / "FAKE123.step"
    vendor.parent.mkdir()
    vendor.write_text("ISO-10303-21; /* fake vendor body */")
    index = {"FAKE123": [ModelEntry(
        path=vendor, stem="FAKE123", library="Fake.3dshapes",
        source="kicad_bundled",
    )]}
    spec = FootprintSpec(
        family_canonical="SOIC-8", part_number="FAKE123",
        body_l_mm=4.9, body_w_mm=3.9, body_h_mm=1.5,
    )
    r = generate_and_attach(spec, soic_mod, model_index=index)
    assert r.ok, r.error
    assert r.shape == "vendor"
    assert r.wrl_path is None
    assert not soic_mod.with_suffix(".wrl").exists()
    assert r.provenance is not None
    assert r.provenance.source == "vendor"
    assert r.provenance.model_path == vendor
    assert r.provenance.detail["index_source"] == "kicad_bundled"
    assert "FAKE123.step" in soic_mod.read_text()


def test_generate_and_attach_index_miss_falls_back(soic_mod: Path):
    """An index with no hit for this spec degrades to the generated path."""
    spec = FootprintSpec(
        family_canonical="SOIC-8", body_l_mm=4.9, body_w_mm=3.9, body_h_mm=1.5,
    )
    r = generate_and_attach(spec, soic_mod, model_index={})
    assert r.ok
    assert r.provenance is not None and r.provenance.source == "generated"
    assert soic_mod.with_suffix(".wrl").is_file()


def test_generate_and_attach_emit_step(soic_mod: Path):
    """emit_step=True attaches the parametric STEP solid (kernel present) or
    degrades to the WRL with a warning (kernel absent) — never fails."""
    from kicad_mcp.threed.solids import solids_available

    spec = FootprintSpec(
        family_canonical="SOIC-8", pincount=8, pitch_mm=1.27,
        body_l_mm=4.9, body_w_mm=3.9, body_h_mm=1.5,
    )
    r = generate_and_attach(spec, soic_mod, emit_step=True)
    assert r.ok, r.error
    assert r.provenance is not None and r.provenance.source == "generated"
    text = soic_mod.read_text()
    if solids_available():
        assert r.step_path is not None and r.step_path.is_file()
        assert r.provenance.detail["formats"] == ("wrl", "step")
        assert r.provenance.detail["geometry_hash"]
        assert "U1_SOIC8.step" in text
    else:
        assert r.step_path is None
        assert any("no kernel" in w for w in r.warnings)
        assert "U1_SOIC8.wrl" in text
    # WRL is emitted either way (bundle keeps the kernel-free render).
    assert soic_mod.with_suffix(".wrl").is_file()


def test_generate_and_attach_emit_step_cylindrical(soic_mod: Path):
    """The session-2 cylindrical family flows through the same attach path."""
    from kicad_mcp.threed.solids import solids_available

    if not solids_available():
        import pytest
        pytest.skip("[solids] extra not installed")
    spec = FootprintSpec(
        family_canonical="CP_Radial_D8.0mm", body_l_mm=8.0, body_h_mm=10.0,
    )
    r = generate_and_attach(spec, soic_mod, emit_step=True)
    assert r.ok, r.error
    assert r.shape == "cyl"
    assert r.step_path is not None and r.step_path.is_file()
    assert r.provenance is not None
    assert r.provenance.model_path == r.step_path

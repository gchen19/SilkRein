"""Tests for kicad_mcp.threed.solids — parametric STEP solids (issue SR-93 s1).

Covers:
- the SolidBackend seam builds each box-family package as ONE closed, valid,
  manifold solid whose bbox equals the WRL mesh's bbox for the same spec,
- golden geometry-hash fixtures per covered package (kernel-measured
  properties, not raw STEP bytes),
- determinism: byte-stable normalised STEP across two in-process runs AND
  across two separate interpreter invocations (the AP214 FILE_NAME timestamp
  is pinned at export),
- round-trip: the exported STEP re-imports as a valid single solid with the
  spec's dimensions,
- the self-check is loud: a bbox/validity failure raises
  SolidValidationError and leaves no file behind,
- graceful degrade: without the [solids] extra the module imports,
  solids_available() is False, get_solid_backend() raises with an install
  hint, and the .wrl path is untouched (proven in-process via an import
  block AND in a fresh interpreter with build123d blocked).

Kernel-dependent tests skip cleanly when the [solids] extra is absent.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from kicad_mcp.threed import solids as solids_mod
from kicad_mcp.threed.generate import body_for_spec, generate_body, rect_body_params
from kicad_mcp.threed.resolve import FootprintSpec
from kicad_mcp.threed.solids import (
    SolidValidationError,
    SolidsUnavailable,
    generate_step_solid,
    geometry_hash,
    get_solid_backend,
    solid_for_spec,
    solids_available,
    step_fingerprint,
    validate_solid,
)

requires_solids = pytest.mark.skipif(
    not solids_available(),
    reason="[solids] extra not installed (pip install -e './kicad_mcp[solids]')",
)

TOL = 1e-4


# One fixture spec per covered box-family package.
PACKAGES: dict[str, FootprintSpec] = {
    "SOIC-8": FootprintSpec(
        family_canonical="SOIC-8", pincount=8, pitch_mm=1.27,
        body_l_mm=4.9, body_w_mm=3.9, body_h_mm=1.5,
    ),
    "SOP-16": FootprintSpec(
        family_canonical="SOP-16", pincount=16, pitch_mm=1.27,
        body_l_mm=10.3, body_w_mm=7.5, body_h_mm=2.3,
    ),
    "QFN-20": FootprintSpec(
        family_canonical="QFN-20-1EP", pincount=20, pitch_mm=0.5,
        body_l_mm=4.0, body_w_mm=4.0, body_h_mm=0.9,
    ),
    "QFP-32": FootprintSpec(
        family_canonical="QFP-32", pincount=32, pitch_mm=0.8,
        body_l_mm=7.0, body_w_mm=7.0, body_h_mm=1.4,
    ),
    "SOT-23": FootprintSpec(
        family_canonical="SOT-23", pincount=3, pitch_mm=0.95,
        body_l_mm=2.9, body_w_mm=1.3, body_h_mm=1.1,
    ),
    "DFN-8": FootprintSpec(
        family_canonical="DFN-8-1EP", pincount=8, pitch_mm=0.65,
        body_l_mm=3.0, body_w_mm=3.0, body_h_mm=0.8,
    ),
    "TSSOP-14": FootprintSpec(
        family_canonical="TSSOP-14", pincount=14, pitch_mm=0.65,
        body_l_mm=5.0, body_w_mm=4.4, body_h_mm=1.2,
    ),
}

# Golden geometry hashes (kernel-measured: solid count, topology counts,
# volume, bbox — see solids.geometry_hash). These survive STEP header/writer
# churn but WILL move on a deliberate geometry change or a kernel-version
# bump that alters tessellation-independent topology; regenerate via
# `geometry_hash(backend, solid_for_spec(spec, backend))` and eyeball the
# bbox/volume delta before re-baselining.
GOLDEN_GEOMETRY_HASHES = {
    "SOIC-8": "122dcdef22728ac8",
    "SOP-16": "f69e9b73f88e8c83",
    "QFN-20": "cb365e8212c12596",
    "QFP-32": "2ef6fbc7e0dec118",
    "SOT-23": "051c82bf33798b55",
    "DFN-8": "938deca515d22577",
    "TSSOP-14": "c9203aa3be8ee35e",
}


# --- seam + end-to-end generation -------------------------------------------


@requires_solids
@pytest.mark.parametrize("name", sorted(PACKAGES))
def test_box_family_generates_valid_single_solid(name: str, tmp_path: Path):
    spec = PACKAGES[name]
    r = generate_step_solid(spec, tmp_path / f"{name}.step")
    assert r.ok and r.self_valid, r
    assert r.step_path is not None and r.step_path.exists()
    assert r.solid_count == 1
    assert r.volume_mm3 > 0
    # ISO-10303-21 shell, not junk.
    head = r.step_path.read_text()[:200]
    assert head.startswith("ISO-10303-21")


@requires_solids
@pytest.mark.parametrize("name", sorted(PACKAGES))
def test_solid_bbox_matches_wrl_mesh(name: str):
    """The STEP solid and the WRL mesh are two serialisations of the same
    spec-derived numbers — their bounding boxes must agree exactly."""
    spec = PACKAGES[name]
    backend = get_solid_backend()
    shape = solid_for_spec(spec, backend)
    mesh = body_for_spec(spec)
    for got_c, want_c in zip(backend.bbox(shape), mesh.bbox):
        for got, want in zip(got_c, want_c):
            assert abs(got - want) < TOL


@requires_solids
@pytest.mark.parametrize("name", sorted(PACKAGES))
def test_golden_geometry_hash(name: str):
    backend = get_solid_backend()
    shape = solid_for_spec(PACKAGES[name], backend)
    assert geometry_hash(backend, shape) == GOLDEN_GEOMETRY_HASHES[name]


@requires_solids
def test_soic8_solid_has_real_dimensions(tmp_path: Path):
    """The quality bar: an emitted SOIC-8 STEP re-imports as a valid closed
    solid with the spec's real dimensions."""
    spec = PACKAGES["SOIC-8"]
    r = generate_step_solid(spec, tmp_path / "soic8.step")
    backend = get_solid_backend()
    imported = backend.import_step(r.step_path)
    assert backend.solid_count(imported) == 1
    assert backend.is_valid_solid(imported)
    (x0, y0, z0), (x1, y1, z1) = backend.bbox(imported)
    assert abs((x1 - x0) - 4.9) < TOL                 # body length
    assert abs((y1 - y0) - (3.9 + 2 * 0.6)) < TOL     # width + lead stubs
    assert abs(z0 - 0.0) < TOL                        # leads touch the board
    assert abs(z1 - (0.1 + 1.5)) < TOL                # standoff + body height


@requires_solids
@pytest.mark.parametrize("name", ["QFN-20", "SOT-23"])
def test_round_trip_reimport(name: str, tmp_path: Path):
    spec = PACKAGES[name]
    r = generate_step_solid(spec, tmp_path / f"{name}.step")
    backend = get_solid_backend()
    imported = backend.import_step(r.step_path)
    assert backend.solid_count(imported) == 1
    assert backend.is_valid_solid(imported)
    assert abs(backend.volume_mm3(imported) - r.volume_mm3) < 1e-6
    for got_c, want_c in zip(backend.bbox(imported), r.bbox):
        for got, want in zip(got_c, want_c):
            assert abs(got - want) < TOL


@requires_solids
def test_qfn_lead_row_clamped_to_body():
    """QFN-20 on a 4 mm body at 0.5 mm pitch can't hold 10 stubs per side;
    the shared derivation clamps so no lead floats past the body corners
    (which the solid self-check would refuse as a disconnected solid)."""
    params = rect_body_params(PACKAGES["QFN-20"])
    assert params["lead_count_per_side"] == 8
    span = (params["lead_count_per_side"] - 1) * params["lead_pitch_mm"]
    assert span + params["lead_width_mm"] <= params["body_length_mm"]


# --- determinism --------------------------------------------------------------


@requires_solids
def test_step_deterministic_in_process(tmp_path: Path):
    spec = PACKAGES["SOIC-8"]
    r1 = generate_step_solid(spec, tmp_path / "a.step")
    r2 = generate_step_solid(spec, tmp_path / "b.step")
    # Normalised fingerprint identical…
    assert r1.fingerprint == r2.fingerprint
    assert step_fingerprint(r1.step_path) == step_fingerprint(r2.step_path)
    # …and, because the FILE_NAME timestamp is pinned at export and OCP does
    # not embed the output path, the raw bytes are identical too.
    assert (tmp_path / "a.step").read_bytes() == (tmp_path / "b.step").read_bytes()
    assert r1.geometry_hash == r2.geometry_hash


_DETERMINISM_SNIPPET = """
import sys
from pathlib import Path
from kicad_mcp.threed.solids import generate_step_solid, step_fingerprint
from kicad_mcp.threed.resolve import FootprintSpec
spec = FootprintSpec(
    family_canonical="SOIC-8", pincount=8, pitch_mm=1.27,
    body_l_mm=4.9, body_w_mm=3.9, body_h_mm=1.5,
)
r = generate_step_solid(spec, Path(sys.argv[1]))
print(step_fingerprint(r.step_path))
"""


@requires_solids
def test_step_deterministic_across_interpreters(tmp_path: Path):
    """Same spec → same normalised STEP hash from two fresh interpreters
    (catches any hidden clock/PYTHONHASHSEED/global-state dependence)."""
    prints = []
    for run in ("run1", "run2"):
        out = tmp_path / f"{run}.step"
        proc = subprocess.run(
            [sys.executable, "-c", _DETERMINISM_SNIPPET, str(out)],
            capture_output=True, text=True, timeout=300,
        )
        assert proc.returncode == 0, proc.stderr
        prints.append(proc.stdout.strip())
    assert prints[0] == prints[1]
    # And the fresh-interpreter output matches this process's output.
    r = generate_step_solid(PACKAGES["SOIC-8"], tmp_path / "inproc.step")
    assert r.fingerprint == prints[0]


# --- self-check is loud --------------------------------------------------------


@requires_solids
def test_validate_solid_flags_wrong_bbox():
    backend = get_solid_backend()
    shape = solid_for_spec(PACKAGES["SOIC-8"], backend)
    wrong = ((0.0, 0.0, 0.0), (99.0, 99.0, 99.0))
    check = validate_solid(backend, shape, expected_bbox=wrong)
    assert not check.ok
    assert any("bbox" in w for w in check.warnings)


@requires_solids
def test_generate_refuses_to_write_on_selfcheck_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Failure = loud error, not a bad file: doctor the dimension oracle so
    the bbox check must fail, then assert we raise and leave nothing behind."""
    wrong_spec = FootprintSpec(
        family_canonical="SOIC-8", body_l_mm=99.0, body_w_mm=99.0, body_h_mm=9.0
    )
    monkeypatch.setattr(
        solids_mod, "body_for_spec", lambda spec: body_for_spec(wrong_spec)
    )
    out = tmp_path / "bad.step"
    with pytest.raises(SolidValidationError):
        generate_step_solid(PACKAGES["SOIC-8"], out)
    assert not out.exists()


@requires_solids
def test_bad_dims_return_error_result(tmp_path: Path):
    backend = get_solid_backend()
    with pytest.raises(ValueError):
        solids_mod.box_family_solid(
            backend, body_length_mm=-1.0, body_width_mm=4.0, body_height_mm=1.0
        )


# --- cylindrical family (session 2) ------------------------------------------


# One fixture spec per covered cylindrical package (issue SR-93 session 2).
CYL_PACKAGES: dict[str, FootprintSpec] = {
    "CP_Radial-D8": FootprintSpec(
        family_canonical="CP_Radial_D8.0mm", body_l_mm=8.0, body_h_mm=10.0,
    ),
    "TO-92": FootprintSpec(
        family_canonical="TO-92", pincount=3, pitch_mm=1.27,
        body_l_mm=4.6, body_w_mm=4.6, body_h_mm=5.2,
    ),
    "D_Radial-D2": FootprintSpec(
        family_canonical="D_Radial_D2.0mm", body_l_mm=2.0, body_h_mm=3.8,
    ),
}

# Same contract as GOLDEN_GEOMETRY_HASHES above (kernel-measured, header-
# independent); re-baseline deliberately, never blindly.
GOLDEN_CYL_GEOMETRY_HASHES = {
    "CP_Radial-D8": "b0bfbac1ba7c4a89",
    "TO-92": "f9a39bbe93c4e6ec",
    "D_Radial-D2": "e703e912e6c03506",
}


@requires_solids
@pytest.mark.parametrize("name", sorted(CYL_PACKAGES))
def test_cylindrical_family_generates_valid_single_solid(
    name: str, tmp_path: Path,
):
    spec = CYL_PACKAGES[name]
    r = generate_step_solid(spec, tmp_path / f"{name}.step")
    assert r.ok and r.self_valid, r
    assert r.step_path is not None and r.step_path.exists()
    assert r.solid_count == 1
    assert r.volume_mm3 > 0
    head = r.step_path.read_text()[:200]
    assert head.startswith("ISO-10303-21")


@requires_solids
@pytest.mark.parametrize("name", sorted(CYL_PACKAGES))
def test_cylindrical_bbox_matches_wrl_mesh(name: str):
    """The TRUE kernel cylinder and the WRL n-gon prism must agree on bbox:
    the prism's segment count is a multiple of 4, so both span exactly
    ``±diameter/2`` in X/Y and ``standoff..standoff+height`` in Z."""
    spec = CYL_PACKAGES[name]
    backend = get_solid_backend()
    shape = solid_for_spec(spec, backend)
    mesh = body_for_spec(spec)
    for got_c, want_c in zip(backend.bbox(shape), mesh.bbox):
        for got, want in zip(got_c, want_c):
            assert abs(got - want) < TOL


@requires_solids
def test_cylinder_is_true_cylinder_not_prism():
    """The STEP body is a real cylinder (3 faces: wall + 2 caps), not the
    WRL's 32-gon prism (34 faces) — the whole point of the kernel path."""
    backend = get_solid_backend()
    shape = solid_for_spec(CYL_PACKAGES["CP_Radial-D8"], backend)
    faces, _edges, _verts = backend.topology_counts(shape)
    assert faces == 3
    import math
    r_mm, h_mm = 4.0, 10.0
    assert abs(backend.volume_mm3(shape) - math.pi * r_mm**2 * h_mm) < 1e-6


@requires_solids
@pytest.mark.parametrize("name", sorted(CYL_PACKAGES))
def test_cylindrical_golden_geometry_hash(name: str):
    backend = get_solid_backend()
    shape = solid_for_spec(CYL_PACKAGES[name], backend)
    want = GOLDEN_CYL_GEOMETRY_HASHES[name]
    assert want is not None, "golden not recorded"
    assert geometry_hash(backend, shape) == want


@requires_solids
def test_cylindrical_round_trip_reimport(tmp_path: Path):
    spec = CYL_PACKAGES["CP_Radial-D8"]
    r = generate_step_solid(spec, tmp_path / "cap.step")
    backend = get_solid_backend()
    imported = backend.import_step(r.step_path)
    assert backend.solid_count(imported) == 1
    assert backend.is_valid_solid(imported)
    for got_c, want_c in zip(backend.bbox(imported), r.bbox):
        for got, want in zip(got_c, want_c):
            assert abs(got - want) < TOL


# --- graceful degrade (run WITHOUT the kernel too) -------------------------------


def test_degrade_in_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Simulate a machine without the [solids] extra: block the kernel
    import and prove feature-detection + the .wrl path are unaffected."""
    monkeypatch.setitem(sys.modules, "build123d", None)  # import → ImportError

    assert solids_available() is False
    with pytest.raises(SolidsUnavailable) as exc:
        get_solid_backend()
    assert "./kicad_mcp[solids]" in str(exc.value)

    # The .wrl path never touches the kernel.
    r = generate_body(PACKAGES["SOIC-8"], tmp_path / "soic8.wrl")
    assert r.ok and r.self_valid, r.warnings
    assert (tmp_path / "soic8.wrl").exists()


_DEGRADE_SNIPPET = """
import sys

class _Blocker:
    def find_spec(self, name, path=None, target=None):
        if name == "build123d" or name.startswith("build123d."):
            raise ImportError("build123d blocked (degrade test)")
        return None

sys.meta_path.insert(0, _Blocker())

# kicad_mcp.threed must import fine with the kernel unimportable…
from kicad_mcp.threed import generate_body, solids_available, get_solid_backend
from kicad_mcp.threed.bodies import StepNotImplemented, write_step
from kicad_mcp.threed.resolve import FootprintSpec
from kicad_mcp.threed.solids import SolidsUnavailable

assert not solids_available()
try:
    get_solid_backend()
except SolidsUnavailable:
    pass
else:
    raise AssertionError("get_solid_backend() should raise without kernel")

# …and the .wrl path must be fully functional.
from pathlib import Path
import tempfile
d = Path(tempfile.mkdtemp())
spec = FootprintSpec(
    family_canonical="SOIC-8", pincount=8, pitch_mm=1.27,
    body_l_mm=4.9, body_w_mm=3.9, body_h_mm=1.5,
)
r = generate_body(spec, d / "s.wrl")
assert r.ok and r.self_valid, r.warnings

# Mesh->STEP stays the honest stub.
try:
    write_step(r.geometry, d / "s.step")
except StepNotImplemented:
    pass
else:
    raise AssertionError("write_step should still raise StepNotImplemented")
assert not (d / "s.step").exists()
print("DEGRADE-OK")
"""


def test_degrade_fresh_interpreter_without_kernel():
    """Full proof in a fresh interpreter: with build123d unimportable,
    kicad_mcp.threed imports, WRL generation works, and the mesh→STEP stub
    stays honest. This is the machine-without-the-extra story."""
    proc = subprocess.run(
        [sys.executable, "-c", _DEGRADE_SNIPPET],
        capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    assert "DEGRADE-OK" in proc.stdout

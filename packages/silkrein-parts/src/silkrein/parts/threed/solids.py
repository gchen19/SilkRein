"""Real parametric STEP solids for package bodies (issue SR-93, session 1).

V2 (:mod:`.bodies` / :mod:`.generate`) synthesises WRL meshes with no CAD
kernel — renderable in KiCad's 3D viewer but useless to a mechanical
pipeline (no interference check, no enclosure fit). This module closes the
box-family half of that gap: the same spec-derived parameters
(:func:`.generate.rect_body_params`) are built as a **real closed solid**
through an in-process OpenCASCADE kernel and exported as AP214 STEP.

Kernel choice (per the SR-93 scoping decision): an **in-process binding behind
the optional ``[solids]`` extra** (``pip install -e './kicad_mcp[solids]'``), NOT
the DriftPin MCP — an MCP server can't be a pytest dependency, and the V2
determinism/validation contract must be enforceable in CI. The family →
primitive mapping is written once against a thin :class:`SolidBackend` seam
so a DriftPin-driven interactive session (or cadquery) can slot in as an
alternate backend later without touching the mapping.

The concrete backend is **build123d** (OCP / OpenCASCADE wheels). It is
imported lazily — this module, and all of :mod:`kicad_mcp.threed`, imports
fine on a machine without the extra; feature-detect with
:func:`solids_available` and get a clear :class:`SolidsUnavailable` (with
the install hint) from :func:`get_solid_backend` when it's missing. The
``.wrl`` path is untouched either way.

Fidelity note (session 1 of SR-93): leads are the same board-plane box stubs
the WRL mesh uses (via :func:`.bodies.lead_rects`) — recognisable and
dimensionally bounded, but not swept gull-wing profiles. Session 2 adds the
cylindrical family (:func:`cylindrical_family_solid` — CP_Radial / TO-92 /
D_Radial as a TRUE kernel cylinder where the WRL path approximates with an
n-gon prism; bbox parity is exact because the prism's segment count is
rounded to a multiple of 4). Swept gull-wing lead fidelity stays open.
Attach + generated-vs-vendor provenance (session 3) lives in
:func:`.generate.generate_and_attach`.

Determinism: geometry depends only on the spec. The classic STEP trap is the
AP214 ``FILE_NAME`` header timestamp — we pin it to the epoch at export time
(``timestamp=`` on the writer), so the emitted file is byte-stable for a
given spec + kernel version. :func:`step_fingerprint` additionally hashes
with the whole ``FILE_NAME`` statement normalised, defensively, and
:func:`geometry_hash` fingerprints kernel-measured properties (solid count,
topology counts, volume, bbox) for goldens that shouldn't care about header
bytes at all.

Every generated solid is self-checked (:func:`validate_solid`) before the
file is written: kernel validity + manifoldness, exactly one fused solid,
positive volume, and bbox equal to the WRL mesh's bbox for the same spec
(the two share their profile math, so this pins the solid to the ``*_mm``
dims the spec requested). Failure raises :class:`SolidValidationError` —
a loud error, never a bad file on disk.
"""

from __future__ import annotations

import hashlib
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Sequence

from .bodies import (
    DEFAULT_LEAD_HEIGHT_MM,
    lead_rects,
    rect_body_profile,
)
from .generate import (
    _is_cylindrical,
    body_for_spec,
    cyl_body_params,
    rect_body_params,
)
from .resolve import FootprintSpec

Vec3 = tuple[float, float, float]

# Opaque kernel shape. Each backend returns/accepts its own native type;
# callers must treat it as a token and only hand it back to the same backend.
SolidHandle = Any

# Pinned FILE_NAME timestamp: STEP headers embed the wall clock by default,
# which is the known STEP-determinism trap. Epoch, ISO-8601, no zone.
_STEP_EPOCH_TIMESTAMP = "1970-01-01T00:00:00"

_INSTALL_HINT = (
    "No CAD kernel available for STEP solid generation. Install the "
    "optional extra: pip install -e './kicad_mcp[solids]' (brings build123d, "
    "which wraps the OCP OpenCASCADE wheels — a large download). The .wrl "
    "parametric path (threed.generate) works without it."
)


class SolidsUnavailable(RuntimeError):
    """The ``[solids]`` extra (CAD kernel) is not installed."""


class SolidValidationError(RuntimeError):
    """A generated solid failed its self-check. No file was written."""


def solids_available() -> bool:
    """Feature-detect the CAD kernel without importing it at module load."""
    try:
        import build123d  # noqa: F401
    except Exception:
        return False
    return True


# ---------------------------------------------------------------------------
# The seam
# ---------------------------------------------------------------------------


class SolidBackend(ABC):
    """The operations the V2 family → solid mapping needs, and nothing more.

    Primitives + booleans + placement + STEP I/O + inspection. The pin-1
    chamfer enters through :meth:`extrude_polygon` (the chamfered outline
    from :func:`.bodies.rect_body_profile`) rather than a face-chamfer op —
    that keeps the solid's profile literally the same polygon the WRL mesh
    extrudes. Implementations must be deterministic: same calls, same
    geometry, no clock/random.
    """

    name: str = "abstract"

    # --- primitives ---------------------------------------------------------

    @abstractmethod
    def box(
        self, x0: float, y0: float, z0: float, x1: float, y1: float, z1: float
    ) -> SolidHandle:
        """Axis-aligned box spanning the two corners (mm)."""

    @abstractmethod
    def cylinder(
        self,
        *,
        diameter_mm: float,
        z0_mm: float,
        z1_mm: float,
        cx_mm: float = 0.0,
        cy_mm: float = 0.0,
    ) -> SolidHandle:
        """Vertical (Z-axis) cylinder. Session-2 families need this; the
        seam carries it now so the cylindrical mapping lands backend-free."""

    @abstractmethod
    def extrude_polygon(
        self,
        profile_xy: Sequence[tuple[float, float]],
        *,
        z0_mm: float,
        z1_mm: float,
    ) -> SolidHandle:
        """Extrude a closed XY polygon (ordered vertices, implicit closing
        edge) from ``z0_mm`` up to ``z1_mm``."""

    # --- booleans / placement -----------------------------------------------

    @abstractmethod
    def union(self, shapes: Sequence[SolidHandle]) -> SolidHandle:
        """Fuse ``shapes`` into one shape (touching solids merge)."""

    @abstractmethod
    def translate(
        self, shape: SolidHandle, dx: float, dy: float, dz: float
    ) -> SolidHandle:
        """Return ``shape`` translated by the given mm offsets."""

    # --- STEP I/O -------------------------------------------------------------

    @abstractmethod
    def export_step(self, shape: SolidHandle, out_path: Path | str) -> Path:
        """Write AP214 STEP with a **pinned header timestamp** (never the
        wall clock). Returns the path."""

    @abstractmethod
    def import_step(self, path: Path | str) -> SolidHandle:
        """Read a STEP file back (round-trip verification)."""

    # --- inspection -----------------------------------------------------------

    @abstractmethod
    def is_valid_solid(self, shape: SolidHandle) -> bool:
        """Kernel validity (BRepCheck) + manifold/watertight."""

    @abstractmethod
    def solid_count(self, shape: SolidHandle) -> int:
        """Number of distinct solids in ``shape``."""

    @abstractmethod
    def bbox(self, shape: SolidHandle) -> tuple[Vec3, Vec3]:
        """``((xmin,ymin,zmin), (xmax,ymax,zmax))`` in mm."""

    @abstractmethod
    def volume_mm3(self, shape: SolidHandle) -> float:
        """Total enclosed volume in mm^3."""

    @abstractmethod
    def topology_counts(self, shape: SolidHandle) -> tuple[int, int, int]:
        """``(faces, edges, vertices)`` — cheap structural fingerprint."""


# ---------------------------------------------------------------------------
# build123d backend
# ---------------------------------------------------------------------------


def _truthy(attr: Any) -> bool:
    """build123d flipped ``is_valid``/``is_manifold`` from methods to
    properties across versions; accept either."""
    return bool(attr() if callable(attr) else attr)


class Build123dBackend(SolidBackend):
    """The library backend: build123d over the OCP OpenCASCADE wheels."""

    name = "build123d"

    def __init__(self) -> None:
        try:
            import build123d as bd
        except ImportError as exc:
            raise SolidsUnavailable(_INSTALL_HINT) from exc
        self._bd = bd

    # --- primitives ---------------------------------------------------------

    def box(self, x0, y0, z0, x1, y1, z1):
        bd = self._bd
        return bd.Pos((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2) * bd.Box(
            x1 - x0, y1 - y0, z1 - z0
        )

    def cylinder(self, *, diameter_mm, z0_mm, z1_mm, cx_mm=0.0, cy_mm=0.0):
        bd = self._bd
        return bd.Pos(cx_mm, cy_mm, (z0_mm + z1_mm) / 2) * bd.Cylinder(
            diameter_mm / 2.0, z1_mm - z0_mm
        )

    def extrude_polygon(self, profile_xy, *, z0_mm, z1_mm):
        bd = self._bd
        face = bd.Polygon(*profile_xy, align=None)
        return bd.Pos(0, 0, z0_mm) * bd.extrude(face, amount=z1_mm - z0_mm)

    # --- booleans / placement -----------------------------------------------

    def union(self, shapes):
        it = iter(shapes)
        try:
            acc = next(it)
        except StopIteration:
            raise ValueError("union() needs at least one shape") from None
        for s in it:
            acc = acc + s
        return acc

    def translate(self, shape, dx, dy, dz):
        return self._bd.Pos(dx, dy, dz) * shape

    # --- STEP I/O -------------------------------------------------------------

    def export_step(self, shape, out_path):
        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        ok = self._bd.export_step(
            shape, str(out), timestamp=_STEP_EPOCH_TIMESTAMP
        )
        if not ok:
            # The writer reported failure — don't leave a partial file.
            out.unlink(missing_ok=True)
            raise SolidValidationError(f"STEP writer reported failure for {out}")
        return out

    def import_step(self, path):
        return self._bd.import_step(str(path))

    # --- inspection -----------------------------------------------------------

    def is_valid_solid(self, shape):
        if not _truthy(shape.is_valid):
            return False
        is_manifold = getattr(shape, "is_manifold", True)
        return _truthy(is_manifold)

    def solid_count(self, shape):
        return len(shape.solids())

    def bbox(self, shape):
        bb = shape.bounding_box()
        return (
            (bb.min.X, bb.min.Y, bb.min.Z),
            (bb.max.X, bb.max.Y, bb.max.Z),
        )

    def volume_mm3(self, shape):
        return float(shape.volume)

    def topology_counts(self, shape):
        return (len(shape.faces()), len(shape.edges()), len(shape.vertices()))


def get_solid_backend() -> SolidBackend:
    """The default in-process backend, or :class:`SolidsUnavailable` with an
    install hint when the ``[solids]`` extra is missing."""
    return Build123dBackend()


# ---------------------------------------------------------------------------
# Family → solid mapping (written once, against the seam)
# ---------------------------------------------------------------------------


def box_family_solid(
    backend: SolidBackend,
    *,
    body_length_mm: float,
    body_width_mm: float,
    body_height_mm: float,
    standoff_mm: float = 0.1,
    pin1_chamfer_mm: float = 0.0,
    lead_count_per_side: int = 0,
    lead_pitch_mm: float = 0.0,
    lead_width_mm: float = 0.0,
    lead_length_mm: float = 0.0,
) -> SolidHandle:
    """Box-family body (SOIC/SOP/QFN/QFP/SOT/DFN/TSSOP) as one fused solid.

    Same kwargs as :func:`.bodies.rectangular_body`, same shared geometry
    helpers (:func:`.bodies.rect_body_profile` / :func:`.bodies.lead_rects`):
    a chamfered-profile extrusion sitting on ``standoff_mm``, plus optional
    board-plane lead stubs fused onto the two long sides. Lead stubs are the
    session-1 box approximation of gull-wings — dimensionally bounded, not
    swept profiles (session 2 of SR-93).
    """
    if body_height_mm <= 0:
        raise ValueError(f"body_height_mm must be > 0, got {body_height_mm}")

    profile, eff_chamfer = rect_body_profile(
        body_length_mm=body_length_mm,
        body_width_mm=body_width_mm,
        pin1_chamfer_mm=pin1_chamfer_mm,
    )
    parts: list[SolidHandle] = [
        backend.extrude_polygon(
            profile,
            z0_mm=standoff_mm,
            z1_mm=standoff_mm + body_height_mm,
        )
    ]

    if (
        lead_count_per_side > 0
        and lead_pitch_mm > 0
        and lead_width_mm > 0
        and lead_length_mm > 0
    ):
        # Mirror _append_leads: leads touch the board (z=0) and rise to the
        # shared stub height; body_overlap_mm=chamfer sinks their inner edge
        # into body material so the fuse yields ONE closed solid even for a
        # lead landing in the chamfered pin-1 corner.
        z1 = max(DEFAULT_LEAD_HEIGHT_MM, 0.05)
        for (x0, y0, x1, y1) in lead_rects(
            body_half_y=body_width_mm / 2.0,
            lead_count_per_side=lead_count_per_side,
            lead_pitch_mm=lead_pitch_mm,
            lead_width_mm=lead_width_mm,
            lead_length_mm=lead_length_mm,
            body_overlap_mm=eff_chamfer,
        ):
            parts.append(backend.box(x0, y0, 0.0, x1, y1, z1))

    return backend.union(parts)


def cylindrical_family_solid(
    backend: SolidBackend,
    *,
    diameter_mm: float,
    height_mm: float,
    standoff_mm: float = 0.1,
) -> SolidHandle:
    """Cylindrical-family body (CP_Radial / TO-92 / D_Radial) as a TRUE
    kernel cylinder (session 2 of SR-93).

    Same kwargs as :func:`.bodies.cylindrical_body` minus the mesh-only
    ``segments`` — the WRL path approximates with an n-gon prism whose
    segment count is a multiple of 4 precisely so its bbox equals the
    requested diameter; the kernel cylinder's bbox is ``±r`` exactly, so
    the shared :func:`validate_solid` bbox-parity check holds with no
    special-casing. Leads are omitted, matching the WRL mesh (radial
    2-lead wires are below the fidelity floor of the parametric path).
    """
    if diameter_mm <= 0:
        raise ValueError(f"diameter_mm must be > 0, got {diameter_mm}")
    if height_mm <= 0:
        raise ValueError(f"height_mm must be > 0, got {height_mm}")
    return backend.cylinder(
        diameter_mm=diameter_mm,
        z0_mm=standoff_mm,
        z1_mm=standoff_mm + height_mm,
    )


def solid_for_spec(
    spec: FootprintSpec, backend: Optional[SolidBackend] = None
) -> SolidHandle:
    """Map a :class:`FootprintSpec` to a solid via the seam.

    Session 1 covers the box family (everything :func:`.generate.body_for_spec`
    maps to a rectangular body, i.e. all non-cylindrical specs — including
    the flat-box fallback); session 2 adds the cylindrical family via the
    same spec-derived parameters the WRL mesh uses
    (:func:`.generate.cyl_body_params`).
    """
    backend = backend or get_solid_backend()
    if _is_cylindrical(spec):
        return cylindrical_family_solid(backend, **cyl_body_params(spec))
    return box_family_solid(backend, **rect_body_params(spec))


# ---------------------------------------------------------------------------
# Self-check
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SolidCheck:
    """Result of :func:`validate_solid`."""

    ok: bool
    warnings: tuple[str, ...]
    solid_count: int
    volume_mm3: float
    bbox: tuple[Vec3, Vec3]


def validate_solid(
    backend: SolidBackend,
    shape: SolidHandle,
    *,
    expected_bbox: Optional[tuple[Vec3, Vec3]] = None,
    tol_mm: float = 1e-4,
) -> SolidCheck:
    """Solid-level self-check mirroring the ``.wrl`` validation.

    - kernel validity + manifold (closed shell / watertight),
    - exactly one fused solid (a body must not be a loose pile of boxes),
    - positive volume,
    - (optional) bbox equal to ``expected_bbox`` within ``tol_mm`` per
      coordinate — callers pass the WRL mesh's bbox for the same spec, which
      pins the solid to the requested ``*_mm`` dims.
    """
    warnings: list[str] = []

    if not backend.is_valid_solid(shape):
        warnings.append("kernel validity/manifold check failed (open shell?)")

    n = backend.solid_count(shape)
    if n != 1:
        warnings.append(f"expected exactly 1 fused solid, got {n}")

    vol = backend.volume_mm3(shape)
    if vol <= 0:
        warnings.append(f"non-positive volume: {vol}")

    bb = backend.bbox(shape)
    if expected_bbox is not None:
        for corner_name, got_c, want_c in zip(
            ("min", "max"), bb, expected_bbox
        ):
            for axis, got, want in zip("xyz", got_c, want_c):
                if abs(got - want) > tol_mm:
                    warnings.append(
                        f"bbox {corner_name}.{axis} mismatch: "
                        f"want {want:.6f}, got {got:.6f}"
                    )

    return SolidCheck(
        ok=not warnings,
        warnings=tuple(warnings),
        solid_count=n,
        volume_mm3=vol,
        bbox=bb,
    )


# ---------------------------------------------------------------------------
# Fingerprints (determinism + goldens)
# ---------------------------------------------------------------------------


# The whole FILE_NAME(...) statement — the only header entity that would
# carry a timestamp/filename. Normalised out of the fingerprint defensively
# even though export pins the timestamp and OCP doesn't embed the path.
_FILE_NAME_RE = re.compile(rb"FILE_NAME\s*\(.*?\)\s*;", re.S)


def step_fingerprint(path: Path | str) -> str:
    """SHA-256 of the STEP file with the ``FILE_NAME`` header statement
    normalised. Byte-stable for the same spec + kernel version."""
    data = Path(path).read_bytes()
    data = _FILE_NAME_RE.sub(b"FILE_NAME();", data, count=1)
    return hashlib.sha256(data).hexdigest()


def geometry_hash(
    backend: SolidBackend, shape: SolidHandle, *, ndigits: int = 4
) -> str:
    """Fingerprint of kernel-measured geometry, independent of STEP header
    bytes: solid count, (faces, edges, vertices), volume, bbox — rounded to
    ``ndigits``. This is the golden-fixture hash: it survives header/writer
    churn and still catches any real geometry change."""
    bb = backend.bbox(shape)
    payload = repr(
        (
            backend.solid_count(shape),
            backend.topology_counts(shape),
            round(backend.volume_mm3(shape), ndigits),
            tuple(round(c, ndigits) for corner in bb for c in corner),
        )
    )
    return hashlib.sha256(payload.encode("ascii")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# generate: spec → validated STEP on disk
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StepGenerateResult:
    """Outcome of :func:`generate_step_solid`."""

    ok: bool
    step_path: Optional[Path]
    backend: str
    solid_count: int
    volume_mm3: float
    bbox: Optional[tuple[Vec3, Vec3]]
    geometry_hash: str
    fingerprint: str                 # normalised-file hash of the .step
    self_valid: bool
    warnings: tuple[str, ...] = ()
    error: Optional[str] = None


def generate_step_solid(
    spec: FootprintSpec,
    out_step: Path | str,
    *,
    backend: Optional[SolidBackend] = None,
) -> StepGenerateResult:
    """Synthesise a validated parametric STEP solid for ``spec``.

    The self-check runs **before** the file is written; a failed check
    raises :class:`SolidValidationError` (loud error, no bad file). A spec
    with unusable dimensions returns ``ok=False`` with the reason, matching
    :func:`.generate.generate_body`'s contract. Missing kernel raises
    :class:`SolidsUnavailable` with the install hint.
    """
    backend = backend or get_solid_backend()

    try:
        shape = solid_for_spec(spec, backend)
    except ValueError as exc:
        return StepGenerateResult(
            ok=False, step_path=None, backend=backend.name,
            solid_count=0, volume_mm3=0.0, bbox=None,
            geometry_hash="", fingerprint="", self_valid=False,
            error=str(exc),
        )

    # The WRL mesh for the same spec is the dimension oracle: both are built
    # from rect_body_params + the shared profile helpers, so their bounding
    # boxes must agree exactly (up to kernel tolerance).
    reference = body_for_spec(spec)
    check = validate_solid(backend, shape, expected_bbox=reference.bbox)
    if not check.ok:
        raise SolidValidationError(
            f"generated solid for {spec.family_canonical!r} failed "
            f"self-check; refusing to write {out_step}: "
            + "; ".join(check.warnings)
        )

    path = backend.export_step(shape, out_step)
    return StepGenerateResult(
        ok=True,
        step_path=path,
        backend=backend.name,
        solid_count=check.solid_count,
        volume_mm3=check.volume_mm3,
        bbox=check.bbox,
        geometry_hash=geometry_hash(backend, shape),
        fingerprint=step_fingerprint(path),
        self_valid=True,
        warnings=check.warnings,
    )


__all__ = [
    "Build123dBackend",
    "SolidBackend",
    "SolidCheck",
    "SolidHandle",
    "SolidValidationError",
    "SolidsUnavailable",
    "StepGenerateResult",
    "box_family_solid",
    "cylindrical_family_solid",
    "generate_step_solid",
    "geometry_hash",
    "get_solid_backend",
    "solid_for_spec",
    "solids_available",
    "step_fingerprint",
    "validate_solid",
]

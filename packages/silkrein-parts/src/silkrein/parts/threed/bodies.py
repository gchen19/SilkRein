"""Pure-Python parametric 3D body writers (Phase 10c V2).

V1 (``attach.py`` + ``resolve.py`` + ``index.py``) *attaches* existing STEP
assets pulled from the bundled KiCad libraries or Ultra Librarian. It cannot
help a long-tail package that has no STEP anywhere on disk. This module closes
that gap by *generating* simple parametric body geometry — with **no FreeCAD /
cadquery / OpenCASCADE runtime dependency** (the explicit V1 constraint).

Two output formats:

- **VRML2 (.wrl)** — the pragmatic primary target. KiCad renders ``.wrl``
  natively in the 3D viewer, it's plain text, trivial to emit, and trivial to
  parse back for self-validation. Authored directly in **millimeters** with a
  ``(model … (scale (xyz 1 1 1)))`` so the body lands 1:1 on the footprint.
  No clock, no random — byte-deterministic for a given parameter set.
- **STEP (.step)** — STUBBED *here* (mesh→BREP). AP214 BREP is a structured
  topology format that is not worth hand-rolling in one pass; a half-correct
  STEP is worse than none (CAD kernels reject it outright or, worse,
  mis-render). We raise :class:`StepNotImplemented` with a clear path rather
  than emit junk. Real parametric STEP *solids* live in :mod:`.solids`
  (issue SR-93): the box family is built through a real CAD kernel behind the
  optional ``[solids]`` extra, sharing this module's profile helpers
  (:func:`rect_body_profile` / :func:`lead_rects`) so mesh and solid can't
  drift. When the extra is absent the fallbacks remain V1's bundled-asset
  attach or DriftPin/FreeCAD at design time.

Body primitives (parameterised to mirror the ``*_mm`` kwargs the Phase 10a
footprint generators in :mod:`kicad_mcp.footprints.generators` already take):

- :func:`rectangular_body` — a box (SOIC / QFN / QFP / SOT body) sitting on a
  ``standoff`` above the board, with an optional pin-1 corner chamfer and
  optional lead extrusions down the two long sides.
- :func:`cylindrical_body` — a vertical cylinder (radial electrolytic cap,
  TO-92-ish) approximated by an ``n``-gon prism.
- :func:`extruded_prism` — the generic fallback: extrude an arbitrary closed
  2D polygon to a given height. The other two are thin wrappers over this for
  the parts that aren't pure boxes/cylinders.

Each writer returns a :class:`BodyGeometry` (vertices + faces + the requested
bounding box) and can serialise itself to WRL text. The geometry carries
enough structure that :func:`parse_wrl` can round-trip it for offline
self-validation (vertex count, bbox extents, face closure) with no CAD kernel.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Sequence

# ---------------------------------------------------------------------------
# Geometry model
# ---------------------------------------------------------------------------


Vec3 = tuple[float, float, float]


class StepNotImplemented(NotImplementedError):
    """Raised when STEP emission is requested.

    STEP (ISO-10303 AP214) is a structured BREP topology format. Emitting a
    *valid* solid by hand is a substantial effort and a half-valid file is
    worse than none (kernels reject or mis-render it). V2 ships WRL solidly;
    for STEP, use V1's bundled-asset attach (``threed.resolve`` / ``attach``)
    or the DriftPin/FreeCAD oracle at design time.
    """


@dataclass(frozen=True)
class BodyGeometry:
    """A triangulated/polygonal solid in millimeters.

    ``vertices`` are ``(x, y, z)`` in board-local mm (z up, board at z=0).
    ``faces`` are tuples of indices into ``vertices`` (CCW when viewed from
    outside; KiCad's WRL renderer is two-sided so winding is cosmetic, but
    we keep it consistent for any downstream consumer).

    ``diffuse_rgb`` is the body colour (0..1 per channel). ``shape`` and
    ``params`` are bookkeeping so self-validation and tests can assert that
    the emitted geometry matches the requested primitive.
    """

    vertices: tuple[Vec3, ...]
    faces: tuple[tuple[int, ...], ...]
    shape: str
    params: dict = field(default_factory=dict)
    diffuse_rgb: Vec3 = (0.15, 0.15, 0.15)

    # --- derived geometry -------------------------------------------------

    @property
    def bbox(self) -> tuple[Vec3, Vec3]:
        """``((xmin,ymin,zmin), (xmax,ymax,zmax))``."""
        xs = [v[0] for v in self.vertices]
        ys = [v[1] for v in self.vertices]
        zs = [v[2] for v in self.vertices]
        return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))

    @property
    def extents(self) -> Vec3:
        (x0, y0, z0), (x1, y1, z1) = self.bbox
        return (x1 - x0, y1 - y0, z1 - z0)

    # --- serialisation ----------------------------------------------------

    def to_wrl(self) -> str:
        return _render_wrl(self)


# ---------------------------------------------------------------------------
# Number formatting (deterministic, locale-independent)
# ---------------------------------------------------------------------------


def _n(x: float) -> str:
    """Format a coordinate deterministically.

    Round to 6 decimals (sub-nm, well below any meaningful PCB resolution),
    strip trailing zeros, normalise ``-0`` to ``0``. No locale, no clock.
    """
    if x == 0:
        return "0"
    s = f"{x:.6f}".rstrip("0").rstrip(".")
    if s in ("-0", ""):
        return "0"
    return s


# ---------------------------------------------------------------------------
# Primitive builders
# ---------------------------------------------------------------------------


def extruded_prism(
    profile_xy: Sequence[tuple[float, float]],
    *,
    height_mm: float,
    standoff_mm: float = 0.0,
    diffuse_rgb: Vec3 = (0.15, 0.15, 0.15),
    shape: str = "prism",
    params: Optional[dict] = None,
) -> BodyGeometry:
    """Extrude a closed 2D polygon (in the XY plane, mm) up by ``height_mm``.

    The polygon's bottom face sits at ``z = standoff_mm`` and the top at
    ``z = standoff_mm + height_mm``. ``profile_xy`` must be a simple
    (non-self-intersecting) closed polygon given as ordered vertices; the
    closing edge from last→first is implicit (don't repeat the first point).

    Faces: one bottom n-gon, one top n-gon, and one quad per side edge.
    """
    if height_mm <= 0:
        raise ValueError(f"height_mm must be > 0, got {height_mm}")
    pts = list(profile_xy)
    if len(pts) < 3:
        raise ValueError(f"profile needs >= 3 points, got {len(pts)}")
    # Drop an explicitly-repeated closing point if the caller added one.
    if len(pts) >= 2 and pts[0] == pts[-1]:
        pts = pts[:-1]
    n = len(pts)

    z0 = standoff_mm
    z1 = standoff_mm + height_mm

    verts: list[Vec3] = []
    for (x, y) in pts:                       # 0 .. n-1  bottom ring
        verts.append((x, y, z0))
    for (x, y) in pts:                       # n .. 2n-1 top ring
        verts.append((x, y, z1))

    faces: list[tuple[int, ...]] = []
    # Bottom face (indices 0..n-1), reversed so its normal points -Z (down).
    faces.append(tuple(range(n - 1, -1, -1)))
    # Top face (indices n..2n-1), normal +Z (up).
    faces.append(tuple(range(n, 2 * n)))
    # Side quads.
    for i in range(n):
        j = (i + 1) % n
        faces.append((i, j, n + j, n + i))

    p = dict(params or {})
    p.setdefault("height_mm", height_mm)
    p.setdefault("standoff_mm", standoff_mm)
    return BodyGeometry(
        vertices=tuple(verts),
        faces=tuple(faces),
        shape=shape,
        params=p,
        diffuse_rgb=diffuse_rgb,
    )


# Default lead-stub height above the board (mm). Shared by the WRL mesh
# emitter (_append_leads) and the STEP solid builder (threed.solids) so the
# two representations of the same spec stay geometrically identical.
DEFAULT_LEAD_HEIGHT_MM = 0.18


def rect_body_profile(
    *,
    body_length_mm: float,
    body_width_mm: float,
    pin1_chamfer_mm: float = 0.0,
) -> tuple[list[tuple[float, float]], float]:
    """The XY outline of a rectangular IC body, centred on the origin.

    Returns ``(profile, effective_chamfer_mm)``. The profile is the CCW
    vertex list :func:`rectangular_body` extrudes for the WRL mesh AND the
    polygon :mod:`.solids` extrudes for the STEP solid — single source of
    truth so the two formats can never drift. A chamfer that is zero or
    would swallow the body is dropped (effective chamfer 0.0, 4-gon).
    """
    for name, val in (
        ("body_length_mm", body_length_mm),
        ("body_width_mm", body_width_mm),
    ):
        if val <= 0:
            raise ValueError(f"{name} must be > 0, got {val}")

    hx = body_length_mm / 2.0
    hy = body_width_mm / 2.0
    c = max(0.0, pin1_chamfer_mm)

    if c > 0 and c < min(hx, hy):
        # 5-point profile: chamfer the -X/-Y corner. Walk CCW.
        profile = [
            (-hx + c, -hy),     # bottom edge, after the chamfer
            (hx, -hy),
            (hx, hy),
            (-hx, hy),
            (-hx, -hy + c),     # up the left edge to the chamfer top
        ]
        return profile, c
    return [(-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy)], 0.0


def lead_rects(
    *,
    body_half_y: float,
    lead_count_per_side: int,
    lead_pitch_mm: float,
    lead_width_mm: float,
    lead_length_mm: float,
    body_overlap_mm: float = 0.0,
) -> list[tuple[float, float, float, float]]:
    """Board-plane rectangles ``(x0, y0, x1, y1)`` for the gull-wing lead
    stubs, one per lead, -Y row first then +Y row.

    Shared by the WRL mesh emitter and the STEP solid builder — same
    iteration order, same coordinates.

    ``body_overlap_mm`` sinks each lead's inner edge that far INTO the body
    (outer edge unchanged). Callers pass the effective pin-1 chamfer: a lead
    that lands in the chamfered corner would otherwise touch nothing (the
    body face there is set back by the chamfer diagonal) — a floating tab in
    the mesh and a disconnected solid in STEP. Along the flat faces the
    overlap is interior (hidden in the mesh, fused away in the solid); in
    the chamfered corner the lead reaches the chamfer diagonal at board
    level, which is where the physical pin-1 lead sits anyway.
    """
    span = (lead_count_per_side - 1) * lead_pitch_mm
    x_start = -span / 2.0
    hw = lead_width_mm / 2.0
    inner_half_y = max(body_half_y - max(0.0, body_overlap_mm), 0.0)

    rects: list[tuple[float, float, float, float]] = []
    for side_sign in (-1.0, 1.0):           # -Y row, +Y row
        y_inner = side_sign * inner_half_y
        y_outer = side_sign * (body_half_y + lead_length_mm)
        y0, y1 = min(y_inner, y_outer), max(y_inner, y_outer)
        for k in range(lead_count_per_side):
            cx = x_start + k * lead_pitch_mm
            rects.append((cx - hw, y0, cx + hw, y1))
    return rects


def rectangular_body(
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
    diffuse_rgb: Vec3 = (0.12, 0.12, 0.12),
) -> BodyGeometry:
    """A rectangular IC body (SOIC / QFN / QFP / SOT).

    Mirrors the footprint generators' ``body_length_mm`` (X, the longer
    horizontal extent for a SOIC) / ``body_width_mm`` (Y) naming. The body
    is centred on the origin in XY, bottom at ``z = standoff_mm``.

    ``pin1_chamfer_mm`` > 0 cuts the -X/-Y corner (the conventional pin-1
    marker corner) by that much in both X and Y, turning the top/bottom
    rectangle into a 5-sided polygon — a coarse but recognisable pin-1
    indent. Leads are optional gull-wing-ish stubs: ``lead_count_per_side``
    leads on each of the two long (±Y) sides, each ``lead_width_mm`` wide,
    extruded ``lead_length_mm`` outward in Y, sitting near the board
    (height = standoff, so they read as the metal touching the pads).
    """
    if body_height_mm <= 0:
        raise ValueError(f"body_height_mm must be > 0, got {body_height_mm}")

    profile, eff_chamfer = rect_body_profile(
        body_length_mm=body_length_mm,
        body_width_mm=body_width_mm,
        pin1_chamfer_mm=pin1_chamfer_mm,
    )

    body = extruded_prism(
        profile,
        height_mm=body_height_mm,
        standoff_mm=standoff_mm,
        diffuse_rgb=diffuse_rgb,
        shape="rect",
        params={
            "body_length_mm": body_length_mm,
            "body_width_mm": body_width_mm,
            "body_height_mm": body_height_mm,
            "pin1_chamfer_mm": eff_chamfer,
            "lead_count_per_side": lead_count_per_side,
        },
    )

    if (
        lead_count_per_side > 0
        and lead_pitch_mm > 0
        and lead_width_mm > 0
        and lead_length_mm > 0
    ):
        body = _append_leads(
            body,
            body_half_y=body_width_mm / 2.0,
            lead_count_per_side=lead_count_per_side,
            lead_pitch_mm=lead_pitch_mm,
            lead_width_mm=lead_width_mm,
            lead_length_mm=lead_length_mm,
            standoff_mm=standoff_mm,
            body_overlap_mm=eff_chamfer,
        )
    return body


def _append_leads(
    body: BodyGeometry,
    *,
    body_half_y: float,
    lead_count_per_side: int,
    lead_pitch_mm: float,
    lead_width_mm: float,
    lead_length_mm: float,
    standoff_mm: float,
    lead_height_mm: float = DEFAULT_LEAD_HEIGHT_MM,
    body_overlap_mm: float = 0.0,
    diffuse_rgb: Vec3 = (0.75, 0.75, 0.78),
) -> BodyGeometry:
    """Merge thin lead boxes onto the two long (±Y) sides of ``body``.

    Leads are short rectangular tabs at the board surface (z just above 0)
    extending outward in Y past the body edge. Index offsets are rebased so
    the merged face list stays valid. Geometry only — colour of leads is
    metal-ish but KiCad uses a single material per Shape so the merged solid
    inherits the body colour in the simple emitter; we keep the param for
    completeness.
    """
    verts = list(body.vertices)
    faces = list(body.faces)
    z0 = standoff_mm * 0.0          # leads touch the board
    z1 = max(lead_height_mm, 0.05)

    for (x0, y0, x1, y1) in lead_rects(
        body_half_y=body_half_y,
        lead_count_per_side=lead_count_per_side,
        lead_pitch_mm=lead_pitch_mm,
        lead_width_mm=lead_width_mm,
        lead_length_mm=lead_length_mm,
        body_overlap_mm=body_overlap_mm,
    ):
        # Rectangle footprint of one lead in XY.
        rect = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        base = len(verts)
        for (x, y) in rect:
            verts.append((x, y, z0))
        for (x, y) in rect:
            verts.append((x, y, z1))
        faces.append(tuple(range(base + 3, base - 1, -1)))   # bottom
        faces.append(tuple(range(base + 4, base + 8)))        # top
        for i in range(4):
            j = (i + 1) % 4
            faces.append((base + i, base + j, base + 4 + j, base + 4 + i))

    p = dict(body.params)
    p["lead_height_mm"] = z1
    return BodyGeometry(
        vertices=tuple(verts),
        faces=tuple(faces),
        shape=body.shape,
        params=p,
        diffuse_rgb=body.diffuse_rgb,
    )


def cylindrical_body(
    *,
    diameter_mm: float,
    height_mm: float,
    standoff_mm: float = 0.1,
    segments: int = 32,
    diffuse_rgb: Vec3 = (0.1, 0.1, 0.35),
) -> BodyGeometry:
    """A vertical cylinder approximated by an ``segments``-gon prism.

    Radial electrolytic caps, TO-92 (roughly), and other cylindrical bodies.
    Centred on the origin in XY, bottom at ``z = standoff_mm``. The bounding
    box extents in X and Y equal ``diameter_mm`` exactly because the polygon
    passes through ``(±r, 0)`` and ``(0, ±r)`` for any ``segments`` divisible
    by 4 — we round ``segments`` up to a multiple of 4 to guarantee the bbox
    matches the requested diameter for clean self-validation.
    """
    if diameter_mm <= 0:
        raise ValueError(f"diameter_mm must be > 0, got {diameter_mm}")
    if height_mm <= 0:
        raise ValueError(f"height_mm must be > 0, got {height_mm}")
    if segments < 8:
        segments = 8
    if segments % 4 != 0:
        segments += 4 - (segments % 4)

    r = diameter_mm / 2.0
    profile: list[tuple[float, float]] = []
    for i in range(segments):
        theta = 2.0 * math.pi * i / segments
        # Round to kill FP dust so X/Y bbox is exactly ±r at the axis points.
        x = round(r * math.cos(theta), 9)
        y = round(r * math.sin(theta), 9)
        profile.append((x, y))

    return extruded_prism(
        profile,
        height_mm=height_mm,
        standoff_mm=standoff_mm,
        diffuse_rgb=diffuse_rgb,
        shape="cyl",
        params={
            "diameter_mm": diameter_mm,
            "height_mm": height_mm,
            "segments": segments,
            "standoff_mm": standoff_mm,
        },
    )


# ---------------------------------------------------------------------------
# WRL serialisation
# ---------------------------------------------------------------------------


_WRL_HEADER = "#VRML V2.0 utf8\n#kicad_mcp parametric body (Phase 10c V2)\n"


def _render_wrl(geom: BodyGeometry) -> str:
    """Render a :class:`BodyGeometry` to a VRML2 ``Shape`` with an
    ``IndexedFaceSet``. Deterministic: fixed material, fixed ordering, fixed
    number formatting, no timestamps.
    """
    dr, dg, db = geom.diffuse_rgb
    lines: list[str] = []
    lines.append(_WRL_HEADER.rstrip("\n"))
    lines.append("Shape {")
    lines.append("  appearance Appearance {")
    lines.append("    material Material {")
    lines.append(f"      diffuseColor {_n(dr)} {_n(dg)} {_n(db)}")
    lines.append("      specularColor 0.1 0.1 0.1")
    lines.append("      ambientIntensity 0.3")
    lines.append("      shininess 0.3")
    lines.append("      transparency 0")
    lines.append("    }")
    lines.append("  }")
    lines.append("  geometry IndexedFaceSet {")
    lines.append("    solid TRUE")
    lines.append("    coord Coordinate {")
    lines.append("      point [")
    for (x, y, z) in geom.vertices:
        lines.append(f"        {_n(x)} {_n(y)} {_n(z)},")
    lines.append("      ]")
    lines.append("    }")
    lines.append("    coordIndex [")
    for face in geom.faces:
        idx = " ".join(str(i) for i in face)
        lines.append(f"      {idx}, -1,")
    lines.append("    ]")
    lines.append("  }")
    lines.append("}")
    return "\n".join(lines) + "\n"


def write_wrl(geom: BodyGeometry, out_path: Path | str) -> Path:
    """Write ``geom`` to ``out_path`` as VRML2. Returns the path."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(geom.to_wrl())
    return out


def write_step(geom: BodyGeometry, out_path: Path | str) -> Path:   # noqa: ARG001
    """STUB. Mesh→STEP emission is not implemented — see module docstring.

    Real parametric STEP solids exist for the box family via a CAD kernel:
    :func:`kicad_mcp.threed.solids.generate_step_solid` (requires the
    ``[solids]`` optional extra, ``pip install -e './kicad_mcp[solids]'``). This
    function stays an honest stub because it takes an already-triangulated
    :class:`BodyGeometry`, and a hand-rolled mesh→AP214 BREP conversion is
    exactly the half-correct-STEP trap the module docstring warns about.
    """
    raise StepNotImplemented(
        "STEP (AP214 BREP) emission from a BodyGeometry mesh is not "
        "implemented. WRL is the mesh format (write_wrl); for a real STEP "
        "solid use kicad_mcp.threed.solids.generate_step_solid (requires "
        "the [solids] extra), the V1 bundled-asset attach path "
        "(threed.resolve/attach), or the DriftPin/FreeCAD oracle."
    )


# ---------------------------------------------------------------------------
# Self-validating WRL parser (no CAD kernel)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ParsedWrl:
    vertices: tuple[Vec3, ...]
    faces: tuple[tuple[int, ...], ...]

    @property
    def bbox(self) -> tuple[Vec3, Vec3]:
        xs = [v[0] for v in self.vertices]
        ys = [v[1] for v in self.vertices]
        zs = [v[2] for v in self.vertices]
        return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))

    @property
    def extents(self) -> Vec3:
        (x0, y0, z0), (x1, y1, z1) = self.bbox
        return (x1 - x0, y1 - y0, z1 - z0)


def parse_wrl(text_or_path: str | Path) -> ParsedWrl:
    """Parse the ``point [...]`` and ``coordIndex [...]`` of a VRML2 file we
    emitted, for offline self-validation.

    This is deliberately *only* robust enough for our own emitter's output:
    one ``IndexedFaceSet`` with a flat ``point`` list and a ``-1``-terminated
    ``coordIndex``. It is not a general VRML parser.
    """
    # Distinguish an on-disk path from inline WRL text. Anything containing a
    # newline, or the VRML header / IndexedFaceSet markers, is treated as
    # inline content — never fed to the filesystem (a multi-line string would
    # otherwise blow up Path.exists() with "File name too long").
    s = str(text_or_path)
    looks_inline = (
        isinstance(text_or_path, str)
        and ("\n" in s or "IndexedFaceSet" in s or s.lstrip().startswith("#VRML"))
    )
    if looks_inline:
        text = s
    else:
        p = Path(text_or_path)
        text = p.read_text() if p.exists() else s

    pts = _extract_bracketed(text, "point")
    idx = _extract_bracketed(text, "coordIndex")

    # point: flat list of floats, 3 per vertex (commas already stripped).
    nums = [float(tok) for tok in pts.replace(",", " ").split()]
    if len(nums) % 3 != 0:
        raise ValueError(f"point list not a multiple of 3: {len(nums)} numbers")
    vertices = tuple(
        (nums[i], nums[i + 1], nums[i + 2]) for i in range(0, len(nums), 3)
    )

    # coordIndex: ints, faces separated by -1.
    faces: list[tuple[int, ...]] = []
    cur: list[int] = []
    for tok in idx.replace(",", " ").split():
        v = int(tok)
        if v == -1:
            if cur:
                faces.append(tuple(cur))
                cur = []
        else:
            cur.append(v)
    if cur:
        faces.append(tuple(cur))

    return ParsedWrl(vertices=vertices, faces=tuple(faces))


def _extract_bracketed(text: str, key: str) -> str:
    """Return the substring inside the first ``key [ ... ]`` after ``key``.

    Bracket-depth aware so it survives any future nesting. Raises if the
    key/bracket pair is missing — our own output always has both.
    """
    start = text.find(key)
    if start == -1:
        raise ValueError(f"{key!r} not found in WRL")
    lb = text.find("[", start)
    if lb == -1:
        raise ValueError(f"no '[' after {key!r}")
    depth = 0
    i = lb
    while i < len(text):
        ch = text[i]
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return text[lb + 1 : i]
        i += 1
    raise ValueError(f"unbalanced '[' for {key!r}")


def validate_wrl_geometry(
    geom: BodyGeometry,
    *,
    expected_extents: Optional[Vec3] = None,
    tol_mm: float = 1e-4,
) -> tuple[bool, tuple[str, ...]]:
    """Self-check a generated body WITHOUT any CAD kernel.

    Round-trips ``geom`` through its own WRL serialiser + :func:`parse_wrl`,
    then asserts:

    - vertex count survives the round trip,
    - the parsed bbox extents match the in-memory geometry's extents,
    - (optional) those extents match ``expected_extents`` within ``tol_mm``,
    - every face references in-range vertex indices and has >= 3 vertices
      (face closure / no dangling index).

    Returns ``(ok, warnings)``. Warnings describe each failed check.
    """
    warnings: list[str] = []
    parsed = parse_wrl(geom.to_wrl())

    if len(parsed.vertices) != len(geom.vertices):
        warnings.append(
            f"vertex count drift: emitted {len(geom.vertices)}, "
            f"parsed {len(parsed.vertices)}"
        )

    ge = geom.extents
    pe = parsed.extents
    for axis, a, b in zip("xyz", ge, pe):
        if abs(a - b) > tol_mm:
            warnings.append(
                f"{axis} extent round-trip mismatch: geom {a:.6f} vs parsed {b:.6f}"
            )

    if expected_extents is not None:
        for axis, want, got in zip("xyz", expected_extents, ge):
            if abs(want - got) > tol_mm:
                warnings.append(
                    f"{axis} extent != requested: want {want:.6f}, got {got:.6f}"
                )

    nverts = len(parsed.vertices)
    for fi, face in enumerate(parsed.faces):
        if len(face) < 3:
            warnings.append(f"face {fi} has < 3 vertices: {face}")
        for vi in face:
            if vi < 0 or vi >= nverts:
                warnings.append(f"face {fi} references out-of-range vertex {vi}")
                break

    return (not warnings), tuple(warnings)


__all__ = [
    "BodyGeometry",
    "DEFAULT_LEAD_HEIGHT_MM",
    "ParsedWrl",
    "StepNotImplemented",
    "cylindrical_body",
    "extruded_prism",
    "lead_rects",
    "parse_wrl",
    "rect_body_profile",
    "rectangular_body",
    "validate_wrl_geometry",
    "write_step",
    "write_wrl",
]

"""Per-part component heights read off a ``.kicad_pcb`` (issue SR-90, session 1).

Height is the vertical extent a part occupies **above its mounting surface**
(the copper side it sits on), in mm. Derivation preference order:

1. **step** — an attached vendor STEP model (the Phase 10c V1 attach path).
   Preferred measurement is kernel-exact (:func:`step_bbox_mm_exact`, via
   the optional ``[solids]`` OCC kernel); without the kernel we scan the
   file's ``CARTESIAN_POINT`` triples for a bounding box, scale by the STEP
   header's declared ``LENGTH_UNIT`` (never assume mm). The point-scan
   under-reads bodies whose coordinates are written in a placement-lifted
   local frame (see :func:`step_bbox_mm_exact`). Either bbox is then mapped
   into KiCad's board frame through the footprint's ``(model …)`` block:
   ``v_board = offset + R · (scale ⊙ v_model)``.

   KiCad's model rotation convention (empirically anchored, see below): the
   stored ``(rotate (xyz rx ry rz))`` angles are applied **negated**, X-axis
   rotation innermost: ``R = Rz(-rz) · Ry(-ry) · Rx(-rx)``. Anchor: Ultra
   Librarian bundles author STEP solids **Y-up** and ship
   ``(rotate (xyz -90 0 0))``; a body spanning model-y ∈ [-0.025, 0.975]
   renders in KiCad at board-z ∈ [-0.025, 0.975] (part sitting on the board,
   pad metal 25 µm proud below the seating plane) — that requires the negated
   angle. ``tests/test_part_heights.py`` pins this against the in-repo UL
   STEPs with datasheet-known package heights. Rotating an AABB by its 8
   corners is exact for 90°-multiples (every case observed in the wild) and
   conservative (over-approximating, i.e. fit-check-safe) otherwise.

   Offset units: the modern ``(offset (xyz …))`` is millimeters; the legacy
   ``(at (xyz …))`` form is **inches** (KiCad quirk) — both are handled.

2. **generated** — a V2 parametric ``.wrl`` body (:mod:`.bodies`), which is
   authored directly in mm, z-up, board at z=0. Height = bbox z-extent after
   the same model-block transform.

3. **heuristic** — a package-family typical-height table keyed off the
   footprint name. ``height_source="heuristic"`` is always set so a guess is
   never presentable as a measurement. Families that encode the height in
   the footprint stem (``C_Elec_6.3x7.7`` = D×H, ``…_H12.5mm``) are parsed
   from the name — still labelled heuristic (the name describes the library
   footprint, not the sourced part).

4. Nothing matched → ``height_unknown=True`` and ``height_mm=None``. The
   enclosure fit checker reports these as *unverifiable*; they are never
   silently passed.

``below_board_mm`` carries any measured model protrusion below the seating
plane (THT pins, connector legs). It is reported, not yet consumed — the fit
checker's standoff math treats it as a documented residual.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

from silkrein.core import sexpr
from silkrein.core.kicad_install import expand_model_path  # moved to core (SR-3087)
from silkrein.core.lib_id_policy import model_path_refusal
from silkrein.core.pad_copper import file_pad_box, is_custom_pad
from silkrein.core.pad_rect import file_pad_rect, pad_rect_delta, pad_shape_offset, parse_at
from silkrein.core.threed.model_scan import _fp_reference

# ---------------------------------------------------------------------------
# STEP reading (unit-aware)
# ---------------------------------------------------------------------------

# CARTESIAN_POINT('',(x, y, z)) — same shape validate.py scans, kept local so
# this module owns its unit handling end-to-end. The number pattern accepts
# trailing-dot reals ("125.", "0.") — the form KiCad's own STEP exporter and
# other OpenCASCADE writers emit — alongside the usual "1.53" / "5.5E-2".
_STEP_NUM = r"(-?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)"
_CARTESIAN_RE = re.compile(
    r"CARTESIAN_POINT\s*\(\s*'[^']*'\s*,\s*\(\s*"
    + _STEP_NUM + r"\s*,\s*" + _STEP_NUM + r"\s*,\s*" + _STEP_NUM
    + r"\s*\)\s*\)",
)

# LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.)  → mm     (scale 1.0)
# LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT($,.METRE.)        → metre  (scale 1000)
# CONVERSION_BASED_UNIT('INCH',…) with LENGTH_UNIT    → inch   (scale 25.4)
_SI_LENGTH_RE = re.compile(
    r"LENGTH_UNIT\s*\(\s*\).{0,80}?SI_UNIT\s*\(\s*([.$A-Z]*)\s*,\s*\.METRE\.\s*\)",
    re.DOTALL,
)
_CONVERSION_INCH_RE = re.compile(
    r"CONVERSION_BASED_UNIT\s*\(\s*'\s*INCH", re.IGNORECASE)

_SI_PREFIX_SCALE_MM = {
    ".MILLI.": 1.0,
    ".CENTI.": 10.0,
    ".DECI.": 100.0,
    "$": 1000.0,      # bare metre
    "": 1000.0,
    ".MICRO.": 1e-3,
}


def step_unit_scale_mm(step_text: str) -> tuple[float, str]:
    """(multiplier to mm, human-readable unit name) from a STEP header.

    Inch via ``CONVERSION_BASED_UNIT('INCH')`` wins over the SI base unit it
    is defined against. Unknown/missing declarations fall back to mm with the
    name ``"assumed_mm"`` so callers can surface the assumption.
    """
    if _CONVERSION_INCH_RE.search(step_text):
        return 25.4, "inch"
    m = _SI_LENGTH_RE.search(step_text)
    if m:
        prefix = m.group(1)
        scale = _SI_PREFIX_SCALE_MM.get(prefix)
        if scale is not None:
            name = {1.0: "mm", 1000.0: "m", 10.0: "cm",
                    100.0: "dm", 1e-3: "um"}.get(scale, prefix)
            return scale, name
    return 1.0, "assumed_mm"


@dataclass(frozen=True)
class Bbox3:
    xmin: float; xmax: float
    ymin: float; ymax: float
    zmin: float; zmax: float

    @property
    def extents(self) -> tuple[float, float, float]:
        return (self.xmax - self.xmin, self.ymax - self.ymin,
                self.zmax - self.zmin)

    def corners(self) -> list[tuple[float, float, float]]:
        return [(x, y, z)
                for x in (self.xmin, self.xmax)
                for y in (self.ymin, self.ymax)
                for z in (self.zmin, self.zmax)]


def step_bbox_mm(step_path: Path | str) -> tuple[Optional[Bbox3], str]:
    """AABB of every CARTESIAN_POINT in the file, scaled to mm.

    Returns ``(None, reason)`` on unreadable/pointless files.
    """
    try:
        text = Path(step_path).read_text(errors="ignore")
    except OSError as exc:
        return None, f"unreadable STEP: {exc}"
    scale, unit = step_unit_scale_mm(text)
    xs: list[float] = []; ys: list[float] = []; zs: list[float] = []
    for m in _CARTESIAN_RE.finditer(text):
        xs.append(float(m.group(1)) * scale)
        ys.append(float(m.group(2)) * scale)
        zs.append(float(m.group(3)) * scale)
    if not xs:
        return None, "no CARTESIAN_POINT data"
    return Bbox3(min(xs), max(xs), min(ys), max(ys), min(zs), max(zs)), unit


# Kernel-measured bboxes are cached per (path, mtime): part_heights re-reads
# the same model file for every footprint instance that shares it.
_KERNEL_BBOX_CACHE: dict[tuple[str, float], tuple[Optional[Bbox3], str]] = {}


def step_bbox_mm_exact(step_path: Path | str) -> tuple[Optional[Bbox3], str]:
    """AABB of a STEP file, kernel-measured when an OCC kernel is available
    (the ``[solids]`` extra), else the :func:`step_bbox_mm` point-scan.

    The point-scan is exact only when the geometry's coordinates are baked
    into its CARTESIAN_POINTs. OCC-authored files (including SR-93's generated
    parametric solids) often write the body in a *local* frame lifted by an
    ``AXIS2_PLACEMENT_3D`` — e.g. a 0603 body written as z ∈ [0, 0.55] plus
    a (0, 0, 0.1) placement — which the point-scan under-reads by exactly
    the placement offset (anti-conservative for enclosure fit). The kernel
    sees the located solid and is exact for every writer; it also applies
    the header's unit scaling itself.
    """
    p = Path(step_path)
    try:
        key = (str(p), p.stat().st_mtime)
    except OSError:
        return step_bbox_mm(p)
    hit = _KERNEL_BBOX_CACHE.get(key)
    if hit is not None:
        return hit
    result: Optional[tuple[Optional[Bbox3], str]] = None
    try:
        from .solids import solids_available
        if solids_available():
            from build123d import import_step  # OCC reader scales to mm
            shape = import_step(str(p))
            bb = shape.bounding_box()
            if bb.size.X > 0 or bb.size.Y > 0 or bb.size.Z > 0:
                result = (Bbox3(bb.min.X, bb.max.X, bb.min.Y, bb.max.Y,
                                bb.min.Z, bb.max.Z), "mm")
    except Exception:                     # unreadable/degenerate → point-scan
        result = None
    if result is None:
        result = step_bbox_mm(p)
    _KERNEL_BBOX_CACHE[key] = result
    return result


def wrl_bbox_mm(wrl_path: Path | str) -> tuple[Optional[Bbox3], str]:
    """AABB of a V2 parametric ``.wrl`` body (authored in mm, z-up)."""
    from .bodies import parse_wrl  # local import: keep heights importable cheap
    try:
        parsed = parse_wrl(Path(wrl_path))
    except (OSError, ValueError) as exc:
        return None, f"unparseable WRL: {exc}"
    if not parsed.vertices:
        return None, "empty WRL"
    (x0, y0, z0), (x1, y1, z1) = parsed.bbox
    return Bbox3(x0, x1, y0, y1, z0, z1), "mm"


# ---------------------------------------------------------------------------
# (model …) block transform → board-frame z extents
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ModelRef:
    """One ``(model …)`` block on a footprint."""
    path_raw: str                                   # as written in the file
    offset_mm: tuple[float, float, float] = (0.0, 0.0, 0.0)
    rotate_deg: tuple[float, float, float] = (0.0, 0.0, 0.0)
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0)


def _rot_matrix(rotate_deg: tuple[float, float, float]) -> list[list[float]]:
    """KiCad's model rotation: stored angles applied negated, X innermost —
    ``R = Rz(-rz) · Ry(-ry) · Rx(-rx)`` (see module docstring for the
    empirical anchor)."""
    rx, ry, rz = (math.radians(-a) for a in rotate_deg)

    def mat_x(a): c, s = math.cos(a), math.sin(a); return [[1, 0, 0], [0, c, -s], [0, s, c]]
    def mat_y(a): c, s = math.cos(a), math.sin(a); return [[c, 0, s], [0, 1, 0], [-s, 0, c]]
    def mat_z(a): c, s = math.cos(a), math.sin(a); return [[c, -s, 0], [s, c, 0], [0, 0, 1]]

    def mul(a, b):
        return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)]
                for i in range(3)]

    return mul(mat_z(rz), mul(mat_y(ry), mat_x(rx)))


def model_bbox_on_board(bbox: Bbox3, ref: ModelRef) -> Bbox3:
    """The box of a model AABB under its model block, in the footprint's 3D
    frame (+y up, board at z = 0): ``v' = offset + R · (scale ⊙ v)`` applied to
    the 8 corners (exact for 90°-multiple rotations, conservative otherwise)."""
    r = _rot_matrix(ref.rotate_deg)
    placed = [
        tuple(ref.offset_mm[i] + sum(r[i][k] * corner[k] * ref.scale[k] for k in range(3))
              for i in range(3))
        for corner in bbox.corners()]
    (x0, x1), (y0, y1), (z0, z1) = (
        (min(axis), max(axis)) for axis in zip(*placed, strict=True))
    return Bbox3(x0, x1, y0, y1, z0, z1)


def model_z_span_mm(bbox: Bbox3, ref: ModelRef) -> tuple[float, float]:
    """Board-frame ``(zmin, zmax)`` of :func:`model_bbox_on_board`."""
    placed = model_bbox_on_board(bbox, ref)
    return placed.zmin, placed.zmax


# --- model path resolution ---------------------------------------------------

def resolve_model_path(path_raw: str, *, pcb_dir: Path) -> Optional[Path]:
    """Expand KiCad path variables to an on-disk file, or ``None``.

    ``${KIPRJMOD}`` → the PCB's directory. Any ``${KICAD*3DMODEL_DIR}`` /
    ``${KISYS3DMOD}`` variant → the env var if set, else
    :func:`detect_kicad_3dmodel_dir` (KiCad writes the version-suffixed name,
    e.g. ``KICAD9_3DMODEL_DIR``; the on-disk tree is the same).
    """
    p = expand_model_path(path_raw, pcb_dir=pcb_dir)
    return p if p is not None and p.is_file() else None


# ---------------------------------------------------------------------------
# Footprint records off the .kicad_pcb
# ---------------------------------------------------------------------------


@dataclass
class FootprintRecord:
    """The slice of one ``(footprint …)`` instance the height/fit path needs."""
    ref: str
    footprint: str                            # library id, e.g. "Resistor_SMD:R_0603_1608Metric"
    at_mm: tuple[float, float]
    rotation_deg: float
    layer: str                                # "F.Cu" | "B.Cu"
    courtyard_bbox_local: Optional[tuple[float, float, float, float]] = None
    pad_bbox_local: Optional[tuple[float, float, float, float]] = None
    models: list[ModelRef] = field(default_factory=list)

    @property
    def side(self) -> str:
        return "bottom" if self.layer.startswith("B.") else "top"

    def world_bbox(self) -> Optional[tuple[float, float, float, float]]:
        """World-frame XY AABB (board coords) from the courtyard when present,
        else the pad hull. Rotation via the pcbnew-verified y-down transform
        ``R(-rot)`` (matches ``pcb_writer._rotate2``)."""
        local = self.courtyard_bbox_local or self.pad_bbox_local
        if local is None:
            return None
        x0, y0, x1, y1 = local
        r = math.radians(-self.rotation_deg)
        c, s = math.cos(r), math.sin(r)
        xs, ys = [], []
        for lx, ly in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
            xs.append(self.at_mm[0] + lx * c - ly * s)
            ys.append(self.at_mm[1] + lx * s + ly * c)
        return (min(xs), min(ys), max(xs), max(ys))


def _num(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _xyz_of(node: list, tag: str, default: tuple[float, float, float],
            ) -> tuple[float, float, float]:
    child = sexpr.first(node, tag)
    if child is None:
        return default
    xyz = sexpr.first(child, "xyz")
    if xyz is None or len(xyz) < 4:
        return default
    return (_num(xyz[1]), _num(xyz[2]), _num(xyz[3]))


def _parse_model(node: list) -> ModelRef:
    path_raw = str(node[1]) if len(node) > 1 else ""
    offset = _xyz_of(node, "offset", (0.0, 0.0, 0.0))
    # Legacy `(at (xyz …))` offsets are in INCHES (KiCad quirk); modern
    # `(offset (xyz …))` is mm. Only one form appears per block.
    if sexpr.first(node, "offset") is None:
        at = _xyz_of(node, "at", (0.0, 0.0, 0.0))
        offset = (at[0] * 25.4, at[1] * 25.4, at[2] * 25.4)
    return ModelRef(
        path_raw=path_raw,
        offset_mm=offset,
        rotate_deg=_xyz_of(node, "rotate", (0.0, 0.0, 0.0)),
        scale=_xyz_of(node, "scale", (1.0, 1.0, 1.0)),
    )


_CRTYD_LAYERS = {"F.CrtYd", "B.CrtYd"}


def _bbox_accumulate(xs: list[float], ys: list[float], node: list) -> None:
    for tag in ("start", "end", "mid", "center"):
        child = sexpr.first(node, tag)
        if child is not None and len(child) >= 3:
            xs.append(_num(child[1])); ys.append(_num(child[2]))
    pts = sexpr.first(node, "pts")
    if pts is not None:
        for xy in pts:
            if isinstance(xy, list) and sexpr.tag_of(xy) == "xy" and len(xy) >= 3:
                xs.append(_num(xy[1])); ys.append(_num(xy[2]))


def _courtyard_bbox_local(fp_node: list) -> Optional[tuple[float, float, float, float]]:
    xs: list[float] = []; ys: list[float] = []
    for tag in ("fp_line", "fp_rect", "fp_poly", "fp_arc", "fp_circle"):
        for g in sexpr.find_all(fp_node, tag):
            layer = sexpr.value_of(g, "layer")
            if str(layer) not in _CRTYD_LAYERS:
                continue
            _bbox_accumulate(xs, ys, g)
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def _pad_bbox_local(fp_node: list) -> Optional[tuple[float, float, float, float]]:
    """The pads' hull in the FOOTPRINT's frame (``world_bbox`` turns it by the
    footprint's rotation afterwards).

    A pad's ``(at … A)`` in a board file is its ABSOLUTE angle (SR-3442), so in
    this frame the rectangle sits at ``A − F``. Turning the size by ``A``
    itself exchanged width and height on every non-square pad of a
    quarter-turned footprint — once here, and ``world_bbox`` turned the box
    again (SR-3460). A pad drawn at an odd angle gets the box round its turned
    rectangle. A pad's drill ``(offset …)`` moves its shape off its position
    (SR-3503): the hull is of the copper, not of the holes. A trapezoid's box
    holds its wide side (SR-3531)."""
    frot = parse_at(fp_node)[2]
    xs: list[float] = []; ys: list[float] = []
    for pad in sexpr.find_all(fp_node, "pad"):
        at = sexpr.first(pad, "at")
        size = sexpr.first(pad, "size")
        if at is None or size is None or len(at) < 3 or len(size) < 3:
            continue
        prot = _num(at[3]) if len(at) >= 4 else 0.0
        if is_custom_pad(pad):
            # #310: a custom pad's (size …) is its anchor; the box of its copper
            x0, y0, x1, y1 = file_pad_box(
                (0.0, 0.0, 0.0), pad, (_num(at[1]), _num(at[2]), prot - frot)).aabb()
            xs.extend((x0, x1))
            ys.extend((y0, y1))
            continue
        x0, y0, x1, y1 = file_pad_rect(
            (0.0, 0.0, 0.0), (_num(at[1]), _num(at[2]), prot - frot),
            (_num(size[1]), _num(size[2])), pad_shape_offset(pad),
            pad_rect_delta(pad)).aabb()
        xs.extend((x0, x1)); ys.extend((y0, y1))
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def iter_pcb_footprints(pcb_path: Path | str) -> list[FootprintRecord]:
    """Parse every footprint instance out of a ``.kicad_pcb`` (offline; no
    KiCad process). The pad AABB is footprint-local (see above), and the
    footprint's rotation is stored so ``world_bbox`` can rotate the local
    box."""
    doc = sexpr.load(pcb_path)
    out: list[FootprintRecord] = []
    for fp in sexpr.find_all(doc, "footprint"):
        if len(fp) < 2 or not isinstance(fp[1], str):
            continue
        at = sexpr.first(fp, "at")
        if at is None or len(at) < 3:
            continue
        out.append(FootprintRecord(
            ref=_fp_reference(fp),
            footprint=str(fp[1]),
            at_mm=(_num(at[1]), _num(at[2])),
            rotation_deg=_num(at[3]) if len(at) >= 4 else 0.0,
            layer=str(sexpr.value_of(fp, "layer", "F.Cu")),
            courtyard_bbox_local=_courtyard_bbox_local(fp),
            pad_bbox_local=_pad_bbox_local(fp),
            models=[_parse_model(m) for m in sexpr.find_all(fp, "model")
                    if len(m) > 1],
        ))
    return out


# ---------------------------------------------------------------------------
# Package-family heuristic heights
# ---------------------------------------------------------------------------

# Typical MAXIMUM package heights, mm — JEDEC outline maxima / common
# datasheet values. These are estimates for parts with no 3D model; the
# `heuristic` source label always rides along. Order matters: first match wins.
_CHIP_R_MM = {"01005": 0.15, "0201": 0.3, "0402": 0.35, "0603": 0.55,
              "0805": 0.65, "1206": 0.7, "1210": 0.7, "2010": 0.7, "2512": 0.7}
_CHIP_C_MM = {"01005": 0.3, "0201": 0.4, "0402": 0.6, "0603": 0.9,
              "0805": 1.45, "1206": 1.8, "1210": 2.8, "1812": 2.8, "2220": 2.8}
_CHIP_L_MM = {"0201": 0.4, "0402": 0.7, "0603": 1.0, "0805": 1.4,
              "1206": 1.8, "1210": 2.0}

_FAMILY_HEIGHTS_MM: list[tuple[str, float, str]] = [
    # (regex on the footprint name, sans library prefix; height; label)
    (r"^SOIC-\d+W|^SOIC-\d+_.*[^P]7\.5x", 2.65, "SOIC wide (JEDEC MS-013 max)"),
    (r"^SOIC|^SO-\d|^SOP", 1.75, "SOIC (JEDEC MS-012 max)"),
    (r"^TSSOP|^SSOP|^MSOP|^HTSSOP", 1.2, "TSSOP/SSOP/MSOP max"),
    (r"^SOT-23|^SOT23|^TSOT-23", 1.45, "SOT-23 family max (SOT-23-5/6)"),
    (r"^SC-70|^SOT-323", 1.1, "SC-70 max"),
    (r"^SOT-89", 1.6, "SOT-89 max"),
    (r"^SOT-223", 1.8, "SOT-223 max"),
    (r"^TO-252|^DPAK", 2.4, "DPAK max"),
    (r"^TO-263|^D2PAK", 4.6, "D2PAK max"),
    (r"^TO-220.*Vertical", 20.0, "TO-220 vertical (body top above board)"),
    (r"^TO-220", 4.6, "TO-220 horizontal"),
    (r"^TO-92", 5.2, "TO-92 seated"),
    (r"^(V|W|U|T|HV)?QFN|^DFN|^MLF|^MLP|^LGA", 1.0, "QFN/DFN family max"),
    (r"^LQFP", 1.6, "LQFP max"),
    (r"^TQFP", 1.2, "TQFP max"),
    (r"^PQFP", 3.4, "PQFP max"),
    (r"^WLCSP|^CSP|^DSBGA", 0.7, "WLCSP typical max"),
    (r"^(F|LF|TF|VF)?BGA", 1.7, "BGA conservative max"),
    (r"^DIP-|^PDIP", 4.6, "PDIP seated"),
    (r"^(D_)?SOD-123", 1.35, "SOD-123 max"),
    (r"^(D_)?SOD-323", 1.0, "SOD-323 max"),
    (r"^(D_)?SOD-523", 0.8, "SOD-523 max"),
    (r"^D_SMA|^SMA(?![A-Z])", 2.5, "DO-214AC/SMA max"),
    (r"^D_SMB|^SMB(?![A-Z])", 2.6, "DO-214AA/SMB max"),
    (r"^D_SMC|^SMC(?![A-Z])", 2.7, "DO-214AB/SMC max"),
    (r"^CP_Radial", 12.0, "radial electrolytic typical (VARIES 5-50mm — "
                          "attach a real model for anything height-critical)"),
    (r"^PinHeader.*Vertical|^PinSocket.*Vertical", 8.6,
     "2.54mm vertical header (insulator + pin)"),
    (r"^PinHeader.*Horizontal", 2.6, "2.54mm horizontal header body"),
    (r"^USB_C", 3.3, "USB-C receptacle typical"),
    (r"^USB_Micro|^USB_Mini", 3.0, "USB micro/mini receptacle typical"),
    (r"^USB_A", 7.0, "USB-A receptacle typical"),
    (r"^Crystal_SMD", 1.2, "SMD crystal typical max"),
    (r"^TestPoint", 0.1, "test point (flat copper / small pad)"),
    (r"^MountingHole", 0.0, "mounting hole (no body)"),
]

# Height encoded in the footprint stem itself.
_NAME_DXH_RE = re.compile(
    r"^(?:C_Elec|CP_Elec)_(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)")     # D x H
_NAME_H_RE = re.compile(r"_H(\d+(?:\.\d+)?)mm")                 # …_H12.5mm
_CHIP_RE = re.compile(r"^([RCLD]|LED)_(\d{4,5})_")


def heuristic_height_mm(footprint: str) -> tuple[Optional[float], str]:
    """(height, note) for a footprint library id, or ``(None, reason)``."""
    name = footprint.split(":", 1)[-1]

    m = _NAME_H_RE.search(name)
    if m:
        return float(m.group(1)), "height parsed from footprint name (_H…mm)"
    m = _NAME_DXH_RE.match(name)
    if m:
        return float(m.group(2)), "height parsed from footprint name (DxH)"

    m = _CHIP_RE.match(name)
    if m:
        prefix, code = m.group(1), m.group(2)
        table = {"R": _CHIP_R_MM, "C": _CHIP_C_MM, "L": _CHIP_L_MM,
                 "D": _CHIP_C_MM, "LED": _CHIP_C_MM}[prefix]
        h = table.get(code)
        if h is not None:
            return h, f"chip {prefix}_{code} typical max"

    # Bare emitter names like "R_0603" (kicad_mcp minimal catalog).
    m = re.match(r"^([RCLD]|LED)_(\d{4,5})$", name)
    if m:
        prefix, code = m.group(1), m.group(2)
        table = {"R": _CHIP_R_MM, "C": _CHIP_C_MM, "L": _CHIP_L_MM,
                 "D": _CHIP_C_MM, "LED": _CHIP_C_MM}[prefix]
        h = table.get(code)
        if h is not None:
            return h, f"chip {prefix}_{code} typical max"

    upper = name.upper()
    for pattern, h, label in _FAMILY_HEIGHTS_MM:
        if re.match(pattern, upper) or re.match(pattern, name):
            return h, label
    return None, f"no family heuristic for {name!r}"


# ---------------------------------------------------------------------------
# Public: per-part heights
# ---------------------------------------------------------------------------


@dataclass
class PartHeight:
    """Height data for one placed part.

    ``height_mm`` — extent above the part's mounting surface (mm), or None.
    ``below_board_mm`` — measured model protrusion below the seating plane
    (THT pins etc.); 0.0 when none / not measurable.
    ``height_source`` — ``"step" | "generated" | "heuristic" | None``.
    ``height_unknown`` — True iff no source produced a number. A heuristic
    hit is NOT unknown, but its source label keeps it honest.
    """
    ref: str
    footprint: str
    side: str                                  # "top" | "bottom"
    at_mm: tuple[float, float]
    height_mm: Optional[float]
    height_source: Optional[str]
    height_unknown: bool
    below_board_mm: float = 0.0
    model_path: Optional[str] = None
    xy_bbox_mm: Optional[tuple[float, float, float, float]] = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "ref": self.ref,
            "footprint": self.footprint,
            "side": self.side,
            "at_mm": list(self.at_mm),
            "height_mm": self.height_mm,
            "height_source": self.height_source,
            "height_unknown": self.height_unknown,
            "below_board_mm": self.below_board_mm,
            "model_path": self.model_path,
            "xy_bbox_mm": list(self.xy_bbox_mm) if self.xy_bbox_mm else None,
            "notes": list(self.notes),
        }


def _height_from_models(rec: FootprintRecord, pcb_dir: Path,
                        ) -> tuple[Optional[float], float, Optional[str],
                                   Optional[str], list[str]]:
    """Try every model on the footprint; first measurable one wins.

    Returns (height_mm, below_board_mm, source, model_path, notes)."""
    notes: list[str] = []
    for m in rec.models:
        p = resolve_model_path(m.path_raw, pcb_dir=pcb_dir)
        if p is None:
            notes.append(f"model not on disk: {m.path_raw}")
            continue
        refused = model_path_refusal(m.path_raw, p)          # SR-2655
        if refused:
            notes.append(refused)
            continue
        suffix = p.suffix.lower()
        if suffix in (".step", ".stp"):
            bbox, unit = step_bbox_mm_exact(p)
            source = "step"
        elif suffix == ".wrl":
            bbox, unit = wrl_bbox_mm(p)
            source = "generated"
        else:
            notes.append(f"unsupported model format: {p.name}")
            continue
        if bbox is None:
            notes.append(f"{p.name}: {unit}")
            continue
        if unit == "assumed_mm":
            notes.append(f"{p.name}: STEP header carries no recognizable "
                         f"LENGTH_UNIT — assumed mm")
        rot = m.rotate_deg
        if any(abs(a) % 90.0 > 1e-6 for a in rot):
            notes.append(
                f"{p.name}: non-90° model rotation {rot} — z-extent is the "
                f"rotated-AABB over-approximation (conservative)")
        zmin, zmax = model_z_span_mm(bbox, m)
        height = max(0.0, zmax)
        below = max(0.0, -zmin)
        return height, below, source, str(p), notes
    return None, 0.0, None, None, notes


def part_heights(pcb_path: Path | str) -> list[PartHeight]:
    """Derive a height for every footprint on the board.

    Preference: attached STEP → generated ``.wrl`` → package-family
    heuristic → unknown. Purely file-based (no live KiCad)."""
    pcb = Path(pcb_path)
    out: list[PartHeight] = []
    for rec in iter_pcb_footprints(pcb):
        h, below, source, model_path, notes = _height_from_models(rec, pcb.parent)
        if h is None:
            hh, note = heuristic_height_mm(rec.footprint)
            if hh is not None:
                h, source = hh, "heuristic"
                notes.append(note)
            else:
                notes.append(note)
        out.append(PartHeight(
            ref=rec.ref,
            footprint=rec.footprint,
            side=rec.side,
            at_mm=rec.at_mm,
            height_mm=h,
            height_source=source,
            height_unknown=h is None,
            below_board_mm=below,
            model_path=model_path,
            xy_bbox_mm=rec.world_bbox(),
            notes=notes,
        ))
    return out


def height_report(pcb_path: Path | str) -> dict:
    """JSON-friendly per-part height summary for the MCP surface."""
    parts = part_heights(pcb_path)
    by_source: dict[str, int] = {}
    for p in parts:
        key = p.height_source or "unknown"
        by_source[key] = by_source.get(key, 0) + 1
    measured = [p for p in parts if p.height_source in ("step", "generated")]
    return {
        "pcb": str(pcb_path),
        "part_count": len(parts),
        "by_source": by_source,
        "max_height_top_mm": max(
            (p.height_mm for p in parts
             if p.side == "top" and p.height_mm is not None), default=None),
        "max_height_bottom_mm": max(
            (p.height_mm for p in parts
             if p.side == "bottom" and p.height_mm is not None), default=None),
        "unknown_refs": [p.ref for p in parts if p.height_unknown],
        "measured_refs": [p.ref for p in measured],
        "parts": [p.to_dict() for p in parts],
    }


__all__ = [
    "Bbox3",
    "FootprintRecord",
    "ModelRef",
    "PartHeight",
    "heuristic_height_mm",
    "height_report",
    "iter_pcb_footprints",
    "model_z_span_mm",
    "part_heights",
    "resolve_model_path",
    "step_bbox_mm",
    "step_bbox_mm_exact",
    "step_unit_scale_mm",
    "wrl_bbox_mm",
]

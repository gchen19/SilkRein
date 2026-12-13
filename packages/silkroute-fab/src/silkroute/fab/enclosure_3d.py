"""Enclosure → solid geometry spec for mechanical-CAD 3D verification (SR-90).

:mod:`.enclosure` checks a board against an enclosure *analytically* (AABB
math over derived part heights). This module emits the same enclosure
constraint set as **explicit solids** a mechanical-CAD kernel (the DriftPin
MCP server, FreeCAD, cadquery, …) can assemble with the board's exported
STEP and verify by real boolean interference + minimum-clearance measurement
— the end-to-end acceptance gate the analytic checker approximates.

Coordinate frame — THE trap, stated explicitly
----------------------------------------------

Every solid is emitted in the **board-STEP frame**: the coordinate system of
``kicad-cli pcb export step`` run with the *default* origin (no
``--drill-origin`` / ``--grid-origin`` / ``--user-origin``). Assembly is
then trivial: import ``board.step``, create the solids verbatim, no
transform. Empirically pinned against kicad-cli 10.0 (and enforced by
``tests/test_enclosure_3d.py::test_board_step_frame_matches_kicad_cli``):

* ``x_step = x_board`` — board-file x carries over unchanged.
* ``y_step = -y_board`` — KiCad's y-down board frame flips to STEP's y-up.
* The board **substrate** (dielectric stack) spans ``z ∈ [0, t_core]`` where
  ``t_core`` is the stackup's summed dielectric thickness (KiCad's default
  1.51 mm for a 1.6 mm 2-layer board when no stackup section exists).
* 3D component models seat at ``z = t_core + t_cu_front + 0.05`` (top side)
  and ``z = -(t_cu_back + 0.05)`` (bottom side, mirrored). The 0.05 mm is a
  KiCad exporter constant (measured on 10.0.0; independent of solder-mask
  thickness and of ``--no-extra-pad-thickness``).

All lengths are **mm** throughout (STEP file, spec, DriftPin API).

Z anchoring — dual anchor, agreement by construction
----------------------------------------------------

The analytic checker's Z stack (standoff + ``(general thickness)`` board +
clearances) and the STEP's physical stack disagree by ~0.1 mm: the seat
planes sit ``2·(t_cu + 0.05)`` apart around the substrate, which is not
exactly ``(general thickness)``. We anchor so the mismatch is absorbed
*inside the board slab* — where nothing is checked — and the **air gaps on
both sides of the board are exact**:

* Solids above the board (lid, top zone ceilings) are placed relative to
  the *top seat plane*: the lid underside sits ``top_space`` above it,
  where ``top_space = envelope_Z - standoff - board_thickness`` is the
  analytic checker's own head-room number.
* Solids below the board (floor, bosses, bottom zone floors) are placed
  relative to the *bottom seat plane*: the floor sits ``standoff`` below it.
* Generic keep-out volumes anchor by which side of the board their z-span
  midpoint falls on (they model bosses/ribs attached to one shell half).

Consequence: ``min_clearance(part, lid) == analytic margin + required
clearance`` exactly, and interference verdicts agree with
:func:`kicad_mcp.enclosure.check_enclosure_fit` by construction for every
part whose height source is measured geometry (the STEP itself).

Handshake with a mechanical-CAD session
---------------------------------------

1. ``kicad-cli pcb export step -o board.step <pcb>`` (default origin; models
   must resolve — attach real solids first, e.g. via
   :func:`kicad_mcp.threed.generate.generate_and_attach` with
   ``emit_step=True``).
2. ``spec = enclosure_to_solid_spec(enclosure, pcb)``.
3. In the CAD session: import ``board.step``; for every entry in
   ``spec["solids"]`` create the box/cylinder verbatim; for every entry in
   ``spec["cuts"]`` boolean-subtract it from the solid named by
   ``apply_to`` (port windows through walls).
4. Sanity-gate the frame alignment **before** trusting any verdict: the
   imported board substrate's AABB must match ``spec["board_step"]
   ["substrate_box_mm"]`` (this catches a non-default export origin — the
   classic silent failure mode).
5. Run interference (expect none) + min-clearance per
   ``spec["expected_checks"]``; cross-check against
   ``check_enclosure_fit(pcb, enclosure)``.

See ``design/enclosure_3d_verify_2026-07-11.md`` for a worked DriftPin demo
with numbers.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from silkroute.core import sexpr
from silkroute.fab.enclosure import (
    EnclosureSpec,
    board_outline_bbox,
    board_thickness_mm,
    parse_enclosure_spec,
)

# KiCad's default copper thickness when the stackup doesn't say (mm).
_DEFAULT_CU_MM = 0.035

# Empirical kicad-cli STEP exporter constant: 3D models seat this far beyond
# the copper face on each side (measured on 10.0.0; see module docstring).
KICAD_STEP_SEAT_EXTRA_MM = 0.05

# Dielectric stackup layer types that contribute to the exported board body.
_DIELECTRIC_TYPES = {"core", "prepreg"}


# ---------------------------------------------------------------------------
# Board-STEP frame prediction
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BoardStepFrame:
    """Where the board lands in its own exported STEP's frame (mm).

    ``substrate_z_mm`` — z-span of the dielectric body.
    ``seat_top_z_mm`` / ``seat_bottom_z_mm`` — the planes F.Cu / B.Cu
    component models seat on.
    ``xy_bbox_mm`` — the outline AABB mapped to STEP xy (y negated).
    """
    outline_board_mm: tuple[float, float, float, float]
    xy_bbox_mm: tuple[float, float, float, float]
    substrate_z_mm: tuple[float, float]
    seat_top_z_mm: float
    seat_bottom_z_mm: float
    board_thickness_mm: float
    cu_front_mm: float
    cu_back_mm: float
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "convention": (
                "kicad-cli pcb export step, DEFAULT origin (no --drill-origin/"
                "--grid-origin/--user-origin): x_step=x_board, y_step=-y_board, "
                "substrate z in [0, sum(dielectrics)], models seat at "
                "+/-(t_cu + 0.05) beyond the substrate faces "
                "(kicad-cli 10.0 empirical)"),
            "units": "mm",
            "outline_board_mm": [round(v, 4) for v in self.outline_board_mm],
            "xy_bbox_mm": [round(v, 4) for v in self.xy_bbox_mm],
            "substrate_z_mm": [round(v, 4) for v in self.substrate_z_mm],
            "substrate_box_mm": [round(v, 4) for v in (
                self.xy_bbox_mm[0], self.xy_bbox_mm[1], self.substrate_z_mm[0],
                self.xy_bbox_mm[2], self.xy_bbox_mm[3], self.substrate_z_mm[1])],
            "seat_top_z_mm": round(self.seat_top_z_mm, 4),
            "seat_bottom_z_mm": round(self.seat_bottom_z_mm, 4),
            "board_thickness_mm": self.board_thickness_mm,
            "cu_front_mm": self.cu_front_mm,
            "cu_back_mm": self.cu_back_mm,
            "seat_extra_mm": KICAD_STEP_SEAT_EXTRA_MM,
            "warnings": list(self.warnings),
        }


def _stackup_thicknesses(pcb_path: Path | str,
                         ) -> tuple[Optional[float], float, float]:
    """(summed dielectric, F.Cu, B.Cu) thickness in mm off the stackup
    section; dielectric is None when there is no stackup."""
    doc = sexpr.load(pcb_path)
    dielectric: Optional[float] = None
    cu_front = _DEFAULT_CU_MM
    cu_back = _DEFAULT_CU_MM
    for setup in sexpr.find_all(doc, "setup"):
        for stackup in sexpr.find_all(setup, "stackup"):
            total = 0.0
            saw_dielectric = False
            for layer in sexpr.find_all(stackup, "layer"):
                ltype = str(sexpr.value_of(layer, "type", "")).lower()
                th = sexpr.value_of(layer, "thickness")
                name = str(layer[1]) if len(layer) > 1 else ""
                if ltype in _DIELECTRIC_TYPES:
                    saw_dielectric = True
                    if th is not None:
                        total += float(th)
                elif ltype == "copper" and th is not None:
                    if name == "F.Cu":
                        cu_front = float(th)
                    elif name == "B.Cu":
                        cu_back = float(th)
            if saw_dielectric:
                dielectric = total
    return dielectric, cu_front, cu_back


def board_step_frame(pcb_path: Path | str) -> BoardStepFrame:
    """Predict the exported-STEP placement of ``pcb_path`` (see module
    docstring for the pinned convention).

    Raises ``ValueError`` when the board has no Edge.Cuts outline."""
    pcb = Path(pcb_path)
    outline = board_outline_bbox(pcb)
    if outline is None:
        raise ValueError(
            f"{pcb} has no Edge.Cuts outline — cannot predict its STEP frame")
    thickness, th_warn = board_thickness_mm(pcb)
    warnings: list[str] = [th_warn] if th_warn else []

    dielectric, cu_front, cu_back = _stackup_thicknesses(pcb)
    if dielectric is None:
        dielectric = max(0.0, thickness - cu_front - cu_back)
        warnings.append(
            f"no stackup section — substrate assumed {dielectric:.3f} mm "
            f"(board thickness {thickness} mm minus two "
            f"{_DEFAULT_CU_MM} mm copper layers)")

    x0, y0, x1, y1 = outline
    return BoardStepFrame(
        outline_board_mm=outline,
        xy_bbox_mm=(x0, -y1, x1, -y0),          # y flip: board y-down → STEP y-up
        substrate_z_mm=(0.0, dielectric),
        seat_top_z_mm=dielectric + cu_front + KICAD_STEP_SEAT_EXTRA_MM,
        seat_bottom_z_mm=-(cu_back + KICAD_STEP_SEAT_EXTRA_MM),
        board_thickness_mm=thickness,
        cu_front_mm=cu_front,
        cu_back_mm=cu_back,
        warnings=tuple(warnings),
    )


# ---------------------------------------------------------------------------
# Solid emission
# ---------------------------------------------------------------------------


def _box(name: str, role: str, x0, y0, z0, x1, y1, z1, **extra) -> dict:
    out = {
        "name": name,
        "role": role,
        "shape": "box",
        "box_mm": [round(float(v), 4) for v in (x0, y0, z0, x1, y1, z1)],
    }
    out.update(extra)
    return out


def _cyl(name: str, role: str, cx, cy, diameter, z0, z1, **extra) -> dict:
    out = {
        "name": name,
        "role": role,
        "shape": "cylinder",
        "center_mm": [round(float(cx), 4), round(float(cy), 4)],
        "diameter_mm": round(float(diameter), 4),
        "z_mm": [round(float(z0), 4), round(float(z1), 4)],
    }
    out.update(extra)
    return out


def enclosure_to_solid_spec(
    enclosure: dict | EnclosureSpec,
    pcb_path: Path | str,
    *,
    wall_mm: float = 2.0,
    lid_mm: float = 2.0,
    floor_mm: float = 2.0,
) -> dict:
    """Emit ``enclosure`` as explicit solids in ``pcb_path``'s board-STEP
    frame (mm), ready for a mechanical-CAD interference/min-clearance run.

    ``wall_mm`` / ``lid_mm`` / ``floor_mm`` are shell material thicknesses —
    they only give the enclosure material physical depth; every *inner* face
    (the surfaces that can collide with the board) comes from the enclosure
    spec itself.

    Returns a dict (see module docstring for the handshake):

    * ``solids`` — boxes ``{name, role, shape:"box", box_mm:[x0,y0,z0,
      x1,y1,z1]}`` and cylinders ``{name, role, shape:"cylinder",
      center_mm:[x,y], diameter_mm, z_mm:[z0,z1]}``. Roles: ``lid``,
      ``floor``, ``wall``, ``zone_ceiling``, ``zone_floor``, ``keepout``,
      ``boss``. Walls are emitted disjoint (west/east own the corners) so
      the set can be fused or checked pairwise without self-intersection.
    * ``cuts`` — port-window boxes to boolean-subtract, each carrying
      ``apply_to`` (the wall solid's name).
    * ``board_step`` — the frame prediction (:func:`board_step_frame`),
      including ``substrate_box_mm`` for the import-alignment sanity gate.
    * ``expected_checks`` — the clearance contract: interference must be
      empty; per-role minimum clearances against the board assembly.
    """
    enc = (enclosure if isinstance(enclosure, EnclosureSpec)
           else parse_enclosure_spec(enclosure))
    frame = board_step_frame(pcb_path)

    ex, ey, ez = enc.internal_size_mm
    x0b, y0b, x1b, y1b = frame.outline_board_mm
    bw = x1b - x0b
    bh = y1b - y0b
    if enc.board_offset_mm is not None:
        offset = enc.board_offset_mm
    else:
        offset = ((ex - bw) / 2.0, (ey - bh) / 2.0)

    # Cavity → STEP: pure translations (derivation in enclosure.py's frame
    # doc composed with y_step = -y_board).
    x_off = x0b - offset[0]                     # x_step = x_off + x_cavity
    y_off = -y1b - offset[1]                    # y_step = y_off + y_cavity

    def sx(cx: float) -> float:
        return x_off + cx

    def sy(cy: float) -> float:
        return y_off + cy

    # Dual z anchor (module docstring): below-board solids ride the bottom
    # seat plane, above-board solids ride the top seat plane.
    thickness = frame.board_thickness_mm
    top_space = ez - enc.standoff_height_mm - thickness
    z_floor = frame.seat_bottom_z_mm - enc.standoff_height_mm  # cavity z=0
    z_ceiling = frame.seat_top_z_mm + top_space                # cavity z=ez

    def z_bottom_anchored(cz: float) -> float:
        return frame.seat_bottom_z_mm + (cz - enc.standoff_height_mm)

    def z_top_anchored(cz: float) -> float:
        return frame.seat_top_z_mm + (cz - enc.standoff_height_mm - thickness)

    # Cavity corners in STEP xy.
    cx0, cy0, cx1, cy1 = sx(0.0), sy(0.0), sx(ex), sy(ey)

    solids: list[dict] = [
        _box("floor", "floor",
             cx0 - wall_mm, cy0 - wall_mm, z_floor - floor_mm,
             cx1 + wall_mm, cy1 + wall_mm, z_floor),
        _box("lid", "lid",
             cx0 - wall_mm, cy0 - wall_mm, z_ceiling,
             cx1 + wall_mm, cy1 + wall_mm, z_ceiling + lid_mm),
        # Disjoint wall ring: west/east span the full outer y (they own the
        # corners), south/north span only the inner x extent.
        _box("wall_west", "wall",
             cx0 - wall_mm, cy0 - wall_mm, z_floor,
             cx0, cy1 + wall_mm, z_ceiling),
        _box("wall_east", "wall",
             cx1, cy0 - wall_mm, z_floor,
             cx1 + wall_mm, cy1 + wall_mm, z_ceiling),
        _box("wall_south", "wall",
             cx0, cy0 - wall_mm, z_floor,
             cx1, cy0, z_ceiling),
        _box("wall_north", "wall",
             cx0, cy1, z_floor,
             cx1, cy1 + wall_mm, z_ceiling),
    ]

    for zone in enc.zones:
        zx0, zy0, zx1, zy1 = zone.rect_mm
        if zone.side in ("top", "both"):
            solids.append(_box(
                f"zone_ceiling_{zone.name}", "zone_ceiling",
                sx(zx0), sy(zy0), frame.seat_top_z_mm + zone.max_height_mm,
                sx(zx1), sy(zy1), z_ceiling,
                zone=zone.name, max_height_mm=zone.max_height_mm, side="top"))
        if zone.side in ("bottom", "both"):
            solids.append(_box(
                f"zone_floor_{zone.name}", "zone_floor",
                sx(zx0), sy(zy0), z_floor,
                sx(zx1), sy(zy1),
                frame.seat_bottom_z_mm - zone.max_height_mm,
                zone=zone.name, max_height_mm=zone.max_height_mm,
                side="bottom"))

    board_mid_cavity = enc.standoff_height_mm + thickness / 2.0
    for ko in enc.keepouts:
        kx0, ky0, kx1, ky1 = ko.rect_mm
        mid = (ko.z_mm[0] + ko.z_mm[1]) / 2.0
        anchor = z_bottom_anchored if mid <= board_mid_cavity else z_top_anchored
        solids.append(_box(
            f"keepout_{ko.name}", "keepout",
            sx(kx0), sy(ky0), anchor(ko.z_mm[0]),
            sx(kx1), sy(ky1), anchor(ko.z_mm[1]),
            z_anchor=("bottom_seat" if anchor is z_bottom_anchored
                      else "top_seat")))

    for b in enc.boss_positions:
        d = (b.keepout_diameter_mm if b.keepout_diameter_mm is not None
             else b.hole_diameter_mm)
        solids.append(_cyl(
            f"boss_{b.name}" if b.name else "boss", "boss",
            sx(b.at_mm[0]), sy(b.at_mm[1]), d,
            z_floor, frame.seat_bottom_z_mm))

    # Port windows: cuts through the named wall, slightly proud of the wall
    # faces so the boolean subtraction is watertight.
    eps = 0.1
    cuts: list[dict] = []
    for w in enc.port_windows:
        if w.z_mm is not None:
            mid = (w.z_mm[0] + w.z_mm[1]) / 2.0
            anchor = (z_bottom_anchored if mid <= board_mid_cavity
                      else z_top_anchored)
            wz0, wz1 = anchor(w.z_mm[0]), anchor(w.z_mm[1])
        else:
            wz0, wz1 = z_floor, z_ceiling
        lo = w.center_mm - w.width_mm / 2.0
        hi = w.center_mm + w.width_mm / 2.0
        if w.wall == "west":
            box = (cx0 - wall_mm - eps, sy(lo), wz0, cx0 + eps, sy(hi), wz1)
        elif w.wall == "east":
            box = (cx1 - eps, sy(lo), wz0, cx1 + wall_mm + eps, sy(hi), wz1)
        elif w.wall == "south":
            box = (sx(lo), cy0 - wall_mm - eps, wz0, sx(hi), cy0 + eps, wz1)
        else:                                   # north
            box = (sx(lo), cy1 - eps, wz0, sx(hi), cy1 + wall_mm + eps, wz1)
        cuts.append(_box(
            w.name or f"window_{w.ref}", "port_window", *box,
            apply_to=f"wall_{w.wall}", ref=w.ref))

    return {
        "name": enc.name,
        "units": "mm",
        "frame": "board_step",
        "board_step": frame.to_dict(),
        "pcb": str(pcb_path),
        "cavity_to_step": {
            "x_offset_mm": round(x_off, 4),
            "y_offset_mm": round(y_off, 4),
            "z_floor_mm": round(z_floor, 4),
            "z_ceiling_mm": round(z_ceiling, 4),
            "z_anchor": (
                "below-board solids: z_step = seat_bottom + (z_cavity - "
                "standoff); above-board solids: z_step = seat_top + "
                "(z_cavity - standoff - board_thickness) — air gaps exact, "
                "seat-vs-thickness mismatch absorbed inside the board slab"),
        },
        "shell": {"wall_mm": wall_mm, "lid_mm": lid_mm, "floor_mm": floor_mm},
        "solids": solids,
        "cuts": cuts,
        "expected_checks": {
            "alignment_gate": (
                "imported board substrate AABB must equal "
                "board_step.substrate_box_mm (catches a non-default export "
                "origin)"),
            "interference": "no board-vs-enclosure pair may intersect",
            "min_clearance_mm": {
                "lid": enc.top_clearance_mm,
                "zone_ceiling": 0.0,
                "floor": enc.bottom_clearance_mm,
                "zone_floor": 0.0,
                "wall": enc.board_xy_clearance_mm,
                "keepout": 0.0,
                "boss": 0.0,
            },
            "note": (
                "zone/keepout/boss ceilings are hard limits (analytic margin "
                "== measured gap); lid/floor/wall carry the spec's required "
                "air clearances on top of non-interference (measured gap == "
                "analytic margin + required clearance)"),
        },
    }


__all__ = [
    "KICAD_STEP_SEAT_EXTRA_MM",
    "BoardStepFrame",
    "board_step_frame",
    "enclosure_to_solid_spec",
]

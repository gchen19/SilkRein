"""SR-3305 — the declared solder mask in the FDTD rigs, as an effective-medium coat.

A stackup that declares a solder mask (SR-3120: a thickness AND an ``epsilon_r``
on ``F.Mask`` / ``B.Mask``) describes a 10-40 um dielectric coat over the outer
copper and the laminate beside it. Until SR-3305 no openEMS rig drew it, so an
antenna, a stub or a feed line was solved as bare copper while the fabricated
board is under the mask.

**The coat is not meshed; it is homogenised into the mesh cells it sits in.**
A mesh line on each face of a 15 um coat makes a 15 um cell, and the CFL
timestep follows the smallest cell. Measured on the microstrip rig of
``kicad_mcp/scripts/openems_3305_mask_shift.py`` (JLCPCB's 15.24 / 30.48 um
coat of dk 3.8 on a zero-thickness strip): lines on the coat's faces halve the
timestep bound of a mesh that already has a 35 um foil cell (1.05e-13 ->
4.97e-14 s; 22-26 s -> 44-57 s of wall time on a busy box) and cut it 4.5x on
a rig whose smallest z cell is a quarter of an 0.8 mm laminate. On 3-D copper
it would be worse: that laminate coat ends 4.5 um under the top of 35 um
copper. Instead each cell the coat occupies is filled with the uniaxial
effective medium of a thin layer that fills the fraction ``f`` of the cell's
height:

* in the plane of the board (E tangential to the layer — the two parts are in
  parallel): ``eps = 1 + f (eps_mask - 1)``;
* through the board (E normal to it — in series):
  ``eps = 1 / (1 - f (1 - 1 / eps_mask))``.

Both are exact for a field that is uniform over the cell, which is the only
field an FDTD cell holds. No mesh line finer than the copper's own thickness
is added. The engine's timestep is set by the cell AND what is in it, so it
still moves a little: 9.37e-14 -> 8.77e-14 s (-6.4 %) on the stub-notch
fixture's board with the coat on both faces, against the 2x and more of
meshing the coat.

**How close that is** (same script, each masked / bare pair on one mesh):

=================  ==========  ==========  ==========  ================
50 ohm line        meshed      35 um cell  rig's cell  closed form
                   coat        (board)     (tuner)     (2-D BEM, 35 um)
=================  ==========  ==========  ==========  ================
0.8 mm, w 1.49 mm  -0.83 %     -0.80 %     -0.54 %     -1.21 %
0.2 mm, w 0.37 mm  -2.50 %     -2.35 %     -2.06 %     -3.62 %
=================  ==========  ==========  ==========  ================

(Z0; eps_eff moves by twice that, the other way.) In the 35 um cell an
exported board has, the homogenised coat gives 94-96 % of what the meshed coat
gives. In a rig with no foil cell (the IFA tuner's own mesh: a third of the
laminate) it gives 65-82 % — the field at a strip's edge is not uniform over a
cell that tall — which is why a tune is finished on the gate's mesh. Even the
meshed coat is 69 % of the closed-form shift here: these strips are
zero-thickness sheets (no side walls for the coat to sit on) on a mesh a
quarter of the laminate wide at the edges, where the 2-D solve resolves the
35 um wall and the edge field. So a width solved for the masked closed-form
figure and an FDTD rig carrying this coat agree on the mask to about a third
of the mask's own effect: 0.4 % of Z0 on 0.8 mm, 1.2 % on 0.2 mm.

Through the board export (3-D copper, the stub-notch fixture's 0.2 mm stackup,
``kicad_mcp/scripts/openems_3305_stub_notch_mask.py``): the bare-copper stub
notches 1.98 % lower once its board declares the mask (2.3302 -> 2.2841 GHz;
the closed form says 3.47 %), and the stub solved under the mask, on that
board, notches at 2.3725 GHz — 1.8 % above the bare pair, which is the part of
the closed-form correction this mesh does not see.

**An absorber against the board is not a rig for this** (or for anything: the
bare fixture reads 6.4 points apart on the two boxes). The stub-notch gate's
box has 0.5 mm of air under the ground plane and 2 mm above, and with a coat
on both faces — two more z lines — that run diverges (that script's
docstring; the gate's fixture declares no mask and is unchanged). Give a
masked board solved through ``simulate_ports`` the air the antenna gate has.

**Where the coat goes** (``thickness`` over the copper, ``over_laminate`` — or
the same figure — over the laminate beside it; KiCad's stackup, SR-3120):

* cell A, the outer copper's own z range (one cell in the exported-board
  mesh): the laminate coat, everywhere on the board. PEC copper drawn as a 3-D
  slab overrides it where the copper is. Copper drawn as a zero-thickness sheet
  on the laminate face (lossy copper, SR-1613, and the IFA tuner's rig) leaves
  cell A empty above it, so there the coat over the copper is drawn in cell A
  too, over the copper's own outline;
* cell B, the next cell outward (one forced line, as thick as the copper or
  the coat, whichever is more): the coat over 3-D copper, over the copper's
  outline, and whatever of either coat does not fit in cell A.

**Mask openings are carved** (:mod:`silkrein.core.analysis.mask_openings`,
SR-3150): pad apertures with their margin, tracks that list the mask layer,
graphics and zone fills on the mask layer become air in both cells.

**What owns no cell is not drawn (#717).** A pad's own opening usually takes the
pad's whole coat away. That coat would be a solid under a higher priority
everywhere: openEMS gives it no cell, reports it as an unused primitive, and the
antenna gate read the report as copper missing from the solve. So nothing is
drawn until every coat and opening is known, and what lies wholly under the
others is left out (:func:`.primitive_cover.needed`). A coat or an opening too
narrow for the mesh can still get no cell: it is listed apart from lost copper
(``engine_health["dropped_mask"]``), since the copper under it is in the solve.

**Not modelled:** the coat on the side walls of a trace (15 um, inside the
cell beside the copper — the laminate coat in cell A stands for it); the coat
over via pads; any loss in the mask (KiCad's stackup holds no loss tangent the
readers parse for it); and the boxes the exporter carves into a pour (the
clearance gap around foreign copper and, on an outline-drawn pour, a copper
keepout), which stay the laminate's material through the copper's cell, as
before.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise
from typing import Any

from .primitive_cover import Prim, needed

MODEL = "effective_medium_coat"
#: Above the substrate (0), below every metal (10) and every carve.
PRIO_COAT = 1
PRIO_COAT_COPPER = 2
PRIO_OPENING = 3


def effective_eps(eps_mask: float, fill: float) -> tuple[float, float]:
    """``(in-plane, normal)`` relative permittivity of a cell whose height is
    filled to the fraction ``fill`` by a layer of ``eps_mask`` (rest air)."""
    f = min(max(float(fill), 0.0), 1.0)
    return 1.0 + f * (eps_mask - 1.0), 1.0 / (1.0 - f * (1.0 - 1.0 / eps_mask))


def coat_material(csx, name: str, eps_mask: float, fill: float):
    """A CSXCAD material carrying :func:`effective_eps` (uniaxial, z normal)."""
    par, perp = effective_eps(eps_mask, fill)
    mat = csx.AddMaterial(name)
    mat.SetMaterialProperty(epsilon=[par, par, perp])
    mat.SetIsotropy(False)      # CSXCAD drops the vector unless told
    return mat


@dataclass(frozen=True)
class SideCoat:
    """The coat of one outer layer, as cells and fill fractions.

    ``z_face`` is the laminate face, ``sign`` +1 where the board's outside is
    up. Cell A is ``cell_a_mm`` high from the face, cell B ``cell_b_mm`` beyond
    it. ``sheet``: the copper is a zero-thickness sheet on the face.
    """
    layer: str
    thickness_mm: float
    eps_r: float
    over_laminate_mm: float
    z_face: float
    sign: int
    cell_a_mm: float
    cell_b_mm: float
    sheet: bool

    def _span(self, lo: float, hi: float) -> tuple[float, float]:
        a, b = self.z_face + self.sign * lo, self.z_face + self.sign * hi
        return (a, b) if a <= b else (b, a)

    @property
    def cell_a(self) -> tuple[float, float]:
        return self._span(0.0, self.cell_a_mm)

    @property
    def cell_b(self) -> tuple[float, float]:
        return self._span(self.cell_a_mm, self.cell_a_mm + self.cell_b_mm)

    @property
    def z_line(self) -> float:
        """The one mesh line the coat needs beyond the copper's own."""
        return self.z_face + self.sign * (self.cell_a_mm + self.cell_b_mm)

    def fills(self) -> dict[str, float]:
        """Fill fraction of each (cell, region): ``laminate_a`` / ``laminate_b``
        everywhere, ``copper_a`` / ``copper_b`` over the copper's outline."""
        a, b = self.cell_a_mm, self.cell_b_mm
        lam, cu = self.over_laminate_mm, self.thickness_mm
        out = {"laminate_a": min(lam, a) / a, "laminate_b": max(lam - a, 0.0) / b}
        if self.sheet:
            out.update(copper_a=min(cu, a) / a, copper_b=max(cu - a, 0.0) / b)
        else:                    # a 3-D slab fills cell A itself
            out.update(copper_a=0.0, copper_b=min(cu, b) / b)
        return out

    def to_dict(self) -> dict:
        return {"layer": self.layer, "thickness_mm": self.thickness_mm,
                "eps_r": self.eps_r, "over_laminate_mm": self.over_laminate_mm,
                "copper": "sheet" if self.sheet else "slab",
                "cell_a_mm": [round(v, 6) for v in self.cell_a],
                "cell_b_mm": [round(v, 6) for v in self.cell_b],
                "fill": {k: round(v, 4) for k, v in self.fills().items()}}


def plan_side(layer: str, mask, *, z_face: float, sign: int, cell_a_mm: float,
              sheet: bool) -> SideCoat:
    """The :class:`SideCoat` of ``mask`` over ``layer``. ``cell_a_mm`` is the
    height of the mesh cell on the laminate face: the copper's thickness in an
    exported board, the rig's own first cell where the copper has none."""
    return SideCoat(layer=layer, thickness_mm=mask.thickness_mm, eps_r=mask.eps_r,
                    over_laminate_mm=mask.base_mm, z_face=z_face, sign=sign,
                    cell_a_mm=cell_a_mm,
                    cell_b_mm=max(cell_a_mm, mask.thickness_mm), sheet=sheet)


class CoatPainter:
    """Draws one :class:`SideCoat` into a CSXCAD structure: the laminate coat
    over a rectangle, the copper coat over each outline it is handed, and air
    over each opening. Outlines are collected, and :meth:`finish` draws those
    that own a cell. Materials are made on first use, so a fill of zero adds
    nothing."""

    def __init__(self, csx, np, side: SideCoat) -> None:
        self.csx, self.np, self.side = csx, np, side
        self._fills = side.fills()
        self._mats: dict[str, Any] = {}
        self._copper: list[list] = []
        self._openings: list[list] = []
        self.n_not_drawn = 0        # copper outlines whose coat would own no cell

    def _mat(self, key: str):
        fill = self._fills[key]
        if fill <= 0.0:
            return None
        if key not in self._mats:
            tag = self.side.layer.replace(".", "_")
            self._mats[key] = coat_material(
                self.csx, f"mask_{tag}_{key}", self.side.eps_r, fill)
        return self._mats[key]

    def laminate(self, bbox) -> None:
        """The laminate coat over ``(xmin, ymin, xmax, ymax)``."""
        xmin, ymin, xmax, ymax = bbox
        for key, (z0, z1) in (("laminate_a", self.side.cell_a),
                              ("laminate_b", self.side.cell_b)):
            mat = self._mat(key)
            if mat is not None:
                mat.AddBox([xmin, ymin, z0], [xmax, ymax, z1], priority=PRIO_COAT)

    def copper(self, pts) -> None:
        """The coat over one copper outline, ``pts`` as ``(xs, ys)``."""
        self._copper.append(_ring(pts))

    def opening(self, pts) -> None:
        """Air over one mask opening, through both cells."""
        self._openings.append(_ring(pts))

    def _draw(self, mat, prims: list[Prim]) -> None:
        for p in prims:
            mat.AddLinPoly(self.np.asarray(p.ring, dtype=float).T, "z", p.z_low,
                           p.z_high - p.z_low, priority=p.priority)

    def finish(self) -> None:
        """Draw the collected outlines, once all of them are known."""
        a, b = self.side.cell_a, self.side.cell_b
        air = _owning([Prim(PRIO_OPENING, min(a[0], b[0]), max(a[1], b[1]), ring)
                       for ring in self._openings], [])
        if air:
            tag = self.side.layer.replace(".", "_")
            self._draw(self.csx.AddMaterial(f"mask_{tag}_opening", epsilon=1.0), air)
        # an opening spans both cells, so what it covers it covers in each
        coats = _owning([Prim(PRIO_COAT_COPPER, *a, ring) for ring in self._copper], air)
        self.n_not_drawn = len(self._copper) - len(coats)
        for key, (z0, z1) in (("copper_a", a), ("copper_b", b)):
            mat = self._mat(key) if coats else None
            if mat is not None:
                self._draw(mat, [c._replace(z_low=z0, z_high=z1) for c in coats])
        self._copper, self._openings = [], []


def _ring(pts) -> list[tuple[float, float]]:
    return [(float(x), float(y)) for x, y in zip(*pts, strict=True)]


def _owning(items: list[Prim], above: list[Prim]) -> list[Prim]:
    """Those of ``items`` that get a cell of their own beside ``above``."""
    if not items:
        return []
    return [p for p, own in zip(items, needed(items, above), strict=True) if own]


def draw_coats(painters: dict, summary: dict) -> None:
    """The export's last mask stage, after all copper has been handed over."""
    for painter in painters.values():
        painter.finish()
    if painters:
        summary["coats_not_drawn"] = {ly: p.n_not_drawn for ly, p in painters.items()}


def _stroke_rect(a, b, hw: float):
    """Corners ``(xs, ys)`` of the rectangle a stroke of half-width ``hw``
    sweeps from ``a`` to ``b``, grown by ``hw`` past both ends (a round cap,
    squared)."""
    import math
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = math.hypot(dx, dy)
    ux, uy = (dx / n, dy / n) if n > 0 else (1.0, 0.0)
    px, py = -uy * hw, ux * hw
    ax, ay, bx, by = a[0] - ux * hw, a[1] - uy * hw, b[0] + ux * hw, b[1] + uy * hw
    return ([ax + px, bx + px, bx - px, ax - px], [ay + py, by + py, by - py, ay - py])


def carve_openings(painter: CoatPainter, openings, bbox=None) -> int:
    """Air over every opening of one mask side (``MaskOpenings.by_side[...]``)
    that touches ``bbox``: each filled ring as drawn, each stroke as its swept
    rectangle. Returns how many shapes were carved."""
    n = 0
    for op in openings:
        if bbox is not None and (op.bbox[2] < bbox[0] or op.bbox[0] > bbox[2]
                                 or op.bbox[3] < bbox[1] or op.bbox[1] > bbox[3]):
            continue
        for ring in op.rings:
            if len(ring) >= 3:
                painter.opening(([p[0] for p in ring], [p[1] for p in ring]))
                n += 1
        if op.hw > 0:
            for line in op.lines + [r + r[:1] for r in op.rings]:
                for a, b in pairwise(line):
                    painter.opening(_stroke_rect(a, b, op.hw))
                    n += 1
    return n


def paint_sheet_rig(csx, np, mask, *, layer: str, z_face: float, sign: int,
                    cell_mm: float, board, copper_rects) -> SideCoat:
    """The coat of a rig whose copper is zero-thickness sheets on the laminate
    face (the IFA tuner): the laminate coat over ``board`` and the copper coat
    over each ``(x0, y0, x1, y1)`` of ``copper_rects``, in the rig's own cell
    of height ``cell_mm`` on the face. The caller forces the mesh line at the
    returned coat's ``cell_a`` far side."""
    side = plan_side(layer, mask, z_face=z_face, sign=sign, cell_a_mm=cell_mm, sheet=True)
    painter = CoatPainter(csx, np, side)
    painter.laminate(board)
    for x0, y0, x1, y1 in copper_rects:
        painter.copper(([x0, x1, x1, x0], [y0, y0, y1, y1]))
    painter.finish()
    return side


NOT_DECLARED = ("the stackup declares no solder mask (a thickness and an "
                "epsilon_r on F.Mask / B.Mask): bare copper")


def board_masks(stack_layers) -> dict:
    """``{outer copper layer: SolderMask}`` of a parsed stackup's declared masks."""
    return {ly.name: ly.mask for ly in stack_layers
            if ly.kind == "copper" and getattr(ly, "mask", None) is not None}


def add_board_coats(csx, np, masks: dict, layer_z: dict, sheet_z: dict, bbox,
                    pcb_path, warnings: list) -> tuple[dict, dict, list]:
    """The export stage: plan and draw the laminate coat and collect the openings
    of every declared mask. Returns ``(painters by copper layer, summary, the z
    mesh lines the coats need)``; the stages that draw copper hand its outlines
    over (``_CsxBuilder.coat``), and :func:`draw_coats` draws both at the end."""
    if not masks:
        return {}, {"modelled": False, "reason": NOT_DECLARED}, []
    top = max(layer_z, key=lambda ly: layer_z[ly][1])
    bottom = min(layer_z, key=lambda ly: layer_z[ly][0])
    painters: dict = {}
    skipped: list[str] = []
    for layer, mask in masks.items():
        if layer not in (top, bottom) or top == bottom:
            continue
        zb, zt = layer_z[layer]
        if zt - zb <= 0.0:
            skipped.append(layer)
            continue
        up = layer == top
        painters[layer] = CoatPainter(csx, np, plan_side(
            layer, mask, z_face=zb if up else zt, sign=1 if up else -1,
            cell_a_mm=zt - zb, sheet=bool(sheet_z)))
        painters[layer].laminate(bbox)
    if skipped:
        warnings.append(
            f"solder mask on {', '.join(skipped)} is not modelled: the stackup "
            f"gives that copper layer no thickness, so the coat has no cell")
    from silkrein.core import sexpr
    from silkrein.core.analysis.mask_openings import read_mask_openings
    openings = read_mask_openings(sexpr.load(pcb_path))
    carved = {}
    for layer, painter in painters.items():
        side = layer.replace(".Cu", ".Mask")
        carved[side] = carve_openings(painter, openings.by_side.get(side, []), bbox)
    # SR-3151: a mask whose material string lost its second thickness is drawn
    # on the one figure the readers use, and says so the way they do.
    flagged = [m.material_warning for m in masks.values() if m.material_warning]
    warnings.extend(w["message"] for w in flagged)
    summary = {
        "modelled": bool(painters), "model": MODEL,
        "sides": [p.side.to_dict() for p in painters.values()],
        "openings_carved": carved,
        "openings_not_read": dict(openings.not_read),
        "not_modelled": ["the coat on a trace's side walls", "the coat over via pads",
                         "loss in the mask"],
    }
    if flagged:
        summary["solder_mask_warnings"] = flagged
    if not painters:
        summary["reason"] = "no declared mask is on an outer copper layer with a thickness"
    # cell B needs its far line only where something is drawn in it
    z_lines = [p.side.z_line for p in painters.values()
               if p.side.fills()["laminate_b"] > 0.0 or p.side.fills()["copper_b"] > 0.0]
    return painters, summary, z_lines

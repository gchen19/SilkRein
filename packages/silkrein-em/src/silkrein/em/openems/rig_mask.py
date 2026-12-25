"""The declared solder mask in the MSL-port line rigs (#102).

``simulate_microstrip`` and the coupled-pair / crosstalk rig draw their traces as
zero-thickness sheets over one laminate, from the figures of a board file. Until #102
they drew bare copper whatever that file declared, while every board export and the
antenna rigs carried its mask (:mod:`.mask_coat`). Measured on both rigs, with the
bare and the coated solve on one mesh: ``design/openems_102_line_rigs_mask_2026-12-25.md``.

:func:`declared` reads the mask over the signal layer; ``None`` (no mask declared, or a
buried strip, which has none) leaves a rig exactly as it was. :meth:`RigMask.paint`
draws the coat in one cell as high as the board's own copper, the cell in which the
effective-medium coat gives 94-96 % of a meshed one, and air in the board's openings.

The closed forms beside a solve follow it. A single line's figures are the bare ones
moved by the 2-D solve's masked / bare ratio, on the longer of the trace's two sections
where an opening uncovers part of it, as the board readers do.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from silkrein.analysis.analysis.pdn import _parse_pcb
from silkrein.core import sexpr
from silkrein.core.analysis import line_models
from silkrein.core.analysis.board_stackup import safe_resolve_board_stackup
from silkrein.core.analysis.mask_openings import mask_coverage, open_length_mm, read_mask_openings
from silkrein.core.analysis.tline import (
    SolderMask,
    geometry_mask,
    layer_geometry,
    mask_out_of_range,
)

from .mask_coat import (
    MODEL,
    NOT_DECLARED,
    CoatPainter,
    board_masks,
    carve_openings,
    plan_side,
)

MASKED, BARE = "masked", "bare_copper"


@dataclass
class RigMask:
    """The mask over one outer layer, and what the board opens of it."""

    layer: str
    mask: SolderMask
    geo: dict                       # ``layer_geometry`` of the signal layer
    openings: list
    #: Length of the signal traces, and how much of it is under an opening.
    line_mm: float
    open_mm: float
    #: Kinds of mask opening the reader could not read, and how many.
    not_read: dict = field(default_factory=dict)
    drawn: dict = field(default_factory=dict)

    @property
    def cell_mm(self) -> float:
        return float(self.geo["copper_thickness_mm"])

    def paint(self, csx: Any, np: Any, *, h_mm: float, board: tuple, strips: list) -> list[float]:
        """Draw the coat over ``board`` and over each ``(x0, y0, x1, y1)`` of
        ``strips``, sheets at ``z = h_mm``. Returns the z mesh lines it needs."""
        side = plan_side(self.layer, self.mask, z_face=h_mm, sign=1, cell_a_mm=self.cell_mm,
                         sheet=True)
        painter = CoatPainter(csx, np, side)
        painter.laminate(board)
        for x0, y0, x1, y1 in strips:
            painter.copper(([x0, x1, x1, x0], [y0, y0, y1, y1]))
        carved = carve_openings(painter, self.openings, board)
        painter.finish()
        self.drawn = {**side.to_dict(), "openings_carved": carved}
        fills = side.fills()
        far = [side.z_line] if fills["laminate_b"] > 0 or fills["copper_b"] > 0 else []
        return [side.cell_a[1], *far]

    @property
    def basis(self) -> str:
        """Which closed form stands beside the solve."""
        half_open = self.open_mm > 0.5 * self.line_mm
        return BARE if half_open or mask_out_of_range(self.geo) else MASKED

    def why_bare(self) -> str | None:
        if bad := mask_out_of_range(self.geo):
            return "the declared mask is outside the closed form's range: " + "; ".join(bad)
        if self.basis == BARE:
            return "the board opens the mask over most of the trace"
        return None

    def says_basis(self) -> dict:
        why = self.why_bare()
        return {"basis": self.basis, **({"basis_reason": why} if why else {})}

    def _args(self) -> tuple:
        g, m = self.geo, self.mask
        return (g["height_mm"], g["copper_thickness_mm"], g["eps_r"], m.thickness_mm, m.eps_r,
                m.over_laminate_mm)

    def line_ratio(self, width_mm: float) -> float:
        """Z0 of a single line under the mask over its bare Z0. The conductor is the
        same, so its eps_eff goes by one over the square."""
        return line_models.microstrip_mask_ratio(width_mm, *self._args())

    def pair_ratios(self, width_mm: float, gap_mm: float) -> tuple[float, float]:
        """``(odd, even)`` impedance of a pair under the mask over the bare one."""
        return line_models.microstrip_pair_mask_ratio(width_mm, gap_mm, *self._args())

    def coupling_ratio(self, width_mm: float, gap_mm: float) -> float:
        """The pair's coupling coefficient ``(Ze - Zo) / (Ze + Zo)`` under the mask
        over the bare one."""
        h, t, eps_r = self._args()[:3]
        m = line_models.microstrip_pair_modes(width_mm, gap_mm, h, t, eps_r)
        ze, zo = m["z0e_ohm"], m["z0o_ohm"]
        odd, even = self.pair_ratios(width_mm, gap_mm)
        bare, coated = (ze - zo) / (ze + zo), (ze * even - zo * odd) / (ze * even + zo * odd)
        return coated / bare

    def summary(self) -> dict:
        """The result's ``solder_mask`` block, in the board export's words."""
        bad = self.mask.material_warning
        return {"modelled": True, "model": MODEL, "sides": [self.drawn],
                "openings_not_read": self.not_read,
                **({"solder_mask_warnings": [bad]} if bad else {}),
                "line_mm": round(self.line_mm, 3), "line_open_mm": round(self.open_mm, 3),
                "not_modelled": ["the coat on a trace's side walls", "loss in the mask"]}


def declared(pcb_path: Path | str, layer: str, nets: tuple[str, ...]) -> RigMask | None:
    """The mask the board declares over outer copper ``layer``, else ``None``.
    ``nets`` are the names of the traces the rig solves."""
    stack = list(safe_resolve_board_stackup(pcb_path).layers)
    geo = layer_geometry(stack, layer)
    mask = geometry_mask(geo) if geo else None
    if mask is None:
        return None
    pcb = _parse_pcb(pcb_path)
    names = {n.lstrip("/") for n in nets}
    tracks = [t for t in pcb["tracks"] if t.layer == layer
              and str(pcb["net_names"].get(t.net_id, "")).lstrip("/") in names]
    cov = mask_coverage(pcb_path, tracks, stack)
    rows = [cov.net(n) for n in {t.net_id for t in tracks}] if cov else []
    side = layer.replace(".Cu", ".Mask")
    openings = read_mask_openings(sexpr.load(pcb_path))
    return RigMask(layer, mask, geo, openings.by_side.get(side, []),
                   not_read=dict(openings.not_read),
                   line_mm=sum(r["outer_mm"] for r in rows),
                   open_mm=sum(open_length_mm(r) for r in rows))


#: Why the chip-antenna surrogate carries no coat: its records hold for the rig as drawn.
CHIP_RIG_BARE = (
    "the surrogate rig draws bare copper on both sides of the comparison: its one record was "
    "fitted that way, and a coat needs a re-fit (LIMITATIONS.md). Read the deltas against the "
    "reference board, where a coat both boards carry largely cancels, and not f_res_hz itself: "
    "on an inverted-F near 2.9 GHz the coat of a common fab lowered the resonance by 1.5 to 1.7 %")


def left_out_of_chip_rig(stackup: list) -> tuple[dict, list[str]]:
    """``(solder_mask, warnings)`` of a chip-antenna solve on a board with ``stackup``:
    never drawn, and a warning when the board declares one."""
    layers = sorted(board_masks(stackup))
    if not layers:
        return {"modelled": False, "reason": NOT_DECLARED}, []
    return ({"modelled": False, "declared_on": layers, "reason": CHIP_RIG_BARE},
            [(f"the solder mask declared on {' and '.join(layers)} is not in this solve: "
              f"{CHIP_RIG_BARE}")])


def summary_of(coat: RigMask | None, pcb_path: Path | str, layer: str) -> dict:
    """``solder_mask`` of a result: what was drawn over ``layer``, or why nothing was."""
    if coat:
        return coat.summary()
    masks = sorted(board_masks(list(safe_resolve_board_stackup(pcb_path).layers)))
    if not masks:
        return {"modelled": False, "reason": NOT_DECLARED}
    return {"modelled": False, "declared_on": masks,
            "reason": f"the mask declared on {' and '.join(masks)} does not lie over {layer}"}


def line_reference(coat: RigMask | None, width_mm: float, z0_ohm: float,
                   eps_eff: float) -> tuple[float, float, dict]:
    """The bare closed-form ``(z0, eps_eff)`` moved under the mask, and the keys that
    say so (none when no mask is declared)."""
    if coat is None:
        return z0_ohm, eps_eff, {}
    says = {**coat.says_basis(), "z0_bare_ohm": round(z0_ohm, 3),
            "eps_eff_bare": round(eps_eff, 4)}
    if "basis_reason" in says:
        return z0_ohm, eps_eff, says
    ratio = coat.line_ratio(width_mm)
    return z0_ohm * ratio, eps_eff / ratio ** 2, says

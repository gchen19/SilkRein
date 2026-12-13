"""SR-2555 — the cross-section a single-ended trace sees, for the width-from-stackup solve.

The models themselves live in :mod:`.line_models` (SR-3037), shared with every
reader (``analyze_impedance``, the coupons, the stackup order note):

* outer layers — Hammerstad-Jensen microstrip (MTT-S 1980) with its
  finite-thickness width correction;
* inner layers — a 2-D boundary-element solve of the trace between its two
  reference planes at its real offset, so the two dielectric heights and the
  two dielectric constants of a real cavity both count. It replaced Wheeler
  halves in parallel, which read +7..+15 % beyond a 2:1 cavity and so refused
  every catalog 4-layer inner layer.

``tests/test_impedance_models_3037.py`` and
``tests/test_impedance_width_solve_2555.py`` hold both to a 2-D
finite-difference solver.

Rectangular trace, quasi-static. Where the stackup declares a solder mask
over an outer layer (SR-3120) the width is solved for the MASKED impedance —
:meth:`LineGeometry.line_z0` — and the record says so; otherwise the figure
is bare copper, which reads 2-10 % above a masked line.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from . import line_models
from .line_models import (  # re-exported
    ACCURACY_PCT,
    LIMITS,
    MICROSTRIP_MODEL,
    NOT_MODELLED,
    STRIPLINE_MODEL,
    microstrip_z0_hj,
    solve_monotone,
)
from .tline import SolderMask, StackLayer, embedded_side

__all__ = [
    "ACCURACY_PCT", "LIMITS", "MICROSTRIP_MODEL", "NOT_MODELLED", "STRIPLINE_MODEL",
    "LineGeometry", "line_geometry", "microstrip_z0_hj", "model_ratios",
    "out_of_range", "solve_width",
]


@dataclass(frozen=True)
class LineGeometry:
    """The cross-section a trace on one copper layer sees. ``h2_mm`` /
    ``eps_r2`` are ``None`` on an outer layer."""
    kind: str                       # "microstrip" | "stripline"
    h1_mm: float
    eps_r1: float
    copper_mm: float
    reference_layers: tuple[str, ...]
    h2_mm: float | None = None
    eps_r2: float | None = None
    #: Inner layer: 0 when the trace is embedded in the ``h1`` dielectric
    #: (toward the top of the board), 1 when in ``h2`` (SR-3120).
    embedded_in: int = 0
    #: Outer layer: the solder mask the stackup declares, if it does (SR-3120).
    mask: SolderMask | None = None

    @property
    def model(self) -> str:
        return MICROSTRIP_MODEL if self.kind == "microstrip" else STRIPLINE_MODEL

    @property
    def masked(self) -> bool:
        """True when :meth:`line_z0` is a masked figure: a mask is declared
        and the mask model can read it."""
        return (self.mask is not None and not line_models.mask_out_of_range(
            self.copper_mm, self.mask.thickness_mm, self.mask.eps_r, self.mask.base_mm))

    def z0(self, width_mm: float) -> float:
        """Bare-copper Z0 (the embedded trace's own, on an inner layer)."""
        if self.kind == "microstrip":
            return microstrip_z0_hj(width_mm, self.h1_mm, self.copper_mm, self.eps_r1)
        if self.embedded_in and self.eps_r1 != self.eps_r2:
            # the model embeds the trace in its first side (equal dielectric
            # constants: nothing to choose, and the pre-SR-3120 order is kept)
            return line_models.offset_stripline(width_mm, self.h2_mm, self.h1_mm,
                                                self.copper_mm, self.eps_r2, self.eps_r1)[0]
        return line_models.offset_stripline(width_mm, self.h1_mm, self.h2_mm,
                                            self.copper_mm, self.eps_r1, self.eps_r2)[0]

    def line_z0(self, width_mm: float) -> float:
        """The LINE's impedance: under the declared mask on an outer layer,
        :meth:`z0` anywhere else."""
        z0 = self.z0(width_mm)
        if not self.masked:
            return z0
        return z0 * line_models.microstrip_mask_ratio(
            width_mm, self.h1_mm, self.copper_mm, self.eps_r1, self.mask.thickness_mm,
            self.mask.eps_r, self.mask.over_laminate_mm)

    def to_dict(self) -> dict:
        out = {"kind": self.kind, "copper_mm": self.copper_mm,
               "reference_layers": list(self.reference_layers)}
        if self.kind == "microstrip":
            out = {**out, "height_mm": self.h1_mm, "eps_r": self.eps_r1}
            return out if self.mask is None else {**out, "mask": self.mask.to_dict()}
        return {**out, "heights_mm": [self.h1_mm, self.h2_mm],
                "eps_r": [self.eps_r1, self.eps_r2],
                "embedded_in": self.reference_layers[self.embedded_in]}


def model_ratios(geo: LineGeometry, width_mm: float | None) -> dict[str, float]:
    """The :data:`LIMITS` ratios of ``geo`` (without the width's when ``None``)."""
    return line_models.model_ratios(geo.kind, width_mm, geo.h1_mm, geo.copper_mm,
                                    geo.eps_r1, geo.h2_mm, geo.eps_r2)


def out_of_range(geo: LineGeometry, width_mm: float | None) -> list[str]:
    """What puts ``geo`` (at ``width_mm``) outside its model, in words; ``[]`` = inside."""
    return line_models.out_of_range(geo.kind, width_mm, geo.h1_mm, geo.copper_mm,
                                    geo.eps_r1, geo.h2_mm, geo.eps_r2)


def _between(stack: Sequence[StackLayer], a: int, b: int) -> tuple[float, float] | None:
    """``(total height, eps_r)`` of the dielectric between two copper indices;
    plies in series. ``None`` when a ply has no height or no dielectric constant."""
    lo, hi = min(a, b), max(a, b)
    plies = [(p.thickness_mm, p.eps_r) for p in stack[lo + 1:hi] if p.kind == "dielectric"]
    if not plies or any(not h or h <= 0 or not e for h, e in plies):
        return None
    total = sum(h for h, _ in plies)
    return total, total / sum(h / e for h, e in plies)


def line_geometry(stack: Sequence[StackLayer], layer: str) -> LineGeometry | None:
    """The cross-section on ``layer``, referenced to the adjacent copper layers
    (as :func:`.impedance.layer_geometry` does); ``None`` when ``layer`` is not a
    copper layer of ``stack`` or a dielectric beside it is not fully declared."""
    copper = [i for i, p in enumerate(stack) if p.kind == "copper"]
    idx = next((i for i in copper if stack[i].name == layer), None)
    if idx is None or len(copper) < 2:
        return None
    pos = copper.index(idx)
    t = stack[idx].thickness_mm or 0.035
    refs = [copper[p] for p in (pos - 1, pos + 1) if 0 <= p < len(copper)]
    sides = [_between(stack, idx, r) for r in refs]
    if any(s is None for s in sides):
        return None
    names = tuple(stack[r].name for r in refs)
    (h1, e1), *rest = sides
    if not rest:
        return LineGeometry("microstrip", h1, e1, t, names, mask=stack[idx].mask)
    h2, e2 = rest[0]
    return LineGeometry("stripline", h1, e1, t, names, h2, e2, embedded_in=embedded_side(
        stack[idx - 1].dielectric_type, stack[idx + 1].dielectric_type))


#: The width bracket (mm) the solve searches; far wider than any etchable trace.
_W_LO, _W_HI = 0.005, 50.0


def solve_width(geo: LineGeometry, z0_ohm: float) -> float | None:
    """The width (mm) at which the LINE's impedance (:meth:`LineGeometry.line_z0`:
    masked where a mask is declared) is ``z0_ohm``; ``None`` when no width in
    the bracket gives it. Z0 falls with width."""
    if not geo.line_z0(_W_HI) <= z0_ohm <= geo.line_z0(_W_LO):
        return None
    return solve_monotone(geo.line_z0, z0_ohm, _W_LO, _W_HI)

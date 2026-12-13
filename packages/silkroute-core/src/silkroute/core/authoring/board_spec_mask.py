"""SR-3120 — the solder mask a board DECLARES, and the analysis stack that carries it.

Every impedance figure used to be for bare copper. A solder mask lowers an
outer-layer line 2-10 %, so the figure a fab's impedance calculator gives is
the masked one. The mask has two sources, in this order:

* the spec — ``board.mask_epsilon_r`` (with ``mask_thickness_mm`` over the
  copper and, optionally, ``mask_over_laminate_mm``);
* the fab catalog — when the board's stackup starts from a catalog entry whose
  fab PUBLISHES a mask thickness and dielectric constant
  (``analysis/data/fab_stackups.json``, ``fabs.<fab>.solder_mask``). A
  ``mask_thickness_mm`` the spec sets away from its 0.01 mm default replaces
  the published thickness and keeps the published dielectric constant.

Neither: the mask is undeclared. The mask layers are written with a thickness
and no ``epsilon_r``, exactly as before SR-3120, and every reader and solver
treats the outer layers as bare copper and says so.

A declared mask is written into the board's ``(stackup)`` mask layers
(``thickness`` + ``epsilon_r``; the over-laminate thickness rides in
``material``, see :func:`..analysis.tline.mask_material`), so a reader of the
board file computes the figure the solve targeted.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..analysis.tline import SolderMask, StackLayer, declared_mask, stack_layers

if TYPE_CHECKING:
    from collections.abc import Sequence

    from .board_spec_model import BoardSpec, StackupLayer

#: ``BoardSpec.mask_thickness_mm``'s default: the thickness a board that says
#: nothing about its mask is written with.
_DEFAULT_THICKNESS_MM = 0.01


def _catalog_entry(board: BoardSpec):
    """The catalog entry the board's stackup starts from, else ``None``."""
    if board.stackup:
        return None
    from .board_spec_fabs import get_fab_profile
    from .board_spec_rules import _selected_entry_name
    from .fab_stackup_catalog import get_stackup
    name = (board.fab_stackup or _selected_entry_name(board)
            or get_fab_profile(board.fab_profile).default_stackup_names.get(board.layers))
    return get_stackup(name) if name else None


def mask_declaration(board: BoardSpec) -> dict | None:
    """The declared mask and where it comes from, else ``None``:
    ``{"thickness_mm", "eps_r"[, "over_laminate_mm"], "source": "spec" |
    "fab_catalog"[, "entry", "source_url", "retrieved", "published_as"]}``."""
    if board.mask_epsilon_r is not None:
        mask = declared_mask(board.mask_thickness_mm, board.mask_epsilon_r,
                             over_laminate_mm=board.mask_over_laminate_mm)
        return None if mask is None else {**mask.to_dict(), "source": "spec"}
    entry = _catalog_entry(board)
    published = entry.mask() if entry is not None else None
    if published is None:
        return None
    if abs(board.mask_thickness_mm - _DEFAULT_THICKNESS_MM) > 1e-9:
        published = SolderMask(board.mask_thickness_mm, published.eps_r,
                               board.mask_over_laminate_mm)
    record = entry.solder_mask
    return {**published.to_dict(), "source": "fab_catalog", "entry": entry.name,
            "source_url": record["source_url"], "retrieved": record["retrieved"],
            "published_as": record["published_as"]}


def resolve_mask(board: BoardSpec) -> SolderMask | None:
    """The solder mask ``board`` declares, else ``None`` (bare copper)."""
    found = mask_declaration(board)
    if found is None:
        return None
    return SolderMask(found["thickness_mm"], found["eps_r"], found.get("over_laminate_mm"))


def analysis_stack(board: BoardSpec,
                   layers: Sequence[StackupLayer] | None = None) -> list[StackLayer]:
    """``layers`` (default: the stackup the emitter writes for ``board``) as
    the analysis' stack, with the board's declared mask on its outer layers —
    what every impedance solve and read on a spec runs on."""
    if layers is None:
        from .board_spec_impedance import resolve_stackup
        layers = resolve_stackup(board)
    return stack_layers(layers, resolve_mask(board))

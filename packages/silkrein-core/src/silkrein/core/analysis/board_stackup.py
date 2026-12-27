"""One board-stackup accessor for every analysis tool (SR-2554).

The analysis tools used to disagree about the substrate of the same board. A
board built without a ``board`` block carries ``(general (thickness 1.6))`` and
no ``(stackup)``, and each consumer filled the gap with its own number: openEMS
a 0.2 mm / εr 4.4 dielectric, the AC PDN loop model a 0.2 mm loop height,
``analyze_impedance`` nothing at all (it needed the caller to pass a height),
and the DC PDN / ampacity / thermal tools a hard-coded copper weight that
ignored a declared stackup even when there was one.

:func:`resolve_board_stackup` is the one place that answers "what is this
board's stackup":

* the board declares a ``(stackup)`` with dielectrics → those layers,
  ``source == "board"``;
* it does not → the stackup the emitter writes for a ``board`` block with the
  same copper count (:func:`assumed_default_stackup` — for 2 layers the
  F.Cu / 1.53 mm FR4 εr 4.5 tanδ 0.02 / B.Cu stack, the core sized to the
  board's ``(general (thickness))``), ``source == "assumed_default"``, with a
  ``note`` saying so. Every consumer reports the source, so a number computed
  from the assumption never reads as a measurement.

Explicit caller arguments still override; :func:`copper_thickness_map_m` and
the :func:`reads_board_copper` decorator say which value came from where.

Only stdlib + :mod:`sexpr` are imported at module level: the ``pdn_*`` modules
import this file, and :mod:`.impedance` imports ``pdn`` — the impedance parser
is imported lazily to keep that cycle open.
"""
from __future__ import annotations

import functools
import inspect
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import sexpr
from ..inputs import copper_thickness_m

STACKUP_SOURCE_BOARD = "board"
STACKUP_SOURCE_ASSUMED = "assumed_default"
#: Nothing declared and nothing substituted (``resolve_board_stackup(…,
#: allow_assumed=False)``) — a reader that skips or refuses reports this.
STACKUP_SOURCE_NONE = "none"

#: 1 oz copper (m) — the emitter's default copper weight on every layer.
DEFAULT_COPPER_M = 35e-6

_OUTER_COPPER = ("F.Cu", "B.Cu")


@dataclass(frozen=True)
class BoardStackup:
    """A board's resolved stackup, top to bottom, and where it came from.

    ``layers`` holds :class:`~kicad_mcp.analysis.impedance.StackLayer` entries
    (copper + dielectric only), so every existing consumer of
    :func:`~kicad_mcp.analysis.impedance.parse_stackup` can take it unchanged.
    """

    layers: tuple = ()
    source: str = STACKUP_SOURCE_ASSUMED
    copper_layers: tuple[str, ...] = ()
    board_thickness_mm: float | None = None
    note: str = ""
    warnings: tuple[str, ...] = field(default=())

    @property
    def assumed(self) -> bool:
        return self.source == STACKUP_SOURCE_ASSUMED

    def copper_thickness_m_by_layer(self) -> dict[str, float]:
        """Copper thickness (m) per board copper layer, from the stackup; a
        layer the stackup does not size (or a 0 thickness) reads 1 oz."""
        # Rounded to the pm so 0.035 mm is exactly 35e-6 m — the constant the
        # tools used before, so an unchanged board solves byte-identically.
        sized = {ly.name: round(ly.thickness_mm * 1e-3, 12) for ly in self.layers
                 if ly.kind == "copper" and ly.thickness_mm > 0}
        names = self.copper_layers or tuple(
            ly.name for ly in self.layers if ly.kind == "copper")
        return {name: sized.get(name, DEFAULT_COPPER_M) for name in names}

    def provenance(self) -> dict:
        """``{"stackup_source"[, "stackup_note"]}`` — merged into a tool result."""
        out: dict[str, Any] = {"stackup_source": self.source}
        if self.note:
            out["stackup_note"] = self.note
        return out


def _copper_layer_names(doc: list) -> list[str]:
    """Copper layer names off the board's ``(layers …)`` table, in order."""
    return [str(layer[1]) for layer in (sexpr.first(doc, "layers") or [])[1:]
            if isinstance(layer, list) and len(layer) >= 3
            and str(layer[1]).endswith(".Cu")]


def _general_thickness_mm(doc: list) -> float | None:
    general = sexpr.first(doc, "general")
    value = sexpr.value_of(general, "thickness") if general else None
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def assumed_default_stackup(n_copper: int,
                            board_thickness_mm: float | None = None) -> list:
    """The stackup the emitter writes for ``{"board": {"layers": n_copper}}``.

    That is :func:`~kicad_mcp.authoring.board_spec_impedance.resolve_stackup`
    on a default :class:`~kicad_mcp.authoring.board_spec_model.BoardSpec`, so
    this cannot drift from what a spec build would declare. For a 2-layer
    board whose ``(general (thickness))`` differs from the default 1.6 mm, the
    core is resized to that thickness (a 0.8 mm board is not a 1.6 mm one).
    Returned as ``StackLayer`` entries; odd / < 2 counts resolve as 2 layers.
    """
    from ..authoring.board_spec_impedance import resolve_stackup
    from ..authoring.board_spec_model import BoardSpec
    from ..authoring.board_spec_stackup import _stackup_nlayer
    from .tline import stack_layers

    n = n_copper if n_copper >= 2 and n_copper % 2 == 0 else 2
    spec_layers = resolve_stackup(BoardSpec(layers=n))
    total = sum(ly.thickness_mm for ly in spec_layers)
    if (n == 2 and board_thickness_mm is not None
            and abs(board_thickness_mm - total) > 1e-6):
        spec_layers = _stackup_nlayer(2, board_thickness_mm)
    return stack_layers(spec_layers)


def _assumed_note(n_board: int, layers: list, thickness: float | None) -> str:
    diel = [ly for ly in layers if ly.kind == "dielectric"]
    heights = "/".join(f"{ly.thickness_mm:g}" for ly in diel)
    eps = sorted({ly.eps_r for ly in diel if ly.eps_r})
    cu = sorted({round(ly.thickness_mm * 1e3, 1) for ly in layers
                 if ly.kind == "copper"})
    th = f"{thickness:g} mm" if thickness is not None else "unstated thickness"
    return (f"board declares no (stackup) ({n_board} copper layers, {th}) — "
            f"assumed the emitter's default stack: dielectric {heights} mm, "
            f"εr {'/'.join(f'{e:g}' for e in eps)}, copper "
            f"{'/'.join(f'{c:g}' for c in cu)} µm; declare a stackup "
            f"(spec 'board' block) for real numbers")


def resolve_board_stackup(pcb_path: Path | str, *,
                          allow_assumed: bool = True) -> BoardStackup:
    """The board's stackup, or the documented default marked as assumed.

    A ``(stackup)`` that declares at least one dielectric with an εr is the
    board's own (``source == "board"``). Anything less — no block, or a block
    with no usable dielectric — resolves to :func:`assumed_default_stackup` for the board's
    copper count, ``source == "assumed_default"`` with a ``note``. Raises the
    loader's error when the file cannot be read.

    ``allow_assumed=False`` (SR-2886) is for readers that skip or refuse rather
    than grade an assumption: ``layers`` is exactly what the file declares —
    empty, or a block too incomplete to use — and the source of such a board
    is ``"none"``, never ``"assumed_default"``.
    """
    from .tline import stackup_from_doc

    doc = sexpr.load(pcb_path)
    copper = _copper_layer_names(doc)
    thickness = _general_thickness_mm(doc)
    layers = stackup_from_doc(doc)
    if any(ly.kind == "dielectric" and ly.eps_r for ly in layers):
        return BoardStackup(
            layers=tuple(layers), source=STACKUP_SOURCE_BOARD,
            copper_layers=tuple(copper) or tuple(
                ly.name for ly in layers if ly.kind == "copper"),
            board_thickness_mm=thickness)
    if not allow_assumed:
        return BoardStackup(
            layers=tuple(layers), source=STACKUP_SOURCE_NONE,
            copper_layers=tuple(copper) or tuple(
                ly.name for ly in layers if ly.kind == "copper"),
            board_thickness_mm=thickness,
            note="board declares no (stackup) dielectric with an epsilon_r — "
                 "no default was substituted")
    assumed = assumed_default_stackup(len(copper), thickness)
    note = _assumed_note(len(copper), assumed, thickness)
    return BoardStackup(
        layers=tuple(assumed), source=STACKUP_SOURCE_ASSUMED,
        copper_layers=tuple(copper) or tuple(
            ly.name for ly in assumed if ly.kind == "copper"),
        board_thickness_mm=thickness, note=note, warnings=(note,))


def _unreadable_stackup(pcb_path: Path | str, exc: Exception) -> BoardStackup:
    """Stand-in when the board cannot be read: the caller's own loader will
    report the real error; this only keeps the copper map well-defined."""
    note = (f"could not read a stackup from {pcb_path} ({exc.__class__.__name__}) "
            f"— assumed 1 oz copper")
    return BoardStackup(copper_layers=_OUTER_COPPER, note=note, warnings=(note,))


def safe_resolve_board_stackup(pcb_path: Path | str) -> BoardStackup:
    """:func:`resolve_board_stackup`, never raising on an unreadable file."""
    try:
        return resolve_board_stackup(pcb_path)
    except (OSError, ValueError, IndexError, TypeError) as exc:
        return _unreadable_stackup(pcb_path, exc)


def copper_thickness_map_m(
    pcb_path: Path | str,
    *,
    outer_m: float | None = None,
    inner_m: float | None = None,
    inner_follows_outer: bool = False,
) -> tuple[dict[str, float], dict]:
    """Copper thickness (m) per copper layer: the board's stackup, with
    explicit arguments overriding it.

    ``outer_m`` sets F.Cu / B.Cu, ``inner_m`` the inner layers. With
    ``inner_follows_outer`` an ``outer_m`` given without ``inner_m`` applies to
    the inner layers too (``check_ampacity``'s historical rule). Returns
    ``(by_layer, provenance)``; provenance carries ``stackup_source``,
    ``copper_source`` (``"stackup"`` | ``"argument"`` | ``"mixed"``) and the
    per-layer ``copper_thickness_um`` actually used. A thickness no board has
    (0.035, meant in mm) is refused here, for every caller (#845).
    """
    outer_m = None if outer_m is None else copper_thickness_m(outer_m)
    inner_m = (None if inner_m is None
               else copper_thickness_m(inner_m, "inner_copper_thickness_m"))
    stack = safe_resolve_board_stackup(pcb_path)
    by_layer = stack.copper_thickness_m_by_layer()
    overridden = 0
    for name in by_layer:
        value = outer_m if name in _OUTER_COPPER else inner_m
        if value is None and inner_follows_outer and name not in _OUTER_COPPER:
            value = outer_m
        if value is not None:
            by_layer[name] = value
            overridden += 1
    if overridden == 0:
        copper_source = "stackup"
    elif overridden == len(by_layer):
        copper_source = "argument"
    else:
        copper_source = "mixed"
    prov = stack.provenance()
    prov["copper_source"] = copper_source
    prov["copper_thickness_um"] = {k: round(v * 1e6, 3) for k, v in by_layer.items()}
    return by_layer, prov


def outer_value_m(by_layer: Mapping[str, float]) -> float:
    """The F.Cu thickness of a per-layer map (the scalar a report shows)."""
    for name in _OUTER_COPPER:
        if name in by_layer:
            return by_layer[name]
    return next(iter(by_layer.values()), DEFAULT_COPPER_M)


def _warn_assumed(result: dict, prov: Mapping) -> None:
    """Append the assumed-stackup note to ``result["warnings"]`` once."""
    note = prov.get("stackup_note")
    warnings = result.get("warnings")
    if note and isinstance(warnings, list) and note not in warnings:
        warnings.append(note)


def reads_board_copper(fn):
    """Resolve a ``copper_thickness_m=None`` argument from the board stackup.

    For the DC PDN family (``analyze_pdn``, ``segment_currents``,
    ``check_via_ampacity`` …): ``None`` becomes the per-layer map from
    :func:`copper_thickness_map_m`; an explicit number (or an already-resolved
    map) passes through unchanged, so an explicit call is byte-identical to
    before. A dict result gains the provenance keys, and a ``copper_thickness_m``
    entry that would be the map is reported as the F.Cu value instead.
    """
    sig = inspect.signature(fn)

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        bound = sig.bind(*args, **kwargs)
        bound.apply_defaults()
        given = bound.arguments.get("copper_thickness_m")
        prov: dict = {}
        if given is None:
            by_layer, prov = copper_thickness_map_m(bound.arguments["pcb_path"])
            bound.arguments["copper_thickness_m"] = by_layer
        elif not isinstance(given, Mapping):
            bound.arguments["copper_thickness_m"] = copper_thickness_m(given)
            prov = {"copper_source": "argument"}
        result = fn(*bound.args, **bound.kwargs)
        if isinstance(result, dict):
            if isinstance(result.get("copper_thickness_m"), Mapping):
                result["copper_thickness_m"] = outer_value_m(
                    result["copper_thickness_m"])
            result.update(prov)
            _warn_assumed(result, prov)
        return result

    return wrapper

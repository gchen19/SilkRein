"""Toy-fixture helpers for ``test_cluster_optimizer.py``.

The within-cluster placement optimizer is a pure function (see
``kicad_mcp.authoring.trace_solver.cluster_optimizer.optimize_cluster_placements``)
but invoking it requires four prepared inputs: body bboxes, a pin-anchor
closure, pin-text bboxes, and predicted-label emitters. Building those
inputs is the harness's job — see
:mod:`kicad_mcp.authoring.trace_solver.optimizer_harness`. This module
wraps the harness for the test-side use case: pass a small spec, get
back a ``(placed, nets, catalog)`` triple plus assertion helpers.

The whole point of these helpers is to keep an optimizer unit test
under 20 lines — no ``build_project``, no ERC, no rendering, no
``.kicad_sch`` on disk.
"""
from __future__ import annotations

from typing import Optional

from kicad_mcp.authoring.pcb_writer import NetSpec, PartSpec
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog


# Stock-library default-symbol map for our toy footprints. The
# ``default_symbol_for`` in pcb_writer is keyed on ref-prefix + footprint
# and pulls from a larger table; keep this surface explicit for tests
# so a future change to the prod default-map can't silently shift
# fixture geometry.
TOY_SYMBOLS: dict[str, str] = {
    "0402": "Device:R",
    "0603": "Device:R",
    "0805": "Device:R",
    "1206": "Device:R",
    "SOIC-8": "Connector_Generic:Conn_01x08",
    "SOIC-14": "Connector_Generic:Conn_01x14",
}


def make_placed(
    parts: list[tuple],
    *,
    default_subsystem: str = "default",
) -> dict[str, PartSpec]:
    """Build a ``{ref: PartSpec}`` dict from compact tuples.

    Each tuple is ``(ref, footprint, (x_mm, y_mm))`` or
    ``(ref, footprint, (x, y), subsystem)`` for explicit cluster
    assignment. The symbol is inferred from
    :data:`TOY_SYMBOLS`; resistors default to ``Device:R`` (2 pads),
    SOIC-8 to ``Connector_Generic:Conn_01x08`` (8 pads).

    ``value`` is set to a stable placeholder so the PartSpec is
    well-formed; the optimizer never reads it. ``rotation_deg`` is
    always ``0.0`` — fixtures wanting rotated parts should pass full
    ``PartSpec`` instances directly to :func:`optimize_cluster_placements`.
    """
    out: dict[str, PartSpec] = {}
    for entry in parts:
        if len(entry) == 3:
            ref, footprint, xy = entry
            subsystem = default_subsystem
        elif len(entry) == 4:
            ref, footprint, xy, subsystem = entry
        else:
            raise ValueError(
                f"toy part tuple must be (ref, footprint, xy) or "
                f"(ref, footprint, xy, subsystem); got {entry!r}"
            )
        symbol = TOY_SYMBOLS.get(footprint)
        if symbol is None:
            raise ValueError(
                f"toy fixture footprint {footprint!r} not in TOY_SYMBOLS "
                f"(known: {sorted(TOY_SYMBOLS)})"
            )
        out[ref] = PartSpec(
            ref=ref,
            value=f"toy_{ref}",
            footprint=footprint,
            at_mm=(float(xy[0]), float(xy[1])),
            rotation_deg=0.0,
            symbol=symbol,
            subsystem=subsystem,
        )
    return out


def make_nets(net_defs: list[tuple[str, list[tuple[str, str]]]]) -> list[NetSpec]:
    """Build a NetSpec list from ``[(name, [(ref, pad), ...]), ...]``."""
    return [NetSpec(name=name, nodes=list(nodes)) for name, nodes in net_defs]


def default_net_strategy(
    nets: list[NetSpec],
    *,
    strategy: str = "drawn",
) -> dict[str, str]:
    """``{net.name: strategy}`` for every net.

    Default ``"drawn"`` matches the path the optimizer is most likely
    to be invoked on — wires drawn between pins, label fallback only
    if the wire would cross a body. Override per-net if a fixture
    needs to test label-vs-drawn behavior.
    """
    return {n.name: strategy for n in nets}


def toy_catalog() -> SymbolCatalog:
    """Fresh :class:`SymbolCatalog` for toy tests.

    Resolves stock symbols through KiCad's installed library tree
    (``/usr/share/kicad/symbols`` on Linux). The :data:`TOY_SYMBOLS`
    table only references Device:R and Connector_Generic:Conn_01x*
    — baseline primitives that always resolve.
    """
    return SymbolCatalog()


def assert_moved_to(
    moves: dict[str, tuple[float, float]],
    ref: str,
    expected: tuple[float, float],
    *,
    tolerance_mm: float = 2.54,
) -> None:
    """Assert that ``ref`` ended up within ``tolerance_mm`` of ``expected``.

    Default tolerance is one ``PLACEMENT_GRID`` (2.54 mm) — the
    optimizer can land one grid cell off and still count as "moved
    to the expected slot". Tighten in fixtures where the expected
    landing slot is exact.
    """
    if ref not in moves:
        raise AssertionError(
            f"{ref!r} did not move (no entry in OptimizerResult.moves); "
            f"expected near {expected}"
        )
    got = moves[ref]
    dx = abs(got[0] - expected[0])
    dy = abs(got[1] - expected[1])
    if dx > tolerance_mm or dy > tolerance_mm:
        raise AssertionError(
            f"{ref!r} moved to {got}, expected within ±{tolerance_mm} mm "
            f"of {expected}; deltas dx={dx:.2f}, dy={dy:.2f}"
        )


def assert_moved_closer(
    moves: dict[str, tuple[float, float]],
    ref: str,
    target_xy: tuple[float, float],
    orig_xy: tuple[float, float],
    *,
    min_delta_mm: float = 5.0,
) -> None:
    """Assert that ``ref`` ended up at least ``min_delta_mm`` closer to
    ``target_xy`` than it started at ``orig_xy``.

    Pure-direction assertion — doesn't pin a specific landing slot, so
    survives small changes to the score function. Use this for "the
    decoupler should slide *toward* the chip" rather than "the
    decoupler should land at pin (50, 0)".
    """
    if ref not in moves:
        raise AssertionError(
            f"{ref!r} did not move (no entry in OptimizerResult.moves); "
            f"started at {orig_xy}, target {target_xy}"
        )
    got = moves[ref]
    orig_dist = ((orig_xy[0] - target_xy[0]) ** 2 +
                 (orig_xy[1] - target_xy[1]) ** 2) ** 0.5
    new_dist = ((got[0] - target_xy[0]) ** 2 +
                (got[1] - target_xy[1]) ** 2) ** 0.5
    delta = orig_dist - new_dist
    if delta < min_delta_mm:
        # Message built first: the lint ratchet forbids ADDING a TRY003
        # (long message at the raise site), and this repo is at its baseline.
        msg = (f"{ref!r} should have moved at least {min_delta_mm} mm "
               f"closer to {target_xy}: started {orig_dist:.2f} mm away "
               f"at {orig_xy}, ended {new_dist:.2f} mm away at {got} "
               f"(closer by only {delta:.2f} mm)")
        raise AssertionError(msg)

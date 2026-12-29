#!/usr/bin/env python3
"""The one file through which SilkRein's KRT tools use KiCadRoutingTools (#908).

:data:`NEEDS` lists every KRT name the tools use and how they call it. A name is
loaded on first use, as an attribute of this module (``krt.parse_kicad_pcb``), and
checked against that list. When KRT has moved, renamed or changed one of them, the
tool stops with a sentence that names it, before it writes a board.

Run as a script it checks the whole list, which is the first thing to do after an
update of KRT::

    KICAD_ROUTING_TOOLS_DIR=<tree> <tree>/.venv/bin/python krt_adapter.py

The tools also read plain fields of the board KRT parses (``nets``, ``segments``,
``vias``, ``zones``, ``footprints``, ``board_info`` and their coordinates); those
are not in the list.
"""
from __future__ import annotations

import importlib
import inspect
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

TREE_ENV = "KICAD_ROUTING_TOOLS_DIR"

#: The exit status of a tool that cannot work with this KRT tree.
EXIT_NO_KRT = 3


#: The exit status of a tool that was asked for something it cannot do well.
EXIT_REFUSED = 4


class KrtTreeError(RuntimeError):
    """The KRT tree is missing, or lacks something the tools need."""


class RefusedError(RuntimeError):
    """The request cannot be met on this board; the message says what to ask instead."""


class Need(NamedTuple):
    """One KRT name: the module it is in and the arguments the tools give it."""
    module: str
    positional: int = 0
    keywords: tuple[str, ...] = ()


_MARGIN = ("clearance_margin",)

NEEDS: dict[str, Need] = {
    # reading and writing a board
    "parse_kicad_pcb": Need("kicad_parser", 1),
    "Via": Need("kicad_parser", 0, ("x", "y", "size", "drill", "layers", "net_id")),
    "Segment": Need("kicad_parser", 0, ("start_x", "start_y", "end_x", "end_y",
                                        "width", "layer", "net_id")),
    "add_tracks_and_vias_to_pcb": Need("kicad_writer", 4),
    # what is connected to what
    "check_net_connectivity": Need("check_connected", 6, ("return_graph", "pcb_data")),
    "get_zone_model": Need("plane_fill_model", 2),
    # clearances
    "board_edge_geometry": Need("check_drc", 1, ("rect_ring",)),
    "check_pad_via_overlap": Need("check_drc", 4, _MARGIN),
    "check_pad_drill_via_overlap": Need("check_drc", 3, _MARGIN),
    "check_via_via_overlap": Need("check_drc", 3, _MARGIN),
    "check_via_drill_overlap": Need("check_drc", 3, _MARGIN),
    "check_via_segment_overlap": Need("check_drc", 3, _MARGIN),
    "check_pad_segment_overlap": Need("check_drc", 4, _MARGIN),
    "check_segment_overlap": Need("check_drc", 3, _MARGIN),
    "segments_cross": Need("check_drc", 2),
    # the smallest via a board house makes
    "fab_floor_min": Need("fab_tiers", 1),
    # laying copper
    "GridRouteConfig": Need("routing_config", 0, (
        "track_width", "clearance", "via_size", "via_drill", "grid_step",
        "hole_to_hole_clearance", "board_edge_clearance", "layers")),
    "build_routing_obstacle_map": Need("plane_obstacle_builder", 4),
    "route_via_to_pad": Need("route_planes", 6),
    "create_plane": Need("route_planes", 4, (
        "via_size", "via_drill", "track_width", "clearance",
        "hole_to_hole_clearance", "grid_step", "all_layers",
        "skip_existing_zones", "verbose")),
}


def krt_tree() -> Path:
    """The KRT tree named by ``$KICAD_ROUTING_TOOLS_DIR``."""
    named = os.environ.get(TREE_ENV)
    if not named:
        msg = f"set {TREE_ENV} to a KiCadRoutingTools checkout"
        raise KrtTreeError(msg)
    return Path(named).resolve()


def _engine_dir(tree: Path) -> Path:
    """Where the tree keeps its modules: ``py_router``, or the top of an old tree."""
    for engine in (tree / "py_router", tree):
        if (engine / "kicad_parser.py").is_file():
            return engine
    msg = f"no kicad_parser.py in {tree}: not a KiCadRoutingTools checkout"
    raise KrtTreeError(msg)


def _put_engine_on_path() -> None:
    """Add the engine right after this folder on the import path. After, so that a
    tree that still has its own ``plane_escape.py`` never replaces ours; before
    the rest, as when KRT runs its own scripts."""
    here, engine = str(Path(__file__).resolve().parent), str(_engine_dir(krt_tree()))
    if engine not in sys.path:
        sys.path[:] = [here, engine, *(p for p in sys.path if p != here)]


def _load(name: str) -> Any:
    need = NEEDS[name]
    _put_engine_on_path()
    where = f"{need.module}.{name}"
    try:
        found = getattr(importlib.import_module(need.module), name)
    except ImportError as exc:
        msg = f"{where} cannot be imported ({exc})"
        raise KrtTreeError(msg) from exc
    except AttributeError as exc:
        msg = f"{where} is missing"
        raise KrtTreeError(msg) from exc
    try:
        inspect.signature(found).bind(*(None,) * need.positional,
                                      **dict.fromkeys(need.keywords))
    except TypeError as exc:
        msg = f"{where} takes other arguments now ({exc})"
        raise KrtTreeError(msg) from exc
    return found


def __getattr__(name: str) -> Any:
    if name not in NEEDS:
        raise AttributeError(name)
    found = globals()[name] = _load(name)
    return found


def _version(tree: Path) -> str:
    try:
        return (tree / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "of unknown version"


def _problem(name: str) -> str | None:
    try:
        __getattr__(name)
    except KrtTreeError as exc:
        return str(exc)
    return None


def problems(*names: str) -> list[str]:
    """What this KRT tree lacks of ``names`` (of everything, when none is given)."""
    _put_engine_on_path()
    return [why for name in names or tuple(NEEDS) if (why := _problem(name))]


def need(*names: str) -> None:
    """Stop here unless KRT has all of ``names``. A tool calls it before it writes."""
    if bad := problems(*names):
        tree = krt_tree()
        more = f" (and {len(bad) - 1} more)" if len(bad) > 1 else ""
        msg = f"KiCadRoutingTools {_version(tree)} does not fit this tool: {bad[0]}{more}"
        raise KrtTreeError(msg)


def run(main: Callable[[], int | None]) -> int:
    """Run a tool's ``main``. A KRT tree it cannot use, or a request it refuses, ends
    in one line on stderr instead of a traceback, since that line is what SilkRein
    reports."""
    try:
        return main() or 0
    except (KrtTreeError, RefusedError) as exc:
        print(f"{Path(sys.argv[0]).name}: {exc}", file=sys.stderr)
        return EXIT_REFUSED if isinstance(exc, RefusedError) else EXIT_NO_KRT


def _check_all() -> int:
    bad, tree = problems(), krt_tree()
    print(f"KiCadRoutingTools {_version(tree)}: "
          f"{len(NEEDS) - len(bad)} of {len(NEEDS)} names fit")
    for line in bad:
        print(f"  {line}")
    return EXIT_NO_KRT if bad else 0


if __name__ == "__main__":
    sys.exit(run(_check_all))

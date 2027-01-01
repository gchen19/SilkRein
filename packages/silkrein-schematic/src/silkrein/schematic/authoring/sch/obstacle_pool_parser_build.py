"""``build_pool_from_sch``: parse an emitted ``.kicad_sch`` and register every node, then reconcile
subsystem-frame titles.

Split out of :mod:`obstacle_pool_parser` (SR-1945); re-exported there.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from silkrein.core import sexpr
from silkrein.core.sexpr import tag_of

from . import sheet_head
from .bus_ink import register_buses_from_tree
from .obstacle_pool import Kind, ObstaclePool
from .obstacle_pool_parser_register import (
    _register_free_text,
    _register_label,
    _register_no_connect,
    _register_sheet_rectangle,
    _register_symbol,
    _register_textbox,
    _register_wire,
)
from .obstacle_pool_parser_sexpr import (
    _find_atom,
    _xy,
)


def _record_sheet_box(node: list, pool: ObstaclePool) -> None:
    """The box of a sub-sheet and its pins, as facts. The box is no obstacle here (#1164); a wire
    may end on a pin, and a crossing at the box is not a plain one (#1220)."""
    at, size = _find_atom(node, "at"), _find_atom(node, "size")
    if at is not None and size is not None:
        (x, y), (w, h) = _xy(at), _xy(size)
        pool.sheet_boxes.append((x, y, x + w, y + h))
    pool.sheet_pins.extend(
        _xy(pin_at) for pin in node[1:] if isinstance(pin, list) and tag_of(pin) == "pin"
        and (pin_at := _find_atom(pin, "at")) is not None)


def build_pool_from_sch(
    sch_path: Path | str | None = None,
    *,
    drop_hidden_pin_names: bool = False,
    model_pin_numbers: bool = False,
    tree: list | None = None,
) -> ObstaclePool:
    """Read a ``.kicad_sch`` and register every obstacle class.

    ``tree`` (PERF, optional): a pre-parsed S-expr tree (``sexpr.load``/``sexpr.loads``
    output). When given, the file read + parse is skipped — a caller that already holds
    the tree (e.g. the legibility-refine score loop, which parses one serialized string
    for pool + wire-segments + hygiene) reuses it instead of re-parsing. Result is
    identical to ``build_pool_from_sch(path)`` where ``path`` holds that same text.

    ``drop_hidden_pin_names`` (MEASUREMENT-ONLY, default OFF): skip PIN_TEXT obstacles for
    symbols that hide their pin names (``(pin_names (hide yes))``) — KiCad renders no name
    text for them, so counting them phantom-flags ``label_over_pin_text`` /
    ``pin_text_over_pin_text``. Default OFF so the placer/selector pool (which drives emission)
    is byte-identical; faithful scoring (``score_schematic(faithful_pin_text=True)``) sets it.

    ``model_pin_numbers`` (MEASUREMENT-ONLY, default OFF): register a PIN_TEXT obstacle for each
    visible pin NUMBER (KiCad draws numbers even when names are hidden — the connector-as-IC
    placeholder case) so a net label over a pin number flags ``label_over_pin_text`` (SR-181).
    Same byte-safety contract as ``drop_hidden_pin_names``: OFF for the emission pool, ON for the
    faithful score.

    Registered:
      - body (one per placed part-symbol that isn't a ``power:`` instance)
      - power_symbol (each ``(symbol (lib_id "power:..."))``)
      - pin_text (one per pin on each placed part-symbol)
      - label / global_label / hier_label
      - wire_segment (each ``(wire (pts …))`` segment)
      - free_text / dnp_callout / text_box

    Returns an :class:`ObstaclePool` whose contents reflect *exactly*
    what's on disk, so it can be re-rendered with
    :func:`obstacle_pool_debug.draw_overlay` as a visual audit.
    """
    if tree is None:
        tree, lib = sheet_head.read(sch_path)      # #910: the symbols are parsed once
    else:
        lib = sheet_head.lib_tables(sexpr.first(tree, "lib_symbols"))
    pool = ObstaclePool()

    # Iterate top-level (symbol …) forms — these are placed part
    # instances. Skip the ``(lib_symbols (symbol …))`` nested forms
    # by only walking direct children of the root.
    if not isinstance(tree, list) or not tree:
        return pool
    root = tree
    sym_idx = 0
    wire_idx = 0
    label_idx = 0
    nc_idx = 0
    for node in root[1:]:
        if not isinstance(node, list) or not node:
            continue
        head = tag_of(node)
        if head == "symbol":
            _register_symbol(
                node, pool,
                body_bboxes_local=lib.body_bboxes,
                pin_table=lib.pins,
                unit_bodies=lib.unit_bodies,
                unit_pins=lib.unit_pins,
                sym_idx=sym_idx,
                drop_hidden_pin_names=drop_hidden_pin_names,
                model_pin_numbers=model_pin_numbers,
                body_ink_local=lib.body_ink,
            )
            sym_idx += 1
        elif head == "wire":
            _register_wire(node, pool, wire_idx=wire_idx)
            wire_idx += 1
        elif head == "junction":
            # SR-1699 — not an obstacle (a dot has no footprint a placer avoids),
            # but the fact that decides whether two crossing wires are
            # CONNECTED. Recorded on the pool for the WIRE x WIRE rule.
            at_node = _find_atom(node, "at")
            if at_node is not None:
                pool.add_junction(_xy(at_node))
        elif head == "sheet":
            _record_sheet_box(node, pool)
        elif head == "label":
            _register_label(node, pool, label_idx=label_idx, kind=Kind.LABEL)
            label_idx += 1
        elif head == "global_label":
            _register_label(
                node, pool, label_idx=label_idx, kind=Kind.GLOBAL_LABEL,
            )
            label_idx += 1
        elif head == "hierarchical_label":
            _register_label(
                node, pool, label_idx=label_idx, kind=Kind.HIER_LABEL,
            )
            label_idx += 1
        elif head == "text":
            _register_free_text(node, pool, label_idx=label_idx)
            label_idx += 1
        elif head == "text_box":
            _register_textbox(node, pool, label_idx=label_idx)
            label_idx += 1
        elif head == "no_connect":
            _register_no_connect(node, pool, nc_idx=nc_idx)
            nc_idx += 1
        elif head == "rectangle":
            # Sheet-level rectangles are subsystem-boundary boxes
            # emitted by :func:`emit_subsystem_box`. Their (start)/(end)
            # extents give the cluster's actual bbox (the partnered
            # text_box just carries the title). Register as
            # SUBSYSTEM_REGION so cross-cluster-wire detection has the
            # full cluster extent to test against.
            _register_sheet_rectangle(node, pool, rect_idx=sym_idx)
            sym_idx += 1
    _reconcile_cluster_titles(pool)
    return register_buses_from_tree(pool, root)       # SR-3146: bus facts, not obstacles


def _reconcile_cluster_titles(pool: ObstaclePool) -> None:
    """Merge each cluster's TITLE text-box into its boundary RECTANGLE so a cluster is ONE region.

    ``emit_subsystem_box`` draws each subsystem as a ``(rectangle …)`` (the boundary box, content +
    margin + a ~5 mm title strip on top) plus a ``(text_box "cluster_<ref>" …)`` headline that sits
    INSIDE that top strip. The parser registers both as :data:`Kind.SUBSYSTEM_REGION` — the rectangle
    generically named ``"cluster"`` (its (start)/(end) give the true cluster extent), the text-box
    carrying the real name but only the headline-strip bbox. Left split, ``_detect_cluster_bbox_overlap``
    compares a cluster's box against its OWN headline and reports a phantom ``W × 5 mm`` overlap — the
    headline is intentional, not a second subsystem competing for space.

    Reconcile to the emitter's stated intent ("the partnered text_box just carries the title"): for each
    title region, find the boundary rectangle that CONTAINS it, move the title's name onto that rectangle,
    and drop the title region. Result: one correctly-named region per cluster with the full-box bbox, so
    overlap/cross-cluster detection compares only DISTINCT subsystems. A title with no containing box is
    left untouched (defensive — never drops a region we can't place)."""
    eps = 0.5
    regions = list(pool.iter_kind(Kind.SUBSYSTEM_REGION))
    boxes = [r for r in regions if r.name == "cluster"]
    titles = [r for r in regions if r.name != "cluster" and r.name.startswith("cluster_")]
    for t in titles:
        tx0, ty0, tx1, ty1 = t.bbox
        host = next(
            (b for b in boxes
             if b.bbox[0] - eps <= tx0 and b.bbox[1] - eps <= ty0
             and b.bbox[2] + eps >= tx1 and b.bbox[3] + eps >= ty1),
            None,
        )
        if host is None:
            continue
        pool.update(replace(host, name=t.name))
        pool.remove(t.uuid)

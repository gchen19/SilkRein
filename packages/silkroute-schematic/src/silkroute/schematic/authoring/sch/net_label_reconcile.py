"""Post-emit reconciliation of net labels.

Moved verbatim out of ``authoring/sch_writer.py`` by SR-604 (lines 1470-1724 of the
pre-split file). Behavior-preserving: no renames, no signature changes, no
logic edits. ``kicad_mcp.authoring.sch_writer`` re-exports every name here.
"""

from __future__ import annotations

from typing import Optional

from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

from .geometry import (
    pin_world_position as _pin_world_position,
)
from .multi_unit_instances import (
    _instance_pin_numbers,
)


def _reconcile_net_labels(
    lines: list[str],
    *,
    placed: dict,
    catalog,
    nets: list,
    drc_pinned_uuids: Optional[set[str]] = None,
) -> int:
    """Reconciliation pass (issue SR-148): delete pinless dangling
    appendages left by the Stage A/B/C repair churn.

    The three-stage repair loop drops body-crossing wires and re-sprays
    a repair label at every endpoint of the *dropped route* — including
    the route's intermediate vertices, which are not pins. The Stage-B
    resolver then grows a stub off each and the drawn-net strategy
    anchors its own label mid-wire. On the dense ``solar_charger``
    layout that leaves several **pinless** stub+label appendages per
    failed net (a short wire plus a label, terminating on no pin) in
    addition to the legitimate one-label-per-pin structures. Those
    appendages connect nothing electrically — they only inflate the
    label count (solver-on emitted ~1.5× the labels solver-off did,
    flipping the label-drop metric negative).

    This pass rebuilds island connectivity (union-find over surviving
    wire segments, label anchors, and pin tips — bonding a point to a
    segment when it lies anywhere along it, per KiCad's wire-bond rule)
    and deletes, in full, every connected island that contains **no pin
    tip**: all its ``(wire …)`` and plain ``(label …)`` blocks. Deleting
    a whole pinless component is netlist-preserving *and* cannot dangle
    a wire endpoint — the entire appendage goes at once. Each net named
    by a deleted appendage keeps its labels on the pin-bearing islands
    elsewhere on the sheet (plain-label nets always have on-sheet pins),
    so name-bond connectivity is untouched. An edit-preservation-pinned
    label vetoes deletion of its island; hierarchical_label /
    global_label blocks are never touched.

    Two redundancy classes are pruned, iterated to a fixpoint (removing
    one appendage can expose the next):

      - **Pinless islands** — a connected component holding no pin tip.
        Its wires and labels connect nothing; the whole component is
        deleted at once (cannot dangle a wire).
      - **Duplicate names on a pin island** — a plain label whose net is
        already named by ≥2 distinct nodes of the same island. The extra
        copy is removed; if its node is a wire *leaf* (degree 1, no pin)
        the stub wire goes with it so no endpoint is left dangling.

    Both are netlist-preserving: every pin keeps ≥1 same-net label on
    its island, and name-bond fuses islands of a net across the sheet.
    An edit-preservation-pinned label is never removed and vetoes
    deletion of its island. hierarchical_label / global_label blocks are
    never touched.

    Solver-on only — this runs inside :func:`_post_emit_cleanup_pipeline`,
    so the legacy solver-off emission stays byte-identical.

    Returns the number of blocks removed (telemetry).
    """
    import re as _re

    label_re = _re.compile(
        r'\(label "(?P<text>[^"]+)"\s*\n'
        r'\s*\(at (?P<x>-?\d+\.\d+) (?P<y>-?\d+\.\d+) \d+\)',
    )
    uuid_re = _re.compile(r'\(uuid "(?P<uuid>[^"]+)"\)')
    wire_re = _re.compile(
        r"\(wire\s*\n"
        r"\t*\(pts \(xy (?P<x1>-?\d+\.\d+) (?P<y1>-?\d+\.\d+)\) "
        r"\(xy (?P<x2>-?\d+\.\d+) (?P<y2>-?\d+\.\d+)\)\)",
    )

    # Every placed pin tip (any net) marks its coord/island as pinned.
    pin_tips: list[tuple[float, float]] = []
    for _ref, part in placed.items():
        lib_id = part.symbol or default_symbol_for(part.ref, part.footprint)
        try:
            pin_nums = _instance_pin_numbers(catalog, lib_id, part)
        except Exception:
            continue
        for pad_num in pin_nums:
            try:
                pin_tips.append(_pin_world_position(part, pad_num, catalog))
            except Exception:
                continue

    tol = 0.05
    pinned = drc_pinned_uuids or set()

    def _key(x: float, y: float) -> tuple[int, int]:
        return (int(round(x * 100)), int(round(y * 100)))

    def _on_segment(x: float, y: float, seg) -> bool:
        x1, y1, x2, y2 = seg
        if (x < min(x1, x2) - tol or x > max(x1, x2) + tol
                or y < min(y1, y2) - tol or y > max(y1, y2) + tol):
            return False
        dx, dy = x2 - x1, y2 - y1
        seg_len2 = dx * dx + dy * dy
        if seg_len2 <= 1e-9:
            return abs(x - x1) <= tol and abs(y - y1) <= tol
        t = ((x - x1) * dx + (y - y1) * dy) / seg_len2
        t = max(0.0, min(1.0, t))
        return (abs(x1 + t * dx - x) <= tol and abs(y1 + t * dy - y) <= tol)

    pin_keys: frozenset[tuple[int, int]] = frozenset(
        _key(px, py) for (px, py) in pin_tips
    )

    total_removed = 0
    # Iterate to a fixpoint — removing an appendage can expose the next.
    for _ in range(12):
        wire_idx: dict[int, tuple[float, float, float, float]] = {}
        label_idx: dict[int, tuple[str, float, float, Optional[str]]] = {}
        for i, block in enumerate(lines):
            wm = wire_re.search(block)
            if wm is not None:
                wire_idx[i] = (
                    float(wm.group("x1")), float(wm.group("y1")),
                    float(wm.group("x2")), float(wm.group("y2")),
                )
                continue
            lm = label_re.match(block.lstrip("\t")) or label_re.search(block)
            if lm is not None:
                um = uuid_re.search(block)
                label_idx[i] = (
                    lm.group("text"), float(lm.group("x")),
                    float(lm.group("y")), um.group("uuid") if um else None,
                )
        if not label_idx:
            break

        # Union-find over points of interest (wire endpoints, label
        # anchors, pin tips), bonding a point to a segment it lies on.
        parent: dict[tuple[int, int], tuple[int, int]] = {}

        def _find(k):
            parent.setdefault(k, k)
            while parent[k] != k:
                parent[k] = parent[parent[k]]
                k = parent[k]
            return k

        def _union(a, b):
            ra, rb = _find(a), _find(b)
            if ra != rb:
                parent[rb] = ra

        pois: list[tuple[float, float]] = []
        for (x1, y1, x2, y2) in wire_idx.values():
            pois.append((x1, y1))
            pois.append((x2, y2))
        for (_t, x, y, _u) in label_idx.values():
            pois.append((x, y))
        pois.extend(pin_tips)
        for (x, y) in pois:
            _find(_key(x, y))
        for seg in wire_idx.values():
            ka = _key(seg[0], seg[1])
            _union(ka, _key(seg[2], seg[3]))
            for (px, py) in pois:
                if _on_segment(px, py, seg):
                    _union(_key(px, py), ka)

        pin_roots = {_find(k) for k in pin_keys}
        vetoed_roots = {
            _find(_key(x, y))
            for (_t, x, y, u) in label_idx.values()
            if u is not None and u in pinned
        }

        # Per island: distinct nodes bearing a label of each net.
        from collections import defaultdict as _dd
        net_label_nodes: dict[tuple[tuple[int, int], str],
                              set[tuple[int, int]]] = _dd(set)
        for (_t, x, y, _u) in label_idx.values():
            net_label_nodes[(_find(_key(x, y)), _t)].add(_key(x, y))

        # Wire-degree per node (how many wire endpoints land there).
        node_degree: dict[tuple[int, int], int] = _dd(int)
        for seg in wire_idx.values():
            node_degree[_key(seg[0], seg[1])] += 1
            node_degree[_key(seg[2], seg[3])] += 1
        # Other same-net labels sharing a node keep it "held" after drop.
        labels_at_node: dict[tuple[int, int], int] = _dd(int)
        for (_t, x, y, _u) in label_idx.values():
            labels_at_node[_key(x, y)] += 1

        drop_wires: set[int] = set()
        drop_labels: set[int] = set()

        # (1) pinless islands — remove entirely.
        for i, seg in wire_idx.items():
            r = _find(_key(seg[0], seg[1]))
            if r not in pin_roots and r not in vetoed_roots:
                drop_wires.add(i)
        for i, (_t, x, y, _u) in label_idx.items():
            r = _find(_key(x, y))
            if r not in pin_roots and r not in vetoed_roots:
                drop_labels.add(i)

        # (2) duplicate names on a pin island — remove one redundant copy
        # (+ its leaf stub). Deterministic: iterate labels in line order.
        for i in sorted(label_idx):
            if i in drop_labels:
                continue
            text, x, y, u = label_idx[i]
            if u is not None and u in pinned:
                continue
            node = _key(x, y)
            if node in pin_keys:
                continue  # a label on a pin is load-bearing
            root = _find(node)
            # Net already named on ≥2 distinct island nodes → this is a
            # redundant copy. (Removing keeps ≥1 label of the net here.)
            if len(net_label_nodes.get((root, text), ())) < 2:
                continue
            # If this node is a wire leaf (degree 1) with no other label,
            # take the stub with the label so no endpoint dangles.
            if node_degree.get(node, 0) == 1 and labels_at_node[node] == 1:
                leaf = next(
                    (wi for wi, s in wire_idx.items()
                     if wi not in drop_wires
                     and (_key(s[0], s[1]) == node or _key(s[2], s[3]) == node)),
                    None,
                )
                if leaf is None:
                    continue
                # The stub's OTHER end: if it's a pin tip this stub is
                # that pin's own label connection (pin →stub→ label) —
                # never remove it, or the pin is orphaned.
                s = wire_idx[leaf]
                root_node = (_key(s[2], s[3]) if _key(s[0], s[1]) == node
                             else _key(s[0], s[1]))
                if root_node in pin_keys:
                    continue
                drop_wires.add(leaf)
            elif node_degree.get(node, 0) >= 2:
                # Junction node: removing the label alone leaves the wires
                # intact — safe.
                pass
            else:
                continue  # bare/other — leave for the pinless-island rule
            drop_labels.add(i)
            net_label_nodes[(root, text)].discard(node)
            labels_at_node[node] -= 1

        drop_all = drop_wires | drop_labels
        if not drop_all:
            break
        lines[:] = [b for i, b in enumerate(lines) if i not in drop_all]
        total_removed += len(drop_all)

    return total_removed

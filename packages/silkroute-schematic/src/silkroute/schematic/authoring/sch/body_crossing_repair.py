"""Post-emit repair: body-crossing wires → labels.

Moved verbatim out of ``authoring/sch_writer.py`` by SR-604 (lines 1129-1469 of the
pre-split file). Behavior-preserving: no renames, no signature changes, no
logic edits. ``kicad_mcp.authoring.sch_writer`` re-exports every name here.
"""

from __future__ import annotations

from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

from .emit import (
    emit_global_label as _emit_global_label,
)
from .emit import (
    emit_label as _emit_label,
)
from .emit import (
    emit_wire_segment as _emit_wire_segment,
)
from .geometry import (
    pin_world_position as _pin_world_position,
)
from .multi_unit_instances import (
    _instance_pin_numbers,
)
from .text_layout import (
    annotation_text_bbox as _annotation_text_bbox,
)
from .uuids import (
    deterministic_uuid as _deterministic_uuid,
)


def _replace_body_crossing_wires_with_labels(
    lines: list[str],
    sheet_body_bboxes: dict[str, tuple[float, float, float, float]],
    segment_crosses_bbox,
    *,
    placed: dict,
    catalog,
    nets: list,
    project_name: str,
    global_nets: frozenset[str] = frozenset(),
) -> dict:
    """For every ``(wire …)`` whose segment crosses a component body,
    drop the wire and emit ``(label …)`` at each endpoint so the net
    stays electrically connected via KiCad's name-bond rule.

    Stage 4 of the unified-pool architecture: *use labels instead of
    long traces when traces would cross bodies*. Implements the
    user's spec literally.

    Algorithm:
      1. Walk every assembled wire block; check its segment against
         every body bbox (shrunk 0.5 mm so pin tips don't false-flag).
      2. For wires that cross a body, look up the **net** the wire
         carries by matching its endpoints against the pin-tip world
         coords of every placed part. The first endpoint that hits a
         pin determines the net.
      3. Drop the wire. Emit a ``(label "<net>" (at x y 0))`` at any
         endpoint that doesn't already have a label with that net.
      4. If neither endpoint maps to a known pin (orphan wire — rare),
         drop without label replacement; caller's ERC will catch it.

    SR-588: repair labels are emitted in the net's OWN label kind.
    ``global_nets`` names the nets whose sheet strategy is ``global`` —
    their repair labels are ``(global_label …)``, not plain ``(label …)``.
    The old always-plain spray converted a dropped global-net stub (whose
    orphaned ``global_label`` at the stub end is removed above) into a
    LOCAL label on a net that still carries global labels elsewhere,
    firing ``same_local_global_label`` 42× on the solar_charger parent
    project (nearly the whole 141-vs-76 ERC overshoot).

    Returns ``{dropped, labels_added, orphans}`` for telemetry.
    """
    import re as _re

    wire_re = _re.compile(
        r"\t\(wire\s*\n"
        r"\t\t\(pts \(xy (?P<x1>-?\d+\.\d+) (?P<y1>-?\d+\.\d+)\) "
        r"\(xy (?P<x2>-?\d+\.\d+) (?P<y2>-?\d+\.\d+)\)\)",
    )
    label_re = _re.compile(
        r'\(label "(?P<text>[^"]+)"\s*\n'
        r'\s*\(at (?P<x>-?\d+\.\d+) (?P<y>-?\d+\.\d+) \d+\)',
    )
    # Same pattern but matches (global_label ...) — used for the
    # orphan-removal pass: when a body-crossing wire is dropped, the
    # label at its non-pin endpoint must also be removed or it
    # renders as a floating disconnected label.
    global_label_re = _re.compile(
        r'\(global_label "(?P<text>[^"]+)"\s*\n'
        r'\s*\(shape \w+\)\s*\n'
        r'\s*\(at (?P<x>-?\d+\.\d+) (?P<y>-?\d+\.\d+) \d+\)',
    )

    # Body bboxes shrunk so a wire touching the body edge isn't flagged.
    shrunk_bodies = [
        (x0 + 0.5, y0 + 0.5, x1 - 0.5, y1 - 0.5)
        for (x0, y0, x1, y1) in sheet_body_bboxes.values()
        if x1 - x0 > 1.5 and y1 - y0 > 1.5
    ]
    if not shrunk_bodies:
        return {"dropped": 0, "labels_added": 0, "orphans": 0}

    # (ref, pad) → net_name index.
    pad_net: dict[tuple[str, str], str] = {}
    for n in nets:
        for ref, pad in n.nodes:
            pad_net[(ref, pad)] = n.name

    # world coord → (ref, pad) index. Use centi-mm keys to absorb any
    # float-print rounding in the emitted ``(at)`` line.
    def _key(xy):
        return (round(xy[0] * 100), round(xy[1] * 100))

    pin_world: dict[tuple[int, int], tuple[str, str]] = {}
    for ref, part in placed.items():
        lib_id = part.symbol or default_symbol_for(part.ref, part.footprint)
        try:
            pads = _instance_pin_numbers(catalog, lib_id, part)
        except Exception:
            continue
        for pad in pads:
            try:
                wx, wy = _pin_world_position(part, pad, catalog)
            except Exception:
                continue
            pin_world[_key((wx, wy))] = (ref, pad)

    # Index existing labels by position so we don't emit duplicates.
    # SR-588: global labels count too — a repair emit at a coord already
    # carrying this net's global_label would be a pure duplicate.
    existing_labels_at: dict[tuple[int, int], set[str]] = {}
    for block in lines:
        m = label_re.search(block) or global_label_re.search(block)
        if m:
            x = float(m.group("x"))
            y = float(m.group("y"))
            existing_labels_at.setdefault(_key((x, y)), set()).add(m.group("text"))

    dropped = 0
    orphans = 0
    new_labels: list[str] = []

    # Pass 1: identify wires to drop AND the labels at their non-pin
    # endpoints that need removing too. Without removing those, the
    # original label (placed at the wire's stub-end before the wire
    # was dropped) renders as a floating disconnected label. The
    # repair label emitted at the PIN end (below) replaces it.
    wire_drop_indices: set[int] = set()
    labels_to_drop: set[tuple[tuple[int, int], str]] = set()
    pending_emits: list[tuple[tuple[float, float], str]] = []
    for i, block in enumerate(lines):
        m = wire_re.match(block)
        if m is None:
            continue
        a = (float(m.group("x1")), float(m.group("y1")))
        b = (float(m.group("x2")), float(m.group("y2")))
        crossed = any(
            segment_crosses_bbox(a, b, body_bb, margin=0.01)
            for body_bb in shrunk_bodies
        )
        if not crossed:
            continue
        # Wire crosses a body. Drop the wire iff at least one
        # endpoint is a pin tip whose net we know — we can emit a
        # label there that KiCad's name-bond will pair with any
        # existing labels of the same net elsewhere on the sheet.
        key_a, key_b = _key(a), _key(b)
        hit_a = pin_world.get(key_a)
        hit_b = pin_world.get(key_b)
        if hit_a is None and hit_b is None:
            # Both endpoints are non-pin — keep the wire (dropping
            # could break a junction-only path).
            continue
        net_a = pad_net.get(hit_a) if hit_a is not None else None
        net_b = pad_net.get(hit_b) if hit_b is not None else None
        net_name = net_a or net_b
        if net_name is None:
            # Pin endpoint exists but isn't on any spec net (e.g.,
            # NC pin). Don't drop — labelling would create a phantom net.
            continue
        wire_drop_indices.add(i)
        # For each NON-PIN endpoint, mark any label of the matching
        # net at that anchor for removal. The PIN-side gets a fresh
        # repair label (or skipped if one already exists there).
        for endpt, key, hit in ((a, key_a, hit_a), (b, key_b, hit_b)):
            if hit is None:
                labels_to_drop.add((key, net_name))
            else:
                pending_emits.append((endpt, net_name))

    # Pass 2: build keep[] by walking lines, skipping dropped wires
    # and orphaned labels.
    keep: list[str] = []
    for i, block in enumerate(lines):
        if i in wire_drop_indices:
            dropped += 1
            continue
        # Check whether this block is a (label) or (global_label)
        # whose (anchor, text) was marked for removal.
        if labels_to_drop:
            lm = label_re.search(block) or global_label_re.search(block)
            if lm is not None:
                lx = float(lm.group("x"))
                ly = float(lm.group("y"))
                ltext = lm.group("text")
                if (_key((lx, ly)), ltext) in labels_to_drop:
                    orphans += 1
                    continue
        keep.append(block)

    # Pass 3: emit fresh repair labels at pin endpoints (after the
    # orphan removal so existing_labels_at reflects the post-removal
    # state). Pick justify so the text extent doesn't cut into a
    # nearby body — the repair label anchors at a pin tip which sits
    # on a body edge, so the wrong justify (text extending INTO the
    # body) is the visible-failure mode the user flagged on STM32.
    # Also avoid overlap with EXISTING same-net labels — KiCad name-
    # bonds them so emitting two copies of the same text in adjacent
    # space reads as a visual duplicate (the 'Net-(C30-Pad2)' × 'Net-
    # (C30-Pad2)' pair in solar_charger comes from this path).
    body_bb_list = list(sheet_body_bboxes.values())
    # Pre-compute peer bboxes by parsing the existing labels ALREADY
    # in `lines` (post-orphan-removal). Tracked separately:
    #   - same-net peers (name-bonded; duplicates read as smudge)
    #   - other-net peers (visible overlap = visual collision even
    #     though name-bond doesn't apply)
    # Without other-net awareness, Stage A could emit two repair
    # labels at the exact same coord (e.g. Net-(J8-Pad7) and
    # Net-(J8-Pad8) both landing at (223.52, 190.5) — the
    # connector's pin tip column where two adjacent pins' wires
    # both got dropped).
    same_net_peer_bbox_by_net: dict[str, list[tuple[float, float, float, float]]] = {}
    all_label_bboxes: list[tuple[str, tuple[float, float, float, float]]] = []
    for block in lines:
        m = label_re.search(block)
        if m is None:
            continue
        text = m.group("text")
        x = float(m.group("x")); y = float(m.group("y"))
        # justify lives on the next line inside (effects (...) (justify ...))
        # so we have to search the WHOLE block, not the regex match.
        justify = "right" if "justify right" in block else "left"
        bb = _annotation_text_bbox(text, (x, y), font_size_mm=1.27, justify=justify)
        same_net_peer_bbox_by_net.setdefault(text, []).append(bb)
        all_label_bboxes.append((text, bb))

    _CARDINALS_REPAIR = ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0))
    _STEPS_REPAIR = tuple(2.54 * (i + 1) for i in range(8))  # up to 20 mm

    def _repair_score(net_name, anchor, justify):
        bb = _annotation_text_bbox(net_name, anchor, font_size_mm=1.27, justify=justify)
        body_overlap = 0.0
        for bx0, by0, bx1, by1 in body_bb_list:
            ix = min(bb[2], bx1) - max(bb[0], bx0)
            iy = min(bb[3], by1) - max(bb[1], by0)
            if ix > 0 and iy > 0:
                body_overlap += ix * iy
        peer_overlap = 0.0
        for pbb in same_net_peer_bbox_by_net.get(net_name, []):
            ix = min(bb[2], pbb[2]) - max(bb[0], pbb[0])
            iy = min(bb[3], pbb[3]) - max(bb[1], pbb[1])
            if ix > 0 and iy > 0:
                peer_overlap += ix * iy
        # Other-net overlap — two repair labels of different nets
        # landing at the same coord (J8.7 / J8.8 case) reads as a
        # visible smudge even though name-bond doesn't apply. Score
        # in the same tier as same-net overlap.
        for other_name, pbb in all_label_bboxes:
            if other_name == net_name:
                continue
            ix = min(bb[2], pbb[2]) - max(bb[0], pbb[0])
            iy = min(bb[3], pbb[3]) - max(bb[1], pbb[1])
            if ix > 0 and iy > 0:
                peer_overlap += ix * iy
        return (body_overlap, peer_overlap)

    def _pick_repair_placement(pin_tip, net_name):
        """Return ``(anchor, justify, stub_needed)``. If pin-tip position
        already passes (no body + no peer overlap) we anchor the label
        there directly. Otherwise scan cardinals × distances × justify
        for a clean position and emit a stub wire from pin_tip to that
        anchor.
        """
        # First check pin-tip position with both justifies.
        best_at_tip = None
        for j in ("left", "right"):
            s = _repair_score(net_name, pin_tip, j)
            if best_at_tip is None or s < best_at_tip[0]:
                best_at_tip = (s, j)
        if best_at_tip[0] == (0.0, 0.0):
            return pin_tip, best_at_tip[1], False
        # Pin-tip position has overlap. Scan candidates.
        best_off = None
        for dist in _STEPS_REPAIR:
            for cx, cy in _CARDINALS_REPAIR:
                cand = (pin_tip[0] + cx * dist, pin_tip[1] + cy * dist)
                for j in ("left", "right"):
                    s = _repair_score(net_name, cand, j)
                    d = (abs(cand[0] - pin_tip[0])
                         + abs(cand[1] - pin_tip[1]))
                    score = (s[0], s[1], d)
                    if best_off is None or score < best_off[0]:
                        best_off = (score, cand, j)
                        if s == (0.0, 0.0):
                            return cand, j, True
        # Fall back: tip-best if we couldn't beat it on body+peer.
        if best_off is None:
            return pin_tip, best_at_tip[1], False
        off_body_peer = (best_off[0][0], best_off[0][1])
        if off_body_peer < best_at_tip[0]:
            return best_off[1], best_off[2], True
        return pin_tip, best_at_tip[1], False

    repair_uuids: set[str] = set()
    for endpt, net_name in pending_emits:
        key = _key(endpt)
        if net_name in existing_labels_at.get(key, set()):
            continue
        anchor, chosen_justify, stub_needed = _pick_repair_placement(
            endpt, net_name,
        )
        label_uuid = _deterministic_uuid(
            f"label/repair/{project_name}/{net_name}"
            f"/{anchor[0]:.4f}/{anchor[1]:.4f}",
        )
        repair_uuids.add(label_uuid)
        if net_name in global_nets:
            # SR-588: match the net's own label kind — a plain label here
            # would coexist with the net's surviving global labels and
            # fire same_local_global_label.
            new_labels.append(_emit_global_label(
                net_name, anchor, label_uuid,
                justify=chosen_justify,
            ))
        else:
            new_labels.append(_emit_label(
                net_name, anchor, label_uuid,
                justify=chosen_justify,
            ))
        if stub_needed:
            stub_uuid = _deterministic_uuid(
                f"wire/repair/{project_name}/{net_name}"
                f"/{endpt[0]:.4f}/{endpt[1]:.4f}",
            )
            new_labels.append(_emit_wire_segment(endpt, anchor, stub_uuid))
        # Add the just-emitted label's bbox so subsequent repair
        # labels see it — same-net peers AND other-net overlap.
        new_bb = _annotation_text_bbox(
            net_name, anchor, font_size_mm=1.27, justify=chosen_justify,
        )
        same_net_peer_bbox_by_net.setdefault(net_name, []).append(new_bb)
        all_label_bboxes.append((net_name, new_bb))
        existing_labels_at.setdefault(_key(anchor), set()).add(net_name)

    if new_labels:
        # Insert repair labels BEFORE the closing ")" of the
        # (kicad_sch ...) block — appending after it would break the
        # top-level s-expression structure.
        if keep and keep[-1].rstrip() == ")":
            keep[-1:-1] = new_labels
        else:
            keep.extend(new_labels)
    lines[:] = keep
    return {
        "dropped": dropped,
        "labels_added": len(new_labels),
        "orphans": orphans,
        "repair_uuids": repair_uuids,
    }

"""DRC-driven label placement for the legacy emitter.

Moved verbatim out of ``authoring/sch_writer.py`` by SR-604 (lines 544-909 of the
pre-split file). Behavior-preserving: no renames, no signature changes, no
logic edits. ``kicad_mcp.authoring.sch_writer`` re-exports every name here.
"""

from __future__ import annotations

from typing import Optional

from ..trace_solver import (
    perpendicular_crosses as _perpendicular_crosses,
)
from .constants import (
    WIRE_GRID,
)
from .emit import (
    emit_global_label as _emit_global_label,
)
from .emit import (
    emit_hierarchical_label as _emit_hierarchical_label,
)
from .emit import (
    emit_label as _emit_label,
)
from .emit import (
    emit_wire_segment as _emit_wire_segment,
)
from .text_layout import (
    annotation_text_bbox as _annotation_text_bbox,
)
from .uuids import (
    deterministic_uuid as _deterministic_uuid,
)


def _drc_place_labels(
    records: list,
    labels_out: list,
    wires_out: list,
    body_bboxes: list[tuple[float, float, float, float]],
    *,
    body_bbox_by_ref: Optional[dict] = None,
    pin_text_bboxes: Optional[list[tuple[float, float, float, float]]] = None,
    other_net_wires: Optional[list] = None,
    max_iters: int = 8,
) -> tuple[int, set[str]]:
    """Phase 4-DRC-placement: every label MUST satisfy hard rules at
    its final position. If a current position violates a hard rule,
    the algorithm searches its candidate space (4 cardinals × 16 half-
    grid distances) for a passing position. Iterates until stable.

    Hard rules (any violation triggers a move):
      H1. Label bbox doesn't overlap any OTHER body bbox (own_ref OK
          since the pin sits on the body edge).
      H2. Pin → anchor wire segment doesn't cross any OTHER body bbox.
      H3. Anchor coords land on WIRE_GRID (1.27 mm) — KiCad's wire-to-
          label name-bond requires grid coincidence.

    Soft rules (minimized, with distance tiebreak):
      S1. Label bbox vs peer-label bboxes (count).
      S2. Label bbox vs pin-text bboxes (count).
      S3. Pin → anchor wire vs other-net wires (perpendicular cross count).

    Algorithm (DRC-driven; designed to replace the "1 step forward, 2
    back" cascading post-emit fixups):
      1. Walk records. If current position has hard_count == 0, skip.
      2. Else generate candidates. Pick the candidate that minimizes
         (hard_count, soft_count, distance_from_pin_tip).
      3. Accept the move iff hard_count strictly decreases (or stays 0).
      4. Iterate until no record moves OR max_iters reached.

    Returns ``(moved_count, drc_uuid_set)``:
      - ``moved_count`` is the total number of label rewrites.
      - ``drc_uuid_set`` is every record's label UUID — pass to the
        post-emit resolver so it doesn't shuffle these (the resolver's
        own moves cascade and clobber the carefully-placed positions).

    Each record is expected to carry::

        {'net': str, 'ref': str, 'pad': str,
         'pin_world': (x, y), 'outward': (x, y),
         'wire_idx': int|None, 'label_idx': int,
         'anchor': (x, y), 'justify': str,
         'kind': 'label'|'hier'|'global',
         'label_uuid': str, 'wire_uuid': str|None,
         'shape': str (hier/global only),
         'rotation_deg': int (hier/global only)}
    """
    if not records:
        return 0, set()

    from .geometry import segment_crosses_bbox as _seg_x_bb

    pin_text = list(pin_text_bboxes or [])
    other_wires = list(other_net_wires or [])

    def _bbox_overlap(a, b, margin: float = 0.01) -> bool:
        return not (a[2] < b[0] + margin or a[0] > b[2] - margin
                    or a[3] < b[1] + margin or a[1] > b[3] - margin)

    def _bbox_for(rec, anchor, justify=None, rotation=None):
        # Match the obstacle-pool / resolver bbox shape per label kind:
        #   - plain label: text bbox + 2.54 mm connection_pad on the
        #     wire side.
        #   - global / hier label: hex-glyph mode — text bbox + 5 mm
        #     chevron extension, symmetric 2.54 mm lateral around the
        #     anchor (no separate connection_pad — chevron tip IS the
        #     anchor). Without this DRC under-models globals (sees a
        #     smaller bbox than the audit/renderer) and declares
        #     positions clean that the audit later flags as overlap.
        kind = rec.get('kind', 'label')
        if kind in ('global', 'hier'):
            arrow = 5.0
            lateral = 2.54
            pad = 0.0
        else:
            arrow = 0.0
            lateral = None
            pad = 2.54
        return _annotation_text_bbox(
            rec['net'], anchor, font_size_mm=1.27,
            justify=justify or rec.get('justify', 'left'),
            rotation_deg=(rec.get('rotation_deg', 0)
                          if rotation is None else rotation),
            connection_pad_mm=pad,
            arrow_length_mm=arrow,
            lateral_mm=lateral,
        )

    def _hard_count(rec, anchor, justify=None, rotation=None,
                    same_net_peers=None):
        """H1+H2+H3+H4 hard-rule "badness" — area-weighted, not count.

        Switched from a count to overlap-area sums so DRC can prefer
        moves that REDUCE the depth of an unavoidable overlap (e.g.
        going from 10 mm² cut into a chip body to a 1 mm² edge graze
        is a strict win even when both still report 1 collision in
        the count view). On dense areas (TPS25810/BQ25622 cluster
        on solar_charger) every cardinal candidate may still hit
        SOME body — the area view lets the picker climb out of the
        worst overlap.

        H2 (wire pin → anchor crosses body) — own_ref EXCLUDED. The
        pin tip sits on the own body's edge, so a wire emerging from
        it would always false-flag without this exclusion.

        H4 (same-net peer overlap) — name-bonded labels stacked on
        top of each other read as a smudge.
        """
        own = (body_bbox_by_ref or {}).get(rec.get('ref'))
        bb = _bbox_for(rec, anchor, justify=justify, rotation=rotation)
        score = 0.0
        for body_bb in body_bboxes:
            # H1: label bbox vs body — area-weighted, ALL bodies.
            ix = min(bb[2], body_bb[2]) - max(bb[0], body_bb[0])
            iy = min(bb[3], body_bb[3]) - max(bb[1], body_bb[1])
            if ix > 0 and iy > 0:
                score += ix * iy
            # H2: pin → anchor wire vs body — skip own_ref because
            # pin tip is on its own body's edge.
            if own is not None and body_bb == own:
                continue
            if _seg_x_bb(rec['pin_world'], anchor, body_bb, margin=0.01):
                # Wire-crossing weight: penalize as area-equivalent
                # to a 1 mm² label overlap — small enough to lose to
                # a clear-by-area move, big enough that crossing
                # remains a hard rule.
                score += 1.0
        # H3: grid-snap on WIRE_GRID — penalize off-grid heavily so
        # DRC always prefers grid-aligned candidates over off-grid.
        ax_g = round(anchor[0] / WIRE_GRID)
        ay_g = round(anchor[1] / WIRE_GRID)
        if (abs(anchor[0] - ax_g * WIRE_GRID) > 1e-3
                or abs(anchor[1] - ay_g * WIRE_GRID) > 1e-3):
            score += 100.0
        # H4: same-net peer overlap — area-weighted.
        if same_net_peers:
            for ob in same_net_peers:
                ix = min(bb[2], ob[2]) - max(bb[0], ob[0])
                iy = min(bb[3], ob[3]) - max(bb[1], ob[1])
                if ix > 0 and iy > 0:
                    score += ix * iy
        return score

    def _soft_count(rec, anchor, peer_bboxes, justify=None, rotation=None):
        """S1+S2+S3 soft-rule penalty count."""
        bb = _bbox_for(rec, anchor, justify=justify, rotation=rotation)
        s = 0
        for ob in peer_bboxes:
            if _bbox_overlap(bb, ob):
                s += 1
        for pt in pin_text:
            if _bbox_overlap(bb, pt):
                s += 1
        if other_wires:
            stub_seg = (rec['pin_world'], anchor)
            for w in other_wires:
                if getattr(w, 'net_name', None) == rec['net']:
                    continue
                try:
                    if _perpendicular_crosses(stub_seg, (w.a, w.b)):
                        s += 1
                except Exception:
                    pass
        return s

    # Candidate generation: own outward at preferred-distance first,
    # then other cardinals at increasing half-grid distances.
    _CARDINALS = ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0))
    # Distance set covers 2.54..40.64 mm on the WIRE_GRID. The 20 mm
    # cap was too tight on dense charge sheet (TPS25810/BQ25622
    # cluster) where label needs to escape past adjacent chip bodies.
    _DISTANCES = tuple(WIRE_GRID * (i + 2) for i in range(32))

    def _candidate_anchors(rec, include_current=False):
        if include_current:
            yield rec['anchor']
        own_out = rec.get('outward', (1.0, 0.0))
        # Sort cardinals: own outward first, then by dot product preference.
        def _key(c):
            return -(c[0] * own_out[0] + c[1] * own_out[1])
        cardinals_sorted = sorted(_CARDINALS, key=_key)
        for dist in _DISTANCES:
            for cx, cy in cardinals_sorted:
                yield (rec['pin_world'][0] + cx * dist,
                       rec['pin_world'][1] + cy * dist)

    def _find_best_candidate(rec, peer_bboxes, cur_score, same_net_peers=None):
        """Scan candidates × justify × rotation; return the
        ``(anchor, justify, rotation)`` minimizing
        ``(hard, soft, dist)`` AND strictly better than
        ``cur_score = (cur_hard, cur_soft)``.

        Rotation 90 lets long labels (TPS25810_CHG_HI_EN — 17 chars,
        ~18 mm wide) escape into the vertical axis when horizontal
        space is tight. Only emit-time-rotatable for plain ``label``
        kind; hier/global have a directional arrow that's tied to
        ``rotation_deg`` semantically, so flipping their rotation
        would render the arrow pointing the wrong way.
        """
        cur_hard, cur_soft = cur_score
        # Rotation set: 0 and 90 for all kinds. For hier/global,
        # rotation_deg drives the arrow direction as well — flipping
        # it changes the visual signal-flow hint, which is cosmetic
        # in our context (the bond is by name, not by arrow). Letting
        # rotation flip unlocks vertical layout for long globals like
        # TPS25810_CHG_HI_EN that don't fit horizontally next to a
        # densely-packed chip.
        rotations = (0, 90)
        best: Optional[
            tuple[tuple[int, int, float], tuple[float, float], str, int]
        ] = None
        # Include-current-anchor scanning was attempted (lets DRC find
        # justify/rotation flips at the SAME anchor for SINGLE_LABEL
        # globals) but regressed ERC 51 → 100 — the strict-better gate
        # doesn't capture downstream pipeline state changes from the
        # accepted moves. Deferred until the resolver/Stage A
        # interactions are better understood.
        for cand in _candidate_anchors(rec):
            for rotation in rotations:
                for justify in ("left", "right"):
                    h = _hard_count(rec, cand, justify=justify, rotation=rotation,
                                    same_net_peers=same_net_peers)
                    s = _soft_count(rec, cand, peer_bboxes,
                                    justify=justify, rotation=rotation)
                    if (h, s) >= (cur_hard, cur_soft):
                        continue
                    d = (abs(cand[0] - rec['pin_world'][0])
                         + abs(cand[1] - rec['pin_world'][1]))
                    score = (h, s, d)
                    if best is None or score < best[0]:
                        best = (score, cand, justify, rotation)
                        if h == 0 and s == 0:
                            return cand, justify, rotation
        if best is None:
            return None, None, None
        return best[1], best[2], best[3]

    def _label_uuid_default(rec):
        kind = rec.get('kind', 'label')
        prefix = {'hier': 'hlabel', 'global': 'glabel'}.get(kind, 'label')
        return _deterministic_uuid(
            f"{prefix}/{rec['net']}/{rec['ref']}/{rec['pad']}"
        )

    def _wire_uuid_default(rec):
        kind = rec.get('kind', 'label')
        prefix = {'hier': 'wire/hlabel',
                  'global': 'wire/glabel'}.get(kind, 'wire/label')
        return _deterministic_uuid(
            f"{prefix}/{rec['net']}/{rec['ref']}/{rec['pad']}"
        )

    def _rewrite_label(rec, new_anchor):
        kind = rec.get('kind', 'label')
        label_uuid = rec.get('label_uuid') or _label_uuid_default(rec)
        if kind == 'hier':
            return _emit_hierarchical_label(
                rec['net'], new_anchor, label_uuid,
                shape=rec.get('shape', 'input'),
                rotation_deg=rec.get('rotation_deg', 0),
                justify=rec.get('justify', 'left'),
            )
        if kind == 'global':
            return _emit_global_label(
                rec['net'], new_anchor, label_uuid,
                shape=rec.get('shape', 'bidirectional'),
                rotation_deg=rec.get('rotation_deg', 0),
                justify=rec.get('justify', 'left'),
            )
        return _emit_label(
            rec['net'], new_anchor, label_uuid,
            justify=rec.get('justify', 'left'),
            rotation_deg=rec.get('rotation_deg', 0),
        )

    total_moved = 0
    for _it in range(max_iters):
        moved_this_pass = 0
        current_bboxes = [_bbox_for(r, r['anchor']) for r in records]
        for i, rec in enumerate(records):
            peer_bboxes = [current_bboxes[j]
                           for j in range(len(records)) if j != i]
            # Same-net peers feed into H4: a same-net peer overlap is
            # a hard rule (redundant by name-bond, smudges visually).
            same_net_peers = [
                current_bboxes[j]
                for j in range(len(records))
                if j != i and records[j].get('net') == rec.get('net')
            ]
            cur_h = _hard_count(rec, rec['anchor'], same_net_peers=same_net_peers)
            cur_s = _soft_count(rec, rec['anchor'], peer_bboxes)
            if cur_h == 0 and cur_s == 0:
                continue
            new_anchor, new_justify, new_rotation = _find_best_candidate(
                rec, peer_bboxes, (cur_h, cur_s),
                same_net_peers=same_net_peers,
            )
            if new_anchor is None:
                continue
            anchor_changed = new_anchor != rec['anchor']
            justify_changed = new_justify != rec.get('justify', 'left')
            rotation_changed = new_rotation != rec.get('rotation_deg', 0)
            if not (anchor_changed or justify_changed or rotation_changed):
                continue
            # Apply justify + rotation BEFORE re-emit so the new bbox
            # is computed correctly. Rotation flip is cosmetic for
            # hier/global (arrow direction) but unlocks vertical
            # placement for long names in dense chip areas.
            rec['justify'] = new_justify
            rec['rotation_deg'] = new_rotation
            # Rewrite label + wire in place.
            labels_out[rec['label_idx']] = _rewrite_label(rec, new_anchor)
            # Wire rewrite only when the anchor moved. justify/rotation-
            # only moves leave the wire alone (label re-emit suffices).
            # Without this guard a SINGLE_LABEL record with wire_idx=None
            # and anchor==pin_world would append a degenerate zero-length
            # wire on every justify flip — Stage A then treats it as a
            # body-crossing wire and the connectivity unravels.
            if anchor_changed:
                if rec.get('wire_idx') is not None:
                    wire_uuid = rec.get('wire_uuid') or _wire_uuid_default(rec)
                    wires_out[rec['wire_idx']] = _emit_wire_segment(
                        rec['pin_world'], new_anchor, wire_uuid,
                    )
                else:
                    new_wire_uuid = _deterministic_uuid(
                        f"wire/drc/{rec['net']}/{rec['ref']}/{rec['pad']}"
                    )
                    wires_out.append(_emit_wire_segment(
                        rec['pin_world'], new_anchor, new_wire_uuid,
                    ))
                    rec['wire_idx'] = len(wires_out) - 1
                    rec['wire_uuid'] = new_wire_uuid
            rec['anchor'] = new_anchor
            current_bboxes[i] = _bbox_for(rec, new_anchor)
            moved_this_pass += 1
            total_moved += 1
        if moved_this_pass == 0:
            break

    # Pin every participating record. DRC now subsumes the resolver's
    # soft-overlap reduction (the lex strict-better gate accepts
    # soft-decreasing moves too), so the resolver's late-stage shifts
    # on these labels can only undo DRC's globally-consistent decisions.
    pinned = set()
    for r in records:
        uid = r.get('label_uuid') or _label_uuid_default(r)
        pinned.add(uid)
    return total_moved, pinned


# Back-compat alias: callers still calling the old name get the
# DRC-driven implementation. The old "_iterative_refine_labels" name
# was misleading — the new behavior is design-rule-checked placement,
# not iterative score-monotone refinement.
def _iterative_refine_labels(*args, **kwargs) -> int:
    moved, _pinned = _drc_place_labels(*args, **kwargs)
    return moved

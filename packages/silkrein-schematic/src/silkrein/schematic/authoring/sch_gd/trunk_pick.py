"""SR-2384: which pierced trunk the L3 crossing-trunk -> label actor converts next.

L3 (``glue_stages_labels._stage_trunk_to_label``) is greedy: it converts the
most-pierced wired net to labels, rescores, and keeps the conversion only when
crossings strictly drop. Among nets TIED on pierce count it picks by net NAME.
On tps65263 after SR-2375 the last tie is BST2 / LX2: the name picks BST2
(crossings 3 -> 1) and leaves LX2's long run past C12, where converting LX2
clears every crossing.

So a tie departs from the name for ONE reason only: a tied net whose
conversion the L3 gate accepts and that leaves NO crossing, when the name's
pick would leave some. It is a finishing move, not a re-ranking. Broader rules
were measured and dropped: ranking every tie by crossings left (or by lex)
changed tps59124's walk at {pin_anchor, port_labels, power_glyph_avoid_pierce}
(PGND1 or V5FILT first), which left DRVL1 wired across a GND glyph, an eyeball
LETHAL the L3 score does not see, and the production selector then picked that
combo. A single most-pierced net is picked exactly as before, without a trial.
"""
from __future__ import annotations

from collections.abc import Callable

from . import work_bound


def _accepted(pre: tuple, post: tuple) -> bool:
    """The L3 gate: crossings strictly drop, no short added, (L, H, S) no rise,
    and (SR-2839) no more rail glyphs drawn on a net label's text.

    The glyph-on-label count is an optional FOURTH element (see
    :func:`glyph_on_label_count`), compared on its own so a crossing or a tier
    drop can never buy it."""
    pre_lex, pre_x, pre_s = pre[:3]
    post_lex, post_x, post_s = post[:3]
    return (post_x < pre_x and post_s <= pre_s
            and tuple(post_lex[:3]) <= tuple(pre_lex[:3])
            and post[3:4] <= pre[3:4])


def glyph_on_label_count(sch_path) -> int:
    """SR-2839: ``power_glyph_on_label`` on the serialized L3 trial, priced with the
    production rule (:func:`pair_classify.count_power_glyph_on_label`, SR-2166).

    L3's crossing score runs with the ink frame off (SR-1534-SR-1536), where that
    LETHAL is unpriced, so converting a trunk into pin labels could drop a label
    onto a rail glyph for a crossing it can see. tps61235 under the forced pair
    ``{label_outward_justify, power_glyph_avoid_pierce}``: converting CC put a
    pin label under the GND glyph an earlier pierce clear had re-faced there, the
    shipped sheet's one LETHAL. ``SR-2166`` closed the same blind spot for
    ``legibility_refine`` and the serializer's glyph pass."""
    from ..sch.obstacle_pool_parser import build_pool_from_sch
    from ..sch.pair_classify import count_power_glyph_on_label
    return count_power_glyph_on_label(build_pool_from_sch(sch_path,
                                                          drop_hidden_pin_names=True))


def pick_trunk_target(pierced: dict, geometry, cross_score: Callable[[], tuple],
                      convert: Callable[[str], tuple]) -> str:
    """The net L3 converts next. ``geometry`` is restored after every trial."""
    top = max(pierced.values())
    tied = sorted(n for n, k in pierced.items() if k == top)
    if len(tied) == 1:
        return tied[0]
    pre = cross_score()
    finishers = []
    name_left = None
    for net in work_bound.within("trunk_to_label", tied):
        snap_w, snap_l = list(geometry.wires), list(geometry.labels)
        removed, _added = convert(net)
        post = cross_score() if removed else None
        geometry.wires[:] = snap_w
        geometry.labels[:] = snap_l
        ok = post is not None and _accepted(pre, post)
        if net == tied[0]:
            name_left = post[1] if ok else None
        if ok and post[1] == 0:
            finishers.append(net)
    if finishers and name_left != 0:
        return finishers[0]
    return tied[0]


def drop_same_net_label_at(labels: list, net: str, xy, tol: float = 1e-3) -> int:
    """SR-2426: remove every label of ``net`` anchored at ``xy`` (write precision),
    in place; returns how many went. L3's per-pin label supersedes them.

    ``port_labels`` names a wire-rendered port at the wire's far endpoint; when
    that endpoint is the pin tip itself there is no stub, and the port label sits
    exactly where the conversion puts the pin's label. tps546c23 after SR-2375: the
    vetting refused BP6's half-grid channel, the reroute ended on C6's tip, and
    the conversion stacked a second BP6 label under the port label — a
    ``same_net_label_overlap`` (+1 HARD on the final frame) that the soft-frame
    lens billed to port_labels, so the selector dropped the lever and shipped the
    sheet SR-2385's judge rejected.

    The per-pin label wins, not the port label: a port label exists for a
    WIRE-rendered port, and the conversion has just made the net label-rendered,
    every pin named at its tip. With a stub the same conversion removes the stub
    and the dangling-label gate drops the port label, so the two shapes now end
    alike — one label per pin. Keeping the port label instead was measured and
    dropped: its outward text (rot 180, justify right at C6's tip) runs over R4's
    value in the candidate's final frame, the SR-954 lens reads that as HARD 19 vs
    18 and still declines port_labels. A label a stub away is not touched."""
    keep = [lb for lb in labels
            if not (lb.net == net and abs(lb.at[0] - xy[0]) < tol
                    and abs(lb.at[1] - xy[1]) < tol)]
    gone = len(labels) - len(keep)
    if gone:
        labels[:] = keep
    return gone


def named_at(labels, net: str, xy) -> bool:
    """True when a label of ``net`` is already written at ``xy`` (the serializer's
    ``%.4f``)."""
    key = (f"{xy[0]:.4f}", f"{xy[1]:.4f}")
    return any(lab.net == net and (f"{lab.at[0]:.4f}", f"{lab.at[1]:.4f}") == key
               for lab in labels)

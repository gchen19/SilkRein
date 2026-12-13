"""SR-985 rung 1 (``interior_pin_labels``) per-move helpers, split out of
``glue_stages_labels`` for SR-2335 so that module does not grow.

``_ipll_attempt`` is one leader move and its final-frame gate; ``_ipll_outward_justify``
picks the pose whose text reads away from the leader, the retry a move gets when
its own pose is refused.
"""
from __future__ import annotations

from ._util import plain_label_bbox
from .ir import WireSeg


def _ipll_outward_justify(net, tip, ow, rot, jst, hex_nets) -> str:
    """SR-2335: the justify (``jst`` or its toggle) whose glyph, anchored at ``tip``,
    reaches farther along the pin's outward axis ``ow`` — the pose whose text
    reads away from a leader the label is moved to the end of. Measured with the
    scorer-faithful ``plain_label_bbox``; ``jst`` wins ties."""
    alt = "" if (jst or "left") == "right" else "right"

    def reach(j):
        bb = plain_label_bbox(net, tip, rot, j or "left", hex_nets)
        cx, cy = (bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0
        return (cx - tip[0]) * ow[0] + (cy - tip[1]) * ow[1]

    try:
        return alt if reach(alt) > reach(jst) + 1e-6 else jst
    except Exception:
        return jst


def _uuid2335(geometry, lab):
    """The uuid the serializer gives ``lab`` (``label/<index>/<net>``)."""
    from ..sch.uuids import deterministic_uuid
    i = next(k for k, x in enumerate(geometry.labels) if x is lab)
    return deterministic_uuid(f"label/{i}/{lab.net}")


def _ipll_attempt(geometry, lab, tip, exit_, jst, measure, base, diag, subject,
                  uuid=None):
    """SR-985 rung 1, one move: a leader ``tip``→``exit_`` with ``lab`` re-anchored at
    its end in pose ``jst``, final-frame gated. Kept iff the target count strictly
    drops and neither the legibility tier, the full lex, nor (SR-2335) the ink-frame
    count of ``label_struck_by_own_wire`` + ``power_glyph_on_label`` rises — both
    are invisible to the emit frame the rest is measured in, so they are priced
    on their own — and the moved label itself (``uuid``) is not struck: one already
    struck along its pin line, moved to a leader that strikes it instead, leaves
    the count flat but puts it out of the SR-2209 ship-time flip's reach. Returns the new baseline,
    or ``None`` with the label, its justify and the wires restored."""
    at_save, jst_save = lab.at, getattr(lab, "justify", "") or ""
    nw_save = len(geometry.wires)
    geometry.wires.append(WireSeg(a=tip, b=exit_, net=lab.net))
    lab.at = exit_
    lab.justify = jst
    try:
        got = measure()
    except Exception:
        got = None
    bt, bg, bf, bs = base[:4]
    if (got is None or not (got[1] < bg) or got[0] > bt or got[2] > bf
            or got[3] > bs or (uuid is not None and uuid in got[4])):
        lab.at, lab.justify = at_save, jst_save
        del geometry.wires[nw_save:]
        if diag is not None:
            g9, f9, s9 = (None, None, None) if got is None else got[1:4]
            diag.record(component="interior_pin_labels", subject=subject,
                        decision="reverted", rule="interior_leader_guard",
                        rationale=f"label '{lab.net}' leader (justify "
                                  f"{jst or 'left'!r}) did not hold the frame "
                                  f"(target {bg}→{g9}, full lex {bf}→{f9}, "
                                  f"ink {bs}→{s9})")
        return None
    if diag is not None:
        diag.record(component="interior_pin_labels", subject=subject,
                    decision="re-anchored", rule="interior_leader",
                    rationale=f"label '{lab.net}' -> leader end {exit_} "
                              f"(justify {jst or 'left'!r}); target {bg}→"
                              f"{got[1]}, full lex {bf}→{got[2]}, ink "
                              f"{bs}→{got[3]}")
    return got

"""SR-1855 — the wires a spec ``draw`` pose drew, held against the wires that ship.

A pose that CLAIMS a net wired every member pin of it; those segments are the
author's drawing. Layer 1 then ran its wire passes over the whole sheet without
knowing that, and rerouted them with nothing in any record to say so ("about 12
of its specified wires were silently redrawn … only survived because the
router's version looked similar"). Measured on the SR-1852 bench's afe4ch
layouts: 22 of 127 posed segments did not ship as drawn — 12 rerouted for
legibility (this module's subject), 10 withdrawn at Layer 2 (SR-1856).

Two halves:

* :func:`snapshot` runs right after the wire stage and stores the claimed nets
  and their posed segments on the ``Geometry`` (``posed_nets`` /
  ``posed_wires``). The legibility passes — ``resolve_wire_crossings`` and
  ``resolve_pin_text_grazes`` — read ``posed_nets`` and leave those nets alone.
* :func:`report` runs on the FINAL frame, after every pass, and records each
  posed net whose drawn segments are no longer covered by a same-net wire.
  What is left to find are the passes that fix a LETHAL (a posed run through a
  body or across a foreign pin, a rake on a pin stub): those still reroute —
  the alternative is a sheet the strict gates refuse — and are now named.

Reports, never repairs. No ``draw`` chain ⇒ empty snapshot ⇒ no records.
"""
from __future__ import annotations

_TOL = 1e-3


def snapshot(geometry, engaged, template_wires) -> None:
    """Record the nets user poses claimed and the segments they drew."""
    nets = frozenset(n for e in engaged if e.get("template") == "user_pose"
                     for n in e.get("owns_nets", ()))
    # SR-1857: a net a pose drew PART of and labelled. Its wires are the author's
    # just the same, and the pins they reach are connected by them — the per-pin
    # label stage must not name those a second time.
    # SR-3138: so is a bypass cap's pad ``fb_divider`` seated on its pin's wire.
    pins = frozenset((str(r), str(p)) for e in engaged
                     if e.get("template") in ("user_pose", "fb_divider")
                     for r, p in e.get("wired_pins", ()))
    geometry.posed_wired_pins = pins
    nets |= frozenset(n for e in engaged if e.get("template") == "user_pose"
                      for n in e.get("partial_nets", ()))
    # SR-3000: and the nets of a motif that reserved its drawing's room.
    # Not a pose: they are protected, not reported as the author's drawing.
    geometry.posed_nets = nets | frozenset(
        n for e in engaged if e.get("reserved") for n in e.get("owns_nets", ()))
    geometry.posed_wires = tuple(
        ((w.a[0], w.a[1]), (w.b[0], w.b[1]), w.net) for w in template_wires
        if w.net in nets and (w.a[0], w.a[1]) != (w.b[0], w.b[1]))


def _covered(seg, wires) -> bool:
    """Is posed ``seg`` still drawn — lying entirely on same-net wires (a pass
    may merge or split collinear segments without changing the drawing)?"""
    (ax, ay), (bx, by), net = seg
    horiz = abs(ay - by) < _TOL
    if not horiz and abs(ax - bx) > _TOL:
        return False
    lo, hi = (min(ax, bx), max(ax, bx)) if horiz else (min(ay, by), max(ay, by))
    spans = []
    for w in wires:
        if w.net != net:
            continue
        (px, py), (qx, qy) = w.a, w.b
        if horiz and abs(py - ay) < _TOL and abs(qy - ay) < _TOL:
            spans.append((min(px, qx), max(px, qx)))
        elif not horiz and abs(px - ax) < _TOL and abs(qx - ax) < _TOL:
            spans.append((min(py, qy), max(py, qy)))
    reach = lo
    for s, e in sorted(spans):
        if s > reach + _TOL:
            break
        reach = max(reach, e)
    return reach >= hi - _TOL


def rewritten(geometry) -> dict[str, list]:
    """``{net: [posed segments no longer drawn]}`` on the current geometry."""
    lost: dict[str, list] = {}
    for seg in getattr(geometry, "posed_wires", ()):
        if not _covered(seg, geometry.wires):
            lost.setdefault(seg[2], []).append(seg)
    return lost


def report(geometry, diag) -> None:
    """One ``posed_wires`` record per posed net whose wires were rewritten: the
    ``draw[i]`` that claimed it, the lost segments, and the repair pass's reason.
    Its own component, so a ``draw[i]``'s last ``user_pose`` record stays its
    decision (the "last record wins" readers — the draw corpus, the SR-1854 report)."""
    if diag is None:
        return
    lost = rewritten(geometry)
    if not lost:
        return
    owner: dict[str, str] = {}
    for r in diag.records:
        if r.component == "user_pose" and r.decision == "posed":
            for net in (r.features or {}).get("claimed", ()):
                owner[net] = r.subject
    why = getattr(geometry, "posed_dirty", {})
    for net in sorted(lost):
        segs = lost[net]
        diag.record(
            component="posed_wires", subject=net,
            decision="rewritten", rule="posed_wire_rewritten",
            rationale=f"{owner.get(net, 'a pose')} drew net {net}; {len(segs)} of "
                      f"its wire segment(s) were redrawn by a repair pass: "
                      f"{why.get(net) or 'a later pass rerouted it'}",
            features={"net": net, "draw": owner.get(net), "why": why.get(net, ""),
                      "segments": [[list(a), list(b)] for a, b, _n in segs]})

"""SR-3431 — a recognised motif's own wiring is not priced as length or sprawl.

The user's decision on SR-3431, after the SR-3281 blind human ballot (36 of 36 pairs
went to the drawing that wires the crystal and its load caps at the OSC pins,
the judge took the shorter, less cluttered side on 5 of them): *"Longer wires
are fine so long as motifs are used and understandable to a human reader."*

So the selection cost does not charge a recognised motif for the wires it draws
in its standard form:

* ``objective.wire_quality`` (routed length + bends) leaves out every segment on
  a net a motif drew (``Geometry.motif_nets``);
* the cluster-frame sprawl rule ``cross_cluster_wire`` — a drawn wire whose ends
  sit in two cluster frames — does not fire on a motif-drawn wire. That rule
  charges only DRAWN wires, so a motif that seats a part of another layout group
  beside its anchor and wires it was priced HARD (+20 honest area) where the same
  parts scattered on net labels were free. The classifier's twin of the rule
  (``wire_label.classify_net``) already skips motif nets.

Nothing else is exempt. Every LETHAL, every wire-through-pin / -body / -glyph
kind, ``critical_attach_far`` and the floors judge motif wiring exactly as
before: a motif that strikes a foreign pin is still wrong.

``sch.cross_cluster.MOTIF_AWARE`` is the A/B switch (``False`` = the pre-SR-3431 pricing).
"""
from __future__ import annotations

from ..sch import cross_cluster as _cc


def motif_nets(engaged, template_wires=(), circuit=None) -> frozenset:
    """The nets the engaged Layer-2 motifs drew: every ``owns_nets`` and
    ``partial_nets`` of the ``RunResult.layer2["engaged"]`` entries (a spec
    ``draw`` pose included — the author drew it), plus the names a motif's own
    wires carry that are not spec nets at all — the oscillator draws its runs
    on a per-chip placeholder (``XTAL:U1``) rather than on ``XTAL1``/``XTAL2``.

    A template wire on an ordinary spec net the motif does not own (a decap's
    VCC tie) does not make that net a motif net: the router draws the rest of
    it, and those wires are priced as before."""
    nets = {str(n) for e in engaged or ()
            for k in ("owns_nets", "partial_nets") for n in (e.get(k) or ())}
    spec_nets = {str(n.name) for n in getattr(circuit, "nets", ()) or ()}
    nets |= {str(w.net) for w in template_wires or () if str(w.net) not in spec_nets}
    return frozenset(nets)


def exempt_nets(geometry) -> frozenset:
    """``geometry.motif_nets`` when the switch is on, else the empty set."""
    if not _cc.MOTIF_AWARE:
        return frozenset()
    return frozenset(getattr(geometry, "motif_nets", ()) or ())


def motif_segments(geometry, offset=(0.0, 0.0)) -> tuple:
    """The wires a motif drew, for a scorer reading the serialized sheet.

    ``offset`` is the ``(dx, dy)`` the serializer moved the sheet by (its
    ``frame_out["translation"]``). The segments are in the geometry's own frame,
    and ``on_motif_drawing`` matches within 0.02 mm, so a scorer reading a
    centred sheet must pass the centring shift or no motif wire matches (SR-3453)."""
    dx, dy = offset
    segs = _cc.motif_drawing_segments(geometry)
    if not (dx or dy):
        return segs
    return tuple(((ax + dx, ay + dy), (bx + dx, by + dy))
                 for (ax, ay), (bx, by) in segs)

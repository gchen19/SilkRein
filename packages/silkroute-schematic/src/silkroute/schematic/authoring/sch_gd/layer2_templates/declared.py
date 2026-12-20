"""#406 — inside the Layer-2 pass, a declared cluster motif outranks recognition.

A spec's ``clusters`` block may declare ``"motif"`` on a cluster (#365). For a motif in
:data:`STEERABLE`, :func:`refuses` is the one hook :func:`.primitive.apply_templates`
calls: an emission of ANOTHER recognizer that would place one of the cluster's parts is
dropped before it is merged, so the declared motif keeps its parts whatever the
registration order or the retraction rules would otherwise do.

What is never refused:

* the declared motif itself — on the declared ``anchor`` when one is given;
* the neutral motifs of :mod:`..motif_audit` (``decoupler``, ``bypass_rail``,
  ``user_pose``): a decoupler on an op-amp stage's bypass cap is support, not a rival
  (the Stage-1 check counts it so), and a ``draw`` pose is the author's own instruction.

The declared motif's matches are its own ``detect``'s — nothing here re-implements a
recognizer, so the declared path and the recognized path cannot disagree about what the
motif is. When the spec declares nothing steerable, :func:`refuses` returns ``False``
without looking further, so every other build is byte-identical.

The parts a lever owns outside this pass (``comb``, ``coupled_mirror``, the
connector-IC compaction …) are not this module's business: the final build is checked
(``sch_gd/declared_motif_steer.py``) and the lever is dropped there.
"""
from __future__ import annotations

from ..motif_audit import _NEUTRAL_MOTIFS

#: Motifs a declaration steers today (each has a fixture test in
#: ``tests/test_declared_motif_steer_406.py``). Any other registered motif is refused
#: at the start of the build with ``motif_not_applicable`` /
#: ``precondition: "declaration_supported"`` — never a silent no-op.
STEERABLE = frozenset({
    "decoupler",
    "ferrite_bead_pi",
    "lc_output_filter",
    "opamp_integrator",
    "opamp_inverting",
    "opamp_mfb",
    "opamp_noninverting",
    "por_rc",
    "rc_highpass",
    "rc_lowpass",
})


def real_ref(ref) -> str:
    """``U1#u2`` (a per-unit placement alias, SR-1038) -> ``U1``."""
    return str(ref).split("#", 1)[0]


def steered(circuit) -> list:
    """The clusters of ``circuit`` whose declared motif is steerable, in spec order."""
    return [c for c in getattr(circuit, "clusters", ()) or ()
            if getattr(c, "motif", None) in STEERABLE]


def owns_declared(cluster, motif: str, anchor_ref) -> bool:
    """Whether an engagement of ``motif`` on ``anchor_ref`` is the cluster's own."""
    return motif == cluster.motif and (cluster.anchor is None
                                       or real_ref(anchor_ref) == cluster.anchor)


def refuses(prim, m, local, ctx, diag=None) -> bool:
    """``True`` when ``prim``'s emission ``local`` for match ``m`` would place a part of a
    steered cluster that declares a different motif (or the same motif on another
    anchor). Records the refusal on ``diag``."""
    clusters = steered(getattr(ctx, "circuit", None))
    if not clusters or prim.name in _NEUTRAL_MOTIFS:
        return False
    # What the engagement report will say it owns (``owns_refs`` is ``placed_parts``).
    placed = {real_ref(r) for r in getattr(local, "placed_parts", {}) or {}}
    for c in clusters:
        hit = sorted(placed & set(c.parts))
        if not hit or owns_declared(c, prim.name, m.anchor.ref):
            continue
        if diag is not None:
            diag.record(component="declared_motif", subject=f"{prim.name}:{m.anchor.ref}",
                        decision="declined", rule="declared_motif_outranks",
                        rationale=(f"cluster {c.name!r} declares {c.motif!r}; "
                                   f"{prim.name} would place {hit}"),
                        features={"cluster": c.name, "motif": c.motif, "parts": hit})
        return True
    return False

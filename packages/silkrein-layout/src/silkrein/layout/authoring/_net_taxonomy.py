"""Signal-net taxonomy for the build entrypoint's net-class assignment.

The topology classifier (:func:`circuit_to_netgraph.derive_circuit_layout_rules`)
already buckets nets by their *power* character — Ground / Power /
HighCurrent_Power / Current_<w> (ampacity) / DiffPair — and leaves everything
else implicitly on ``Default``. That makes the width assignment effectively
**binary** for the non-power nets: a precision LDO's high-impedance SET/feedback
net, an I2C pull-up net, and an ordinary control line all collapse onto the one
``Default`` class with no way to tell them apart.

This module adds the *signal-side* of the taxonomy: the residual named nets
(those the power classifier left on ``Default``, and which a recipe didn't widen)
are grouped into an explicit, thin ``Signal`` class. Width stays at the fab
default (thin is correct for control / pull-up / high-impedance signals — none
carry bulk current), so routing geometry is unchanged; the value is a NAMED
bucket the autorouter and a fuller policy can hang per-class rules on, instead of
an anonymous catch-all.

What this is NOT (the honest boundary): it does **not** split signals into
``control`` / ``pullup`` / ``sensitive``. That split needs a per-net role the
spec/recipe does not carry today — see :data:`FULLER_TAXONOMY_NOTE`. We implement
only the schema-free safe subset (power-vs-default by current/role, plus this
explicit ``Signal`` bucket) and report the rest.
"""
from __future__ import annotations

from typing import Optional

# A thin, named class for control / pull-up / general signal nets. Track width is
# filled from the fab default at call time (thin); only the NAME + a mild
# priority distinguish it from ``Default`` so it never widens a signal.
SIGNAL_CLASS_NAME = "Signal"
SIGNAL_CLASS_PRIORITY = 20

FULLER_TAXONOMY_NOTE = (
    "A fuller signal taxonomy (control vs pull-up vs sensitive/high-impedance) "
    "needs a per-net role the spec/recipe does not carry. Candidate: a NetSpec "
    "field (e.g. `net_class_hint: \"sensitive\"|\"pullup\"|\"control\"`) or a "
    "recipe-level mapping from companion role to net class (the binder already "
    "knows SET/ILIM nets are `resistor`/`decouple` companions and that a net is a "
    "keepout victim — that context lives in the bound recipe, not in this "
    "board-only net-settings pass). Until such a field exists, sensitive and "
    "pull-up nets correctly route THIN (default), same as ordinary signals — the "
    "distinction would only change clearance/keepout policy, not width."
)


def signal_net_patterns(
    circuit,
    *,
    assigned: set[str],
    width_overrides: Optional[dict] = None,
) -> list[str]:
    """Names of the residual SIGNAL nets that should join the ``Signal`` class.

    A net qualifies when it is named, is NOT already assigned to a power-side
    class (``assigned`` = the patterns the power classifier emitted), is NOT
    widened by a recipe (``width_overrides``), and the topology annotator does
    not tag it as ground/power (those keep their plane-grade widths even if the
    classifier didn't write an explicit pattern). Diff pairs are left to their
    controlled-impedance class. Deterministic (spec order). Lazy-imports the
    analysis stack so the no-board path never pays for numpy.
    """
    widened = set(width_overrides or {})
    skip = set(assigned) | widened
    from silkrein.analysis.analysis.annotate import legacy_emit_annotate
    from silkrein.analysis.authoring.circuit_to_netgraph import circuit_to_netgraph
    graph = circuit_to_netgraph(circuit)
    legacy_emit_annotate(graph)
    out: list[str] = []
    seen: set[str] = set()
    for net in circuit.nets:
        name = getattr(net, "name", None)
        if not name or name in skip or name in seen:
            continue
        tags = graph.net_tags.get(name)
        # Leave power/ground/unnamed to their own handling; only bucket genuine
        # signal nets (everything the power classifier would have left default).
        if tags is not None and tags.kind in ("ground", "power", "unnamed"):
            continue
        if tags is not None and tags.signal_class == "diff_pair":
            continue
        seen.add(name)
        out.append(name)
    return out

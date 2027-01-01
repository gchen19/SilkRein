"""Power-flow anchors for board placement (SR-1015, lane F of epic SR-1009).

[Tsou et al., "Modern Automatic PCB Placement with Complex Constraints" (DAC
'24 / TCAD '25)](https://dl.acm.org/doi/10.1145/3649329.3663495) stage 2 is
*force-directed global placement guided by anchor points extracted from the
power circuit flow*. This module is the "extracted from the power circuit
flow" half: it turns a bare :class:`~kicad_mcp.authoring.pcb_writer.CircuitSpec`
into a per-part **flow rank** in ``[0, 1]`` — 0 at the input rail, 1 at the
output rail — with **no recipe, no datasheet figure and no hand reference**
read. That is the whole point of the lane: the ``datasheet_ref`` figure-anchor
path supplies the same which-end-is-upstream structure to exactly 1 of the 29
library recipes (and SR-1011 measured it firing on **0**, because ``intent_ref``
preempts it), while the circuit itself carries the information on every board.

Why not ``analysis.power_tree.build_power_tree``
------------------------------------------------
The obvious source is the existing power-tree extractor — and it does **not**
work on this path. Measured on the 21 hand-authored corpus specs (2026-08-23):

* ``build_power_tree`` keys everything off ``graph.pin_function(ref, pin)``,
  and an authored spec has no pin-function metadata at all
  (:func:`~kicad_mcp.authoring.circuit_to_netgraph.circuit_to_netgraph` writes
  ``pinfunction=None`` by construction — see its module docstring). On **0 of
  21** corpus boards does any detected regulator carry a single ``power_in`` /
  ``power_out`` pin, so no rail ever gets a ``source_component`` and on **21 of
  21** boards *every* power rail is reported as a top-level source.
* Its ``REGULATOR_VALUE_PATTERNS`` value regex also misses the corpus's own
  parts: ``LMR33630`` (``LM\\d{3,}`` needs digits straight after ``LM``),
  ``TPS59124`` (only TPS2/6/7/22/25 are listed), ``ADP5052`` (``AP\\d{4,}``).
  **11 of 21** corpus boards detect **0** regulators at all.

So the tree it returns on an authored spec is degenerate — "all rails are
sources, no regulators" — and carries no ordering. This module therefore
derives the flow from the two things an authored spec *does* carry: net
**names** (classified with the same, already-tested vocabulary
:mod:`kicad_mcp.analysis.annotate` uses) and net **topology**.

The derivation
--------------
1. Split net names into **source** rails (upstream: ``VIN`` / ``PVIN`` /
   ``VBUS`` / ``VBAT`` / ``IN`` / ``VDD`` / ``VCC`` …) and **sink** rails
   (downstream: ``VOUT`` / ``OUT`` / ``SYS`` / ``CHG`` and the numeric rails
   ``3V3`` / ``1V8`` / ``+5V`` …). Source patterns are tiered: a board that
   names a *primary* input (``VIN``-family) does not also treat its internal
   bias rail (``VCC`` / ``VDD``) as an input, so an ``LMR33630``'s ``VCC``
   bypass cap is not dragged to the board's input edge.
2. Walk the part↔net bipartite graph, **excluding ground** (a global return
   net makes every part one hop from every other part, which would flatten the
   ranking to a constant).
3. ``rank(part) = d_src / (d_src + d_snk)`` where ``d_*`` is the hop distance
   to the nearest source / sink rail. Input-side parts land near 0, output-side
   parts near 1, the IC in between.

If either endpoint set is empty the flow is **undefined** and
:func:`power_flow` reports ``ok=False`` with an empty ``rank`` — callers must
fall back to their historical ordering, so a board with no derivable flow is
byte-identical rather than reordered on a guess.
"""
from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field

from silkrein.analysis.analysis.rail_names import classify_net, is_about_a_rail

# --- rail-role vocabulary --------------------------------------------------
# Deliberately matched against the RAW net name (not only against nets that
# ``classify_net`` calls "power"): the corpus's real flow endpoints include
# ``PVIN1`` (adp5052), ``IN1`` / ``OUT`` (tps25810) and ``SYS`` (bq25622), all
# of which ``classify_net`` files under "signal" because its power regex is a
# prefix test tuned for net *classes*, not for flow direction.

#: Primary board input rails — where power ENTERS the board.
_SOURCE_PRIMARY_RE = re.compile(
    r"^\+?(P?A?VIN\w*|VIN|V\d+IN\w*|VBUS\w*|VBAT\w*|BAT|BATT|VSUP\w*|VDC|"
    r"IN\d*|VSRC)$",
    re.IGNORECASE)
#: Fallback input rails — a generic supply pin, used ONLY when the board names
#: no primary input (an MCU/LDO fed straight from ``VDD``/``VCC``).
_SOURCE_FALLBACK_RE = re.compile(r"^\+?(A?VDD\w*|A?VCC\w*|VPP|VDDIO\w*)$",
                                 re.IGNORECASE)
#: Board output rails — where power LEAVES the stage.
_SINK_RE = re.compile(
    r"^\+?(V?OUT\d*\w*|VO\d+|VSYS\w*|SYS|CHG|\d+(?:\.\d+)?V\d*(?:_\w+)?)$",
    re.IGNORECASE)


def _bare(name: str) -> str:
    """Net name with any hierarchical sheet prefix stripped (as ``annotate``)."""
    return (name or "").upper().rsplit("/", 1)[-1]


def classify_rail_role(name: str) -> str:
    """``"source"`` | ``"sink"`` | ``"other"`` for one net name.

    Sink wins ties: ``VSYS`` on a charger is the regulated system rail (an
    output), not the board input, and ``VOUT`` never reads as an input. A signal
    about a rail (``VBUS_EN``, ``5V_FB``) is no end of the flow (#853).
    """
    b = _bare(name)
    if not b or is_about_a_rail(b):
        return "other"
    if _SINK_RE.match(b):
        return "sink"
    if _SOURCE_PRIMARY_RE.match(b) or _SOURCE_FALLBACK_RE.match(b):
        return "source"
    return "other"


@dataclass(frozen=True)
class PowerFlow:
    """A circuit's derived power-flow ordering.

    ``rank`` maps part ref → ``[0, 1]`` (0 = at the input rail, 1 = at the
    output rail). ``ok`` is False when no flow could be derived, in which case
    ``rank`` is empty and callers must keep their historical ordering.
    """
    ok: bool
    rank: dict[str, float] = field(default_factory=dict)
    source_rails: tuple[str, ...] = ()
    sink_rails: tuple[str, ...] = ()
    reason: str = ""

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "source_rails": list(self.source_rails),
            "sink_rails": list(self.sink_rails),
            "n_ranked": len(self.rank),
            "rank": {r: round(v, 4) for r, v in sorted(self.rank.items())},
            "reason": self.reason,
        }


def _endpoints(net_names: list[str]) -> tuple[list[str], list[str]]:
    """Split net names into (source rails, sink rails). Primary-input names
    suppress the generic ``VDD``/``VCC`` fallback so an internal bias rail is
    not mistaken for the board's input."""
    sinks = [n for n in net_names if _SINK_RE.match(_bare(n))]
    sink_set = set(sinks)
    primary = [n for n in net_names
               if n not in sink_set and _SOURCE_PRIMARY_RE.match(_bare(n))]
    if primary:
        return primary, sinks
    fallback = [n for n in net_names
                if n not in sink_set and _SOURCE_FALLBACK_RE.match(_bare(n))]
    return fallback, sinks


def _hop_distances(adj_part: dict, adj_net: dict, seeds: list[str]) -> dict[str, int]:
    """BFS over the part↔net bipartite graph from a set of NET seeds.
    Returns ``{part_ref: hops}`` (a part directly on a seed net is 1)."""
    dist: dict[str, int] = {}
    seen_nets = set(seeds)
    q: deque = deque((n, 0) for n in seeds if n in adj_net)
    while q:
        net, d = q.popleft()
        for ref in adj_net.get(net, ()):
            if ref in dist:
                continue
            dist[ref] = d + 1
            for nxt in adj_part.get(ref, ()):
                if nxt not in seen_nets:
                    seen_nets.add(nxt)
                    q.append((nxt, d + 1))
    return dist


def power_flow(circuit) -> PowerFlow:
    """Derive the per-part power-flow rank for ``circuit``.

    Pure and deterministic; reads only ``circuit.parts`` / ``circuit.nets``.
    """
    nets = list(getattr(circuit, "nets", None) or ())
    parts = [p.ref for p in (getattr(circuit, "parts", None) or ())]
    if not nets or not parts:
        return PowerFlow(False, reason="circuit has no nets or no parts")

    # Bipartite adjacency, GROUND EXCLUDED (a global return net would put every
    # part one hop from every other and flatten the ranking).
    adj_part: dict[str, set[str]] = {r: set() for r in parts}
    adj_net: dict[str, set[str]] = {}
    named: list[str] = []
    for net in nets:
        name = getattr(net, "name", "") or ""
        if not name or classify_net(name) == "ground":
            continue
        named.append(name)
        bucket = adj_net.setdefault(name, set())
        for (ref, _pad) in net.nodes:
            if ref in adj_part:
                bucket.add(ref)
                adj_part[ref].add(name)

    src_rails, snk_rails = _endpoints(named)
    if not src_rails or not snk_rails:
        missing = "source" if not src_rails else "sink"
        return PowerFlow(False, source_rails=tuple(sorted(src_rails)),
                         sink_rails=tuple(sorted(snk_rails)),
                         reason=f"no {missing} rail name in this circuit")

    d_src = _hop_distances(adj_part, adj_net, sorted(src_rails))
    d_snk = _hop_distances(adj_part, adj_net, sorted(snk_rails))
    if not d_src or not d_snk:
        return PowerFlow(False, source_rails=tuple(sorted(src_rails)),
                         sink_rails=tuple(sorted(snk_rails)),
                         reason="flow endpoints reach no part")

    # Unreachable ⇒ one past the deepest finite hop, so an off-path part sits
    # at the far end of the axis it IS attached to rather than at a fake 0.5.
    far = max([*d_src.values(), *d_snk.values()]) + 2
    rank: dict[str, float] = {}
    for ref in parts:
        a, b = d_src.get(ref, far), d_snk.get(ref, far)
        rank[ref] = 0.5 if (a + b) == 0 else a / float(a + b)
    return PowerFlow(True, rank=rank, source_rails=tuple(sorted(src_rails)),
                     sink_rails=tuple(sorted(snk_rails)),
                     reason="derived from net names + topology")


def power_flow_rank(circuit) -> dict[str, float]:
    """Convenience: :func:`power_flow`'s ``rank`` (empty when undefined)."""
    return power_flow(circuit).rank

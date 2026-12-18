"""Boot-sequence derivation and verification (algorithm F, Phase 13c).

Uses the populated ``CausalityGraph`` to:

  1. **Derive** a topological boot order — which nodes can come up in parallel,
     and in what order. If the graph has critical cycles, boot order is
     undefined and we report that.

  2. **Verify** a user-proposed sequence — the agent claims a timeline, we
     walk it and flag any step whose prerequisites haven't come up yet.

  3. **Render** either as a mermaid ``sequenceDiagram`` for humans.

The boot sequence is a structured JSON of steps, each containing the set of
"things that come alive" in that step. A step's nodes all share the same
topological level in the causality DAG.
"""
from __future__ import annotations

from typing import Any, Optional

import networkx as nx
from silkroute.analysis.analysis.graph import CausalityGraph, NetGraph

# Pseudo-nodes in the causality graph (EXT_SOURCE etc.) that aren't real
# components or rails — filtered out of user-facing output by default.
_PSEUDO_NODES = {"EXT_SOURCE", "HW_PULL", "RAIL"}


def derive_boot_sequence(
    graph: NetGraph,
    causality: CausalityGraph,
    include_pseudo: bool = False,
) -> dict:
    """Topologically sort the causality graph into a boot timeline.

    Returns::

      {
        "ok":        True | False,
        "steps":     [{"step": n, "nodes": [...], "events": [...]}, ...],
        "cycles":    [list of cycles that had to be broken, if any],
        "reason":    str if not ok,
      }
    """
    g = causality.graph

    # Detect cycles. If there are SCCs >1, we need to break them to topo-sort.
    sccs = [set(c) for c in nx.strongly_connected_components(g) if len(c) > 1]
    cycles_info: list[dict] = []

    if sccs:
        # Try to break each SCC by removing back-edges. For now, we just note
        # the cycle and bail — a boot sequence through a cycle needs human
        # intervention (a pull-up, a wake-up signal, etc.) to identify the
        # real entry point.
        cycles_info = [
            {"members": sorted(c), "size": len(c)} for c in sccs
        ]
        return {
            "ok": False,
            "reason": (
                "Causality graph contains cycles — boot sequence is undefined "
                "until each cycle has a designated entry point resolved "
                "(see check_power_cycles output)."
            ),
            "cycles": cycles_info,
            "steps": [],
        }

    # Nice, acyclic. Group nodes by topological generation.
    generations = list(nx.topological_generations(g))

    steps: list[dict] = []
    for level, gen in enumerate(generations):
        visible_nodes = sorted(n for n in gen if include_pseudo or n not in _PSEUDO_NODES)
        if not visible_nodes:
            continue
        events = _describe_events_for_step(graph, causality, visible_nodes, prior_levels=steps)
        steps.append({
            "step": len(steps) + 1,
            "nodes": visible_nodes,
            "events": events,
        })

    return {"ok": True, "steps": steps, "cycles": cycles_info}


def _describe_events_for_step(
    graph: NetGraph,
    causality: CausalityGraph,
    step_nodes: list[str],
    prior_levels: list[dict],
) -> list[dict]:
    """Produce human-readable event records for one step."""
    events: list[dict] = []
    g = causality.graph
    for n in step_nodes:
        # Incoming edges tell us *why* this node is alive at this step.
        incoming = list(g.in_edges(n, data=True))
        if not incoming:
            if n in graph.components:
                events.append({"node": n, "kind": "component_power_on_passive",
                               "description": f"{n} comes up (no dependencies)"})
            elif n in graph.nets:
                events.append({"node": n, "kind": "rail_external",
                               "description": f"{n} available as external supply"})
            else:
                events.append({"node": n, "kind": "pseudo", "description": n})
            continue
        # Summarize causes
        causes = []
        for src, _, data in incoming:
            kind = data.get("kind", "")
            if src in _PSEUDO_NODES:
                causes.append({"via": kind, "from": "external"})
            else:
                causes.append({"via": kind, "from": src})
        if n in graph.components:
            description = f"{n} powers on / enabled"
        elif n in graph.nets:
            description = f"{n} rail becomes available"
        else:
            description = f"{n} activates"
        events.append({"node": n, "kind": "activation", "description": description,
                       "causes": causes})
    return events


def verify_boot_sequence(
    graph: NetGraph,
    causality: CausalityGraph,
    proposed: list[dict],
    allow_partial: bool = False,
) -> dict:
    """Check a user-supplied sequence against the causality DAG.

    Each item in ``proposed`` must be ``{"step": int, "nodes": [name, ...]}``.
    A node can come up in step N only if *every* upstream dependency (power,
    derive, enable, external) is either in a step < N or external.

    The proposal must also COVER the DAG (#258): every non-pseudo causality
    node has to be placed, and every placed name has to be a causality node.
    An omitted node is listed under ``coverage.missing`` and an unknown name
    (typo, invented rail) under ``coverage.unknown``; either makes ``ok``
    false, and so does an empty proposal.

    ``allow_partial=True`` is the explicit opt-in for checking only a prefix
    of the boot: omitted nodes no longer fail ``ok``, but the result says
    ``partial: true`` and ``complete: false`` and still lists every omitted
    node. Unknown names, an empty proposal and out-of-order or absent
    prerequisites of a placed node fail ``ok`` in both modes, so a partial
    proposal must be closed upstream.

    Returns::

      {
        "ok":         True | False,
        "complete":   True if every required node is placed,
        "partial":    allow_partial,
        "coverage":   {"required", "placed", "missing": [...],
                       "unknown": [...]},
        "violations": [{"step", "node", "reason", "missing_prereqs": [...]}, ...],
        "warnings":   [...],
      }
    """
    g = causality.graph
    node_step: dict[str, int] = {}
    violations: list[dict] = []
    warnings: list[dict] = []

    # Index the proposed sequence.
    for entry in proposed:
        step = entry["step"]
        for n in entry.get("nodes", []):
            if n in node_step:
                warnings.append({
                    "node": n,
                    "reason": f"appears in multiple steps ({node_step[n]} and {step})",
                })
            node_step[n] = step

    unknown: list[dict] = []
    # Check each proposed node against its graph prerequisites.
    for n, step in node_step.items():
        if n not in g.nodes:
            unknown.append({"step": step, "node": n})
            violations.append({
                "step": step, "node": n,
                "reason": ("unknown node: not present in the causality graph "
                           "(misspelled, or not a rail/part the tree derives)"),
                "missing_prereqs": [],
            })
            continue
        missing_prereqs = _missing_prereqs(g, n, step, node_step)
        if missing_prereqs:
            violations.append({
                "step": step, "node": n,
                "reason": "prerequisites not satisfied",
                "missing_prereqs": missing_prereqs,
            })

    # Nodes required by the DAG that the proposed sequence omits entirely.
    required = {n for n in g.nodes if n not in _PSEUDO_NODES}
    missing_nodes = sorted(required - set(node_step))
    placed = len(required & set(node_step))
    complete = not missing_nodes
    if missing_nodes and not allow_partial:
        violations.extend(
            {"node": n, "reason": ("omitted: present in the causality graph "
                                   "but not in the proposed sequence"),
             "missing_prereqs": []}
            for n in missing_nodes)
    elif missing_nodes:
        warnings.append({
            "reason": (f"partial check (allow_partial=True): {placed} of "
                       f"{len(required)} required nodes placed; the "
                       f"{len(missing_nodes)} omitted were NOT verified"),
            "missing": missing_nodes,
        })
    if not node_step:
        violations.append({
            "node": None, "reason": "empty proposed sequence: nothing was checked",
            "missing_prereqs": [],
        })

    return {
        "ok": not violations,
        "complete": complete,
        "partial": bool(allow_partial),
        "coverage": {
            "required": len(required),
            "placed": placed,
            "missing": missing_nodes,
            "unknown": unknown,
        },
        "violations": violations,
        "warnings": warnings,
    }


def _missing_prereqs(g: nx.DiGraph, n: str, step: int,
                     node_step: dict[str, int]) -> list[dict]:
    """Prerequisites of ``n`` that are absent or not strictly earlier."""
    missing: list[dict] = []
    for pred in g.predecessors(n):
        if pred in _PSEUDO_NODES:
            continue
        pred_step = node_step.get(pred)
        if pred_step is None:
            missing.append({"prerequisite": pred, "reason": "not in proposed sequence"})
        elif pred_step >= step:
            missing.append({"prerequisite": pred, "reason": f"placed in step {pred_step} but must precede step {step}"})
    return missing


def render_sequence_mermaid(
    sequence: dict,
    causality: Optional[CausalityGraph] = None,
    compact: bool = True,
) -> str:
    """Render a derived boot sequence as a mermaid ``sequenceDiagram``.

    ``compact=True`` collapses each topological level into a single labeled
    note with parallel messages. ``compact=False`` emits one message per edge.
    """
    if not sequence.get("ok"):
        return f"%% Boot sequence undefined: {sequence.get('reason', 'unknown')}"

    lines = ["sequenceDiagram"]
    participants: dict[str, None] = {}
    for step in sequence["steps"]:
        for n in step["nodes"]:
            participants.setdefault(n, None)

    # Add "External" participant if any step has external-supplied nodes.
    has_external = any(
        any(e.get("kind") in ("rail_external", "component_power_on_passive") for e in step["events"])
        for step in sequence["steps"]
    )
    if has_external:
        lines.append("  participant EXT as External supply")

    for n in participants:
        label = n.replace('"', "'")
        lines.append(f'  participant {_sanitize(n)} as {label}')

    # Emit per-step notes + messages.
    for step in sequence["steps"]:
        label = f"Step {step['step']}"
        nodes_str = ", ".join(step["nodes"])
        lines.append(f'  Note over {_sanitize(step["nodes"][0])}: {label}: {nodes_str}')
        for event in step["events"]:
            for cause in event.get("causes", []):
                src = cause["from"]
                kind = cause.get("via", "")
                src_id = "EXT" if src == "external" else _sanitize(src)
                tgt_id = _sanitize(event["node"])
                arrow = "-->>" if kind == "derive" else "->>"
                lines.append(f"  {src_id}{arrow}{tgt_id}: {kind}")

    return "\n".join(lines)


def _sanitize(name: str) -> str:
    import re
    return re.sub(r"[^A-Za-z0-9_]", "_", name)

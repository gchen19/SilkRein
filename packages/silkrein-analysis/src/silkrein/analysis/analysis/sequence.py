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
from silkrein.analysis.analysis.graph import CausalityGraph, NetGraph
from silkrein.analysis.analysis.held_pins import (
    boot_blockers,
    boot_conditions,
    open_question,
)

# Pseudo-nodes in the causality graph (EXT_SOURCE etc.) that aren't real
# components or rails — filtered out of user-facing output by default.
_PSEUDO_NODES = {"EXT_SOURCE", "HW_PULL", "RAIL"}


def _graph_cycles(g: nx.DiGraph) -> list[dict]:
    """Every dependency cycle, one row per strongly connected component (a node
    that depends on itself is a cycle of one)."""
    return [{"members": sorted(c), "size": len(c)}
            for c in nx.strongly_connected_components(g)
            if len(c) > 1 or any(g.has_edge(n, n) for n in c)]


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
        "blocked_by": [enable / reset pins held inactive with no driver],
        "undecided": [held pins whose active level is not known],
        "waits_for_driver": [pins held inactive until something moves them],
        "reason":    str if not ok,
      }

    A pin in ``blocked_by`` keeps its part off, so there is no order: ``ok`` is
    false and ``steps`` empty, as for a cycle. The order takes the pins in
    ``undecided`` and ``waits_for_driver`` for granted.
    """
    g = causality.graph
    blocked = boot_blockers(causality)
    pins = {"blocked_by": blocked, **boot_conditions(causality)}

    # Detect cycles. If there are any, we need to break them to topo-sort.
    cycles_info = _graph_cycles(g)

    if cycles_info:
        # Try to break each SCC by removing back-edges. For now, we just note
        # the cycle and bail — a boot sequence through a cycle needs human
        # intervention (a pull-up, a wake-up signal, etc.) to identify the
        # real entry point.
        return {
            "ok": False,
            "reason": (
                "Causality graph contains cycles — boot sequence is undefined "
                "until each cycle has a designated entry point resolved "
                "(see check_power_cycles output)."
            ),
            "cycles": cycles_info,
            "steps": [],
            **pins,
        }
    if blocked:
        return {
            "ok": False,
            "reason": "No boot order: " + "; ".join(b["reason"] for b in blocked),
            "cycles": [],
            "steps": [],
            **pins,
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

    return {"ok": True, "steps": steps, "cycles": cycles_info, **pins}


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


def _violation(node: Any, reason: str, **extra: Any) -> dict:
    return {"node": node, "reason": reason, "missing_prereqs": [], **extra}


def _index_proposal(proposed: Any) -> tuple[dict[str, int], list[dict]]:
    """``({node: step}, violations)`` of a proposed sequence (#276).

    An entry that cannot be read (no integer ``step``, no list of names) is a
    violation naming its index, never an exception, and places nothing. A node
    listed more than once is a violation naming every step; its FIRST listing
    is the one the order check uses, so a wrong early placement still shows.
    """
    if not isinstance(proposed, (list, tuple)):
        return {}, [_violation(None, "malformed proposal: expected a list of "
                                     '{"step": int, "nodes": [...]} entries, got '
                                     f"{type(proposed).__name__}")]
    listed: dict[str, list[int]] = {}
    problems: list[dict] = []
    for i, entry in enumerate(proposed):
        if not isinstance(entry, dict):
            problems.append(_violation(
                None, f"malformed entry {i}: expected an object, got {type(entry).__name__}",
                entry=i))
            continue
        step, nodes = entry.get("step"), entry.get("nodes")
        why = []
        if "step" not in entry:
            why.append("no 'step' key")
        elif isinstance(step, bool) or not isinstance(step, int):
            why.append(f"'step' must be an integer, got {step!r}")
        if not isinstance(nodes, (list, tuple)) or not all(isinstance(n, str) for n in nodes):
            why.append("'nodes' must be a list of names")
        if why:
            problems.append(_violation(
                None, f"malformed entry {i}: {'; '.join(why)} (its nodes were not placed)",
                entry=i, step=step))
            continue
        for n in nodes:
            listed.setdefault(n, []).append(step)
    problems.extend(
        _violation(n, f"listed {len(steps)} times (steps {steps}): a node comes up once",
                   step=steps[0], steps=steps)
        for n, steps in listed.items() if len(steps) > 1)
    return {n: steps[0] for n, steps in listed.items()}, problems


def _schematic_kind(graph: NetGraph, name: str) -> str | None:
    """``"component"`` / ``"net"`` when the schematic has ``name``, else None.
    A net also matches without its hierarchical sheet prefix."""
    if name in graph.components:
        return "component"
    if name in graph.nets or any(net.rsplit("/", 1)[-1] == name for net in graph.nets):
        return "net"
    return None


def verify_boot_sequence(
    graph: NetGraph,
    causality: CausalityGraph,
    proposed: list[dict],
    allow_partial: bool = False,
) -> dict:
    """Check a user-supplied sequence against the causality DAG.

    Each item in ``proposed`` must be ``{"step": int, "nodes": [name, ...]}``.
    A node can come up in step N only if *every* upstream dependency (power,
    derive, enable, external) is either in a step < N or external. An entry
    that does not have that shape, and a node listed twice, is a violation
    (#276); nothing about the proposal's shape raises.

    The proposal must also COVER the DAG (#258): every non-pseudo causality
    node has to be placed, and every placed name has to be a causality node.
    An omitted node is listed under ``coverage.missing``. A placed name the
    graph does not have is under ``coverage.unknown`` when the schematic does
    not have it either (a typo, an invented rail), and under
    ``coverage.unknown_to_graph`` when the schematic has a part or net of that
    name (#276): then the gap is in the derived tree, or the part takes no
    part in power-up. All of these make ``ok`` false, and so does an empty
    proposal. Pseudo-nodes (``EXT_SOURCE`` …) are accepted, listed under
    ``coverage.pseudo`` and not counted in ``placed``; their step is not
    checked.

    On a cyclic graph no order is valid: ``ok`` is false, ``cycles`` names the
    members as ``derive_boot_sequence`` does, and each cycle is a violation.
    So is an enable or reset pin held inactive with no driver: its part never
    starts, whatever the order.

    ``allow_partial=True`` is the explicit opt-in for checking only a prefix
    of the boot: omitted nodes no longer fail ``ok``, but the result says
    ``partial: true`` and ``complete: false`` and still lists every omitted
    node. Everything else fails ``ok`` in both modes, so a partial proposal
    must be closed upstream.

    Returns::

      {
        "ok":         True | False,
        "complete":   True if every required node is placed,
        "partial":    allow_partial,
        "coverage":   {"required", "placed", "missing": [...],
                       "unknown": [...], "unknown_to_graph": [...],
                       "pseudo": [...]},
        "cycles":     [{"members": [...], "size"}, ...],
        "violations": [{"step", "node", "reason", "missing_prereqs": [...]}, ...],
        "warnings":   [...],
      }
    """
    g = causality.graph
    node_step, violations = _index_proposal(proposed)
    warnings: list[dict] = []
    cycles = _graph_cycles(g)
    violations.extend(
        _violation(None, "the causality graph is cyclic, so no boot order satisfies it: "
                   + ", ".join(c["members"])
                   + " depend on each other (see check_power_cycles)", cycle=c["members"])
        for c in cycles)
    violations.extend(_violation(b["ref"], "never starts, so no boot order satisfies it: "
                                 + b["reason"], pin=b["pin"]) for b in boot_blockers(causality))
    conditions = boot_conditions(causality)
    if said := open_question(conditions["undecided"], conditions["waits_for_driver"]):
        warnings.append({"reason": said, **conditions})

    unknown: list[dict] = []
    unknown_to_graph: list[dict] = []
    # Check each proposed node against its graph prerequisites.
    for n, step in node_step.items():
        if n in g.nodes:
            missing_prereqs = _missing_prereqs(g, n, step, node_step)
            if missing_prereqs:
                violations.append({
                    "step": step, "node": n,
                    "reason": "prerequisites not satisfied",
                    "missing_prereqs": missing_prereqs,
                })
            continue
        kind = _schematic_kind(graph, n)
        if kind is None:
            unknown.append({"step": step, "node": n})
            reason = ("unknown node: not present in the causality graph, and the "
                      "schematic has no part or net of that name (misspelled?)")
        else:
            hint = (f"the schematic has a {kind} {n!r}, but the derived power/enable tree "
                    "has no node for it: either it takes no part in power-up (remove it), "
                    "or the derivation missed it (analyze_power_tree shows what was "
                    "recognised)")
            unknown_to_graph.append({"step": step, "node": n, "kind": kind, "hint": hint})
            reason = f"unknown to the causality graph: {hint}"
        violations.append(_violation(n, reason, step=step))

    # Nodes required by the DAG that the proposed sequence omits entirely.
    required = {n for n in g.nodes if n not in _PSEUDO_NODES}
    pseudo = sorted(n for n in node_step if n in _PSEUDO_NODES and n in g.nodes)
    missing_nodes = sorted(required - set(node_step))
    placed = len(required & set(node_step))
    if pseudo:
        warnings.append({
            "reason": (f"{', '.join(pseudo)}: external pseudo-node(s), not counted in "
                       "coverage and their step was NOT checked"),
            "pseudo": pseudo,
        })
    if missing_nodes and not allow_partial:
        violations.extend(
            _violation(n, "omitted: present in the causality graph "
                          "but not in the proposed sequence")
            for n in missing_nodes)
    elif missing_nodes:
        warnings.append({
            "reason": (f"partial check (allow_partial=True): {placed} of "
                       f"{len(required)} required nodes placed; the "
                       f"{len(missing_nodes)} omitted were NOT verified"),
            "missing": missing_nodes,
        })
    if not node_step:
        violations.append(_violation(None, "empty proposed sequence: nothing was checked"))
    elif not placed and not (unknown or unknown_to_graph):
        violations.append(_violation(
            None, "only pseudo-nodes proposed: nothing was checked"))

    return {
        "ok": not violations,
        "complete": not missing_nodes,
        "partial": bool(allow_partial),
        "coverage": {
            "required": len(required),
            "placed": placed,
            "missing": missing_nodes,
            "unknown": unknown,
            "unknown_to_graph": unknown_to_graph,
            "pseudo": pseudo,
        },
        "cycles": cycles,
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

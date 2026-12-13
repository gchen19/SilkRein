"""Rail sequencing (SR-100): declared order to topology, and its verifier.

Split out of :mod:`power_synthesis` (SR-1667); re-exported there.
"""
from __future__ import annotations

from silkroute.analysis.analysis.graph import CausalityGraph, NetGraph
from silkroute.analysis.analysis.sequence import derive_boot_sequence, verify_boot_sequence
from silkroute.authoring.authoring.power_synth_describe import (
    _design_to_describe,
)
from silkroute.authoring.authoring.power_synth_spec import (
    parse_supply_spec,
)

# ---------------------------------------------------------------------------
# Rail sequencing (SR-100, final slice): declared order → topological schedule
# ---------------------------------------------------------------------------

def _topo_steps(nodes: list[str], edge_pairs: list[tuple[str, str]],
                ) -> tuple[list[list[str]], list[str]]:
    """Deterministic Kahn layering of ``nodes`` under precedence edges.

    Step k holds every node whose last-satisfied prerequisite sits in step
    k-1 (topological generations). The tiebreak is deterministic: nodes
    within a step are sorted by name. Returns ``(steps, cycle_members)``
    where ``cycle_members`` is the union of dependency cycles (residual
    nodes after stripping acyclic tails) — empty iff the graph is a DAG.
    """
    succ: dict[str, set[str]] = {n: set() for n in nodes}
    indeg: dict[str, int] = {n: 0 for n in nodes}
    for f, t in edge_pairs:
        if t not in succ[f]:
            succ[f].add(t)
            indeg[t] += 1
    steps: list[list[str]] = []
    assigned: set[str] = set()
    frontier = sorted(n for n in nodes if indeg[n] == 0)
    while frontier:
        steps.append(frontier)
        assigned.update(frontier)
        ready: set[str] = set()
        for n in frontier:
            for m in succ[n]:
                indeg[m] -= 1
                if indeg[m] == 0:
                    ready.add(m)
        frontier = sorted(ready)
    residual = set(nodes) - assigned
    changed = True
    while changed:  # strip acyclic tails downstream of the cycles
        changed = False
        for n in list(residual):
            if not (succ[n] & residual):
                residual.discard(n)
                changed = True
    return steps, sorted(residual)


def _chain_stages(design: dict, rail_name: str) -> list[dict]:
    """The regulator chain (in stage order, pre → final) feeding one rail."""
    return [r for r in design["regulators"] if r["for_rail"] == rail_name]


def synthesize_rail_sequencing(design: dict, parts: list) -> dict:
    """Synthesize the power-up / power-down rail order from declared needs.

    ``design`` is a :func:`synthesize_power_tree` result (needs ``rails``,
    ``regulators``, ``source``); ``parts`` the same part list it was built
    from — each part's ``supply_spec.sequencing`` declares orderings between
    that part's *own* rails ("core before IO", "AVDD after DVDD"). A part
    that declares nothing contributes nothing — requirements are never
    invented; with zero declared constraints the order is a single step and
    ``trivial=True``.

    Declared constraints are mapped onto the derived rails and topologically
    layered (:func:`_topo_steps`, deterministic tiebreak). Verdicts are
    explicit, never forced:

    * a constraint whose two part rails merged into one derived rail →
      ``conflicts[kind=constraint_within_merged_rail]`` naming the declarer;
    * contradictory constraints → ``power_up.cycle_members`` + the offending
      constraint records, ``steps`` empty;
    * a min-delay chain that already exceeds a declared ``max_delay_ms`` →
      ``conflicts[kind=max_delay_unsatisfiable]``.

    Power-down is derived from each constraint's declared ``power_down``
    policy (``reverse`` default / ``same`` / ``none``); no down-timing is
    modeled (never declared, never invented).

    Every rail ordered into step ≥ 2 carries an ``enable_chain`` descriptor
    — gate the EN of the rail's *first* regulator stage on the power-good of
    its prerequisite rail(s) (primary = the step-(k-1) prerequisite).
    Descriptor-level only, like the bias network started: no EN/PG nets are
    emitted. Rails that cannot be gated are flagged honestly
    (``requires_load_switch`` for direct source rails, passive note for bias
    dividers) and warned about when constraints order them.
    """
    rails_by_name: dict[str, dict] = {}
    rail_by_member: dict[tuple[str, str], str] = {}
    for rail in design["rails"]:
        rails_by_name[rail["name"]] = rail
        for m in rail["members"]:
            rail_by_member[(m["ref"], m["rail"])] = rail["name"]
    nodes = sorted(rails_by_name)
    src_name = design["source"]["name"]

    warnings: list[str] = []
    conflicts: list[dict] = []
    constraints: list[dict] = []

    # --- declared constraints, mapped onto derived rails ---
    for p in parts:
        ref = str(p["ref"])
        spec = parse_supply_spec(p.get("supply_spec"))
        for req in spec.sequencing:
            f = rail_by_member[(ref, req.first)]
            t = rail_by_member[(ref, req.then)]
            record = {
                "kind": "declared",
                "first_rail": f,
                "then_rail": t,
                "declared_by": ref,
                "part_rails": {"first": req.first, "then": req.then},
                "min_delay_ms": req.min_delay_ms,
                "max_delay_ms": req.max_delay_ms,
                "power_down": req.power_down,
                "note": req.note,
                "rationale": (
                    f"{ref} declares {req.first} before {req.then}"
                    + (f" ({req.note})" if req.note else "")
                    + f" → derived rail {f} before {t}"),
            }
            if f == t:
                conflicts.append({
                    "kind": "constraint_within_merged_rail",
                    "constraint": record,
                    "detail": (
                        f"{ref} requires {req.first} before {req.then}, but "
                        f"both map to the same derived rail {f!r} — the "
                        "requirement is unsatisfiable on a merged rail. "
                        "Split the rails (separate windows or noise domains) "
                        "rather than forcing an order."),
                })
                continue
            constraints.append(record)

    # --- structural edges: a passive bias divider follows its parent rail ---
    for rail in design["rails"]:
        bn = rail.get("bias_network")
        parent = bn["parent_rail"] if bn else None
        if parent and parent in rails_by_name and parent != rail["name"]:
            constraints.append({
                "kind": "structural",
                "first_rail": parent,
                "then_rail": rail["name"],
                "declared_by": None,
                "part_rails": None,
                "min_delay_ms": None,
                "max_delay_ms": None,
                "power_down": "none",
                "note": "",
                "rationale": (
                    f"bias rail {rail['name']} is a passive divider off "
                    f"{parent} — the parent must be up first (structural, "
                    "not declared)"),
            })

    declared = [c for c in constraints if c["kind"] == "declared"]
    trivial = not declared and not conflicts

    # --- power-up order ---
    up_edges = [(c["first_rail"], c["then_rail"]) for c in constraints]
    up_steps, up_cycle = _topo_steps(nodes, up_edges)
    up_cycle_set = set(up_cycle)
    up_offending = [
        c for c in constraints
        if c["first_rail"] in up_cycle_set and c["then_rail"] in up_cycle_set]
    step_of: dict[str, int] = {}
    for k, group in enumerate(up_steps, start=1):
        for n in group:
            step_of[n] = k

    power_up: dict = {
        "ok": not up_cycle,
        "steps": [],
        "cycle_members": up_cycle,
        "offending_constraints": up_offending,
    }
    if up_cycle:
        power_up["reason"] = (
            "declared sequencing constraints are cyclic over rails "
            f"{up_cycle} — no power-up order satisfies them; the offending "
            "constraints are listed (never forced)")
        conflicts.append({
            "kind": "cycle",
            "direction": "power_up",
            "members": up_cycle,
            "constraints": up_offending,
            "detail": power_up["reason"],
        })
    else:
        # Minimum bring-up timeline: t_min of step k is the latest declared
        # min-delay landing in k, chained through earlier steps.
        t_min: list[float] = []
        for k, group in enumerate(up_steps, start=1):
            t = t_min[k - 2] if k >= 2 else 0.0
            for c in constraints:
                if c["min_delay_ms"] and step_of[c["then_rail"]] == k:
                    t = max(t, t_min[step_of[c["first_rail"]] - 1]
                            + c["min_delay_ms"])
            t_min.append(t)
        power_up["steps"] = [
            {"step": k, "rails": group, "t_min_ms": round(t_min[k - 1], 6)}
            for k, group in enumerate(up_steps, start=1)]
        for c in constraints:
            if c["max_delay_ms"] is None:
                continue
            dt = (t_min[step_of[c["then_rail"]] - 1]
                  - t_min[step_of[c["first_rail"]] - 1])
            if dt > c["max_delay_ms"] + 1e-9:
                conflicts.append({
                    "kind": "max_delay_unsatisfiable",
                    "constraint": c,
                    "detail": (
                        f"the minimum schedule already places "
                        f"{c['then_rail']} {dt:g} ms after {c['first_rail']} "
                        f"(chained min delays), beyond the declared "
                        f"max_delay_ms {c['max_delay_ms']:g} — no schedule "
                        "satisfies this; relax a min_delay or the max_delay"),
                })
            else:
                warnings.append(
                    f"{c['declared_by']} max_delay_ms "
                    f"{c['max_delay_ms']:g} ({c['first_rail']} → "
                    f"{c['then_rail']}) is descriptor-level: an EN daisy "
                    "chain orders rails but does not bound the delay — "
                    "enforce it at bring-up (supervisor delay budget)")

    # --- power-down order (per-constraint declared policy) ---
    down_edges: list[tuple[str, str]] = []
    down_edge_src: list[dict] = []
    for c in declared:
        if c["power_down"] == "reverse":
            down_edges.append((c["then_rail"], c["first_rail"]))
            down_edge_src.append(c)
        elif c["power_down"] == "same":
            down_edges.append((c["first_rail"], c["then_rail"]))
            down_edge_src.append(c)
    down_steps, down_cycle = _topo_steps(nodes, down_edges)
    down_cycle_set = set(down_cycle)
    down_offending = [
        c for (f, t), c in zip(down_edges, down_edge_src)
        if f in down_cycle_set and t in down_cycle_set]
    power_down: dict = {
        "ok": not down_cycle,
        "steps": [],
        "cycle_members": down_cycle,
        "offending_constraints": down_offending,
        "policy": ("per-constraint declared power_down policy "
                   "(reverse|same|none, default reverse); down-timing is "
                   "not modeled — no part declared it"),
    }
    if down_cycle:
        power_down["reason"] = (
            "power-down policies are contradictory over rails "
            f"{down_cycle} — no power-down order satisfies them")
        conflicts.append({
            "kind": "cycle",
            "direction": "power_down",
            "members": down_cycle,
            "constraints": down_offending,
            "detail": power_down["reason"],
        })
    else:
        power_down["steps"] = [
            {"step": k, "rails": group}
            for k, group in enumerate(down_steps, start=1)]

    # --- enable-chain descriptors (rail N's EN ← rail N-1's power-good) ---
    preds: dict[str, list[dict]] = {}
    for c in constraints:
        preds.setdefault(c["then_rail"], []).append(c)
    enable_chain: list[dict] = []
    if not up_cycle:
        for k, group in enumerate(up_steps, start=1):
            if k == 1:
                continue
            for name in group:
                rail = rails_by_name[name]
                stages = _chain_stages(design, name)
                notes: list[str] = []
                controllable = bool(stages)
                en_target = None
                requires_load_switch = False
                if stages:
                    first_stage = stages[0]
                    en_target = {
                        "ref": first_stage["ref"],
                        "value": first_stage["value"],
                        "kind": first_stage["kind"],
                    }
                elif rail.get("topology") == "bias_divider":
                    notes.append(
                        "passive bias divider — it follows its parent rail "
                        "and cannot be enable-gated")
                elif rail["direct"]:
                    requires_load_switch = True
                    notes.append(
                        f"direct rail {name} is the source net itself — "
                        f"delaying it to step {k} requires a load switch "
                        "(descriptor only; not emitted)")
                else:
                    notes.append("rail has no regulator stage to gate")

                pred_rails = sorted({c["first_rail"]
                                     for c in preds.get(name, [])})
                primary = sorted(pred_rails,
                                 key=lambda r: (-step_of[r], r))[0]
                pg_sources: list[dict] = []
                for pr in pred_rails:
                    pr_stages = _chain_stages(design, pr)
                    final = [s for s in pr_stages if s["output_rail"] == pr]
                    entry: dict = {
                        "rail": pr,
                        "step": step_of[pr],
                        "pg_from": ({"ref": final[-1]["ref"],
                                     "value": final[-1]["value"]}
                                    if final else None),
                    }
                    if not final:
                        entry["note"] = (
                            f"{pr} has no regulator to provide a power-good "
                            f"— use a voltage supervisor on {pr}")
                    pg_sources.append(entry)
                if len(pred_rails) > 1:
                    notes.append(
                        "multiple prerequisite rails: a single EN pin needs "
                        "their power-goods combined (open-drain PG wire-AND "
                        "or a supervisor)")
                min_delays = [c["min_delay_ms"] for c in preds.get(name, [])
                              if c["min_delay_ms"]]
                if min_delays and controllable:
                    notes.append(
                        f"declared min delay up to {max(min_delays):g} ms: "
                        "a PG→EN daisy gives order, not timing — add an EN "
                        "RC or a supervisor delay")
                if not controllable:
                    warnings.append(
                        f"rail {name} is ordered at step {k} by declared "
                        "constraints but is not enable-controllable"
                        + (" without a load switch" if requires_load_switch
                           else " (passive)")
                        + " — the EN chain cannot enforce this order")
                enable_chain.append({
                    "rail": name,
                    "step": k,
                    "controllable": controllable,
                    "en_target": en_target,
                    "pg_primary": primary,
                    "pg_sources": pg_sources,
                    "requires_load_switch": requires_load_switch,
                    "notes": notes,
                    "rationale": (
                        f"step {k} rail {name}: drive EN of "
                        f"{en_target['ref']} ({en_target['kind']}) from the "
                        f"power-good of {primary}" if controllable else
                        f"step {k} rail {name} is not enable-controllable"),
                })

    rationale: list[str] = []
    if trivial:
        rationale.append(
            "no part declared sequencing requirements — power-up order is "
            "unconstrained (all rails in one step); trivial=True")
    else:
        rationale.append(
            f"{len(declared)} declared constraint(s) from "
            f"{len({c['declared_by'] for c in declared})} part(s) ordered "
            f"{len(nodes)} rail(s) into {len(up_steps)} power-up step(s)")
        if src_name in step_of and step_of.get(src_name, 1) > 1:
            rationale.append(
                f"the source rail {src_name} itself was ordered after step "
                "1 — see requires_load_switch in enable_chain")

    return {
        "ok": not conflicts,
        "trivial": trivial,
        "rails": nodes,
        "constraints": constraints,
        "conflicts": conflicts,
        "power_up": power_up,
        "power_down": power_down,
        "enable_chain": enable_chain,
        "warnings": warnings,
        "rationale": rationale,
    }


def verify_rail_sequencing(design: dict) -> dict:
    """Round-trip oracle for the synthesized rail sequencing.

    Realizes the design + its ``sequencing`` result as the analysis side's
    ``CausalityGraph`` — power/derive edges from the synthesized tree, plus
    one ``enable`` edge per enable-chain PG source (the descriptor made
    real) — then:

    1. re-derives the boot timeline with ``analysis/sequence.
       derive_boot_sequence`` and checks every enforceable constraint's
       rails land in strictly increasing timeline steps;
    2. expands the synthesized step order into a fine-grained proposed
       sequence (regulator → intermediate rail → final rail per chain,
       consumers last) and has ``verify_boot_sequence`` check it against
       the causality DAG — zero violations, zero warnings is the bar.

    Constraints whose ``then`` rail is not enable-controllable (direct
    source rail, passive bias divider) cannot be realized by an EN chain and
    are reported in ``skipped_constraints`` — the honesty flag, not a pass.
    """
    seq = design.get("sequencing")
    if not seq:
        raise ValueError(
            "design carries no 'sequencing' — run synthesize_rail_sequencing "
            "(or synthesize_power_tree) first")
    if not seq["ok"]:
        return {
            "ok": False, "skipped": True,
            "reason": ("sequencing is infeasible (conflicts/cycles) — "
                       "nothing to verify"),
        }

    src = design["source"]["name"]
    describe, _, _ = _design_to_describe(design)
    graph = NetGraph.from_describe(describe)
    causality = CausalityGraph()
    causality.add_external_entry("EXT_SOURCE", src)
    for reg in design["regulators"]:
        causality.add_power_edge(reg["input_rail"], reg["ref"])
        causality.add_derive_edge(reg["ref"], reg["output_rail"])
    for rail in design["rails"]:
        bn = rail.get("bias_network")
        if bn and bn["parent_rail"] != rail["name"]:
            causality.add_derive_edge(bn["parent_rail"], rail["name"])
        for m in rail["members"]:
            causality.add_power_edge(rail["name"], m["ref"])
    controllable = {ec["rail"] for ec in seq["enable_chain"]
                    if ec["controllable"]}
    for ec in seq["enable_chain"]:
        if not ec["controllable"]:
            continue
        for pg in ec["pg_sources"]:
            causality.add_enable_edge(
                pg["rail"], ec["en_target"]["ref"],
                via_net=f"{pg['rail']}_PG")

    derived = derive_boot_sequence(graph, causality)
    analysis_ok = bool(derived["ok"])
    step_of: dict[str, int] = {
        n: s["step"] for s in derived["steps"] for n in s["nodes"]}

    checks: list[dict] = []
    skipped: list[dict] = []
    for c in seq["constraints"]:
        enforceable = (c["kind"] == "structural"
                       or c["then_rail"] in controllable)
        if not enforceable:
            skipped.append({
                "constraint": c,
                "reason": ("then-rail is not enable-controllable — the "
                           "order cannot be realized by an EN chain (see "
                           "synthesis warnings)"),
            })
            continue
        fs = step_of.get(c["first_rail"])
        ts = step_of.get(c["then_rail"])
        checks.append({
            "first_rail": c["first_rail"], "then_rail": c["then_rail"],
            "declared_by": c["declared_by"],
            "first_step": fs, "then_step": ts,
            "ok": fs is not None and ts is not None and fs < ts,
        })

    # Fine-grained proposed sequence: per synthesized step, first-stage
    # regulators → intermediate rails → later stages → the rails; all
    # consumers once every rail is up.
    proposed: list[dict] = [{"step": 1, "nodes": [src]}]
    counter = 1
    for step in seq["power_up"]["steps"]:
        stage_a: list[str] = []
        pre_rails: list[str] = []
        stage_c: list[str] = []
        rails_d: list[str] = []
        for name in step["rails"]:
            stages = _chain_stages(design, name)
            if stages:
                stage_a.append(stages[0]["ref"])
                pre_rails.extend(s["output_rail"] for s in stages[:-1])
                stage_c.extend(s["ref"] for s in stages[1:])
            if name != src:
                rails_d.append(name)
        for sub in (sorted(stage_a), sorted(pre_rails), sorted(stage_c),
                    sorted(rails_d)):
            if sub:
                counter += 1
                proposed.append({"step": counter, "nodes": sub})
    consumers = sorted({m["ref"] for r in design["rails"]
                        for m in r["members"]})
    if consumers:
        counter += 1
        proposed.append({"step": counter, "nodes": consumers})
    check = verify_boot_sequence(graph, causality, proposed)

    ok = (analysis_ok
          and all(c["ok"] for c in checks)
          and bool(check["ok"])
          and not check["warnings"])
    return {
        "ok": ok,
        "analysis": {
            "ok": analysis_ok,
            "cycles": derived.get("cycles", []),
            "steps": [{"step": s["step"], "nodes": s["nodes"]}
                      for s in derived["steps"]],
        },
        "constraint_step_checks": checks,
        "skipped_constraints": skipped,
        "proposed_check": {
            "ok": bool(check["ok"]),
            "violations": check["violations"],
            "warnings": check["warnings"],
        },
    }

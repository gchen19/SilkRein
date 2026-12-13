"""Filter-motif recognizer + filter-aware placement lever (SR-94).

PR SR-150 shipped the synthesized fixture corpus (:mod:`.filter_fixtures`), the
placement-metric contract (:mod:`.filter_metrics`, FM1-FM4) and a generic-placer
baseline — but **no recognizer** (nothing that looks at a ``circuit_spec`` and
says "this is a Sallen-Key") and **no lever** (nothing that steers the placer
toward the filter-favourable arrangement the metrics reward). This module owns
both, reusing the metric module's role-inference so the recognizer and the
grader agree on what an op-amp input pin / a reactive part is.

Two entry points
================

:func:`recognize_filter` — pure classification, no KiCad. Given a filter
``circuit_spec`` it returns the **topology class** (matching
:data:`.filter_fixtures.TOPOLOGY_CLASSES`: ``rc`` | ``passive_lc`` |
``sallen_key`` | ``mfb``) plus supporting evidence and a best-effort band
guess. The discriminators:

* **active vs passive** — an active fixture carries an op-amp: a part whose
  ``spice.pins`` map names an ``in+`` and an ``in-`` role
  (:func:`._opamp_parts`). Passive fixtures have none.
* **passive → rc vs passive_lc** — a ``passive_lc`` ladder has at least one
  inductor (``Device:L``); a first-order ``rc`` has only R + C.
* **active → sallen_key vs mfb** — a **Sallen-Key** op-amp is non-inverting:
  the signal enters the *positive* input, so ``in+`` sits on a signal net. An
  **MFB** (multiple-feedback) op-amp is inverting: ``in+`` is tied to ground
  and the signal enters through the feedback network at ``in-``. So *any*
  op-amp with a signal-net ``in+`` ⇒ Sallen-Key; all ``in+`` on GND ⇒ MFB.

:func:`filter_considerations_plan` — the passive/active placement lever. It
emits a :class:`.considerations_objective.ConsiderationsPlan` (the same shape
``build_considerations_plan`` produces from a datasheet recipe) directly from
the filter netlist, so it can ride into ``board_placer`` via
``BoardPlacerConfig(refine_objective="considerations", considerations_plan=…)``
with no bound recipe. The rules it emits, each mapped onto an existing
considerations metric so the in-memory surrogate scorer grades them unchanged:

* ``loop_min`` (:class:`._LoopRule`) — one quad per reactive **section** pair
  (L↔C / C↔C sharing a signal node, mirroring FM1's pair rule). The quad's two
  legs are the shared-node leg and the far-side (GND / adjacent-node) leg, so
  the loop scorer's area proxy is exactly the FM1 loop polygon — minimising it
  tightens the reactive loop.
* ``path_short`` (:class:`._PathRule`) — one net-group per signal net touching
  ≥2 parts, so each ladder node's span stays tight (keeps the chain compact).
* ``isolation`` (:class:`._IsolationRule`) — input-port pads vs output pads,
  rewarding separation (FM3 ``io_min`` up, coupling down).
* ``node_min`` (:class:`._NodeRule`, active only) — the op-amp summing/input
  net anchored at its op-amp input pad, tightening the high-impedance node
  (FM4 budget down).

The lever is deliberately recipe-free and IC-agnostic (``ic_ref`` is a label
only; the considerations refine path never dereferences it), so it applies to
passive ladders that have no IC at all.
"""

from __future__ import annotations

from typing import Optional

from silkroute.authoring.authoring import filter_metrics as fm

__all__ = ["recognize_filter", "filter_considerations_plan"]


# --- role inference (reuses filter_metrics) ----------------------------------


def _opamp_parts(spec: dict) -> list[tuple[str, dict[str, str]]]:
    """``[(ref, {role: net})]`` for every part whose ``spice.pins`` names both
    an ``in+`` and an ``in-`` — i.e. an op-amp. Roles map to the net each pin
    sits on (via the spec netlist), reusing the same parse
    :func:`filter_metrics._opamp_input_nets` uses."""
    part_pads = fm._part_pads(spec)
    out: list[tuple[str, dict[str, str]]] = []
    for part in spec.get("parts", []):
        pins = (part.get("spice") or {}).get("pins")
        if not pins:
            continue
        ref = part["ref"]
        role_net: dict[str, str] = {}
        for tok in str(pins).split():
            pad, _, role = tok.partition("=")
            net = part_pads.get(ref, {}).get(pad)
            if role and net is not None:
                role_net[role] = net
        if "in+" in role_net and "in-" in role_net:
            out.append((ref, role_net))
    return out


def _band_guess(spec: dict, has_inductor: bool) -> Optional[str]:
    """Best-effort low/high/bandpass guess from the input-port element (passive)
    or the reactive mix (active). Heuristic — NOT part of the tested class."""
    nets = fm._net_nodes(spec)
    symbol_of = {p["ref"]: p.get("symbol") for p in spec.get("parts", [])}
    try:
        in_net = fm._input_port_net(nets)
    except ValueError:
        return None
    # The first ladder/series node past a source resistor: passive terminated
    # ladders enter through SRC→RS→IN, so probe IN for the first reactive part.
    probe = "IN" if in_net == "SRC" and "IN" in nets else in_net
    part_pads = fm._part_pads(spec)

    def _is_series(ref: str, pad: str) -> bool:
        """A reactive part is a series (in-line) element on the probe node iff
        its OTHER pad is on a signal net; a shunt element returns to ground."""
        for p, net in part_pads.get(ref, {}).items():
            if p != pad and fm._is_signal(net):
                return True
        return False

    series_syms = {symbol_of.get(r) for r, p in nets.get(probe, [])
                   if symbol_of.get(r) in fm._REACTIVE_SYMBOLS and _is_series(r, p)}
    if has_inductor:
        # Series-L ⇒ lowpass, series-C ⇒ highpass, both series types ⇒ bandpass.
        if "Device:L" in series_syms and "Device:C" in series_syms:
            return "bandpass"
        if "Device:L" in series_syms:
            return "lowpass"
        if "Device:C" in series_syms:
            return "highpass"
        return None
    # RC first-order: series-C ⇒ HP, else (series-R + shunt-C) ⇒ LP.
    if "Device:C" in series_syms:
        return "highpass"
    return "lowpass"


# --- recognizer --------------------------------------------------------------


def recognize_filter(spec: dict) -> dict:
    """Classify a filter ``circuit_spec`` into a topology class.

    Returns ``{"class", "active", "n_opamps", "has_inductor", "band",
    "evidence"}`` where ``class`` ∈ ``{"rc", "passive_lc", "sallen_key",
    "mfb"}`` — the target of :data:`.filter_fixtures.TOPOLOGY_CLASSES`.
    Deterministic; no KiCad, no board.
    """
    symbol_of = {p["ref"]: p.get("symbol") for p in spec.get("parts", [])}
    has_inductor = any(s == "Device:L" for s in symbol_of.values())
    opamps = _opamp_parts(spec)

    evidence: dict = {}
    if opamps:
        inplus = {ref: rn.get("in+") for ref, rn in opamps}
        signal_inplus = {ref: net for ref, net in inplus.items()
                         if net is not None and fm._is_signal(net)}
        evidence["opamp_in+"] = inplus
        if signal_inplus:
            cls = "sallen_key"
            evidence["signal_in+"] = signal_inplus
        else:
            cls = "mfb"
            evidence["all_in+_grounded"] = True
    else:
        cls = "passive_lc" if has_inductor else "rc"
        evidence["reactive_counts"] = {
            "L": sum(1 for s in symbol_of.values() if s == "Device:L"),
            "C": sum(1 for s in symbol_of.values() if s == "Device:C"),
            "R": sum(1 for s in symbol_of.values() if s == "Device:R"),
        }

    return {
        "class": cls,
        "active": bool(opamps),
        "n_opamps": len(opamps),
        "has_inductor": has_inductor,
        "band": _band_guess(spec, has_inductor),
        "evidence": evidence,
    }


# --- placement lever ---------------------------------------------------------


def _reactive_loop_quads(spec: dict) -> list[tuple]:
    """FM1 section pairs as loop_min quads ``(shared_a, shared_b, far_b,
    (far_a,))`` — legs = shared-node leg + far-side leg (the FM1 loop
    polygon)."""
    symbol_of = {p["ref"]: p.get("symbol") for p in spec.get("parts", [])}
    reactive = {r for r, s in symbol_of.items() if s in fm._REACTIVE_SYMBOLS}
    part_pads = fm._part_pads(spec)
    quads: list[tuple] = []
    for net, nodes in fm._net_nodes(spec).items():
        if not fm._is_signal(net):
            continue
        rp = [(r, p) for r, p in nodes if r in reactive]
        for i in range(len(rp)):
            for j in range(i + 1, len(rp)):
                (ra, pa), (rb, pb) = rp[i], rp[j]
                if ra == rb:
                    continue
                if symbol_of[ra] == symbol_of[rb] == "Device:L":
                    continue  # L↔L is not a filter section (see FM1)
                if rb < ra:
                    (ra, pa), (rb, pb) = (rb, pb), (ra, pa)
                far_a = next((p for p in part_pads.get(ra, {}) if p != pa), None)
                far_b = next((p for p in part_pads.get(rb, {}) if p != pb), None)
                if far_a is None or far_b is None:
                    continue
                quads.append(((ra, pa), (rb, pb), (rb, far_b), ((ra, far_a),)))
    return quads


def _signal_net_groups(spec: dict) -> list[tuple]:
    """path_short net-groups: one ``((ref, [padkeys]), …)`` per signal net that
    touches ≥2 distinct parts."""
    groups: list[tuple] = []
    for net, nodes in fm._net_nodes(spec).items():
        if not fm._is_signal(net):
            continue
        by_ref: dict[str, list] = {}
        for r, p in nodes:
            by_ref.setdefault(r, []).append((r, p))
        if len(by_ref) >= 2:
            groups.append(tuple(by_ref.items()))
    return groups


def filter_considerations_plan(
    spec: dict,
    *,
    loop_weight: float = 1.5,
    path_weight: float = 1.0,
    isolation_weight: float = 1.0,
    node_weight: float = 1.0,
    isolation_good_mm: float = 15.0,
):
    """Build a :class:`.considerations_objective.ConsiderationsPlan` for a
    filter ``circuit_spec`` — the filter placement lever.

    Emits ``loop_min`` (reactive sections), ``path_short`` (signal nets),
    ``isolation`` (input↔output) and — for active fixtures — ``node_min``
    (op-amp input nets) rules, resolved to pad keys. Pass it to
    ``BoardPlacerConfig(refine=True, refine_objective="considerations",
    considerations_plan=[plan])``. Returns ``None`` if there is nothing to
    steer (no reactive pair, no multi-part net).

    ``isolation_weight`` is 1.0, not 0.75 (SR-2657). At 0.75 the lever's FM3
    promise (input/output separation not worse than the generic placement) only
    held on ``sk_lp_10k`` because its winning layout seated C1 on U1's SOIC-8
    body, which the old pad-only courtyard allowed. Once the courtyard covered
    the body, the legal optimum at 0.75 traded isolation for the node term
    (io_min 7.5 -> 1.7 mm against a generic 7.5). At 1.0 it keeps 13.9 mm and
    still cuts the summing-node budget (72.2 -> 27.7 mm)."""
    from silkroute.layout.authoring.pcb.considerations_objective import (
        ConsiderationsPlan, _IsolationRule, _LoopRule, _NodeRule, _PathRule,
    )

    nets = fm._net_nodes(spec)

    loops: list = []
    quads = _reactive_loop_quads(spec)
    if quads:
        loops.append(_LoopRule(weight=loop_weight, quads=tuple(quads),
                               l_max_nh=None, area_good=8.0, area_bad=40.0))

    paths: list = []
    groups = _signal_net_groups(spec)
    if groups:
        paths.append(_PathRule(weight=path_weight, nets=tuple(groups)))

    isolations: list = []
    try:
        in_net = fm._input_port_net(nets)
    except ValueError:
        in_net = None
    out_net = "OUT"
    if in_net is not None and in_net != out_net:
        sens = tuple(k for k in nets.get(in_net, []))
        noisy = tuple(k for k in nets.get(out_net, []))
        if sens and noisy:
            isolations.append(_IsolationRule(
                weight=isolation_weight, sensitive=sens, noisy=noisy,
                good_mm=isolation_good_mm))

    nodes: list = []
    for ref, role_net in _opamp_parts(spec):
        for role in ("in+", "in-"):
            net = role_net.get(role)
            if not net or not fm._is_signal(net):
                continue
            keys = list(nets.get(net, []))
            anchor = next((k for k in keys if k[0] == ref), None)
            others = tuple((r, k) for (r, p) in keys
                           for k in [(r, p)] if r != ref)
            if anchor is None or not others:
                continue
            nodes.append(_NodeRule(weight=node_weight, ic_anchor=anchor,
                                   others=others))

    plan = ConsiderationsPlan(
        ic_ref="_filter", loops=tuple(loops), decouples=(),
        isolations=tuple(isolations), paths=tuple(paths), nodes=tuple(nodes))
    return None if plan.is_empty() else plan

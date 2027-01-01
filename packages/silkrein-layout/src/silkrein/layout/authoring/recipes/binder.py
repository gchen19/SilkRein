"""Phase 17 D1 — bind a generic :class:`~.schema.LayoutRecipe` to a concrete
``CircuitSpec``.

The recipe is pin-function-keyed and board-agnostic; the binder resolves it
against *this* design's refs and nets using the already-tested classifier
(:func:`circuit_to_netgraph` + :func:`annotate`) and the bipartite-graph
connectivity queries (``net_of`` / ``nodes_on``). Output: a
:class:`BoundRecipe` of concrete ``(ref, net, ic_pin, …)`` tuples that the
Phase-17 D3 compiler fans out to the Phase-16 emitters.

**Net-role → net resolution is dual** (this is the scope doc's open decision,
decided here):

1. *pin_map (authoritative).* ``net_of(ic, recipe.pin_map[role])`` — robust on a
   board that names nets arbitrarily, as long as the pin numbers are transcribed
   correctly for that footprint.
2. *net-name (fallback).* A net literally named after the role (``PMID``) that
   the IC connects to — robust across boards that follow the naming convention
   even when pin numbers differ.
3. *ground alias.* A role in :data:`~.schema.GROUND_ROLE_ALIASES` (``PGND`` on a
   part with one merged ``GND``) falls back to the IC's ground net.

When (1) and (2) both resolve and **disagree**, the binder keeps the pin_map
answer and emits a ``warning`` — that conflict is exactly a mis-transcribed pin
number, the thing the kickoff flagged as the cautionary tale. Roles that resolve
by neither are reported in ``unresolved`` (e.g. the simplified ``bq25622_charger``
fixture has no ``SW``/``BAT``/``BTST`` net) so binding degrades gracefully
instead of raising.

Pure data: no board geometry, no placement. D2 consumes ``ic_pin`` to build the
relative anchor; D1 just resolves the connectivity.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from typing import Any, Optional

from silkrein.analysis.analysis.annotate import legacy_emit_annotate
from silkrein.analysis.analysis.graph import NetGraph
from silkrein.analysis.authoring.circuit_to_netgraph import circuit_to_netgraph
from silkrein.parts.authoring.pcb.back_side import back_entry

from ..pcb.pad_apertures import lead_positions
from .schema import (
    COMPANION_ROLE_PREFIX,
    GROUND_ROLE_ALIASES,
    Companion,
    Electricals,
    LayoutRecipe,
    PourSpec,
    WideNet,
)


@dataclass
class BoundCompanion:
    """One physical companion part resolved against the circuit.

    A companion *spec* on a multi-part net (two caps on ``VBUS``) fans out to one
    :class:`BoundCompanion` per part, each anchored to the same ``ic_pin``.
    """
    ref: str                       # the companion part, e.g. "C3"
    ic_ref: str                    # the anchor IC, e.g. "U1"
    net_role: str                  # "PMID"
    net: str                       # resolved net name
    ic_pin: Optional[str]          # the IC pad on that net (target for the D2 anchor)
    role: str                      # decouple | bulk | output | inductor | boot
    side: str                      # near | opposite
    max_dist_mm: Optional[float]
    order: int
    gnd_stitch: bool
    gnd_stitch_vias: int = 1        # E4: # of return vias at the ground pad
    # T5 between-pins: the companion bridges ``ic_pin`` (its net_role pin) and
    # ``between_pin`` (the second role's IC pin), with its pads on ``net`` and
    # ``between_net`` facing the two pins. Both ``None`` ⇒ the single-pin anchor.
    between_pin: Optional[str] = None
    between_net: Optional[str] = None
    # Session 11: the datasheet figure's side-of-IC for this group (an octant in
    # the board frame), validated against the pin's package edge at bind time.
    side_hint: Optional[str] = None


@dataclass
class Unresolved:
    """A recipe element that could not be bound, with a human reason."""
    kind: str                      # "net_role" | "companion" | "wide_net" | "pour" | "keepout"
    role: str
    reason: str


@dataclass
class BoundRecipe:
    """A recipe resolved to one matched IC instance in a circuit."""
    recipe: LayoutRecipe
    ic_ref: str
    ic_value: str
    net_for_role: dict[str, str] = field(default_factory=dict)
    companions: list[BoundCompanion] = field(default_factory=list)
    hot_loop_nets: list[str] = field(default_factory=list)
    wide_nets: list[tuple[WideNet, str]] = field(default_factory=list)
    keepout_nets: Optional[tuple[str, list[str]]] = None  # PRIMARY (aggressor_net, [victim_nets])
    # ALL keep-out rules resolved (a multi-rail part has several — the ADP5052 quad
    # buck keeps each SWx off its FBx). ``keepout_nets`` is ``keepout_nets_all[0]``
    # (back-compat for readers that want one); the datasheet-intent isolation +
    # proximity grade EVERY pair, and the compiler emits a keep-out for each.
    keepout_nets_all: list[tuple[str, list[str]]] = field(default_factory=list)
    pours: list[tuple[PourSpec, str]] = field(default_factory=list)
    # Phase 18: resolved net names that get a local F.Cu power pour post-route
    # (the recipe's ``local_power_pours`` roles → concrete nets on this board).
    local_power_pour_nets: list[str] = field(default_factory=list)
    # Phase 19 R5: switching electricals carried through from the recipe (VIN,
    # FET edge, ring margin) — the datasheet-intent loop check uses them to grade
    # the hot loop's mounting INDUCTANCE against a physical overshoot budget.
    electricals: Optional[Electricals] = None
    unresolved: list[Unresolved] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def companion_refs(self) -> list[str]:
        return [bc.ref for bc in self.companions]


# --- internals -------------------------------------------------------------


def _ic_pin_on_net(graph: NetGraph, ic_ref: str, net: str) -> Optional[str]:
    """Which IC pad connects to ``net`` (the anchor target for a companion)."""
    for node in graph.nodes_on(net):
        if node.get("ref") == ic_ref:
            return str(node.get("pin"))
    return None


def _ic_pins_on_net(graph: NetGraph, ic_ref: str, net: str) -> list[str]:
    """*Every* IC pad on ``net`` (insertion order) — e.g. VIN1+VIN2 for a split
    rail. ``_ic_pin_on_net`` returns only the first; this keeps all of them so a
    companion can anchor to the *specific* pin its side_hint points at."""
    pins: list[str] = []
    for node in graph.nodes_on(net):
        if node.get("ref") == ic_ref:
            p = str(node.get("pin"))
            if p not in pins:
                pins.append(p)
    return pins


def _note_sides(graph: NetGraph, circuit: Any) -> None:
    """Record each back-side part's ``layer`` on its graph component (SR-3513).
    ``circuit_to_netgraph`` carries no side, and the IC-edge readings below need
    it: a back-side footprint is stored with its local ``y`` negated."""
    for part in getattr(circuit, "parts", None) or ():
        comp = graph.components.get(part.ref)
        if comp is not None and str(getattr(part, "layer", "") or "").startswith("B."):
            comp["layer"] = part.layer


def _ic_catalog_entry(graph: NetGraph, ic_ref: str) -> dict | None:
    """The bound IC's catalog entry in the frame the board file stores it in:
    the front-side footprint, or for an IC on the back that footprint with
    ``y`` negated (SR-3513, ``back_side.back_entry``) — its N and S edges
    exchanged, as the placer and the emitted board have them. ``None`` when
    the footprint isn't in the emitter catalog."""
    from ..pcb_writer import FOOTPRINT_CATALOG  # lazy: import cycle
    comp = graph.components.get(ic_ref) or {}
    cat = FOOTPRINT_CATALOG.get(comp.get("footprint"))
    if not cat:
        return None
    return back_entry(cat) if str(comp.get("layer") or "").startswith("B.") else cat


def _ic_pad_geometry(graph: NetGraph, ic_ref: str):
    """``(pos, xs, ys)`` for the bound IC's catalog pads, or ``None`` when the
    footprint isn't in the emitter catalog. Footprint-LOCAL frame (rotation 0)
    on the IC's own side, matching ``_side_hint_ok``."""
    try:
        cat = _ic_catalog_entry(graph, ic_ref)
        if not cat:
            return None
        pads = cat["pads"]
        pos = lead_positions(pads)   # SR-2826: a repeated number -> its lead
        xs = [px for (_n, (px, _py), _sz) in pads]
        ys = [py for (_n, (_px, py), _sz) in pads]
        return pos, xs, ys
    except Exception:
        return None


def _pin_natural_edge(geom, pin: str) -> Optional[str]:
    """The package edge a pin sits on — ``W``/``E``/``N``/``S`` — in the
    footprint-local frame (the edge it is *closest* to)."""
    if geom is None:
        return None
    pos, xs, ys = geom
    if str(pin) not in pos:
        return None
    px, py = pos[str(pin)]
    dist = {"W": px - min(xs), "E": max(xs) - px, "N": py - min(ys), "S": max(ys) - py}
    return min(dist, key=dist.get)


def _assign_companion_anchor(
    graph: NetGraph, ic_ref: str, net: str, hint: Optional[str],
    pos_in_group: int, group_count: int, preferred: str | None = None,
) -> tuple[Optional[str], Optional[str]]:
    """Pick the IC pin a companion anchors to + its effective side_hint.

    A **strict superset** of the legacy ``_ic_pin_on_net`` anchor: for every case
    except the genuine split rail it returns ``(first pin on the net, hint
    verbatim)`` — byte-for-byte the old behaviour, so single-companion and
    single-pin recipes (and their datasheet-fidelity goldens) are unchanged.

    It diverges in exactly **one** case — the split-symmetric-hot-loop (LT8640:
    VIN spans two opposite package edges, with two input-cap companions). When a
    ``(net_role, role)`` group has ≥2 companions AND the net genuinely spans ≥2
    distinct pin edges, spread the siblings across those edges by ``pos_in_group``
    (and point each one's hint at its chosen pin's edge so the placer pushes the
    cap outward) instead of collapsing every companion onto the first pin.
    Footprint-orientation-independent: works whether the split pins are W/E or N/S.

    (An earlier revision also *snapped* every single-companion hint to its pin's
    package edge; that over-fired on the datasheet goldens — bq25622/tps61235 lost
    placement fidelity — so it was dropped. Per-recipe hint legalization belongs in
    the recipe, not globally here.)

    SR-2990: ``preferred`` is the role's own ``pin_map`` pin. When it is on the net
    it replaces "first pin on the net" as the legacy anchor. On tps65263, VIN joins
    VIN (29), PVIN1 (28), PVIN2 (12), PVIN3 (13) and the three EN pins. The first
    pin was 29 for all three PVINn specs, so CH2's and CH3's input caps aimed at
    the top edge while their own pins sit on the bottom edge.
    """
    pins = _ic_pins_on_net(graph, ic_ref, net)
    if not pins:
        return None, hint
    # The ONE divergence: spread same-role siblings across a genuinely split rail.
    if group_count > 1 and len(pins) > 1:
        geom = _ic_pad_geometry(graph, ic_ref)
        edge = {p: _pin_natural_edge(geom, p) for p in pins}
        distinct: list[str] = []
        seen: set[Optional[str]] = set()
        for p in pins:
            e = edge.get(p)
            if e is not None and e not in seen:
                seen.add(e)
                distinct.append(p)
        if len(distinct) > 1:
            chosen = distinct[pos_in_group % len(distinct)]
            return chosen, edge.get(chosen)   # hint follows the chosen pin's edge
    if preferred is not None and str(preferred) in pins:
        return str(preferred), hint             # SR-2990: the role's own pin
    return pins[0], hint                        # legacy: first pin, hint verbatim


def _net_pins_with_edges(graph: NetGraph, ic_ref: str,
                         net: str) -> list[tuple[str, Optional[str]]]:
    """**Every** IC pin on ``net`` (ordered), each tagged with its package edge.
    For a multi-power-pin part (VDD on all four QFN corners) this is the full set
    of pins a fanned decap group should spread across — one anchor PER PIN, so
    each pin gets its own ~equal share of caps nearby (3 each for 12 caps over 4
    pins), rather than collapsing the two same-edge pins (1,8 / 17,24) onto one
    anchor and stranding the others. Caps anchored to the same edge still carry
    that edge's hint so the placer pushes them outward correctly."""
    pins = _ic_pins_on_net(graph, ic_ref, net)
    if not pins:
        return []
    geom = _ic_pad_geometry(graph, ic_ref)
    return [(p, _pin_natural_edge(geom, p)) for p in pins]


def _ic_ground_net(graph: NetGraph, ic_ref: str) -> Optional[str]:
    """The IC's ground net — the single net it touches whose kind is ground.

    Uses the annotated ``net_kind`` first, then the literal ground-name set as a
    backup. Returns None if zero or ambiguously-many ground nets are found.
    """
    grounds: list[str] = []
    for (ref, _pin), net in graph.pin_to_net.items():
        if ref != ic_ref:
            continue
        bare = net.rsplit("/", 1)[-1].upper()
        if graph.net_kind(net) == "ground" or bare in GROUND_ROLE_ALIASES:
            if net not in grounds:
                grounds.append(net)
    return grounds[0] if len(grounds) == 1 else None


def _resolve_split_isolate(
    graph: NetGraph, ic_ref: str, return_net: str, signal_roles: list[str],
    net_for_role: dict[str, str], *,
    ground_role: Optional[str] = None, pin_map: Optional[dict[str, str]] = None,
) -> list[str]:
    """Resolve a T5a split's isolated (analog-ground) region by pin function: the
    bound IC's analog ground pad + every part on the analog ``signal_roles`` nets'
    ground pads.

    "Isolate the ground of the analog domain" — for each role, find the parts on its
    net and take each part's pad(s) on ``return_net`` (the ground net the pour is on).

    The bound IC's ground pad is chosen by ``ground_role`` (e.g. ``"AGND"``, via
    ``pin_map``) when given — required on a single IC that has BOTH an AGND and a
    PGND pad on one GND net, so the PGND pad stays in the main (power) region. When
    ``ground_role`` is unset (or unresolvable) all the IC's ground pads are used —
    correct when the analog IC has a single ground pad.

    Returns concrete ``ref.pad`` strings (sorted, deterministic)."""
    gnd_pads: dict[str, list[str]] = {}
    for node in graph.nodes_on(return_net):
        ref, pin = node.get("ref"), node.get("pin")
        if ref and pin is not None:
            gnd_pads.setdefault(ref, []).append(str(pin))

    isolate: list[str] = []
    # The IC's analog ground pad — a specific AGND-role pad if declared, else all.
    ic_gnd = gnd_pads.get(ic_ref, [])
    agnd_pad = str(pin_map[ground_role]) if (ground_role and pin_map
                                             and ground_role in pin_map) else None
    if agnd_pad and agnd_pad in ic_gnd:
        isolate.append(f"{ic_ref}.{agnd_pad}")
    else:
        isolate.extend(f"{ic_ref}.{p}" for p in ic_gnd)

    # Parts on the analog signal nets → their ground pads (excluding the IC, done).
    seen: set[str] = {ic_ref}
    for role in signal_roles:
        net = net_for_role.get(role)
        if not net:
            continue
        for node in graph.nodes_on(net):
            ref = node.get("ref")
            if ref and ref not in seen:
                seen.add(ref)
                isolate.extend(f"{ref}.{p}" for p in gnd_pads.get(ref, []))
    return sorted(set(isolate))


# Mirrors board_placer._HINT_EDGE_TOL_FRAC — how much farther than its nearest
# edge a pin may sit from a hinted edge before the hint is unreachable.
_HINT_EDGE_TOL_FRAC = 0.35


def _side_hint_ok(graph: NetGraph, ic_ref: str, ic_pin: Optional[str],
                  hint: str) -> Optional[bool]:
    """Is the hinted IC edge *reachable* from the pin? Pins live on fixed
    package edges — a hint chooses among reachable edges/corners; it cannot
    teleport a pin. The placer's ``_hinted_escape_normal`` rule: an edge
    perpendicular to the pin's own is always reachable via the corner; the
    OPPOSITE edge only when the pin is effectively interior (the VQFN-HR
    centre SW terminal — near-equidistant from both edges, within
    ``_HINT_EDGE_TOL_FRAC`` of the smaller package half-extent).

    Checked in the footprint-LOCAL frame (rotation 0): the genuine-part boards
    place the anchor IC unrotated, and a rotated IC shifts *every* side
    together — that systematic case is the grader's ``rot_k`` sweep, not a
    per-companion error. For an IC on the back that frame is the stored one
    (``_ic_catalog_entry``, SR-3513), so the hint is judged against the edge the
    pin is on in the board file. Returns ``None`` when unverifiable (footprint
    not in the emitter catalog / pin not found) — the hint is then kept
    untouched.
    """
    if ic_pin is None:
        return None
    try:
        cat = _ic_catalog_entry(graph, ic_ref)
        if not cat:
            return None
        pads = cat["pads"]
        pos = lead_positions(pads)   # SR-2826: a repeated number -> its lead
        if str(ic_pin) not in pos:
            return None
        xs = [px for (_n, (px, _py), _sz) in pads]
        ys = [py for (_n, (_px, py), _sz) in pads]
        px, py = pos[str(ic_pin)]
        dist = {"W": px - min(xs), "E": max(xs) - px,
                "N": py - min(ys), "S": max(ys) - py}
        nat = min(dist, key=dist.get)
        opposite = {"W": "E", "E": "W", "N": "S", "S": "N"}[nat]
        tol = _HINT_EDGE_TOL_FRAC * min(max(xs) - min(xs),
                                        max(ys) - min(ys)) / 2.0
        cands = [hint] if hint in dist else list(hint)   # "NE" → ["N", "E"]
        return any(c != opposite or dist[c] - dist[nat] <= tol
                   for c in cands)
    except Exception:
        return None


def _resolve_role(
    graph: NetGraph, ic_ref: str, role: str, recipe: LayoutRecipe,
    warnings: list[str],
) -> Optional[str]:
    """Net for one role via pin_map → net-name → ground-alias. See module doc."""
    pin = recipe.pin_map.get(role)
    by_pin = graph.net_of(ic_ref, pin) if pin is not None else None

    # net-name path: a net literally named `role` that the IC actually touches.
    by_name = None
    if role in graph.nets and any(
        n.get("ref") == ic_ref for n in graph.nodes_on(role)
    ):
        by_name = role

    if by_pin and by_name and by_pin != by_name:
        warnings.append(
            f"{ic_ref}: role {role!r} pin_map pin {pin} → net {by_pin!r} but a net "
            f"named {role!r} also exists on the IC → using pin_map; check the pin number"
        )
    resolved = by_pin or by_name
    if resolved:
        return resolved

    if role in GROUND_ROLE_ALIASES:
        return _ic_ground_net(graph, ic_ref)

    # Downstream-net fallback: a net literally named ``role`` that the IC does NOT
    # touch. A buck's regulated output (VOUTx, downstream of the inductor) has no
    # IC pin, so its output cap can only be named by the net itself — the role
    # resolves to that net and the cap then anchors to the inductor bridging into
    # it (the scorer's proximity anchor). Pin-map / on-IC matches still win above;
    # this only fires for an explicitly-named off-IC net (the multi-rail case).
    if role in graph.nets:
        return role
    return None


_VALUE_SPLIT_ROLES = frozenset({"decouple", "bulk", "output"})


def _split_by_value(graph: NetGraph, recipe: LayoutRecipe, c: Companion,
                    refs: list[str], warnings: list[str]) -> list[str]:
    """SR-1226: partition one rail's caps between its ``decouple`` spec(s) and its
    ``bulk``/``output`` spec(s) by capacitance. ``refs`` unchanged when the rail has no cap
    of each kind, a value fails to parse, or the last small cap is as large as the first
    bulk one. Two bulk caps of one value are no tie (#1261)."""
    siblings = [cc for cc in recipe.companions
                if cc.net_role == c.net_role and cc.role in _VALUE_SPLIT_ROLES]
    n_small = sum(1 for cc in siblings if cc.role == "decouple")
    if n_small in (0, len(siblings)) or len(refs) < 2:
        return refs
    vals = {r: _cap_value(graph.components.get(r, {}).get("value")) for r in refs}
    n_bulk = max(1, len(refs) - n_small)                     # bulk keeps ≥ 1
    ordered = sorted(refs, key=lambda r: -(vals[r] or 0.0))  # largest first
    large, small = ordered[:n_bulk], ordered[n_bulk:]
    if None in vals.values() or vals[large[-1]] == vals[small[0]]:
        warnings.append(
            f"{c.net_role}: split_cap_roles_by_value skipped — values "
            f"{ {r: graph.components.get(r, {}).get('value') for r in refs} } "
            "do not say which capacitor is the small one")
        return refs
    return small if c.role == "decouple" else large


def _cap_value(value: Any) -> float | None:
    """Farads, as the floorplan reads them: ``100uF 35V`` has a capacitance too (#1261)."""
    from ..pcb.floorplan.intents import farads
    return farads(SimpleNamespace(value=str(value or ""), prefix="C"))


def _companions_on_net(
    graph: NetGraph, ic_ref: str, net: str, role: str,
) -> list[str]:
    """Parts on ``net`` (excluding the IC), prefix-filtered by companion role.

    ``decouple``/``bulk``/``boot``/``output`` → caps (``C*``); ``inductor`` →
    ``L*``. An unrecognised role returns every non-IC part on the net.
    """
    want_prefix = COMPANION_ROLE_PREFIX.get(role)
    refs: list[str] = []
    for node in graph.nodes_on(net):
        ref = node.get("ref")
        if not ref or ref == ic_ref:
            continue
        if want_prefix and not ref.startswith(want_prefix):
            continue
        if ref not in refs:
            refs.append(ref)
    return refs


def _shared_net_slots(recipe: LayoutRecipe,
                      net_for_role: dict[str, str]) -> dict[tuple[str, str], list[str]]:
    """``(net, role) -> [net_role, ...]`` for every net that two or more
    single-spec companion roles resolve to (SR-2990).

    tps65263 declares one input ``decouple`` per channel (PVIN1/2/3), and all
    three roles resolve to the one VIN net. Each spec used to fan out to every
    cap on it, and the compiler keeps the first spec per part, so all three caps
    went to CH1's anchor and hint and CH2/CH3 got none. The split-rail partition
    above handles repeats of ONE ``net_role``. This handles distinct roles that
    share a net. A role whose own ``(net_role, role)`` group already has several
    specs stays with that partition."""
    per_role: dict[tuple[str, str], int] = {}
    for c in recipe.companions:
        per_role[(c.net_role, c.role)] = per_role.get((c.net_role, c.role), 0) + 1
    slots: dict[tuple[str, str], list[str]] = {}
    for c in recipe.companions:
        net = net_for_role.get(c.net_role)
        if net is None or per_role[(c.net_role, c.role)] > 1:
            continue
        roles = slots.setdefault((net, c.role), [])
        if c.net_role not in roles:
            roles.append(c.net_role)
    return {k: v for k, v in slots.items() if len(v) > 1}


def _shared_net_share(refs: list[str], roles: list[str], net_role: str) -> list[str]:
    """This role's round-robin share of the parts on a shared net: the i-th role
    takes ``refs[i], refs[i + n], ...``. With one part per role (tps65263's
    C4/C5/C6) that is one cap each, in recipe order. Spare parts are still bound,
    to the roles in turn, rather than dropped."""
    return refs[roles.index(net_role)::len(roles)]


def _matching_ics(graph: NetGraph, recipe: LayoutRecipe) -> list[tuple[str, str]]:
    """(ref, value) of every component matching part_match, sorted by ref."""
    pm = recipe.part_match
    val_re = re.compile(pm.value_regex) if pm.value_regex else None
    fp_re = re.compile(pm.footprint_regex) if pm.footprint_regex else None
    out: list[tuple[str, str]] = []
    for ref, comp in graph.components.items():
        value = str(comp.get("value", ""))
        footprint = str(comp.get("footprint", ""))
        if val_re and not val_re.search(value):
            continue
        if fp_re and not fp_re.search(footprint):
            continue
        out.append((ref, value))
    return sorted(out)


# --- public API ------------------------------------------------------------


def bind_recipe(circuit: Any, recipe: LayoutRecipe) -> list[BoundRecipe]:
    """Resolve ``recipe`` against ``circuit`` — one :class:`BoundRecipe` per
    matched IC.

    ``circuit`` is a ``CircuitSpec`` (or a spec dict, parsed via ``parse_spec``).
    Returns ``[]`` when no component matches ``part_match`` — recipes are curated
    and an unmatched part is the normal "this board doesn't use that IC" case,
    not an error.
    """
    circuit = _as_circuit(circuit)
    graph = circuit_to_netgraph(circuit)
    legacy_emit_annotate(graph)
    _note_sides(graph, circuit)

    bounds: list[BoundRecipe] = []
    for ic_ref, ic_value in _matching_ics(graph, recipe):
        bounds.append(_bind_one(graph, recipe, ic_ref, ic_value))
    return bounds


def _bind_one(
    graph: NetGraph, recipe: LayoutRecipe, ic_ref: str, ic_value: str,
) -> BoundRecipe:
    warnings: list[str] = []
    unresolved: list[Unresolved] = []

    # 1. Resolve every referenced role to a net (memoised).
    net_for_role: dict[str, str] = {}
    for role in sorted(recipe.roles_referenced()):
        net = _resolve_role(graph, ic_ref, role, recipe, warnings)
        if net:
            net_for_role[role] = net
        else:
            unresolved.append(Unresolved("net_role", role, "no pin_map pin, no net "
                                         f"named {role!r} on {ic_ref}, no ground fallback"))

    # 2. Companions → concrete parts (fan out multi-part nets).
    companions: list[BoundCompanion] = []
    # Count companions per (net_role, role) so same-role siblings on a split rail
    # can be spread across the net's distinct pin edges (the symmetric-hot-loop
    # case). Position within the group is tracked as each one is processed.
    _grp_count: dict[tuple[str, str], int] = {}
    for _c in recipe.companions:
        _grp_count[(_c.net_role, _c.role)] = _grp_count.get((_c.net_role, _c.role), 0) + 1
    _grp_pos: dict[tuple[str, str], int] = {}
    _net_slots = _shared_net_slots(recipe, net_for_role)
    for c in recipe.companions:
        net = net_for_role.get(c.net_role)
        if not net:
            unresolved.append(Unresolved(
                "companion", c.net_role,
                f"net role {c.net_role!r} unresolved — no {c.role} placed"))
            continue
        _key = (c.net_role, c.role)
        _pos = _grp_pos.get(_key, 0)
        _grp_pos[_key] = _pos + 1
        ic_pin, hint = _assign_companion_anchor(
            graph, ic_ref, net, c.side_hint, _pos, _grp_count[_key],
            preferred=recipe.pin_map.get(c.net_role))
        refs = _companions_on_net(graph, ic_ref, net, c.role)
        if not refs:
            unresolved.append(Unresolved(
                "companion", c.net_role,
                f"net {net!r} carries no {c.role} part ({COMPANION_ROLE_PREFIX.get(c.role, '?')}*)"))
            continue
        # SR-1226 (opt-in): a rail with a bulk/output spec AND a decouple spec —
        # the 10 uF + 100 nF pair every buck input carries. Role → prefix is
        # ``C*`` for all of them, so every spec used to see every cap and
        # first-spec-wins bound them all to one; the other graded N/A. Split by
        # value: the decouple spec(s) take the smallest cap(s), the rest go to
        # bulk/output. Only when every cap parses and the values differ.
        if recipe.split_cap_roles_by_value and c.role in _VALUE_SPLIT_ROLES:
            refs = _split_by_value(graph, recipe, c, refs, warnings)
        # Split-rail partition: when a (net_role, role) group has MULTIPLE specs
        # (the symmetric-hot-loop case — two VIN input caps, one per edge), give
        # each spec a DISTINCT part by position instead of every spec fanning out
        # to all parts (which collapses under the compiler's first-spec-wins dedup
        # so only one edge ever gets caps). Single-spec groups keep fan-to-all —
        # and no existing recipe relies on multi-spec fan-out, since first-wins
        # already makes the extra specs dead, so this only ever improves them.
        if _grp_count[_key] > 1:
            if _pos < len(refs):
                refs = [refs[_pos]]
            else:
                unresolved.append(Unresolved(
                    "companion", c.net_role,
                    f"net {net!r}: {len(refs)} {c.role} part(s) for "
                    f"{_grp_count[_key]} {c.net_role} slots — slot {_pos} unfilled"))
                continue
        elif c.net_role in _net_slots.get((net, c.role), ()):
            refs = _shared_net_share(refs, _net_slots[(net, c.role)], c.net_role)
            if not refs:
                unresolved.append(Unresolved(
                    "companion", c.net_role,
                    f"net {net!r}: fewer {c.role} parts than the "
                    f"{len(_net_slots[(net, c.role)])} roles that share it"))
                continue
        # T5 between-pins: resolve the second role to its IC pin (pin_map is
        # authoritative — PGND→1, not "any GND pin") + net. Unresolved ⇒ fall back
        # to the single-pin anchor (record the gap, don't drop the companion).
        between_pin = between_net = None
        if c.between:
            between_net = net_for_role.get(c.between)
            if between_net:
                bp = recipe.pin_map.get(c.between)
                between_pin = (str(bp) if bp is not None
                               else _ic_pin_on_net(graph, ic_ref, between_net))
            if not between_pin:
                unresolved.append(Unresolved(
                    "companion", c.between,
                    f"between role {c.between!r} unresolved on {ic_ref} — "
                    f"{c.net_role} {c.role} falls back to single-pin anchor"))
        # Session 11: downgrade an impossible side hint (one that opposes the
        # pin's own package edge) to a warning rather than fighting the package.
        # ``hint`` is the effective hint from _assign_companion_anchor (which may
        # have re-pointed it at the chosen split-rail pin's edge).
        if hint is not None and _side_hint_ok(graph, ic_ref, ic_pin, hint) is False:
            warnings.append(
                f"{ic_ref}.{ic_pin} ({c.net_role} {c.role}): side_hint {hint!r} "
                f"points away from the pin's package edge — hint dropped (it "
                f"picks among reachable edges; it cannot teleport a pin)")
            hint = None
        # Fan a multi-cap spec across the net's IC power pins (per-pin round-robin)
        # instead of anchoring every cap to the first pin — without this an MCU's
        # 12 VDD caps all target pin 1 and column 3-13 mm from 3 of the 4 pins.
        # DEFAULT-ON for ``decouple`` ONLY when the spec carries no ``side_hint``
        # (the general symmetric multi-power-pin MCU case): no gold recipe has an
        # un-hinted decouple group on a multi-pin net, so this is byte-identical
        # for bq25622/tps61235/adp5052.
        #
        # A side_hint means the recipe author already LOCALIZED these caps to a
        # package edge / channel — fanning would override that intent and scatter
        # them. Measured (P1 2026-06-22): every real multi-power-pin part fans on a
        # *hinted* decouple spec, and on the worst case (tps65263's three PVIN1/2/3
        # input groups sharing one VIN net) the fan round-robins channel-1 input
        # caps onto channels 2/3's pins → +2 placement-bound nets on the real
        # poured route vs the un-fanned build. So the fan respects side_hint; only
        # the un-hinted symmetric rail (MCU VDD) fans by default. ``fan_across_pins``
        # still forces it (explicit opt-in overrides the hint, e.g. a tuned bulk
        # group) — opt-in there because redistributing a tuned group needs route +
        # golden re-validation first.
        fan_pins: list[tuple[str, Optional[str]]] = []
        fan_default = c.role == "decouple" and c.side_hint is None
        if (c.fan_across_pins or fan_default) and len(refs) > 1:
            ep = _net_pins_with_edges(graph, ic_ref, net)
            if len(ep) > 1:
                fan_pins = ep
        for i, ref in enumerate(refs):
            ref_pin, ref_hint = ic_pin, hint
            if fan_pins:
                ref_pin, ref_hint = fan_pins[i % len(fan_pins)]
            companions.append(BoundCompanion(
                ref=ref, ic_ref=ic_ref, net_role=c.net_role, net=net, ic_pin=ref_pin,
                role=c.role, side=c.side, max_dist_mm=c.max_dist_mm,
                order=c.order, gnd_stitch=c.gnd_stitch,
                gnd_stitch_vias=c.gnd_stitch_vias,
                between_pin=between_pin, between_net=between_net,
                side_hint=ref_hint))

    # 3. hot_loop / wide_nets / keepout / pours — resolve, record gaps.
    hot_loop_nets: list[str] = []
    for role in recipe.hot_loop:
        net = net_for_role.get(role)
        if net:
            if net not in hot_loop_nets:
                hot_loop_nets.append(net)
        else:
            unresolved.append(Unresolved("hot_loop", role, "hot-loop role unresolved"))

    wide_nets: list[tuple[WideNet, str]] = []
    for w in recipe.wide_nets:
        net = net_for_role.get(w.net_role)
        if net:
            wide_nets.append((w, net))
        else:
            unresolved.append(Unresolved("wide_net", w.net_role, "wide-net role unresolved"))

    keepout_nets: Optional[tuple[str, list[str]]] = None
    keepout_nets_all: list[tuple[str, list[str]]] = []
    for ko in recipe.keepouts:
        agg = net_for_role.get(ko.aggressor)
        vics = [net_for_role[v] for v in ko.victims if v in net_for_role]
        missing = [v for v in ko.victims if v not in net_for_role]
        for v in missing:
            unresolved.append(Unresolved("keepout", v, "keepout victim unresolved"))
        if agg and vics:
            pair = (agg, vics)
            if pair not in keepout_nets_all:
                keepout_nets_all.append(pair)
        elif not agg:
            unresolved.append(Unresolved("keepout", ko.aggressor,
                                         "keepout aggressor unresolved"))
    if keepout_nets_all:
        keepout_nets = keepout_nets_all[0]

    pours: list[tuple[PourSpec, str]] = []
    for p in recipe.pours:
        net = net_for_role.get(p.net_role)
        if not net:
            unresolved.append(Unresolved("pour", p.net_role, "pour net role unresolved"))
            continue
        # T5a split/slot: resolve a pin-function-keyed isolated region to concrete
        # pads (the analog domain's ground), unless explicit isolate_pads were given.
        if p.shape in ("split", "slot") and p.isolate_signal_roles and not p.isolate_pads:
            iso = _resolve_split_isolate(
                graph, ic_ref, net, p.isolate_signal_roles, net_for_role,
                ground_role=p.isolate_ground_role, pin_map=recipe.pin_map)
            if iso:
                p = replace(p, isolate_pads=iso)
            else:
                unresolved.append(Unresolved(
                    "pour", p.net_role,
                    "split isolate_signal_roles resolved to no ground pads"))
                continue
        pours.append((p, net))

    # Phase 18: resolve the local-power-pour roles to concrete nets (order
    # preserved, deduped). An unresolved role is recorded, not dropped silently.
    local_power_pour_nets: list[str] = []
    for role in recipe.local_power_pours:
        net = net_for_role.get(role)
        if net:
            if net not in local_power_pour_nets:
                local_power_pour_nets.append(net)
        else:
            unresolved.append(Unresolved(
                "local_power_pour", role, "local-power-pour role unresolved"))

    return BoundRecipe(
        recipe=recipe, ic_ref=ic_ref, ic_value=ic_value, net_for_role=net_for_role,
        companions=companions, hot_loop_nets=hot_loop_nets, wide_nets=wide_nets,
        keepout_nets=keepout_nets, keepout_nets_all=keepout_nets_all, pours=pours,
        local_power_pour_nets=local_power_pour_nets,
        electricals=recipe.electricals,
        unresolved=unresolved, warnings=warnings)


def _as_circuit(circuit: Any) -> Any:
    """Accept a ``CircuitSpec`` or a raw spec dict (parsed lazily to dodge the
    pcb_writer import cycle)."""
    if isinstance(circuit, dict):
        from ..pcb_writer import parse_spec
        return parse_spec(circuit)
    return circuit

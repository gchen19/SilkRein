"""Canonicalize a circuit-spec dict's LIST ORDER at the sch_gd entry (Phase 3,
slice 3 — E1d / kickoff §canonicalize-at-entry).

PR SR-49 E1 measured that shuffling ``spec["parts"]`` / ``spec["nets"]`` changes
the emit on 17/17 corpus fixtures: ``parse_spec`` lifts both in input list
order, and list position is the universal placement/routing tie-break. Two
semantically-identical dict specs therefore produce different schematics — the
measured mechanism behind "the errors keep coming back."

Fix = sort at the SCH_GD ENTRY ONLY — NOT in the shared ``parse_spec`` (the
PCB path must stay byte-identical), and nothing inside the engine re-sorts
(the engine's own internal orders are already deterministic post-0a).

⭐ THE CANONICAL ORDER IS SEMANTIC, NOT ALPHABETICAL (bisected 2026-06-10 on
crystal_rotated): the placement spring graph is a CHAIN through each net's
nodes in list order (glue's edge construction), so node order is structural —
it decides which part-pairs get springs. Plain (ref, pin) sorting puts ``Cl1``
before ``U1`` and re-topologizes every chain the hand-authored corpus was
tuned on (measured: parts order inert, net-list order inert, NODE order alone
flips crystal_rotated (0,0,6,2) → (0,5,7,5)). Hand specs follow a hub-first
convention (the consumer IC leads every net's node list); the canonical node
order reproduces it from CONTENT: degree (net-node count across the spec)
descending, then a ref-prefix kind tier (IC → transistor → crystal →
connector → inductor → resistor → diode → cap), then (ref, pin). Any input
order maps to the same canonical spec; the emit becomes a pure function of
spec content.

Shallow-copies only the containers it reorders — part/net dicts are shared
with the caller's spec, never mutated.
"""

from __future__ import annotations

# Hand-authored convention, second key after degree: the part KIND a reviewer
# lists first when writing a net. Letter prefix of the ref designator.
_KIND_RANK = {"U": 0, "Q": 1, "Y": 2, "X": 2, "J": 3, "P": 3,
              "L": 4, "R": 5, "D": 6, "C": 7}

# Ground-net recognition for the net-ORDER key (mirrors boundary_score's
# _GND_NET_NAMES; kept self-contained so spec_canon imports nothing).
_GND_NAMES = {"GND", "VSS", "AGND", "DGND", "GNDA", "GNDD", "PGND", "GNDPWR"}


def _is_ground(name: str) -> bool:
    n = (name or "").upper()
    return n in _GND_NAMES or n.startswith("GND") or n.endswith("_GND")


def _ref_prefix(ref: str) -> str:
    i = 0
    while i < len(ref) and ref[i].isalpha():
        i += 1
    return ref[:i].upper()[:1]


def _node_ref_pin(node) -> tuple[str, str]:
    """A net node is ``[ref, pin]`` (list/tuple) in the corpus schema; tolerate
    dict-shaped nodes defensively."""
    if isinstance(node, dict):
        return (str(node.get("ref", "")), str(node.get("pin", "")))
    try:
        return (str(node[0]), str(node[1]) if len(node) > 1 else "")
    except (TypeError, IndexError):
        return (str(node), "")


def canonicalize_spec_order(spec: dict) -> dict:
    """Return ``spec`` with parts and net nodes in SEMANTIC canonical order
    (degree desc → kind tier → ref; see module docstring) and nets sorted by
    name. Content-identical input dicts (any list order) map to the same
    canonical spec."""
    if not isinstance(spec, dict):
        return spec
    out = dict(spec)
    nets = spec.get("nets")

    # degree = how many net nodes reference each ref, across the whole spec —
    # pure content (independent of any list order).
    degree: dict[str, int] = {}
    if isinstance(nets, list):
        for net in nets:
            if isinstance(net, dict):
                for node in net.get("nodes", []) or []:
                    r = _node_ref_pin(node)[0]
                    degree[r] = degree.get(r, 0) + 1

    def _sem_key(ref: str) -> tuple:
        return (-degree.get(ref, 0), _KIND_RANK.get(_ref_prefix(ref), 8), ref)

    parts = spec.get("parts")
    if isinstance(parts, list):
        out["parts"] = sorted(
            parts, key=lambda p: _sem_key(str(p.get("ref", "")))
            if isinstance(p, dict) else (_sem_key(str(p))))
    if isinstance(nets, list):
        canon_nets = []
        for net in nets:
            if isinstance(net, dict) and isinstance(net.get("nodes"), list):
                net = {**net, "nodes": sorted(
                    net["nodes"],
                    key=lambda nd: _sem_key(_node_ref_pin(nd)[0]) + (_node_ref_pin(nd)[1],))}
            canon_nets.append(net)
        # Plain name sort. A ground-last variant was tried (2026-06-10) to fix
        # the decap-hop column contention (GND processed before VCC starved the
        # supply hops) and REVERTED: shifting the global net order re-topologized
        # placement corpus-wide (four_sided's family-0 default vanished — no
        # clean candidate at any combo). The contention is fixed where it lives
        # instead: ground nets don't hop (routing.py — supply hops own the cap
        # column; ground pads keep their idiomatic glyph), which is order-proof.
        out["nets"] = sorted(canon_nets, key=lambda n: str(n.get("name", ""))
                             if isinstance(n, dict) else str(n))
    return out

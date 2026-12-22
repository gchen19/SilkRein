"""Layer-2 motif audit: did each sub-circuit get the motif it should have?

Report-only. Nothing here changes placement, wiring or the emitted sheet; it
reads the netlist, the symbol catalog and the Layer-2 engagement report
(``layer2.engaged``) and names the slip-ups that recent bugs showed the
engagement report alone does not make visible:

``opamp_symbol_opaque`` (#191)
    A part that is an op-amp by its value, SPICE pin map or purpose, drawn with
    a symbol that has no op-amp gate (no ``+``/``-`` input, ``output`` pins).
    Every op-amp recognizer keys on those pins, so none can fire and the stage
    is drawn generically (or claimed by a passive motif).

``opamp_unposed`` (#191, #198)
    An op-amp gate no ``opamp_*`` motif anchored, while its stage network
    (below) has passives — the parts are scattered or a non-op-amp motif
    (``rc_lowpass`` / ``rc_highpass``) holds them.

``opamp_network_incomplete`` (#198)
    An op-amp motif anchored the gate but left part of the stage network to the
    generic router or to another motif — the subset-match signature (an
    integrator posed on an MFB stage owns the feedback C and the input R, and
    drops the second feedback R).

``foreign_motif_on_opamp`` (#191, #198)
    A motif that is not an op-amp motif owns a passive of an op-amp's stage
    network, or is anchored on the op-amp itself.

``unclaimed_internal_net`` (#197)
    A net whose every node is a pin of one motif's own parts (anchor
    included), that the motif neither handled nor wired: Layer 1 then labels a
    net that sits wholly inside the drawn motif (the 555's TIMING net).

``decoupler_on_signal_cap``
    The ``decoupler`` motif took a capacitor neither of whose nets is a supply
    rail other than ground — a filter's shunt cap (an RC low-pass's C, an MFB
    stage's node-A cap) snapped to an IC's supply pin as if it bypassed it.

``empty_engagement``
    A motif reported as engaged that owns no part, handled no net and wired no
    pin: it counts as "fired" while drawing nothing, and the parts it matched
    fall back to the generic router.

``contested_ref``
    A part two emitted motifs both placed. Placement is last-writer-wins, so the
    earlier motif's wires were drawn for a pose that no longer stands.

**The stage network of an op-amp gate** is every 2-pin passive that

* touches the gate's ``-`` or ``+`` input net, or
* lies on a path of passives that leaves one of the gate's signal nets
  (``-``, ``+``, ``out``) and comes back to another, without crossing a supply
  rail, ground or another op-amp's pin (a feedback / bootstrap element), or
* touches an internal node of such a path (MFB's input R and shunt C into node
  A; a Sallen-Key's input R into the R/C junction).

A passive only on the gate's output net (a load, the next stage's input) is not
counted, so a cascade does not flag stage 1 for stage 2's parts.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

from ._util import _is_ground, _lib_id, two_pin_class

#: Motifs that may own a part of an op-amp stage network without it being a
#: mis-claim: the user's own poses, and the V± bypass caps (not on a signal net
#: anyway, listed for clarity).
_NEUTRAL_MOTIFS = frozenset({"user_pose", "decoupler", "bypass_rail"})

#: Op-amp motifs: anchored on an op-amp gate, own its stage network.
_OPAMP_MOTIF_PREFIXES = ("opamp_", "instrumentation_amp", "transimpedance_amp",
                         "hysteresis_comparator", "window_comparator")

_OPAMP_VALUE_RE = re.compile(
    r"^(OPAMP|OP-?AMP|LM358|LM2904|LM324|LM2902|LM741|LM833|LM4562|TL0[678]\d|"
    r"NE5532|NE5534|OPA\d|MCP60\d|MCP61\d|AD8\d|AD86\d|LMV3\d|TLV\d|TLC27\d|"
    r"TSV\d|LT1\d|LT6\d|ADA4\d)", re.IGNORECASE)
#: Net names that are supply rails whatever symbol sits on them.
_SUPPLY_NAME_RE = re.compile(
    r"^(V[+-]$|[+-]\d+(\.\d+)?V\d*$|\+?V(CC|DD|EE|SS|BAT)([_.]?\w*)?$)", re.IGNORECASE)
#: Motifs documented as recognizer-only: an empty emission is their design.
_RECOGNIZER_ONLY = frozenset({"i2c_pullup_pair"})
_OPAMP_WORDS_RE = re.compile(r"\bop-?amp\b|operational amplifier", re.IGNORECASE)


def is_opamp_motif(template: str) -> bool:
    return template.startswith(_OPAMP_MOTIF_PREFIXES)


def _pin_role(catalog, lib_id: str, pad: str) -> str | None:
    # Late import: layer2_templates imports half of sch_gd.
    from .layer2_templates.opamp_buffer import _opamp_role
    return _opamp_role(catalog, lib_id, pad)


def _units(catalog, lib_id: str) -> list[int]:
    try:
        units = {int(catalog.pin_unit(lib_id, pad)) for pad in catalog.pin_numbers(lib_id)}
    except Exception:
        units = set()
    return sorted(u for u in units if u > 0) or [1]


def _gates_of(catalog, lib_id: str) -> list[dict[str, str]]:
    """Every op-amp gate of a symbol, ``[{role: pad}]`` — one per unit that
    carries an ``in-`` / ``in+`` / ``out`` triplet."""
    from .layer2_templates.opamp_buffer import _gate_roles
    gates = []
    for u in _units(catalog, lib_id):
        roles = _gate_roles(catalog, lib_id, u)
        if all(k in roles for k in ("in-", "in+", "out")):
            gates.append(roles)
    return gates


def _pin_count(catalog, lib_id: str, fallback: int) -> int:
    try:
        n = len(set(catalog.pin_numbers(lib_id)))
    except Exception:
        n = 0
    return n or fallback


def looks_like_opamp(part) -> str | None:
    """Why ``part`` is an op-amp by its own description, or ``None``.

    Reads the value, the SPICE pin map and the purpose — never the symbol,
    which is the thing being checked."""
    spice = getattr(part, "spice", None) or {}
    pins = str(spice.get("pins", "")) if isinstance(spice, dict) else ""
    if "in+" in pins and "in-" in pins:
        return "spice pin map names in+/in-"
    value = str(getattr(part, "value", "") or "").strip()
    if _OPAMP_VALUE_RE.match(value):
        return f"value {value!r}"
    if _OPAMP_WORDS_RE.search(str(getattr(part, "purpose", "") or "")):
        return "purpose says op-amp"
    return None


class _Netlist:
    """The circuit's nets, indexed both ways, plus a rail test."""

    def __init__(self, circuit, catalog):
        from ..sch.power_symbols import power_symbol_for
        self.net_of: dict[tuple[str, str], str] = {}
        self.nodes: dict[str, list[tuple[str, str]]] = {}
        for net in getattr(circuit, "nets", []) or []:
            nodes = [(str(r), str(p)) for r, p in net.nodes]
            self.nodes[net.name] = nodes
            for node in nodes:
                self.net_of[node] = net.name
        self.parts = {str(p.ref): p for p in getattr(circuit, "parts", []) or []}
        self.supply_nets: set[str] = set()
        self.opamp_pins: set[tuple[str, str]] = set()
        for ref, part in self.parts.items():
            lib = _lib_id(part)
            for pad in self._pads(ref):
                role = _pin_role(catalog, lib, pad)
                if role in ("vpos", "vneg") and self.net_of.get((ref, pad)):
                    self.supply_nets.add(self.net_of[(ref, pad)])
                if role in ("in-", "in+", "out"):
                    self.opamp_pins.add((ref, pad))
        self._psf = power_symbol_for
        n_pads: dict[str, set] = {}
        for (r, p) in self.net_of:
            n_pads.setdefault(r, set()).add(p)
        self.passive: dict[str, str] = {}
        for ref, part in self.parts.items():
            cls = two_pin_class(ref, getattr(part, "symbol", None),
                                _pin_count(catalog, _lib_id(part),
                                           len(n_pads.get(ref, ()))))
            if cls and len(n_pads.get(ref, ())) == 2:
                self.passive[ref] = cls

    def _pads(self, ref: str) -> list[str]:
        return [p for (r, p) in self.net_of if r == ref]

    def is_rail(self, net: str) -> bool:
        return (_is_ground(net) or net in self.supply_nets
                or self._psf(net) is not None or bool(_SUPPLY_NAME_RE.match(net)))

    def other_end(self, ref: str, net: str) -> str | None:
        ends = [n for (r, _p), n in self.net_of.items() if r == ref]
        if len(ends) != 2 or net not in ends:
            return None
        return ends[1] if ends[0] == net else ends[0]

    def passives_on(self, net: str) -> set[str]:
        return {r for r, _p in self.nodes.get(net, []) if r in self.passive}


def stage_network(nl: _Netlist, ref: str, gate: dict[str, str]) -> dict:
    """The stage network of one op-amp gate (see the module docstring)."""
    sig = {role: nl.net_of.get((ref, pad)) for role, pad in gate.items()}
    # A grounded +IN (an inverting stage) is a rail, not a loop end: every path
    # to ground would otherwise read as feedback.
    sig_nets = {n for n in sig.values() if n and not nl.is_rail(n)}
    members: set[str] = set()
    for role in ("in-", "in+"):
        # An input tied to OUT (a follower's -IN) is the output net: its other
        # passives are loads / the next stage, not this stage's input network.
        if sig.get(role) and sig[role] != sig.get("out") and not nl.is_rail(sig[role]):
            members |= nl.passives_on(sig[role])

    def blocked(net: str) -> bool:
        if nl.is_rail(net):
            return True
        return any(node in nl.opamp_pins and node[0] != ref
                   for node in nl.nodes.get(net, []))

    # Feedback paths: DFS over passives from each signal net, through non-rail
    # internal nodes, back to a DIFFERENT signal net of the same gate.
    loop_parts: set[str] = set()
    loop_nodes: set[str] = set()
    for start in sig_nets:
        if nl.is_rail(start):
            continue
        stack = [(start, (), ())]
        while stack:
            net, path_parts, path_nets = stack.pop()
            if len(path_parts) >= 4:
                continue
            for p in nl.passives_on(net):
                if p in path_parts:
                    continue
                far = nl.other_end(p, net)
                if far is None or far == start or far in path_nets:
                    continue
                if far in sig_nets:
                    loop_parts.update((*path_parts, p))
                    loop_nodes.update(path_nets)
                    continue
                if blocked(far):
                    continue
                stack.append((far, (*path_parts, p), (*path_nets, far)))
    members |= loop_parts
    for node in loop_nodes:
        members |= nl.passives_on(node)
    return {"signal_nets": {k: v for k, v in sig.items() if v},
            "members": sorted(members),
            "feedback": sorted(loop_parts),
            "internal_nodes": sorted(loop_nodes)}


def _finding(kind: str, severity: str, subject: str, detail: str, **extra) -> dict:
    return {"kind": kind, "severity": severity, "subject": subject,
            "detail": detail, **extra}


def audit_layer2(circuit, catalog, engaged: Iterable[dict]) -> dict:
    """Audit one Layer-2 pass. ``engaged`` is ``layer2["engaged"]``.

    Returns ``{"findings": [...], "opamp_stages": [...], "ok": bool}``;
    ``ok`` is False when any finding has severity ``"error"``.
    """
    engaged = list(engaged or [])
    nl = _Netlist(circuit, catalog)
    owner: dict[str, list[str]] = {}
    for e in engaged:
        for r in e.get("owns_refs", ()):
            owner.setdefault(r, []).append(e["template"])
    findings: list[dict] = []
    stages: list[dict] = []

    for ref, part in sorted(nl.parts.items()):
        lib = _lib_id(part)
        gates = _gates_of(catalog, lib)
        why = looks_like_opamp(part)
        if why and not gates:
            anchored = sorted({e["template"] for e in engaged
                               if e.get("anchor_ref") == ref
                               and e["template"] not in _NEUTRAL_MOTIFS})
            if anchored:
                findings.append(_finding(
                    "foreign_motif_on_opamp", "error", ref,
                    f"{ref} (op-amp drawn as {lib!r}) is anchored by "
                    f"{', '.join(anchored)}", motifs=anchored))
            findings.append(_finding(
                "opamp_symbol_opaque", "error", ref,
                f"{ref} is an op-amp ({why}) but its symbol {lib!r} has no op-amp "
                "gate (no '+'/'-' input or output pin), so no op-amp motif can "
                "recognize it", symbol=lib))
        for gate in gates:
            if not all(nl.net_of.get((ref, gate[k])) for k in ("in-", "in+", "out")):
                continue                          # an unused gate of a dual
            net = stage_network(nl, ref, gate)
            anchors = [e for e in engaged if e.get("anchor_ref") == ref
                       and (e.get("anchor_pad") in (None, *gate.values()))]
            # A multi-op-amp motif (instrumentation_amp) is anchored on one gate
            # and owns the others: owning the op-amp poses its stage too.
            op_motif = next((e for e in anchors if is_opamp_motif(e["template"])), None) \
                or next((e for e in engaged if is_opamp_motif(e["template"])
                         and ref in e.get("owns_refs", ())), None)
            stage = {"ref": ref, "out_pad": gate["out"], **net,
                     "motif": op_motif["template"] if op_motif else None}
            stages.append(stage)
            foreign = sorted({t for e in anchors for t in [e["template"]]
                              if not is_opamp_motif(t) and t not in _NEUTRAL_MOTIFS})
            if foreign:
                findings.append(_finding(
                    "foreign_motif_on_opamp", "error", ref,
                    f"{ref} (op-amp gate, out pad {gate['out']}) is anchored by "
                    f"{', '.join(foreign)}, which is not an op-amp motif",
                    motifs=foreign))
            owned_by = {m: [t for t in owner.get(m, []) if t not in _NEUTRAL_MOTIFS]
                        for m in net["members"]}
            if op_motif is None:
                if net["members"]:
                    findings.append(_finding(
                        "opamp_unposed", "error", ref,
                        f"no op-amp motif anchored {ref} (out pad {gate['out']}); "
                        f"its stage network {net['members']} is drawn by "
                        + _owners_text(owned_by),
                        members=net["members"], owners=owned_by))
            else:
                mine = set(op_motif.get("owns_refs", ()))
                missing = [m for m in net["members"] if m not in mine]
                if missing:
                    findings.append(_finding(
                        "opamp_network_incomplete", "error", ref,
                        f"{op_motif['template']} anchored {ref} but does not own "
                        f"{missing} of its stage network (feedback "
                        f"{net['feedback']}); they are drawn by "
                        + _owners_text({m: owned_by[m] for m in missing}),
                        motif=op_motif["template"], missing=missing,
                        owners={m: owned_by[m] for m in missing}))
            for m in net["members"]:
                bad = sorted({t for t in owned_by[m]
                              if not is_opamp_motif(t)})
                if bad:
                    findings.append(_finding(
                        "foreign_motif_on_opamp", "error", m,
                        f"{m} is in {ref}'s op-amp stage network but is owned by "
                        f"{', '.join(bad)}", motifs=bad, opamp=ref))

    findings.extend(_unclaimed_internal_nets(nl, engaged))
    findings.extend(_decoupler_on_signal(nl, engaged))
    findings.extend(
        _finding("empty_engagement", "warning", f"{e['template']}:{e.get('anchor_ref')}",
                 f"{e['template']} on {e.get('anchor_ref')} is reported engaged but "
                 "placed no part, handled no net and wired no pin",
                 motif=e["template"], anchor=e.get("anchor_ref"))
        for e in engaged
        if e["template"] not in _RECOGNIZER_ONLY
        and not (e.get("owns_refs") or e.get("owns_nets") or e.get("wired_pins")
                or e.get("holds_refs")))
    for ref, temps in sorted(owner.items()):
        if len(temps) > 1:
            findings.append(_finding(
                "contested_ref", "warning", ref,
                f"{ref} is placed by {len(temps)} motifs ({', '.join(temps)}); the "
                "last one's pose stands", motifs=temps))
    findings = _dedup(findings)
    return {"ok": not any(f["severity"] == "error" for f in findings),
            "findings": findings, "opamp_stages": stages}


def _owners_text(owned_by: dict) -> str:
    parts = [f"{m}: {', '.join(t) if t else 'generic'}" for m, t in owned_by.items()]
    return "; ".join(parts) if parts else "nothing"


def _unclaimed_internal_nets(nl: _Netlist, engaged: list) -> list[dict]:
    out = []
    for e in engaged:
        if e["template"] in _NEUTRAL_MOTIFS or not e.get("owns_refs"):
            continue
        refs = set(e["owns_refs"]) | {e.get("anchor_ref")}
        done = set(e.get("owns_nets", ())) | set(e.get("partial_nets", ()))
        for net, nodes in sorted(nl.nodes.items()):
            if net in done or len(nodes) < 2 or nl.is_rail(net):
                continue
            node_refs = {r for r, _p in nodes}
            # It must touch at least one OWNED part (not only the anchor's own
            # pins, e.g. an op-amp's unity short is the anchor's business).
            if node_refs <= refs and node_refs & set(e["owns_refs"]):
                out.append(_finding(
                    "unclaimed_internal_net", "warning", net,
                    f"{e['template']} on {e.get('anchor_ref')} owns every part on "
                    f"net {net} ({sorted(node_refs)}) but neither wired nor "
                    "handled it, so Layer 1 labels it inside the motif",
                    motif=e["template"], anchor=e.get("anchor_ref")))
    return out


def _decoupler_on_signal(nl: _Netlist, engaged: list) -> list[dict]:
    out = []
    for e in engaged:
        if e["template"] not in ("decoupler", "bypass_rail"):
            continue
        for ref in e.get("owns_refs", ()):
            if nl.passive.get(ref) != "C":
                continue
            nets = [n for (r, _p), n in nl.net_of.items() if r == ref]
            supply = [n for n in nets if nl.is_rail(n) and not _is_ground(n)]
            if supply:
                continue
            # A cap whose node reaches only IC / connector pins (a 555's CV, a
            # reference's NR pin) is pin-local: the decoupler's pose suits it.
            # One whose node reaches another passive is a filter node.
            sig = [n for n in nets if not nl.is_rail(n)]
            others = {r for n in sig for r, _p in nl.nodes.get(n, []) if r != ref}
            pin_local = not (others & set(nl.passive))
            out.append(_finding(
                "decoupler_on_signal_cap", "warning" if pin_local else "error", ref,
                f"{e['template']} took {ref}, whose nets {sorted(nets)} carry no "
                "supply rail: " + ("a pin-local cap, posed like a bypass cap"
                                   if pin_local else
                                   f"a signal-path cap (its node also reaches "
                                   f"{sorted(others)}), not a bypass cap"),
                motif=e["template"], nets=sorted(nets), pin_local=pin_local))
    return out


def _dedup(findings: list[dict]) -> list[dict]:
    seen, out = set(), []
    for f in findings:
        key = (f["kind"], f["subject"], f["detail"])
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out


def summarize(audit: dict) -> list[str]:
    """One line per finding, for warnings and console reports."""
    return [f"motif_audit {f['severity']}: [{f['kind']}] {f['detail']}"
            for f in audit.get("findings", [])]

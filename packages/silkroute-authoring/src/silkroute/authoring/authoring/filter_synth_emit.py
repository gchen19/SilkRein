"""Circuit-spec and SPICE-deck emission for passive and active realizations.

Split out of :mod:`filter_synthesis` (SR-1681); re-exported there.
"""
from __future__ import annotations

from silkroute.analysis.authoring.filter_synth_values import (
    format_value,
)

# --- circuit-spec / SPICE emission ---------------------------------------------

# The synthesizers' generic op-amp (#191). A stock op-amp symbol, not the
# ``Connector_Generic:Conn_01x08`` fallback ``DEFAULT_SYMBOL_FOR_FOOTPRINT``
# gives an SOIC-8 of unknown function: the Layer-2 op-amp recognizers read pin
# NAMES and TYPES (``+``/``-`` inputs, ``output``, ``power_in``), which a
# connector's eight passive pins do not have, so with it no op-amp motif can
# fire. It is a SINGLE op-amp on purpose: a dual (LM358) leaves its second gate
# unplaced, and every build then carries ERC ``missing_unit`` +
# ``missing_input_pin`` warnings. OPA197xD is the standard single-op-amp SOIC-8
# pinout (2=-IN, 3=+IN, 4=V-, 6=OUT, 7=V+; 1/5/8 are ``no_connect`` pins, which
# ERC leaves alone). The part is still modelled by the generic
# ``kicad_builtin_opamp`` macro-model, and its value stays ``OPAMP``.
GENERIC_OPAMP_SYMBOL = "Amplifier_Operational:OPA197xD"

# Pad of each op-amp role on GENERIC_OPAMP_SYMBOL. Every emitter wires by role
# through this table, so a symbol change is a one-place edit.
OPAMP_PAD = {"in+": "3", "in-": "2", "vcc": "7", "vee": "4", "out": "6"}

_OPAMP_SPICE = {
    "device": "SUBCKT",
    "name": "kicad_builtin_opamp",
    "library": "kicad_builtin",
    "pins": " ".join(f"{pad}={role}" for role, pad in OPAMP_PAD.items()),
}


def _emit_element(parts: list, el: dict, x: float):
    if el["type"] == "L":
        ref = f"L{sum(1 for p in parts if p['ref'][0] == 'L') + 1}"
        sym, fp = "Device:L", "0805"
    else:
        ref = f"C{sum(1 for p in parts if p['ref'][0] == 'C') + 1}"
        sym, fp = "Device:C", "0603"
    parts.append({"ref": ref, "value": format_value(el["value"]),
                  "footprint": fp, "symbol": sym, "at_mm": [x, 50.0]})
    return ref, x + 10.0


def _passive_circuit_spec(branches: list, r0_in: float, r0_out: float,
                          include_terminations: bool) -> dict:
    parts: list = []
    nets: dict = {}

    def net(name):
        return nets.setdefault(name, [])

    n_series = sum(1 for b in branches if b["position"] == "series")
    # Live (top-rail) nodes: input first, a new node after each series
    # branch, last one named OUT. A ladder with no series branch is a
    # single-node filter: the port node is OUT for source and load both.
    if n_series == 0:
        live = ["OUT"]
    else:
        live = ["IN"] + [f"N{i}" for i in range(1, n_series)] + ["OUT"]
    x = 100.0
    node_idx = 0
    for k, br in enumerate(branches):
        cur = live[node_idx]
        if br["position"] == "series":
            nxt = live[node_idx + 1]
            if br["connection"] == "series":
                inner = cur
                for j, el in enumerate(br["elements"]):
                    nxt_j = nxt if j == len(br["elements"]) - 1 else f"M{k+1}_{j+1}"
                    ref, x = _emit_element(parts, el, x)
                    net(inner).append([ref, "1"])
                    net(nxt_j).append([ref, "2"])
                    inner = nxt_j
            else:
                for el in br["elements"]:
                    ref, x = _emit_element(parts, el, x)
                    net(cur).append([ref, "1"])
                    net(nxt).append([ref, "2"])
            node_idx += 1
        else:
            if br["connection"] == "series" and len(br["elements"]) > 1:
                inner = cur
                for j, el in enumerate(br["elements"]):
                    nxt_j = "GND" if j == len(br["elements"]) - 1 else f"S{k+1}_{j+1}"
                    ref, x = _emit_element(parts, el, x)
                    net(inner).append([ref, "1"])
                    net(nxt_j).append([ref, "2"])
                    inner = nxt_j
            else:
                for el in br["elements"]:
                    ref, x = _emit_element(parts, el, x)
                    net(cur).append([ref, "1"])
                    net("GND").append([ref, "2"])
    if include_terminations:
        parts.append({"ref": "RS1", "value": format_value(r0_in),
                      "footprint": "0603", "symbol": "Device:R",
                      "at_mm": [90.0, 50.0]})
        net("SRC").append(["RS1", "1"])
        net(live[0]).append(["RS1", "2"])
        parts.append({"ref": "RL1", "value": format_value(r0_out),
                      "footprint": "0603", "symbol": "Device:R",
                      "at_mm": [x, 50.0]})
        net("OUT").append(["RL1", "1"])
        net("GND").append(["RL1", "2"])
    return {"parts": parts,
            "nets": [{"name": n, "nodes": v} for n, v in nets.items()]}


def _active_circuit_spec(stages: list) -> dict:
    """Cascade of RC / Sallen-Key / MFB stages as a buildable spec."""
    parts: list = []
    nets: dict = {}
    x = 100.0

    def net(name):
        return nets.setdefault(name, [])

    def add(prefix: str, idx: int, value: float):
        nonlocal x
        ref = f"{prefix}{idx}"
        sym = "Device:R" if prefix == "R" else "Device:C"
        parts.append({"ref": ref, "value": format_value(value),
                      "footprint": "0603", "symbol": sym, "at_mm": [x, 60.0]})
        x += 8.0
        return ref

    r_idx = c_idx = u_idx = 0
    node_in = "IN"
    for si, st in enumerate(stages):
        node_out = "OUT" if si == len(stages) - 1 else f"ST{si + 1}"
        comp = st["components"]
        t = st["type"]
        if t.startswith("rc_"):
            r_idx += 1
            c_idx += 1
            r = add("R", r_idx, comp["R1"])
            c = add("C", c_idx, comp["C1"])
            if t == "rc_lowpass":
                net(node_in).append([r, "1"])
                net(node_out).append([r, "2"])
                net(node_out).append([c, "1"])
                net("GND").append([c, "2"])
            else:
                net(node_in).append([c, "1"])
                net(node_out).append([c, "2"])
                net(node_out).append([r, "1"])
                net("GND").append([r, "2"])
            node_in = node_out
            continue
        u_idx += 1
        u = f"U{u_idx}"
        parts.append({"ref": u, "value": "OPAMP",
                      "symbol": GENERIC_OPAMP_SYMBOL,
                      "footprint": "SOIC-8", "at_mm": [x, 60.0],
                      "spice": dict(_OPAMP_SPICE)})
        x += 14.0
        net("VCC").append([u, OPAMP_PAD["vcc"]])
        net("VEE").append([u, OPAMP_PAD["vee"]])
        a = f"A{si + 1}"
        if t == "sallen_key_lp":
            r_idx += 1; r1 = add("R", r_idx, comp["R1"])
            r_idx += 1; r2 = add("R", r_idx, comp["R2"])
            c_idx += 1; c1 = add("C", c_idx, comp["C1"])
            c_idx += 1; c2 = add("C", c_idx, comp["C2"])
            b = f"B{si + 1}"
            net(node_in).append([r1, "1"]); net(a).append([r1, "2"])
            net(a).append([r2, "1"]); net(b).append([r2, "2"])
            net(a).append([c1, "1"]); net(node_out).append([c1, "2"])
            net(b).append([c2, "1"]); net("GND").append([c2, "2"])
            net(b).append([u, OPAMP_PAD["in+"]])            # +in
            net(node_out).append([u, OPAMP_PAD["in-"]])     # −in ← out (unity follower)
            net(node_out).append([u, OPAMP_PAD["out"]])
        elif t == "sallen_key_hp":
            c_idx += 1; c1 = add("C", c_idx, comp["C1"])
            c_idx += 1; c2 = add("C", c_idx, comp["C2"])
            r_idx += 1; r1 = add("R", r_idx, comp["R1"])
            r_idx += 1; r2 = add("R", r_idx, comp["R2"])
            b = f"B{si + 1}"
            net(node_in).append([c1, "1"]); net(a).append([c1, "2"])
            net(a).append([c2, "1"]); net(b).append([c2, "2"])
            net(a).append([r1, "1"]); net(node_out).append([r1, "2"])
            net(b).append([r2, "1"]); net("GND").append([r2, "2"])
            net(b).append([u, OPAMP_PAD["in+"]])
            net(node_out).append([u, OPAMP_PAD["in-"]])
            net(node_out).append([u, OPAMP_PAD["out"]])
        elif t == "mfb_lp":
            r_idx += 1; r1 = add("R", r_idx, comp["R1"])
            r_idx += 1; r2 = add("R", r_idx, comp["R2"])
            r_idx += 1; r3 = add("R", r_idx, comp["R3"])
            c_idx += 1; c1 = add("C", c_idx, comp["C1"])
            c_idx += 1; c2 = add("C", c_idx, comp["C2"])
            inv = f"V{si + 1}"
            net(node_in).append([r1, "1"]); net(a).append([r1, "2"])
            net(a).append([r2, "1"]); net(node_out).append([r2, "2"])
            net(a).append([r3, "1"]); net(inv).append([r3, "2"])
            net(a).append([c1, "1"]); net("GND").append([c1, "2"])
            net(inv).append([c2, "1"]); net(node_out).append([c2, "2"])
            net(inv).append([u, OPAMP_PAD["in-"]])
            net("GND").append([u, OPAMP_PAD["in+"]])
            net(node_out).append([u, OPAMP_PAD["out"]])
        elif t == "mfb_bp":
            r_idx += 1; r1 = add("R", r_idx, comp["R1"])
            r_idx += 1; r2 = add("R", r_idx, comp["R2"])
            r_idx += 1; r3 = add("R", r_idx, comp["R3"])
            c_idx += 1; c1 = add("C", c_idx, comp["C1"])
            c_idx += 1; c2 = add("C", c_idx, comp["C2"])
            inv = f"V{si + 1}"
            net(node_in).append([r1, "1"]); net(a).append([r1, "2"])
            net(a).append([r3, "1"]); net("GND").append([r3, "2"])
            net(a).append([c1, "1"]); net(inv).append([c1, "2"])
            net(a).append([c2, "1"]); net(node_out).append([c2, "2"])
            net(inv).append([r2, "1"]); net(node_out).append([r2, "2"])
            net(inv).append([u, OPAMP_PAD["in-"]])
            net("GND").append([u, OPAMP_PAD["in+"]])
            net(node_out).append([u, OPAMP_PAD["out"]])
        node_in = node_out
    return {"parts": parts,
            "nets": [{"name": n, "nodes": v} for n, v in nets.items()]}


def _spice_deck(result: dict) -> str:
    """A standalone .cir for ngspice round-trip via ``simulation.simulate``.

    Active decks reference ``kicad_builtin_opamp`` — pass
    ``models=["opamp"]`` to ``simulate`` so the ``.include`` is spliced.
    Probe ``OUT``.
    """
    spec = result["circuit_spec"]
    lines = [f".title synthesized {result['request']['family']} "
             f"{result['request']['kind']}"]

    def node(n):
        return "0" if n == "GND" else n

    net_names = {n["name"] for n in spec["nets"]}
    pin_nets = {}
    for netd in spec["nets"]:
        for ref, pad in netd["nodes"]:
            pin_nets[(ref, pad)] = netd["name"]
    for part in spec["parts"]:
        ref = part["ref"]
        if part.get("spice"):
            pmap = {}
            for tok in part["spice"]["pins"].split():
                pad, role = tok.split("=")
                pmap[role] = node(pin_nets.get((ref, pad), "0"))
            lines.append(
                f"X{ref} {pmap['in+']} {pmap['in-']} {pmap['vcc']} "
                f"{pmap['vee']} {pmap['out']} {part['spice']['name']}"
            )
        else:
            n1 = node(pin_nets.get((ref, "1"), "0"))
            n2 = node(pin_nets.get((ref, "2"), "0"))
            lines.append(f"{ref} {n1} {n2} {part['value']}")
    if result["request"]["topology"] == "passive_lc":
        innode = "IN" if "IN" in net_names else "OUT"
        if not any(p["ref"] == "RS1" for p in spec["parts"]):
            rload = result.get("load_ohm") or result["request"]["impedance_ohm"]
            lines.append(f"RS1 SRC {innode} {result['request']['impedance_ohm']}")
            lines.append(f"RL1 OUT 0 {rload}")
        lines.append("VIN SRC 0 DC 0 AC 1")
    else:
        lines.append("VIN IN 0 DC 0 AC 1")
        lines.append("VCC VCC 0 DC 15")
        lines.append("VEE VEE 0 DC -15")
    lines.append(".end")
    return "\n".join(lines) + "\n"

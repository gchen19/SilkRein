"""SR-1922 — map each net node's SYMBOL pin to the footprint PAD it lands on.

A spec names a net node by the symbol's pin number (``("Q1", "G")``), and the
board emitter used to bind that string to a pad of the same name. KiCad's
generic discretes number their pins with letters — ``Device:Q_NMOS`` /
``Q_PMOS`` are ``G``/``D``/``S``, ``Device:Q_NPN`` / ``Q_PNP`` are
``B``/``C``/``E`` — while the footprints they sit on number their pads
(``SOT-23`` is ``1``/``2``/``3``). No pad matched, every pad went out on net 0,
and the build said ``ok`` with no warning: the part shipped fully disconnected.

This pass runs once, at the top of ``build_pcb``, on the BOARD's copy of the
circuit (the schematic keeps the symbol pin numbers it was given). For every
node whose pin is not a pad of the part's footprint it tries, in order:

1. the part's own ``pin_map`` (``{"G": "1", "S": "2", "D": "3"}``) — the
   author's statement, always wins;
2. the JEDEC SOT-23-family transistor pinout — ``G=1 S=2 D=3`` for a FET,
   ``B=1 E=2 C=3`` for a BJT. This is the pinout of essentially every SOT-23 /
   SOT-323 / SOT-416 MOSFET and BJT (BSS138, 2N7002, AO3401A, MMBT3904,
   BC847 …). It is an ASSUMPTION about the part, so every use is warned and
   listed — a part that differs needs a ``pin_map``.

A node neither resolves is never dropped silently: it gets a warning naming
the pad set, and ``build_pcb``'s result lists it under
``pin_pad_map["unresolved"]``.
"""
from __future__ import annotations

import re
from dataclasses import replace

from silkroute.parts.authoring.pcb.footprint_registry import catalog_entry

# The transistor pinout shared by the SOT-23 family (JEDEC TO-236): pad 1 is the
# control terminal, pad 2 the return, pad 3 the output.
SOT23_FET_PADS = {"G": "1", "S": "2", "D": "3"}
SOT23_BJT_PADS = {"B": "1", "E": "2", "C": "3"}
_SOT23_FAMILY = re.compile(r"^(SOT-23|SOT-323|SOT-416|SC-70|SC-75)(?![-_]?[4-9])",
                           re.IGNORECASE)


def footprint_pad_names(part) -> set[str] | None:
    """The part's footprint pad numbers, or ``None`` when the catalog cannot say."""
    try:
        return {str(p[0]) for p in catalog_entry(part)["pads"]}
    except Exception:
        return None


def _is_sot23_family(footprint: str, pads: set[str]) -> bool:
    base = footprint.rsplit(":", 1)[-1]
    return pads == {"1", "2", "3"} and bool(_SOT23_FAMILY.match(base))


def _convention_for(part, pins: set[str], pads: set[str]) -> dict[str, str] | None:
    """The SOT-23 transistor pinout for this part's letter pins, or ``None``."""
    if not _is_sot23_family(part.footprint or "", pads):
        return None
    letters = {p.upper() for p in pins}
    fet, bjt = letters & set(SOT23_FET_PADS), letters & set(SOT23_BJT_PADS)
    if fet and not bjt:
        return SOT23_FET_PADS
    if bjt and not fet:
        return SOT23_BJT_PADS
    return None    # neither, or a mix: no pinout is safe to assume


def _part_mapping(part, pins: set[str], pads: set[str]):
    """``(pin → pad, source)`` for the off-footprint ``pins`` of one part."""
    explicit = {str(k): str(v) for k, v in (getattr(part, "pin_map", None) or {}).items()}
    convention = _convention_for(part, pins - set(explicit), pads) or {}
    mapping: dict[str, str] = {}
    source: dict[str, str] = {}
    for pin in sorted(pins):
        if pin in explicit:
            mapping[pin], source[pin] = explicit[pin], "pin_map"
        elif pin.upper() in convention:
            mapping[pin], source[pin] = convention[pin.upper()], "sot23_convention"
    return mapping, source


def package_pin_numbers(part, symbol_pins) -> dict[str, str]:
    """``{symbol pin → pad}`` for every pin of ``part``'s symbol that its footprint
    does not number, by the SAME rule :func:`resolve_pin_pads` binds the board's
    nodes with (SR-2282: the schematic renumbers its copy of the symbol from this,
    so schematic and board cannot disagree). A pin with no pad is left out; an
    unknown footprint gives ``{}``."""
    pads = footprint_pad_names(part)
    if not pads:
        return {}
    off = {str(p) for p in symbol_pins if str(p) not in pads}
    if not off:
        return {}
    mapping, _source = _part_mapping(part, off, pads)
    return {pin: pad for pin, pad in mapping.items() if pad in pads}


def resolve_pin_pads(circuit, warnings_out: list) -> tuple:
    """Rewrite every net node onto a pad of its part's footprint (see module doc).

    Returns ``(circuit, report)``. ``report`` is ``{"mapped": [...],
    "unresolved": [...]}`` — each entry ``{ref, pin, pad?, net, source?,
    footprint, pads?}`` — or ``None`` when every node already names a pad (the
    circuit is then returned unchanged, so such a board is byte-identical)."""
    parts = {p.ref: p for p in circuit.parts}
    pads_of: dict[str, set[str] | None] = {}
    off: dict[str, set[str]] = {}
    for net in circuit.nets:
        for ref, pin in net.nodes:
            part = parts.get(ref)
            if part is None:
                continue
            if ref not in pads_of:
                pads_of[ref] = footprint_pad_names(part)
            pads = pads_of[ref]
            if pads is not None and str(pin) not in pads:
                off.setdefault(ref, set()).add(str(pin))
    if not off:
        return circuit, None

    plan = {ref: _part_mapping(parts[ref], pins, pads_of[ref])
            for ref, pins in off.items()}
    mapped: list[dict] = []
    unresolved: list[dict] = []

    def _node(ref: str, pin: str, net_name: str) -> str:
        if pin not in off.get(ref, ()):
            return pin
        mapping, source = plan[ref]
        pads = pads_of[ref]
        pad = mapping.get(pin)
        if pad is not None and pad in pads:
            mapped.append({"ref": ref, "pin": pin, "pad": pad, "net": net_name,
                           "source": source[pin], "footprint": parts[ref].footprint})
            return pad
        unresolved.append({"ref": ref, "pin": pin, "net": net_name,
                           "footprint": parts[ref].footprint,
                           "pads": sorted(pads, key=_pad_sort_key),
                           **({"pin_map_pad": pad} if pad is not None else {})})
        return pin

    new_nets = []
    for net in circuit.nets:
        nodes = [(ref, _node(ref, str(pin), net.name)) for ref, pin in net.nodes]
        new_nets.append(replace(net, nodes=nodes,
                                driver=_remap_endpoint(net.driver, plan, pads_of, off),
                                consumers=[_remap_endpoint(c, plan, pads_of, off)
                                           for c in net.consumers]))
    warnings_out.extend(pin_pad_warnings(mapped, unresolved))
    return replace(circuit, nets=new_nets), {"mapped": mapped, "unresolved": unresolved}


def _remap_endpoint(endpoint, plan, pads_of, off):
    """A ``"<ref>/<pin>"`` driver/consumer string, moved onto its pad too."""
    if not endpoint or "/" not in endpoint:
        return endpoint
    ref, pin = endpoint.split("/", 1)
    if pin not in off.get(ref, ()):
        return endpoint
    pad = plan[ref][0].get(pin)
    return f"{ref}/{pad}" if pad is not None and pad in pads_of[ref] else endpoint


def _pad_sort_key(pad: str):
    return (0, int(pad), "") if pad.isdigit() else (1, 0, pad)


def pin_pad_warnings(mapped: list[dict], unresolved: list[dict]) -> list[str]:
    """One line per part that took the SOT-23 convention (it is an assumption
    about the part) and one per node that reached no pad (it ships unconnected)."""
    out: list[str] = []
    assumed: dict[str, list[dict]] = {}
    for m in mapped:
        if m["source"] == "sot23_convention":
            assumed.setdefault(m["ref"], []).append(m)
    for ref, ms in assumed.items():
        pairs = " ".join(f"{m['pin']}={m['pad']}" for m in
                         sorted(ms, key=lambda m: _pad_sort_key(m["pad"])))
        out.append(
            f"{ref}: symbol pins are letters but footprint {ms[0]['footprint']} "
            f"numbers its pads — bound by the SOT-23 transistor pinout {pairs}; "
            f"give the part a pin_map if its datasheet differs")
    lost: dict[str, list[dict]] = {}
    for u in unresolved:
        lost.setdefault(u["ref"], []).append(u)
    for ref, us in lost.items():
        nodes = ", ".join(
            f"{u['pin']} ({u['net']}"
            + (f"; pin_map pad {u['pin_map_pad']!r} does not exist" if "pin_map_pad" in u
               else "") + ")"
            for u in us)
        pads = us[0]["pads"]
        shown = ",".join(pads[:12]) + (f",… ({len(pads)} pads)" if len(pads) > 12 else "")
        out.append(
            f"{ref}: footprint {us[0]['footprint']} has no pad for symbol pin(s) "
            f"{nodes} — pads are {shown}; those nodes are NOT connected on the "
            f"board. Give the part a pin_map (symbol pin → pad)")
    return out

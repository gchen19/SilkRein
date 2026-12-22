"""The spec-check rules that read a spec's keys, polarities and pin names (#366).

* ``spec.unknown_key`` — a key nothing reads. ``parse_spec`` takes the keys it knows and
  ignores the rest, so ``"diretcion": "out"`` was the same as no direction at all.
* ``parts.polarity_suspect`` — an LED that can only be drawn backwards: its anode on
  ground, or its cathode on a positive supply.
* ``parts.strip_without_pin_names`` — an IC drawn as a generic connector strip, so the
  sheet shows bare pad numbers.

Each function returns rows of ``{rule, message, refs, nets}``; :mod:`.spec_check` turns
them into findings.
"""
from __future__ import annotations

import difflib

#: The keys each level of a spec has a reader for. A key added to a reader must be added
#: here: ``test_build_checks_spec_rules`` reads the parsers and fails on a missing one.
TOP_KEYS = frozenset({
    "parts", "nets", "board", "sheets", "clusters", "draw", "rf", "metadata",
    "annotations", "junctions", "placement_prefs", "isolation", "review_strictness",
    "synth_ic_symbols",
})
PART_KEYS = frozenset({
    "ref", "value", "footprint", "symbol", "unit", "at_mm", "rotation_deg", "sch_at_mm",
    "sch_rotation_deg", "pcb_at_mm", "pcb_rotation_deg", "layer", "edge", "sheet",
    "subsystem", "role", "purpose", "placement_hint", "criticality", "decouples",
    "properties", "dnp", "spice", "label_pins", "pin_labels", "pin_map",
    "isolation_domain", "isolation_rating", "ratings",
    "mpn", "manufacturer", "datasheet_url",
})
NET_KEYS = frozenset({
    "name", "nodes", "net_style", "direction", "purpose", "show_purpose", "length_class",
    "driver", "consumers", "current_a", "pwr_flag", "driven_external", "isolation_domain",
})
#: Blocks read one level down. ``sheets``, ``clusters`` and ``ratings`` refuse an unknown
#: key themselves, and the build's ``draw`` report names one in a ``draw`` entry.
BLOCK_KEYS: dict[str, frozenset[str]] = {
    "board": frozenset({
        "layers", "size_mm", "outline_polygon", "origin_mm", "mounting_holes", "fiducials",
        "keepouts", "stackup", "fab_stackup", "stackup_source", "design_rules",
        "fab_profile", "controlled_impedance", "impedance_targets", "impedance_solve",
        "density", "tech_class", "target_thickness_mm", "copper_weight_oz",
        "inner_copper_weight_oz", "surface_finish", "mask_thickness_mm", "mask_epsilon_r",
        "mask_over_laminate_mm", "backside_decouplers", "backside_decoupler_plan",
        "ground_pour",
    }),
    "metadata": frozenset({"title", "date", "rev", "company", "comments"}),
    "placement_prefs": frozenset({
        "density", "silk_room", "edge_connectors", "keep_together", "group_by",
        "reseat_decouplers",
    }),
    "annotations": frozenset({
        "text", "at_mm", "rotation_deg", "style", "size_mm", "font_size_mm",
    }),
    "isolation": frozenset({"pairs"}),
}
#: Keys this repo's own extraction and sourcing tools write on a circuit: no typo of an
#: author's, whether or not the build reads them.
TOOL_KEYS: dict[str, frozenset[str]] = {
    "top": frozenset({
        "part_number", "topology", "primary_part", "application_variant", "io_ports",
        "recommended_values", "design_dependent_values", "source_pages", "draft",
        "draft_notice", "notes",
    }),
    "part": frozenset({"type", "package", "unit_price", "stock"}),
    "net": frozenset({"confidence"}),
}


def _unknown(entry, known: frozenset[str]) -> list[str]:
    """The keys of ``entry`` not in ``known``; a leading ``_`` marks a comment."""
    if not isinstance(entry, dict):
        return []
    return [k for k in entry if isinstance(k, str) and k not in known
            and not k.startswith("_")]


def _suggest(key: str, known: frozenset[str]) -> str:
    near = difflib.get_close_matches(key.lower(), sorted(known), n=1, cutoff=0.7)
    return f" Did you mean {near[0]!r}?" if near else ""


def _key_row(level: str, key: str, known: frozenset[str], *, refs=(), nets=()) -> dict:
    names = [*refs, *nets]
    more = f" and {len(names) - 5} more" if len(names) > 5 else ""
    where = f" on {', '.join(names[:5])}{more}" if names else ""
    return {"rule": "spec.unknown_key",
            "message": f"{level} key {key!r}{where} is read by nothing, so the build ignores "
                       f"it.{_suggest(key, known)} Correct or remove it; a key that starts "
                       "with '_' is a comment.",
            "refs": refs, "nets": nets}


def _named(entries, known: frozenset[str], name_key: str) -> dict[str, list[str]]:
    """``{unknown key: [the ref or name of each entry that has it]}``."""
    out: dict[str, list[str]] = {}
    for i, entry in enumerate(entries if isinstance(entries, list) else ()):
        for key in _unknown(entry, known):
            out.setdefault(key, []).append(str(entry.get(name_key) or f"#{i}"))
    return out


def unknown_keys(spec) -> list[dict]:
    """``spec.unknown_key`` rows: one per key per level."""
    if not isinstance(spec, dict):
        return []
    out = [_key_row("top-level", k, TOP_KEYS)
           for k in _unknown(spec, TOP_KEYS | TOOL_KEYS["top"])]
    out += [_key_row("part", k, PART_KEYS, refs=refs) for k, refs in _named(
        spec.get("parts"), PART_KEYS | TOOL_KEYS["part"], "ref").items()]
    out += [_key_row("net", k, NET_KEYS, nets=names) for k, names in _named(
        spec.get("nets"), NET_KEYS | TOOL_KEYS["net"], "name").items()]
    for block, known in BLOCK_KEYS.items():
        raw = spec.get(block)
        rows = raw if isinstance(raw, list) else [raw]
        keys = dict.fromkeys(k for r in rows for k in _unknown(r, known))
        out += [_key_row(block, k, known) for k in keys]
    return out


# --- LED polarity ------------------------------------------------------------------

def _pin_names(part, lib_symbols: dict) -> dict[str, str]:
    """``{pad: "K" | "A"}`` of a two-pin LED, else ``{}``. ``Device:LED*`` and
    ``Device:D*`` number the cathode 1 and the anode 2; a symbol the spec carries itself
    is read instead."""
    from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for
    lib_id = part.symbol or default_symbol_for(part.ref, part.footprint)
    lib, _, name = lib_id.partition(":")
    if lib_id in lib_symbols:
        from silkroute.parts.authoring.symbol_lib import parse_pins_from_symbol_block
        pins = parse_pins_from_symbol_block(lib_symbols[lib_id])
        names = {str(p["number"]): str(p["name"]).upper() for p in pins}
    elif lib == "Device" and (name == "D" or name.startswith(("D_", "LED"))):
        names = {"1": "K", "2": "A"}
    else:
        return {}
    said = f"{name} {part.value} {part.footprint}".upper()
    return names if "LED" in said and sorted(names.values()) == ["A", "K"] else {}


def _reach(net: str, ref: str, nodes_of: dict, nets_of: dict) -> tuple[str, str]:
    """``(net, resistor)`` one series resistor beyond ``net``, seen from LED ``ref``;
    ``("", "")`` when the net has any other pin on it."""
    others = [r for r, _pad in nodes_of[net] if r != ref]
    if len(others) != 1 or not others[0].startswith("R") or len(nodes_of[net]) != 2:
        return "", ""
    pads = nets_of[others[0]]
    if len(pads) != 2:
        return "", ""
    far = [n for n in pads.values() if n != net]
    return (far[0], others[0]) if len(far) == 1 else ("", "")


def _is_negative(net: str) -> bool:
    u = net.upper()
    return u.startswith(("-", "VEE", "V-", "VNEG", "NEG"))


def is_positive_supply(net: str) -> bool:
    """``net`` is named like a rail above ground."""
    from silkroute.core.authoring.sch.net_roles import is_ground_net
    from silkroute.schematic.authoring.sch_gd.bypass_bank import _is_supply_name
    return bool(net) and not is_ground_net(net) and not _is_negative(net) \
        and _is_supply_name(net)


def _led_fault(k: list[tuple[str, str]], a: list[tuple[str, str]]) -> str:
    """What is wrong with an LED whose cathode and anode reach these ``(net, through)``
    points, or ``""``."""
    from silkroute.core.authoring.sch.net_roles import is_ground_net

    def said(point):
        return f"{point[0]!r}" + (f" through {point[1]}" if point[1] else "")
    grounded = next((p for p in a if is_ground_net(p[0])), None)
    if grounded and not any(is_ground_net(n) or _is_negative(n) for n, _r in k):
        return f"its anode (A) is on ground {said(grounded)}"
    fed = next((p for p in k if is_positive_supply(p[0])), None)
    # any anode net that might be a rail of its own keeps the rule quiet
    if fed and not any(is_positive_supply(n) or n.upper().startswith(("V", "+"))
                       for n, _r in a if n):
        return f"its cathode (K) is on the supply {said(fed)}"
    return ""


def polarity_suspects(circuit, lib_symbols: dict) -> list[dict]:
    """``parts.polarity_suspect`` rows. Only LEDs are judged: a rectifier, TVS or Zener
    is meant to be reverse-biased. One two-pin series resistor is walked on each side."""
    nodes_of = {n.name: list(dict.fromkeys(n.nodes)) for n in circuit.nets}
    nets_of: dict[str, dict[str, str]] = {}
    for name, nodes in nodes_of.items():
        for ref, pad in nodes:
            nets_of.setdefault(ref, {})[str(pad)] = name
    out: list[dict] = []
    for part in circuit.parts:
        pads = nets_of.get(part.ref, {})
        names = _pin_names(part, lib_symbols)
        if not names or set(pads) != set(names):
            continue
        side = {names[pad]: net for pad, net in pads.items()}
        reach = {s: [(net, ""), _reach(net, part.ref, nodes_of, nets_of)]
                 for s, net in side.items()}
        fault = _led_fault(reach["K"], reach["A"])
        if fault:
            out.append({
                "rule": "parts.polarity_suspect",
                "message": f"LED {part.ref} looks reversed: {fault}, so no current can "
                           f"light it. Its cathode is on {side['K']!r} and its anode on "
                           f"{side['A']!r}; pad 1 of KiCad's LED symbols is the cathode "
                           "and pad 2 the anode. Swap the two nodes if that is not meant.",
                "refs": [part.ref], "nets": sorted(set(side.values()))})
    return out


# --- strips ------------------------------------------------------------------------

def strip_parts(circuit) -> list:
    """The ICs (``U*``) the build draws as a ``Connector_Generic:Conn_*`` strip, one entry
    per ref."""
    from silkroute.schematic.authoring.sch_gd.ic_symbol_synth import strip_ic_refs
    of = {p.ref: p for p in reversed(circuit.parts) if p.ref[:1] == "U"}
    refs = strip_ic_refs({"parts": [
        {"ref": r, "symbol": p.symbol, "footprint": p.footprint} for r, p in of.items()]})
    return [of[r] for r in sorted(refs)]


def unnamed_strips(spec: dict, circuit) -> list[dict]:
    """The ``parts.strip_without_pin_names`` row, at most one per spec. ``pin_labels`` is
    board silkscreen text and ``pin_map`` binds symbol pins to pads: neither names a pin on
    the sheet, so neither quiets this. ``synth_ic_symbols`` replaces the strips."""
    refs = [] if spec.get("synth_ic_symbols") else [p.ref for p in strip_parts(circuit)]
    if not refs:
        return []
    return [{"rule": "parts.strip_without_pin_names",
             "message": f"{len(refs)} IC(s) are drawn as a connector strip, so the sheet shows "
                        f"pad numbers and no pin names: {', '.join(refs)}. Give each a "
                        "\"symbol\" that names its pins (KiCad's own, or one under "
                        "\"_lib_symbols\").",
             "refs": refs, "nets": ()}]

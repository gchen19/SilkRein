"""SR-2282 — number a letter-pin discrete's schematic pins the way its footprint does.

KiCad's generic discretes number their pins with letters (``Device:Q_NMOS`` is
``G``/``D``/``S``, ``Device:Q_NPN`` is ``B``/``C``/``E``); the SOT-23 they sit on
numbers its pads ``1``/``2``/``3``. Since SR-1922 ``build_pcb`` binds each letter to
its pad (the part's ``pin_map``, else the SOT-23 transistor pinout —
:mod:`..pcb.pin_pad_map`). The schematic kept the letters, so nothing in it said
``G`` is pad 1: ``kicad-cli pcb drc --schematic-parity`` reported "No pad found
for pin G" per pin, and KiCad's *Update PCB from Schematic* would strip the nets.

This pass runs on the EMITTED sheet(s), after layout: for every symbol instance
whose footprint does not number some of its pins, it asks
:func:`..pcb.pin_pad_map.package_pin_numbers` — the same rule the board used —
for the pad of each, and points the instance at a copy of its ``lib_symbols``
entry whose pin NUMBERS are those pads. Pin NAMES (G/S/D), pin positions, body
graphics and every wire stay exactly as laid out; the pin numbers are hidden on
these symbols, so the drawing does not change. This is what KiCad's own old
``Device:Q_NMOS_GSD`` / ``Q_NPN_BEC`` symbols were, and the copy is named the
same way (``<lib>:<name>_<pins in pad order>``): a distinct, library-qualified
name, so ERC never compares it with the stock letter-numbered ``Device:Q_NMOS``
(``lib_symbol_mismatch``). The library lookup it cannot make is the
``lib_symbol_issues`` warning every emitted project already ignores.

The pin entries of the instance and the ``MCP_NetDriver`` / ``MCP_NetConsumers``
endpoints that name the part are renumbered with it, so the sheet still reads
back to the circuit the board was built from. A sheet with no such instance is
not rewritten at all (byte-identical).
"""
from __future__ import annotations

import re
from pathlib import Path

from silkrein.parts.authoring.pcb.pin_pad_map import package_pin_numbers
from silkrein.parts.authoring.symbol_lib import _matching_close, parse_pins_from_symbol_block

_INSTANCE = re.compile(r'\(symbol\s+\(lib_id\s+"([^"]+)"\)')
_LIB_SYMBOL = re.compile(r'\(symbol\s+"([^"]+)"')
_REFERENCE = re.compile(r'\(property\s+"Reference"\s+"([^"]*)"')
_NET_ENDPOINTS = re.compile(r'(\(property\s+"MCP_Net(?:Driver|Consumers):[^"]*"\s+")([^"]*)(")')


def _lib_symbol_blocks(text: str, start: int, end: int) -> dict[str, tuple[int, int]]:
    """``{lib_id: (line_start, end_incl_newline)}`` of the top-level entries of the
    ``(lib_symbols …)`` block spanning ``text[start:end]``."""
    blocks: dict[str, tuple[int, int]] = {}
    i = text.find("(", start + 1)
    while 0 <= i < end - 1:
        close = _matching_close(text, i)
        m = _LIB_SYMBOL.match(text, i)
        if m:
            line_start = text.rfind("\n", 0, i) + 1
            stop = close + 1 if text[close:close + 1] == "\n" else close
            blocks[m.group(1)] = (line_start, stop)
        i = text.find("(", close)
    return blocks


def _variant_name(lib_id: str, mapping: dict[str, str], taken) -> str:
    lib, _, name = lib_id.rpartition(":")
    by_pad = sorted(mapping.items(), key=lambda kv: (int(kv[1]) if kv[1].isdigit() else 10**9,
                                                     kv[1]))
    pads = [pad for _pin, pad in by_pad]
    if pads == [str(n) for n in range(1, len(pads) + 1)]:
        suffix = "".join(pin for pin, _pad in by_pad)          # Q_NMOS_GSD, Q_NPN_BEC
    else:
        suffix = "_".join(f"{pin}{pad}" for pin, pad in by_pad)
    base = f"{name}_{suffix}"
    cand, n = base, 2
    while f"{lib}:{cand}" in taken:
        cand, n = f"{base}_{n}", n + 1
    return f"{lib}:{cand}" if lib else cand


def _variant_block(block: str, lib_id: str, variant: str, mapping: dict[str, str]) -> str:
    """The ``lib_symbols`` entry ``block`` renamed to ``variant`` (header + unit
    sub-symbols, which KiCad binds by the bare-name prefix) with its pin numbers
    moved onto the pads."""
    old_bare, new_bare = lib_id.rpartition(":")[2], variant.rpartition(":")[2]
    out = block.replace(f'(symbol "{lib_id}"', f'(symbol "{variant}"', 1)
    # The unit suffix keeps a library called ``<name>_SYM`` out of the match (#693).
    out = re.sub(rf'\(symbol "{re.escape(old_bare)}(?=_\d+_\d+")',
                 lambda _m: f'(symbol "{new_bare}', out)
    return re.sub(r'(\(number\s+")([^"]+)(")',
                  lambda m: m.group(1) + mapping.get(m.group(2), m.group(2)) + m.group(3), out)


def symbol_renumbering(part, numbers) -> dict[str, str]:
    """``{pin number → pad}`` the sheet gives ``part``'s symbol (pins ``numbers``):
    :func:`..pcb.pin_pad_map.package_pin_numbers`, or ``{}`` when the result cannot
    be a symbol — two pins onto one pad, or onto a number another pin keeps (the
    board's own warnings name such a part). The ONE rule both the writer pass and
    the board-only prediction (:mod:`..spec_schematic_identity`) apply."""
    numbers = {str(n) for n in numbers}
    mapping = package_pin_numbers(part, numbers)
    new = list(mapping.values())
    if not mapping or len(set(new)) != len(new) or (numbers - set(mapping)) & set(new):
        return {}
    return mapping


def remap_endpoints(value: str, by_ref: dict[str, dict[str, str]]) -> str:
    """An ``MCP_NetDriver`` / ``MCP_NetConsumers`` value (``"<ref>/<pin>[,…]"``)
    with each renumbered part's pins moved onto their pads."""
    out = []
    for tok in value.split(","):
        ref, sep, pin = tok.partition("/")
        out.append(f"{ref}/{by_ref[ref].get(pin, pin)}" if sep and ref in by_ref else tok)
    return ",".join(out)


def is_endpoint_field(name: str) -> bool:
    return name.startswith(("MCP_NetDriver:", "MCP_NetConsumers:"))


def _plan(text: str, parts: dict, lib_blocks: dict, lib_end: int):
    """``[(start, end, ref, lib_id, mapping)]`` for each instance to renumber."""
    plan = []
    for m in _INSTANCE.finditer(text, lib_end):
        lib_id = m.group(1)
        span = lib_blocks.get(lib_id)
        if span is None:
            continue
        end = _matching_close(text, m.start())
        ref_m = _REFERENCE.search(text, m.start(), end)
        part = parts.get(ref_m.group(1)) if ref_m else None
        if part is None:
            continue
        numbers = [p["number"] for p in parse_pins_from_symbol_block(text[span[0]:span[1]])]
        mapping = symbol_renumbering(part, numbers)
        if not mapping:
            continue
        plan.append((m.start(), end, ref_m.group(1), lib_id, mapping))
    return plan


def _rewrite_text(text: str, parts: dict, renumbered: list) -> str:
    lib_start = text.find("(lib_symbols")
    if lib_start < 0:
        return text
    lib_end = _matching_close(text, lib_start)
    lib_blocks = _lib_symbol_blocks(text, lib_start, lib_end)
    plan = _plan(text, parts, lib_blocks, lib_end)
    if not plan:
        return text

    variants: dict[tuple, str] = {}
    by_ref: dict[str, dict[str, str]] = {}
    taken = set(lib_blocks)
    for _s, _e, ref, lib_id, mapping in plan:
        key = (lib_id, tuple(sorted(mapping.items())))
        if key not in variants:
            variants[key] = _variant_name(lib_id, mapping, taken)
            taken.add(variants[key])
        by_ref[ref] = mapping

    # Instances, back to front so earlier offsets stay valid.
    body = text
    seen_refs: set[str] = set()
    for start, end, ref, lib_id, mapping in reversed(plan):
        variant = variants[(lib_id, tuple(sorted(mapping.items())))]
        inst = body[start:end].replace(f'(lib_id "{lib_id}")', f'(lib_id "{variant}")', 1)
        inst = re.sub(r'(\(pin\s+")([^"]+)("\s)',
                      lambda m, mp=mapping: m.group(1) + mp.get(m.group(2), m.group(2))
                      + m.group(3), inst)
        body = body[:start] + inst + body[end:]
        if ref not in seen_refs:
            seen_refs.add(ref)
            renumbered.append({"ref": ref, "lib_id": lib_id, "variant": variant,
                               "pins": dict(sorted(mapping.items(),
                                                   key=lambda kv: kv[1]))})

    # The lib_symbols block: each variant right after its source entry; a source
    # no instance still uses is dropped (KiCad would keep an unused entry, but a
    # stock-named block nothing references is only noise).
    still_used = {m.group(1) for m in _INSTANCE.finditer(body, lib_end)}
    lib_text = text[lib_start:lib_end]
    for lib_id, (s, e) in sorted(lib_blocks.items(), key=lambda kv: -kv[1][0]):
        new_blocks = [_variant_block(text[s:e], lib_id, v, dict(k[1]))
                      for k, v in sorted(variants.items(), key=lambda kv: kv[1])
                      if k[0] == lib_id]
        if not new_blocks:
            continue
        keep = text[s:e] if lib_id in still_used else ""
        rs, re_ = s - lib_start, e - lib_start
        lib_text = lib_text[:rs] + keep + "".join(new_blocks) + lib_text[re_:]
    body = body[:lib_start] + lib_text + body[lib_end:]

    return _NET_ENDPOINTS.sub(
        lambda m: m.group(1) + remap_endpoints(m.group(2), by_ref) + m.group(3), body)


def renumber_package_pins(sch_paths, circuit) -> dict | None:
    """Rewrite each sheet in ``sch_paths`` in place (see module doc). Returns
    ``{"renumbered": [{ref, lib_id, variant, pins}], "files": [...]}`` naming what
    changed, or ``None`` when no sheet had a symbol to renumber (nothing written)."""
    parts = {p.ref: p for p in circuit.parts}
    renumbered: list[dict] = []
    files: list[str] = []
    for raw in sch_paths:
        path = Path(raw)
        if not path.is_file():
            continue
        text = path.read_text()
        new = _rewrite_text(text, parts, renumbered)
        if new != text:
            path.write_text(new)
            files.append(str(path))
    if not renumbered:
        return None
    renumbered.sort(key=lambda r: r["ref"])
    return {"renumbered": renumbered, "files": files}


def partition_circuit(circuit, report: dict | None):
    """``circuit`` with the nodes of every renumbered part on the pin numbers its
    sheet now carries — what the SR-1868 netlist-partition check compares the
    sheet's KiCad netlist with. ``None`` report: ``circuit`` itself."""
    if not report:
        return circuit
    from dataclasses import replace
    pins = {r["ref"]: r["pins"] for r in report["renumbered"]}

    def _node(ref, pin):
        return pins.get(ref, {}).get(str(pin), pin)

    def _endpoint(ep):
        if not ep or "/" not in ep:
            return ep
        ref, pin = ep.split("/", 1)
        return f"{ref}/{_node(ref, pin)}"

    nets = [replace(n, nodes=[(r, _node(r, p)) for r, p in n.nodes],
                    driver=_endpoint(n.driver),
                    consumers=[_endpoint(c) for c in n.consumers])
            for n in circuit.nets]
    return replace(circuit, nets=nets)

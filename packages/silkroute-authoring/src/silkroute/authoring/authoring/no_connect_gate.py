"""#620 — a net on a pin the symbol types ``no_connect`` is refused before the search.

KiCad never joins a pin of electrical type ``no_connect`` to the wire or label on its
tip: its netlist (10.0.9) puts the pin alone on ``unconnected-(U1-NC{slash}PA10-Pad21)``
and leaves the drawn net without it, whether the pin is hidden or not. No drawing fixes
that, so a spec net with such a pin and any other pin came out of the whole schematic
search as a ``net_split`` that told the caller to move parts. ERC only warns
(``no_connect_connected``).

The case that found it is ``MCU_ST_STM32G0:STM32G031K8Tx``: pins 19 ``NC/PA9`` and 21
``NC/PA10`` are typed ``no_connect``, and KiCad gives the ports on pins 22 ``PA9/PA11``
and 23 ``PA10/PA12``. The refusal names such pins, read from the symbol's pin names.

The pin is not retyped: the library says it is not connected, and only the part's
datasheet can say otherwise. A caller who has read it passes a corrected symbol.

A net of one pin is left alone: nothing is cut off from it.
"""
from __future__ import annotations

from silkroute.core.sch_build_error import SchematicBuildError

HINT = ("put the net on one of the pin's 'alternatives' if it has any; otherwise take the "
        "pin off the net, or, if the datasheet says the pin is bonded, use a symbol "
        "that gives it a real electrical type (extra_lib_symbols)")


def _ports(name: str) -> set[str]:
    """``"NC/PA9"`` -> ``{"PA9"}``: what a pin name offers besides "not connected"."""
    return {t for t in name.split("/") if t and t.upper() != "NC"}


def _alternatives(catalog, lib_id: str, ref: str, pin: str, net_of: dict) -> list[dict]:
    """The connectable pins of ``lib_id`` whose name shares a port with ``pin``'s."""
    wanted = _ports(catalog.pin_name(lib_id, pin))
    out = []
    for other in catalog.pin_numbers(lib_id):
        name = catalog.pin_name(lib_id, other)
        shared = sorted(wanted & _ports(name))
        if shared and catalog.pin_type(lib_id, other) != "no_connect":
            out.append({"pin": other, "name": name, "ports": shared,
                        "net": net_of.get((ref, other))})
    return out


def no_connect_pin_rows(circuit, extra_lib_symbols=None, stock_library_root=None) -> list[dict]:
    """One row per ``no_connect`` pin on a spec net of two or more pins, in spec order:
    ``net``, ``ref``, ``pin``, ``name``, ``symbol`` and ``alternatives``. A symbol the
    catalog cannot resolve is skipped (the build reports that itself)."""
    from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for
    from silkroute.parts.authoring.sch.symbol_catalog import SymbolCatalog

    catalog = SymbolCatalog(stock_library_root=stock_library_root,
                            preloaded=extra_lib_symbols or {})
    lib_of: dict[str, str] = {}
    for part in circuit.parts:
        lib_id = part.symbol or default_symbol_for(part.ref, part.footprint)
        try:
            catalog.ensure(lib_id)
        except (LookupError, ValueError, TypeError, OSError):
            continue
        lib_of.setdefault(part.ref, lib_id)
    net_of = {(ref, str(pin)): net.name for net in circuit.nets for ref, pin in net.nodes}
    rows = []
    for net in circuit.nets:
        nodes = list(dict.fromkeys((ref, str(pin)) for ref, pin in net.nodes))
        if len(nodes) < 2:
            continue
        for ref, pin in nodes:
            lib_id = lib_of.get(ref)
            if lib_id is None or catalog.pin_type(lib_id, pin) != "no_connect":
                continue
            rows.append({"net": net.name, "ref": ref, "pin": pin,
                         "name": catalog.pin_name(lib_id, pin), "symbol": lib_id,
                         "alternatives": _alternatives(catalog, lib_id, ref, pin, net_of)})
    return rows


def describe_row(row: dict) -> str:
    """One row as a sentence: the pin, why it cannot carry the net, what can."""
    text = (f"net {row['net']!r} is on {row['ref']}.{row['pin']} ({row['name']}), which "
            f"{row['symbol']} types no_connect: KiCad never joins that pin to a net.")
    alts = "; ".join(
        f"{row['ref']}.{a['pin']} ({a['name']}"
        + (f", now on net {a['net']!r})" if a["net"] else ", free)")
        for a in row["alternatives"])
    return f"{text} Same port on: {alts}." if alts else text


def check_no_connect_pins(opts, circuit, extra_lib_symbols) -> None:
    """Raise ``no_connect_pin`` naming every such pin. It answers to ``strict_net_merge``,
    as the ``net_split`` it replaces does: ``False`` ships the sheet with the open reported.
    ``reuse_schematic=True`` may keep the caller's own sheet, so it is left to that gate."""
    if not opts.strict_net_merge or opts.reuse_schematic is True:
        return
    rows = no_connect_pin_rows(circuit, extra_lib_symbols, opts.stock_library_root)
    if not rows:
        return
    raise SchematicBuildError(
        "no_connect_pin",
        f"build_project: {' '.join(map(describe_row, rows))} Refusing before the schematic "
        "search (strict_net_merge=True; pass False to ship the open as a report).",
        parts=dict.fromkeys(r["ref"] for r in rows),
        nets=dict.fromkeys(r["net"] for r in rows),
        detail={"pins": rows}, hint=HINT)


def no_connect_pin_warning(opts, circuit) -> str | None:
    """What a board-only build says about the same pins (no prefix), or ``None``."""
    rows = no_connect_pin_rows(circuit, opts.extra_lib_symbols, opts.stock_library_root)
    if not rows:
        return None
    return (f"{' '.join(map(describe_row, rows))} The board carries each net on the pad as "
            "asked; a KiCad schematic cannot match it.")

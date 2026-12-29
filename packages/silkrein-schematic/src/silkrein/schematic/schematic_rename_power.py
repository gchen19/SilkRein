"""Rename a POWER net by swapping its power symbols (SR-2659, follow-up of SR-2603).

A power net's name is the ``Value`` of every power symbol of that rail, and it
is GLOBAL: every glyph of the rail on every sheet (and every instance of a
reused sheet) is one net. ``rename_net(…, power=True)`` therefore rewrites every
glyph of the rail, plus the labels / hierarchical labels / sheet pins that
``schematic_rename_project.couple`` finds on it, and lets kicad-cli's netlist
judge the result exactly as for a label rename.

Per glyph, one of two edits (only name tokens change, every other byte stays):

* **swap** — the stock library has ``power:<new>``: the glyph's ``lib_id``
  becomes ``power:<new>`` and its ``Value`` ``<new>``; each touched sheet that
  does not embed ``power:<new>`` gets it at the end of ``lib_symbols``
  (library-qualified, from the stock library);
* **value** — no stock ``power:<new>`` (a custom rail): the glyph keeps its
  symbol and only its ``Value`` changes (KiCad names the net by the Value).

A library entry the glyphs vacate is dropped only when it is byte-for-byte the
stock entry this module would have written; an entry the user's KiCad wrote is
left in place, unused (KiCad ignores it). That rule is what makes a rename and
its rename-back byte-identical: the user's ``power:<old>`` survives the trip and
the ``power:<new>`` this module added goes again.

Refused unless asked twice: a ground-class rail (``GND``, ``GNDA``, ``Earth``,
``VSS`` …) on either side of the rename needs ``allow_ground=True`` as well —
renaming ground is almost always a mistake, and a ground glyph swapped for a
supply glyph changes the drawing's meaning. ``PWR_FLAG`` glyphs are not name
carriers (they join their net by wire) and are never touched; the ERC gate
refuses an edit after which ``power_pin_not_driven`` grows.
"""
from __future__ import annotations

import re

from silkrein.parts.authoring.symbol_text import symbol_generation, symbol_snapshot

from .schematic_edit import EditError
from .schematic_edit_model import child, lib_id_of
from .schematic_splice import _TOKEN, child_spans, node_text, sexpr_quote

_GROUND = re.compile(r"(?i)(gnd|earth|chassis|^v-?ss|^0v$)")
_STOCK: dict[tuple[int, str], list | None] = {}   # (symbol generation, lib_id)


def is_ground(name: str) -> bool:
    """A ground-class rail name or symbol (``GND``, ``power:GNDA``, ``Earth``)."""
    return bool(_GROUND.search(name.rsplit(":", 1)[-1]))


def stock_block(lib_id: str) -> list | None:
    """The stock library's power symbol ``lib_id`` as a tree, or ``None``."""
    with symbol_snapshot():
        return _stock_block_at(symbol_generation(), lib_id)


def _stock_block_at(generation: int, lib_id: str) -> list | None:
    key = (generation, lib_id)
    if key not in _STOCK:
        from silkrein.core import sexpr
        from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog
        try:
            cat = SymbolCatalog()
            tree = sexpr.loads(cat.block(lib_id))
        except Exception:   # SymbolNotFound / a parse error: no stock symbol
            tree = None
        if tree is not None and child(tree, "power") is None:
            tree = None
        _STOCK[key] = tree
    return _STOCK[key]


def _atom(text: str, start: int, end: int, n: int) -> tuple[int, int]:
    """Span of the ``n``-th depth-1 atom of the node at ``[start, end)`` (0 = tag)."""
    depth, i = 0, -1
    for m in _TOKEN.finditer(text, start, end):
        tok = m.group(1)
        if tok == "(":
            depth += 1
        elif tok == ")":
            depth -= 1
        elif depth == 1:
            i += 1
            if i == n:
                return m.start(), m.end()
    msg = f"no atom {n} in the node at offset {start}"
    raise EditError(msg)


def _tokens(sf, inst) -> tuple[tuple[int, int], tuple[int, int]]:
    """``(lib_id token, Value token)`` spans of a placed symbol."""
    text, sp = sf.text, sf.doc.span_of(inst)
    lid = val = None
    for c in child_spans(text, sp.start, sp.end):
        if c.tag == "lib_id" and lid is None:
            lid = _atom(text, c.start, c.end, 1)
        elif c.tag == "property" and val is None:
            s, e = _atom(text, c.start, c.end, 1)
            if text[s:e] == '"Value"':
                val = _atom(text, c.start, c.end, 2)
    if lid is None or val is None:
        msg = f"a power symbol on {sf.path.name} has no lib_id or Value to rewrite"
        raise EditError(msg)
    return lid, val


def refuse(group: list, old: str, new: str, *, power: bool, allow_ground: bool) -> None:
    """The power-net refusals, by name; nothing is staged before they pass."""
    glyphs = [c for c in group if c.kind == "power"]
    if not glyphs:
        return
    libs = sorted({c.lib_id for c in glyphs})
    sheets = sorted({c.sheet.path.name for c in glyphs})
    if not power:
        msg = (f"{old!r} is a power net: its name is the Value of {len(glyphs)} power "
               f"symbol(s) ({', '.join(libs)}) on {', '.join(sheets)}, and it is global — "
               "every glyph of the rail on every sheet would change. Pass power=True to "
               f"swap them all for {('power:' + new)!r} (or, with no stock symbol of that "
               "name, to change only their Value) — refused")
        raise EditError(msg)
    grounds = [x for x in [old, new, *libs] if is_ground(x)]
    if grounds and not allow_ground:
        msg = (f"renaming {old!r} to {new!r} touches a ground-class rail "
               f"({', '.join(sorted(set(grounds)))}): renaming ground is almost always a "
               "mistake, and swapping ground art for supply art changes what the drawing "
               "says. Pass allow_ground=True as well if you mean it — refused")
        raise EditError(msg)


def stage(proj, group: list, new: str) -> dict:
    """Stage the glyph edits (and the ``lib_symbols`` they need) on each sheet's
    ``Doc``; returns what was decided, for the result."""
    insts: dict[int, tuple] = {}
    for c in group:
        if c.kind == "power":
            insts.setdefault(id(c.inst), (c.sheet, c.inst))
    new_lid = "power:" + new
    tree = stock_block(new_lid)
    mode = "swap" if tree is not None else "value"
    per_sheet: dict = {}
    for sf, inst in insts.values():
        lid_tok, val_tok = _tokens(sf, inst)
        sf.doc.replace(*val_tok, sexpr_quote(new))
        if mode == "swap":
            sf.doc.replace(*lid_tok, sexpr_quote(new_lid))
        per_sheet.setdefault(sf.path, (sf, []))[1].append(inst)
    lib = {}
    for sf, touched in per_sheet.values():
        lib[sf.path.name] = _restock(sf, touched, new_lid, tree) if mode == "swap" else {}
    return {"mode": mode, "lib_id": new_lid if mode == "swap" else None,
            "glyphs": len(insts), "lib_symbols": lib}


def _restock(sf, touched: list, new_lid: str, tree: list) -> dict:
    out = {"inserted": [], "dropped": [], "kept_unused": []}
    if new_lid not in sf.doc.sheet.lib:
        sf.doc.insert_lib_symbol(tree)
        out["inserted"].append(new_lid)
    ids = {id(i) for i in touched}
    still = {lib_id_of(i) for i in sf.doc.sheet.instances() if id(i) not in ids}
    vacated = {lib_id_of(i) for i in touched} - still - {new_lid}
    for lid in sorted(x for x in vacated if x):
        if _is_ours(sf, lid):
            sf.doc.remove_lib_symbol(lid)
            out["dropped"].append(lid)
        elif lid in sf.doc.sheet.lib:
            out["kept_unused"].append(lid)
    return out


def _is_ours(sf, lid: str) -> bool:
    """Is the sheet's ``lid`` entry exactly the stock entry ``stage`` writes?"""
    ref = stock_block(lid)
    if ref is None or lid not in sf.doc.sheet.lib:
        return False
    text, sp = sf.text, sf.doc.lib_span()
    want = node_text(ref, 2).strip().replace("\n", sf.doc.newline)
    for c in child_spans(text, sp.start, sp.end):
        seg = text[c.start:c.end]
        if c.tag == "symbol" and seg.startswith(f"(symbol {sexpr_quote(lid)}"):
            return seg == want
    return False


def erc_gate(erc_delta: dict) -> str | None:
    """Why the edited project's ERC is not acceptable for a power rename."""
    if "error" in erc_delta:
        return f"ERC could not be compared ({erc_delta.get('reason') or erc_delta['error']})"
    b, a = erc_delta.get("by_type", {}).get("power_pin_not_driven", [0, 0])
    if a > b:
        return (f"power_pin_not_driven went {b} -> {a}: the swapped symbol no longer "
                "meets a driver (PWR_FLAG / power output) on its net")
    return None


__all__ = ["erc_gate", "is_ground", "refuse", "stage", "stock_block"]

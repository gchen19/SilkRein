"""Pin facts from the KiCad stock libraries, looked up fast and trusted only where they fit.

    install()                  `enrich.stock_match` first drops the candidates that cannot match by their pin numbers alone. The
                               answer is the same; a short value such as "STM32" names hundreds of symbols, and loading each one
                               took minutes.
    fits(d, ref, facts)        False when the stock symbol named by a chip's value is evidently some other package: no pin on a
                               ground net is called a ground, although the symbol has such a pin elsewhere.
"""
from __future__ import annotations

import re
from functools import cache, lru_cache

import enrich
from kit import is_ground_net

_GND = re.compile(r"[ADPSEC]?GND\w*|[AD]?VSS\w*|VEE|V-|E?PAD|EP|0|SUB|COM", re.IGNORECASE)


@lru_cache(maxsize=8)
def _blocks(lib):
    """{symbol name: its text} of one stock library file."""
    text = (enrich.STOCK / f"{lib}.kicad_sym").read_text(errors="replace")
    return {q[1]: q[0] for q in re.finditer(r'^\t\(symbol "([^"]+)".*?^\t\)', text, re.MULTILINE | re.DOTALL)}


@cache
def _numbers(lib_id):
    lib, name = lib_id.split(":", 1)
    for _ in range(4):
        t = _blocks(lib).get(name, "")
        if not (up := re.search(r'\(extends "([^"]+)"', t)):
            return frozenset(re.findall(r'\(number "([^"]*)"', t))
        name = up[1]
    return frozenset()


def install():
    if getattr(enrich.stock_match, "quick", False):
        return
    slow, index = enrich.stock_match, enrich._stock_index

    def stock_match(value, pads, drawn, clash=None):
        key = re.sub(r"[^A-Z0-9]", "", value.upper())[:5]
        may = []
        for lib in index().get(key, ()):
            n = _numbers(lib)
            if not n or set(pads) <= n and abs(len(n) - len(drawn)) <= 1:
                may.append(lib)
        enrich._stock_index = lambda: {key: may}
        try:
            return slow(value, pads, drawn, clash)
        finally:
            enrich._stock_index = index
    stock_match.quick = True
    enrich.stock_match = stock_match


def fits(net, names, sources):
    """`net`: pad -> net, `names`: pad -> pin name, `sources`: pad -> where the name comes from, all of one chip."""
    if not any(str(s).startswith("stock") for s in sources.values()):
        return True
    on = [p for p, n in net.items() if n and is_ground_net(n)]
    called = {p for p, n in names.items() if _GND.fullmatch(n or "")}
    return not on or bool(called & set(on)) or not called

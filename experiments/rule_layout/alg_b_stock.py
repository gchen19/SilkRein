"""Pin facts from the KiCad stock libraries, looked up fast and trusted only where they fit.

    install()                  `enrich.stock_match` first drops the candidates that cannot match by their pin numbers alone. The
                               answer is the same; a short value such as "STM32" names hundreds of symbols, and loading each one
                               took minutes.
    fits(d, ref, facts)        False when the stock symbol named by a chip's value is evidently some other package: no pin on a
                               ground net is called a ground, although the symbol has such a pin elsewhere.
"""
from __future__ import annotations

import re

import enrich
from kit import is_ground_net
from silkrein.parts.authoring.stock_symbols import stock_index

_GND = re.compile(r"[ADPSEC]?GND\w*|[AD]?VSS\w*|VEE|V-|E?PAD|EP|0|SUB|COM", re.IGNORECASE)


def install():
    if getattr(enrich.stock_match, "quick", False):
        return
    slow, index = enrich.stock_match, enrich._stock_index

    def stock_match(value, pads, drawn, clash=None):
        key = re.sub(r"[^A-Z0-9]", "", value.upper())[:5]
        may, stock = [], stock_index()
        for lib in index().get(key, ()):
            n = stock.pads(lib)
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

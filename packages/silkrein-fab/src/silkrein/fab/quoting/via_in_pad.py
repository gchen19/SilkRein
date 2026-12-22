"""Via-in-pad (filled + capped, IPC-4761 Type VII) pricing — issue SR-2954.

``report_bga_escape`` flags ball fields that only escape through a via in the
pad. This module is the one place that says what that process costs.
**No price here is invented, interpolated or "typical"**: every coefficient
carries the public page it came from, the date it was read and the sentence
that supports it. Where no public source states an amount, the answer is
*unpriced*, with the reason. It is never a zero.

What the fabs' public pages said on 2026-11-26:

* JLCPCB, 6-20 layers: free. "via-in-pad on 6- 20 layer PCBs are upgraded to
  POFV (Plated Over Filled Via) for free". The capabilities page agrees that
  filled-and-capped "is the default for 6-layer and above multilayer boards".
* JLCPCB, 4 layers: charged, but the amount is not published. The same
  announcement says "(POFV for 4-layer PCBs still requires charges.)", and no
  public page gives the amount. The instant quote is an interactive order form,
  so it is not a citable price sheet.
* JLCPCB, 2 layers, and boards with more than 20 layers: no public statement.
* PCBWay: its via-in-pad help page says only that the process "may be more
  expensive than traditional PTHs". It gives no amount.
"""
from __future__ import annotations

from typing import Any

__all__ = ["VIA_IN_PAD_SOURCES", "via_in_pad_price"]

_RETRIEVED = "2026-11-26"

VIA_IN_PAD_SOURCES: dict[str, dict[str, Any]] = {
    "jlcpcb_free_pofv_6_20": {
        "url": "https://jlcpcb.com/news/free-via-in-pad-6-20-layer-pcbs-pofv",
        "retrieved": _RETRIEVED,
        "published": "2022-11-02",
        "quote": ("via-in-pad on 6- 20 layer PCBs are upgraded to POFV (Plated "
                  "Over Filled Via) for free ... its costs will no longer be "
                  "added to the total price whether it's a sample or batch "
                  "order"),
        "scope": "JLCPCB, international market, 6-20 copper layers",
    },
    "jlcpcb_capabilities_default_6plus": {
        "url": "https://jlcpcb.com/capabilities/pcb-capabilities",
        "retrieved": _RETRIEVED,
        "quote": ("Epoxy Filled & Capped / Copper Paste Filled & Capped: "
                  "This process is the default for 6-layer and above "
                  "multilayer boards."),
        "scope": "JLCPCB, 6+ copper layers (states no price)",
    },
    "jlcpcb_4layer_charged_unstated": {
        "url": "https://jlcpcb.com/news/free-via-in-pad-6-20-layer-pcbs-pofv",
        "retrieved": _RETRIEVED,
        "published": "2022-11-02",
        "quote": "(POFV for 4-layer PCBs still requires charges.)",
        "scope": "JLCPCB, 4 copper layers (charged; amount not published)",
    },
    "pcbway_via_in_pad_unstated": {
        "url": ("https://www.pcbway.com/helpcenter/ordering_parameter_"
                "instruction/Via_in_Pad.html"),
        "retrieved": _RETRIEVED,
        "quote": "may be more expensive than traditional PTHs",
        "scope": "PCBWay (no amount published)",
    },
}

# The only priced range: the layer counts a source names as free.
_FREE_LAYERS = (6, 20)


def _src(*keys: str) -> list[dict[str, Any]]:
    return [dict(VIA_IN_PAD_SOURCES[k]) for k in keys]


def via_in_pad_price(layers: int) -> dict[str, Any]:
    """Per-order adder for filled-and-capped via-in-pad at ``layers``.

    Returns ``{priced, adder_usd, sources, reason}``. ``adder_usd`` is a float
    only when ``priced`` is true. Then it is the cited 0.0 for JLCPCB's
    6-20 layer default. Otherwise it is ``None``, and ``reason`` says why
    nothing is priced.
    """
    lo, hi = _FREE_LAYERS
    if lo <= layers <= hi:
        return {"priced": True, "adder_usd": 0.0,
                "sources": _src("jlcpcb_free_pofv_6_20",
                                "jlcpcb_capabilities_default_6plus"),
                "reason": None}
    if layers == 4:
        reason = ("JLCPCB states via-in-pad (POFV) on 4-layer boards is "
                  "charged but publishes no amount; PCBWay publishes no "
                  "amount either")
        keys: tuple[str, ...] = ("jlcpcb_4layer_charged_unstated",
                                 "pcbway_via_in_pad_unstated")
    else:
        reason = (f"no public fab page states a via-in-pad price for a "
                  f"{layers}-layer board (JLCPCB's free range is "
                  f"{lo}-{hi} layers)")
        keys = ("jlcpcb_free_pofv_6_20", "pcbway_via_in_pad_unstated")
    return {"priced": False, "adder_usd": None, "sources": _src(*keys),
            "reason": reason}

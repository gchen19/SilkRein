"""SR-2703 — STM32F1 AFIO remaps: one per peripheral, so every pin must agree.

On an F1 a pad often has a node per remap: ``tim2_ch1_pwm_out_pa0`` and
``tim2_ch1_remap2_pwm_out_pa0``. The remap is a field of AFIO_MAPR per
PERIPHERAL (TIM2, USART1, I2C1, SPI1, CAN), not per pin, so the node of one
pin is decided by all the others: intersect the remap variants each pin of
the peripheral has a node for (plain, remap1, remap2, ...).

* exactly one variant common to every pin → each pin takes its node in that
  variant;
* none → the pins need different remaps: a named violation,
  ``f1_remap_conflict``;
* several → which one is the firmware's choice; the pins stay a TODO that
  names the variants.

A pin with no node at all for its function does not vote: it is a TODO of its
own (no node), and must not turn its peers into a conflict.
"""
from __future__ import annotations

import re

__all__ = ["VIOLATION", "agree", "group_of", "variant_of"]

VIOLATION = "f1_remap_conflict"
_REMAP = re.compile(r"_remap(\d+)")


def variant_of(node: str) -> str:
    """``tim2_ch1_remap2_pwm_out_pa0`` → ``'remap2'``; no remap → ``'plain'``."""
    m = _REMAP.search(node)
    return f"remap{m.group(1)}" if m else "plain"


def group_of(function: str) -> str:
    """The peripheral one AFIO remap field covers: ``TIM2_CH1`` → ``TIM2``,
    ``I2C1_SCL`` → ``I2C1``, the instance-less ``CAN_RX`` → ``CAN``."""
    return function.upper().split("_")[0]


def _order(v: str) -> tuple[int, int]:
    return (0, 0) if v == "plain" else (1, int(v[5:]))


def _show(variants) -> str:
    return ", ".join(sorted(variants, key=_order))


def agree(pins: list[dict]) -> dict[str, dict]:
    """``pins``: ``{pin, name, function, names}`` per F1 pin (``names`` = its
    pinctrl node labels for that pad and function). Returns, per pin id, one of

    * ``{"names": [...], "variant": v}`` — the nodes in the one common
      variant (two only when the node also carries an SPI role), with a
      ``note`` when that choice narrowed some pin's nodes;
    * ``{"problem": str, "violation": VIOLATION}`` — no common variant;
    * ``{"problem": str}`` — several common variants."""
    groups: dict[str, list[dict]] = {}
    for p in pins:
        if p["names"]:
            groups.setdefault(group_of(p["function"]), []).append(p)
    out: dict[str, dict] = {}
    for group, members in groups.items():
        have = {p["pin"]: {variant_of(n) for n in p["names"]} for p in members}
        common = set.intersection(*have.values())
        where = "; ".join(f"{p['name']} ({p['function']}): {_show(have[p['pin']])}"
                          for p in members)
        if len(common) == 1:
            v = next(iter(common))
            note = (f"{group}'s AFIO remap is per peripheral: {v} is the only "
                    f"variant every one of its pins has a node for ({where})")
            narrowed = any(len(h) > 1 for h in have.values())
            for p in members:
                out[p["pin"]] = {"names": [n for n in p["names"] if variant_of(n) == v],
                                 "variant": v} | ({"note": note} if narrowed else {})
        elif not common:
            text = (f"STM32F1 AFIO remap violation ({VIOLATION}): {group} takes one "
                    f"remap for all of its pins, and no variant has a node on every "
                    f"one of them — {where}")
            for p in members:
                out[p["pin"]] = {"problem": text, "violation": VIOLATION}
        else:
            for p in members:
                out[p["pin"]] = {"problem": (
                    f"{len(p['names'])} nodes for {p['function']} on {p['name']}: "
                    f"{', '.join(p['names'])} — {group}'s AFIO remap must agree across "
                    f"its pins, and {_show(common)} each fit all of them ({where}); "
                    f"which one is not in the schematic")}
    return out

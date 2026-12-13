"""SR-2675 — STM32F1's instance-less ``CAN_RX`` / ``CAN_TX``, read from the
workspace.

ST names the F1's CAN pins ``CAN_RX`` / ``CAN_TX`` (no instance), and so does
``hal_stm32``: the pinctrl node is ``can_rx_pa11`` (``can_rx_remap1_pb8`` on
the remapped pad). The name alone cannot say which controller node that is,
so SR-2639 left it a TODO. With a Zephyr workspace both halves are READ:

* the pinctrl node — from the SoC's ``-pinctrl.dtsi`` (:func:`zephyr_vendor.
  stm32_facts`'s ``nodes``), exactly one for that pad and function;
* the controller — the SoC devicetree's ``st,stm32-bxcan`` nodes
  (:mod:`zephyr_dts_read`); exactly one (``can1`` on an F103) is the answer.
  An F105/F107 has two, and stays a TODO naming both.

Without a workspace, or when either count is not one, the pin stays a TODO
that says which.
"""
from __future__ import annotations

import re

from silkroute.firmware.firmware import zephyr as Z
from silkroute.firmware.firmware.zephyr_vendor import is_stm32f1

__all__ = ["resolve"]

_FN = re.compile(r"CAN_(RX|TX)")
_BXCAN = "st,stm32-bxcan"


def _controllers(facts: dict, tree) -> tuple[list[str], str]:
    from silkroute.firmware.firmware.zephyr_dts_read import read_tree
    from silkroute.firmware.firmware.zephyr_required import _include_dirs
    soc = (facts.get("soc_dtsi") or {}).get("value")
    if not soc:
        return [], "the SoC .dtsi is not known"
    dt = read_tree(soc, _include_dirs(tree))
    seen, out = set(), []
    for label, node in dt["labels"].items():
        if _BXCAN in node.compatible and id(node) not in seen:
            seen.add(id(node))
            out.append(label)
    return out, soc


def _remaps(todo: list, rows: dict, nodes: dict | None) -> dict:
    """SR-2703: the CAN pins' AFIO remap must agree (``zephyr_f1_remap``)."""
    if nodes is None:
        return {}
    from silkroute.firmware.firmware.zephyr_f1_remap import agree
    pins = []
    for t in todo:
        row = rows.get(t["pin"]) or {}
        fn = row.get("resolved") if row.get("status") == "ok" else None
        if _FN.fullmatch(fn or ""):
            port, idx = t["gpio"]
            pins.append({"pin": t["pin"], "name": t["name"], "function": fn,
                         "names": nodes.get((f"P{port.upper()}{idx}", fn), [])})
    return agree(pins)


def resolve(mcu: dict, derived: list, todo: list, facts: dict, tree,
            check: dict | None) -> None:
    """Move an F1 ``CAN_RX`` / ``CAN_TX`` pin to ``derived`` when the
    workspace settles both its pinctrl node and its controller."""
    if check is None or not is_stm32f1(mcu):
        return
    rows = {r["pin"]: r for r in check["pins"]}
    pinctrl = (facts.get("pinctrl_dtsi") or {}).get("value")
    remap = _remaps(todo, rows, facts.get("nodes"))
    for t in list(todo):
        row = rows.get(t["pin"]) or {}
        fn = row.get("resolved") if row.get("status") == "ok" else None
        m = _FN.fullmatch(fn or "")
        if not m:
            continue
        port, idx = t["gpio"]
        pad = f"P{port.upper()}{idx}"
        nodes = facts.get("nodes")
        if tree is None or nodes is None:
            t["reason"] = (f"{fn} names no CAN instance (STM32F1 spells it so); the "
                           f"pinctrl node ({fn.lower()}_p{port}{idx}) and the controller "
                           f"label are read from the workspace — pass zephyr_base")
            continue
        pick = remap.get(t["pin"], {})
        if "problem" in pick:            # SR-2703: RX and TX need one CAN remap
            t["reason"] = f"<{pinctrl}>: {pick['problem']}"
            if "violation" in pick:
                t["violation"] = pick["violation"]
            continue
        names = pick.get("names", nodes.get((pad, fn), []))
        labels, soc = _controllers(facts, tree)
        if len(names) != 1 or len(labels) != 1:
            t["reason"] = (
                f"{fn} names no CAN instance: <{pinctrl}> has {len(names)} node(s) for "
                f"{fn} on {pad} ({', '.join(names) or 'none'}) and <{soc}> has "
                f"{len(labels)} {_BXCAN} controller(s) ({', '.join(labels) or 'none'}); "
                f"one of each is needed")
            continue
        todo.remove(t)
        derived.append({
            **{k: t[k] for k in Z._FACTS}, "kind": "can", "peripheral": labels[0],
            "signal": m.group(1).lower(), "function": fn, "source": "zephyr_pinctrl_dtsi",
            "basis": (f"{row.get('basis')}; {fn} carries no instance on STM32F1 — "
                      f"<{soc}> has one {_BXCAN} controller, &{labels[0]}"),
            "dts": f"&{names[0]}", "node_checked": True,
            "node_basis": (f"node {names[0]} in <{pinctrl}>; controller &{labels[0]} is "
                           f"the only {_BXCAN} node in <{soc}>")})

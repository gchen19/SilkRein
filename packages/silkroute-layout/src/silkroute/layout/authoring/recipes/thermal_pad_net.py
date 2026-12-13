"""SR-3608 — what kind of net a non-ground exposed pad sits on.

SR-3523 made the thermal via field refuse an exposed pad that is not on the IC's
ground net (a SOT-223 / DPAK tab on VOUT, the TPS61235's RWL0009A bar on SW).
That is right for a switching node and wrong for a DC rail: a VOUT tab is the
part's main heat path, and the datasheets want it sunk into copper on its own
net. This module tells the two apart, from signals the recipe and the netlist
already carry — no prose, no new recipe field:

switch-node signals (any one is enough)
    * the pad's ``pin_map`` role, or a role the binder resolved to the pad's
      net, is a switching-node name (:func:`.considerations_derive._is_switch_node`:
      SW / LX / PH bare or numbered, SWH* / SWL* / DRVH* / DRVL*);
    * the recipe names that net a ``keepout`` aggressor (an aggressor is never a
      DC rail, whatever it is called), or a switching-node role in ``wide_nets``
      / ``companions`` resolves to it (:func:`.considerations_derive._declares_switch_node`'s
      roles);
    * the net's own name is a switching-node pin name
      (``analysis.layout_rules_switcher._SWITCH_NODE_PIN_NAMES``) — the one
      signal that works without a recipe.

DC-rail signal (positive evidence, required)
    * the recipe lists the net's role in ``local_power_pours`` — a rail the
      recipe already asks to be poured as copper.

``dc_rail`` only with the DC-rail signal and no switch-node signal;
``switch_node`` on any switch-node signal (also when the recipe asks to pour
it: that disagreement is resolved towards the refusal); ``unknown`` when
nothing says either. Only ``dc_rail`` gets copper.
"""
from __future__ import annotations

from silkroute.analysis.analysis.layout_rules_switcher import _SWITCH_NODE_PIN_NAMES

from .considerations_derive import _is_switch_node

DC_RAIL = "dc_rail"
SWITCH_NODE = "switch_node"
UNKNOWN = "unknown"


def _roles_on(bound, pad: str, net: str) -> list[str]:
    """The recipe roles that name this pad (``pin_map``) or its net (binder)."""
    recipe = getattr(bound, "recipe", None)
    pin_map = getattr(recipe, "pin_map", None) or {}
    roles = [r for r, p in pin_map.items() if str(p) == str(pad)]
    for r, n in (getattr(bound, "net_for_role", None) or {}).items():
        if n == net and r not in roles:
            roles.append(r)
    return roles


def _switch_signals(bound, pad: str, net: str) -> list[str]:
    out = [f"recipe role {r} on pad {pad} / net {net} is a switching-node role"
           for r in _roles_on(bound, pad, net) if _is_switch_node(r)]
    for agg, _vics in getattr(bound, "keepout_nets_all", None) or ():
        if agg == net:
            out.append(f"the recipe's keepout names {net} as an aggressor")
            break
    recipe = getattr(bound, "recipe", None)
    n4r = getattr(bound, "net_for_role", None) or {}
    declared = [getattr(w, "net_role", None) for w in getattr(recipe, "wide_nets", None) or ()]
    declared += [getattr(c, "net_role", None) for c in getattr(recipe, "companions", None) or ()]
    out.extend(f"the recipe declares {net} (role {role}) a switching node in "
               f"wide_nets / companions"
               for role in dict.fromkeys(r for r in declared if r)
               if _is_switch_node(role) and n4r.get(role) == net)
    if net.rsplit("/", 1)[-1].upper() in _SWITCH_NODE_PIN_NAMES:
        out.append(f"net name {net} is a switching-node pin name")
    return out


def classify_exposed_pad_net(bound, pad: str, net: str) -> dict:
    """Classify the net ``net`` that ``bound``'s IC's exposed pad ``pad`` sits on.

    Returns ``{"kind", "signals", "why"}``: ``kind`` is ``"dc_rail"``,
    ``"switch_node"`` or ``"unknown"``; ``signals`` lists every signal that
    fired (``"switch: …"`` / ``"dc_rail: …"``); ``why`` is one sentence for a
    refusal or a report. ``bound`` may be any object — a missing recipe reads as
    no recipe signal, so only the net-name check can still fire (and then only
    towards ``switch_node``)."""
    switch = _switch_signals(bound, pad, net)
    dc = []
    if net in (getattr(bound, "local_power_pour_nets", None) or ()):
        dc.append(f"the recipe lists {net} in local_power_pours (a DC rail it pours)")
    signals = [f"switch: {s}" for s in switch] + [f"dc_rail: {s}" for s in dc]
    if switch:
        kind = SWITCH_NODE
        why = (f"{net} is a switching node ({'; '.join(switch)}): vias and copper "
               f"on it add dv/dt area the datasheet asks to keep small")
        if dc:
            why += f" — overrides {dc[0]}"
    elif dc:
        kind = DC_RAIL
        why = f"{net} is a DC rail ({dc[0]}) and no switching-node signal names it"
    else:
        kind = UNKNOWN
        why = (f"nothing says whether {net} is a DC rail or a switching node "
               f"(no local_power_pours role, no switching-node role, keepout or "
               f"net name), so no own-net copper is laid on it")
    return {"kind": kind, "signals": signals, "why": why}


__all__ = ["DC_RAIL", "SWITCH_NODE", "UNKNOWN", "classify_exposed_pad_net"]

"""SR-1230 / SR-2709 — which supply pin an undeclared bypass cap decouples.

A capacitor with one pad on a ground net and the other on a net that reaches
an IC (``U*``) is taken as that IC's bypass cap, and the placer snaps it next to
the pin. Three things decide the pin:

1. **Not every one-pin net is a supply.** A net carrying a crystal pin
   (``Y*``) holds the crystal's load caps, and a reset / enable net (``NRST``,
   ``EN``, ``SHDN`` …, by net name or by the IC pin's own name) holds a
   filter / delay cap. Neither is a decoupler, so neither is inferred.
2. **A shared rail has one source and several loads.** On a rail that reaches
   more than one IC pin, each pin's electrical type is read from the part's
   symbol: a ``power_out`` pin (the LDO's ``VO``) is where the rail comes FROM,
   a ``power_in`` pin (the MCU's ``VDD`` ball) is a load — and so is a pin
   stacked under one with the same name (typed ``passive``). The caps go to the
   loads. When no pin is typed ``power_in`` (a generic or unresolvable symbol),
   a rail on ONE IC takes that IC's ``power_out`` pins (a load switch's
   ``VOUT`` over its ``QOD``), else every pin of it (the legacy candidates);
   a rail across several ICs is left alone — there is no way to tell which IC
   the cap is for.
3. **Several caps on one rail are spread** over the load pins rather than all
   stacked on the first: the smallest caps first (the HF bypasses get their own
   balls before a bulk cap does), the pins taken one per IC in turn, wrapping
   when there are more caps than pins.

Before all of that comes the pairing the schematic draws (#1305): a build works it out once
(``CircuitSpec.decoupling``) and passes it as ``drawn``. The three rules then settle only
the capacitors the sheet names no chip for, the chips that have none yet first.

A rail with exactly one IC pin gives the same answer it always did (that pin),
unless rule 1 excludes it.
"""
from __future__ import annotations

from functools import lru_cache

from silkrein.core.component_values import parse_value
from silkrein.core.control_nets import is_control_name, is_crystal_or_control_net
from silkrein.parts.authoring.symbol_text import symbol_generation, symbol_snapshot

from .placer_anchor_geom import _SWITCH_NET_RE, _is_ground_net


@lru_cache(maxsize=1)
def _catalog(generation: int):
    from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog
    return SymbolCatalog()


def _pin_info(lib_id: str, pad: str) -> tuple[str, str]:
    """``(electrical type, pin name)`` of ``pad`` on ``lib_id``; ``("", "")``
    when the symbol cannot be resolved (no stock library, a synthesized part)."""
    with symbol_snapshot():
        return _pin_info_at(symbol_generation(), lib_id, pad)


@lru_cache(maxsize=4096)
def _pin_info_at(generation: int, lib_id: str, pad: str) -> tuple[str, str]:
    try:
        cat = _catalog(generation)
        cat.ensure(lib_id)
        if pad not in cat._pins.get(lib_id, {}):
            return "", ""
        return cat.pin_type(lib_id, pad), cat.pin_name(lib_id, pad)
    except Exception:
        return "", ""


def _cap_farads(part) -> float:
    try:
        v = parse_value(getattr(part, "value", None))
    except Exception:
        v = None
    return v if v is not None and v > 0 else float("inf")


def _natural(ref: str):
    head = ref.rstrip("0123456789")
    tail = ref[len(head):]
    return (head, int(tail) if tail else -1, ref)


def _is_bypass_shape(p, cap_nets, fixed) -> str | None:
    """The cap's non-ground net name when ``p`` is an undeclared, unpinned
    two-terminal cap with exactly one pad on ground, else ``None``."""
    is_cap = (p.ref.startswith("C")
              or str(getattr(p, "type", "") or "").lower() == "capacitor")
    if not is_cap or p.decouples or p.ref in fixed:
        return None
    mine = cap_nets.get(p.ref, [])
    if len(mine) != 2:
        return None
    gnd = [nm for nm in mine if _is_ground_net(nm)]
    sig = [nm for nm in mine if not _is_ground_net(nm)]
    return sig[0] if len(gnd) == 1 and len(sig) == 1 else None


def _load_pins(net, by_ref) -> list[tuple[str, str]] | None:
    """The IC pins on ``net`` a cap there decouples, in spread order, or
    ``None`` when the net is not a supply rail of an identifiable IC."""
    entries = [(str(r), str(pd)) for (r, pd) in net.nodes]
    if is_crystal_or_control_net(net):
        return None
    # A switch node (inductor pad + SW/LX/PH-class name) is never a bypass
    # rail; an output rail also carries the inductor's far pad and IS one.
    if any(r.startswith("L") for r, _ in entries) and _SWITCH_NET_RE.search(net.name or ""):
        return None
    ic_pins = [(r, pd) for r, pd in entries if r.startswith("U") and r in by_ref]
    if not ic_pins:
        return None
    info = {rp: _pin_info(str(getattr(by_ref[rp[0]], "symbol", "") or ""), rp[1])
            for rp in ic_pins}
    pins = [rp for rp in ic_pins if not is_control_name(info[rp][1])]
    if len(ic_pins) > 1:
        loads = _typed(pins, info, "power_in")
        if not loads and len({r for r, _ in ic_pins}) != 1:
            return None                   # several ICs, no load pin typed
        pins = loads or _typed(pins, info, "power_out") or pins
    return _round_robin(pins) if pins else None


def _typed(pins, info, etype: str) -> list[tuple[str, str]]:
    """The pins typed ``etype``, plus the pins of the same IC that carry the
    same NAME (KiCad's stacked pins: one ``VDD`` is ``power_in``, the hidden
    copies stacked on it are ``passive``)."""
    names = {(rp[0], info[rp][1]) for rp in pins if info[rp][0] == etype}
    return [rp for rp in pins
            if info[rp][0] == etype or (info[rp][1] and (rp[0], info[rp][1]) in names)]


def _round_robin(pins: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Each IC's pins in net order, taken one IC at a time in turn."""
    per_ic: dict[str, list[tuple[str, str]]] = {}
    for rp in pins:
        per_ic.setdefault(rp[0], []).append(rp)
    out: list[tuple[str, str]] = []
    depth = max(len(v) for v in per_ic.values())
    for k in range(depth):
        out.extend(v[k] for v in per_ic.values() if k < len(v))
    return out


def infer_decouples(parts, nets, constraints, drawn=None) -> dict[str, str]:
    """``{cap_ref: "IC.pin"}`` for the undeclared bypass caps (module docstring).
    Explicit ``decouples`` and any relatively-anchored / user-fixed cap are left
    alone; a spec with ANY relative (recipe) anchor is skipped wholesale, since
    the recipe owns its companions. ``drawn``:
    ``{cap_ref: "IC.pin"}`` of the sheet, or ``"IC"`` for one of its load pins."""
    fixed = getattr(constraints, "fixed", None) or {}
    if any(getattr(c, "relative_to", None) for c in fixed.values()):
        return {}
    by_ref = {p.ref: p for p in parts}
    cap_nets: dict[str, list[str]] = {}
    net_by_name = {}
    for n in nets:
        net_by_name.setdefault(n.name, n)
        for r, _pd in n.nodes:
            cap_nets.setdefault(str(r), []).append(n.name)
    drawn = {c: t for c, t in (drawn or {}).items() if c in by_ref and c not in fixed
             and not by_ref[c].decouples}
    nodes = {f"{r}.{pd}" for n in nets for r, pd in n.nodes}
    out = {c: t for c, t in drawn.items() if t in nodes}        # it names the pin as well
    on_rail: dict[str, list] = {}
    for p in parts:
        nm = _is_bypass_shape(p, cap_nets, fixed)
        if nm is not None:
            on_rail.setdefault(nm, []).append(p)
    for nm, caps in on_rail.items():
        pins = _load_pins(net_by_name[nm], by_ref)
        if pins:
            out |= _spread(caps, [f"{r}.{pd}" for r, pd in pins], drawn, out)
    return out


def _spread(caps, pins: list[str], drawn, out) -> dict[str, str]:
    """``{cap: pin}`` for the caps of one rail that are not in ``out``, smallest first, each at a
    pin with the fewest so far. One ``drawn`` at a chip stays at that chip; the others take the
    chips without one first."""
    def chip(target):
        return target.partition(".")[0]

    uses = {t: sum(out.get(c.ref) == t for c in caps) for t in pins}
    served = {chip(drawn[c.ref]) for c in caps if c.ref in drawn}
    got = {}
    for cap in sorted(caps, key=lambda c: (_cap_farads(c), _natural(c.ref))):
        mine = drawn.get(cap.ref)
        pool = [t for t in pins if mine is None or chip(t) == chip(mine)]
        if cap.ref in out or not pool:
            continue
        got[cap.ref] = min(pool, key=lambda t: (uses[t], mine is None and chip(t) in served))
        uses[got[cap.ref]] += 1
    return got

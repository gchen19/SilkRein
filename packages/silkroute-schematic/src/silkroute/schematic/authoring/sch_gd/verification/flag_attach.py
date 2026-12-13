"""SR-2815 / SR-3076 — which PWR_FLAGs on an emitted sheet are connected to nothing.

A PWR_FLAG is one pin. It is on a net only when the copper it is drawn on reaches
something else of that net; a flag left behind by a glyph move sits on bare paper
(SR-2815), or on a lead that ends on bare paper (SR-3076: lmr33630's GND flag kept its
5 mm stub after the glyph it left was turned the other way). Its net loses the
``power_out`` pin, and ERC reports ``pin_not_connected`` on the flag and
``power_pin_not_driven`` on the rail. No scorer kind prices that and the netlist
partition does not change (the flag has no part pin), so this is the in-process
check — ERC's test for this one pin, without a kicad-cli run.

The flag is connected when the wires joined to its anchor (end to end, or through a
``(junction …)`` standing on them) reach

* another symbol's pin tip, at a wire end or a junction — a part pin or a power glyph's
  pin, never another PWR_FLAG's: two flags on one dead lead are both detached; or
* a net label.

A junction alone bonds nothing (the detached tps61235 flag kept its ``flagjunc`` dot),
and a pin tip alone on a wire's interior is not a connection (the SR-1793 / SR-2375
kicad-cli measurements).
"""
from __future__ import annotations

from pathlib import Path

from ...sch.boundary_score_model import _LABEL_KINDS, _wire_endpoints
from ...sch.connection_points import COINCIDENCE_TOL_MM, quantize_point
from ...sch.obstacle_pool import Kind
from ...sch.obstacle_pool_parser import build_pool_from_sch

_FLAG_LIB = "power:PWR_FLAG"


def detached_power_flags(sch) -> list[tuple[str, tuple[float, float]]]:
    """``[(net, (x, y))]`` for every PWR_FLAG on ``sch`` whose pin touches nothing.

    ``sch`` is a ``.kicad_sch`` path or its text."""
    if isinstance(sch, Path) or "\n" not in str(sch):
        return detached_power_flags_in_pool(build_pool_from_sch(sch))
    from silkroute.core import sexpr
    return detached_power_flags_in_pool(build_pool_from_sch(tree=sexpr.loads(sch)))


def detached_power_flags_in_pool(pool) -> list[tuple[str, tuple[float, float]]]:
    """:func:`detached_power_flags` over an already-built obstacle pool."""
    flags = [ob for ob in pool.iter_kind(Kind.POWER_SYMBOL)
             if getattr(ob, "lib_id", "") == _FLAG_LIB]
    if not flags:
        return []

    flag_pins = {f"{f.uuid}/pwrpin" for f in flags}
    pins = {quantize_point(p.anchor) for p in pool.iter_kind(Kind.PIN_TIP)
            if p.uuid not in flag_pins}
    labels = {quantize_point(ob.anchor) for ob in pool.iter_obstacles()
              if ob.kind in _LABEL_KINDS}
    wires = [(quantize_point(ep[0]), quantize_point(ep[1]), w.bbox)
             for w in pool.iter_kind(Kind.WIRE_SEGMENT)
             if (ep := _wire_endpoints(w)) is not None]
    junctions = {quantize_point(j) for j in getattr(pool, "junctions", ())}

    out = []
    for f in flags:
        at = f.anchor
        if not _reaches(quantize_point(at), pins, labels, wires, junctions):
            out.append((f.name, (round(at[0], 2), round(at[1], 2))))
    return out


def _on_box(p, b) -> bool:
    t = COINCIDENCE_TOL_MM
    return b[0] - t <= p[0] <= b[2] + t and b[1] - t <= p[1] <= b[3] + t


def _reaches(start, pins, labels, wires, junctions) -> bool:
    """Does the copper joined to point ``start`` touch a pin or a label?"""
    seen, todo, used = {start}, [start], set()
    while todo:
        p = todo.pop()
        if p in pins or p in labels:
            return True
        for i, (a, b, box) in enumerate(wires):
            if i in used or not (p in (a, b) or (p in junctions and _on_box(p, box))):
                continue
            used.add(i)
            if any(_on_box(q, box) for q in labels):     # a label bonds mid-wire too
                return True
            for q in {a, b, *(j for j in junctions if _on_box(j, box))} - seen:
                seen.add(q)
                todo.append(q)
    return False

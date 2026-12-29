"""The return path of a rail's drop (#860).

:func:`.pdn_analyze.analyze_pdn` solves one net. The load also loses what its
current drops on the way back, and a report that does not say so reads as if it had
no such loss. Every report therefore carries ``not_included``; a load that names its
``return_net`` has the return solved with the same currents and counted in the budget.
"""
from __future__ import annotations

from collections.abc import Callable

from silkrein.core.analysis.net_lookup import net_not_found, resolve_net, roll_up
from silkrein.core.authoring.sch.net_roles import is_ground_net

from .pdn_inputs import unknown_voltage
from .pdn_types import PDNLoad

#: The one part of a rail's loop that a solve of the rail's own net leaves out.
GROUND_RETURN = "ground return"


def not_included(net: str) -> list[str]:
    """What a drop report on ``net`` alone leaves out. A ground net is the return."""
    return [] if is_ground_net(net) else [GROUND_RETURN]


def _pad_area(pad) -> float:
    return pad.size_mm[0] * pad.size_mm[1]


def _return_pad(pads: list, ref: str, asked: str, net: str, notes: list[str]) -> str:
    """The pad of ``ref`` its return current uses: the one asked for, else its largest
    on the net. All the current through one of several pads is an upper bound."""
    if asked:
        return asked
    mine = [p for p in pads if p.ref == ref]
    if not mine:
        msg = f"{ref} has no pad on return net {net!r}"
        raise LookupError(msg)
    best = max(mine, key=_pad_area)
    if len({p.number for p in mine}) > 1:
        note = (f"{ref} has several pads on return net {net!r}: all its current is taken "
                     f"through its largest, {ref}.{best.number}, so the return drop is an upper "
                     "bound (name another with return_pad)")
        if note not in notes:
            notes.append(note)
    return best.number


def return_load(load: PDNLoad, pcb: dict, notes: list[str]) -> tuple[dict, list[str]]:
    """The load that sends each sink's current back to the source over the return net,
    and each sink's return pad. Sinks that share one draw their sum through it. Raises
    ``LookupError`` when the net or a pad on it is not there."""
    ids = {name: nid for nid, name in pcb["net_names"].items()}
    net = resolve_net(load.return_net, ids)
    if net is None:
        raise LookupError(net_not_found(load.return_net, ids, "return net"))
    pads = [p for p in pcb.get("all_pads") or pcb["pads"].values() if p.net_id == ids[net]]
    used = [_return_pad(pads, s.ref, s.return_pad, net, notes) for s in load.sinks]
    amps: dict[tuple[str, str], float] = {}
    for s, pad in zip(load.sinks, used, strict=True):
        amps[s.ref, pad] = amps.get((s.ref, pad), 0.0) + s.current_a
    return {
        "net": net,
        "source": {"ref": load.source_ref, "pad": _return_pad(
            pads, load.source_ref, load.source_return_pad, net, notes)},
        "sinks": [{"ref": ref, "pad": pad, "current_a": a} for (ref, pad), a in amps.items()],
        "rail_voltage_v": load.rail_voltage_v, "max_drop_pct": load.max_drop_pct,
    }, used


def add_return(report: dict, load: PDNLoad, pcb: dict, solve: Callable[[dict], dict]) -> dict:
    """``report`` with ``not_included``, and with the return's drop in its verdict when
    ``load`` names a ``return_net``. ``solve`` is ``analyze_pdn`` on this board."""
    report["not_included"] = not_included(report["net"])
    if not load.return_net:
        return report
    notes: list[str] = []
    used: list[str] = []
    try:
        back_load, used = return_load(load, pcb, notes)
        back = solve(back_load)
    except LookupError as exc:
        back = {"ok": False, "error": str(exc)}
    if not back["ok"]:
        report["warnings"].append(f"the ground return is not included: {back['error']}")
        report["return_path"] = {"ok": False, "net": load.return_net, "error": back["error"]}
        _judge(report, load, {})
        return report
    report["not_included"] = []
    # a rail of unknown voltage was said once; its return has the same budget, none
    said = {*report["warnings"], unknown_voltage(back["net"])}
    report["warnings"] += notes + [w for w in back["warnings"] if w not in said]
    report["return_path"] = {k: back[k] for k in ("ok", "net", "source", "mesh", "paths")}
    solved = {(p["sink"]["ref"], p["sink"]["pad"]): p for p in back["paths"] if p["reachable"]}
    _judge(report, load, {(s.ref, s.pad): solved.get((s.ref, pad))
                          for s, pad in zip(load.sinks, used, strict=True)})
    return report


def _judge(report: dict, load: PDNLoad, back: dict[tuple, dict | None]) -> None:
    """Grade each sink on rail plus return, in place. A sink whose return was not solved
    fails when the rail alone is over the budget, and is otherwise not judged. One the
    rail's own report could not judge (it is the source #851, or the rail has no known
    voltage #845) has its drops and still no verdict."""
    reached = [p for p in report["paths"] if p.get("reachable")]
    for path in reached:
        home = back.get((path["sink"]["ref"], path["sink"]["pad"]))
        if home is None:
            path["within_budget"] = False if path["within_budget"] is False else None
            continue
        path["return_drop_mv"] = home["voltage_drop_mv"]
        path["loop_drop_mv"] = path["voltage_drop_mv"] + home["voltage_drop_mv"]
        if path["within_budget"] is not None:
            path["within_budget"] = bool(path["loop_drop_mv"] <= report["budget_drop_mv"])
    if not reached:
        return
    source = (load.source_ref, load.source_pad)
    measured = [p for p in reached if (p["sink"]["ref"], p["sink"]["pad"]) != source]
    worst = max(measured, default=None, key=lambda p: p.get("loop_drop_mv", p["voltage_drop_mv"]))
    report["worst"] = worst and {**worst["sink"], **{k: worst[k] for k in (
        "voltage_drop_mv", "return_drop_mv", "loop_drop_mv", "within_budget") if k in worst}}
    report["all_within_budget"] = (len(reached) == len(load.sinks)
                                   and roll_up(p["within_budget"] for p in reached))

"""Routing intent → KiCadRoutingTools soft-cost fields (#142).

KRT already prices a predicted corridor with a soft cost: its global plan
(``py_router/global_plan.py``) stamps each net's rough route as
``[layer, gx, gy, cost]`` rows, and ``add_plan_source`` folds them into the
``ghost_costs`` dict ``merge_track_proximity_costs`` composes — keyed
``('plan', nid)``, skipping the net being routed (owner exemption), nets
already routed, and nets with an active ripped-route ghost.
:func:`compile_intent_krt` turns intent into fields of that same shape, and
:func:`add_intent_source` is the same fold for them:

* **corridor** → a region owned by its nets: it costs every OTHER net
  ``cost`` (mm-equivalent per mm, KRT's ``cell_cost`` units once rasterized)
  and is free for its own. KRT's ghost composition is max / sum / soft-cap of
  non-negative costs, so "cheaper for the owners" is expressed the one way it
  can be: dearer for everyone else. Unlike ``add_plan_source``'s per-net
  ownership, a corridor's owners are a SET, so two nets sharing a bus corridor
  are not charged for each other.
* **soft keep-out** → a region that charges the nets it names (all, if none).
* **net order** → ``net_order``: the explicit hint, then each net class's nets by
  descending ``priority``.
* **objective** → ``via_cost``: KRT's ``via_cost`` knob (grid steps at the 0.1 mm
  reference grid, default 75), scaled by ``vias / length``, and ``turn_cost``:
  its price of a direction change (default 1000), scaled by ``bends / length``
  (#655). Equal weights leave KRT's own default alone: neither flag is sent (#632),
  and an intent that leaves ``bends`` out never sends ``--turn-cost``.

What a soft-cost field cannot say goes to ``intent_ignored``. KRT's net classes
are read from the ``.kicad_pro`` (:mod:`.intent_kicad_pro`), not from here.
"""
from __future__ import annotations

import contextlib
import contextvars
import fnmatch
import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .intent import ObjectiveWeights, RoutingIntent, ignored
from .router_settings import current_arm, via_price

TARGET = "krt"
#: ``VIA_COST`` in the pinned KRT's ``py_router/routing_defaults.py`` (grid steps
#: @ 0.1 mm). KRT raised it from 50 to 75; ``test_krt_dials_632`` compares the two.
KRT_DEFAULT_VIA_COST = 75
#: ``TURN_COST`` in the same file: the price of a 90 degree turn (half for 45),
#: where one grid step costs 1000.
KRT_DEFAULT_TURN_COST = 1000
#: KRT adds path costs up in 32 bits: a bigger price wraps round and buys more bends.
KRT_MAX_TURN_COST = 100_000
KRT_REFERENCE_GRID_MM = 0.1        # routing_config.REFERENCE_GRID_STEP


@dataclass(frozen=True)
class KrtRegion:
    """One soft-cost region. ``owners`` are exempt (a corridor's nets);
    ``applies_to`` limits who pays (``None`` = every net not an owner)."""

    name: str
    kind: str                       # "corridor" | "keepout"
    layers: tuple[str, ...]         # "*" = every copper layer
    polygon_mm: tuple[tuple[float, float], ...]
    cost_mm: float
    owners: tuple[str, ...] = ()
    applies_to: tuple[str, ...] | None = None


@dataclass
class KrtIntent:
    """The compiled KRT fields (JSON-able via :meth:`to_dict`) and the intent
    field paths they carry (``applied``)."""

    regions: list[KrtRegion] = field(default_factory=list)
    net_order: list[str] = field(default_factory=list)
    via_cost: int | None = None
    turn_cost: int | None = None
    applied: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return json.loads(json.dumps({"regions": [asdict(r) for r in self.regions],
                                      "net_order": list(self.net_order),
                                      "via_cost": self.via_cost,
                                      "turn_cost": self.turn_cost}))


def krt_intent_from_dict(d: dict) -> KrtIntent:
    """Inverse of :meth:`KrtIntent.to_dict` (``applied`` is not stored)."""
    regions = [KrtRegion(name=r["name"], kind=r["kind"], layers=tuple(r["layers"]),
                         polygon_mm=tuple(tuple(p) for p in r["polygon_mm"]),
                         cost_mm=r["cost_mm"], owners=tuple(r["owners"]),
                         applies_to=None if r["applies_to"] is None
                         else tuple(r["applies_to"]))
               for r in d.get("regions") or []]
    return KrtIntent(regions=regions, net_order=list(d.get("net_order") or []),
                     via_cost=d.get("via_cost"), turn_cost=d.get("turn_cost"))


def compile_intent_krt(intent: RoutingIntent, *,
                       board_nets: list[str] | None = None) -> tuple[KrtIntent, list[dict]]:
    """Return ``(KrtIntent, intent_ignored)``."""
    out: list[dict] = []
    res = KrtIntent()
    for i, r in enumerate(intent.corridors):
        res.regions.append(KrtRegion(
            name=r.name, kind="corridor", layers=(r.layer,), polygon_mm=r.polygon_mm,
            cost_mm=r.soft_cost, owners=r.nets))
        res.applied.append(f"corridors[{i}]")
        if r.hard:
            out.append(ignored(f"corridors[{i}].hard", TARGET,
                               "a soft-cost field cannot forbid other nets; compiled "
                               "as a soft corridor at cost 1.0"))
    for i, k in enumerate(intent.keepouts):
        if k.hard:
            out.append(ignored(f"keepouts[{i}]", TARGET,
                               "a soft-cost field cannot be a wall; KRT takes hard "
                               "keep-outs from rule areas on the board"))
            continue
        res.regions.append(KrtRegion(
            name=k.name, kind="keepout", layers=(k.layer,), polygon_mm=k.polygon_mm,
            cost_mm=k.soft_cost, applies_to=k.nets or None))
        res.applied.append(f"keepouts[{i}]")
    order: list[str] = list(intent.net_order)
    for c in sorted(intent.net_classes, key=lambda c: -c.priority):
        if c.priority:
            order += [n for n in c.nets if n not in order]
            if c.patterns:
                order += sorted(n for n in board_nets or () if n not in order
                                and _fnmatch_any(n, c.patterns))
    if intent.net_order:
        res.applied.append("net_order")
    res.applied += [f"net_classes[{i}].priority"
                    for i, c in enumerate(intent.net_classes) if c.priority]
    res.net_order = order
    if board_nets is not None:
        missing = [n for n in order if n not in board_nets]
        if missing:
            out.append(ignored("net_order", TARGET, f"nets not on the board: {missing}"))
            res.net_order = [n for n in order if n in board_nets]
    if intent.objective is not None:
        out += _compile_objective(intent.objective, res)
    for i, c in enumerate(intent.net_classes):
        if c.preferred_layers:
            out.append(ignored(f"net_classes[{i}].preferred_layers", TARGET,
                               "KRT's --layer-costs are per board, not per net"))
    for i, _ in enumerate(intent.length_match):
        out.append(ignored(f"length_match[{i}]", TARGET,
                           "KRT's length matching is a separate pass "
                           "(route_length_matched), not a soft cost"))
    if intent.protected_nets:
        out.append(ignored("protected_nets", TARGET,
                           "a soft cost cannot stop KRT ripping a net"))
    return res, out


def _compile_objective(ob: ObjectiveWeights, res: KrtIntent) -> list[dict]:
    """The via and bend weights as KRT prices; returns what they cannot say."""
    price, out = via_price(ob, TARGET)
    if ob.length <= 0:
        if ob.bends is not None:
            out.append(ignored("objective.bends", TARGET,
                               "KRT's turn cost is relative to length, whose weight is zero"))
        return out
    if price is not None:
        res.via_cost = round(KRT_DEFAULT_VIA_COST * price)
    res.applied += [f for f in ("objective.vias", "objective.length")
                    if f not in {o["field"] for o in out}]
    if ob.bends is None:
        return out
    want = KRT_DEFAULT_TURN_COST * ob.bends / ob.length
    if ob.bends != ob.length:
        res.turn_cost = round(min(want, KRT_MAX_TURN_COST))
    if want > KRT_MAX_TURN_COST:
        return [*out, ignored("objective.bends", TARGET,
                              f"above what KRT can add up; its highest turn cost, "
                              f"{KRT_MAX_TURN_COST}, is used instead")]
    res.applied.append("objective.bends")
    return out


def _fnmatch_any(name: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatchcase(name, p) for p in patterns)


def cell_cost(cost_mm: float) -> int:
    """KRT's per-cell cost units for a mm-equivalent cost
    (``GridRouteConfig.cell_cost``)."""
    return int(cost_mm * 1000 / KRT_REFERENCE_GRID_MM)


def _inside(x: float, y: float, poly: tuple[tuple[float, float], ...]) -> bool:
    hit = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1], strict=True):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            hit = not hit
    return hit


def rasterize(region: KrtRegion, *, grid_step_mm: float,
              layer_index: dict[str, int]) -> list[tuple[int, int, int, int]]:
    """The region's ``(layer, gx, gy, cost)`` rows on KRT's grid (cell centres
    inside the polygon; ``gx = round(x / grid_step)`` like ``GridCoord``)."""
    layers = list(layer_index.values()) if "*" in region.layers else \
        [layer_index[lay] for lay in region.layers if lay in layer_index]
    xs = [p[0] for p in region.polygon_mm]
    ys = [p[1] for p in region.polygon_mm]
    gx0, gx1 = round(min(xs) / grid_step_mm), round(max(xs) / grid_step_mm)
    gy0, gy1 = round(min(ys) / grid_step_mm), round(max(ys) / grid_step_mm)
    cost = cell_cost(region.cost_mm)
    cells = [(gx, gy) for gx in range(gx0, gx1 + 1) for gy in range(gy0, gy1 + 1)
             if _inside(gx * grid_step_mm, gy * grid_step_mm, region.polygon_mm)]
    return [(lay, gx, gy, cost) for lay in layers for gx, gy in cells]


def add_intent_source(ghosts: dict | None, compiled: KrtIntent,
                      rows: dict[int, list], net: str,
                      routed: set[str] | frozenset = frozenset()) -> dict | None:
    """Fold the intent's regions into a ``merge_track_proximity_costs`` ghost dict
    for routing ``net`` — ``add_plan_source``'s contract, keys ``('intent', i)``.

    ``rows`` maps a region's index in ``compiled.regions`` to its rasterized
    rows. Skips a corridor ``net`` owns (owner exemption) and one whose owners
    are all routed (their real copper supersedes it), and a keep-out that does
    not apply to ``net``. Like ``add_plan_source``, an empty result is ``None``."""
    merged = dict(ghosts) if ghosts else {}
    for i, region in enumerate(compiled.regions):
        if i not in rows:
            continue
        if region.kind == "corridor":
            if net in region.owners or (region.owners and set(region.owners) <= set(routed)):
                continue
        elif region.applies_to is not None and net not in region.applies_to:
            continue
        merged[("intent", i)] = rows[i]
    return merged or None


# --- the route-time hook (#220) ------------------------------------------------

_ACTIVE: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "silkrein_route_intent_krt", default=None)

#: KRT's direct-first ordering pass moves bare-BGA-ball nets to the front of any
#: order; an explicit net order turns it off for the run.
DIRECT_FIRST_ENV = "KICAD_DIRECT_FIRST"
#: KRT >= 0.25.1 plans the nets of a run together before its main pass, and weighs
#: neither the net order nor the turn cost: with the plan on, a reversed order and an 8x
#: turn cost each gave the same copper (#980). An order is worth nothing then, so it turns
#: the plan off. A turn cost does not: without the plan two boards had 23 -> 41 and
#: 92 -> 204 vias for 10-25 % fewer corners.
PLAN_TOGETHER_ENV = "KICAD_PLAN_TOGETHER"
TURN_COST_REACH = " (only for nets KRT's joint plan leaves over)"


@contextlib.contextmanager
def intent_krt_active(compiled: KrtIntent):
    """While in force, every KRT ``route.py`` run in this context gets the
    compiled fields (:func:`krt_route_args`). Yields the log: one entry per
    run, ``{pcb, flags, applied, ignored}``."""
    log: list[dict] = []
    token = _ACTIVE.set({"compiled": compiled, "log": log})
    try:
        yield log
    finally:
        _ACTIVE.reset(token)


def _in_scope(name: str, nets: list[str] | None) -> bool:
    if not nets:
        return True
    inc = [p for p in nets if not p.startswith("!")]
    exc = [p[1:] for p in nets if p.startswith("!")]
    return (not inc or _fnmatch_any(name, tuple(inc))) and not _fnmatch_any(name, tuple(exc))


def krt_route_args(pcb_out: Path | str, nets: list[str] | None,
                   speaks: Callable[[str], bool]) -> dict | None:
    """The active intent's ``route.py`` arguments: ``{flags, nets, env}``
    (``nets`` replaces the run's ``--nets`` list when not ``None``), or
    ``None`` when no intent is active. ``speaks(flag)`` says whether the KRT
    checkout knows a flag; a field whose flag it lacks is logged as ignored.
    The soft-cost file is written beside ``pcb_out``
    (``<stem>.intent_soft_costs.json``)."""
    state = _ACTIVE.get()
    if state is None:
        return None
    c: KrtIntent = state["compiled"]
    flags: list[str] = []
    env: dict[str, str] = {}
    applied: list[str] = []
    ign: list[dict] = []
    new_nets: list[str] | None = None
    if c.regions:
        if speaks("--soft-costs"):
            path = Path(pcb_out).with_suffix(".intent_soft_costs.json")
            path.write_text(json.dumps({"regions": c.to_dict()["regions"]}, indent=1))
            flags += ["--soft-costs", str(path)]
            applied += [f"regions[{i}]:{r.kind}:{r.name}" for i, r in enumerate(c.regions)]
        else:
            ign.append(ignored("corridors/keepouts", TARGET,
                               "this KRT checkout has no --soft-costs flag"))
    if c.via_cost is not None:
        flags += ["--via-cost", str(c.via_cost)]
        applied.append(f"via_cost={c.via_cost}")
    if c.turn_cost is not None:
        if speaks("--turn-cost"):
            flags += ["--turn-cost", str(c.turn_cost)]
            applied.append(f"turn_cost={c.turn_cost}")
        else:
            ign.append(ignored("objective.bends", TARGET,
                               "this KRT checkout has no --turn-cost flag"))
    order = [n for n in c.net_order if _in_scope(n, nets)]
    if order:
        # route.py keeps explicit names in the order given, then adds what the
        # patterns match; --ordering original stops it re-sorting the list.
        new_nets = order + [p for p in (nets or ["*"]) if p not in order]
        flags += ["--ordering", "original"]
        env[DIRECT_FIRST_ENV] = "0"
        env[PLAN_TOGETHER_ENV] = "0"
        applied.append(f"net_order={order}")
    elif "--turn-cost" in flags:
        applied[-1] += TURN_COST_REACH
    entry = {"flags": flags, "nets": new_nets, "env": env,
             "applied": applied, "ignored": ign, "arm": current_arm() or TARGET,
             "prices": {"objective.vias": ("--via-cost", c.via_cost),
                        "objective.bends": ("--turn-cost", c.turn_cost)}}
    state["log"].append(entry)
    return entry


def krt_read_back(entry: dict | None, stdout: str) -> None:
    """Note in ``entry`` (:func:`krt_route_args`) the prices on the command line that KRT
    prints when it starts."""
    line = next((ln for ln in stdout.splitlines()[:20] if ln.startswith("CMD:")), "")
    if entry is None or not line:
        return
    entry["confirmed"] = {
        field: int(found[-1]) for field, (flag, sent) in entry["prices"].items()
        if sent is not None and (found := re.findall(rf"{flag}[ =](\d+)", line))}


def price_rows(log: list[dict]) -> list[dict]:
    """The prices of each KRT run in ``log``, in :mod:`.router_settings`'s row shape."""
    return [{"router": TARGET, "arm": e["arm"], "set": field, "native": flag, "sent": sent,
             "confirmed": (e.get("confirmed") or {}).get(field)}
            for e in log for field, (flag, sent) in e["prices"].items()
            if sent is not None and flag in e["flags"]]

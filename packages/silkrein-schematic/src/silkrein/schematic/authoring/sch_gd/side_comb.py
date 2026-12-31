"""SR-3437 — comb one side of an IC: fan its companions out together, then draw the wires.

``pin_pose`` (SR-3382) hangs ONE two-pin companion on the IC pin it serves. It
wires the net and the blind judge still prefers the sheet without it: a
resistor standing above its pin's row spans three pin rows, so the part is
wedged among its IC's pins and its captions land on its neighbours. One part
posed alone has no room, and nothing moves what already stands there.

This module plans a whole side at once. For the pins that leave one side of a
hub (a part of :data:`pin_pose.HUB_PINS` pins or more):

* every two-pin companion of the side's signal pins, and the decoupler of each
  of its supply pins, gets a **slot**: a depth out from the pin column, a pose
  (standing above its pin's row when its other pad goes to a rail, hanging
  below when it goes to ground, on the pin's axis otherwise) and a caption
  slot on its outward side (:func:`slot_boxes`);
* slots are handed out first-fit, nearest depth first, against everything
  already handed out: bodies, captions, the glyph on each far pad, each pin's
  row wire, the label or glyph of every pin that is not combed, and the parts
  that stay where they are. Two parts never span each other's row wire, so the
  result is a staircase: an upper pin's standing part nearer the IC than a
  lower pin's, mirrored for hanging parts. The order matters, so the fit is
  run over many orders (:func:`_solve`) and the plan that places the most
  parts at the least total depth is taken;
* an ``R`` whose far pad feeds one more part to ground or a rail (a
  compensation ``R``-``C``) takes that part with it, as one chain;
* the placer's own small parts that stand in a slot are shifted out of the
  column (:func:`evictions`, an ``open_lanes`` seed); a part a motif placed, or
  a big one, is planned round instead.

The plan is replayed by the mechanisms already there: the chains are
``pin_pose`` chain items (``"U1.6=up.R3:20.32,down.R4:7.62"``, spec ``draw``
entries generated at build time), the shifts are the ``open_lanes`` seed. Both
are recorded in the lever combo, so the sheet a user receives is one build.
The captions themselves are placed by the serializer's occupancy search, in
the room the plan left for them.

:func:`search` (behind :data:`ENABLED`) runs after the lane search and before
the single-part pose search, on the sides that carry a net still on labels.
One side per build; a plan is kept under the rule a lane shift is kept under
(``open_lanes.step_refusal``: strictly fewer nets joined by name and no new
one, no LETHAL, HARD or short gained in any lens, no port name dropped, no
drawn crossing, ...), with two differences. The sheet may grow by
:data:`MAX_AREA_GROWTH` instead of ``open_lanes.MAX_AREA_GROWTH``: room is the
point. And a plan one of whose chains declined is not kept: that part is
where the placer left it, in or beside a column planned without it.

SR-3441 — a side whose plan is not kept is offered a second, ``rich`` plan
(:func:`_plans`). What differs in it:

* a part on the pin's axis may keep both captions on one side
  (``series_above`` / ``series_below``, the ``series`` verb when replayed). The
  two-sided slot sits on both neighbouring rows, so a part to ground one row
  above a part to a rail had no slot in either pose;
* a part left without a slot is fitted again at every place in the best
  order, with its own poses and held to each axis pose (:func:`_solve`).
  First-fit gives a part the first pose that has any slot, and a part standing
  across its neighbours' rows shuts them out;
* the slots also clear where the motifs stood their parts at template time
  (:meth:`_Sheet.template_boxes`, read from the ``template_frame`` record
  ``apply_templates`` writes). The plan reads the shipped sheet, a chain is
  drawn earlier, and a decoupler a later mover shifted is clear of a slot on
  one and under it on the other: that was every declined chain on tps546c25,
  tps59124 and tps65263.

Behind :data:`HIDE_DECOUPLERS` (OFF, the judge preferred the sheet without
it), the decoupler motif's parts are not planned round at all. That motif
stands a row of them in front of the pins, so planned round they shut most of
a dense side. One that stood or stands in the plan's way is **hidden** while
the chains are drawn (the ``hide=`` item of the ``pin_pose`` value), and a
refused plan gets two repairs, once each (:func:`_repair`): a hidden decoupler
that came to rest in the plan is shifted out of it, read off the sheet the
trial built (:func:`_sweep`); and for a glyph on a part, an axis part to a
rail ends its run on a glyph the chain draws (``end.rail``).

The plain plan stays first on purpose: its kept sheets are the ones the blind
judge has seen, and a kept rich plan can wire fewer nets than it (lt3045).

Bounds: :data:`MAX_TRIALS` builds per search; depths :data:`D0` to
:data:`MAX_DEPTH`; :data:`PERM_MAX` / :data:`SAMPLES` orders per side, and in
the rich plan :data:`FORCE_ROUNDS` x :data:`FORCE_PARTS` re-fits.
"""
from __future__ import annotations

import itertools
import math
import random

from .search_stops import at_limit

#: A/B switch. ``False``: the selector never plans (a recorded plan still applies).
#: ON. On the routine corpus it keeps two plans, six nets off labels (lt3045
#: ILIM, PG, SET; mcu_decoupling_congestion IO0, IO1, IO2), puts none on, and
#: gains no LETHAL or HARD in any lens. The blind judge preferred the combed
#: sheet on both (2-0, both orders, four identical controls clean); two sheets
#: are evidence, not a gate. SR-3441: the rich plan keeps two more: tps546c23
#: (BOOT and six more nets off labels; judge: head, both orders) and lmr33630
#: (BOOT and SW, on the selector's pick before its ladder; judge: tie). On the
#: other sheets with nets on labels both plans are refused by the keep rule;
#: see the issue, and :data:`HIDE_DECOUPLERS` for tps546c25.
ENABLED = True
#: SR-3441, A/B switch of the rich plan's treatment of the decoupler motif's
#: parts. ``False``: they are obstacles, where they stand and where the motif
#: stood them. ``True``: they are not; one in the plan's way is hidden while
#: the chains are drawn (``hide=``), and a refused plan gets its repairs
#: (:func:`_repair`).
#: OFF. Switched on, the search keeps one more plan on
#: the routine corpus, tps546c25: BOOT, EN, MSEL1, PHASE, PMB_CLK, PMB_DATA,
#: FB and MSEL2 off labels (all six of that sheet's converted nets), none on,
#: no LETHAL or HARD gained in any lens (ink (0,3,9,19) -> (0,1,7,11)), area
#: -9 %. The blind judge preferred the base sheet in both orders ("many long
#: parallel wires from scattered parts across the sheet into U1, ambiguous
#: crossings near C12/BOOT"): the pull-up staircase reaches 71 mm. The wires
#: are there to be had; the plan needs to be more compact before it ships.
HIDE_DECOUPLERS = False
#: Builds one search may spend on one sheet. Six until SR-3441; a rich plan can
#: take four by itself (``port_labels``, the sweep, the ended runs).
MAX_TRIALS = 8
#: The ink bounding box of the sheet may grow by this fraction at most. The
#: lane search allows a quarter; a comb is allowed to double the sheet.
MAX_AREA_GROWTH = 1.0
#: The nearest slot to the pin column, the depth grid, the furthest slot (mm).
D0 = 10.16
STEP = 2.54
MAX_DEPTH = 81.28
#: What a pin that is not combed keeps clear in front of it (its glyph or label).
BAND = 7.62
#: Caption character advance (mm) at the default 1.27 mm text size.
CHAR = 1.1
#: Half the height a row wire keeps clear.
ROW_MARGIN = 1.0
#: The run past the last part of a row that carries the row's net name.
LABEL_STUB = 3.81
#: The wire between a series part and the part hanging off its far pad.
LINK_GAP = 2.54
#: A decoupler this near (mm, Manhattan) a supply pin of the side is that pin's.
NEAR_DECAP = 30.0
#: Every order of up to this many parts is tried; above it, :data:`SAMPLES` drawn ones.
PERM_MAX = 5
SAMPLES = 150
#: SR-3441: rounds of holding one more unplaced part to an axis pose, and the
#: unplaced parts tried per round.
FORCE_ROUNDS = 3
FORCE_PARTS = 4
#: What a two-pin part that stays keeps clear above and below it (captions, glyphs).
STAY_Y = 3.81
#: SR-3441: clearance (mm) round a motif part where it stood at template time.
TEMPLATE_PAD = 1.27
#: The furthest an evicted part is shifted, in lanes.
EVICT_LANES = 30
#: Set to a list to collect what the search tried. ``None`` collects nothing.
TRACE: list | None = None
#: #443 A/B switch: every slot of a side also clears the pin-name strip the side
#: will have (:func:`_strip_box`) — from the pin tips out to the farthest name
#: the plan leaves at a tip, across every row from the first such pin to the
#: last — not only the band in front of each named pin's own row. ``False`` is
#: the pre-#443 plan.
STRIP_AWARE = True
#: The tag of the strip's static box: a row's own wire runs through it.
_STRIP = "strip"

_NATURAL = {"rail": "up", "gnd": "down"}
#: SR-3441: a part on the pin's axis keeps a caption slot on both neighbouring
#: rows (``series``), or a two-line one above it or below it only.
_AXIS = ("series", "series_below", "series_above")
#: Height (mm) of the two-line caption slot of a one-sided axis pose.
CAPTION_STACK = 6.0


def _on_axis(pose: str) -> bool:
    return pose in _AXIS


def _hit(a, b) -> bool:
    return (a[0] < b[2] - 1e-6 and a[2] > b[0] + 1e-6
            and a[1] < b[3] - 1e-6 and a[3] > b[1] + 1e-6)


# --- the box model -----------------------------------------------------------

def slot_boxes(it: dict, pose: str, d: float) -> list:
    """The boxes ``(u0, y0, u1, y1)`` a companion takes in pose ``pose`` at
    depth ``d``: ``u`` is millimetres out from the pin column, ``y`` the sheet's.
    Body with its leads, the caption slot, the glyph or stub on the far pad,
    a supply rail's glyph on the near pad, and the part chained to the far pad."""
    y, span, hw = it["y"], it["span"], it["hw"]
    glyph = it["kind"] != "sig"
    out = []
    if _on_axis(pose):
        # on the pin's axis; the far pad's glyph points outward, on the row
        out.append((d + 0.5, y - hw, d + span - 0.5, y + hw))
        cw = max(span, it["cap_w"])
        mid = d + span / 2.0
        up = CAPTION_STACK if pose.endswith("above") else 0.0 if pose.endswith("below") else 3.0
        down = CAPTION_STACK if pose.endswith("below") else 0.0 if pose.endswith("above") else 3.0
        out.append((mid - cw / 2.0, y - hw - up, mid + cw / 2.0, y + hw + down))
        if it.get("link"):
            out += slot_boxes(it["link"], _NATURAL[it["link"]["kind"]], d + span + LINK_GAP)
            out.append((d + span, y - ROW_MARGIN, d + span + LINK_GAP, y + ROW_MARGIN))
        else:
            reach = max(3.81, it["name_w"] + 2.54) if glyph else 2.54
            out.append((d + span, y - 1.27, d + span + reach, y + 1.27))
        return out
    s = -1.0 if pose == "up" else 1.0
    far = y + s * span
    lo, hi = sorted((y + s * 1.1, far))
    out.append((d - hw, lo, d + hw, hi))
    mid = y + s * span / 2.0
    out.append((d + hw + 0.3, mid - 3.4, d + hw + 0.3 + it["cap_w"], mid + 3.4))
    lo, hi = sorted((far, far + s * (5.0 if glyph else 2.54)))
    gw = (max(2.54, it["name_w"]) if glyph else 2.54) / 2.0
    out.append((d - gw, lo, d + gw, hi))
    if it["own_glyph"]:
        gw = max(2.54, CHAR * len(it["net"])) / 2.0
        lo, hi = sorted((y - s * 1.1, y - s * 5.0))
        out.append((d - gw, lo, d + gw, hi))
    return out


def _row_boxes(y: float, d: float, name_len: int) -> tuple:
    """What a pin's row takes when its last part is at depth ``d``: the wire,
    and past it the net's name (a label on the wire's outward end, its text
    above the wire)."""
    return ((0.0, y - ROW_MARGIN, d, y + ROW_MARGIN),
            (d, y - 2.2, d + LABEL_STUB + CHAR * name_len, y + ROW_MARGIN))


def _poses(it: dict, rich: bool = False) -> tuple:
    """The poses a part is offered, likeliest first. ``rich`` adds the
    one-sided axis poses (SR-3441)."""
    axis = _AXIS if rich else _AXIS[:1]
    if it.get("link"):
        return axis
    if it["kind"] != "sig":
        return (_NATURAL[it["kind"]], *axis)
    # a capacitor lying on the axis has its captions inside its plates
    return ("down", "up", *axis) if it["ref"][:1] == "C" else ("series", "down", "up", *axis[1:])


def _blocked(bx, own, y, placed, rows, names) -> float:
    """``0`` when a part's boxes ``bx`` and its row's boxes ``own`` clear
    everything placed; otherwise how much deeper (mm, whole steps) the part
    has to go before they can. A box rides out with the part, so the depths
    skipped are ones it cannot fit at; a row wire that is crossed is crossed
    at every depth beyond, which is past :data:`MAX_DEPTH`."""
    need = 0.0
    for b in placed:
        if own and b[4] != y and b[4] != _STRIP:
            if _hit(own[0], b):
                return MAX_DEPTH
            if len(own) > 1 and _hit(own[1], b):
                need = max(need, STEP)
        for c in bx:
            if _hit(c, b):
                need = max(need, b[2] - c[0])
    if not need:
        for y2, lst in rows.items():
            if y2 == y:
                continue
            for r in _row_boxes(y2, max(dd for dd, _p in lst), names[y2])[
                    :1 if any(_on_axis(pp) for _d, pp in lst) else 2]:
                for c in bx:
                    if _hit(c, r):
                        need = max(need, r[2] - c[0])
    return STEP * max(1, math.ceil((need - 1e-6) / STEP)) if need else 0.0


def _first_fit(order, static, d0: float, forced: dict | None = None,
               rich: bool = False) -> dict:
    """``{ref: (pose, depth)}`` — each part of ``order`` at the nearest depth
    its boxes and its row wire clear everything placed before it. ``forced``
    (``{ref: pose}``) gives a part one pose instead of its own list."""
    placed = list(static)             # (u0, y0, u1, y1, row y or None)
    rows: dict = {}                   # row y -> [(depth, pose)]
    names: dict = {}                  # row y -> len(net name)
    out: dict = {}
    for it in order:
        y = it["y"]
        mine = rows.get(y, [])
        series_at = next((dd for dd, pp in mine if _on_axis(pp)), None)
        best = None
        for pose in ((forced[it["ref"]],) if forced and it["ref"] in forced
                     else _poses(it, rich)):
            if best is not None:
                break                 # a later pose only when the one before it has no slot
            d = d0
            while d <= MAX_DEPTH and (series_at is None or d < series_at):
                # a series part ends its row's chain: nothing of the row beyond it
                more = STEP
                if not _on_axis(pose) or (series_at is None and all(dd < d for dd, _p in mine)):
                    bx = slot_boxes(it, pose, d)
                    reach = max([d, *(dd for dd, _p in mine)])
                    own = () if it["own_glyph"] else _row_boxes(y, reach, len(it["net"]))
                    if _on_axis(pose) or any(_on_axis(pp) for _d, pp in mine):
                        own = own[:1]     # the row's net ends on the series part
                    more = _blocked(bx, own, y, placed, rows, names)
                    if not more:
                        best = (pose, d, bx)
                        break
                d = round(d + more, 2)
        if best is None:
            continue
        pose, d, bx = best
        out[it["ref"]] = (pose, d)
        placed += [(*b, y) for b in bx]
        if not it["own_glyph"]:
            rows.setdefault(y, []).append((d, pose))
            names[y] = len(it["net"])
    return out


def _solve(items: list, static: list, d0: float = D0, rich: bool = False) -> tuple:
    """``(solution, orders tried)`` — the best first-fit over orders: most
    parts placed, fewest off their natural pose, least total depth. The first
    order is the staircase's own (rail parts top down, ground parts bottom
    up); every order when there are few parts, a fixed sample otherwise."""
    def cost(sol):
        return (len(items) - len(sol),
                sum(1 for it in items if it["ref"] in sol
                    and sol[it["ref"]][0] != _NATURAL.get(it["kind"], sol[it["ref"]][0])),
                round(sum(d for _p, d in sol.values()), 2))

    seed = ([i for i in items if i["kind"] == "rail"]
            + sorted((i for i in items if i["kind"] == "gnd"), key=lambda i: -i["y"])
            + [i for i in items if i["kind"] == "sig"])
    if len(items) <= PERM_MAX:
        orders = itertools.permutations(seed)
    else:
        rng = random.Random(",".join(i["ref"] for i in seed))
        orders = [seed, *(rng.sample(seed, len(seed)) for _ in range(SAMPLES))]
    best, best_cost, best_order, tried = {}, None, seed, 0

    def run(order, forced=None) -> bool:
        nonlocal best, best_cost, best_order, tried
        tried += 1
        sol = _first_fit(order, static, d0, forced, rich)
        c = cost(sol)
        if best_cost is None or c < best_cost:
            best, best_cost, best_order = sol, c, list(order)
            return True
        return False

    for order in orders:
        run(order)
    if not rich:
        return best, tried
    # SR-3441: first-fit gives a part the first pose that has any slot, so a part
    # standing across its neighbours' rows shuts them out (max38641: R2 up from
    # EN spans the RSEL and VOUT rows). Each part left without a slot is tried
    # at every place in the best order, with its own poses and held to each axis
    # pose, and what places more parts is kept.
    forced: dict = {}
    for _round in range(FORCE_ROUNDS):
        left = [it for it in items if it["ref"] not in best][:FORCE_PARTS]
        base, gain = best_order, None
        for it in left:
            rest = [o for o in base if o is not it]
            for pose in (None, *_AXIS):      # its own poses first, at another place
                trial = forced if pose is None else {**forced, it["ref"]: pose}
                for k in range(len(rest) + 1):
                    if run([*rest[:k], it, *rest[k:]], trial):
                        gain = trial
        if gain is None:
            break
        forced = gain
    return best, tried


# --- reading the sheet ---------------------------------------------------------

def _motif_owned(res) -> set:
    """Refs some Layer-2 template placed (the decoupler's included)."""
    return {r for e in (getattr(res, "layer2", None) or {}).get("engaged", ()) or ()
            for r in e.get("owns_refs", ()) or ()}


def _span(part, catalog) -> float:
    from ..sch.geometry import pin_world_position
    from ._util import _lib_id
    pads = [str(p) for p in catalog.pin_numbers(_lib_id(part))]
    a = pin_world_position(part, pads[0], catalog)
    b = pin_world_position(part, pads[1], catalog)
    return round(abs(a[0] - b[0]) + abs(a[1] - b[1]), 2)


def _half_width(res, ref: str) -> float:
    bb = res.ref_bboxes.get(ref)
    return 1.27 if not bb else max(1.02, min(bb[2] - bb[0], bb[3] - bb[1]) / 2.0)


class _Sheet:
    """The census of one shipped build that every side's plan reads."""

    def __init__(self, res, circuit):
        from silkrein.core.authoring.sch.net_roles import is_ground_net, is_power_net

        from . import open_lanes
        self.res, self.circuit = res, circuit
        self.pins, _on, self.movable = open_lanes._census(res, circuit)
        self.nets = {n.name: [(r, str(p)) for r, p in n.nodes] for n in circuit.nets}
        self.pin_net = {(r, p): n for n, nodes in self.nets.items() for r, p in nodes}
        self.value = {p.ref: str(getattr(p, "value", "") or "") for p in circuit.parts}
        self.on_labels = (frozenset(open_lanes.converted_nets((None, res)))
                          & open_lanes._labels(res))
        self.owned = _motif_owned(res)
        self.decouplers = {r for e in (getattr(res, "layer2", None) or {}).get("engaged", ())
                           or () if e.get("template") == "decoupler"
                           for r in e.get("owns_refs", ()) or ()}
        self.ground, self.power = is_ground_net, is_power_net
        self._reach: dict | None = None
        self._pool_built: tuple | None = None
        #: #443: name reaches a re-plan holds the strip to (:func:`_strip_box`).
        self.floors: dict | None = None

    def template_boxes(self, hub: str) -> dict:
        """``{ref: box}`` — where the motif-placed parts stood at template
        time, in this sheet's coordinates, pins included (SR-3441). A ``draw``
        chain is checked against THAT frame: a decoupler a later mover shifted
        is clear of a slot on the shipped sheet and under it when the chain is
        drawn (tps546c25: ``R7`` on ``C2``'s pin tip)."""
        from dataclasses import replace

        from ..sch.geometry import pin_world_position
        from ._util import _lib_id
        res, out = self.res, {}
        # the last one: a build that re-enters the template pass records each
        records = list(getattr(getattr(res, "diag", None), "records", ()) or ())
        rec = next((r for r in reversed(records)
                    if r.component == "templates" and r.rule == "template_frame"), None)
        f = getattr(rec, "features", None) or {}
        was = (f.get("placed") or {}).get(hub) or (f.get("seed") or {}).get(hub)
        if hub not in res.parts or was is None:
            return out
        dx, dy = res.parts[hub].at_mm[0] - was[0], res.parts[hub].at_mm[1] - was[1]
        for ref, (x, y, rot) in (f.get("placed") or {}).items():
            bb, now = res.ref_bboxes.get(ref), res.parts.get(ref)
            if bb is None or now is None or ref == hub:
                continue
            w, h = (bb[2] - bb[0]) / 2.0, (bb[3] - bb[1]) / 2.0
            if round((rot - now.rotation_deg) % 180.0) == 90:
                w, h = h, w
            cx, cy = x + dx, y + dy
            xs, ys = [cx - w, cx + w], [cy - h, cy + h]
            try:
                then = replace(now, at_mm=(cx, cy), rotation_deg=rot)
                for pad in res.catalog.pin_numbers(_lib_id(now)):
                    px, py = pin_world_position(then, str(pad), res.catalog)
                    xs.append(px)
                    ys.append(py)
            except Exception:
                pass
            out[ref] = (min(xs), min(ys), max(xs), max(ys))
        return out

    def _pool(self):
        """The obstacle pool of the sheet this build SHIPS — serialized as the
        goldens record it (``golden._serialize``, every ship-frame rung) and
        parsed — built once (#443); ``None`` when it cannot be built. But for the
        driver flags: they stay at their marks (#1145). The ship step finds a flag
        its own place LAST, in the room that is left, so a plan that reads it already
        moved takes that room (lt3045: U1.11 reads 9.1 mm for 11.6, the comb is
        planned a lane shallower, and PG is struck through by its own wire). Not a pool
        built from the geometry: that draws captions along the part and at their
        default offsets, and read mcu_decoupling_congestion's clean comb as in
        the strip."""
        if self._pool_built is None:
            import copy

            from silkrein.core import sexpr

            from ..sch.obstacle_pool_parser_build import build_pool_from_sch
            from .verification.golden import _serialize
            try:
                text = _serialize(copy.deepcopy(self.res), flags_own_place=False)
                self._pool_built = (build_pool_from_sch(tree=sexpr.loads(text)),)
            except (KeyError, LookupError, TypeError, ValueError, AttributeError):
                self._pool_built = (None,)
        return self._pool_built[0]

    def name_reach(self) -> dict:
        """``{"REF.PAD": mm}`` — how far each IC pin's name reaches out of its
        tip on this sheet (``sch.pin_label_strip.pin_name_reach``); ``{}`` when
        the sheet cannot be read. Read once (#443)."""
        if self._reach is None:
            from ..sch.pin_label_strip import pin_name_reach
            pool = self._pool()
            self._reach = {} if pool is None else pin_name_reach(pool)
        return self._reach

    def strip_hits(self, hub: str, refs) -> bool:
        """#443 — does this sheet draw a body or caption of one of ``refs`` in a
        pin-name strip of ``hub`` (``sch.pin_label_strip.strip_intrusions``)?"""
        from ..sch.pin_label_strip import strip_intrusions
        pool = self._pool()
        return pool is not None and any(
            h["ic"] == hub and h["of"] in refs for h in strip_intrusions(pool))

    def rail(self, net: str) -> bool:
        return self.power(net) or self.ground(net)

    def other_net(self, ref: str, net: str) -> str:
        return next((n for (r, _p), n in sorted(self.pin_net.items())
                     if r == ref and n != net), "")

    def kind(self, other: str) -> str:
        return "gnd" if self.ground(other) else "rail" if self.power(other) else "sig"

    def cap_w(self, ref: str) -> float:
        return CHAR * max(len(ref), len(self.value.get(ref, ""))) + 1.0

    def item(self, ref: str, hub: str, pad: str, net: str, y: float, covered: bool) -> dict:
        other = self.other_net(ref, net)
        return {"ref": ref, "hub": hub, "pad": pad, "net": net, "y": y,
                "kind": self.kind(other), "other": other,
                "span": _span(self.res.parts[ref], self.res.catalog),
                "hw": _half_width(self.res, ref), "cap_w": self.cap_w(ref),
                "name_w": CHAR * len(other),
                "own_glyph": self.power(net) and not covered}

    def sides(self) -> list:
        """``[(hub, side, rows)]`` for every hub side with pins: ``side`` is
        +1 / -1 (the pins leave rightward / leftward), ``rows`` the pins top
        down as ``(y, tip x, pad, net)``. ICs before connectors."""
        from ..sch.geometry import pin_outward_unit, pin_world_position
        from .pin_pose import _CONNECTOR, HUB_PINS
        res, out = self.res, []
        hubs = sorted((r for r, k in self.pins.items() if k >= HUB_PINS and r in res.parts),
                      key=lambda r: (r[:1] in _CONNECTOR, r))
        for hub in hubs:
            rows: dict = {1: [], -1: []}
            for (r, pad), net in sorted(self.pin_net.items()):
                if r != hub:
                    continue
                try:
                    tip = pin_world_position(res.parts[hub], pad, res.catalog)
                    ox, oy = pin_outward_unit(res.parts[hub], pad, res.catalog)
                except Exception:
                    continue
                if abs(ox) >= abs(oy):
                    rows[1 if ox > 0 else -1].append((round(tip[1], 2), round(tip[0], 2), pad, net))
            out += [(hub, side, sorted(rs)) for side, rs in sorted(rows.items()) if rs]
        return out


def _row_companions(sheet: _Sheet, hub: str, rows: list, pad: str, net: str, y: float,
                    taken: set) -> list:
    """The parts that get a slot on the row of ``hub.pad``."""
    res, nodes = sheet.res, sheet.nets[net]

    def free(r):
        return sheet.pins.get(r, 0) == 2 and sheet.movable(r) and r not in taken

    if sheet.ground(net):
        return []
    if sheet.power(net):
        # the decouplers standing at this supply pin, not the rail's every part
        out = []
        for r, _p in nodes:
            if not free(r) or not sheet.ground(sheet.other_net(r, net)):
                continue
            cx, cy = res.parts[r].at_mm
            dist, nearest = min((abs(cy - y2) + abs(cx - x2), p2)
                                for y2, x2, p2, n2 in rows if n2 == net)
            if nearest == pad and dist <= NEAR_DECAP:
                out.append(r)
        return list(dict.fromkeys(out))
    if sum(1 for r, _p in nodes if r == hub) != 1:
        return []                     # a net on several pins of the hub is a bus, not a row
    return list(dict.fromkeys(r for r, _p in nodes if free(r)))


def _link(sheet: _Sheet, it: dict, taken: set) -> dict | None:
    """The part chained to ``it``'s far pad: its far net has that one more
    two-pin part, which goes on to ground or a rail."""
    net = it["other"]
    if it["kind"] != "sig" or not net:
        return None
    rest = [(r, p) for r, p in sheet.nets.get(net, ()) if r != it["ref"]]
    if len(rest) != 1:
        return None
    ref = rest[0][0]
    if sheet.pins.get(ref, 0) != 2 or not sheet.movable(ref) or ref in taken:
        return None
    link = sheet.item(ref, it["hub"], it["pad"], net, it["y"], covered=True)
    return link if link["kind"] != "sig" else None


def _side_items(sheet: _Sheet, hub: str, rows: list, taken: set) -> tuple:
    """``(items, static, refs)`` of one hub side: an item per companion of each
    row, the band each row without one keeps clear in front of its pin, and
    every part the items pose."""
    res = sheet.res
    items, static, mine = [], [], set()
    for y, _x, pad, net in rows:
        comps = _row_companions(sheet, hub, rows, pad, net, y, taken | mine)
        covered = all(r in comps for r, p in sheet.nets[net] if (r, p) != (hub, pad))
        row_items = [sheet.item(r, hub, pad, net, y, covered) for r in comps]
        for it in row_items:
            link = _link(sheet, it, taken | mine | set(comps))
            if link is not None and len(row_items) == 1:
                it["link"] = link
                mine.add(link["ref"])
        mine |= set(comps)
        if row_items:
            items += row_items
        else:
            # a glyph, or the net's name when the build draws it as a label
            named = (getattr(res, "net_render", None) or {}).get(net) != "power"
            band = max(BAND, 5.08 + CHAR * len(net) + 1.27) if named else BAND
            static.append((0.0, y - ROW_MARGIN, band, y + ROW_MARGIN, None))
    return items, static, mine


def _strip_box(sheet: _Sheet, rows: list, items: list) -> tuple | None:
    """#443 — the pin-name strip this side will have once the plan is drawn,
    as a static box ``(u0, y0, u1, y1, _STRIP)``, or ``None``.

    Predicted (``sch.pin_label_strip.predicted_strip``), not read off the
    sheet: the plan itself takes names off the rows it combs. A row keeps its
    name at the tip when the plan gives it no part, or only a decoupler that
    keeps its own glyph there; it is a glyph on a rail or on a net the build
    draws with power glyphs, a label otherwise. When the side is planned
    again past the strip its first trial drew (:func:`_past_drawn_strip`),
    the reaches read off that trial are floors (``_Sheet.floors``). The sheet
    the plan reads is not a floor: the comb moves its names (an L-stub glyph
    of mcu_decoupling_congestion's that the comb redraws stood every slot a
    pitch deeper)."""
    from ..sch.pin_label_strip import predicted_strip
    wired = {it["y"] for it in items if not it["own_glyph"]}
    render = getattr(sheet.res, "net_render", None) or {}
    hub = items[0]["hub"] if items else ""
    seen = sheet.floors or {}
    named = [(y, net, sheet.rail(net) or render.get(net) == "power",
              seen.get(f"{hub}.{pad}", 0.0))
             for y, _x, pad, net in rows if y not in wired]
    strip = predicted_strip(named)
    return None if strip is None else (0.0, strip[1], strip[0], strip[2], _STRIP)


def plan_side(sheet: _Sheet, hub: str, side: int, rows: list, taken: set,
              rich: bool = False) -> dict | None:
    """The plan of one hub side, or ``None`` when it places nothing:
    ``{"hub", "side", "tip_x", "items", "skipped", "orders"}``. Each item
    carries its ``pose`` and ``depth``.

    ``rich`` (SR-3441) is the second plan a side is offered when the first is
    not kept: a part on the axis may keep its captions on one side only, a
    part left without a slot is fitted again, and the slots also clear where
    the motifs stood their parts at template time. Under
    :data:`HIDE_DECOUPLERS` the decoupler motif's parts are not obstacles and
    ``hidden`` names the ones in the plan's way."""
    res = sheet.res
    tip_x = side * max(side * x for _y, x, _p, _n in rows)
    items, static, mine = _side_items(sheet, hub, rows, taken)
    skipped: list = []
    if not items:
        return None
    strip = _strip_box(sheet, rows, items) if STRIP_AWARE else None
    if strip is not None:
        static.append(strip)

    def stays(ref):
        """The box of a part that stays where it is, captions and glyphs allowed for."""
        bb = res.ref_bboxes.get(ref)
        if bb is None:
            return None
        u0, u1 = sorted((side * (bb[0] - tip_x), side * (bb[2] - tip_x)))
        if u1 <= 0:
            return None
        two = sheet.pins.get(ref, 0) == 2
        gx = 1.27 + (sheet.cap_w(ref) if two else 0.0)
        gy = STAY_Y if two else 1.27
        return (u0 - gx, bb[1] - gy, u1 + gx, bb[3] + gy, None)

    def evictable(ref):
        return sheet.movable(ref) and ref not in sheet.owned

    # what stays where it is: big parts and parts a motif placed (the placer's
    # own small parts are evicted afterwards). SR-3441, the rich plan under
    # :data:`HIDE_DECOUPLERS`: not the decoupler motif's. That motif stands a
    # row of them in front of the pins, and planned round they shut most of
    # the side (tps546c25: 8 of 12 parts without a slot). One in the plan's way
    # is hidden for the draw instead (``hidden`` below).
    loose = sheet.decouplers - mine if rich and HIDE_DECOUPLERS else set()
    static += [b for ref in sorted(res.ref_bboxes) if ref != hub and ref not in mine
               and ref not in loose and not evictable(ref) and (b := stays(ref)) is not None]
    # ... and where the motifs stood their parts when the chains are drawn
    frame: dict = {r: [b[:4]] for r in sorted(loose) if (b := stays(r)) is not None}
    for ref, bb in sorted(sheet.template_boxes(hub).items()) if rich else ():
        u0, u1 = sorted((side * (bb[0] - tip_x), side * (bb[2] - tip_x)))
        if ref in mine or u1 <= 0:
            continue
        box = (u0 - TEMPLATE_PAD, bb[1] - TEMPLATE_PAD, u1 + TEMPLATE_PAD, bb[3] + TEMPLATE_PAD)
        if ref in loose:
            frame.setdefault(ref, []).append(box)
        else:
            static.append((*box, None))
    tried = 0
    while True:
        sol, n = _solve(items, static, rich=rich)
        tried += n
        # a part with no slot that cannot be evicted either stays in the column:
        # the rest is planned again round it
        stuck = [it for it in items if it["ref"] not in sol and not evictable(it["ref"])]
        skipped += [it["ref"] for it in items if it["ref"] not in sol]
        items = [it for it in items if it["ref"] in sol]
        if not stuck or not items:
            break
        static += [b for it in stuck if (b := stays(it["ref"])) is not None]
    done = []
    for it in items:
        it["pose"], it["depth"] = sol[it["ref"]]
        done.append(it)
    if not done:
        return None
    plan = {"hub": hub, "side": side, "tip_x": tip_x, "items": done, "skipped": skipped,
            "orders": tried, "rich": rich}
    env = _envelope(plan)
    plan["hidden"] = sorted(r for r, boxes in frame.items()
                            if any(_hit(b, e) for b in boxes for e in env))
    return plan


def _envelope(plan: dict) -> list:
    """Every box a plan draws in, in side coordinates: its parts' slots and
    each row's wire out to its last part."""
    env, depth = [], {}
    for it in plan["items"]:
        if not it["own_glyph"]:
            depth[it["y"]] = max(depth.get(it["y"], 0.0), it["depth"])
        env += slot_boxes(it, it["pose"], it["depth"])
    env += [(0.0, y - ROW_MARGIN, d, y + ROW_MARGIN) for y, d in depth.items()]
    return env


def plan_refs(plan: dict) -> set:
    """Every part a plan poses."""
    return ({i["ref"] for i in plan["items"]}
            | {i["link"]["ref"] for i in plan["items"] if i.get("link")})


# --- the plan as combo values --------------------------------------------------

def chains(plan: dict, ended: bool = False) -> dict:
    """``{"HUB.PAD": [(verb, ref, gap), ...]}`` — the plan as ``pin_pose``
    chain items: per pin its parts nearest first, each with the wire run that
    precedes it. ``ended`` (SR-3441): a part on the axis whose far pad goes to
    ground or a rail gets a short run past it that ends on the glyph
    (``end.rail``), instead of the glyph the power pass hangs off its pad."""
    by_pin: dict = {}
    for it in plan["items"]:
        by_pin.setdefault(it["pad"], []).append(it)
    out: dict = {}
    for pad, its in by_pin.items():
        its.sort(key=lambda i: (_on_axis(i["pose"]), i["depth"]))
        steps, at = [], 0.0
        for it in its:
            axis = _on_axis(it["pose"])
            steps.append(("series" if axis else it["pose"], it["ref"], round(it["depth"] - at, 2)))
            at = it["depth"]
            if axis and it.get("link"):
                steps.append((_NATURAL[it["link"]["kind"]], it["link"]["ref"], LINK_GAP))
            elif axis and ended and it["kind"] != "sig":
                steps.append(("end", "rail", LINK_GAP))     # its far pad's glyph, on the axis
        out[f"{plan['hub']}.{pad}"] = steps
    return out


def evictions(sheet: _Sheet, plan: dict, loose=frozenset()) -> dict:
    """``{ref: (dx, dy)}`` — the placer's own small parts standing where the
    plan puts a part, a caption or a row wire, each shifted by whole lanes to
    the nearest place clear of the plan and of every other part. ``loose``
    names motif parts that may be shifted too (SR-3441: the decouplers a plan
    hides)."""
    res, side, tip_x = sheet.res, plan["side"], plan["tip_x"]
    posed = plan_refs(plan)
    env, depth = [], {}
    for it in plan["items"]:
        if not it["own_glyph"]:
            depth[it["y"]] = max(depth.get(it["y"], 0.0), it["depth"])
        for b in slot_boxes(it, it["pose"], it["depth"]):
            x0, x1 = sorted((tip_x + side * b[0], tip_x + side * b[2]))
            env.append((x0, b[1], x1, b[3]))
    for y, d in depth.items():
        x0, x1 = sorted((tip_x, tip_x + side * d))
        env.append((x0, y - ROW_MARGIN, x1, y + ROW_MARGIN))
    fixed = {r: bb for r, bb in res.ref_bboxes.items() if bb is not None and r not in posed}

    def padded(ref, bb, dx=0.0, dy=0.0):
        gy = 3.81 if sheet.pins.get(ref, 0) == 2 else 1.27
        return (bb[0] - 1.27 + dx, bb[1] - gy + dy, bb[2] + 1.27 + dx, bb[3] + gy + dy)

    lanes = range(-EVICT_LANES, EVICT_LANES + 1)
    shifts = sorted(((i * STEP, j * STEP) for i in lanes for j in lanes if i or j),
                    key=lambda v: (abs(v[0]) + abs(v[1]), v))
    seed: dict = {}
    for ref in sorted(fixed):
        bb = fixed[ref]
        if (not sheet.movable(ref) or (ref in sheet.owned and ref not in loose)
                or not any(_hit(padded(ref, bb), e) for e in env)):
            continue
        for dx, dy in shifts:
            box = padded(ref, bb, dx, dy)
            if any(_hit(box, e) for e in env) or any(
                    r2 != ref and _hit(box, b2) for r2, b2 in fixed.items()):
                continue
            seed[ref] = (round(dx, 2), round(dy, 2))
            fixed[ref] = (bb[0] + dx, bb[1] + dy, bb[2] + dx, bb[3] + dy)
            break
    return seed


def describe(plan: dict) -> str:
    """One line for a trace or a report."""
    def one(i):
        link = f"+{i['link']['ref']}" if i.get("link") else ""
        return f"{i['ref']}{link}@{i['pad']}({i['net']})={i['pose']}{i['depth']:g}"
    return (f"{plan['hub']} side {plan['side']:+d}: " + ", ".join(one(i) for i in plan["items"])
            + (f"; no slot for {plan['skipped']}" if plan["skipped"] else "")
            + (f"; hides {plan['hidden']}" if plan.get("hidden") else ""))


# --- the search ----------------------------------------------------------------

def _declines(res) -> int:
    return sum(1 for r in getattr(getattr(res, "diag", None), "records", ()) or ()
               if r.component == "user_pose" and r.decision == "declined")


def _trial_combo(sheet: _Sheet, combo: dict, plan: dict) -> dict:
    """``combo`` with ``plan`` added: its chains on ``pin_pose``, and on
    ``open_lanes`` its evictions, less any earlier shift of a part it poses."""
    from . import open_lanes, pin_pose
    posed = plan_refs(plan)
    seed = {r: v for r, v in open_lanes.decode(combo.get("open_lanes")).items()
            if r not in posed}
    for ref, (dx, dy) in evictions(sheet, plan).items():
        px, py = seed.get(ref, (0.0, 0.0))
        seed[ref] = (round(px + dx, 2), round(py + dy, 2))
    value = pin_pose.encode_chains({**pin_pose.decode_chains(combo.get("pin_pose")),
                                    **chains(plan)})
    value = pin_pose.with_hidden(value, {*pin_pose.decode_hidden(combo.get("pin_pose")),
                                         *plan.get("hidden", ())})
    # SR-1866 turns ``label_outward_justify`` on by itself for a spec with
    # ``draw`` entries; a generated chain is one, so the combo says it.
    return {**combo, "pin_pose": value, "open_lanes": open_lanes.encode(seed),
            "label_outward_justify": True}


def _judge(ctx, plan, combo, current, base_area):
    """``(shipped build, refusal)`` of one trial combo; ``None`` keeps it."""
    from . import open_lanes
    res = open_lanes.shipped(ctx.spec, combo)
    if res is None:
        why = "no build"
    elif _declines(res) > _declines(current[1]):
        why = "a planned chain declined"
    elif not open_lanes._labels(res) < open_lanes._labels(current[1]):
        why = ("no net comes off labels"
               if open_lanes._labels(res) >= open_lanes._labels(current[1])
               else "puts another net on labels")
    else:
        # the comb's own area bound, through the lane search's test
        scaled = base_area * (1.0 + MAX_AREA_GROWTH) / (1.0 + open_lanes.MAX_AREA_GROWTH)
        why = open_lanes.step_refusal(ctx, (combo, res), current, scaled)
    if TRACE is not None:
        TRACE.append({"plan": describe(plan), "pin_pose": combo.get("pin_pose"),
                      "open_lanes": combo.get("open_lanes"),
                      "port_labels": bool(combo.get("port_labels")), "outcome": why or "kept"})
    return res, why


def _plans(sheet: _Sheet, hub: str, side: int, rows: list, taken: set) -> list:
    """The plans one side is offered, in turn: the plain staircase, then the
    ``rich`` one (SR-3441) when it differs. The plain one first: it is the plan
    whose kept sheets the blind judge has seen, and a richer plan that is kept
    can wire fewer nets than it (lt3045: with ``R2`` laid on the ILIM axis the
    sheet ships ILIM and PG on labels again)."""
    out: list = []
    for rich in (False, True):
        plan = plan_side(sheet, hub, side, rows, taken, rich=rich)
        if plan is not None and all(
                (chains(plan), plan.get("hidden")) != (chains(p), p.get("hidden")) for p in out):
            out.append(plan)
    return out


def _sweep(ctx, plan: dict, trial: dict, res) -> dict | None:
    """``trial`` with the parts that stand in the plan's way on the sheet it
    BUILT shifted out of it, or ``None`` when the plan hides nothing or nothing
    stands there (SR-3441). A hidden decoupler stays the decoupler motif's, and
    the spread that moves those off each other knows nothing of the comb
    (tps546c25: ``C9`` under ``R1``'s rail glyph); it is only on the built
    sheet that where it went can be read. One more build, once per plan."""
    from . import open_lanes
    if res is None or not plan.get("hidden"):
        return None
    built = _Sheet(res, ctx.circuit)
    rows = next((r for hub, side, r in built.sides()
                 if (hub, side) == (plan["hub"], plan["side"])), None)
    if not rows:
        return None
    side = plan["side"]
    row = {pad: y for y, _x, pad, _n in rows}
    if any(it["pad"] not in row for it in plan["items"]):
        return None
    there = {**plan, "tip_x": side * max(side * x for _y, x, _p, _n in rows), "items": [
        {**it, "y": row[it["pad"]],
         **({"link": {**it["link"], "y": row[it["pad"]]}} if it.get("link") else {})}
        for it in plan["items"]]}
    shifts = evictions(built, there, loose=frozenset(plan["hidden"]))
    if not shifts:
        return None
    seed = open_lanes.decode(trial.get("open_lanes"))
    for ref, (dx, dy) in shifts.items():
        px, py = seed.get(ref, (0.0, 0.0))
        seed[ref] = (round(px + dx, 2), round(py + dy, 2))
    return {**trial, "open_lanes": open_lanes.encode(seed)}


#: The refusal an axis part's own glyph draws (``open_lanes.step_refusal``).
_GLYPH_ON_PART = "puts a power glyph on a part"


def _repair(ctx, plan: dict, trial: dict, res, why: str, done: set) -> dict | None:
    """One more trial for a refused rich plan, or ``None`` (SR-3441). Each
    repair once a plan: the hidden decouplers swept out of it
    (:func:`_sweep`); then, for a glyph on a part, the plan's axis parts to a
    rail ended on a glyph the chain draws (``chains(plan, ended=True)``). The
    glyph the power pass hangs off the far pad of a part on the axis touches
    that part's own body by 0.03 mm (tps546c25 ``R8``). Not the first replay:
    with the runs ended tps546c23 gains a HARD in the selector's lens."""
    from . import pin_pose
    if not plan.get("rich") or not HIDE_DECOUPLERS:
        return None
    if "sweep" not in done:
        done.add("sweep")
        again = _sweep(ctx, plan, trial, res)
        if again is not None:
            return again
    if "end" not in done and why == _GLYPH_ON_PART:
        done.add("end")
        ended = chains(plan, ended=True)
        if ended != chains(plan):
            value = pin_pose.encode_chains({**pin_pose.decode_chains(trial.get("pin_pose")),
                                            **ended})
            return {**trial, "pin_pose": pin_pose.with_hidden(
                value, pin_pose.decode_hidden(trial.get("pin_pose")))}
    return None


def _past_drawn_strip(ctx, sheet: _Sheet, plan: dict, rows: list, taken: set,
                      combo: dict) -> dict:
    """#443 — ``plan`` made again against the strip its own trial draws, or
    ``plan`` itself.

    The plan reads the sheet before the comb, where the rows it leaves alone
    carry their names as that sheet drew them. Once the comb is drawn the power
    pass may hang a ground glyph of such a row on an L-shaped stub out past the
    first slots (tps546c23: 7.8 mm planned, 11.5 mm drawn), and the parts the
    plan stood there are then in the strip. So the trial is built once; when one
    of the plan's parts is drawn in the hub's strip there
    (``_Sheet.strip_hits``), each pin's name reach is read off it and off the
    sheet the plan read (``_Sheet.name_reach``; lt3045's U1.8 ground glyph
    reaches 8.92 mm on the latter), and the side is planned again with the
    larger as floors. A trial whose parts clear the strip keeps its plan (re-planned
    regardless, mcu_decoupling_congestion's clean comb went deeper and gained a
    SOFT). The new plan is taken only when it
    places every part the first one placed; it is the one that is judged, and
    the one the combo records, so a rebuild draws it."""
    from . import open_lanes
    res = open_lanes.shipped(ctx.spec, _trial_combo(sheet, combo, plan))
    if res is None:
        return plan
    trial = _Sheet(res, ctx.circuit)
    if not trial.strip_hits(plan["hub"], plan_refs(plan)):
        return plan                     # its parts already clear the drawn strip
    drawn, seen = trial.name_reach(), sheet.name_reach()
    sheet.floors = {k: max(drawn.get(k, 0.0), seen.get(k, 0.0)) for k in {*drawn, *seen}}
    try:
        again = plan_side(sheet, plan["hub"], plan["side"], rows, taken,
                          rich=plan.get("rich", False))
    finally:
        sheet.floors = None
    if again is None or len(again["items"]) < len(plan["items"]) or (
            chains(again), again.get("hidden")) == (chains(plan), plan.get("hidden")):
        return plan
    return again


def _offered(ctx, sheet: _Sheet, hub: str, side: int, rows: list, taken: set,
             combo: dict) -> list:
    """The plans a side is offered, in turn (:func:`_plans`), each preceded by
    its re-plan past the strip its own trial draws (#443,
    :func:`_past_drawn_strip`) when that differs. The plan as first made stays
    on offer behind it: a deeper re-plan the keep rule refuses must not cost the
    side its comb (i2c_bidir_ports kept no comb at all when it did)."""
    out: list = []
    for plan in _plans(sheet, hub, side, rows, taken):
        again = (_past_drawn_strip(ctx, sheet, plan, rows, taken, combo)
                 if STRIP_AWARE else plan)
        out += [again, plan] if again is not plan else [plan]
    return out


def search(ctx, combo: dict, base_area: float, stop=lambda: False) -> dict:
    """``combo`` with a comb for each hub side that carries a net still on
    labels and whose plan passes; ``combo`` itself when none is kept, the
    search is off, or the combo already carries poses. A side is planned
    whole or not at all (one part posed alone is SR-3382, and the judge's answer
    to it is on record); a plan refused only for a port name is tried once
    more with ``port_labels`` on, and a refused rich plan gets its repairs
    (:func:`_repair`)."""
    from . import open_lanes
    if not ENABLED or combo.get("pin_pose") is not None or stop():
        return combo
    cur_res = open_lanes.shipped(ctx.spec, combo)
    if cur_res is None:
        return combo
    cur_combo, taken, tried, spent = combo, set(), set(), 0
    while spent < MAX_TRIALS and not stop():
        sheet = _Sheet(cur_res, ctx.circuit)
        todo = [(hub, side, rows) for hub, side, rows in sheet.sides()
                if (hub, side) not in tried
                and any(net in sheet.on_labels for _y, _x, _p, net in rows)]
        kept = None
        for hub, side, rows in todo:
            if at_limit("side_comb", spent, MAX_TRIALS, "combs tried") or stop():
                break
            tried.add((hub, side))
            for plan in _offered(ctx, sheet, hub, side, rows, taken, cur_combo):
                trials, done = [_trial_combo(sheet, cur_combo, plan)], set()
                while trials and kept is None and spent < MAX_TRIALS and not stop():
                    trial = trials.pop()
                    spent += 1
                    res, why = _judge(ctx, plan, trial, (cur_combo, cur_res), base_area)
                    if why is None:
                        kept = (trial, res, plan)
                    elif why.startswith("drops a port name") and not trial.get("port_labels"):
                        trials.append({**trial, "port_labels": True})
                    elif (again := _repair(ctx, plan, trial, res, why, done)) is not None:
                        trials.append(again)
                if trials and kept is None:
                    at_limit("side_comb", spent, MAX_TRIALS, "combs tried")
                if kept is not None:
                    break
            if kept is not None:
                break
        if kept is None:
            return cur_combo
        cur_combo, cur_res = kept[0], kept[1]
        taken |= plan_refs(kept[2])
    return cur_combo

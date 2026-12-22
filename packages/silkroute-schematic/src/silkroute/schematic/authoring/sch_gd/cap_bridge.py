"""#78 — seat a capacitor that bridges two pins of one IC side on those pins.

A buck's bootstrap capacitor joins BOOT to SW, two pins a row or two apart on
the same side of the regulator. The placer leaves it one spring length from the
IC, often behind the pin; its wire goes round the IC, crosses something and
becomes two BOOT labels. ``side_comb`` (SR-3437) has no slot for such a part
when the side is dense, and one lane shift cannot turn it.

A datasheet draws it on the BOOT pin's own axis, with its far pad joined to the
SW run one row away. That is a ``series`` chain of ``pin_pose`` (the part on the
pin's axis, near pad toward the pin); the router draws the short jog to SW.
:func:`search` offers it for a net still on labels, after ``side_comb`` and
``pin_pose`` have kept nothing.

The seat is usually taken by what stands or draws its glyph in front of the next
pins (tps56a37: the ground glyph of ``R3``, MODE's resistor, lands on ``C5``). So
a seat that wires the net and is refused for something else is tried again
with ONE companion of another signal pin of that side seated on its own pin.

``bootstrap_cap`` (SR-404) draws a similar seat and stays forced-only: it matches
net names, moves the cap whether or not anything is wrong, and does not look at
the neighbours. The test here is the shape, so a charge pump's flying capacitor
qualifies too.

Kept under the rule a lane shift is kept under (``open_lanes.step_refusal``), with
two differences. A seated part keeps :data:`CLEAR_MM` from every other body: on
lt8640 the nearest seat put C4's plates 1 mm from C5's on the next row, which no
scored kind sees and the blind judge read as one part. And a net named only
because its wire was converted does not owe that name once it is a wire again
(``lever_wire_first.names_owed``, SR-3378).

Bounds: :data:`MAX_TRIALS` builds per search, two depths, side pins only, one
bridge per search.
"""
from __future__ import annotations

#: A/B switch. ``False``: the selector never searches (a recorded pose still applies).
ENABLED = True
#: Builds one search may spend on one sheet.
MAX_TRIALS = 8
#: How far out from the pin tip the near pad may stand (mm).
GAPS_MM = (5.08, 10.16)
#: What a seated part keeps clear of every other body (mm): one grid step.
CLEAR_MM = 1.27
#: Refusals that say the seat did not do its job: a neighbour's seat cannot help.
_NO_USE = ("no build", "no net comes off labels")
#: Set to a list to collect what the search tried. ``None`` collects nothing.
TRACE: list | None = None


def _side(res, hub: str, pad: str):
    """``-1`` / ``+1`` for a pin that leaves ``hub`` leftward / rightward, else ``None``."""
    from ..sch.geometry import pin_outward_unit
    try:
        ox, oy = pin_outward_unit(res.parts[hub], pad, res.catalog)
    except Exception:
        return None
    if abs(ox) < abs(oy):
        return None
    return 1 if ox > 0 else -1


def _members(circuit) -> dict:
    """``{ref: [(pad, net), ...]}``."""
    out: dict = {}
    for n in circuit.nets:
        for ref, pad in n.nodes:
            out.setdefault(ref, []).append((str(pad), n.name))
    return out


def bridges(res, circuit) -> list:
    """The bridging capacitors of ``res`` whose near net is still on labels:
    ``[{"ref", "net", "other", "hub", "pad", "side"}]``. The near net joins one
    hub pin to the capacitor and nothing else; the other net has a pin on the
    same side of that hub; neither is a rail; no motif or author owns the part."""
    from silkroute.core.authoring.sch.net_roles import is_ground_net, is_power_net

    from . import open_lanes, pin_pose
    _pins, _on, movable = open_lanes._census(res, circuit)
    members = _members(circuit)
    nodes = {n.name: [(r, str(p)) for r, p in n.nodes] for n in circuit.nets}
    on_labels = open_lanes._labels(res)
    out: list = []
    for net in open_lanes.converted_nets((None, res)):
        if net not in on_labels or len(nodes.get(net, ())) != 2:
            continue
        for (hub, pad), (ref, _p) in (nodes[net], nodes[net][::-1]):
            if (not ref.startswith("C") or len(members[ref]) != 2 or not movable(ref)
                    or len(members[hub]) < pin_pose.HUB_PINS or hub not in res.parts):
                continue
            other = next((n for _pd, n in members[ref] if n != net), None)
            if other is None or any(is_ground_net(n) or is_power_net(n) for n in (net, other)):
                continue
            side = _side(res, hub, pad)
            if side is not None and any(r == hub and _side(res, hub, p) == side
                                        for r, p in nodes[other]):
                out.append({"ref": ref, "net": net, "other": other,
                            "hub": hub, "pad": pad, "side": side})
    return out


def neighbours(res, circuit, bridge: dict) -> list:
    """``[(pad, ref)]``: the two-pin companions of the other signal pins of the
    bridge's side, nearest row first. A net with two pins on the hub, or one of
    the bridge's own nets, makes none."""
    from silkroute.core.authoring.sch.net_roles import is_ground_net, is_power_net

    from ..sch.geometry import pin_world_position
    from . import open_lanes
    _pins, _on, movable = open_lanes._census(res, circuit)
    members, hub = _members(circuit), bridge["hub"]

    def row(pad) -> float:
        return pin_world_position(res.parts[hub], pad, res.catalog)[1]

    out: list = []
    for n in circuit.nets:
        if (n.name in (bridge["net"], bridge["other"]) or is_ground_net(n.name)
                or is_power_net(n.name)):
            continue
        pads = [str(p) for r, p in n.nodes if r == hub]
        if len(pads) != 1 or _side(res, hub, pads[0]) != bridge["side"]:
            continue
        out += [(abs(row(pads[0]) - row(bridge["pad"])), pads[0], r) for r, _p in n.nodes
                if r != bridge["ref"] and len(members[r]) == 2 and movable(r)]
    return [(pad, ref) for _d, pad, ref in sorted(out)]


def _posed(combo: dict) -> set:
    from . import pin_pose
    return {ref for steps in pin_pose.decode_chains(combo["pin_pose"]).values()
            for _v, ref, _g in steps}


def _combo(combo: dict, chains: dict) -> dict:
    """``combo`` with ``chains`` recorded, less any lane shift of a part they pose."""
    from . import open_lanes, pin_pose
    posed = {ref for steps in chains.values() for _v, ref, _g in steps}
    seed = {r: v for r, v in open_lanes.decode(combo.get("open_lanes")).items() if r not in posed}
    return {**combo, "pin_pose": pin_pose.encode_chains(chains),
            "open_lanes": open_lanes.encode(seed)}


def crowded(res, refs) -> bool:
    """Does a part of ``refs`` stand within :data:`CLEAR_MM` of another body?"""
    from . import open_lanes
    boxes = {r: b for r, b in res.ref_bboxes.items() if b is not None}
    return any(open_lanes._overlaps(boxes[r], b, CLEAR_MM - 1e-6)
               for r in refs if r in boxes for o, b in boxes.items() if o != r)


def _judge(ctx, combo: dict, current, base_area: float):
    """Why ``combo`` is not kept, or ``None``."""
    from . import open_lanes
    res = open_lanes.shipped(ctx.spec, combo)
    if res is None:
        why = "no build"
    elif not open_lanes._labels(res) < open_lanes._labels(current[1]):
        why = ("no net comes off labels"
               if open_lanes._labels(res) >= open_lanes._labels(current[1])
               else "puts another net on labels")
    elif crowded(res, _posed(combo)):
        why = "crowds another part"
    else:
        why = open_lanes.step_refusal(ctx, (combo, res), current, base_area, rewired_owe=False)
    if TRACE is not None:
        TRACE.append({"pin_pose": combo["pin_pose"], "outcome": why or "kept"})
    return why


def search(ctx, combo: dict, base_area: float, stop=lambda: False) -> dict:
    """``combo`` with a bridging capacitor seated on its pin (and at most one
    neighbour on its own), or ``combo`` itself when none is kept, the search is
    off, or the combo already carries poses."""
    from . import open_lanes
    if not ENABLED or combo.get("pin_pose") is not None or stop():
        return combo
    res = open_lanes.shipped(ctx.spec, combo)
    if res is None:
        return combo
    current, spent = (combo, res), 0
    for bridge in bridges(res, ctx.circuit):
        for gap in GAPS_MM:
            seat = {f"{bridge['hub']}.{bridge['pad']}": [("series", bridge["ref"], gap)]}
            # Each neighbour's seat is as near its own pin as the grammar allows:
            # a ground glyph past it is then clear of the bridge's column.
            tries = [seat, *({**seat, f"{bridge['hub']}.{pad}": [("series", ref, GAPS_MM[0])]}
                             for pad, ref in neighbours(res, ctx.circuit, bridge))]
            for chains in tries:
                if spent >= MAX_TRIALS or stop():
                    return combo
                spent += 1
                trial = _combo(combo, chains)
                why = _judge(ctx, trial, current, base_area)
                if why is None:
                    return trial
                if chains is seat and why in _NO_USE:
                    break
    return combo

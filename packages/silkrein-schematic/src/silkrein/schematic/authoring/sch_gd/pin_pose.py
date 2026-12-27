"""SR-3382 — hang a two-pin companion on the IC pin it serves, then draw the wire.

The placement springs join part centres, so a pull-up, a strap or a bootstrap
capacitor settles one spring length from its IC's centre on whichever side the
solve leaves it. Measured on the routine corpus (issue SR-3166): 21 of the 35
nets that ship as labels have their companion on the body side of the pin it
serves; the only wire goes round the IC, crosses something, and is converted.
The lane search of ``open_lanes`` translates a part; it cannot turn one, and it
will not stand one where another part is.

A **pose** here is one entry of the spec ``draw`` grammar (SR-693), written by
the pipeline instead of the author: ``{"anchor": "U1.6", "chain": [...]}``
with one of the six chains of :data:`POSES`. The companion gets its pad on the
pin's row, turned to face the pin, with the wire between them drawn by the
pose; the rest of the sheet is placed round it and every gate a hand-written
entry meets (foreign pins, bodies, a fired recognizer) still applies. A pose
that cannot be drawn declines and the build is the one without it.

* The poses a build carries are the ``pin_pose`` option,
  ``"C5@U1.7=series;R2@U1.6=down5"``, recorded in the lever combo so the sheet
  a user receives is one build. :func:`inject` appends the entries to the
  build's own copy of the spec; the author's entries keep their indices, and
  the ``draw`` report, which reads the author's spec, lists none of these.
* :func:`search` (behind :data:`ENABLED`, which is OFF) finds them, after the
  lane search of ``open_lanes`` has had its turn and for the nets still on
  labels: one pose per build, each net's
  likeliest first (:func:`pose_order`). A pose is kept under the rule a lane
  shift is kept under: the shipped sheet connects strictly fewer nets by name,
  none it wired before, and ``open_lanes.step_refusal`` finds nothing against
  it. A pose refused only for a port name is tried once more with
  ``port_labels`` on, which is the lever that draws the name.

Bounds: :data:`MAX_TRIALS` builds per search, :data:`MAX_TRIALS_PER_NET` per
net; hubs of :data:`HUB_PINS` pins or more; side pins only (the grammar
declines a pin that leaves its part upward or downward).
"""
from __future__ import annotations

from .search_stops import at_limit

#: A/B switch. ``False``: the selector never searches (a recorded pose still applies).
#: OFF. Switched on at 593479a10 the search wired four nets on the routine
#: corpus (i2c_pullup_pair SCL, mcu_decoupling_congestion IO0, tps61088 FSW,
#: tps546c25 MSEL1), put none on labels, gained no LETHAL or HARD in any lens,
#: and the full gate train was green. The blind judge preferred the base sheet
#: on all four (0-4, both orders, four identical controls clean): the posed
#: part is wedged among its IC's pins and its captions land on its neighbours.
#: A pose needs room made for it first; see the issue for the measurements.
ENABLED = False
#: Builds the search may spend on one sheet / on one converted net.
MAX_TRIALS = 16
MAX_TRIALS_PER_NET = 10
#: A part with at least this many pins is a hub: its pins are what companions serve.
HUB_PINS = 4
#: The spec key that says which poses a spec copy already carries.
_MARK = "_pin_pose"
#: Set to a list to collect what the search tried (``net``, ``pin_pose``,
#: ``port_labels``, ``outcome``). ``None`` collects nothing.
TRACE: list | None = None

#: name -> the chain that hangs ``ref`` on the anchor pin. ``series``: on the
#: pin's axis, near pad toward the pin. ``up`` / ``down``: a bare run of 5.08
#: or 10.16 mm, then the part standing above / below the node it ends on.
POSES = {
    "series": lambda ref: [{"series": ref}],
    "series10": lambda ref: [{"series": ref, "gap_mm": 10.16}],
    "up5": lambda ref: [{"gap_mm": 5.08}, {"shunt_up": ref}],
    "down5": lambda ref: [{"gap_mm": 5.08}, {"shunt_down": ref}],
    "up10": lambda ref: [{"gap_mm": 10.16}, {"shunt_up": ref}],
    "down10": lambda ref: [{"gap_mm": 10.16}, {"shunt_down": ref}],
}
#: Reference prefixes of connectors.
_CONNECTOR = ("J", "P")
# A part to ground never stands above its pin's row and a part to a rail never
# hangs below it: the glyph on its far pad would be drawn upside down.
_TO_GROUND = ("down5", "down10", "series", "series10")
_TO_RAIL = ("up5", "up10", "series", "series10")
_TO_SIGNAL = ("series", "series10", "down5", "up5", "down10", "up10")


# --- the option value --------------------------------------------------------

def encode(poses: dict) -> str | None:
    """``{ref: (hub, pad, pose)}`` as the combo value, refs sorted; ``None`` for none."""
    return ";".join(f"{ref}@{hub}.{pad}={pose}"
                    for ref, (hub, pad, pose) in sorted(poses.items())) or None


def decode(value) -> dict:
    """``{ref: (hub, pad, pose)}`` a combo value stands for; junk items are dropped."""
    out: dict = {}
    if not value or not isinstance(value, str):
        return out
    for item in value.split(";"):
        ref, _, rest = item.partition("@")
        pin, _, pose = rest.rpartition("=")
        hub, _, pad = pin.rpartition(".")
        if ref and hub and pad and pose in POSES:
            out[ref] = (hub, pad, pose)
    return out


#: SR-3437: the verbs of a chain item and the ``draw`` step each one writes.
_CHAIN_VERBS = {"up": "shunt_up", "down": "shunt_down", "series": "series", "end": "label"}


def _pin_key(pin: str) -> tuple:
    """Pins in the order a reader counts them: ``U1.3`` before ``U1.19``."""
    hub, _, pad = pin.rpartition(".")
    return (hub, not pad.isdigit(), int(pad) if pad.isdigit() else 0, pad)


def encode_chains(chains: dict) -> str | None:
    """``{"HUB.PAD": [(verb, ref, gap_mm), ...]}`` as the combo value, pins in
    pin order: ``"U1.6=up.R3:20.32,down.R4:7.62;U1.7=series.R2:10.16"``. Each
    step is one part and the wire run before it (``0``: it hangs off the node
    of the part before it); ``None`` for none."""
    return ";".join(
        f"{pin}=" + ",".join(f"{verb}.{ref}:{float(gap):g}" for verb, ref, gap in steps)
        for pin, steps in sorted(chains.items(), key=lambda kv: _pin_key(kv[0])) if steps) or None


def _decode_step(step: str) -> tuple | None:
    head, _, gap = step.rpartition(":")
    verb, _, ref = head.partition(".")
    try:
        gap = float(gap)
    except ValueError:
        return None
    return (verb, ref, gap) if verb in _CHAIN_VERBS and ref and gap >= 0 else None


def decode_chains(value) -> dict:
    """The chain items of a combo value (:func:`encode_chains`); single poses
    (``REF@HUB.PAD=pose``) and junk are not chain items."""
    out: dict = {}
    if not value or not isinstance(value, str):
        return out
    for item in value.split(";"):
        pin, eq, rest = item.partition("=")
        if not eq or "@" in pin or "." not in pin:
            continue
        steps = [_decode_step(s) for s in rest.split(",")]
        if steps and all(s is not None for s in steps):
            out[pin] = steps
    return out


#: SR-3441: the item of a value that names the decouplers hidden while its chains
#: are drawn, ``"hide=C2|C4"``.
_HIDE = "hide="


def decode_hidden(value) -> list:
    """The decouplers a combo value hides while its chains are drawn (SR-3441):
    parts the decoupler motif stood where a chain's part or wire goes. They are
    not posed; the motif's placement of them is withdrawn and the placer puts
    them round the comb."""
    if not value or not isinstance(value, str):
        return []
    return sorted({ref for item in value.split(";") if item.startswith(_HIDE)
                   for ref in item[len(_HIDE):].split("|") if ref})


def with_hidden(value, refs) -> str | None:
    """``value`` with its ``hide=`` item replaced by one for ``refs`` (none: dropped)."""
    items = [i for i in (value or "").split(";") if i and not i.startswith(_HIDE)]
    refs = sorted(set(refs))
    return ";".join([*items, *([_HIDE + "|".join(refs)] if refs else ())]) or None


def _chain_entries(value) -> list:
    """The ``draw`` entries of the chain items, in pin order. Each carries
    ``_clear``, every part the value's chains pose: a decoupler standing where
    another chain's wire will run is about to be moved by its own chain, and
    must not decline this one. The value's ``hide=`` decouplers are in it too
    (SR-3441, :func:`decode_hidden`). No ``captions``: the plan reserves a caption
    slot per part and the serializer's occupancy search fills it; the frame's
    own anchors (SR-1211) put the Value on the net name the row carries
    (mcu_decoupling_congestion: ``label_over_annotation`` 0 -> 4)."""
    chains = decode_chains(value)
    posed = sorted({ref for steps in chains.values() for v, ref, _g in steps if v != "end"}
                   | set(decode_hidden(value)))
    out = []
    for pin, steps in sorted(chains.items(), key=lambda kv: _pin_key(kv[0])):
        chain: list = []
        for verb, ref, gap in steps:
            if verb == "series":
                chain.append({"series": ref, "gap_mm": gap})
            elif verb == "end":
                # SR-3441, ``end.rail:2.54``: a run past the last part, ended on its
                # net's glyph (the ``label`` step on a rail, SR-1967). Left to the
                # power pass the glyph hangs off the pad of a part on the axis and
                # its box touches that part's own body (tps546c25 ``R8``).
                chain += [{"gap_mm": gap}, {"label": True}]
            else:       # no run: it shares the node of the part before it (a divider's tap)
                chain += [*([{"gap_mm": gap}] if gap else ()), {_CHAIN_VERBS[verb]: ref}]
        out.append({"anchor": pin, "chain": chain, "_clear": posed})
    return out


def entries(value) -> list:
    """The ``draw`` entries ``value`` stands for: the chain items in pin order
    (SR-3437), then the single poses in ref order."""
    return [*_chain_entries(value),
            *({"anchor": f"{hub}.{pad}", "chain": POSES[pose](ref)}
              for ref, (hub, pad, pose) in sorted(decode(value).items()))]


def inject(spec, value):
    """``spec`` with the poses of ``value`` appended to its ``draw`` list — a
    copy; ``spec`` itself when there is none, or when this copy already carries
    them (a stage that re-enters the build passes its spec back in). An entry that
    would pose a part the author pinned is left out."""
    from .pinned_sheet import without_held
    new = without_held(entries(value), spec)            # #965
    if not new or not isinstance(spec, dict) or spec.get(_MARK) == value:
        return spec
    old = spec.get("draw")
    return {**spec, "draw": [*(old if isinstance(old, list) else ()), *new], _MARK: value}


# --- candidates --------------------------------------------------------------

def pose_order(circuit, ref: str, net: str) -> tuple:
    """The poses for ``ref`` on ``net``, likeliest first, by where its other
    pad goes: to ground it hangs below the pin's row or lies on the pin's axis,
    to a rail it stands above the row or lies on the axis, to another signal
    any of the six, on the axis first."""
    from silkrein.core.authoring.sch.net_roles import is_ground_net, is_power_net
    other = next((n.name for n in circuit.nets
                  if n.name != net and any(r == ref for r, _p in n.nodes)), "")
    if is_ground_net(other):
        return _TO_GROUND
    return _TO_RAIL if is_power_net(other) else _TO_SIGNAL


def candidates(res, circuit, net: str, poses: dict) -> list:
    """Poses worth a build for ``net``, as whole pose dicts (``poses`` plus one
    more): each (hub pin, companion) of the net in turn, likeliest pose first.
    An IC's pin comes before a connector's (the connector is the sheet's edge;
    the companion belongs with the IC). A hub pin that leaves its part upward
    or downward, a companion a motif owns or one already posed makes none."""
    from ..sch.geometry import pin_outward_unit
    from . import open_lanes
    pins, _on, movable = open_lanes._census(res, circuit)
    nodes = next((list(n.nodes) for n in circuit.nets if n.name == net), [])
    out: list = []
    for hub, hub_pad in sorted(nodes, key=lambda n: (n[0][:1] in _CONNECTOR, n[0], str(n[1]))):
        if pins.get(hub, 0) < HUB_PINS or hub not in res.parts:
            continue
        try:
            ox, oy = pin_outward_unit(res.parts[hub], hub_pad, res.catalog)
        except Exception:
            continue
        if abs(ox) < abs(oy):
            continue
        for ref, _pad in nodes:
            if pins.get(ref, 0) != 2 or ref in poses or not movable(ref):
                continue
            out += [{**poses, ref: (hub, str(hub_pad), pose)}
                    for pose in pose_order(circuit, ref, net)]
    return out


# --- the search --------------------------------------------------------------

def _note(net: str, combo: dict, outcome: str) -> None:
    if TRACE is not None:
        TRACE.append({"net": net, "pin_pose": combo.get("pin_pose"),
                      "port_labels": bool(combo.get("port_labels")), "outcome": outcome})


def _judge(ctx, net, combo, current, base_area):
    """``(shipped build, refusal)`` of one trial combo; a ``None`` refusal keeps it."""
    from . import open_lanes
    res = open_lanes.shipped(ctx.spec, combo)
    if res is None:
        why = "no build"
    elif not open_lanes._labels(res) < open_lanes._labels(current[1]):
        why = ("no net comes off labels"
               if open_lanes._labels(res) >= open_lanes._labels(current[1])
               else "puts another net on labels")
    else:
        why = open_lanes.step_refusal(ctx, (combo, res), current, base_area)
    _note(net, combo, why or "kept")
    return res, why


def _next_pose(ctx, cur_combo, cur_res, poses, base_area, seen, stop, spent):
    """The first pose that passes, as ``(combo, shipped res, poses)``, or ``None``.
    Round ``k`` offers every converted net its ``k``-th candidate, so no
    net's candidates starve another's."""
    from . import open_lanes
    targets = [n for n in open_lanes.converted_nets((None, cur_res))
               if n in open_lanes._labels(cur_res)]
    offered = {n: candidates(cur_res, ctx.circuit, n, poses) for n in targets}
    per_net: dict = {}
    for k in range(max((len(v) for v in offered.values()), default=0)):
        for net in targets:
            for cand in offered[net][k:k + 1]:
                key = encode(cand)
                if key in seen:
                    continue
                if at_limit("pin_pose", spent[0], MAX_TRIALS, "poses tried") or stop():
                    return None
                if per_net.get(net, 0) >= MAX_TRIALS_PER_NET:
                    continue
                seen.add(key)
                trials = [{**cur_combo, "pin_pose": key}]
                while trials:
                    combo = trials.pop()
                    spent[0] += 1
                    per_net[net] = per_net.get(net, 0) + 1
                    res, why = _judge(ctx, net, combo, (cur_combo, cur_res), base_area)
                    if why is None:
                        return combo, res, cand
                    # A wire is not bought with a name: the lever that draws
                    # the name is offered with the pose, once.
                    if why.startswith("drops a port name") and not combo.get("port_labels"):
                        trials.append({**combo, "port_labels": True})
    return None


def search(ctx, combo: dict, base_area: float, stop=lambda: False) -> dict:
    """``combo`` with a pose for each net the sheet it ships still draws as
    labels and a pose wires cleanly; ``combo`` itself when none is kept, the
    search is off, or the combo already carries poses."""
    from . import open_lanes
    if not ENABLED or combo.get("pin_pose") is not None or stop():
        return combo
    cur_res = open_lanes.shipped(ctx.spec, combo)
    if cur_res is None:
        return combo
    cur_combo, poses, seen, spent = combo, {}, set(), [0]
    while True:
        got = _next_pose(ctx, cur_combo, cur_res, poses, base_area, seen, stop, spent)
        if got is None:
            return cur_combo
        cur_combo, cur_res, poses = got

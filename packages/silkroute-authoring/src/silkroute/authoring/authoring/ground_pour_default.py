"""The default ground pour of a 2-layer board (issue #163).

A 2-layer ``build_project`` used to emit no zone unless ``generate_pours=True``
was passed. The router then drew the ground net as tracks and necked them to
the board minimum, while ``recommend_stackup`` described the same board as
"GND is a pour on B.Cu". Since #163 a 2-layer board gets that pour by default.

The pour is settled HERE, before the recipes are compiled and before the board
is written, so that every later stage sees one answer: the recipe stage's
"is a GND plane poured?" gate, the outline pre-check, the board tail, and the
router, which is handed a board that already carries the zone.

Who decides, in order:

1. ``generate_pours=True`` / ``False`` — the caller's keyword. Unchanged
   behaviour on every layer count.
2. ``board.ground_pour`` in the spec — ``true`` is ``generate_pours=True``,
   ``false`` is the opt-out.
3. Neither given: a 2-layer board is poured, a board with more layers is not
   (it is unchanged by #163).

Which net. The spec has no ground-role field, so the candidates are the nets
the topology classifier calls ``ground`` — the same reading the ``Ground`` net
class, the PWR_FLAG emitter and ``generate_pours`` use. What the spec DOES say
narrows it:

* a spec with isolation domains is left alone: one board-wide pour would bridge
  the barrier the domains declare;
* with several ground nets only the one with the most pads is poured (two
  whole-board zones on one layer do not both fill), and the rest are named in
  a warning.

A board with no ground net is left alone and says so. Nothing here raises.

How pads join it. ``pour_thermal`` unset, a ground pour on a 2-layer board
connects pads with solid copper, whether it is the default pour or one that
was asked for (#324; #163 had made only the default pour solid). B.Cu of a
2-layer board is also a routing layer, so the router's tracks cut the fill and
fence pads in. KiCad's ``starved_thermal`` check counts only the spokes that
land on fill connected to something else, and it never looks at tracks: a
through-hole ground pad left with one usable spoke is an error even when a
track also reaches it (afe4ch routed: 0 unconnected / 1 error on spokes — J2
pad 2, "min spoke count 2; actual 1", with a 0.4 mm ground track on the pad —
and 0 / 0 on the same copper refilled solid). A solid connection has no spoke
to starve. ``pour_thermal=True`` keeps the spokes on either pour. A board with
more than two layers keeps spokes: its ground pour is an inner plane the
router does not route across.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path

#: How a default pour is turned off; carried on every default result.
OPT_OUT_HINT = 'board.ground_pour: false in the spec, or generate_pours=False'


@dataclass(frozen=True)
class GroundPourDecision:
    """What was decided before the board was written.

    ``source`` — ``"generate_pours"`` | ``"board.ground_pour"`` | ``"default"``.
    ``pour`` — whether this build asks for a ground pour.
    ``net`` — the one net a multi-ground default pours (else ``None``: the
    generic pour, which takes every ground net, or no pour).
    ``reason`` — one sentence, always set.
    ``not_poured`` — ground nets a default pour left to the router.
    """
    source: str
    pour: bool
    reason: str
    net: str | None = None
    not_poured: tuple[str, ...] = ()


def _board_layers(circuit) -> int:
    board = getattr(circuit, "board", None)
    return int(board.layers) if board is not None else 2


def ground_nets_by_pads(circuit) -> list[str]:
    """The spec's ground nets, the one with the most pads first (ties by name)."""
    from silkroute.layout.authoring.pcb.zones import _pour_nets
    ground, _power = _pour_nets(circuit)
    pads = {n.name: len(n.nodes) for n in circuit.nets}
    return sorted(ground, key=lambda name: (-pads.get(name, 0), name))


def _stated(generate_pours: bool | None, circuit) -> GroundPourDecision | None:
    """The decision when somebody said: the keyword first, then the spec."""
    if generate_pours is not None:
        return GroundPourDecision(
            source="generate_pours", pour=bool(generate_pours),
            reason=f"generate_pours={bool(generate_pours)} was passed")
    wanted = getattr(getattr(circuit, "board", None), "ground_pour", None)
    if wanted is not None:
        return GroundPourDecision(
            source="board.ground_pour", pour=bool(wanted),
            reason=f"the spec sets board.ground_pour: {str(bool(wanted)).lower()}")
    return None


def _default(circuit, iso_topology) -> GroundPourDecision:
    """The decision when nobody said: pour a 2-layer board's ground net."""
    layers = _board_layers(circuit)
    ground = ground_nets_by_pads(circuit) if layers == 2 else []
    if layers != 2:
        why = (f"the default ground pour is for 2-layer boards; this one has "
               f"{layers} copper layers (generate_pours=True pours its planes)")
    elif (iso_topology or {}).get("checked"):
        why = ("the spec declares isolation domains: a board-wide ground pour "
               "would cross the barrier, so none is added by default")
    elif not ground:
        why = "the spec has no ground net, so there is nothing to pour"
    elif len(ground) == 1:
        return GroundPourDecision(
            source="default", pour=True,
            reason="a 2-layer board gets its ground net poured on the bottom layer")
    else:
        return GroundPourDecision(
            source="default", pour=True, net=ground[0], not_poured=tuple(ground[1:]),
            reason=(f"a 2-layer board gets a ground pour on the bottom layer; of "
                    f"{len(ground)} ground nets the one with the most pads is poured"))
    return GroundPourDecision(source="default", pour=False, reason=why)


def decide(generate_pours: bool | None, circuit, iso_topology=None) -> GroundPourDecision:
    """Settle the ground pour of one build (see the module docstring)."""
    return _stated(generate_pours, circuit) or _default(circuit, iso_topology)


def resolve(opts, circuit, iso_topology=None):
    """``(opts, decision)`` with ``opts.generate_pours`` a plain bool from here on.

    A multi-ground default keeps ``generate_pours`` False — the generic pour
    takes every ground net — and is realised by :func:`with_default_pour_spec`.
    ``opts.pour_thermal`` is a plain bool from here on too: unset, a ground
    pour on a 2-layer board is solid — default or asked for — and every other
    pour keeps its spokes (module docstring).
    """
    decision = decide(opts.generate_pours, circuit, iso_topology)
    generic = decision.pour and decision.net is None
    thermal = opts.pour_thermal
    if thermal is None:
        thermal = not (decision.pour and _board_layers(circuit) == 2)
    return replace(opts, generate_pours=generic, pour_thermal=bool(thermal)), decision


def with_default_pour_spec(opts, recipes, decision: GroundPourDecision):
    """The recipe plan, with the one-net pour of a multi-ground default added.

    A recipe's own pour list (the datasheet plane stack) is left as it is, and
    so is a build the recipes switched to the generic pour.
    """
    recipes = replace(recipes, ground_pour=decision)
    if decision.net is None or recipes.pour_specs or opts.generate_pours:
        return recipes
    spec = {"net": decision.net, "layers": ["B.Cu"], "shape": "plane",
            "style": "thermal" if opts.pour_thermal else "solid"}
    return replace(recipes, pour_specs=[spec])


_ZONE_RE = re.compile(r"\(zone\b")
_NET_NAME_RE = re.compile(r'\(net_name\s+"([^"]*)"\)')
_LAYERS_RE = re.compile(r'\(layers?\s+([^)]*)\)')


_CONNECT_RE = re.compile(r"\(connect_pads(?:\s+(yes|no|thru_hole_only))?\s")
_PAD_CONNECTION = {None: "thermal", "yes": "solid", "no": "none",
                   "thru_hole_only": "thermal_through_hole_only"}


def _zones(pcb_path) -> list[tuple[str, str, str]]:
    """``(net, layer, pad connection)`` of every netted copper zone in the
    written board, in file order."""
    try:
        text = Path(pcb_path).read_text()
    except OSError:
        return []
    found: list[tuple[str, str, str]] = []
    for m in _ZONE_RE.finditer(text):
        window = text[m.start():m.start() + 400]
        name = _NET_NAME_RE.search(window)
        layers = _LAYERS_RE.search(window)
        if not name or not name.group(1) or not layers:
            continue
        connect = _CONNECT_RE.search(window)
        how = _PAD_CONNECTION[connect.group(1)] if connect else "thermal"
        found.extend((name.group(1), layer, how)
                     for layer in re.findall(r'"([^"]+)"', layers.group(1)))
    return found


def zones_on_board(pcb_path) -> list[tuple[str, str]]:
    """``(net, layer)`` of every netted copper zone in the written board, in file
    order. A keep-out (no net name) is not a pour and is not listed. An
    unreadable board reads as no zones."""
    return [(net, layer) for net, layer, _how in _zones(pcb_path)]


def note_ground_pour(pcb_result: dict, pcb_path, circuit,
                     decision: GroundPourDecision | None) -> None:
    """Attach ``ground_pour`` to the board result, read back from the file that
    was written: ``added``, the ``net``, ``layer`` and ``pad_connection``
    (``"solid"`` / ``"thermal"``; and ``pours`` when there is more than one),
    who decided, why, and how to opt out. A default pour
    that left other ground nets to the router adds a warning naming them."""
    if decision is None:
        return
    ground = set(ground_nets_by_pads(circuit))
    pours = [{"net": net, "layer": layer, "pad_connection": how}
             for net, layer, how in _zones(pcb_path) if net in ground]
    block: dict = {"added": bool(pours), "source": decision.source,
                   "reason": decision.reason}
    if pours:
        block.update(pours[0])
        if len(pours) > 1:
            block["pours"] = pours
    elif decision.pour:
        block["reason"] = (f"{decision.reason}, but the board that was written "
                           f"carries no ground zone (no outline to pour in, or a "
                           f"recipe pour list without a ground net)")
    if decision.source == "default" and decision.pour:
        block["opt_out"] = OPT_OUT_HINT
    left = [n for n in decision.not_poured if n not in {p["net"] for p in pours}]
    if left and pours:
        block["not_poured"] = left
        verb = "is" if len(left) == 1 else "are"
        pcb_result["warnings"] = [*(pcb_result.get("warnings") or []), (
            f"ground_pour: {block['net']} is poured on {block['layer']}; "
            f"{', '.join(left)} {verb} also ground and {verb} left to the router "
            f"as tracks (board.ground_pour: false leaves every ground net to "
            f"the router)")]
    pcb_result["ground_pour"] = block

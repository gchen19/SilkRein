"""#466 — ``suggest_pin_swaps``: MCU pin swaps that untangle the placed board.

The one step where firmware, schematic and layout meet: the pin table says
which pins can carry a net's function (:mod:`silkroute.firmware.firmware.pin_swaps`),
the placed board says what each choice costs
(:mod:`silkroute.layout.authoring.pcb.net_swap_score`). Read-only by decision:
a swap is a spec edit, so the schematic, the board and the pin map follow
from the next build and cannot disagree.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from silkroute.firmware.firmware.pin_map import (
    PinMapError,
    _natural,
    build_pin_map,
    load_netlist,
    root_schematic,
)
from silkroute.firmware.firmware.pin_swaps import SwapRules
from silkroute.firmware.firmware.pinmux import _source_for
from silkroute.layout.authoring.pcb.net_swap_score import NetSwapScore
from silkroute.layout.authoring.pcb.placement_board import PlacedBoard, read_placed_board

__all__ = ["MIN_HPWL_GAIN_MM", "suggest_pin_swaps"]

#: With no crossing removed, a swap must shorten the ratsnest by this much.
MIN_HPWL_GAIN_MM = 1.0
#: Swaps whose conflicts are worked out, best gain first.
_MAX_CHECKED = 400

_HOW = ("Apply ONE suggestion: in the spec's nets, replace remove_node by add_node (and "
        "the same pin in that net's driver / consumers), rebuild, then run this again: each "
        "gain is measured alone, on the placement as it is now.")
_NOT_CHECKED = ("Not checked: clocks, AF numbers, drive strength, 5 V tolerance, and "
                "firmware already written for the old pin. Tracks are ignored: on a routed "
                "board a swap means re-routing the nets it moves.")


def _board_file(project_path: Path | str, sch: Path) -> Path:
    p = Path(project_path)
    if p.is_dir():
        p = next(iter(sorted(p.glob("*.kicad_pro"))), sch)
    pcb = p.with_suffix(".kicad_pcb")
    if not pcb.is_file():
        msg = (f"no board beside the project: {pcb.name} not found. Swaps are scored on "
               f"the placed board; build the project first")
        raise FileNotFoundError(msg)
    return pcb


def _refuse_stack(board: PlacedBoard) -> None:
    """Parts on one point have not been placed; their ratsnest says nothing."""
    at = defaultdict(list)
    for part in board.parts.values():
        at[(round(part.at[0], 3), round(part.at[1], 3), part.side)].append(part.ref)
    stacks = [sorted(refs, key=_natural) for refs in at.values() if len(refs) > 1]
    if stacks:
        msg = (f"{board.path.name} is not placed: {', '.join(max(stacks, key=len))} sit on "
               f"one point. Place the board first (build_project with place_board, or "
               f"place_board)")
        raise PinMapError(msg)


def _off_board(rules: SwapRules, score: NetSwapScore) -> dict[str, str]:
    """``{pin: reason}`` for each pin whose pad does not carry, on the board,
    the connection the schematic gives it."""
    ref, out = rules.mcu["ref"], {}
    for pin, row in rules.pins.items():
        node = (ref, pin)
        if node not in score.at:
            out[pin] = f"the board has no pad {ref}.{pin}"
            continue
        net = score.net_of.get(node)
        on_board = {n for n in score.nodes.get(net, ()) if n[0] != ref}
        in_sch = {tuple(p.rsplit(".", 1)) for p in row["peers"]}
        if on_board != in_sch or (row["peers"] and net is None):
            out[pin] = (f"the board and the schematic disagree on what {ref}.{pin} "
                        f"connects to; rebuild or update the board first")
        elif net in score.excluded:
            out[pin] = f"{net} is a poured net; it draws no ratsnest"
    return out


def _gains(rules: SwapRules, score: NetSwapScore, off: dict[str, str]) -> tuple[int, list]:
    """``(swaps compared, [(removed, saved, swap, after)])``, best first."""
    compared, out = 0, []
    for swap in rules.candidates():
        if any(p in off for m in swap.moves for p in (m.source, m.target)):
            continue
        compared += 1
        moves = [(score.net_of[(swap.ref, m.source)], (swap.ref, m.source),
                  (swap.ref, m.target)) for m in swap.moves
                 if (swap.ref, m.source) in score.net_of]
        crossings, hpwl = score.after(moves)
        removed, saved = score.crossings - crossings, score.hpwl_mm - hpwl
        if removed > 0 or (removed == 0 and saved >= MIN_HPWL_GAIN_MM):
            out.append((removed, saved, swap, (crossings, hpwl)))
    out.sort(key=lambda g: (-g[0], -g[1], [_natural(m.source) for m in g[2].moves],
                            [_natural(m.target) for m in g[2].moves]))
    return compared, out


def _entry(rules: SwapRules, score: NetSwapScore, gain: tuple) -> dict:
    """One row of the result: the spec edit, the gain and the conflicts."""
    removed, saved, swap, (crossings, hpwl) = gain
    conflicts, rows = rules.conflicts(swap)
    nets, edit = [], []
    for m in swap.moves:
        name = score.net_of.get((swap.ref, m.source), m.net)
        nets.append({"net": name, "from": f"{m.source} {rules.pins[m.source]['name']}",
                     "to": f"{m.target} {rules.pins[m.target]['name']}",
                     "function": rules.function(m, rows)})
        edit.append({"net": name, "remove_node": [swap.ref, m.source],
                     "add_node": [swap.ref, m.target]})
    notes = rules.notes(swap)
    return {"ref": swap.ref, "kind": swap.kind, "nets": nets, "spec_edit": edit,
            "gain": {"crossings_removed": removed, "hpwl_saved_mm": round(saved, 2),
                     "crossings": [score.crossings, crossings],
                     "hpwl_mm": [round(score.hpwl_mm, 2), round(hpwl, 2)]},
            "conflicts": conflicts, **({"notes": notes} if notes else {})}


def _rules_for(sch: Path, pin_map: dict, pin_data: dict) -> tuple[list[SwapRules], list[dict]]:
    """The rules of every MCU with a trusted function table; the rest, named."""
    known = {m["ref"] for m in pin_map["mcus"]}
    stray = sorted(set(pin_data) - known, key=_natural)
    if stray:
        msg = (f"pin_data names {', '.join(stray)}, not among the MCUs checked "
               f"({', '.join(sorted(known, key=_natural))})")
        raise PinMapError(msg)
    rules, unchecked = [], []
    for mcu in pin_map["mcus"]:
        table, why = _source_for(mcu, sch, pin_data, {}, None, None)
        if table is not None and not table.confirmed:
            table, why = None, ("its pin-function table is an unreviewed datasheet "
                                "extraction, whose 'can carry' is not trusted")
        if table is None:
            unchecked.append({"ref": mcu["ref"], "value": mcu["value"], "reason": why})
        else:
            rules.append(SwapRules(mcu, pin_map, table))
    return rules, unchecked


def _by_gain(row: dict) -> tuple:
    return -row["gain"]["crossings_removed"], -row["gain"]["hpwl_saved_mm"]


def suggest_pin_swaps(project_path: Path | str, ref: str | None = None,
                      pin_data: dict | None = None, max_suggestions: int = 10,
                      cli=None) -> dict:
    """See the ``suggest_pin_swaps`` MCP tool for the contract."""
    if max_suggestions < 1:
        msg = f"max_suggestions must be at least 1, got {max_suggestions}"
        raise PinMapError(msg)
    sch = root_schematic(project_path)
    pcb = _board_file(project_path, sch)
    board = read_placed_board(pcb)
    _refuse_stack(board)
    pin_map = build_pin_map(load_netlist(sch, cli=cli), ref=ref)
    score = NetSwapScore(board)
    all_rules, unchecked = _rules_for(sch, pin_map, dict(pin_data or {}))
    good, bad, not_considered, sources = [], [], [], {}
    counts = {"compared": 0, "with_gain": 0, "checked": 0}
    for rules in all_rules:
        sources[rules.mcu["ref"]] = rules.table.describe()
        off = _off_board(rules, score)
        not_considered += rules.not_considered
        not_considered += [{"ref": rules.mcu["ref"], "pin": p, "name": rules.pins[p]["name"],
                            "net": rules.pins[p]["net"], "reason": off[p]}
                           for p in rules.sources if p in off]
        compared, gains = _gains(rules, score, off)
        counts["compared"] += compared
        counts["with_gain"] += len(gains)
        for gain in gains[:_MAX_CHECKED]:
            row = _entry(rules, score, gain)
            counts["checked"] += 1
            (bad if row["conflicts"] else good).append(row)
    good.sort(key=_by_gain)
    bad.sort(key=_by_gain)
    return {
        "ok": True,
        "verdict": "suggestions" if good else "none" if all_rules else "unchecked",
        "source": str(sch), "board": str(pcb),
        "objective": {"order": ["crossings_removed", "hpwl_saved_mm"],
                      "min_hpwl_gain_mm": MIN_HPWL_GAIN_MM,
                      "crossings": score.crossings, "hpwl_mm": round(score.hpwl_mm, 2),
                      "excluded_nets": sorted(score.excluded)},
        "suggestions": good[:max_suggestions], "conflicted": bad[:max_suggestions],
        "counts": {**counts, "suggestions": len(good), "conflicted": len(bad)},
        "not_considered": not_considered, "unchecked": unchecked, "data_source": sources,
        "how_to_apply": _HOW, "limits": _NOT_CHECKED,
    }

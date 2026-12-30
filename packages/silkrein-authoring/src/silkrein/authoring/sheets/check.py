"""``check_sheets``: is the division of a spec into sheets and blocks one that can be drawn well?"""

from __future__ import annotations

import collections
from collections.abc import Mapping

from silkrein.schematic.authoring.block_sheets import MOST
from silkrein.schematic.authoring.block_sheets.circuit import UNNAMED

from .division import DivisionError, load, repaired_division

BIG, JOINED = 15, 30  # parts and joined pins from which blocks begin to read badly
_LISTED = 12  # entries of a list in the answer; the count is always whole
_WHY = {
    "array": "parts of one kind on the same signals stand in columns",
    "bank": "capacitors stand at the chip that their supply feeds",
    "buttons": "loose buttons stand together",
    "crystal": "a crystal and its parts stand at the chip they clock",
    "gate": "a gate resistor stands at its transistor",
    "guard": "a protection part stands at the plug it guards",
    "piece": "small parts stand at the chip they are wired to",
    "pull-up": "a pull-up of a bus stands at its largest chip",
    "stranded": "its signals go to parts of the other block only",
    "supply": "a capacitor stands at the part that makes its supply",
    "with its part": "it follows the parts it decouples",
}


def check_sheets(spec_path) -> dict:
    """``{"ok", "errors", "warnings", "sheets", "moves", "open_nets", ...}`` for the spec in the
    file; nothing is written."""
    try:
        spec, parsed, said = load(spec_path)
        division, circuit = repaired_division(spec, parsed)
    except DivisionError as e:
        return {
            "ok": False,
            "errors": e.errors,
            "next": "correct these in the spec, then check again",
        }
    notes = spec.get("annotations") or ()
    return {"ok": True, "errors": [], **report(division, circuit, said, notes)}


def report(division: Mapping, circuit, said=(), notes=()) -> dict:
    """The rows and warnings of a division that can be drawn; ``notes``: the spec's annotations."""
    rows, big = [], []
    for s in division["sheets"]:
        blocks = [_row(b, circuit) for b in s["blocks"]]
        rows.append({"name": s["name"], **({"title": s["title"]} if s.get("title") else {}),
                     "blocks": blocks})  # fmt: skip
        big += [f"{s['name']} / {b['title']}: {b['parts']} parts, {b['joined_pins']} joined pins"
                for b in blocks if b["parts"] > BIG or b["joined_pins"] > JOINED]  # fmt: skip
    warnings = [
        _warning("spec", "the parser of the spec says", said),
        _warning(
            "big_block",
            f"blocks over {BIG} parts or {JOINED} joined pins read badly; "
            "divide each by its functions",
            big,
        ),
        _warning(
            "no_title",
            "sheets without 'clusters' were divided by a rule, and their "
            "blocks are only called by a part; declare clusters with titles",
            division["by_rule"],
        ),
        _warning(
            "split_block",
            "only a bundle of named signals joined the chips and large connectors of a block, so "
            "each got a block of its own; give each of these parts a cluster with a title",
            [u["part"] for u in division["untitled"]],
        ),
        _warning(
            "unnamed_net",
            "nets without a name leave their block; name them in nets[].name",
            _unnamed(division, circuit),
        ),
        _warning(
            "no_room",
            f"these belong in another block that has {MOST} parts already",
            [f"{r} ({why})" for r, why in division["no_room"]],
        ),
        _warning(
            "open_net",
            "named signals that end at one pin, or a crystal without its "
            "chip: is a part or a pin missing in the spec?",
            division["open_nets"],
        ),
        _warning(
            "notes_not_drawn",
            "a sheet of blocks draws no 'annotations' of the spec",
            [str(a["text"]).split("\n")[0][:60] for a in notes],
        ),
    ]
    moves = [m for m in division["moves"] if "part" in m]
    return {
        "warnings": [w for w in warnings if w],
        "sheets": rows,
        "moves": [f"{m['part']}: {m['from']} -> {m['to']} ({_WHY.get(m['why'], m['why'])})"
                  for m in moves[:_LISTED]],
        "moves_count": len(moves),
        "named_nets": dict(list(division["net_names"].items())[:_LISTED]),
    }  # fmt: skip


def _row(block: Mapping, circuit) -> dict:
    mine = set(block["parts"])
    inside = collections.Counter(
        {n: sum(r in mine for r, _p in circuit.on[n]) for n in circuit.signal}
    )
    cut = [n for n, k in inside.items() if 0 < k < len(circuit.on[n])]
    joined = sum(k for k in inside.values() if k > 1)
    return {"title": block["name"], "parts": len(mine), "joined_pins": joined, "nets_out": len(cut)}


def _unnamed(division, circuit) -> list[str]:
    home = {r: i for i, b in enumerate(b for s in division["sheets"] for b in s["blocks"])
            for r in b["parts"]}  # fmt: skip
    return sorted(n for n in circuit.signal if UNNAMED.match(n) and n not in division["net_names"]
                  and len({home[r] for r, _p in circuit.on[n]}) > 1)  # fmt: skip


def _warning(code: str, message: str, about) -> dict | None:
    about = list(about)
    if not about:
        return None
    more = {"more": len(about) - _LISTED} if len(about) > _LISTED else {}
    return {"code": code, "message": message, "about": about[:_LISTED], **more}

"""The ``recipe_companions`` layer: the decouplers a datasheet recipe names (SR-3386).

Whether a deleted decoupler is a defect depends on the part. The LMR33630
datasheet says "a small case size, 220-nF ceramic capacitor must be used at
the input, as close as possible to the regulator" in addition to the bulk
input cap (SNVSAN3F §9.2.2); plenty of other bucks ask only for the bulk cap.
A part-independent rule ("a sub-1 uF cap on VIN") would fail correct boards,
so this layer asks only what the chosen part's own recipe asks.

For every IC on the board that a bundled production layout recipe matches
(``select_library_recipes``, the same selection ``build_project`` uses), and
for every net the recipe gives a ``decouple`` companion, the net must carry at
least as many capacitors to ground as the recipe lists ``decouple`` + ``bulk``
companions on it. The count is the whole check: values are not compared, so
two bulk caps on VIN pass where the datasheet wants a bulk and an HF cap.

An IC with no recipe is not judged (most parts have none), so the layer can
only fail a board whose part has a datasheet-backed companion list. The net is
read through the recipe's ``pin_map`` on the IC's own pads. A package whose
pads do not fit that pin map (a pin-map pad missing, a ground role off ground,
a decoupled role on ground) is reported under ``skipped`` and not judged: the
recipe was written for another package's pinout.

Opt-in per scenario: only a prompt that asks for the datasheet's companion
parts declares it (``buck_5v_2a``: "design around its datasheet: input and
output capacitors, ...").
"""
from __future__ import annotations

from pathlib import Path

#: The companion roles that are capacitors from the decoupled net to ground.
COUNTED_ROLES = ("decouple", "bulk")


def _values(pcb: Path) -> dict[str, str]:
    import decoupling
    return decoupling._values(Path(pcb).read_text(encoding="utf-8", errors="replace"))


def _pin_map_fits(recipe, pads: dict, is_ground) -> str | None:
    """Why the IC's pads do not fit ``recipe.pin_map``, or ``None``."""
    from silkroute.layout.authoring.recipes.schema import GROUND_ROLE_ALIASES

    decoupled = {c.net_role for c in recipe.companions if c.role == "decouple"}
    for role, pin in recipe.pin_map.items():
        if pin not in pads:
            return f"pin_map {role}={pin}: no such pad"
        net = pads[pin]
        if role.upper() in GROUND_ROLE_ALIASES and not is_ground(net):
            return f"pin_map {role}={pin} is on {net!r}, not ground"
        if role in decoupled and (not net or is_ground(net)):
            return f"pin_map {role}={pin} is on {net!r}"
    return None


def measure(pcb: Path) -> dict:
    """Per recipe-matched IC: each decoupled net, the capacitors to ground on
    it, and how many the recipe lists."""
    import kicad_mcp  # noqa: F401, I001 — first: puts packages/*/src on sys.path (SR-3087)
    from silkroute.layout.authoring.pcb.board_craft import _is_cap, _is_ground, _numbered
    from silkroute.layout.authoring.pcb.placement_board import read_placed_board
    from silkroute.layout.authoring.recipes.schema import select_library_recipes

    parts = read_placed_board(pcb).parts
    values = _values(pcb)
    spec = {"parts": [{"value": values.get(ref, ""), "footprint": part.footprint}
                      for ref, part in parts.items()]}
    caps: dict[str, list[str]] = {}
    for part in parts.values():
        if not _is_cap(part):
            continue
        (a, *_), (b, *_) = _numbered(part).values()
        for near, far in ((a, b), (b, a)):
            if near.net and not _is_ground(near.net) and _is_ground(far.net):
                caps.setdefault(near.net, []).append(part.ref)
    checked, skipped = [], []
    for recipe in select_library_recipes(spec):
        for ref, part in sorted(parts.items()):
            if not recipe.part_match.matches(values.get(ref, ""), part.footprint):
                continue
            pads = {num: pad[0].net for num, pad in _numbered(part).items()}
            why = _pin_map_fits(recipe, pads, _is_ground)
            if why:
                skipped.append({"ic": ref, "value": values.get(ref, ""),
                                "recipe": recipe.name, "reason": why})
                continue
            want: dict[str, dict] = {}
            for c in recipe.companions:
                if c.role not in COUNTED_ROLES or c.net_role not in recipe.pin_map:
                    continue
                net = pads[recipe.pin_map[c.net_role]]
                row = want.setdefault(net, {"roles": [], "decoupled": False})
                row["roles"].append(f"{c.net_role}:{c.role}")
                row["decoupled"] |= c.role == "decouple"
            checked.extend(
                {"ic": ref, "value": values.get(ref, ""), "recipe": recipe.name,
                 "net": net, "recipe_roles": row["roles"], "want": len(row["roles"]),
                 "caps": sorted(caps.get(net, [])), "got": len(caps.get(net, []))}
                for net, row in sorted(want.items()) if row["decoupled"])
    return {"checked": checked, "skipped": skipped}


def grade_companions(pcb: Path) -> dict:
    """The layer (rubric ``"recipe_companions": true``; it takes no settings).
    A board the reader cannot read FAILS with ``checked: False``. A board with
    no recipe-matched IC passes with ``nets_checked: 0``: the layer only judges
    what a recipe asks for."""
    try:
        got = measure(pcb)
    except Exception as e:  # noqa: BLE001 — any reader failure is a recorded FAIL
        return {"pass": False, "checked": False, "error": f"{type(e).__name__}: {e}"[:300]}
    short = [row for row in got["checked"] if row["got"] < row["want"]]
    return {"pass": not short, "checked": True, "nets_checked": len(got["checked"]),
            "short": short, "rows": got["checked"], "skipped": got["skipped"]}

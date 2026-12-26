"""The last thing a build does to its board: open the keep-out zones whose rule lets a net
in, so that KiCad's DRC passes that net's copper (:mod:`silkrein.core.keepout_zone_flags`).

Last, because every pass before it that lays copper reads the zone's own flags."""
from __future__ import annotations

from pathlib import Path

from silkrein.core.keepout_zone_flags import open_areas


def note_open_keepouts(pcb_path: Path | str, pcb_result: dict) -> None:
    """Open the areas of the saved board, and say so: ``zone_open_for`` on each one's entry
    in ``board_keepout_areas`` (the zone flags now open), and a warning."""
    opened, left = open_areas(pcb_path)
    flags = {o["name"]: o["flags"] for o in opened}
    warnings = []
    for area in pcb_result.get("board_keepout_areas") or ():
        if area["name"] in flags:
            area["zone_open_for"] = flags[area["name"]]
    if opened:
        warnings.append(
            f"keep-out {', '.join(sorted(flags))}: the zone itself now allows "
            f"{', '.join(sorted({f for o in opened for f in o['flags']}))}, because KiCad holds "
            f"its flags against the allowed nets too. The .kicad_dru rule bars every other net, "
            f"so keep that file beside the board. autoroute still keeps routers out; a router "
            f"started from KiCad reads only the zone and is not kept out")
    if left:
        warnings.append(
            f"keep-out {', '.join(left)}: KiCad may not apply a rule to an area or net of this "
            f"name (A, B, or one with a quote, a backslash, *, ? or $), so the zone stays shut "
            f"to every net and DRC will report the allowed nets' copper in it. Rename it")
    if warnings:
        pcb_result["warnings"] = [*(pcb_result.get("warnings") or []), *warnings]

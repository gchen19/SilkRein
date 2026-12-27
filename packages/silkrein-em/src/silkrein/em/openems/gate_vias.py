"""What an antenna verdict has to say of the board's vias (#945).

A via one mesh line wide is solved as a wire a quarter as thick as it is. The gate gives
most vias their width (:func:`~.mesh.widen_vias`); this names the ones it could not, and the
verdicts recorded before it did."""
from __future__ import annotations

import re
from pathlib import Path

_NAMED = 4
_VIA = re.compile(r"\(via\s")
_OLDER = ("recorded when the gate solved each via as a thin wire: a strip grounded through vias "
          "read up to 8 % low in frequency, a single-band inverted-F 0.13 %; re-run the gate if "
          "the result is close or the antenna has such a strip")


def thin_warning(at: list) -> str:
    """One line for the vias at ``at`` (``[x, y]`` in mm) that are one mesh line wide."""
    where = ", ".join(f"({x:g}, {y:g})" for x, y in at[:_NAMED])
    more = f" and {len(at) - _NAMED} more" if len(at) > _NAMED else ""
    return (f"{len(at)} of the board's vias are one mesh line wide in the solve and read as a "
            f"thin wire, at {where}{more}: copper grounded through them alone resonates low; "
            "a wider pad or a smaller cell resolves them")


def notes(verdict: dict, pcb_path: Path) -> list[str]:
    """The warnings a solved verdict carries about its vias, read from its record."""
    if not (mesh := verdict.get("mesh")):
        return []
    thin = (mesh.get("vias") or {}).get("one_line_wide")
    if thin is None:
        if not (pcb_path.exists() and _VIA.search(pcb_path.read_text(errors="replace"))):
            return []
        return [_OLDER]
    return [thin_warning(thin)] if thin else []

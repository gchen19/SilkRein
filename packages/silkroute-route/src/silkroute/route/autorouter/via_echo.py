"""Put back the size of a via the router echoed but did not place (SR-2320).

The DSN via guards (:func:`dsn.guard_dsn_via_hole_clearances`, SR-614, and
:func:`dsn.guard_dsn_hole_to_hole`, SR-1386) inflate a via padstack's copper
circle so that Freerouting's copper-only clearance rule implies a hole rule.
For a via the router *places*, that is the intent. But Freerouting also echoes
every unlocked via already on the board back into the ``.ses`` under the same
padstack, the SES ``library_out`` carries the inflated circle, and
``pcbnew.ImportSpecctraSES`` sizes the via from that circle. So a via that sat
legally at 0.6 mm next to its neighbours comes back at 0.645 mm, and the board
gains a ``clearance`` error that nobody routed. Measured on the rp2040
``tools_3`` rip-in board: a GPIO8 via 0.1687 mm from a +3V3 track came back
0.1462 mm from it, against a 0.15 mm rule.

:func:`restore_echoed_via_sizes` matches each routed via against the pre-route
board by position, drill and layer span. Where the routed copy is LARGER, it
writes back the pre-route size. A smaller copper disc never closes a gap, and
the hole and its centre are unchanged, so no hole rule moves. Vias that only
exist after the route keep whatever the import gave them.
"""
from __future__ import annotations

import re
from pathlib import Path

from .edge_nudge import _copper_blocks

_TOL_MM = 1e-3


def _num(block: str, head: str) -> float | None:
    m = re.search(r"\(" + head + r"\s+([-\d.]+)", block)
    return float(m.group(1)) if m else None


def _via_key(block: str) -> tuple | None:
    at = re.search(r"\(at\s+([-\d.]+)\s+([-\d.]+)", block)
    drill = _num(block, "drill")
    layers = re.search(r"\(layers\s+([^)]*)\)", block)
    if not (at and drill is not None and layers):
        return None
    return (round(float(at.group(1)) / _TOL_MM), round(float(at.group(2)) / _TOL_MM),
            round(drill / _TOL_MM), tuple(layers.group(1).replace('"', "").split()))


def _vias(text: str):
    for s, e in _copper_blocks(text):
        block = text[s:e]
        if block.lstrip().startswith("(via"):
            yield s, e, block


def restore_echoed_via_sizes(pcb_before: Path | str, pcb_routed: Path | str) -> dict:
    """Shrink every routed via that grew on SES import back to its pre-route size.

    Rewrites ``pcb_routed`` in place only when something changed. Returns
    ``{"restored": n, "vias": [{"at", "from", "to"}, ...]}``.
    """
    before = Path(pcb_before).read_text()
    sizes: dict[tuple, float] = {}
    for _s, _e, block in _vias(before):
        key, size = _via_key(block), _num(block, "size")
        if key is not None and size is not None:
            sizes[key] = size
    routed_path = Path(pcb_routed)
    text = routed_path.read_text()
    out, pos, restored = [], 0, []
    for s, e, block in _vias(text):
        key, size = _via_key(block), _num(block, "size")
        want = sizes.get(key) if key is not None else None
        if want is None or size is None or size <= want + _TOL_MM:
            continue
        new = re.sub(r"\(size\s+[-\d.]+", f"(size {want:g}", block, count=1)
        out.append(text[pos:s])
        out.append(new)
        pos = e
        at = re.search(r"\(at\s+([-\d.]+)\s+([-\d.]+)", block)
        restored.append({"at": [float(at.group(1)), float(at.group(2))],
                         "from": size, "to": want})
    if restored:
        out.append(text[pos:])
        routed_path.write_text("".join(out))
    return {"restored": len(restored), "vias": restored}

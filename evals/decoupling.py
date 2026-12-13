"""The ``decoupling`` layer: a high-frequency decoupler must sit near a supply pin (SR-3271).

``card["layout"]`` (SR-3257) records the SR-2546 craft ruler — per IC power pin, the
distance to the NEAREST capacitor on its net — and never gates: SR-2546 found no
layout ruler that tracks a blind judge. That ruler also cannot see the defect
the planted-defect set (SR-3258) plants: a 100 nF moved 25-28 mm off a rail that
has other capacitors near the pin leaves every pin's nearest capacitor where it
was.

This layer asks the question the other way round, per CAPACITOR: every
capacitor below ``hf_below_uf`` (a high-frequency decoupler, not a bulk cap)
that bridges an IC supply net to ground must have a supply pin of that net
within ``max_hf_distance_mm``. It is a bound, not a ruler, and it is opt-in
per scenario: only a prompt that asks for decoupling or a tight input loop
declares it.

Why a bound and not a score: a decoupler's job is a low-inductance loop. Board
copper costs on the order of 1 nH per mm, so a 100 nF 15 mm from its pin has a
loop of tens of nH and self-resonates in the low MHz — it decouples nothing a
datasheet's "as close as possible to the pin" is about. The real Opus panel
runs for the gated scenarios place every sub-µF decoupler within 4.3 mm
(``evals/README.md``, SR-3271); the planted defect lands 24.7 and 27.6 mm away.

Bulk capacitors (``>= hf_below_uf``) are not judged: a bulk cap at the supply
connector is ordinary practice. A capacitor whose value cannot be read is
listed under ``unread_values`` and not judged.

What counts as a supply pin and as a capacitor is ``report_board_craft``'s
``decoupling`` section (SR-2545): a pad typed power_in / power_out, or on a
poured, power-class or rail-named net, of a part with >= 5 pads that is not a
connector or passive; a capacitor is a two-pad C<n> / C_ footprint.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

_FOOTPRINT = re.compile(r"^\t\(footprint\s", re.MULTILINE)
_REFERENCE = re.compile(r'\(property\s+"Reference"\s+"((?:[^"\\]|\\.)*)"')
_VALUE = re.compile(r'\(property\s+"Value"\s+"((?:[^"\\]|\\.)*)"')
#: Rows of each list the layer reports.
_SAMPLE = 12


def farads(text: str) -> float | None:
    """A capacitor's value in farads, from the first token of its Value field
    (``"10uF 50V"`` -> 1e-05, ``"4u7"`` -> 4.7e-06); ``None`` when unreadable."""
    import kicad_mcp  # noqa: F401 — puts packages/*/src on sys.path (SR-3087)
    from silkroute.core.component_values import parse_value

    first = re.split(r"[\s/,_]+", (text or "").strip(), maxsplit=1)[0]
    return parse_value(first)


def _values(pcb_text: str) -> dict[str, str]:
    """``{reference: Value}`` for every footprint on the board."""
    out = {}
    starts = [m.start() for m in _FOOTPRINT.finditer(pcb_text)] + [len(pcb_text)]
    for a, b in zip(starts, starts[1:], strict=False):
        block = pcb_text[a:b]
        ref, val = _REFERENCE.search(block), _VALUE.search(block)
        if ref and val:
            out[ref.group(1)] = val.group(1)
    return out


def measure(pcb: Path) -> dict:
    """Every capacitor from an IC supply net to ground, with its value and the
    distance from its pad on that net to the nearest supply pin of the net."""
    import kicad_mcp  # noqa: F401
    from silkroute.layout.authoring.pcb.board_craft import (
        _is_cap,
        _is_ground,
        _numbered,
        report_board_craft,
    )
    from silkroute.layout.authoring.pcb.placement_board import read_placed_board

    craft = report_board_craft(str(pcb), sections=["decoupling"])
    if not craft.get("ok"):
        raise RuntimeError(craft.get("reason") or "report_board_craft failed")
    pins: dict[str, list] = {}
    for row in craft["decoupling"]["rows"]:
        pins.setdefault(row["net"], []).append((f"{row['ref']}.{row['pad']}", row["at"]))
    values = _values(Path(pcb).read_text(encoding="utf-8", errors="replace"))
    caps = []
    for part in read_placed_board(pcb).parts.values():
        if not _is_cap(part):
            continue
        (a, *_), (b, *_) = _numbered(part).values()
        for near, far in ((a, b), (b, a)):
            if near.net not in pins or not _is_ground(far.net):
                continue
            dist, pin = min((math.dist(near.at, xy), p) for p, xy in pins[near.net])
            caps.append({"cap": part.ref, "value": values.get(part.ref, ""),
                         "farads": farads(values.get(part.ref, "")), "net": near.net,
                         "nearest_pin": pin, "dist_mm": round(dist, 2)})
    caps.sort(key=lambda c: (-c["dist_mm"], c["cap"]))
    return {"supply_pins": sum(len(v) for v in pins.values()), "capacitors": caps}


def grade_decoupling(pcb: Path, rubric: dict) -> dict:
    """The layer. ``rubric``: ``max_hf_distance_mm`` (required) and
    ``hf_below_uf`` (default 1.0). A board the rulers cannot read FAILS with
    ``checked: False``; so does a board with no supply pin to measure from,
    because the layer was asked for and would otherwise pass vacuously."""
    bound = float(rubric["max_hf_distance_mm"])
    below = float(rubric.get("hf_below_uf", 1.0)) * 1e-6
    try:
        got = measure(pcb)
    except Exception as e:  # noqa: BLE001 — any ruler failure is a recorded FAIL
        return {"pass": False, "checked": False, "error": f"{type(e).__name__}: {e}"[:300]}
    caps = got["capacitors"]
    hf = [c for c in caps if c["farads"] is not None and c["farads"] < below]
    far = [c for c in hf if c["dist_mm"] > bound]
    out = {"checked": True, "max_hf_distance_mm": bound, "hf_below_uf": below * 1e6,
           "supply_pins": got["supply_pins"], "hf_decouplers": len(hf),
           "far": far[:_SAMPLE],
           "worst_hf_mm": max((c["dist_mm"] for c in hf), default=None),
           "unread_values": [c["cap"] for c in caps if c["farads"] is None][:_SAMPLE],
           "capacitors": caps[:_SAMPLE]}
    if not got["supply_pins"]:
        out.update(checked=False, error="no IC supply pin found on the board")
    out["pass"] = out["checked"] and not far
    return out

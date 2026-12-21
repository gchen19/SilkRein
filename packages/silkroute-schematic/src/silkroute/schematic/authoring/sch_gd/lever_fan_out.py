"""#443 — the decoupler fan-out (#427) as an ordinary lever.

The pin-aware decoupler snap seats each cap 6 mm off its own supply pin; with supply pins
2.54 mm apart the caps stand in one column, in the strip where the IC writes its pin names
(``pin_label_strip_intrusion``). #427 added the fan-out (``_RunOptions._decap_fan_out``,
``decoupler_snap._fan_out_edges``: one row per supply net, running straight out past the
name column) for the declared-motif re-lay only. Here the registry offers it to every
sheet: the lever fires when the chosen build draws something in a pin-name strip and the
spec has a capacitor, and it is kept only when the candidate draws strictly fewer
intrusions without more SOFT findings (and, through the registry's guard, without a
LETHAL / HARD or a visual short more).

The count is read in the candidate frame — the selector's serialization
(``scoring._serialized_lex``'s ``paper="A4"`` sheet), on a private copy of the geometry.
"""
from __future__ import annotations

#: The build flag (``_RunOptions._decap_fan_out``) the lever merges onto the combo.
FLAG = "_decap_fan_out"

_COUNTS: dict = {}


def strip_count(build) -> int:
    """Pin-name strip intrusions on ``build``'s candidate-frame sheet (memoised by the
    build's identity; ``0`` when it cannot be serialized, so the lever never fires on a
    sheet it cannot measure)."""
    import copy
    import tempfile
    from pathlib import Path

    res = build[1]
    key = id(res)
    hit = _COUNTS.get(key)
    if hit is not None and hit[0] is res:
        return hit[1]
    from .pin_label_strip import text_intrusions
    from .serialize import serialize_to_file
    try:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "fan.kicad_sch"
            serialize_to_file(copy.deepcopy(res.geometry), res.parts, res.catalog, out,
                              paper="A4",
                              driven_power_nets=getattr(res, "driven_power_nets", None))
            n = len(text_intrusions(out.read_text()))
    except Exception:
        n = 0
    if len(_COUNTS) > 256:          # a memo, not a store: it holds the builds alive
        _COUNTS.clear()
    _COUNTS[key] = (res, n)
    return n


def trigger(ctx, chosen) -> bool:
    """The chosen build is not fanned yet, the spec has a capacitor, and something is
    drawn in a pin-name strip."""
    if chosen[0].get(FLAG):
        return False
    if not any(getattr(p, "ref", "").upper().startswith("C") for p in ctx.circuit.parts):
        return False
    return strip_count(chosen) > 0


def improves(ctx, cand, chosen) -> bool:
    """Strictly fewer strip intrusions, no more SOFT findings in the selector lex, and
    no LETHAL / HARD more on the sheet the candidate SHIPS under the ink lens
    (``ship_guard.shipped_ink_lex``, the eye's lens). The selector's frame is blind to
    the reporter kinds a re-laid sheet trades into (a label struck by its own wire, a
    wire across a lead): measured on #443's selection arms, a pick moved by the strip
    count alone gained them on 2 sheets in each tier. Unmeasurable declines."""
    if not (strip_count(cand) < strip_count(chosen) and cand[3][2] <= chosen[3][2]):
        return False
    from .ship_guard import shipped_ink_lex
    c, h = shipped_ink_lex(ctx.spec, cand[0]), shipped_ink_lex(ctx.spec, chosen[0])
    return c is not None and h is not None and tuple(c[:2]) <= tuple(h[:2])

"""SR-3516 — a lane move may not put the moved part's text on an IC's pin names.

``open_lanes`` shifts or seats a small part so a net's wire has room, and its
step refusal lets the SOFT and cosmetic tiers move for that wire on purpose.
Nothing there asks where the moved part's own text ends up. tps61088 with the
honest crossing count on: R4 is seated 5.08 mm out from U1's FSW pin, inside the
column where U1's other pins carry their net names. R4's reference lands at the
end of one "SW", the "SW" on R4's far pad runs into the next "SW", and FSW's
name runs into "VIN". No LETHAL, no HARD, six cosmetic grazes for one wire; a
blind judge prefers the sheet without the seat in both orders.

The rule is geometric and reads the sheet that ships:

* an IC's **pin names** are the net labels anchored on the pin tips of a part
  with more than three pins, and the pin-name text the symbol itself draws;
* a moved part's **text** is its reference, its value and the labels anchored
  on its own pin tips;
* a text is **on** a pin name when its box meets the name's box grown by
  :data:`CLEAR_MM` along the name's reading direction — names in a column are
  read end to end, so text that starts where a name stops reads as one word
  ("SWSW"). Rows are not grown: a label one row up is a neighbour, not a hit.

:func:`refuses` is asked by ``open_lanes.step_refusal`` for the parts whose
lane seed the step changes. It compares the trial with the current sheet, so a
part that already stood on a pin name may still be moved, as long as the move
puts no more of its text there.
"""
from __future__ import annotations

#: A/B switch. ``False``: the step refusal does not ask (the behaviour before SR-3516).
ENABLED = True
#: How near, along a pin name's reading direction, a moved part's text may come.
CLEAR_MM = 1.27
#: An anchor this near a pin tip is on it.
_ON_MM = 0.02


def moved_refs(trial_combo: dict, current_combo: dict) -> frozenset:
    """The parts whose ``open_lanes`` seed differs between the two combos."""
    from .open_lanes import decode
    a, b = decode(trial_combo.get("open_lanes")), decode(current_combo.get("open_lanes"))
    return frozenset(r for r in set(a) | set(b) if a.get(r) != b.get(r))


def _hit(text, name, rotation: int) -> bool:
    gx, gy = (0.0, CLEAR_MM) if rotation % 180 else (CLEAR_MM, 0.0)
    return (text[0] < name[2] + gx - 1e-6 and text[2] > name[0] - gx + 1e-6
            and text[1] < name[3] + gy - 1e-6 and text[3] > name[1] - gy + 1e-6)


def on_pin_names(sheet_text: str, hubs, refs) -> list:
    """``[(ref, text name, pin name)]`` — each text of a part in ``refs`` that
    stands on a pin name of a part in ``hubs``, on the emitted sheet
    ``sheet_text``. Hidden pin names are not names (KiCad draws none)."""
    from silkroute.core import sexpr

    from ..sch.obstacle_pool import Kind
    from ..sch.obstacle_pool_parser import build_pool_from_sch
    pool = build_pool_from_sch(tree=sexpr.loads(sheet_text), drop_hidden_pin_names=True)
    tips: dict = {}      # ref -> [pin tip]
    symbol: dict = {}    # symbol uuid -> ref
    for o in pool.iter_kind(Kind.PIN_TIP):
        ref = o.name.rsplit(".", 1)[0]
        tips.setdefault(ref, []).append(o.anchor)
        symbol[o.uuid.split("/pintip/")[0]] = ref

    def at_tip(o, owners) -> bool:
        return any(abs(o.anchor[0] - x) <= _ON_MM and abs(o.anchor[1] - y) <= _ON_MM
                   for r in owners for x, y in tips.get(r, ()))

    labels = list(pool.iter_kind(Kind.LABEL))
    names = [o for o in labels if at_tip(o, hubs)]
    names += [o for o in pool.iter_kind(Kind.PIN_TEXT)
              if symbol.get(o.uuid.split("/pin/")[0]) in hubs]
    out: list = []
    for ref in sorted(refs):
        texts = [o for o in pool.iter_kind(Kind.FREE_TEXT)
                 if symbol.get(o.uuid.split("/prop/")[0]) == ref]
        texts += [o for o in labels if at_tip(o, (ref,))]
        out += [(ref, t.name, n.name) for t in texts for n in names
                if t.uuid != n.uuid and _hit(t.bbox, n.bbox, int(n.rotation_deg))]
    return out


def _shipped_hits(spec, circuit, combo: dict, refs) -> int | None:
    from . import ship_guard as sg
    from .open_lanes import _MAX_PINS
    if sg.shipped_diag_lex(spec, combo) is None:
        return None
    text = sg.SHIPPED_TEXT_CACHE.get(sg._key(spec, combo))
    if not text:
        return None
    pins: dict = {}
    for n in circuit.nets:
        for ref, _pad in n.nodes:
            pins[ref] = pins.get(ref, 0) + 1
    hubs = frozenset(r for r, k in pins.items() if k > _MAX_PINS)
    try:
        return len(on_pin_names(text, hubs, frozenset(refs) - hubs))
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return None


def refuses(spec, circuit, trial_combo: dict, current_combo: dict) -> bool:
    """The step from ``current_combo`` to ``trial_combo`` puts more of a moved
    part's text on an IC's pin names than the current sheet has there.
    Unmeasurable refuses, as every other check of the step does."""
    if not ENABLED:
        return False
    refs = moved_refs(trial_combo, current_combo)
    if not refs:
        return False
    t = _shipped_hits(spec, circuit, trial_combo, refs)
    c = _shipped_hits(spec, circuit, current_combo, refs)
    return t is None or c is None or t > c

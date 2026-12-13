"""SR-2230 — ONE builder for the finish passes' obstacle map.

``occupancy.Occupancy`` was written as "one live boundary set shared by every placer"
(``design/sch_gd_occupancy_model_plan_2026-05-28.md``). What shipped instead was eight
private builders — the glue power placer, the PWR_FLAG stage, the label slide, the
serializer's three glyph movers and its two annotation passes — each loading a
hand-picked subset of obstacle kinds with its own box model for the same glyph, plus
two more passes on plain lists. Every finish defect round 5 shipped is one pass not
seeing what another pass drew: a GND triangle re-stubbed onto a ``+5V`` name (SR-2046),
a rail name over a cap (SR-2052), a regulator's value on its own glyph (SR-2036), a flag
across two pins' wires (SR-2036), a PWR_FLAG on the neighbour's rail glyph (SR-2017).

This module loads EVERY kind — bodies, pin tips, titles, power glyphs (rotation-aware,
the scorer's box), power stubs, de-stacked PWR_FLAGs, wires, net labels, part
Reference/Value text — into one ``Occupancy``. A pass restricts what it AVOIDS at query
time (``kinds=``), which the model always supported; what it can SEE is no longer the
pass's choice. The knobs below exist so that each migrated pass first reproduces its
old map byte for byte (so the goldens prove the migration moved nothing), and each
widening is then a separate, measured step:

* ``glyph_box`` — the power-glyph footprint model. Default: ``power_symbol_bbox`` at
  the glyph's emitted rotation (what the scorer reads, and since SR-2230 where the
  Value text is drawn). The glue power placer and the flag stage are tuned to the
  legacy ``_pwr_footprint`` (text fanning along the pin's outward); they pass it.
* ``glyph_net`` — tag glyphs with their net so a same-net query is exempt (the label
  slide), or leave them untagged so every glyph is avoided (the movers).
* ``wire_pad`` — ``None`` adds wires as thin net-tagged segments (the movers' and the
  flag stage's model); a float adds the annotation placer's padded boxes.
* ``ann`` — ``"default"`` adds every part's default Reference/Value boxes (where the
  serializer keeps them when unobstructed); ``None`` adds nothing. The annotation
  placer accumulates its PLACED boxes itself.
* ``flags`` — add the de-stacked PWR_FLAG diamonds (kind ``"power"``: they are
  power glyphs to every query). Off for the movers until measured.
* ``unit_bodies`` — a separated multi-unit part's units under their own keys
  (``ref`` for the unit carrying the annotation, ``ref#uN`` for the rest, SR-717).

The map is rebuilt by each pass from the CURRENT ``geometry`` (so a pass sees every
earlier pass's move); ``Occupancy`` has no remove, and the passes mutate ``geometry``
in place, so "live" means "built from the live geometry by one builder", not one
object mutated in place.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable

from ._util import _XY, _BBox
from .ir import Geometry, PowerSym
from .occupancy import Occupancy, power_symbol_bbox
from .serialize_frame import (
    _flag_descends_from_above,
    _flag_prev_point,
    _label_glyph_bbox,
    _wire_thin_bbox,
)

#: Every kind the builder can load. A pass's ``kinds=`` query names a subset.
ALL_KINDS = frozenset({"body", "pin", "title", "power", "pwrstub", "wire", "label", "ann"})

#: PWR_FLAG diamond as the obstacle-pool parser scores it: ~3.04 mm along the
#: rotation axis, ~3.03 mm wide (``label_geometry.PWR_FLAG_*``).
_FLAG_ALONG, _FLAG_HALF_LAT = 3.04, 1.52


def glyph_anchor(ps: PowerSym) -> _XY:
    """Where the glyph is drawn: the keepout-resolved ``sym_at``, else the pin."""
    return ps.sym_at if ps.sym_at is not None else ps.at


def faithful_glyph_box(ps: PowerSym) -> _BBox:
    """The scorer's footprint for ``ps`` at its emitted rotation — the default
    ``glyph_box`` model."""
    return power_symbol_bbox(ps.net, glyph_anchor(ps),
                             rotation=int(getattr(ps, "rotation", 0) or 0))


def rot0_glyph_box(ps: PowerSym) -> _BBox:
    """The rot-0 footprint whatever the glyph's rotation — the label slide's
    historical model, kept so its migration is byte-identical."""
    return power_symbol_bbox(ps.net, glyph_anchor(ps))


def flag_box(ps: PowerSym) -> _BBox | None:
    """The de-stacked PWR_FLAG's diamond, or ``None`` when ``ps`` carries none.
    Emitted at rot 0 (body ABOVE ``flag_at``) unless its stub descends into the
    anchor from above, when it is emitted at rot 180 (body BELOW)."""
    fa = getattr(ps, "flag_at", None)
    if fa is None:
        return None
    fx, fy = fa
    if _flag_descends_from_above(_flag_prev_point(ps), (fx, fy)):
        return (fx - _FLAG_HALF_LAT, fy, fx + _FLAG_HALF_LAT, fy + _FLAG_ALONG)
    return (fx - _FLAG_HALF_LAT, fy - _FLAG_ALONG, fx + _FLAG_HALF_LAT, fy)


def default_annotation_boxes(parts: dict, catalog) -> list[tuple[str, _BBox]]:
    """Each part's DEFAULT Reference and Value boxes — where the serializer's
    annotation placer keeps them when unobstructed — as ``(ref, bbox)`` pairs.
    Parts whose library body is unknown are skipped (as the label slide did)."""
    from ..sch.text_layout import annotation_text_bbox, property_offsets
    from ._util import _lib_id
    out: list[tuple[str, _BBox]] = []
    for ref, part in parts.items():
        try:
            (roff, rj), (voff, vj) = property_offsets(
                part.rotation_deg, catalog.body_bbox(_lib_id(part)))
        except Exception:
            continue
        rdef = (part.at_mm[0] + roff[0], part.at_mm[1] + roff[1])
        vdef = (part.at_mm[0] + voff[0], part.at_mm[1] + voff[1])
        out.append((ref, annotation_text_bbox(part.ref, rdef, font_size_mm=1.27, justify=rj)))
        out.append((ref, annotation_text_bbox(str(part.value), vdef,
                                              font_size_mm=1.27, justify=vj)))
    return out


#: SR-2800 — OFF. With it on, the one glyph a stacked tip keeps is free to leave the
#: tip (its sibling pins stop being foreign pin tips to its own stub). Measured on
#: usb_front_end_c, the only golden with such a stack: the glyph takes a stub, the
#: pierce pass moves it beside the SHIELD glyph, the column-bus pass joins the two —
#: one GND for SHIELD + GND, a good corner — and the shipped lex goes (0, 0, 19, 16)
#: -> (0, 0, 23, 10), against (0, 0, 15, 11) with the glyph left on the tip. The 8
#: SOFT are the bus and the stub each crossing the FOUR stacked "GND" pin names,
#: priced once per name (``wire_over_pin_text``).
#: SR-2835 prices a stack of identical names once and re-measured: (0, 0, 12, 11)
#: with the glyph on the tip, (0, 0, 14, 10) with this on — still +2 SOFT, and a
#: floor may not rise. Those two are the stub and the bus ENDING on the GND tip,
#: charged for the name box's 0.635 mm overhang past its own tip (the faithful
#: lens reads SOFT 0 both ways, and one cosmetic fewer with this on). Blind judge
#: on the two sheets it moves: head 1, base 1, ties 2. Waits for SR-2840.
STACKED_TIP_SIBLINGS_OWN = False


def power_served_pin_stacks(geometry: Geometry,
                            pin_tips: dict[tuple[str, str], _XY]) -> list[list]:
    """SR-2800: the pin stacks one power glyph serves — ``[[(ref, pad), ...], ...]``,
    each the pins of ONE part drawn on ONE point that a power glyph is anchored on.

    KiCad joins pins that share a point, so the stack is a single connection and
    the glyph stage draws it one glyph (``glue_stages_wire._stacked_on_listed_pin``).
    Its siblings are that glyph's own pin, not foreign pin tips: keyed apart, their
    0.6 mm boxes sat on the first millimetre of every stub the glyph could take, so
    it stayed on the bare tip (and its PWR_FLAG was drawn back up the pin).
    A stack no glyph is anchored on is left alone — its pins stay each other's
    obstacles, as they were."""
    anchors = {(round(ps.at[0], 2), round(ps.at[1], 2)) for ps in geometry.power_symbols}
    if not anchors:
        return []
    groups: dict[tuple, list] = {}
    for key, xy in pin_tips.items():
        pt = (round(xy[0], 2), round(xy[1], 2))
        if pt in anchors:
            groups.setdefault((key[0], pt), []).append(key)
    return [g for g in groups.values() if len(g) > 1]


def build_finish_occupancy(
    geometry: Geometry,
    *,
    bodies: dict[str, _BBox],
    pin_tips: dict[tuple[str, str], _XY],
    titles: Iterable[_BBox] = (),
    exclude: PowerSym | None = None,
    glyph_box: Callable[[PowerSym], _BBox] = faithful_glyph_box,
    glyph_net: bool = False,
    stubs: bool = True,
    flags: bool = False,
    wire_pad: float | None = None,
    ann: list[tuple[str, _BBox]] | None = None,
    unit_bodies: dict[str, dict] | None = None,
    unit_primary: dict[str, int] | None = None,
    include: frozenset = ALL_KINDS,
) -> Occupancy:
    """Load the live geometry into one ``Occupancy``.

    ``bodies`` — ``ref → world bbox`` (keyed by ``ref`` so a pass may exempt its
    own part); ``pin_tips`` — ``(ref, pad) → xy`` (0.6 mm boxes keyed by the pin so
    a glyph's own pin is exempt); ``titles`` — the caller's title model (legacy
    narrow or faithful, see ``glue_occupancy``); ``exclude`` — the glyph a mover is
    about to move (its own box and stub are left out); ``ann`` — ``(ref, bbox)``
    pairs, e.g. :func:`default_annotation_boxes`; ``unit_bodies`` — ``ref → {unit:
    bbox}`` for separated multi-unit parts (with ``unit_primary`` naming the unit
    that carries the annotation) — those parts' units replace their union box.
    ``include`` drops whole kinds from the map (a placer that must not see a kind
    at all, e.g. the power placer's wires outside its lever)."""
    occ = Occupancy()
    if "body" in include:
        for ref, bb in bodies.items():
            units = (unit_bodies or {}).get(ref) or {}
            if units:
                primary = (unit_primary or {}).get(ref, 1)
                for u, ubb in sorted(units.items()):
                    occ.add(ubb, key=(ref if u == primary else f"{ref}#u{u}"), kind="body")
            else:
                occ.add(bb, key=ref, kind="body")
    if "pin" in include:
        for key, xy in pin_tips.items():
            occ.add((xy[0] - 0.3, xy[1] - 0.3, xy[0] + 0.3, xy[1] + 0.3),
                    key=key, kind="pin")
        if STACKED_TIP_SIBLINGS_OWN:
            for stack in power_served_pin_stacks(geometry, pin_tips):
                occ.alias_keys(stack)
    if "title" in include:
        for tb in titles:
            occ.add(tb, kind="title")
    if "power" in include or ("pwrstub" in include and stubs):
        for ps in geometry.power_symbols:
            if ps is exclude:
                continue
            if "power" in include:
                occ.add(glyph_box(ps), net=(ps.net if glyph_net else None), kind="power")
                if flags:
                    fb = flag_box(ps)
                    if fb is not None:
                        occ.add(fb, net=(ps.net if glyph_net else None), kind="power")
            if "pwrstub" in include and stubs:
                for a, b in zip(ps.stub, ps.stub[1:]):
                    occ.add_segment(a, b, net=ps.net, kind="pwrstub")
    if "wire" in include:
        for w in geometry.wires:
            if wire_pad is None:
                occ.add_segment(w.a, w.b, net=w.net, kind="wire")
            else:
                occ.add(_wire_thin_bbox(w, pad=wire_pad), net=w.net, kind="wire")
    if "label" in include:
        for lab in geometry.labels:
            occ.add(_label_glyph_bbox(lab), net=lab.net, kind="label")
    if "ann" in include and ann:
        for ref, bb in ann:
            occ.add(bb, key=ref, kind="ann")
    return occ

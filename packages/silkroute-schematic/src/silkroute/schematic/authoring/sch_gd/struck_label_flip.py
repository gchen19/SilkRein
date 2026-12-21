"""SR-2209 — point a net label's text away from the conductor it is drawn along.

A plain label emitted at a LEFT-side IC pin tip is posed ``(at x y 180) (justify
left)``. KiCad takes a horizontal label's text direction from ``justify``, not
from rotation (kicad-cli 10 SVG, a 5-letter name anchored at x: ``justify left``
inks x+0.22 .. x+5.40 at rot 0 AND at rot 180; ``justify right`` inks x-5.62 ..
x-0.34), so that text runs back along the pin line and into the body. The same
pose at the free end of a wire runs the text back over the wire. SR-2177 prices it
(HARD ``label_struck_by_own_wire``, eyeball lens): 236 labels on 40 of the 101
routine goldens, 205 of them along their own pin line.

The ``label_outward_justify`` lever already poses those labels outward, at
creation. Making it the default was measured (SR-2209) and rejected: outward text
steers every pass that reads label footprints (the slide, the power-glyph placer,
the convert rescue), and on the corpus that cascade moved rail glyphs onto labels
and parts onto pins — production lex worse on 17 of 101 routine goldens, 8 new
LETHAL ``power_glyph_on_label``. With a per-label revert added it was still worse
on 12, with 4 new LETHAL: the moved glyph sits on the label's anchor side, so
reverting the text does not clear it. The
SR-192 S0 default flip was blocked by the same cascade on the vendor fixtures
(design/sch_gd_192_s0_enrollment_2026-07-12.md, addendum).

So this pass flips the pose LAST, on the build that ships (after selection and
the rescue, see :func:`ship_label_flip`): justify-only, so nothing upstream can
react to it, and no selection frame is steered by it.

* **Which labels.** Exactly the ones the SR-2177 detector reports struck on this
  build (sheet serialized as ``_serialized_lex`` does). Its own rule — the own
  conductor runs under ≥ 0.5 mm and ≥ 25 % of the text — so a label whose text
  already clears its wire is never touched.
* **The flip.** ``justify`` left ↔ right, which reverses the reading direction
  about the anchor at every rotation; rotation and position are unchanged.
* **Per-label revert.** A flipped label is put back when the flip did not clear
  it (still struck), or when it is named in a LETHAL, HARD or SOFT finding the
  sheet did not carry before the flip (a rail glyph, another label, a body or
  pin text on the outward side), or carried in a milder tier (SR-3145, from SR-3000: rp2350a's
  ``SWCLK`` grazed ``VREG_AVDD``, flipped it covered it, HARD to LETHAL; not
  "new", so the sheet rule undid all twelve flips for that one label).
* **Sheet acceptance.** What survives is kept only if the production lex — the
  ``score_schematic`` default the floors read, with the struck findings taken
  out — is no worse than before, and the struck count strictly drops. Otherwise
  every flip is undone and the build is exactly the pre-SR-2209 one.

A sheet with no struck label is scored once and not touched.

**SR-2409 — a label whose text runs into a body.** The same pose at a short-pin
part (an LED's cathode, a 555's pin, an LTM module's pad) runs the text past
the pin and into the part outline instead: ``label_inside_body`` HARD, not
``struck`` (the pin line under the text is shorter than the struck rule's
floor). With :data:`FLIP_LABELS_IN_BODY` those labels are flip candidates too,
under the same rules: a flip is put back when it takes less than
:data:`IN_BODY_MIN_GAIN_MM2` of text out of the outline, or when it is named in
any new finding; the sheet keeps its flips only when the production lex does not
rise and ``(struck + in-body count, in-body text area)`` strictly drops (the area
term because the scorer prices text against the body's BBOX, see
:data:`IN_BODY_MIN_GAIN_MM2`). ``False`` reproduces the SR-2209 pass exactly.
"""
from __future__ import annotations

import copy
import re
import tempfile
from pathlib import Path

from . import work_bound

_MAX_ROUNDS = 3
_STRUCK = "label_struck_by_own_wire"
_IN_BODY = "label_inside_body"
#: SR-2409: also flip a plain label whose text a HARD ``label_inside_body`` names.
FLIP_LABELS_IN_BODY = True
#: SR-2409: a flip of an in-body label must take at least this much text out of
#: the outline. Not "out entirely": the scorer prices text against the body's
#: BBOX, and an LED's emission arrows widen that box past the cathode pin tip,
#: so led_single_sink's STAT, flipped clear of the drawn diode (render), still
#: reads 1.20 mm² (was 6.80) against the arrows' empty corner.
IN_BODY_MIN_GAIN_MM2 = 1.0
_TEXT_MM2 = re.compile(r"\(([\d.]+) mm² of text\)")


def _toggle(lab) -> None:
    lab.justify = "" if (getattr(lab, "justify", "") or "left") == "right" else "right"


def _in_body_areas(sc, uuid_of: dict) -> dict[int, float]:
    """SR-2409: label index → text area (mm², summed over the bodies it enters) of
    every plain label a HARD ``label_inside_body`` names — the HARD tier only, a
    COSMETIC structural pin label is the idiom, not a defect. Empty when
    :data:`FLIP_LABELS_IN_BODY` is off."""
    out: dict[int, float] = {}
    if not FLIP_LABELS_IN_BODY:
        return out
    for v in sc.hard:
        if v.kind.value != _IN_BODY:
            continue
        m = _TEXT_MM2.search(v.description or "")
        area = float(m.group(1)) if m else float(v.overlap_area_mm2)
        for u in v.items:
            if u in uuid_of:
                out[uuid_of[u]] = out.get(uuid_of[u], 0.0) + area
    return out


def _short_of_gain(body: dict, body0: dict, flipped: set) -> set:
    """SR-2409: the flipped labels still in a body that the flip took less than
    :data:`IN_BODY_MIN_GAIN_MM2` of text out of."""
    return {i for i in flipped & set(body)
            if body[i] > body0.get(i, 0.0) - IN_BODY_MIN_GAIN_MM2}


def _blame(new: set, uuid_of: dict, flipped: set, struck0: set) -> set:
    """The flipped labels a round's new findings put back. A finding names every
    label in it; when it names a struck flip (SR-2209) AND an in-body one (SR-2409),
    only the in-body one is blamed: the struck flip is what the pass kept before
    SR-2409, and putting both back lost it (solar_charger_full: a ``+3V0`` struck
    flip reverted with the in-body neighbour that flipped onto it). With no
    in-body candidate this is "every flipped label a new finding names"."""
    bad: set = set()
    for _kind, items in new:
        named = {uuid_of[u] for u in items if u in uuid_of} & flipped
        bad |= (named - struck0) or named
    return bad


def _findings(sc) -> dict:
    """``{(kind, items): worst tier}`` (LETHAL is 0) of every finding but the struck ones:
    the same two items may meet harder after a flip (SR-3145)."""
    from ..sch.boundary_score import Tier
    out: dict = {}
    for v in sc.all():
        if v.kind.value != _STRUCK and v.tier in (Tier.LETHAL, Tier.HARD, Tier.SOFT):
            key = (v.kind.value, frozenset(v.items))
            out[key] = min(int(v.tier), out.get(key, int(v.tier)))
    return out


def flip_struck_labels(geometry, parts, catalog, circuit,
                       driven_power_nets=frozenset(), diag=None) -> list[str]:
    """Flip the justify of every label drawn along its own wire / pin line, keeping
    each flip only under the rules in the module docstring. Mutates
    ``geometry.labels[i].justify`` only. Returns the nets of the kept flips."""
    from ..sch.boundary_score import score_schematic
    from ..sch.uuids import deterministic_uuid
    from .serialize import serialize_to_file

    if not geometry.labels:
        return []
    uuid_of = {deterministic_uuid(f"label/{i}/{lab.net}"): i
               for i, lab in enumerate(geometry.labels)}

    def _score():
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "struck.kicad_sch"
            # serialize() moves power glyphs in place; a private copy keeps the
            # justify the only thing this pass can change.
            serialize_to_file(copy.deepcopy(geometry), parts, catalog, out, paper="A4",
                              driven_power_nets=driven_power_nets)
            return score_schematic(out, spec=circuit, detect_label_struck_by_own_wire=True)

    def _struck(sc) -> set[int]:
        return {uuid_of[v.items[0]] for v in sc.all()
                if v.kind.value == _STRUCK and v.items and v.items[0] in uuid_of}

    def _defects(sc) -> tuple[int, float]:
        """(struck + in-body count, in-body text area): what the pass lowers."""
        body = _in_body_areas(sc, uuid_of)
        return (len(_struck(sc)) + len(body), round(sum(body.values()), 2))

    def _prod_lex(sc) -> tuple:
        lethal, hard, soft, cosmetic = sc.lex_tuple()
        n = sum(1 for v in sc.all() if v.kind.value == _STRUCK)
        return (lethal, hard - n, soft, cosmetic)

    try:
        before = _score()
    except Exception:
        return []
    body0 = _in_body_areas(before, uuid_of)
    flipped = _struck(before) | set(body0)
    if not flipped:
        return []
    struck_set0 = _struck(before)
    struck0 = len(struck_set0)
    defects0 = _defects(before)
    prod0, findings0 = _prod_lex(before), _findings(before)
    for i in flipped:
        _toggle(geometry.labels[i])
    try:
        sc = None
        for _ in range(_MAX_ROUNDS):
            sc = _score()
            new = {k for k, tier in _findings(sc).items() if tier < findings0.get(k, 99)}
            # SR-2409: an in-body finding that survives the flip has the same
            # (kind, items) as before, so it is not "new" — test it directly:
            # the flip must take IN_BODY_MIN_GAIN_MM2 of text out of the body.
            bad = (_blame(new, uuid_of, flipped, struck_set0) | (flipped & _struck(sc))
                   | _short_of_gain(_in_body_areas(sc, uuid_of), body0, flipped))
            if not bad:
                break
            for i in bad:
                _toggle(geometry.labels[i])
            flipped -= bad
            sc = None
            if not flipped:
                return []
        if sc is None:
            sc = _score()
    except Exception:
        sc = None
    if sc is None or not (_prod_lex(sc) <= prod0 and _defects(sc) < defects0):
        for i in flipped:
            _toggle(geometry.labels[i])
        return []
    nets = sorted(geometry.labels[i].net for i in flipped)
    if diag is not None:
        diag.record(component="struck_label_flip", subject="(sheet)",
                    decision="flipped", rule=_STRUCK,
                    rationale=f"{len(flipped)} of {struck0} struck + "
                              f"{len(body0)} in-body label(s) now read away from "
                              f"their own conductor / body: {nets}")
    return nets


def ship_label_flip(spec, res, diag=None):
    """:func:`flip_struck_labels` on a SHIPPED build (``selection.ship_build`` and
    ``run_on_spec``'s unselected pass), in place. Returns ``res``.

    Ship-only, like SR-2124's member-body repair: the selector and the rescue
    judge the unflipped build, so the flip cannot steer which combo they pick.
    (The SR-126 guard, a post-selection floor that compares SHIPPED sheets,
    judges the flipped one since SR-2580 — ``golden.shipped_build``.) Measured
    with it inside ``_run_once`` instead (every frame): 14 of the
    101 recorded picks moved, five of them to a sheet whose shipped production lex
    is worse (lmr33630 (0,1,0,11) -> (0,3,0,9)) — the SR-628 frame split, which the
    ink-blind selection lens cannot judge. A failure leaves the build unflipped."""
    with work_bound.on(res):                        # SR-3114: these passes are its work
        return _ship_label_flip(spec, res, diag)


def _ship_label_flip(spec, res, diag):
    try:
        from silkroute.parts.authoring.pcb.spec_parse import parse_spec
        circuit = parse_spec(spec, strict=False)
        driven = getattr(res, "driven_power_nets", frozenset())
        flip_struck_labels(res.geometry, res.parts, res.catalog, circuit,
                           driven_power_nets=driven, diag=diag)
        # #438: a struck label whose flip a rail glyph's footprint blocks gets
        # that glyph moved further out along its stub, and is flipped with it.
        from .glyph_clear_for_flip import clear_glyphs_for_flips
        clear_glyphs_for_flips(res.geometry, res.parts, res.catalog, circuit,
                               driven_power_nets=driven, diag=diag)
        # SR-2419: the in-body labels whose flip was refused are re-posed (turned
        # at the tip or slid out along the pin), under the same rules.
        from .label_repose import repose_in_body_labels
        repose_in_body_labels(res.geometry, res.parts, res.catalog, circuit,
                              driven_power_nets=driven, diag=diag)
        # SR-2461: a label a foreign wire still crosses goes back to its pin / along
        # its own wire, under the same kind of rules.
        from .label_uncross import uncross_labels
        uncross_labels(res.geometry, res.parts, res.catalog, circuit,
                       driven_power_nets=driven, diag=diag)
        # SR-2985: a pin label the slide stood up for an own-body graze the flip
        # has since removed goes back to its pin, reading outward.
        from .label_unturn import unturn_labels
        unturn_labels(res.geometry, res.parts, res.catalog, circuit,
                      driven_power_nets=driven, diag=diag)
        # SR-3146: a parallel run between two facing pin rows becomes a KiCad bus.
        from .bus_run import draw_bus_runs
        draw_bus_runs(res.geometry, res.parts, res.catalog, circuit, spec,
                      driven_power_nets=driven,
                      net_intent=getattr(res, "net_intent", None), diag=diag)
        # SR-3292: a wire net drawn through other nets' labels becomes per-pin labels.
        from .trunk_destrike import destrike_trunks
        destrike_trunks(res.geometry, res.parts, res.catalog, circuit, spec,
                        driven_power_nets=driven,
                        net_intent=getattr(res, "net_intent", None), diag=diag)
    except Exception:
        pass
    return res

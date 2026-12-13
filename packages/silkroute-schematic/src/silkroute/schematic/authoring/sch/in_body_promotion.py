"""SR-2419 — a label printed into a part body is not a free place for the net's flag.

``promote_one_label_per_net`` tries each label of a net as the ``global_label`` and
takes the FIRST one whose lex does not rise. The lex counts findings, not their size:
a plain label that is already HARD ``label_inside_body`` (its outward side is taken, so
the SR-2409 flip and the SR-2419 re-pose both left it reading into the part) is still one
HARD as a hex flag, so promoting it is "free" — and the flag is 3.35 mm longer and twice
as tall, so the same finding covers twice the body. Measured on solar_charger_full
sheet_p1 (main dc4edb2f): 9 HARD ``label_inside_body`` before the pass and 9 after, 7 of
them flags; the six promoted where they stood went from 7.8-26.3 mm² of text in the body
to 12.9-49.2 mm², and the net's other label — at the far pin, in the clear — was never
scored because the in-body one came first in the file.

So a net one of whose labels is in a body gets ALL its promotions scored
(:func:`scored_all`), and when the pass's own pick (the first that does not raise the
lex, else the cheapest) would put the flag on an in-body label while another promotion
has exactly the same lex, that other one is taken and the in-body label stays the narrow
plain label it was. Every other net keeps first-free, so a sheet with no label in a body
is byte-identical. No label moves and no pose is added; only which label carries the
flag changes, which is no connection (KiCad joins a sheet's same-named labels whatever
their kind).

SR-2960 shipped that "of EQUALS only". Round 4 widened it (:data:`IN_BODY_TAKES_SMALLEST`):
such a net takes its SMALLEST summed lex outright — of equals a label not in a body, then
file order. A promotion that BEATS the pass's first-free pick is then taken, and that is
where the wins are: on solar_charger_full sheet_p1 ``Net-(D4-Pad1)``'s flag turns off the
``+3V0`` label beside the LED — the sheet's one ``label_over_label`` LETHAL, gone in both
lenses, production (1, 25, 132, 96) -> (0, 25, 132, 98), eyeball (1, 36, 36, 96) ->
(0, 35, 35, 98) on main 61509d7c. It is a TRADE, and it is the lex's trade: the flag now
overprints the same net's plain label at R27 (HARD, the same name twice), ``Net-(R1-Pad1)``'s
flag leaves the BQ25622 for a place across C9 and a ``+VSYS`` label, ``Net-(R33-Pad2)``'s
goes to R33 over its ``470``. On an older capture of that sheet (main 76960b6a) the same
rule cost one production HARD for the LETHAL — under the lex tuple still an improvement,
and accepted as one (round 4's pre-registration; SR-2960 had declined it). Census of 122
specs rebuilt on 61509d7c: 3 sheets move (one of a build main refuses), each lex-better
in both lenses, none gains a LETHAL or HARD count; blind judge head 1 / tie 2 / base 0,
controls clean.

``IN_BODY_TAKES_SMALLEST = False`` is SR-2960's of-equals rule; ``IN_BODY_SCORES_ALL = False``
is the pass as SR-2944 left it (and switches both off).
"""
from __future__ import annotations

from ..sch_gd import work_bound
from .promoted_glyph_repromote import _GLOBAL, _PLAIN, _unescape

IN_BODY_SCORES_ALL = True
#: The wider rule (SR-2419 round 4): such a net takes its SMALLEST summed lex outright
#: rather than the pass's first-free pick, of equals a label not in a body, then file order.
IN_BODY_TAKES_SMALLEST = True
_KIND = "label_inside_body"


def in_body_labels(text: str, reports: list[dict]) -> frozenset[str]:
    """Uuids of the plain labels of ``text`` a HARD ``label_inside_body`` names in any of
    ``reports`` (the sheet scored in each frame the pass sums)."""
    plain = {m[6] for m in _PLAIN.finditer(text)}
    return frozenset(
        u for d in reports for v in d["violations"]["hard"] if v["kind"] == _KIND
        for u in v["items"] if u in plain)


def _promoted(variant: str, name: str) -> str | None:
    """Uuid of the global label of ``name`` in ``variant``."""
    return next((m[3] for m in _GLOBAL.finditer(variant) if _unescape(m[1]) == name), None)


def scored_all(variants: list[str], name: str, in_body: frozenset[str], cur: tuple,
               lex) -> tuple | None:
    """``(lex, text)`` for ``name``, every one of ``variants`` (``name`` promoted at one
    label apiece) scored: the pass's own pick — the first whose ``lex`` is not above
    ``cur``, else the cheapest, first of equals — unless that promotes a label of
    ``in_body`` and a variant of exactly the same lex does not; then the first such.
    Under :data:`IN_BODY_TAKES_SMALLEST` (the default) simply the smallest ``lex``, of
    equals one that does not promote a label of ``in_body``, then the first.
    ``None`` when the knob is off or no variant promotes an in-body label — the caller's
    first-free rule stands, unscored."""
    if not (IN_BODY_SCORES_ALL and in_body):
        return None
    inside = [_promoted(v, name) in in_body for v in variants]
    if not any(inside):
        return None
    lexes = [lex(v) for v in work_bound.each("one_global_label", variants)]
    if not lexes:                                                    # SR-3114: spent
        return None
    if IN_BODY_TAKES_SMALLEST:
        pick = min(range(len(lexes)), key=lambda i: (lexes[i], inside[i], i))
        return lexes[pick], variants[pick]
    pick = next((i for i, x in enumerate(lexes) if x <= cur), None)
    if pick is None:
        pick = min(range(len(lexes)), key=lambda i: (lexes[i], i))
    if inside[pick]:
        pick = next((i for i, x in enumerate(lexes) if x == lexes[pick] and not inside[i]),
                    pick)
    return lexes[pick], variants[pick]

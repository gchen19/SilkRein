"""#559 — where KiCad draws a net label's text, from the stroke font's own metrics.

The scorer's label text zone (``boundary_score_api._label_text_zone``) sizes text at
``CHAR_WIDTH_RATIO`` (0.85) of the font per character, whatever the characters are. The
stroke font's advances run from 0.48 (``I``) to 1.33 (``m``), and most capitals and digits
are 0.95-1.05, so the zone of an ordinary net name stops short of the text: ``VBUS`` at
(115.57, 90.17) reading left inks from x = 110.69 and its zone starts at 111.25. A
capacitor whose box ends at 111.25 shares no area with it, and its plate is drawn over
the V.

The 0.85 is a keepout every emitter and placer is tuned to (``text_layout``), so it stays.
This module is the second number: the span the glyphs ink, for rules that ask what a
reader sees. The font is drawn on a grid of 1/21 of the font size; :data:`_GLYPHS` holds
each character's advance and the left / right edges of its strokes on that grid, read off
``kicad-cli sch export svg`` (10.0.9, a sheet of 21 mm labels: every value came out an
integer). Kerning does not exist in the stroke font, so a string is a sum.
"""
from __future__ import annotations

import re
from functools import lru_cache

from .obstacle_pool import Kind

_Rect = tuple[float, float, float, float]

#: The stroke font's grid: units per font height.
_UNITS = 21.0
#: The font size the pool registers every label at (``_register_label``).
LABEL_FONT_MM = 1.27
#: KiCad starts a label's text this far from its anchor, at any font size.
_ANCHOR_GAP_MM = 0.1
#: How far a flag reaches past the ADVANCE of its text, by ``(shape …)``: a global label's
#: outline. A hierarchical label's text starts beside its 1.27 mm port mark and runs
#: 1.55 mm past its advance whatever the shape.
_FLAG_PAST_TEXT_MM = {"input": 2.44, "output": 2.44, "bidirectional": 3.56,
                      "tri_state": 3.56, "passive": 1.33}
_HIER_PAST_TEXT_MM = 1.55
#: ``char: (advance, first stroke, last stroke)`` in grid units.
_GLYPHS: dict[str, tuple[int, int, int]] = {
    ' ': (16, 0, 0), '!': (10, 4, 6), '"': (16, 4, 12), '#': (21, 2, 19), '$': (20, 4, 16),
    '%': (24, 4, 20), '&': (26, 5, 22), "'": (10, 4, 6), '(': (14, 5, 11), ')': (14, 3, 9),
    '*': (16, 3, 13), '+': (26, 5, 21), ',': (10, 4, 6), '-': (26, 5, 21), '.': (10, 4, 6),
    '/': (22, 2, 20), '0': (20, 4, 16), '1': (20, 4, 16), '2': (20, 3, 16),
    '3': (20, 3, 16), '4': (20, 4, 17), '5': (20, 4, 16), '6': (20, 4, 16),
    '7': (20, 3, 17), '8': (20, 4, 16), '9': (20, 4, 16), ':': (10, 4, 6), ';': (10, 4, 6),
    '<': (26, 5, 21), '=': (26, 5, 21), '>': (26, 5, 21), '?': (18, 4, 14),
    '@': (27, 4, 23), 'A': (18, 2, 16), 'B': (21, 5, 17), 'C': (21, 4, 17),
    'D': (21, 5, 17), 'E': (19, 5, 15), 'F': (18, 5, 15), 'G': (21, 4, 17),
    'H': (22, 5, 17), 'I': (10, 5, 5), 'J': (16, 3, 11), 'K': (21, 5, 17), 'L': (17, 5, 15),
    'M': (24, 5, 19), 'N': (22, 5, 17), 'O': (22, 4, 18), 'P': (21, 5, 17),
    'Q': (22, 4, 19), 'R': (21, 5, 17), 'S': (20, 4, 16), 'T': (16, 2, 14),
    'U': (22, 5, 17), 'V': (18, 2, 16), 'W': (24, 3, 21), 'X': (20, 3, 17),
    'Y': (18, 2, 16), 'Z': (20, 3, 17), '[': (14, 6, 11), '\\': (14, 1, 13),
    ']': (14, 3, 8), '^': (12, 2, 10), '_': (16, 0, 16), '`': (8, 2, 5), 'a': (19, 4, 14),
    'b': (19, 5, 15), 'c': (18, 4, 14), 'd': (19, 4, 14), 'e': (18, 4, 14),
    'f': (12, 2, 10), 'g': (19, 4, 14), 'h': (19, 5, 14), 'i': (10, 4, 6), 'j': (10, 1, 6),
    'k': (17, 5, 13), 'l': (11, 5, 8), 'm': (28, 5, 23), 'n': (19, 5, 14), 'o': (19, 4, 15),
    'p': (19, 5, 15), 'q': (19, 4, 14), 'r': (13, 5, 11), 's': (17, 4, 13),
    't': (12, 2, 10), 'u': (19, 5, 14), 'v': (16, 3, 13), 'w': (22, 3, 19),
    'x': (17, 3, 14), 'y': (16, 3, 13), 'z': (17, 3, 14), '{': (14, 4, 11),
    '|': (20, 10, 10), '}': (14, 3, 10), '~': (15, 2, 12), 'µ': (22, 5, 18),
    'Ω': (24, 4, 20), '°': (16, 5, 11), '±': (26, 5, 21),
}
#: A character outside the table (the font has more glyphs than ASCII): a capital's cell.
_OTHER = (21, 4, 17)

#: KiCad's names for characters a net name may not hold (``A{slash}B`` is drawn ``A/B``).
_ESCAPES = {
    "slash": "/", "backslash": "\\", "lt": "<", "gt": ">", "colon": ":", "dblquote": '"',
    "quote": "'", "space": " ", "brace": "{", "bar": "|", "tab": " ", "return": " ",
}
_ESCAPE = re.compile(r"\{(" + "|".join(_ESCAPES) + r")\}")
#: ``~{RESET}`` draws an overbar over RESET, not the markup.
_OVERBAR = re.compile(r"~\{([^{}]*)\}")


def drawn_text(name: str) -> str:
    """The characters KiCad draws for a net name: escapes and overbar markup resolved."""
    return _OVERBAR.sub(r"\1", _ESCAPE.sub(lambda m: _ESCAPES[m[1]], name))


@lru_cache(maxsize=4096)
def ink_span(name: str, font_mm: float = LABEL_FONT_MM) -> tuple[float, float, float]:
    """``(first stroke, last stroke, advance)`` of ``name`` in mm, from the start of the
    text in reading order."""
    pos, first, last = 0, None, 0
    for ch in drawn_text(name):
        adv, lo, hi = _GLYPHS.get(ch, _OTHER)
        if ch != " ":
            first = pos + lo if first is None else first
            last = max(last, pos + hi)
        pos += adv
    k = font_mm / _UNITS
    return (first or 0) * k, last * k, pos * k


def label_ink_zone(lab) -> _Rect:
    """The label's text zone with its reading-axis edges where KiCad's strokes are; the
    perpendicular edges are the pool box's. A global / hierarchical label's runs from its
    anchor to the far end of the flag it draws."""
    x0, y0, x1, y1 = lab.bbox
    lo, hi, adv = ink_span(lab.name)
    if lab.kind is Kind.LABEL:
        if lab.justify == "right":          # the text ENDS at the anchor
            lo, hi = lo - adv - _ANCHOR_GAP_MM, hi - adv - _ANCHOR_GAP_MM
        else:
            lo, hi = lo + _ANCHOR_GAP_MM, hi + _ANCHOR_GAP_MM
    else:
        reach = adv + (_HIER_PAST_TEXT_MM if lab.kind is Kind.HIER_LABEL
                       else _FLAG_PAST_TEXT_MM.get(lab.flag_shape, 1.33))
        lo, hi = (-reach, 0.0) if lab.justify == "right" else (0.0, reach)
    ax, ay = lab.anchor
    if lab.rotation_deg % 180 == 0:
        return (ax + lo, y0, ax + hi, y1)
    return (x0, ay - hi, x1, ay - lo)       # a vertical label reads upward

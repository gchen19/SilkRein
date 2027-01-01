"""Lengths and small geometry shared by the rule layout. Millimetres unless a name says grid."""

from __future__ import annotations

from unicodedata import east_asian_width

G = 1.27  # the drawing grid
CHAR_W = 1.15  # drawn width of a character, on average
_WIDE = 1.65 * CHAR_W  # of a Chinese or Japanese one
#: Drawn width of the letters that are no average ones, in KiCad's own font at 1.27 mm.
_LETTERS = {
    letter: width
    for width, letters in (
        (0.61, "`!',.:;Iijl"), (0.73, "ft^"), (0.79, "r"), (0.85, "()[]{}\\"), (0.97, '*JTvy_ $"'),
        (1.03, "Lksxz"), (1.09, "?AFVYce"), (1.21, "0123456789SXZ|"), (1.27, "#BCDGKPR"),
        (1.33, "/HNOQUwµ"), (1.45, "%MWΩ"), (1.57, "&+-<=>±"), (1.63, "@"), (1.69, "m"),
    )
    for letter in letters
}  # fmt: skip
TEXT_H = 1.6  # drawn height of a text
CROSS = 0.7  # half the drawn cross on an open pin, with its line


def drawn_width(s: str) -> float:
    """Drawn width of a text, in millimetres. A text of narrow letters counts as an average one.
    The marks that tell the halves of a net apart (:mod:`.split_nets`) are not drawn."""
    s = s.replace("\u200b", "")
    said = sum(
        _LETTERS.get(c) or (_WIDE if not c.isascii() and east_asian_width(c) in "WF" else CHAR_W)
        for c in s
    )
    return max(said, len(s) * CHAR_W)


def text_width(s: str) -> float:
    """Drawn width of a text, in grid units."""
    return drawn_width(s) / G


def snap(v: float) -> float:
    """The nearest grid line."""
    return round(round(v / G) * G, 4)


def point(p) -> tuple[float, float]:
    """A point with the noise of the arithmetic rounded off."""
    return (round(p[0], 4), round(p[1], 4))


def on_segment(p, a, b, eps=1e-3) -> bool:
    """Does ``p`` lie on the level or upright segment ``a``-``b``?"""
    return (
        min(a[0], b[0]) - eps <= p[0] <= max(a[0], b[0]) + eps
        and min(a[1], b[1]) - eps <= p[1] <= max(a[1], b[1]) + eps
        and (abs(a[0] - b[0]) < eps or abs(a[1] - b[1]) < eps)
    )


def segment_in_box(a, b, box, inset=0.05) -> bool:
    """Does the segment enter the box by more than ``inset``?"""
    return (
        max(a[0], b[0]) > box[0] + inset
        and min(a[0], b[0]) < box[2] - inset
        and max(a[1], b[1]) > box[1] + inset
        and min(a[1], b[1]) < box[3] - inset
    )


def boxes_overlap(a, b, eps=0.1) -> bool:
    """Do two boxes share more than ``eps``?"""
    return a[0] < b[2] - eps and b[0] < a[2] - eps and a[1] < b[3] - eps and b[1] < a[3] - eps

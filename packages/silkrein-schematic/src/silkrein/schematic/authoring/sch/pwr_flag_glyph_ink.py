"""SR-1705 — the ink a ``power:PWR_FLAG`` actually draws, for the scorer's
POWER_SYMBOL×LABEL rule (``pair_classify._power_symbol_x_label``, SR-1547).

That rule prices a glyph on its bbox clipped to 3.4 mm along and 1.6 mm across
the pin axis (``boundary_score._power_glyph_ink_box``). A PWR_FLAG's bbox is a
deliberate +0.5 mm keep-out for the placer (3.04 × 3.03 mm; ``label_geometry``'s
PWR_FLAG note), while the stock lib_symbol draws only a bare STEM from the anchor
to 1.27 mm out, then the diamond from 1.27 to 2.54 mm, ±1.016 mm across. The
first 1.27 mm is exactly where a label COINCIDENT with the flag writes its text —
SR-1651's "flag needs a name" pass anchors "V-" on the flag, text beside the stem,
under the diamond. The box read 58 % of that text obscured (HARD
``power_glyph_on_own_net_label`` on six op-amp sheets); ``kicad-cli sch export
svg`` — the oracle for where ink lands — shows zero shared ink and a 0.07 mm gap
on every one.

So a PWR_FLAG is priced as its stem strip plus the diamond's box — but only while
the label reads ACROSS the pin axis. A label reading ALONG it runs from the
anchor straight into the diamond: opamp_difference's vertical "V-" draws its "-"
inside the outline, a lost character ("V-" or "V+"?) that the area fraction
under-prices (35 %, below the half-the-text HARD line), so that orientation keeps
the keep-out box and its HARD. The bonded SOFT/HARD tiers themselves are
unchanged: a diamond drawn ON the text still goes HARD, a foreign one LETHAL.
"""
from __future__ import annotations

PWR_FLAG_LIB_ID = "power:PWR_FLAG"
PWR_FLAG_STEM_MM = 1.27
PWR_FLAG_TIP_MM = 2.54
PWR_FLAG_DIAMOND_HALF_MM = 1.016
PWR_FLAG_STEM_HALF_MM = 0.0762      # half KiCad's 0.1524 mm default stroke

Rect = tuple[float, float, float, float]


def pwr_flag_direction(pwr) -> tuple[int, int] | None:
    """Unit direction a PWR_FLAG's glyph grows from its anchor — away from the
    bbox edge the anchor sits on. ``None`` for any other glyph, or a flag whose
    anchor is on no single edge."""
    if getattr(pwr, "lib_id", "") != PWR_FLAG_LIB_ID:
        return None
    ax, ay = pwr.anchor
    x0, y0, x1, y1 = pwr.bbox
    tol = 0.05
    hits = [d for d, on in (((0, -1), abs(ay - y1) <= tol), ((0, 1), abs(ay - y0) <= tol),
                            ((-1, 0), abs(ax - x1) <= tol), ((1, 0), abs(ax - x0) <= tol))
            if on]
    return hits[0] if len(hits) == 1 else None


def pwr_flag_ink_rects(pwr, label=None) -> list[Rect] | None:
    """The drawn stem strip + diamond box of a PWR_FLAG, or ``None`` when the
    glyph is not priced on its drawing (not a flag; ambiguous anchor; ``label``
    reads along the pin axis) and the caller keeps its box."""
    d = pwr_flag_direction(pwr)
    if d is None:
        return None
    if label is not None and (int(label.rotation_deg) % 180 == 90) == (d[0] == 0):
        return None
    ax, ay = pwr.anchor
    dx, dy = d

    def span(near: float, far: float, half: float) -> Rect:
        if dx == 0:
            lo, hi = sorted((ay + dy * near, ay + dy * far))
            return (ax - half, lo, ax + half, hi)
        lo, hi = sorted((ax + dx * near, ax + dx * far))
        return (lo, ay - half, hi, ay + half)

    return [span(0.0, PWR_FLAG_STEM_MM, PWR_FLAG_STEM_HALF_MM),
            span(PWR_FLAG_STEM_MM, PWR_FLAG_TIP_MM, PWR_FLAG_DIAMOND_HALF_MM)]

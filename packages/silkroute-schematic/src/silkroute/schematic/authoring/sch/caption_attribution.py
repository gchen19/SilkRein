"""SR-2353 — which part does a reader pair a Reference / Value with?

A field is MISATTRIBUTED when its drawn glyph band is nearer some foreign
part's body than any body of its own part (rectangle-to-rectangle gap, power
symbols excluded on both sides): the reader pairs the text with the nearer
symbol. usb_front_end_c with SR-2351 is the case that opened the issue — U2's
"USBLC6-2SC6" 5.8 mm from C2's body and 7.5 mm from U2's, read by a blind
judge as C2's value.

A second, weaker shape is reported separately: a field that sits BETWEEN a
foreign part's body and one of that part's own fields (its centre inside the
box spanned by the two), so it interrupts the neighbour's pair.

A MEASURE, not a scorer kind: nothing here is in any lens, floor or selection
frame. ``field_attribution.reattribute_fields`` is the placer side; the census
(``count_misattributed_fields`` over the emit goldens) is how a change to it is
judged. Ties count: a field equidistant from its own part and a neighbour
cannot be attributed by a reader either.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .obstacle_pool import Kind, ObstaclePool

_EPS = 1e-6


@dataclass(frozen=True)
class Misattribution:
    owner: str          # the field's part, e.g. "U2"
    field: str          # "reference" | "value"
    text: str
    how: str            # "nearer" | "between"
    foreign: str        # the part the field reads as belonging to
    own_gap_mm: float
    foreign_gap_mm: float


def _band(ob):
    return ob.glyph_ink_bbox or ob.ink_bbox or ob.bbox


def _gap(a, b) -> float:
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    return (dx * dx + dy * dy) ** 0.5


def _inside(x, y, box) -> bool:
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def misattributed_fields(pool: ObstaclePool) -> list[Misattribution]:
    """Every Reference / Value of a real part that reads as another part's."""
    bodies = {b.uuid: b for b in pool.iter_kind(Kind.BODY)}
    caps = [o for o in pool.iter_kind(Kind.FREE_TEXT)
            if "/prop/" in o.uuid and o.uuid.rsplit("/prop/", 1)[0] in bodies]
    ref_of = {c.uuid.rsplit("/prop/", 1)[0]: c.name.split()[-1] for c in caps
              if c.uuid.endswith("/prop/reference")}

    def real(r):
        return r is not None and not r.startswith("#")

    by_part: dict[str, list] = {}
    for u, b in bodies.items():
        if real(ref_of.get(u)):
            by_part.setdefault(ref_of[u], []).append(b.bbox)
    fields_of: dict[str, list] = {}
    for c in caps:
        r = ref_of.get(c.uuid.rsplit("/prop/", 1)[0])
        if real(r):
            fields_of.setdefault(r, []).append(_band(c))

    out = []
    for c in caps:
        owner_uuid, field = c.uuid.rsplit("/prop/", 1)
        r = ref_of.get(owner_uuid)
        if not real(r) or field not in ("reference", "value"):
            continue
        B = _band(c)
        g_own = min(_gap(B, bb) for bb in by_part[r])
        near = min(((min(_gap(B, bb) for bb in bbs), f)
                    for f, bbs in by_part.items() if f != r), default=None)
        text = c.name.split("] ", 1)[-1]
        if near is not None and near[0] + _EPS < g_own:
            out.append(Misattribution(r, field, text, "nearer", near[1],
                                      round(g_own, 3), round(near[0], 3)))
            continue
        cx, cy = (B[0] + B[2]) / 2.0, (B[1] + B[3]) / 2.0
        for f, bbs in sorted(by_part.items()):
            if f == r:
                continue
            hit = None
            for bb in bbs:
                if _inside(cx, cy, bb):
                    continue
                for fb in fields_of.get(f, ()):
                    hull = (min(bb[0], fb[0]), min(bb[1], fb[1]),
                            max(bb[2], fb[2]), max(bb[3], fb[3]))
                    if not _inside(cx, cy, fb) and _inside(cx, cy, hull):
                        hit = bb
                        break
                if hit:
                    break
            if hit:
                out.append(Misattribution(r, field, text, "between", f,
                                          round(g_own, 3), round(_gap(B, hit), 3)))
                break
    return out


def misattributed_fields_in_sch(path: Path) -> list[Misattribution]:
    """:func:`misattributed_fields` of a ``.kicad_sch`` — or of a canonical
    golden (``<UUID>`` placeholders get fresh distinct uuids first, else every
    field would share one owner)."""
    import itertools
    import re
    import tempfile
    import uuid

    from .obstacle_pool_parser import build_pool_from_sch
    path = Path(path)
    txt = path.read_text()
    if "<UUID>" not in txt:
        return misattributed_fields(build_pool_from_sch(path))
    n = itertools.count(1)
    txt = re.sub(r"<UUID>", lambda _m: str(uuid.UUID(int=next(n))), txt)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "sheet.kicad_sch"
        p.write_text(txt)
        return misattributed_fields(build_pool_from_sch(p))

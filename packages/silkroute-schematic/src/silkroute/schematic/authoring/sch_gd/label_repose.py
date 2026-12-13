"""SR-2419 — re-pose a plain label whose text is printed into a part body when
SR-2409's justify flip was refused.

SR-2409 flips the justify of a label at a pin tip whose text runs back into the
part outline (``label_inside_body`` HARD), and puts the flip back when the other
side is taken — a rail glyph, another label, pin text, a foreign wire. On
solar_charger_full that left 28 labels printed into bodies (46 before the flip);
on the routine goldens timer_555_pwm's ``TIMING`` (the flip lands on the VCC
glyph's stub), lt3045's ``PGFB`` (on the ``VIN`` label) and ltm4644's
``VOUT2/3/4``. A justify-only pass cannot move them; this one can, LAST, on the
build that ships, right after the flip, under the flip pass's own rules.

For each label still inside a body the candidates are, cheapest first:

1. **turned at the pin tip** — the label stays on the tip and reads
   perpendicular to the pin (a vertical label at a horizontal pin, growing up or
   down from the tip; a horizontal one at a vertical pin), so the text leaves the
   body and the pin column alike;
2. **slid outward along the pin axis**, 1.27 mm at a time up to
   :data:`SLIDE_MAX_MM`, reading away from the body — on the pin's own wire when
   one runs that way, otherwise on a new same-net stub from the tip — and at each
   stop also turned.

A candidate must clear the sheet's obstacle pool before it is tried: the label's
scorer footprint (``wire_label._label_bbox``) may touch no body, label, rail
glyph, pin text or caption, and no wire that is not already at the tip; a new
stub may touch nothing at all but its own tip. Every candidate that passes is
then applied and the sheet is SCORED (serialized, as the flip pass scores it): a
moved label is put back when it is still inside a body or when a LETHAL, HARD or
SOFT finding the sheet did not carry before names it; the sheet keeps its moves
only when the production lex does not rise and the in-body count strictly drops.
``REPOSE_LABELS_IN_BODY = False`` reproduces the flip pass alone.
"""
from __future__ import annotations

import copy
import tempfile
from pathlib import Path

from .ir import WireSeg

#: Re-pose the in-body labels the SR-2409 flip left behind.
REPOSE_LABELS_IN_BODY = True
#: Furthest a label is slid from its pin tip (mm, in 1.27 mm steps).
SLIDE_MAX_MM = 5.08
_STEP = 1.27
_EPS = 0.05
_MAX_ROUNDS = 3
#: Scored candidates per label before it is left where it was.
_MAX_TRIES = 3
_STRUCK = "label_struck_by_own_wire"
_IN_BODY = "label_inside_body"
#: Pool kinds a candidate label footprint may not touch.
_BLOCKING = ("body", "label", "global_label", "hier_label", "power_symbol",
             "pin_text", "free_text", "dnp_callout")


def _text_dir(rot: float, justify: str) -> tuple[int, int]:
    """Unit direction the text grows in from the anchor (KiCad reads it from
    justify; ``_label_text_zone`` is the scorer's statement of the same)."""
    j = justify or "left"
    if int(rot) % 180 == 0:
        return (1, 0) if j == "left" else (-1, 0)
    return (0, -1) if j == "left" else (0, 1)


def _flipped(justify: str) -> str:
    return "" if (justify or "left") == "right" else "right"


def _candidates(lab, outward: tuple[int, int]) -> list[tuple[tuple[float, float], int, str, float]]:
    """``(anchor, rotation, justify, slide_mm)`` poses for ``lab`` in search order."""
    px, py = lab.at
    ox, oy = outward
    horizontal_pin = ox != 0
    turned = [(90, ""), (90, "right"), (270, ""), (270, "right")] if horizontal_pin \
        else [(0, ""), (0, "right"), (180, ""), (180, "right")]
    along = (int(lab.rotation) % 360, _flipped(lab.justify))
    out = [((px, py), r, j, 0.0) for r, j in turned]
    k = 1
    while k * _STEP <= SLIDE_MAX_MM + 1e-9:
        d = k * _STEP
        a = (round(px + ox * d, 4), round(py + oy * d, 4))
        out.append((a, along[0], along[1], d))
        out.extend((a, r, j, d) for r, j in turned)
        k += 1
    return out


def _overlaps(a, b, tol: float = 0.0) -> bool:
    return (a[0] < b[2] - tol and b[0] < a[2] - tol
            and a[1] < b[3] - tol and b[1] < a[3] - tol)


def _seg_box(a, b):
    return (min(a[0], b[0]) - _EPS, min(a[1], b[1]) - _EPS,
            max(a[0], b[0]) + _EPS, max(a[1], b[1]) + _EPS)


def _on_segment(p, a, b) -> bool:
    """``p`` lies on the axis-aligned segment ``a``-``b`` (closed, ±_EPS)."""
    box = _seg_box(a, b)
    return (box[0] <= p[0] <= box[2] and box[1] <= p[1] <= box[3]
            and (abs(a[0] - b[0]) <= _EPS or abs(a[1] - b[1]) <= _EPS))


def _pool_clear(pool, own_uuid: str, lab, anchor, rot: int, justify: str,
                hex_nets) -> bool:
    """The candidate's TEXT ZONE (the scorer's, SR-1535: the half of the footprint
    on the text side of the anchor) meets nothing blocking by at least the
    scorer's cosmetic threshold and no wire that is not already at the tip; and
    the path from the tip to ``anchor`` is either on the pin's own wire or free
    for a stub. The connection pad behind the anchor is not priced — it is the
    pin stub's own keepout, and at a vertical pose it lies over the pin's own
    name (the SR-192 S3 exemption)."""
    from types import SimpleNamespace

    from ..sch.boundary_score_api import _label_text_zone
    from ..sch.obstacle_pool import Kind
    from .layer1_geometry.wire_label import _label_bbox
    bb = _label_bbox(lab.net, anchor, rot, justify, hex_nets)
    zone = _label_text_zone(SimpleNamespace(bbox=bb, anchor=anchor, rotation_deg=rot,
                                            justify=justify or "left"))
    tip = tuple(lab.at)
    at_tip = {w.uuid: w for w in pool.iter_kind(Kind.WIRE_SEGMENT)
              if _overlaps(_seg_box(tip, tip), w.bbox)}
    if _zone_blocked(pool, own_uuid, zone, at_tip):
        return False
    if anchor == tip:
        return True
    ends = {u: ((w.bbox[0], w.bbox[1]), (w.bbox[2], w.bbox[3])) for u, w in at_tip.items()}
    if any(_on_segment(anchor, a, b) for a, b in ends.values()):
        return True            # slid along the pin's own wire: no stub needed
    return not _stub_blocked(pool, own_uuid, tip, anchor, ends)


def _zone_blocked(pool, own_uuid: str, zone, at_tip: dict) -> bool:
    """A blocking obstacle under the text zone by the cosmetic threshold, or a
    wire not at the tip under it at all (a foreign run under the glyphs is the
    SR-2177 class)."""
    from ..sch.boundary_score import DEFAULT_COSMETIC_AREA_THRESHOLD_MM2 as _GRAZE
    from ..sch.boundary_score_model import _overlap_area
    from ..sch.obstacle_pool import Kind
    for ob in pool.iter_obstacles():
        if ob.uuid == own_uuid:
            continue
        if ob.kind.value in _BLOCKING and _overlap_area(zone, ob.bbox) >= _GRAZE:
            return True
        if (ob.kind is Kind.WIRE_SEGMENT and ob.uuid not in at_tip
                and _overlap_area(zone, ob.bbox) > 0.0):
            return True
    return False


def _stub_blocked(pool, own_uuid: str, tip, anchor, ends: dict) -> bool:
    """A new stub ``tip``-``anchor`` would touch something other than its own
    tip (the pin tip / stub / pin text there) and the wires already at the tip.

    The pin's own text counts as "there": its pool box is padded 0.63 mm past
    the tip, so without the exemption every new stub off a pin that carries a
    name or number — every IC pin — started inside it and was refused, and the
    slide only ever ran on a passive's pin or along a wire already drawn."""
    from ..sch.obstacle_pool import Kind
    stub = _seg_box(tip, anchor)
    here = _seg_box(tip, tip)
    for ob in pool.iter_obstacles():
        if ob.uuid == own_uuid or ob.kind is Kind.SUBSYSTEM_REGION:
            continue
        if (ob.kind in (Kind.PIN_TIP, Kind.PIN_STUB, Kind.PIN_TEXT)
                and _overlaps(here, ob.bbox, -_EPS)):
            continue
        if ob.kind is Kind.WIRE_SEGMENT and ob.uuid in ends:
            continue
        if _overlaps(stub, ob.bbox):
            return True
    return False


class _Moves:
    """The re-pose state of one sheet: per label its untried candidates, the
    pose it started from, the stub it was given, and how many candidates the
    scorer has seen."""

    def __init__(self, geometry, pool, body0: dict, uuid_at: dict, hex_nets):
        self.geometry, self.pool, self.uuid_at, self.hex_nets = geometry, pool, uuid_at, hex_nets
        self.snapshot: dict[int, tuple] = {}
        self.stubs: dict[int, WireSeg] = {}
        self.pending: dict[int, list] = {}
        self.tries: dict[int, int] = {}
        self.moved: set[int] = set()
        for i in sorted(body0):
            lab = geometry.labels[i]
            tx, ty = _text_dir(lab.rotation, lab.justify)
            self.pending[i] = _candidates(lab, (-tx, -ty))
            self.snapshot[i] = (lab.at, lab.rotation, lab.justify)
            self.tries[i] = 0

    def apply_next(self, i: int) -> bool:
        """Pose label ``i`` at its next pool-clear candidate; False when none is left."""
        lab = self.geometry.labels[i]
        tip = tuple(self.snapshot[i][0])
        while self.pending[i] and self.tries[i] < _MAX_TRIES:
            anchor, rot, justify, slide = self.pending[i].pop(0)
            if not _pool_clear(self.pool, self.uuid_at[i], lab, anchor, rot, justify,
                               self.hex_nets):
                continue
            if slide > 0.0 and not any(
                    _on_segment(anchor, w.a, w.b) and _on_segment(tip, w.a, w.b)
                    for w in self.geometry.wires):
                self.stubs[i] = WireSeg(a=tip, b=anchor, net=lab.net)
                self.geometry.wires.append(self.stubs[i])
            lab.at, lab.rotation, lab.justify = anchor, float(rot), justify
            self.tries[i] += 1
            self.moved.add(i)
            return True
        return False

    def undo(self, i: int) -> None:
        lab = self.geometry.labels[i]
        lab.at, lab.rotation, lab.justify = self.snapshot[i]
        stub = self.stubs.pop(i, None)
        if stub is not None and stub in self.geometry.wires:
            self.geometry.wires.remove(stub)
        self.moved.discard(i)

    def undo_all(self) -> None:
        for i in list(self.moved):
            self.undo(i)


class _Scorer:
    """Serialize-and-score the build as the flip pass does (private copy, A4,
    page centring OFF so a pool read from the file shares the geometry's frame —
    the final emit's centring moves solar_charger_full by (-91, +6) mm, and a
    pool read from the centred file cleared every candidate by accident)."""

    def __init__(self, geometry, parts, catalog, circuit, driven_power_nets):
        self.geometry, self.parts, self.catalog = geometry, parts, catalog
        self.circuit, self.driven = circuit, driven_power_nets

    def score(self, with_pool: bool = False):
        from ..sch.boundary_score import score_schematic
        from ..sch.obstacle_pool_parser import build_pool_from_sch
        from .serialize import serialize_to_file
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "repose.kicad_sch"
            serialize_to_file(copy.deepcopy(self.geometry), self.parts, self.catalog, p,
                              paper="A4", driven_power_nets=self.driven, center_on_page=False)
            sc = score_schematic(p, spec=self.circuit, detect_label_struck_by_own_wire=True)
            return (sc, build_pool_from_sch(p)) if with_pool else sc

    @staticmethod
    def findings(sc) -> set:
        from ..sch.boundary_score import Tier
        return {(v.kind.value, frozenset(v.items)) for v in sc.all()
                if v.kind.value != _STRUCK
                and v.tier in (Tier.LETHAL, Tier.HARD, Tier.SOFT)}

    @staticmethod
    def prod_lex(sc) -> tuple:
        lethal, hard, soft, cosmetic = sc.lex_tuple()
        n = sum(1 for v in sc.all() if v.kind.value == _STRUCK)
        return (lethal, hard - n, soft, cosmetic)


def _verify(mv: _Moves, scorer: _Scorer, findings0: set, uuid_of: dict):
    """Score the moves, put back (and re-try) every moved label a score still
    finds in a body or names in a new finding, up to _MAX_ROUNDS. Returns the
    score of the sheet as it stands, or None when nothing moved survives."""
    from .struck_label_flip import _in_body_areas

    def _faulted(sc) -> set:
        bad = set(_in_body_areas(sc, uuid_of)) & mv.moved
        for _kind, items in scorer.findings(sc) - findings0:
            bad |= {uuid_of[u] for u in items if u in uuid_of} & mv.moved
        return bad

    sc = None
    for _ in range(_MAX_ROUNDS):
        sc = scorer.score()
        bad = _faulted(sc)
        if not bad:
            return sc
        for i in sorted(bad):
            mv.undo(i)
            mv.apply_next(i)
        sc = None
        if not mv.moved:
            return None
    # The last round's moves are unverified: fault them once more, no re-try.
    sc = scorer.score()
    for i in sorted(_faulted(sc)):
        mv.undo(i)
        sc = None
    if sc is None and mv.moved:
        sc = scorer.score()
    return sc


def repose_in_body_labels(geometry, parts, catalog, circuit,
                          driven_power_nets=frozenset(), diag=None) -> list[str]:
    """Move every plain label a HARD ``label_inside_body`` still names (after the
    flip pass) to the first pool-clear candidate, keeping each move under the
    rules in the module docstring. Mutates ``geometry.labels`` (``at``,
    ``rotation``, ``justify``) and appends same-net stubs to ``geometry.wires``.
    Returns the nets of the kept moves."""
    from ..sch.uuids import deterministic_uuid
    from .struck_label_flip import _in_body_areas

    if not REPOSE_LABELS_IN_BODY or not geometry.labels:
        return []
    uuid_of = {deterministic_uuid(f"label/{i}/{lab.net}"): i
               for i, lab in enumerate(geometry.labels)}
    scorer = _Scorer(geometry, parts, catalog, circuit, driven_power_nets)
    try:
        before, pool = scorer.score(with_pool=True)
    except Exception:
        return []
    body0 = _in_body_areas(before, uuid_of)
    if not body0:
        return []
    prod0, findings0, n0 = scorer.prod_lex(before), scorer.findings(before), len(body0)
    mv = _Moves(geometry, pool, body0, {i: u for u, i in uuid_of.items()},
                getattr(geometry, "hex_label_nets", frozenset()))
    for i in sorted(body0):
        mv.apply_next(i)
    try:
        sc = _verify(mv, scorer, findings0, uuid_of) if mv.moved else None
    except Exception:
        sc = None
    if sc is None or not (scorer.prod_lex(sc) <= prod0
                          and len(_in_body_areas(sc, uuid_of)) < n0):
        mv.undo_all()
        return []
    nets = sorted(geometry.labels[i].net for i in mv.moved)
    if diag is not None:
        diag.record(component="label_repose", subject="(sheet)", decision="moved",
                    rule=_IN_BODY,
                    rationale=f"{len(mv.moved)} of {n0} label(s) printed into a "
                              f"body re-posed clear ({len(mv.stubs)} stub(s)): {nets}")
    return nets

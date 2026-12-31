"""#438 — lengthen the stub of a rail glyph that takes a struck label's outward
text slot, so that label can read outward; LAST, on the build that ships.

The SR-2209 flip (:mod:`struck_label_flip`) turns a label whose text runs back
along its own pin line to read outward, and puts the flip back when it lands
on something. On the 101 routine goldens 42 struck labels were left, and 27 of
them were put back for one reason: a rail glyph hanging off the NEXT pin's stub.
An IC pin's GND is stubbed 2.54 mm out from its tip and drops its triangle
down, into the row below, exactly where that row's pin label reads when it
reads outward (tps65263's U1: VOUT2, LX2, VIN and LX3 each sit under the GND
of the pin above). The placer could not see it: when it ran, the neighbour's
label still read inward, so the slot looked free.

**Which glyphs.** A rail glyph whose emitted footprint enters the text zone a
struck plain label would have if flipped (``_label_text_zone``, the scorer's
own text side of the anchor). Its stub must be straight, from its pin tip along
the pin's outward axis, and it may not carry a de-stacked PWR_FLAG.

**The move.** The glyph slides further out along its own stub axis, to the next
of the placer's stub tiers (``_PWR_STUBS_MM``, up to 10.16 mm) whose footprint
clears that text zone and every blocking obstacle of the shipped sheet (bodies,
labels, other glyphs, pin text), with no foreign wire under it or under the
stub it adds. The struck label is flipped with it. Orientation and net are
unchanged; only ``sym_at`` and ``stub`` move.

**Keep rule** — the SR-2209 flip's own rule, applied per move: the label is no
longer struck, no LETHAL / HARD / SOFT finding is new or harder on the sheet,
the production lex (struck findings out) is no worse, and the struck count
drops. Otherwise the glyph and the label are both put back.

**Polish, not a ranking input.** The selection reads each candidate's SHIPPED
sheet (``ship_guard.shipped_diag_lex``, ``open_lanes.shipped``). Seen there,
the pass made two other candidates score cleaner than the recorded picks and
moved them: lt3045 off its SR-3441 side-comb pose onto ``lane_arbiter`` (two
GND glyphs stacked), tps61088 onto a pose with long loop wires — both read
worse by eye while the lex said better. Those two readers run inside
:func:`candidate_frame`, where this pass is off, so it polishes the pick the
selection made instead of choosing it. One question is asked with the pass on
(#1125): before the last guard ships a pick it refused, whether the replacements
it vetoed would really ship worse (``ship_finish.second_look``).

``CLEAR_GLYPHS_FOR_FLIP = False`` restores the previous ship step. A sheet with
no struck label costs one score; one with candidates costs one more per tried
move, up to the ``glyph_clear_for_flip`` bound in :mod:`work_bound`.
"""
from __future__ import annotations

import copy
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

from . import work_bound
from .label_repose import _BLOCKING, _EPS, _overlaps, _seg_box

#: Master switch. False ⇒ the ship step as it was before #438.
CLEAR_GLYPHS_FOR_FLIP = True
#: Scored stub tiers per label before it is left struck.
_TIERS_PER_LABEL = 2
_STRUCK = "label_struck_by_own_wire"
_IN_CANDIDATE_FRAME: ContextVar[bool] = ContextVar("glyph_clear_candidate", default=False)


@contextmanager
def candidate_frame() -> Iterator[None]:
    """Ship step without this pass: for the selection's reads of a candidate's
    shipped sheet, so the pass never re-ranks the candidates (module docstring)."""
    token = _IN_CANDIDATE_FRAME.set(True)
    try:
        yield
    finally:
        _IN_CANDIDATE_FRAME.reset(token)


def _toggled(justify: str) -> str:
    return "" if (justify or "left") == "right" else "right"


class _Sheet:
    """Serialize a private copy (A4, page centring off so the pool shares the
    IR's frame) and score it the way the SR-2209 flip does."""

    def __init__(self, geometry, parts, catalog, circuit, driven):
        from ..sch.uuids import deterministic_uuid
        self.geometry, self.parts, self.catalog = geometry, parts, catalog
        self.circuit, self.driven = circuit, driven
        self.label_uuid = {i: deterministic_uuid(f"label/{i}/{lab.net}")
                           for i, lab in enumerate(geometry.labels)}
        self.label_index = {u: i for i, u in self.label_uuid.items()}
        self.glyph_index = {deterministic_uuid(f"pwr/{j}/{ps.net}"): j
                            for j, ps in enumerate(geometry.power_symbols)}

    def read(self) -> SimpleNamespace:
        from ..sch.boundary_score import Tier, score_schematic
        from ..sch.obstacle_pool_parser import build_pool_from_sch
        from .serialize import serialize_to_file
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "glyph_clear.kicad_sch"
            serialize_to_file(copy.deepcopy(self.geometry), self.parts, self.catalog, p,
                              paper="A4", driven_power_nets=self.driven,
                              center_on_page=False)
            sc = score_schematic(p, spec=self.circuit, detect_label_struck_by_own_wire=True)
            pool = build_pool_from_sch(p)
        struck: set[int] = set()
        findings: dict = {}
        for v in sc.all():
            if v.kind.value == _STRUCK:
                if v.items and v.items[0] in self.label_index:
                    struck.add(self.label_index[v.items[0]])
            elif v.tier in (Tier.LETHAL, Tier.HARD, Tier.SOFT):
                key = (v.kind.value, frozenset(v.items))
                findings[key] = min(int(v.tier), findings.get(key, int(v.tier)))
        lethal, hard, soft, cosmetic = sc.lex_tuple()
        n = sum(1 for v in sc.all() if v.kind.value == _STRUCK)
        return SimpleNamespace(struck=struck, findings=findings, pool=pool,
                               prod=(lethal, hard - n, soft, cosmetic), n=n)


def _flipped_zone(lab, hex_nets):
    """The text zone of plain label ``lab`` with its justify toggled (None for a
    port, a hex label or a vertical label)."""
    if getattr(lab, "is_port", False) or lab.net in hex_nets or round(lab.rotation) % 180:
        return None
    from .label_uncross import _text_zone
    return _text_zone(lab, tuple(lab.at), int(lab.rotation), _toggled(lab.justify), hex_nets)


def _first_leg(ps):
    """Length (mm) of the first leg of a glyph's stub, when that leg runs from its
    pin tip straight out along the pin's outward axis and is followed by at most
    one lateral leg (the placer's ``[pin, sym]`` or ``[pin, corner, sym]``), with no
    PWR_FLAG riding it and no library override; None otherwise."""
    if (ps.sym_at is None or len(ps.stub) not in (2, 3)
            or getattr(ps, "flag_at", None) is not None or getattr(ps, "lib", None) is not None):
        return None
    ox, oy = ps.outward
    if abs(ox) + abs(oy) != 1 or not _same(ps.stub[0], ps.at) or not _same(ps.stub[-1], ps.sym_at):
        return None
    dx, dy = ps.stub[1][0] - ps.at[0], ps.stub[1][1] - ps.at[1]
    length = dx * ox + dy * oy
    if length <= _EPS or abs(dx * oy - dy * ox) > _EPS:
        return None
    return length


def _same(p, q) -> bool:
    return abs(p[0] - q[0]) <= _EPS and abs(p[1] - q[1]) <= _EPS


def _shift(box, d):
    return (box[0] + d[0], box[1] + d[1], box[2] + d[0], box[3] + d[1])


def _tiers(sheet, pool, j: int, glyph_uuid: str, zone):
    """``[(sym_at, stub)]``: glyph ``j`` moved out along its pin's axis to each
    longer stub tier (its first leg lengthened, any lateral leg carried along)
    whose footprint clears ``zone`` and the pool, nearest first."""
    from ..sch.obstacle_pool import Kind
    from .serialize_glyphs import _PWR_STUBS_MM
    ps = sheet.geometry.power_symbols[j]
    length = _first_leg(ps)
    ob = next((o for o in pool.iter_kind(Kind.POWER_SYMBOL) if o.uuid == glyph_uuid), None)
    if length is None or ob is None or not _same(ob.anchor, ps.sym_at):
        return []                       # the emitter put the glyph elsewhere
    ox, oy = ps.outward
    out = []
    for stub in _PWR_STUBS_MM:
        if stub <= length + _EPS:
            continue
        d = ((stub - length) * ox, (stub - length) * oy)
        path = [ps.at] + [(p[0] + d[0], p[1] + d[1]) for p in ps.stub[1:]]
        runs = [_seg_box(a, b) for a, b in pairwise(path)]
        box = _shift(ob.bbox, d)
        if (_overlaps(box, zone) or any(_overlaps(r, zone) for r in runs)
                or _blocked(pool, box, runs, ps, glyph_uuid)):
            continue
        out.append((path[-1], path))
    return out


def _blocked(pool, box, runs, ps, own: str) -> bool:
    """A blocking obstacle (a same-net label excepted) under the moved footprint
    ``box`` or a leg of the moved stub ``runs``, or any wire there but a piece of
    the glyph's own stub."""
    from ..sch.obstacle_pool import Kind
    legs = [_seg_box(a, b) for a, b in pairwise(ps.stub)]
    for o in pool.iter_obstacles():
        # A leg only touching an obstacle's edge (a glyph sitting on the stub's
        # row) is not a crossing.
        if o.uuid == own or not (_overlaps(box, o.bbox)
                                 or any(_overlaps(r, o.bbox, 2 * _EPS) for r in runs)):
            continue
        if o.kind is Kind.WIRE_SEGMENT:
            if not any(_inside(o.bbox, leg) for leg in legs):
                return True             # not a piece of its own stub
        elif o.kind.value in _BLOCKING and not (
                (o.kind is Kind.LABEL and o.name == ps.net)       # its own net's label
                or (o.kind is Kind.PIN_TEXT and _inside(_seg_box(ps.at, ps.at), o.bbox))):
            return True                 # (the text of its own pin starts at the tip)
    return False


def _inside(a, b) -> bool:
    return (b[0] - _EPS <= a[0] and a[2] <= b[2] + _EPS
            and b[1] - _EPS <= a[1] and a[3] <= b[3] + _EPS)


def _kept(new, old, i: int) -> bool:
    """The SR-2209 flip's keep rule for one move."""
    return (i not in new.struck
            and not any(t < old.findings.get(k, 99) for k, t in new.findings.items())
            and new.prod <= old.prod and new.n < old.n)


@work_bound.stage("glyph_clear_for_flip")
def clear_glyphs_for_flips(geometry, parts, catalog, circuit,
                           driven_power_nets=frozenset(), diag=None) -> list[str]:
    """Move every rail glyph that blocks a struck label's outward flip to its first
    longer stub kept under the module's rule, flipping the label with it. Mutates
    ``geometry.power_symbols[j]`` (``sym_at``, ``stub``) and
    ``geometry.labels[i].justify``. Returns the nets of the labels flipped."""
    if (not CLEAR_GLYPHS_FOR_FLIP or _IN_CANDIDATE_FRAME.get()
            or not geometry.labels or not geometry.power_symbols):
        return []
    sheet = _Sheet(geometry, parts, catalog, circuit, driven_power_nets)
    try:
        best = sheet.read()
    except Exception:
        return []
    from ..sch.obstacle_pool import Kind
    hexn = getattr(geometry, "hex_label_nets", frozenset())
    flipped: list[str] = []
    for i in sorted(best.struck):
        lab = geometry.labels[i]
        zone = _flipped_zone(lab, hexn)
        if zone is None:
            continue
        blockers = [o.uuid for o in best.pool.iter_kind(Kind.POWER_SYMBOL)
                    if o.uuid in sheet.glyph_index and _overlaps(zone, o.bbox)]
        if len(blockers) != 1:
            continue                    # nothing to move, or more than one glyph
        j = sheet.glyph_index[blockers[0]]
        ps = geometry.power_symbols[j]
        snapshot = (ps.sym_at, list(ps.stub), lab.justify)
        for new_at, stub in _tiers(sheet, best.pool, j, blockers[0], zone)[:_TIERS_PER_LABEL]:
            if not work_bound.take("glyph_clear_for_flip"):
                break
            ps.sym_at, ps.stub, lab.justify = new_at, stub, _toggled(snapshot[2])
            try:
                new = sheet.read()
            except Exception:
                new = None
            if new is not None and _kept(new, best, i):
                if diag is not None:
                    diag.record(component="glyph_clear_for_flip", subject=lab.net,
                                decision="moved", rule=_STRUCK,
                                rationale=f"{ps.net} glyph {snapshot[0]} → {new_at} "
                                          f"so {lab.net} at {tuple(lab.at)} reads outward")
                best = new
                flipped.append(lab.net)
                break
            ps.sym_at, ps.stub, lab.justify = snapshot
    return sorted(flipped)

"""#26 — move a global flag that is printed into a part body, on the file that ships.

The two passes that take a label out of a part (``struck_label_flip``, then
``label_repose``) run on the solved geometry, while every label is still plain.
``one_global_label`` turns one label per net into a ``global_label`` afterwards, on
the written file, and it changes only a label's KIND (SR-2753 also turns one on a pin
tip): a flag that lands in a body stays there. On solar_charger_full ``sheet_p1``
6 of the 10 ``label_inside_body`` HARDs were such flags: two had a clear place within
4 mm of their pin (R30's, D4's), the other four sit in crowded IC pin columns where a
flag of that length fits nowhere near the pin, and stay.

This pass runs after every change of kind, on the same file, and only for a global
label a HARD ``label_inside_body`` names in either lens.

**Candidates**, nearest first, each in the four poses the emitter writes, the one that
reads along the pin's outward axis first:

1. the flag's own anchor;
2. points and corners of the wire the flag is already on, up to :data:`REACH_MM` away;
3. on a pin tip no wire leaves: the end of a new wire from the tip, straight out
   and then at most one turn to the side, in 1.27 mm steps, each leg up to
   ``label_repose.SLIDE_MAX_MM``. Places with :data:`ROOM_MM` of air around the
   outline come before the ones that only just fit.

A flag that names a wire's free end keeps its anchor (moving it would leave the end
dangling). A candidate whose text meets a body, a label, a rail glyph, pin text, a
caption or any wire — its own net's included, the scorer does not price a flag drawn
back along its own conductor — is not scored.

**Keep rule**, per flag (the SR-2209 / #438 one, in both lenses): the flag is in no
body, no LETHAL / HARD / SOFT finding is new or harder in either lens, and neither
lens's lex rises. Then KiCad is asked for the sheet's netlist: every net keeps its
name and its pins, or the candidate is dropped. A netlist kicad-cli cannot produce
keeps nothing. A flag with no such pose is left exactly where it was.

**Polish, not a ranking input.** The pass is not part of the writer ``trunk_destrike``
scores through (``gd_bridge._ship_writer``) nor of any selection frame, so it cannot
steer which layout ships. ``CLEAR_FLAGS_OFF_BODIES = False`` restores the sheet as
the promotion left it. A sheet with no global label is not scored; one with no flag
in a body costs one score per lens.
"""
from __future__ import annotations

import math
import re
import tempfile
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

from ..sch_gd import work_bound
from ..sch_gd.label_repose import SLIDE_MAX_MM, _overlaps, _stub_blocked, _zone_blocked
from .emit import emit_global_label, emit_wire_segment
from .one_global_label import (
    _DOWN,
    _EPS,
    _LEFT,
    _RIGHT,
    _UP,
    _WIRE,
    _emit_shift,
    _flag_bbox,
    _net_wires,
    _netlist,
    _on_segment,
    _pin_tips,
    _reads,
    _run_points,
    _unescape,
)
from .promoted_glyph_repromote import _GLOBAL
from .uuids import deterministic_uuid

#: Master switch. False ⇒ the flags stay where the promotion left them.
CLEAR_FLAGS_OFF_BODIES = True
#: Furthest a flag moves along the wire it is on (mm).
REACH_MM = 12.7
#: Air (mm) around a flag on a new wire that puts its place ahead of a tighter one.
ROOM_MM = 0.5
#: Candidates scored per flag and round before it is left where it is.
_MAX_TRIES = 4
#: A flag that cleared may have been what blocked an earlier one.
_ROUNDS = 2
_STEP = 1.27
_KIND = "label_inside_body"
_POSES = (_RIGHT, _LEFT, _UP, _DOWN)
_AT = r"\(at ([-\d.]+) ([-\d.]+) (-?\d+)\)"


def _same(p, q) -> bool:
    return abs(p[0] - q[0]) < _EPS and abs(p[1] - q[1]) < _EPS


def _flags(text: str) -> dict[str, SimpleNamespace]:
    """``{uuid: flag}`` of every global label in the emitter's form, in file order."""
    out = {}
    for m in _GLOBAL.finditer(text):
        at = re.search(_AT, m[0])
        if at is not None:
            out[m[3]] = SimpleNamespace(
                uuid=m[3], net=_unescape(m[1]), shape=m[2], block=m[0],
                at=(float(at[1]), float(at[2])))
    return out


class _Reader:
    """Scores a sheet in both lenses and reads KiCad's nets off it."""

    def __init__(self, sch_path: Path, scratch: Path):
        from ...schematic_inspect import _lens_kwargs
        self.scratch, self.netlist_path = scratch, scratch.with_name("nl_" + sch_path.name)
        eyeball, production = (
            _lens_kwargs(ln, detect_net_merge=True, detect_annotation_stack=False)
            for ln in ("eyeball", "production"))
        # As the corpus floors read a finished sheet (SR-2840): a new stub ending on
        # its own pin's tip is not "over" that pin's name.
        self.lenses = (eyeball, {**production, "own_pin_tip_ends_clear_of_name": True})

    def read(self, text: str) -> SimpleNamespace:
        """``findings`` is ``{(lens, kind, items): worst tier}`` (LETHAL is 0), ``lex``
        one tuple per lens and ``in_body`` every item a HARD in-body finding names."""
        from .boundary_score import Tier, score_schematic
        self.scratch.write_text(text)
        findings, lexes, in_body = {}, [], set()
        for i, kw in enumerate(self.lenses):
            sc = score_schematic(self.scratch, **kw)
            lexes.append(sc.lex_tuple())
            for v in sc.all():
                if v.tier not in (Tier.LETHAL, Tier.HARD, Tier.SOFT):
                    continue
                key = (i, v.kind.value, frozenset(v.items))
                findings[key] = min(int(v.tier), findings.get(key, int(v.tier)))
                if v.kind.value == _KIND and v.tier is Tier.HARD:
                    in_body |= set(v.items)
        return SimpleNamespace(findings=findings, lex=tuple(lexes), in_body=in_body)

    def nets(self, text: str) -> frozenset | None:
        """KiCad's nets of ``text``: name and pins of each (None: no answer)."""
        self.netlist_path.write_text(text)
        root = _netlist(self.netlist_path)
        if root is None:
            return None
        return frozenset(
            (net.get("name"), frozenset((str(n.get("ref")), str(n.get("pin")))
                                        for n in net.iter("node")))
            for net in root.iter("net"))


def _kept(new, old, uuid: str) -> bool:
    """The keep rule of the module docstring, short of the netlist."""
    return (uuid not in new.in_body
            and not any(t < old.findings.get(k, 99) for k, t in new.findings.items())
            and all(n <= o for n, o in zip(new.lex, old.lex, strict=True)))


def _wires(text: str) -> list[tuple]:
    return [((float(m[1]), float(m[2])), (float(m[3]), float(m[4])))
            for m in _WIRE.finditer(text)]


def _leaders(tip) -> list[tuple]:
    """``(end, points)`` of each new wire off the pin tip ``(x, y, ox, oy)``: out along
    the pin, then at most one turn to the side. ``points`` runs from the tip to the
    end; shortest first, of equals the straight one."""
    x, y, ox, oy = tip
    steps = range(int(SLIDE_MAX_MM / _STEP + _EPS) + 1)
    out = []
    for k in steps:
        corner = (round(x + ox * k * _STEP, 4), round(y + oy * k * _STEP, 4))
        for j in (n * sign for n in steps for sign in ((1, -1) if n else (1,))):
            end = (round(corner[0] + oy * j * _STEP, 4), round(corner[1] + ox * j * _STEP, 4))
            path = [(x, y)] + [corner] * (k > 0) + [end] * (j != 0)
            if len(path) > 1:
                out.append((k + abs(j), abs(j), end, path))
    return [(end, path) for _, _, end, path in sorted(out, key=lambda c: c[:2])]


def _anchors(text: str, flag, tips: list) -> list[tuple]:
    """``(point, new_wire)`` places for ``flag``, nearest first (docstring 1-3);
    ``new_wire`` is the points of the wire it needs, ``[]`` for none."""
    at = flag.at
    on = [w for w in _wires(text) if _on_segment(at, *w)]
    tip = next((t for t in tips if _same(t, at)), None)
    out = [(at, [])]
    if not on:
        return out + (_leaders((*at, *tip[2:])) if tip is not None else [])
    ends = sum(_same(at, e) for w in on for e in w)
    if tip is None and len(on) == 1 and ends == 1:
        return out                                  # it names the wire's free end
    own, foreign = _net_wires(text, [e for w in on for e in w])
    corners = [e for w in own for e in w if not any(_on_segment(e, *f) for f in foreign)]
    points = {(round(x, 4), round(y, 4))
              for x, y in corners + _run_points(own, foreign, [at])}
    near = sorted((round(math.dist(p, at), 4), p) for p in points if not _same(p, at))
    return out + [(p, []) for d, p in near if d <= REACH_MM]


def _back_along(p, reads, wires) -> bool:
    """One of ``wires`` leaves ``p`` the way a flag there would read."""
    return any(_on_segment(p, a, b)
               and any((e[0] - p[0]) * reads[0] + (e[1] - p[1]) * reads[1] > _EPS for e in (a, b))
               for a, b in wires)


def _clear(pool, flag, p, pose, stub: list, wires: list, tip,
           room: float = 0.0) -> bool:
    """The flag's outline at ``p`` in ``pose`` meets nothing on the sheet, and the new
    wire to it (``stub``) nothing but the pin it starts on (``tip``, None off a pin).
    ``room``: with that much air around the outline.

    On its own pin's tip a flag never reads back up the pin, and the pin's text is not
    in its way: that text's box is padded 0.63 mm past the tip, over no ink. Nor is a
    body whose box reaches the tip in the new wire's: an LED's arrows widen that box
    past the cathode's tip (the scorer reads the wire against it all the same)."""
    from .boundary_score_api import _label_text_zone
    from .obstacle_pool import Kind
    reads = _reads(*pose)
    legs = list(pairwise(stub))
    if _back_along(p, reads, wires + legs):
        return False
    on_tip = tip is not None and _same(tip, p)
    if on_tip and reads[0] * tip[2] + reads[1] * tip[3] < -_EPS:
        return False
    zone = _label_text_zone(SimpleNamespace(
        bbox=_flag_bbox(flag.net, *p, *pose), anchor=p, rotation_deg=pose[0], justify=pose[1]))
    zone = (zone[0] - room, zone[1] - room, zone[2] + room, zone[3] + room)
    here = {w.uuid: w for w in pool.iter_kind(Kind.WIRE_SEGMENT)
            if _overlaps((*p, *p), w.bbox, -_EPS)}
    others = SimpleNamespace(iter_obstacles=lambda: (
        o for o in pool.iter_obstacles()
        if not (on_tip and o.kind is Kind.PIN_TEXT and _overlaps((*p, *p), o.bbox, -_EPS))))
    if _zone_blocked(others, flag.uuid, zone, here):
        return False
    off_part = SimpleNamespace(iter_obstacles=lambda: (
        o for o in pool.iter_obstacles()
        if not (o.kind is Kind.BODY and _overlaps((*flag.at, *flag.at), o.bbox))))
    return not any(_stub_blocked(off_part, flag.uuid, a, b, {}) for a, b in legs)


def _posed(text: str, flag, p, pose, stub: list) -> str:
    """``text`` with ``flag`` at ``p`` in ``pose``, and the new wire ``stub`` to it."""
    block = emit_global_label(flag.net, p, flag.uuid, shape=flag.shape,
                              rotation_deg=pose[0], justify=pose[1]) + "\n"
    for i, (a, b) in enumerate(pairwise(stub)):
        block += emit_wire_segment(a, b, deterministic_uuid(
            f"flag_body_clear/{flag.uuid}/{i}")) + "\n"
    return text.replace(flag.block, block, 1)


def _variants(text: str, flag, tips: list, pool) -> list[tuple]:
    """``(text, point, stub)`` of every candidate that meets nothing, in search order."""
    wires = _wires(text)
    tip = next((t for t in tips if _same(t, flag.at)), None)
    outward = tip[2:] if tip is not None else (0, 0)

    def along(pose) -> float:                       # outward, then sideways, then back
        r = _reads(*pose)
        return -(r[0] * outward[0] + r[1] * outward[1])
    poses = sorted(_POSES, key=along)
    places = [(p, stub, pose) for p, stub in _anchors(text, flag, tips) for pose in poses
              if _clear(pool, flag, p, pose, stub, wires, tip)]
    places.sort(key=lambda c: bool(c[1]) and 1 + (          # stable: nearest first in each
        not _clear(pool, flag, c[0], c[2], c[1], wires, tip, ROOM_MM)))
    return [(_posed(text, flag, p, pose, stub), p, stub) for p, stub, pose in places]


@work_bound.stage("flag_body_clear")
def clear_flags_off_bodies(sch_path: Path | str, *, circuit=None, parts=None,
                           catalog=None) -> dict | None:
    """Move every global label of ``sch_path`` that is printed into a part body to its
    nearest clear pose, under the module's keep rule. ``circuit`` / ``parts`` /
    ``catalog`` are the solve's own (where the pins are).

    ``None`` when no flag is in a body; else ``{moved, left, lex_before, lex_after}``:
    ``moved`` is ``[{net, was, at, wire}]`` (``wire``: the points of the new wire, if
    any), ``left`` the nets whose flag has no clear pose, and the lexes are
    ``[eyeball, production]``."""
    from .obstacle_pool_parser import build_pool_from_sch
    sch_path = Path(sch_path)
    text = sch_path.read_text()
    if not CLEAR_FLAGS_OFF_BODIES or not _flags(text):
        return None
    by_name = {n.name: n for n in getattr(circuit, "nets", ())}
    moved: list[dict] = []
    nets = None
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_flagclear_") as td:
        reader = _Reader(sch_path, Path(td) / sch_path.name)
        first = cur = reader.read(text)
        if not first.in_body & set(_flags(text)):
            return None
        shift = _emit_shift(sch_path, parts) if parts else (0.0, 0.0)
        for _ in range(_ROUNDS):
            was = text
            for uuid in [u for u in _flags(text) if u in cur.in_body]:
                flag = _flags(text)[uuid]
                net = by_name.get(flag.net)
                tips = _pin_tips(net, parts, catalog, shift) if net is not None and parts else []
                reader.scratch.write_text(text)
                pool = build_pool_from_sch(reader.scratch)
                for variant, p, stub in _variants(text, flag, tips, pool)[:_MAX_TRIES]:
                    if not work_bound.take("flag_body_clear"):
                        break
                    new = reader.read(variant)
                    if not _kept(new, cur, uuid):
                        continue
                    nets = nets or reader.nets(text)
                    if nets is None or reader.nets(variant) != nets:
                        continue
                    text, cur = variant, new
                    moved.append({"net": flag.net, "was": list(flag.at), "at": list(p),
                                  "wire": [list(q) for q in stub]})
                    break
            if text == was:
                break
        left = sorted(f.net for u, f in _flags(text).items() if u in cur.in_body)
    if moved:
        sch_path.write_text(text)
    return {"moved": moved, "left": left, "lex_before": [list(x) for x in first.lex],
            "lex_after": [list(x) for x in cur.lex]}

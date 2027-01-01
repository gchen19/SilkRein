"""SR-2550 — can this area array be escaped at the board's rules, and how?

Arithmetic, before any router runs. For every area-array part (the detection
is :func:`board_craft.array_geometry`, the one ``report_board_craft`` uses) and
for every net class a ball of it is in, three escape methods are checked
against the rules KiCad's DRC will apply:

* ``dogbone`` — a through via at the centre of a four-ball cell, ``pitch/√2``
  from each ball centre. Copper: ``d − pad/2 − via/2 >= clearance``. Hole:
  ``d − pad/2 − drill/2 >= via_hole_clearance``.
* ``via_in_pad`` — the via on the ball. Hole to the next ball:
  ``pitch − pad/2 − drill/2 >= via_hole_clearance``; via copper past the land
  (only when the via is larger than the land) against the clearance. Whether
  the fab may be asked for it is ``FabProfile.supports_via_in_pad``.
* ``channel`` — tracks between two adjacent balls on the part's own layer:
  ``n·track + (n+1)·clearance <= pitch − pad``.

and a rows-to-layers estimate from the tracks per channel.

The hole checked against a ball is a VIA's, so the hole rule is ``via_hole_clearance``
(SR-2956): the via-only ``.kicad_dru`` rule a build writes for a fab that
publishes a via-hole floor (JLC 0.20 mm), else the board's
``min_hole_clearance``. ``board.rules`` reports both; a check still names its
rule ``min_hole_clearance`` (the hole-clearance family), with the number it
was held to.

Another part's plated pad inside the field is held to the board's rule for a component hole
(``pad_hole_to_track``, #896), both ways round: the via's hole to the pad's copper and the
pad's hole to the via's copper. All of it comes from one reader,
:mod:`silkrein.core.authoring.hole_room`.

``nominal`` rows are the full-cell arithmetic for the part's pitch and modal
land, one per net class, with every number shown. ``rows`` are per ball from
the ACTUAL neighbours (a depopulated site or a same-net neighbour gives room
the nominal row does not), with the via site in board coordinates.

The oracle is ``kicad-cli pcb drc`` on a stamped coupon
(``tests/test_bga_escape_2550.py``; the SR-2549 bench record has the first
table). No score; nothing here routes or stamps copper.
"""
from __future__ import annotations

import itertools
import math
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from silkrein.core import escape_plan
from silkrein.core.authoring.board_spec_fabs import FAB_PROFILES
from silkrein.core.authoring.fab_profile_name import resolved_key
from silkrein.core.authoring.hole_room import hole_room, pad_hole_need, read_hole_room
from silkrein.core.authoring.pad_holes import PadHole

# The cap-box test is core's since SR-3089 (fanout shares it); re-exported here.
from silkrein.core.escape_plan import CAP_BOX_TOL, in_cap_box  # noqa: F401
from silkrein.core.kicad_files import read_project

from .board_craft import _natural, _numbered, array_geometry
from .placement_board import (
    _FALLBACK_CLASS,
    BoardUnreadable,
    PlacedBoard,
    read_placed_board,
)

_TOL = 1e-6          # a margin of -0.0000001 is a pass (0.8 − 0.3 = 0.5 against 0.5)
_SQRT2 = math.sqrt(2.0)
MIN_PADS = 8         # report_board_craft's escape_min_pads default
_KICAD_RULES = {"min_clearance": 0.0, "min_track_width": 0.0, "min_via_diameter": 0.5,
                "min_via_annular_width": 0.1, "min_through_hole_diameter": 0.3,
                "min_hole_to_hole": 0.25, "min_hole_clearance": 0.25}

HEURISTIC = (
    "A part is checked when it has >= 8 undrilled pads and is an area array (>= 4 pads inside "
    "the outer ring of its own pad grid). Rules are read per NET CLASS from the board's "
    ".kicad_pro (track, clearance, via diameter, via drill) and from its design_settings.rules "
    "(min_hole_clearance, min_hole_to_hole, the via floors), and a via's hole rule from the "
    "board's .kicad_dru when it carries the via-only via_hole_clearance rule a build writes "
    "; the clearance between two items is "
    "the larger of their two classes'. A ball must escape when its net has another pad; a net "
    "is a plane net when the board pours it (ground by name when nothing is poured). Per ball, "
    "in order: top_layer (its ring is no deeper than the tracks that fit one channel), dogbone "
    "(a via at one of the cell centres beside it clears every pad of another net), via_in_pad "
    "(geometry fits and the fab profile does not rule it out), else blocked. Layers: rings "
    "0..n escape on the part's layer with n tracks per channel; every other ball takes a "
    "through via, and the vias of ring r pass (vias x m + free sites x t) tracks per layer "
    "(m between two vias, t through a lattice site with no via) to the signals behind them.")

BLIND_SPOTS = [
    "through vias only: blind, buried and micro vias are not modelled (the routers place none)",
    ("the lattice is the footprint's pad grid at one pitch per axis; a staggered or two-pitch "
     "array gets wrong cell centres"),
    ("a via site is checked against the array's own lands and every other part's pad inside "
     "the field (a capacitor under the array on the other side), each pad as its "
     "bounding box in the part's frame; a track from that pad is not seen"),
    ("solder-mask bridges, annular-ring and silk rules are not checked; clearance and hole "
     "rules are"),
    ("the layer estimate counts the tracks that pass each ring of vias, at the Default class; "
     "it knows nothing of where a track goes once it has left the field"),
    ("of a .kicad_dru only the hole_clearance rules are read: the two a build writes where "
     "KiCad applies them, any other at its value for every pair; no other custom rule (a "
     "net-class clearance, say) is, and an unknown fab profile leaves via_in_pad.permitted "
     "null"),
]


def _r(v: float) -> float:
    return round(float(v), 4) + 0.0


@dataclass(frozen=True)
class Ball:
    num: str
    local_at: tuple[float, float]
    size: tuple[float, float]
    round: bool
    net: str = ""                 # "" = no net / not connected
    cls: str = "Default"
    pth: bool = False             # SR-2986: a pad-owned hole (another part's PTH pad)
    # SR-3561: the centre of the land's COPPER when a drill ``(offset …)`` moves
    # it off ``local_at``. ``local_at`` stays the ball's position — the grid,
    # the via-in-pad site and the pitch are read from it.
    copper_local_at: tuple[float, float] | None = None
    # #896: the pad's own hole, centred on ``local_at``, and its KiCad pad type
    drill: float = 0.0
    kind: str = "smd"
    # #904: that hole as drilled, footprint frame; ``drill`` is a slot's larger axis
    hole: PadHole | None = None

    def __post_init__(self) -> None:
        if self.hole is None and self.drill > 0.0:
            object.__setattr__(self, "hole", PadHole.round(self.local_at, self.drill))

    def edge_gap(self, x: float, y: float) -> float:
        """Distance from ``(x, y)`` (footprint frame) to this land's copper edge."""
        cx, cy = self.copper_local_at or self.local_at
        dx, dy = abs(x - cx), abs(y - cy)
        if self.round:
            return math.hypot(dx, dy) - self.size[0] / 2.0
        ex, ey = dx - self.size[0] / 2.0, dy - self.size[1] / 2.0
        if ex <= 0.0 and ey <= 0.0:
            return max(ex, ey)
        return math.hypot(max(ex, 0.0), max(ey, 0.0))


# --- the arithmetic (no board) ---------------------------------------------------

def _check(name: str, rule: str, need: float, actual: float, formula: str, **extra) -> dict:
    return {"check": name, "rule": rule, "need_mm": _r(need), "actual_mm": _r(actual),
            "margin_mm": _r(actual - need), "formula": formula, **extra}


def _verdict(checks: list[dict]) -> dict:
    fits = all(c["margin_mm"] >= -_TOL for c in checks)
    # what ONE via meets comes before what the next via a pitch away adds
    failing = [c for c in checks if c["margin_mm"] < -_TOL and not c.get("array")]
    worst = min(failing or checks, key=lambda c: c["margin_mm"]) if checks else None
    out = {"fits": fits, "margin_mm": worst["margin_mm"] if worst else None,
           "binding": None, "checks": checks}
    if worst is not None:
        out["binding"] = {k: worst[k] for k in ("check", "rule", "need_mm", "actual_mm")}
    return out


def dogbone_fit(pitch: float, pad: float, *, via: float, drill: float, clearance: float,
                hole_clearance: float, hole_to_hole: float = 0.25, track: float = 0.0) -> dict:
    """One through via at the centre of a full four-ball cell of round lands.

    ``{fits, margin_mm, binding, checks}``; each check is ``{check, rule,
    need_mm, actual_mm, margin_mm, formula}``. The first two are what one
    stamped dogbone meets in DRC; the ``array`` ones are the next dogbone a
    pitch away."""
    d = pitch / _SQRT2
    copper = max(via, track)
    checks = [
        _check("via_to_ball_copper", "clearance", clearance, d - pad / 2 - copper / 2,
               f"pitch/sqrt2 - pad/2 - via/2 = {d:.4f} - {pad / 2:.4f} - {copper / 2:.4f}"),
        _check("via_hole_to_ball", "min_hole_clearance", hole_clearance,
               d - pad / 2 - drill / 2,
               f"pitch/sqrt2 - pad/2 - drill/2 = {d:.4f} - {pad / 2:.4f} - {drill / 2:.4f}"),
        _check("via_to_next_via_copper", "clearance", clearance, pitch - via,
               f"pitch - via = {pitch:.4f} - {via:.4f}", array=True),
        _check("via_hole_to_next_hole", "min_hole_to_hole", hole_to_hole, pitch - drill,
               f"pitch - drill = {pitch:.4f} - {drill:.4f}", array=True),
        _next_via_hole(pitch, via, drill, hole_clearance),
    ]
    return _verdict(checks)


def _next_via_hole(pitch: float, via: float, drill: float, hole_clearance: float) -> dict:
    """SR-2956: the next via's copper against this via's hole. Masked while the
    hole rule was 0.25 (the next ball failed first); at JLC's 0.20 it is what
    keeps two 0.30/0.15 via-in-pads 0.4 mm apart out (0.175, KiCad DRC)."""
    return _check("via_hole_to_next_via_copper", "min_hole_clearance", hole_clearance,
                  pitch - via / 2 - drill / 2,
                  f"pitch - via/2 - drill/2 = {pitch:.4f} - {via / 2:.4f} - {drill / 2:.4f}",
                  array=True)


def via_in_pad_fit(pitch: float, pad: float, *, via: float, drill: float, clearance: float,
                   hole_clearance: float, hole_to_hole: float = 0.25) -> dict:
    """A through via centred on the ball, the next ball ``pitch`` away."""
    checks = [
        _check("via_hole_to_next_ball", "min_hole_clearance", hole_clearance,
               pitch - pad / 2 - drill / 2,
               f"pitch - pad/2 - drill/2 = {pitch:.4f} - {pad / 2:.4f} - {drill / 2:.4f}"),
        _check("via_hole_to_next_hole", "min_hole_to_hole", hole_to_hole, pitch - drill,
               f"pitch - drill = {pitch:.4f} - {drill:.4f}", array=True),
    ]
    if via > pad + _TOL:
        checks.insert(0, _check(
            "via_to_next_ball_copper", "clearance", clearance, pitch - pad / 2 - via / 2,
            f"pitch - pad/2 - via/2 = {pitch:.4f} - {pad / 2:.4f} - {via / 2:.4f}"))
        checks.append(_check("via_to_next_via_copper", "clearance", clearance, pitch - via,
                             f"pitch - via = {pitch:.4f} - {via:.4f}", array=True))
        checks.append(_next_via_hole(pitch, via, drill, hole_clearance))
    return _verdict(checks)


def _tracks(gap: float, track: float, clearance: float) -> int:
    if track <= 0 or gap + _TOL < track + 2 * clearance:
        return 0
    return math.floor((gap - clearance + _TOL) / (track + clearance))


def channel_fit(pitch: float, pad: float, *, track: float, clearance: float) -> dict:
    """Tracks between two adjacent lands: ``n·track + (n+1)·clearance <= pitch − pad``."""
    gap = pitch - pad
    need = track + 2 * clearance
    return {"fits": gap + _TOL >= need, "tracks": _tracks(gap, track, clearance),
            "gap_mm": _r(gap), "need_mm": _r(need), "margin_mm": _r(gap - need),
            "binding": None if gap + _TOL >= need else
            {"check": "track_between_balls", "rule": "track_width + 2 x clearance",
             "need_mm": _r(need), "actual_mm": _r(gap)},
            "formula": (f"pitch - pad = {pitch:.4f} - {pad:.4f}; one track needs track + "
                        f"2 x clearance = {track:.4f} + 2 x {clearance:.4f}")}


def tracks_between_vias(pitch: float, *, via: float, drill: float, track: float,
                        clearance: float, hole_clearance: float) -> int:
    """Tracks between two through vias a pitch apart, on any layer they cross:
    copper to the via lands AND copper to the two holes."""
    n = _tracks(pitch - via, track, clearance)
    while n > 0 and n * track + (n - 1) * clearance + 2 * hole_clearance > pitch - drill + _TOL:
        n -= 1
    return n


def _profile_rules(key: str, at: str) -> dict:
    from silkrein.core.authoring.via_hole_rule import profile_via_hole_clearance
    p = FAB_PROFILES[key]
    hole_floor = p.min_hole_clearance_floor_mm
    if at == "defaults":
        # SR-2956: what the build emits for a via's hole, the via-only rule included
        return {"via": p.default_via_diameter_mm, "drill": p.default_via_drill_mm,
                "track": p.default_track_width_mm, "clearance": p.default_clearance_mm,
                "hole_clearance": profile_via_hole_clearance(p),
                "hole_to_hole": p.board_hole_to_hole_mm}
    drill = max(p.min_via_drill_mm, p.min_hole_mm)
    return {"via": max(p.min_via_diameter_mm, drill + 2 * p.min_annular_ring_mm), "drill": drill,
            "track": p.min_track_width_mm, "clearance": p.min_clearance_mm,
            "hole_clearance": hole_floor if hole_floor is not None else p.min_hole_clearance_mm,
            "hole_to_hole": p.board_hole_to_hole_mm}


def _fit(method: str, pitch: float, pad: float, rs: dict) -> dict:
    if method == "channel":
        return channel_fit(pitch, pad, track=rs["track"], clearance=rs["clearance"])
    fn = dogbone_fit if method == "dogbone" else via_in_pad_fit
    kw = {k: rs[k] for k in ("via", "drill", "clearance", "hole_clearance", "hole_to_hole")}
    return fn(pitch, pad, **kw)


def escape_table(cases, profiles=None) -> dict:
    """The pitch x rule-set table, no board: ``cases`` is ``[(pitch_mm, pad_mm), ...]``.

    One row per case, fab profile and rule set (``defaults`` — the Default
    class the build emits on that profile; ``floors`` — the profile's own
    minimums, the via raised to ``drill + 2 x annular``), with ``dogbone``,
    ``via_in_pad`` and ``channel`` verdicts and their arithmetic."""
    try:     # #499: one resolver for keys and fab names
        keys = [resolved_key(k) for k in profiles] if profiles else list(FAB_PROFILES)
    except ValueError as exc:
        return {"ok": False, "reason": str(exc)}
    rows = []
    for case in cases:
        pitch, pad = float(case[0]), float(case[1])
        if not 0.0 < pad < pitch:
            return {"ok": False, "reason": f"need 0 < pad < pitch, got pitch {pitch} pad {pad}"}
        for key in keys:
            for at in ("defaults", "floors"):
                rs = _profile_rules(key, at)
                rows.append({
                    "pitch_mm": pitch, "pad_mm": pad, "fab_profile": key, "rules_at": at,
                    "rules": {k: _r(v) for k, v in rs.items()},
                    "dogbone": _fit("dogbone", pitch, pad, rs),
                    "via_in_pad": dict(_fit("via_in_pad", pitch, pad, rs),
                                       permitted=FAB_PROFILES[key].supports_via_in_pad),
                    "channel": _fit("channel", pitch, pad, rs)})
    return {"ok": True, "rows": rows, "heuristic": HEURISTIC, "blind_spots": BLIND_SPOTS}


def _fix(method: str, pitch: float, pad: float, rs: dict, floors: dict, profile: str | None,
         layers: int) -> dict:
    """The smallest change that makes ``method`` fit: a rule inside this board's
    floors, this profile's published floors, another profile — or none."""
    if method != "channel":
        # the largest via of this board's own floors that fits, in 0.01 mm steps
        ring, lo_via, lo_drill = (floors["min_via_annular_width"], floors["min_via_diameter"],
                                  floors["min_through_hole_diameter"])
        via = rs["via"]
        while via + _TOL >= lo_via:
            drill = max(lo_drill, min(rs["drill"], round(via - 2 * ring, 4)))
            got = _fit(method, pitch, pad, dict(rs, via=via, drill=drill))
            if got["fits"] and via + _TOL >= drill + 2 * ring:
                return {"kind": "rule_change", "within": "this board's own rule floors",
                        "change": {"via_diameter": _r(via), "via_drill": _r(drill)},
                        "margin_mm": got["margin_mm"],
                        "what": (f"a {via:g}/{drill:g} mm via for this net class (the board's "
                                 f"floors allow {lo_via:g}/{lo_drill:g})")}
            via = round(via - 0.01, 4) if via - 0.01 >= lo_via - _TOL or via <= lo_via + _TOL \
                else lo_via
            if via < lo_via - _TOL:
                break
    own = FAB_PROFILES.get(profile) if profile else None
    floor = own.min_hole_clearance_floor_mm if own is not None else None
    if method != "channel" and floor is not None and floor < rs["hole_clearance"] - _TOL:
        got = _fit(method, pitch, pad, dict(rs, hole_clearance=floor))
        if got["fits"]:
            return {"kind": "rule_change", "within": f"{profile}'s published hole-to-copper floor",
                    "change": {"min_hole_clearance": _r(floor)}, "margin_mm": got["margin_mm"],
                    "what": (f"min_hole_clearance {floor:g} mm, the floor {profile} publishes "
                             f"(board.design_rules.min_hole_clearance_mm; the board has "
                             f"{rs['hole_clearance']:g})")}
    others = [k for k in FAB_PROFILES if k != profile]
    trials = ([(profile, "floors")] if own is not None else []) + \
        [(k, "defaults") for k in others] + [(k, "floors") for k in others]
    for key, at in trials:
        prs = _profile_rules(key, at)
        got = _fit(method, pitch, pad, prs)
        if not got["fits"]:
            continue
        out = {"kind": "rule_change" if key == profile else "fab_profile", "fab_profile": key,
               "rules_at": at, "rules": {k: _r(v) for k, v in prs.items()},
               "margin_mm": got["margin_mm"],
               "supports_layers": layers in FAB_PROFILES[key].supported_layers}
        out["what"] = (
            f"{key} at its {'default class' if at == 'defaults' else 'published floors'}: "
            f"via {prs['via']:g}/{prs['drill']:g}, track {prs['track']:g}, clearance "
            f"{prs['clearance']:g}, hole clearance {prs['hole_clearance']:g} mm")
        return out
    return {"kind": "none", "what": f"no listed fab profile fits a {method} at "
            f"{pitch:g} mm pitch on a {pad:g} mm land"}


# --- reading a board or a spec ---------------------------------------------------

@dataclass
class _Array:
    ref: str
    footprint: str
    side: str
    at: tuple[float, float] | None
    balls: list[Ball]
    to_world: object = None            # callable (x, y) -> (x, y), None for a spec
    # SR-2710: other parts' pads inside the field (a decoupler on the other side),
    # in this part's frame, named ``ref.pad``. Via sites are judged against them;
    # pitch, rings and the lattice are the balls' alone.
    others: tuple = ()

    @property
    def lands(self) -> list:
        return [*self.balls, *self.others]


def _levels(values) -> list[float]:
    out: list[float] = []
    for v in sorted(values):
        if not out or v - out[-1] > 0.05:
            out.append(v)
    return out


def _step(levels: list[float]) -> float:
    return min((b - a for a, b in itertools.pairwise(levels)), default=0.0)


def _is_netted(net: str) -> bool:
    return bool(net) and not net.startswith("unconnected-")


def _board_floors(pcb: Path) -> tuple[dict, str]:
    """``(floors, source)``: the ``.kicad_pro`` rules and the ``.kicad_dru`` hole rules."""
    out, source = dict(_KICAD_RULES), "project"
    try:
        data = read_project(pcb.with_suffix(".kicad_pro"))
        rules = ((data.get("board") or {}).get("design_settings") or {}).get("rules") or {}
    except (OSError, ValueError, AttributeError):
        rules, source = {}, "kicad_default"
    out.update({k: float(v) for k, v in rules.items()
                if k in _KICAD_RULES and isinstance(v, (int, float))})
    board_min = out["min_hole_clearance"]
    room = read_hole_room(pcb, board_min)
    if source == "project" and room != hole_room(board_min, None, None):
        source = "project+dru"
    return room.into(out), source


def _field_pads(board: PlacedBoard, part, balls: list[Ball]) -> tuple:
    """SR-2710 — every other part's pad whose copper reaches into ``part``'s ball
    field (grown by one pitch), as a rectangular :class:`Ball` in ``part``'s
    frame: what a via of the array has to clear on the layers that pad is on,
    and a through via is on all of them."""
    from .placement_board import _rotated_size
    xs, ys = [b.local_at[0] for b in balls], [b.local_at[1] for b in balls]
    grow = array_geometry(balls)[0]
    grow = grow if math.isfinite(grow) else 1.0
    box = (min(xs) - grow, min(ys) - grow, max(xs) + grow, max(ys) + grow)
    out = []
    for other in sorted(board.parts.values(), key=lambda p: _natural(p.ref)):
        if other.ref == part.ref:
            continue
        for pad in other.pads:
            lx, ly = part.to_local(*pad.at)
            w, h = _rotated_size(pad.rect[2] - pad.rect[0], pad.rect[3] - pad.rect[1], -part.rot)
            if lx + w / 2 < box[0] or lx - w / 2 > box[2] or ly + h / 2 < box[1] \
                    or ly - h / 2 > box[3]:
                continue
            net = pad.net if _is_netted(pad.net) else ""
            out.append(Ball(pad.name, (lx, ly), (w, h), False, net,
                            str(board.net_class(net).get("name", "Default")),
                            bool(pad.through), drill=pad.drill_mm, kind=pad.kind,
                            hole=pad.hole and pad.hole.moved(part.to_local)))
    return tuple(out)


def _arrays_from_board(board: PlacedBoard) -> list[_Array]:
    out = []
    for part in sorted(board.parts.values(), key=lambda p: _natural(p.ref)):
        firsts = [g[0] for g in _numbered(part).values()]
        if len(firsts) < MIN_PADS or any(p.through for p in firsts):
            continue
        if not array_geometry(firsts)[2]:
            continue
        balls = [Ball(p.num, p.local_at, p.local_size,
                      p.radius > 0 and p.core[0] == p.core[2] and p.core[1] == p.core[3],
                      p.net if _is_netted(p.net) else "",
                      str(board.net_class(p.net).get("name", "Default")),
                      copper_local_at=_off_position(p.local_at, p.copper_local_at))
                 for p in firsts]
        out.append(_Array(part.ref, part.footprint, f"{part.side}.Cu", part.at, balls,
                          part.to_world, _field_pads(board, part, balls)))
    return out


def _off_position(at, copper_at) -> tuple[float, float] | None:
    """``copper_at`` when it is not the pad's position, else ``None``."""
    moved = (float(copper_at[0]), float(copper_at[1]))
    return None if moved == (float(at[0]), float(at[1])) else moved


def _arrays_from_circuit(circuit, class_of: dict[str, str]) -> list[_Array]:
    from silkrein.parts.authoring.pcb.footprint_registry import catalog_entry
    from silkrein.parts.authoring.pcb.pad_offsets import copper_pads
    nets = {(ref, str(pin)): n.name for n in circuit.nets for ref, pin in n.nodes}
    out, seen = [], set()
    for part in circuit.parts:
        if part.ref in seen:
            continue
        seen.add(part.ref)
        try:
            cat = catalog_entry(part)
        except Exception:
            continue
        drilled = {str(n) for n, m in (cat.get("pad_meta") or {}).items() if m.get("drill_mm")}
        if drilled or str(cat.get("attr", "")) == "through_hole":
            continue
        shapes = cat.get("pad_shapes") or {}
        balls: dict[str, Ball] = {}
        # #192: the copper row's size too — a custom pad's is its land's box
        for (raw, (x, y), _size), (_n, copper_at, (w, h)) in zip(
                cat["pads"], copper_pads(cat), strict=True):
            num = str(raw)
            if not num or num in balls:
                continue
            shape = shapes.get(num) or [""]
            net = nets.get((part.ref, num), "")
            balls[num] = Ball(num, (float(x), float(y)), (float(w), float(h)),
                              str(shape[0]) == "circle", net, class_of.get(net, "Default"),
                              copper_local_at=_off_position((x, y), copper_at))
        firsts = list(balls.values())
        if len(firsts) < MIN_PADS or not array_geometry(firsts)[2]:
            continue
        out.append(_Array(part.ref, part.footprint, part.layer, None, firsts))
    return out


# --- one part --------------------------------------------------------------------

def _site(ball: Ball, sx: float, sy: float, balls: list[Ball], cls: dict, classes: dict,
          floors: dict, in_pad: bool) -> dict:
    """The worst clearance and hole margin of a via of ``ball``'s class at
    footprint point ``(sx, sy)`` against every land of another net, and its hole against
    every pad's hole (#896: a drill beside a drill is refused whatever the nets)."""
    via, drill = cls["via_diameter"], cls["via_drill"]
    copper = via if in_pad else max(via, cls["track_width"])
    worst = None
    for o in balls:
        if o is ball:
            continue
        to_hole = o.hole.gap(sx, sy) if o.hole else math.inf
        if o.hole:
            want, actual = floors["min_hole_to_hole"], to_hole - drill / 2
            if worst is None or actual - want < worst[2] - worst[1]:
                worst = ("min_hole_to_hole", want, actual, o.num)
        if o.net and o.net == ball.net:
            continue
        gap = o.edge_gap(sx, sy)
        if gap > 2.0:
            continue
        need = max(cls["clearance"], classes.get(o.cls, cls)["clearance"],
                   floors["min_clearance"])
        # SR-2986: the via-only rule spares a PTH pad (KiCad's B.Pad_Type == 'SMD')
        rows = [("min_hole_clearance", floors["via_hole_clearance"], gap - drill / 2)]
        if o.pth:
            rule, hole = pad_hole_need(floors, o.kind, o.drill)
            rows = [(rule, hole, gap - drill / 2), (rule, hole, to_hole - via / 2)]
        if not in_pad or via > min(ball.size) + _TOL:
            rows.append(("clearance", need, gap - copper / 2))
        for rule, want, actual in rows:
            if worst is None or actual - want < worst[2] - worst[1]:
                worst = (rule, want, actual, o.num)
    if worst is None:
        return {"fits": True, "margin_mm": None, "binding": None}
    rule, want, actual, against = worst
    return {"fits": actual - want >= -_TOL, "margin_mm": _r(actual - want),
            "binding": {"rule": rule, "need_mm": _r(want), "actual_mm": _r(actual),
                        "against": against}}


def _ring_sites(nx: int, ny: int, ring: int) -> int:
    w, h = nx - 2 * ring, ny - 2 * ring
    if w <= 0 or h <= 0:
        return 0
    return w * h - max(w - 2, 0) * max(h - 2, 0)


def _via_wall_cuts(via_rows: list[dict], demand_rows: list[dict], lattice, m: int,
                   t: int) -> list[dict]:
    """One cut per ring that has signals deeper than it: the tracks per layer
    its vias and free sites pass, and the layers the signals behind need."""
    cuts = []
    for ring in sorted({r["ring"] for r in via_rows} | {0}):
        behind = sum(r["ring"] > ring for r in demand_rows)
        if not behind:
            continue
        vias = sum(r["ring"] == ring for r in via_rows)
        sites = _ring_sites(lattice[0], lattice[1], ring)
        cap = vias * m + max(sites - vias, 0) * t
        cuts.append({"ring": ring, "sites": sites, "vias": vias,
                     "plane_vias": sum(r["ring"] == ring and r["plane_net"] for r in via_rows),
                     "capacity_per_layer": cap, "signals_behind": behind,
                     "layers": math.ceil(behind / cap) if cap else None})
    return cuts


def _wall_record(cut: dict, demand_rows: list[dict], nom: dict, pitch: float) -> dict:
    """SR-2955: a ring whose every site carries a through via, with 0 tracks
    between two of them. A through via stands on every copper layer, so the
    signals inside are enclosed on all of them: no layer count escapes them."""
    rs = nom["rules"]
    need = rs["track"] + 2 * rs["clearance"]
    trapped = [r for r in demand_rows if r["ring"] > cut["ring"]]
    return {
        "ring": cut["ring"], "sites": cut["sites"], "vias": cut["vias"],
        "plane_vias": cut["plane_vias"],
        "trapped": [r["pad"] for r in trapped],
        "trapped_nets": sorted({r["net"] for r in trapped}),
        "tracks_between_vias": nom["tracks_between_vias"],
        "binding": {"rule": "track_width + 2 x clearance between two vias a pitch apart",
                    "need_mm": _r(need), "pitch_minus_via_mm": _r(pitch - rs["via"])},
        "would_open": ("a blind or micro via (not modelled) on a plane ball of the ring, "
                       "rules that leave one track between two vias, or the signal moved "
                       "to a ball outside the ring")}


def _layers_estimate(need: list[dict], nom: dict, pitch: float, lattice,
                     copper_layers: list[str], plane_layers: list[str], side: str) -> dict:
    """Signal layers the field needs, from the Default class (``nom``).

    Rings 0..n leave on the part's layer (n tracks per channel). Every other
    ball takes a through via, which stands on EVERY layer: a via in ring k has
    to pass the vias of each ring outside it. The wall of ring r passes
    ``vias·m + free sites·t`` tracks per layer (m between two vias, t through
    a site with no via), so the via layers needed are the worst
    ``ceil(signal vias deeper than r / capacity of r)``.

    A ring of capacity 0 (every site a via, m = 0) is a wall (SR-2955): the
    signals inside it cannot leave on any number of layers, so
    ``signal_layers_needed`` is null, ``estimate`` is ``"walled"``, ``fits``
    is False and ``walled`` names the ring and the trapped balls.
    ``signal_layers_needed_for_the_rest`` is the estimate with them left out."""
    rs = nom["rules"]
    top_n, m = nom["channel"]["tracks"], nom["tracks_between_vias"]
    t = math.floor((pitch + _TOL) / (rs["track"] + rs["clearance"]))
    via_rows = [r for r in need if r["method"] != "top_layer"]
    demand_rows = [r for r in via_rows if not r["plane_net"]]
    cuts = _via_wall_cuts(via_rows, demand_rows, lattice, m, t)
    walls = [c for c in cuts if c["layers"] is None]
    wall = walls[0] if walls else None           # the outermost wall: all inside it is shut in
    blocked = [r["pad"] for r in demand_rows if r["method"] == "blocked"]

    def layers_for(rows: list[dict]) -> int:
        deep = [math.ceil(n / c["capacity_per_layer"]) for c in cuts
                if (n := sum(r["ring"] > c["ring"] for r in rows))]
        return 1 + max(deep or [1 if rows else 0])

    signal = [ly for ly in copper_layers if ly not in plane_layers]
    out = {
        "balls_per_side": list(lattice), "signal_balls": sum(not r["plane_net"] for r in need),
        "plane_balls": sum(r["plane_net"] for r in need),
        "tracks_per_channel": top_n, "tracks_between_vias": m, "tracks_through_a_free_site": t,
        "on_part_layer": sum(r["method"] == "top_layer" for r in need),
        "need_a_via": len(via_rows), "cuts": cuts, "estimate": "formed",
        "signal_layers_needed": None if (wall or blocked) else layers_for(demand_rows),
        "board_layers": len(copper_layers), "plane_layers": list(plane_layers),
        "signal_layers_available": len(signal), "part_layer": side}
    out["fits"] = (None if out["signal_layers_needed"] is None
                   else out["signal_layers_needed"] <= len(signal))
    if blocked:
        out["estimate"] = "blocked"
        out["reason"] = f"{len(blocked)} signal ball(s) have no via that fits"
    elif wall is not None:
        rec = _wall_record(wall, demand_rows, nom, pitch)
        enclosed = set(rec["trapped"])
        rest = [r for r in demand_rows if r["pad"] not in enclosed]
        out.update(estimate="walled", fits=False, walled=rec,
                   signal_layers_needed_for_the_rest=layers_for(rest))
        out["reason"] = (
            f"the {wall['vias']} through vias of ring {wall['ring']} fill all "
            f"{wall['sites']} of its sites with 0 tracks between two of them (pitch - via = "
            f"{rec['binding']['pitch_minus_via_mm']:g} mm, one track needs "
            f"{rec['binding']['need_mm']:g}): {len(enclosed)} signal ball(s) inside "
            f"({', '.join(rec['trapped'][:8])}) cannot leave on any number of layers with "
            f"through vias. The rest need "
            f"{out['signal_layers_needed_for_the_rest']} signal layer(s)")
    if not plane_layers:
        out["note"] = ("no inner layer is poured on this board: every copper layer is counted "
                       "as a signal layer")
    return out


def _ball_row(b: Ball, arr: _Array, nom: dict, classes: dict, floors: dict, step, box,
              ring: int, permitted, poured: set[str]) -> dict:
    """One ball against its ACTUAL neighbours: the best of the cell centres
    beside it for a dogbone, the ball itself for a via-in-pad, and the method
    that follows."""
    cls = classes.get(b.cls) or classes["Default"]
    best = None
    for sx in (b.local_at[0] - step[0] / 2, b.local_at[0] + step[0] / 2):
        for sy in (b.local_at[1] - step[1] / 2, b.local_at[1] + step[1] / 2):
            if not (box[0] - _TOL <= sx <= box[2] + _TOL
                    and box[1] - _TOL <= sy <= box[3] + _TOL):
                continue                    # a cell centre outside the field is not a dogbone
            got = _site(b, sx, sy, arr.lands, cls, classes, floors, in_pad=False)
            key = math.inf if got["margin_mm"] is None else got["margin_mm"]
            if best is None or key > best[0]:
                best = (key, got, (sx, sy))

    def array_ok(method: str) -> bool:
        return all(c["margin_mm"] >= -_TOL for c in nom[method]["checks"] if c.get("array"))

    dog = dict(best[1]) if best else {"fits": False, "margin_mm": None, "binding": None}
    dog["fits"] = bool(dog["fits"] and array_ok("dogbone"))
    if best:
        dog["site_local"] = [_r(best[2][0]), _r(best[2][1])]
        if arr.to_world is not None:
            dog["site"] = [_r(v) for v in arr.to_world(*best[2])]
    vip = _site(b, b.local_at[0], b.local_at[1], arr.lands, cls, classes, floors, in_pad=True)
    vip["fits"] = bool(vip["fits"] and array_ok("via_in_pad"))
    top = ring <= nom["channel"]["tracks"]
    method = ("top_layer" if top else "dogbone" if dog["fits"] else
              "via_in_pad" if vip["fits"] and permitted is not False else "blocked")
    row = {"pad": b.num, "net": b.net, "net_class": b.cls, "ring": ring,
           "at_local": [_r(b.local_at[0]), _r(b.local_at[1])],
           "plane_net": b.net in poured, "method": method, "top_layer": top,
           "dogbone": dog, "via_in_pad": vip}
    if arr.to_world is not None:
        row["at"] = [_r(v) for v in arr.to_world(*b.local_at)]
    return row


def _part(arr: _Array, classes: dict, floors: dict, profile: str | None, copper_layers: list,
          plane_layers: list, poured: set[str], net_pads: Counter) -> dict:
    balls = arr.balls
    pitch, rings, _area = array_geometry(balls)
    xs, ys = _levels(b.local_at[0] for b in balls), _levels(b.local_at[1] for b in balls)
    px, py = _step(xs) or pitch, _step(ys) or pitch
    pad = Counter(_r(min(b.size)) for b in balls).most_common(1)[0][0]
    fab = FAB_PROFILES.get(profile) if profile else None
    permitted = fab.supports_via_in_pad if fab is not None else None
    box = (xs[0], ys[0], xs[-1], ys[-1])

    def rules_of(cname: str) -> dict:
        cls = classes.get(cname) or classes["Default"]
        return {"via": cls["via_diameter"], "drill": cls["via_drill"],
                "track": cls["track_width"],
                "clearance": max(cls["clearance"], floors["min_clearance"]),
                "hole_clearance": floors["via_hole_clearance"],
                "hole_to_hole": floors["min_hole_to_hole"]}

    used = sorted({b.cls for b in balls if b.net and net_pads[b.net] > 1}) or ["Default"]
    nominal = {}
    for cname in used:
        rs = rules_of(cname)
        row = {"rules": {k: _r(v) for k, v in rs.items()}}
        for method in ("dogbone", "via_in_pad", "channel"):
            row[method] = _fit(method, pitch, pad, rs)
            if not row[method]["fits"]:
                row[method]["fix"] = _fix(method, pitch, pad, rs, floors, profile,
                                          len(copper_layers))
        row["via_in_pad"]["permitted"] = permitted
        row["tracks_between_vias"] = tracks_between_vias(
            pitch, via=rs["via"], drill=rs["drill"], track=rs["track"],
            clearance=rs["clearance"], hole_clearance=rs["hole_clearance"])
        nominal[cname] = row

    rows = [_ball_row(b, arr, nominal[b.cls], classes, floors, (px, py), box, rings[b.num],
                      permitted, poured)
            for b in sorted(balls, key=lambda q: _natural(q.num))
            if b.net and net_pads[b.net] > 1]

    default = nominal.get("Default") or nominal[used[0]]
    by_method = Counter(r["method"] for r in rows)
    verdict = ("blocked" if by_method["blocked"] else
               "needs_via_in_pad" if by_method["via_in_pad"] else "escapes")
    entry = {
        "ref": arr.ref, "footprint": arr.footprint, "layer": arr.side,
        "at": [_r(v) for v in arr.at] if arr.at else None,
        "pitch_mm": _r(pitch), "pad_mm": pad, "lattice": [len(xs), len(ys)],
        "balls": len(balls), "balls_to_escape": len(rows), "verdict": verdict,
        "field_pads_seen": [o.num for o in arr.others],
        "by_method": dict(by_method),
        "blocked": [r["pad"] for r in rows if r["method"] == "blocked"],
        "via_in_pad_only": [r["pad"] for r in rows if r["method"] == "via_in_pad"],
        "nominal": nominal,
        "layers": _layers_estimate(rows, default, pitch, (len(xs), len(ys)), copper_layers,
                                   plane_layers, arr.side),
        "rows": rows}
    entry["warnings"] = _warnings(entry, profile)
    return entry


def _warnings(entry: dict, profile: str | None) -> list[dict]:
    out = []
    where = f"{entry['ref']} ({entry['pitch_mm']:g} mm pitch, {entry['pad_mm']:g} mm land)"
    for cname, nom in entry["nominal"].items():
        mine = [r for r in entry["rows"] if r["net_class"] == cname]
        stuck = [r for r in mine if r["method"] in ("blocked", "via_in_pad")]
        dog = nom["dogbone"]
        if not stuck or dog["fits"]:
            continue
        b, rs, fix = dog["binding"], nom["rules"], dog["fix"]
        vip = nom["via_in_pad"]
        vb = nom["via_in_pad"]["binding"] or {}
        how = ("via-in-pad fits the geometry and " + (
            f"{profile} declares supports_via_in_pad — a filled, capped via is an extra "
            "process: price it with estimate_process_cost_delta" if vip["permitted"] else
            "the fab profile is not known" if vip["permitted"] is None else
            f"{profile} does not offer it")) if vip["fits"] else (
            f"via-in-pad does not fit either ({vb.get('check')} is {vb.get('actual_mm')} mm, "
            f"{vb.get('rule')} needs {vb.get('need_mm')}); would fit: {vip['fix']['what']}")
        out.append({
            "ref": entry["ref"], "at": entry["at"], "net_class": cname, "method": "dogbone",
            "pads": [r["pad"] for r in stuck], "rule": b["rule"], "need_mm": b["need_mm"],
            "actual_mm": b["actual_mm"], "short_by_mm": _r(b["need_mm"] - b["actual_mm"]),
            "fix": fix, "via_in_pad": {"fits": vip["fits"], "permitted": vip["permitted"],
                                       "fix": vip.get("fix")},
            "message": (
                f"{where}: a dogbone via does not fit for {len(stuck)} ball(s) of net class "
                f"{cname} (via {rs['via']:g}/{rs['drill']:g} mm): {b['check']} is "
                f"{b['actual_mm']:g} mm, {b['rule']} needs {b['need_mm']:g}. "
                f"Would fit: {fix['what']}. Otherwise: {how}.")})
    told = {p for w in out for p in w["pads"]}
    rest = [r for r in entry["rows"] if r["method"] == "blocked" and r["pad"] not in told]
    if rest:
        b = rest[0]["dogbone"]["binding"] or rest[0]["via_in_pad"]["binding"] or {}
        out.append({
            "ref": entry["ref"], "at": entry["at"], "method": "dogbone",
            "pads": [r["pad"] for r in rest], "rule": b.get("rule"),
            "need_mm": b.get("need_mm"), "actual_mm": b.get("actual_mm"),
            "message": (f"{where}: {len(rest)} ball(s) have no escape that fits "
                        f"({', '.join(r['pad'] for r in rest[:8])}): {b.get('rule')} needs "
                        f"{b.get('need_mm')} mm, {b.get('actual_mm')} at "
                        f"{rest[0]['pad']} against {b.get('against')}.")})
    lay = entry["layers"]
    if lay.get("walled"):
        out.append({
            "ref": entry["ref"], "at": entry["at"], "method": "layers",
            "pads": lay["walled"]["trapped"], "rule": "tracks_between_vias",
            "need": 1, "actual": lay["tracks_between_vias"],
            "message": f"{where}: {lay['reason']}."})
    elif lay["fits"] is False:
        out.append({
            "ref": entry["ref"], "at": entry["at"], "method": "layers", "pads": [],
            "rule": "board.layers", "need": lay["signal_layers_needed"],
            "actual": lay["signal_layers_available"],
            "message": (
                f"{where}: {lay['signal_balls']} signal ball(s), {lay['need_a_via']} ball(s) "
                f"need a via; {lay['tracks_per_channel']} track(s) fit a channel and "
                f"{lay['tracks_between_vias']} between two vias, so about "
                f"{lay['signal_layers_needed']} signal layers are needed and the board has "
                f"{lay['signal_layers_available']} ({lay['board_layers']} copper, planes: "
                f"{lay['plane_layers'] or 'none'}).")})
    return out


# --- entry points ----------------------------------------------------------------

def _report(arrays: list[_Array], classes: dict, floors: dict, floors_source: str,
            profile: str | None, profile_source: str, copper_layers: list[str],
            plane_layers: list[str], poured: set[str], net_pads: Counter,
            max_rows: int = 0) -> dict:
    parts = [_part(a, classes, floors, profile, copper_layers, plane_layers, poured, net_pads)
             for a in arrays]
    fab = FAB_PROFILES.get(profile) if profile else None
    out = {
        "ok": True, "fab_profile": profile, "fab_profile_source": profile_source,
        "board": {
            "copper_layers": copper_layers, "plane_layers": plane_layers,
            "rules": {k: _r(v) for k, v in floors.items()}, "rules_source": floors_source,
            "hole_clearance_published_floor_mm":
                fab.min_hole_clearance_floor_mm if fab is not None else None},
        "net_classes": {
            name: {"track": _r(c["track_width"]), "clearance": _r(c["clearance"]),
                   "via": [_r(c["via_diameter"]), _r(c["via_drill"])]}
            for name, c in classes.items()},
        "counts": {"area_arrays": len(parts),
                   "blocked_parts": sum(p["verdict"] == "blocked" for p in parts),
                   "needs_via_in_pad_parts": sum(p["verdict"] == "needs_via_in_pad"
                                                 for p in parts),
                   "blocked_balls": sum(len(p["blocked"]) for p in parts)},
        "parts": parts,
        "warnings": [w for p in parts for w in p["warnings"]],
        "via_in_pad_cost": {
            "extra_process": "filled and capped through via (via-in-pad)",
            "price_with": "estimate_process_cost_delta",
            "change": {"name": "via-in-pad", "overrides": {"via_in_pad": True}},
            "note": ("priced only from a cited fab page: JLCPCB's stated free default "
                     "at 6-20 layers is a 0.0 adder with its source; any other layer "
                     "count comes back priced: false with the reason")},
        "heuristic": HEURISTIC, "blind_spots": BLIND_SPOTS}
    if max_rows and max_rows > 0:
        for p in parts:
            if len(p["rows"]) > max_rows:
                out.setdefault("truncated", {})[f"{p['ref']}.rows"] = len(p["rows"])
                p["rows"] = p["rows"][:max_rows]
    return out


def _declared_power_layers(board: PlacedBoard) -> list[str]:
    """SR-3042: the inner layers the board's layer table declares ``power``, poured
    or not. The routers lay no track there (SR-1824), so none is a signal layer."""
    from silkrein.route.autorouter.plane_layers import detect_plane_layers
    detail = detect_plane_layers(board.path)["detail"]
    return [ly for ly in board.copper_layers
            if ly in detail and detail[ly]["reason"] == "declared_power"]


def report_bga_escape(pcb_path, *, fab_profile: str | None = None, spec: dict | None = None,
                      max_rows: int = 0, board: PlacedBoard | None = None) -> dict:
    """Escape feasibility of every area array on a board file (module docstring).

    ``fab_profile`` names the fab the board goes to (the board file does not
    record it); ``spec`` supplies it from ``spec["board"]["fab_profile"]``.
    Without either, the geometry is still judged against the board's own rules
    and ``via_in_pad.permitted`` is ``None``. ``board.plane_layers`` is the inner
    layers a zone pours plus the ones the layer table declares ``power``; a board
    with declared layers no zone pours lists those in ``board.unpoured_power_layers``
    (SR-3042). Returns ``{ok, pcb, fab_profile,
    board, net_classes, counts, parts, warnings, heuristic, blind_spots}``;
    ``ok: False`` with a ``reason`` for an unreadable board or unknown profile.
    """
    source = "argument" if fab_profile else "not given"
    if not fab_profile and isinstance(spec, dict):
        fab_profile = (spec.get("board") or {}).get("fab_profile")
        source = "spec" if fab_profile else source
    try:     # #499: a fab's name resolves for the board file's layer count
        fab_profile = resolved_key(fab_profile or None, pcb=pcb_path)
    except ValueError as exc:
        return {"ok": False, "pcb": str(pcb_path), "reason": str(exc)}
    try:
        board = board if board is not None else read_placed_board(pcb_path)
    except BoardUnreadable as exc:
        return {"ok": False, "pcb": str(pcb_path), "reason": str(exc)}
    floors, floors_source = _board_floors(board.path)
    classes = {n: dict(_FALLBACK_CLASS, **c) for n, c in board.classes.items()}
    poured = {ly for z in board.pours for ly in z["layers"] if ly not in ("F.Cu", "B.Cu")}
    unpoured_power = [ly for ly in _declared_power_layers(board) if ly not in poured]
    planes = sorted(poured.union(unpoured_power), key=board.copper_layers.index)
    net_pads = Counter(p.net for p in board.pads if p.net)
    out = _report(_arrays_from_board(board), classes, floors, floors_source, fab_profile,
                  source, list(board.copper_layers), planes, board.poured_nets(), net_pads,
                  max_rows)
    if unpoured_power:
        out["board"]["unpoured_power_layers"] = unpoured_power
    return {"ok": True, "pcb": str(board.path), **{k: v for k, v in out.items() if k != "ok"}}


def via_site_checker(pcb_path, *, board: PlacedBoard | None = None):
    """SR-2551 — the per-ball site check of a row, for a via something ELSE placed.

    Returns ``(check, arrays)``: ``arrays`` is ``{ref: {"balls": [Ball],
    "box": (x0, y0, x1, y1) in the footprint frame, "part": PlacedPart}}`` for
    every area array of the board, and ``check(ref, net, x, y, via, drill)``
    judges a through via of that size at board point ``(x, y)`` against the
    lands of ``ref`` with the arithmetic of :func:`_site` (class clearances,
    the via-only hole rule when the board has one, SR-2956/SR-2986, and the one for a
    component hole beside a plated pad, #896). ``in_pad``
    is true when the via sits on the centre of a land of its own net; a via
    whose centre is inside a land of another net is a short and never fits.
    Via-to-via spacing is the caller's.
    """
    board = board if board is not None else read_placed_board(pcb_path)
    floors = _board_floors(board.path)[0]
    classes = {n: dict(_FALLBACK_CLASS, **c) for n, c in board.classes.items()}
    arrays = {}
    for arr in _arrays_from_board(board):
        xs = _levels(b.local_at[0] for b in arr.balls)
        ys = _levels(b.local_at[1] for b in arr.balls)
        arrays[arr.ref] = {"balls": arr.balls, "box": (xs[0], ys[0], xs[-1], ys[-1]),
                           "part": board.parts[arr.ref], "lands": arr.lands}

    def check(ref: str, net: str, x: float, y: float, via: float, drill: float) -> dict:
        arr = arrays[ref]
        lx, ly = arr["part"].to_local(x, y)
        cname = str(board.net_class(net).get("name", "Default"))
        cls = dict(classes.get(cname) or classes["Default"], via_diameter=via, via_drill=drill)
        on = next((b for b in arr["lands"] if b.edge_gap(lx, ly) <= _TOL), None)
        if on is not None and on.net != net:
            return {"fits": False, "margin_mm": None, "in_pad": False, "pad": on.num,
                    "binding": {"rule": "shorting_items", "against": on.num}}
        in_pad = on is not None and math.hypot(lx - on.local_at[0], ly - on.local_at[1]) < 0.01
        probe = on if on is not None else Ball("", (lx, ly), (0.0, 0.0), True, net, cname)
        got = _site(probe, lx, ly, arr["lands"], cls, classes, floors, in_pad=in_pad)
        return {**got, "in_pad": in_pad, "pad": on.num if on is not None else None}

    check.floors = floors
    check.classes = classes
    return check, arrays


def _spec_report(circuit, classes: dict, board_entry: dict,
                 ) -> tuple[dict, dict, dict] | None:
    """``(report with rows, classes in the board's form, floors)`` from a parsed
    spec, or ``None`` when it has no area array. Via holes are held at the
    build's via-only rule (SR-2956); the decap placer reads these sites with it
    too (SR-2986)."""
    from silkrein.core.authoring.board_spec_rules import board_design_rules
    class_of = {n: c for c, v in classes.items() if isinstance(v["nets"], list)
                for n in v["nets"]}
    arrays = _arrays_from_circuit(circuit, class_of)
    if not arrays:
        return None
    from silkrein.core.authoring.component_hole_rule import TRACK_RULE, component_hole_minimum
    from silkrein.core.authoring.via_hole_rule import via_hole_clearance_mm
    floors, source = dict(_KICAD_RULES), "kicad_default"
    if circuit.board is not None:
        floors.update({k: float(v) for k, v in board_design_rules(circuit.board).items()
                       if k in floors})
        source = "build"
    hole_room(floors["min_hole_clearance"], component_hole_minimum(TRACK_RULE, circuit.board),
              via_hole_clearance_mm(circuit.board)).into(floors)
    cls = {n: {"name": n, "track_width": c["track"], "clearance": c["clearance"],
               "via_diameter": c["via"][0], "via_drill": c["via"][1]}
           for n, c in classes.items()}
    planes = sorted({ly for p in board_entry["pours"] for ly in p["layers"]
                     if ly not in ("F.Cu", "B.Cu")}, key=board_entry["layers"].index)
    net_pads = Counter(n.name for n in circuit.nets for _ in n.nodes)
    profile = board_entry.get("fab_profile")
    out = _report(arrays, cls, floors, source, profile, "spec" if profile else "not given",
                  list(board_entry["layers"]), planes,
                  {p["net"] for p in board_entry["pours"]}, net_pads)
    out["_arrays"] = {a.ref: a for a in arrays}
    return out, cls, floors


def spec_bga_escape(circuit, classes: dict, board_entry: dict) -> dict | None:
    """The same report from a parsed spec, for ``describe_placement_context``:
    ``classes`` and ``board_entry`` are that function's own ``net_classes`` and
    ``board``. ``None`` when the spec has no area array. No per-ball rows."""
    got = _spec_report(circuit, classes, board_entry)
    if got is None:
        return None
    out = got[0]
    out.pop("_arrays")
    for part in out["parts"]:
        part.pop("rows")
    return out


# --- SR-2710: where the escape vias will go, for a part placed under the field ----

@dataclass(frozen=True)
class ViaSite:
    """One ball's escape via, in the array's footprint frame: the row's dogbone
    cell centre, or the ball itself when the row's method is ``via_in_pad``."""
    ball: Ball
    at: tuple[float, float]
    in_pad: bool
    method: str                  # the report row's method
    why: str                     # "escape" | "plane" | "decoupled"


def _row_site(row: dict, ball: Ball, need: set[str]) -> ViaSite | None:
    method = row["method"]
    why = ("escape" if method != "top_layer" else "plane" if row["plane_net"]
           else "decoupled" if ball.num in need else None)
    if why is None:
        return None
    if method == "via_in_pad":
        return ViaSite(ball, ball.local_at, True, method, why)
    site = row["dogbone"].get("site_local")
    return ViaSite(ball, tuple(site), False, method, why) if site else None


def spec_via_sites(circuit, need: dict[str, set[str]] | None = None) -> dict[str, dict]:
    """SR-2710 — ``report_bga_escape``'s via sites for every area array of a
    parsed spec, before anything is placed: ``{ref: {"sites": [ViaSite],
    "classes", "floors", "class_of"}}``.

    A ball gets a site when its row takes a via (``dogbone`` / ``via_in_pad``
    / ``blocked``), when its net is poured (a plane ball drops to its plane
    whatever its ring), or when it is in ``need[ref]`` (a ball a back-side
    part has to reach). The rules are the build's: net classes after the
    fab-floor clamp, the board's design rules and fab profile, the pours the
    default build makes."""
    from .placement_context import _board_entry, _net_classes
    classes = _net_classes(circuit)[0]
    board_entry = _board_entry(circuit, pour_power_planes=False, generate_stitching=False)
    got = _spec_report(circuit, classes, board_entry)
    if got is None:
        return {}
    report, cls, floors = got
    class_of = {n: c for c, v in classes.items() if isinstance(v["nets"], list)
                for n in v["nets"]}
    out = {}
    for part in report["parts"]:
        arr = report["_arrays"][part["ref"]]
        by_num = {b.num: b for b in arr.balls}
        want = set((need or {}).get(part["ref"], ()))
        sites = [s for r in part["rows"]
                 if (s := _row_site(r, by_num[r["pad"]], want)) is not None]
        out[part["ref"]] = {"sites": sites, "classes": cls, "floors": floors,
                            "class_of": class_of}
    return out


def site_conflicts(sites: list[ViaSite], lands: list[Ball], classes: dict,
                   floors: dict) -> list[tuple[ViaSite, dict]]:
    """The sites ``lands`` (pads of another net, in the array's frame) would
    take from their ball, with the binding rule: :func:`_site`'s arithmetic,
    so a pose this passes is one ``report_bga_escape`` agrees with."""
    out = []
    for site in sites:
        cls = classes.get(site.ball.cls) or classes["Default"]
        got = _site(site.ball, site.at[0], site.at[1], lands, cls, classes, floors,
                    in_pad=site.in_pad)
        if not got["fits"]:
            out.append((site, got["binding"]))
    return out


_SUMMARY_KEYS = ("ref", "footprint", "at", "pitch_mm", "pad_mm", "balls_to_escape", "verdict",
                 "by_method", "blocked", "via_in_pad_only")


def summarize(report: dict) -> dict:
    """The part of a report a placement check or a spec description carries:
    one line per array, the located warnings, no per-ball rows."""
    parts = []
    for p in report["parts"]:
        row = {k: p[k] for k in _SUMMARY_KEYS}
        row["dogbone"] = {c: {"fits": n["dogbone"]["fits"], "margin_mm": n["dogbone"]["margin_mm"],
                              "binding": n["dogbone"]["binding"], "via": [n["rules"]["via"],
                                                                          n["rules"]["drill"]]}
                          for c, n in p["nominal"].items()}
        row["layers"] = {k: p["layers"].get(k) for k in (
            "signal_layers_needed", "signal_layers_available", "fits", "reason",
            "estimate", "signal_layers_needed_for_the_rest")}
        parts.append(row)
    return {"fab_profile": report["fab_profile"], "parts": parts,
            "warnings": report["warnings"], "detail": "report_bga_escape"}


class LayoutEscapePlanner:
    """Layout's implementation of core's ``escape_plan.EscapePlanner`` (SR-3089):
    the three reads the router's fanout makes of the escape plan. Each method
    looks its function up when called, so it always runs this module's code."""

    def read_placed_board(self, pcb: Path) -> PlacedBoard:
        return read_placed_board(pcb)

    def report_bga_escape(self, pcb: Path, *, fab_profile: str | None,
                          board: PlacedBoard) -> dict:
        return report_bga_escape(pcb, fab_profile=fab_profile, board=board)

    def via_site_checker(self, pcb: Path, *, board: PlacedBoard):
        return via_site_checker(pcb, board=board)


# Fanout finds the plan through core; importing this module registers it.
escape_plan.register(LayoutEscapePlanner())

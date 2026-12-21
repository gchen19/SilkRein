"""Spec ``draw`` v3 — POSE A PART, not just what hangs off one (SR-1556).

The ``draw`` surface (SR-693, epic SR-1203) could hang 2-pin passives off one
anchor pin, but the IC or connector they hang off stayed wherever the generic
placer put it. A ``place`` entry says where a part goes, relative to another
part or to the sheet::

    "draw": [
      {"place": "U2", "relative_to": "U1", "side": "right", "gap_mm": 12.7,
       "align": "pin:U1.4=U2.1", "rotation": 0},
      {"place": "J1", "relative_to": "sheet", "side": "left", "rotation": 90}
    ]

reads: U2's ink box (body + pin tips) sits ``gap_mm`` right of U1's, with
U1 pin 4 and U2 pin 1 on one row; J1 stands, turned 90°, ``gap_mm`` beyond the
left extreme of everything else.

Where it acts, and why there (the issue's "fixed obstacle, not a post-solve
correction"):

1. **Before placement** — the part's ``rotation`` / ``mirror`` are applied, so
   the placer's keepout halves are the placed part's own.
2. **Inside the solve** — ``solve_layout(rigid=...)`` holds the part at its
   leader + offset (or on the sheet edge) every iteration; the part and its
   chain of references move as ONE rigid body under the forces on all of
   them, so the generic placer fills around it instead of a later pass
   shoving neighbours off it.
3. **After the recentre/snap, before Layer-2** — the exact pose is re-asserted
   on the grid from the leader's final position (block packing and the snap
   are not rigid-aware), and any TRUE body overlap that left is settled with
   the SR-951 repair: the placed part is authoritative, the other body yields.
   The Layer-2 recognizers and chain poses then run against the placed frame,
   so a chain anchored on a placed part reads where that part now is.
4. **In ``apply_templates``** — the ``user_pose`` primitive emits the pose as a
   placement with no nets, which (a) freezes it against every downstream mover
   like any posed ref and (b) runs it through the SR-1205 gate: a recognizer
   that re-placed the part wins unless the entry says ``"override": true``, in
   which case that recognizer's nets through the part are retracted (SR-1192).

5. **On the final frame** — ``gap_mm`` is a MINIMUM between two boxed
   subsystems (SR-2517): an entry that hangs one boxed cluster off another so
   close that their drawn frames intersect has its gap widened by the overlap
   and the run re-entered (``cluster_clearance``); the build reports it as a
   ``draw`` anomaly on that entry.

Contracts, inherited: default-absent ⇒ byte-identical (no ``place`` entry ⇒
nothing here runs); a placement moves a part and never draws a wire, so it can
neither short nor open a net; a malformed entry declines loudly and changes
nothing.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace

from ..sch.geometry import body_world_bbox, pin_world_position
from ._util import _GRID_MM, _emitted_pads, _lib_id
from .draw_keys import place_keys_error

_XY = tuple[float, float]

SIDES = ("left", "right", "above", "below")
#: default ink-box-to-ink-box gap (mm) — the issue's worked example.
DEFAULT_GAP_MM = 12.7


@dataclass(frozen=True)
class PlaceIntent:
    """One validated ``place`` entry."""

    index: int
    ref: str
    relative_to: str | None           # None ⇒ the sheet
    side: str
    gap_mm: float
    #: ``((leader_ref, pad), (placed_ref, pad))`` — the pin pair put on one
    #: row (left/right) or one column (above/below).
    align: tuple[tuple[str, str], tuple[str, str]] | None
    rotation: float | None
    mirror: str | None
    override: bool
    #: SR-1565 opt-in: pull the host's EXCLUSIVE satellites into the same rigid
    #: body so they ride with it. Default off ⇒ byte-identical.
    carry: bool = False


def is_place_entry(entry) -> bool:
    return isinstance(entry, dict) and "place" in entry


def _pin_pair(s, parts, catalog):
    """``"REF.PIN"`` → ``(ref, pad)`` for a pin the part really has."""
    if not isinstance(s, str) or "." not in s:
        return None
    ref, pad = (t.strip() for t in s.rsplit(".", 1))
    part = parts.get(ref)
    if part is None or not pad:
        return None
    try:
        pads = {str(p) for p in catalog.pin_numbers(_lib_id(part))}
    except Exception:
        return None
    return (ref, pad) if pad in pads else None


def _entry_error(entry) -> str | None:
    """The entry as a whole: a stubbed decline, a mixed kind, or a key outside
    the grammar."""
    if entry.get("_declined"):
        # stubbed by glue's re-run after the SR-1205 gate declined it (SR-1556)
        return str(entry["_declined"])
    if "anchor" in entry or "chain" in entry:
        return "an entry is a 'place' or an 'anchor'/'chain' pose, not both"
    # SR-2138: a key outside the grammar declines BEFORE any other check, so the
    # reason names the key the author wrote (``at_mm`` used to decline as
    # "'relative_to' None ...", and ``offset_mm`` posed without the offset).
    return place_keys_error(entry)


def _refs_error(entry, parts, taken) -> str | None:
    """What is placed, relative to what."""
    if err := _entry_error(entry):
        return err
    ref, rel = entry.get("place"), entry.get("relative_to")
    if not isinstance(ref, str) or ref not in parts:
        return f"'place' {ref!r} is not a part in the spec"
    if ref in taken:
        return f"'place' {ref}: already placed by draw[{taken[ref]}]"
    if not isinstance(rel, str) or rel == ref or (rel != "sheet" and rel not in parts):
        return (f"'relative_to' {rel!r} must be another part in the spec or "
                f"\"sheet\" (a part cannot be placed relative to itself)")
    return None


def _shape_error(entry) -> str | None:
    """``side`` / ``gap_mm`` / ``rotation`` / ``mirror``."""
    side, gap = entry.get("side"), entry.get("gap_mm", DEFAULT_GAP_MM)
    rot, mir = entry.get("rotation"), entry.get("mirror")
    if side not in SIDES:
        return f"'side' must be one of {list(SIDES)}, not {side!r}"
    if isinstance(gap, bool) or not isinstance(gap, (int, float)) or gap < 0 \
            or not math.isfinite(gap):
        return f"'gap_mm' must be a non-negative number, not {gap!r}"
    if rot is not None and (isinstance(rot, bool) or rot not in (0, 90, 180, 270)):
        return f"'rotation' must be 0, 90, 180 or 270, not {rot!r}"
    if mir not in (None, "x", "y"):
        return f"'mirror' must be \"x\" or \"y\", not {mir!r}"
    if entry.get("carry") not in (None, True, False):
        return f"'carry' must be true or false, not {entry['carry']!r}"
    return None


def _align(entry, parts, catalog):
    """``((rel, pad), (ref, pad))``, ``None`` when absent, or the decline
    reason."""
    a, ref, rel = entry.get("align"), entry["place"], entry["relative_to"]
    if a is None:
        return None
    if rel == "sheet":
        return "'align' lines up a pin pair — it needs a part to align to, not the sheet"
    if not isinstance(a, str) or not a.startswith("pin:") or a.count("=") != 1:
        return f"'align' must read \"pin:{rel}.N={ref}.M\", not {a!r}"
    left, right = (_pin_pair(t, parts, catalog) for t in a[4:].split("="))
    pair = {p[0]: p for p in (left, right) if p is not None}
    if left is None or right is None or set(pair) != {rel, ref}:
        return f"'align' {a!r} must pair a pin of {rel} with a pin of {ref}"
    return (pair[rel], pair[ref])


def _validate(i, entry, parts, catalog, taken):
    """A :class:`PlaceIntent`, or the decline reason."""
    err = _refs_error(entry, parts, taken) or _shape_error(entry)
    if err:
        return err
    align = _align(entry, parts, catalog)
    if isinstance(align, str):
        return align
    rel, rot = entry["relative_to"], entry.get("rotation")
    return PlaceIntent(index=i, ref=entry["place"],
                       relative_to=None if rel == "sheet" else rel,
                       side=entry["side"],
                       gap_mm=float(entry.get("gap_mm", DEFAULT_GAP_MM)), align=align,
                       rotation=None if rot is None else float(rot),
                       mirror=entry.get("mirror"), override=bool(entry.get("override")),
                       carry=bool(entry.get("carry")))


def parse_places(draw, parts, catalog) -> tuple[list[PlaceIntent], list[tuple[int, str]]]:
    """Validate every ``place`` entry of a spec ``draw`` list.

    Returns ``(intents, declines)``: intents in LEADER-FIRST order (a part
    placed relative to another placed part comes after it, whatever order the
    list says), declines as ``(index, reason)``. A cycle of relative
    placements declines every entry on it. Non-``place`` entries are ignored
    — they are the chain poses' business."""
    intents: dict[str, PlaceIntent] = {}
    declines: list[tuple[int, str]] = []
    taken: dict[str, int] = {}
    for i, entry in enumerate(draw or ()):
        if not is_place_entry(entry):
            continue
        got = _validate(i, entry, parts, catalog, taken)
        if isinstance(got, str):
            declines.append((i, got))
            continue
        taken[got.ref] = i
        intents[got.ref] = got
    # Leader-first: an entry is ready once its reference is the sheet, a part
    # nobody places, or a part already ordered. What never becomes ready is on
    # (or hangs off) a cycle.
    ordered: list[PlaceIntent] = []
    pending = sorted(intents.values(), key=lambda it: it.index)
    progress = True
    while pending and progress:
        progress = False
        for it in list(pending):
            rel = it.relative_to
            if rel is None or rel not in intents or any(o.ref == rel for o in ordered):
                ordered.append(it)
                pending.remove(it)
                progress = True
    loop = sorted(o.ref for o in pending)
    declines.extend(
        (it.index, f"'place' {it.ref}: relative placements form a cycle through {loop}")
        for it in pending)
    declines.sort()
    return ordered, declines


def orient(parts: dict, intents) -> None:
    """Apply each intent's ``rotation`` / ``mirror`` to ``parts`` in place —
    before the placer reads a part's extents, so the keepout it reserves is
    the placed part's own."""
    for it in intents:
        p = parts[it.ref]
        if it.rotation is not None:
            p = replace(p, rotation_deg=it.rotation)
        if it.mirror is not None:
            p = replace(p, mirror=it.mirror)
        parts[it.ref] = p


def ink_box(part, catalog, at: _XY | None = None) -> tuple[float, float, float, float]:
    """``(x0, y0, x1, y1)`` of the body plus every emitted pin tip — the box a
    ``gap_mm`` is measured between. Relative to ``at`` (default: the origin,
    so the box is the part's LOCAL extent at its rotation/mirror)."""
    at = (0.0, 0.0) if at is None else at
    p = replace(part, at_mm=at)
    xs: list[float] = []
    ys: list[float] = []
    try:
        x0, y0, x1, y1 = body_world_bbox(p, _lib_id(p), catalog)
        xs += [x0, x1]
        ys += [y0, y1]
    except Exception:
        pass
    try:
        pads = _emitted_pads(p, catalog)
    except Exception:
        pads = []
    for pad in pads:
        try:
            wx, wy = pin_world_position(p, str(pad), catalog)[:2]
        except Exception:
            continue
        xs.append(wx)
        ys.append(wy)
    if not xs:
        return (at[0] - 5.0, at[1] - 5.0, at[0] + 5.0, at[1] + 5.0)
    return (min(xs), min(ys), max(xs), max(ys))


def _snap_away(v: float, direction: float) -> float:
    """Snap to the grid, rounding AWAY in ``direction`` so a gap can only grow."""
    cells = v / _GRID_MM
    n = math.ceil(cells - 1e-9) if direction > 0 else math.floor(cells + 1e-9)
    return n * _GRID_MM


def _snap(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


def offset(intent: PlaceIntent, parts: dict, catalog) -> _XY:
    """Leader-relative ``(dx, dy)`` of the placed part's origin — rotation- and
    mirror-aware, grid-snapped (away from the leader on the gap axis). A
    function of the two parts' orientations only, never of where they are, so
    the solver can hold it rigid while the leader moves."""
    lead, part = parts[intent.relative_to], parts[intent.ref]
    L = ink_box(lead, catalog)
    F = ink_box(part, catalog)
    horizontal = intent.side in ("left", "right")
    if intent.align is not None:
        (_lr, lp), (_fr, fp) = intent.align
        lw = pin_world_position(replace(lead, at_mm=(0.0, 0.0)), lp, catalog)
        fw = pin_world_position(replace(part, at_mm=(0.0, 0.0)), fp, catalog)
        cross = (lw[1] - fw[1]) if horizontal else (lw[0] - fw[0])
    elif horizontal:
        cross = (L[1] + L[3]) / 2.0 - (F[1] + F[3]) / 2.0
    else:
        cross = (L[0] + L[2]) / 2.0 - (F[0] + F[2]) / 2.0
    g = intent.gap_mm
    if intent.side == "right":
        along = _snap_away(L[2] + g - F[0], 1.0)
    elif intent.side == "left":
        along = _snap_away(L[0] - g - F[2], -1.0)
    elif intent.side == "below":
        along = _snap_away(L[3] + g - F[1], 1.0)
    else:
        along = _snap_away(L[1] - g - F[3], -1.0)
    cross = _snap(cross)
    return (along, cross) if horizontal else (cross, along)


def rigid_rules(intents, parts, catalog) -> list[tuple]:
    """``solve_layout(rigid=...)`` rules, leader-first."""
    out: list[tuple] = []
    for it in intents:
        if it.relative_to is None:
            out.append((it.ref, None, (it.side, it.gap_mm)))
        else:
            out.append((it.ref, it.relative_to, offset(it, parts, catalog)))
    return out


def _carried(intents, root: str) -> set:
    """Every part riding (transitively) on ``root``."""
    out, todo = set(), [root]
    while todo:
        cur = todo.pop()
        for it in intents:
            if it.relative_to == cur and it.ref not in out:
                out.add(it.ref)
                todo.append(it.ref)
    return out


def reassert(parts: dict, intents, catalog, circuit=None) -> dict[str, tuple[_XY, float]]:
    """Put every placed part EXACTLY at its pose on the grid, leader-first,
    from the leaders' final positions; returns ``{ref: (xy, rot)}``.

    The solve held the relation, but block packing and the per-part grid snap
    after it are not rigid-aware — this is the last word before Layer-2.

    SR-1565: carried satellites ride the host's FINAL correction too — a cluster
    that rode the solve only to be torn off here would have been carried for
    nothing. They are returned alongside the placed parts, so the caller's
    overlap settle treats them as posed."""
    carry = carried(intents, circuit) if circuit is not None else {}
    pre = {h: parts[h].at_mm for h in carry if h in parts}
    out: dict[str, tuple[_XY, float]] = {}
    for it in intents:
        part = parts[it.ref]
        if it.relative_to is not None:
            dx, dy = offset(it, parts, catalog)
            lx, ly = parts[it.relative_to].at_mm
            xy = (_snap(lx) + dx, _snap(ly) + dy)
        else:
            skip = _carried(intents, it.ref) | {it.ref}
            boxes = [ink_box(p, catalog, p.at_mm) for r, p in parts.items() if r not in skip]
            F = ink_box(part, catalog)
            x, y = _snap(part.at_mm[0]), _snap(part.at_mm[1])
            if boxes:
                g = it.gap_mm
                if it.side == "left":
                    x = _snap_away(min(b[0] for b in boxes) - g - F[2], -1.0)
                elif it.side == "right":
                    x = _snap_away(max(b[2] for b in boxes) + g - F[0], 1.0)
                elif it.side == "above":
                    y = _snap_away(min(b[1] for b in boxes) - g - F[3], -1.0)
                else:
                    y = _snap_away(max(b[3] for b in boxes) + g - F[1], 1.0)
            xy = (x, y)
        parts[it.ref] = replace(part, at_mm=xy)
        out[it.ref] = (xy, float(part.rotation_deg))
    for host, kids in carry.items():
        if host not in pre:
            continue
        dx, dy = parts[host].at_mm[0] - pre[host][0], parts[host].at_mm[1] - pre[host][1]
        for kid in kids:
            if kid not in parts:
                continue
            if dx or dy:
                kx, ky = parts[kid].at_mm
                parts[kid] = replace(parts[kid], at_mm=(_snap(kx + dx), _snap(ky + dy)))
            out[kid] = (parts[kid].at_mm, float(parts[kid].rotation_deg))
    return out


def _box_hit(box, wires) -> bool:
    """Does any wire segment run through the INTERIOR of ``box``?"""
    x0, y0, x1, y1 = box
    for (ax, ay), (bx, by) in wires:
        if max(ax, bx) <= x0 or min(ax, bx) >= x1 or max(ay, by) <= y0 or min(ay, by) >= y1:
            continue
        return True
    return False


def follow(index: int, entry: dict, parts: dict, catalog, lead_pose, occupied: dict,
           wires=()) -> tuple[_XY | None, str | None]:
    """SR-1858: where a ``place`` entry puts its part once its leader has MOVED.

    Glue resolves a placement before the solve and re-asserts it before
    Layer-2. A chain pose (or a recognizer) that then re-places the leader left
    the placed part standing off the leader's OLD position — `place SW1
    relative_to R6` came out wherever R6 had been before its chain ran.

    ``lead_pose`` is the leader's ``(xy, rot)`` now; ``occupied`` is every
    other part's ink box at its current pose; ``wires`` the segments drawn so
    far. Returns ``(xy, None)`` — the same leader-relative offset the solve
    held, taken from the leader's new pose — or ``(None, why)`` when the spot
    is taken: nothing here may move anybody else, so a blocked follow keeps the
    part where it stands and the caller says so."""
    it = _validate(index, entry, parts, catalog, {})
    if isinstance(it, str) or it.relative_to is None:
        return None, "not a part-relative placement"
    if it.carry:
        return None, "the entry carries its satellites, which are not re-placed"
    lead = replace(parts[it.relative_to], at_mm=lead_pose[0], rotation_deg=lead_pose[1])
    dx, dy = offset(it, {it.relative_to: lead, it.ref: parts[it.ref]}, catalog)
    xy = (_snap(lead.at_mm[0]) + dx, _snap(lead.at_mm[1]) + dy)
    x0, y0, x1, y1 = box = ink_box(parts[it.ref], catalog, xy)
    for ref in sorted(occupied):
        o = occupied[ref]
        if o[0] < x1 and x0 < o[2] and o[1] < y1 and y0 < o[3]:
            return None, f"the spot beside it is taken by {ref}"
    if _box_hit(box, wires):
        return None, "a drawn wire runs through the spot beside it"
    return xy, None


#: A net member further than this from the part it shares a net with is worth
#: naming (mm). ~2 inches: far enough that the connection ships as a pair of
#: labels across the sheet rather than a readable wire.
SPAN_REPORT_MM = 50.8


def span_report(parts: dict, circuit, placed, *, threshold_mm: float = SPAN_REPORT_MM
                ) -> list[dict]:
    """SR-1565: which nets does a placement leave STRETCHED, and how far?

    A ``place`` is a trade and the engine should say so. Measured on sonde_u:
    placing U2 left of U1 and J1 above it collapses six DB25 fan-out nets from
    ~100 mm to 6.4 mm and grows three P1/J2 nets by ~90 mm — a good bargain,
    but nothing in the output said either half of it. The legibility lex cannot:
    it prices a long label-connected net cheaply, so the sheet still read
    IMPROVED at (0,23,2,27) while three pull-ups shipped ~100 mm from the part
    they decouple. Only the render showed it.

    So this REPORTS, it does not repair. The repair everyone reaches for first
    — "carry the placed part's satellites with it" — does not survive the
    carrier it was proposed for: of sonde_u's supposed satellites, R5 has no
    signal net at all (VCC + GND only), R2/C3/R14 share ``Net-(U1A-O)`` with U1
    as much as with U2, and R14 also ties to P1/J2 on the far side. There is no
    membership to optimise, only a trade to make visible.

    Returns ``[{ref, net, furthest, mm}, ...]`` — per placed ref, each SIGNAL
    spec net it sits on whose furthest fellow member ended more than
    ``threshold_mm`` away, worst first. Body-centre distance, which is the
    honest granularity here: the point is "this connection crosses the sheet",
    not a pin-exact length.

    Power/ground nets are EXCLUDED, and that is not a detail: on sonde_u they
    are three of the four things a rail-blind version reported (GND at 128 mm,
    GND again, VCC at 107 mm) against one real finding. A rail spanning the
    sheet is normal and is not drawn as a cross-sheet connection at all — it
    ships as a power glyph at each pin — so reporting it is both noise and a
    false statement about what was emitted.
    """
    from ..sch.power_symbols import power_symbol_for

    out: list[dict] = []
    for ref in sorted(placed):
        part = parts.get(ref)
        if part is None or part.at_mm is None:
            continue
        px, py = part.at_mm
        for net in getattr(circuit, "nets", []) or []:
            if power_symbol_for(net.name):
                continue
            members = {str(r) for r, _p in net.nodes}
            if ref not in members:
                continue
            far, far_d = None, 0.0
            for m in sorted(members - {ref}):
                other = parts.get(m)
                if other is None or other.at_mm is None:
                    continue
                d = math.hypot(other.at_mm[0] - px, other.at_mm[1] - py)
                if d > far_d:
                    far, far_d = m, d
            if far is not None and far_d > threshold_mm:
                out.append({"ref": ref, "net": net.name, "furthest": far,
                            "mm": round(far_d, 2)})
    out.sort(key=lambda r: (-r["mm"], r["ref"], r["net"]))
    return out


def satellites(circuit, host: str) -> list[str]:
    """The 2-pin parts whose signal nets are confined to ``host`` — its
    EXCLUSIVE companions, the only ones that can honestly be said to belong
    to it (SR-1565).

    "Exclusive" is doing real work here. On sonde_u the parts that looked
    stranded were not satellites at all: R5 has no signal net (VCC + GND
    only), and R2/C3/R14 share ``Net-(U1A-O)`` with U1 as much as with U2.
    Carrying a SHARED part would fight the other host it belongs to, and a
    rail-only part has no affinity to carry. Corpus-wide this finds 178
    satellites over 75 hosts in 57 of 110 fixtures, so the relation is
    common — it just is not what sonde_u's residue was made of.
    """
    from ..sch.power_symbols import power_symbol_for

    pins: dict[str, int] = {}
    nets_of: dict[str, list] = {}
    for net in getattr(circuit, "nets", []) or []:
        for r, _p in net.nodes:
            pins[str(r)] = pins.get(str(r), 0) + 1
            nets_of.setdefault(str(r), []).append(net)
    def _is_satellite(ref: str, nets: list) -> bool:
        if ref == host or pins.get(ref, 0) != 2:
            return False
        signal = [n for n in nets if not power_symbol_for(n.name)]
        if not signal:
            return False                  # rail-only: no affinity to anybody
        return {str(m) for n in signal for m, _p in n.nodes if str(m) != ref} == {host}

    return sorted(ref for ref, nets in nets_of.items() if _is_satellite(ref, nets))


def carried(intents, circuit) -> dict[str, list[str]]:
    """``{placed ref: [satellite, ...]}`` for the entries that asked to carry.
    A satellite already placed by another entry stays its own — an explicit
    ``place`` outranks being swept along as somebody's companion."""
    explicit = {it.ref for it in intents}
    out: dict[str, list[str]] = {}
    for it in intents:
        if not it.carry:
            continue
        kids = [s for s in satellites(circuit, it.ref) if s not in explicit]
        if kids:
            out[it.ref] = kids
    return out


def satellite_rules(intents, circuit, node_pos: dict) -> list[tuple]:
    """Extra ``solve_layout(rigid=...)`` rules so a carried satellite rides on
    its host, keeping the arrangement the placer chose for it.

    ``node_pos`` must be a SOLVED layout — the caller runs a free reference
    solve and passes its result. It must NOT be the seeds: a spec with no
    authored positions seeds every part at the same point (measured on
    lm2662: U1/C1/C2/C3 all at (100.0, 50.0)), so seed-relative offsets are
    all ``(0, 0)`` and the "carry" pins every companion onto the host's centre
    — 0.0 mm centre-to-centre, the cap drawn on top of the IC body. The seeds
    are a starting guess; only a solve is an arrangement.

    A placement is a statement about the HOST, not an invitation to re-arrange
    its decoupling, which is why the offsets are taken rather than invented.
    """
    out: list[tuple] = []
    for host, kids in carried(intents, circuit).items():
        if host not in node_pos:
            continue
        hx, hy = node_pos[host]
        out.extend((kid, host, (node_pos[kid][0] - hx, node_pos[kid][1] - hy))
                   for kid in kids if kid in node_pos)
    return out


def solve_placed(solve_layout, intents, parts, catalog, circuit, nodes, edges, flow, *,
                 align, diag=None, extra_rigid=()) -> dict:
    """The placement solve with every ``place`` entry held rigid (SR-1556), plus —
    for an entry that asked to ``carry`` (SR-1565) — its exclusive satellites.

    The satellites' arrangement comes from a FREE REFERENCE SOLVE, never from
    the seeds (see :func:`satellite_rules`): solving once without the placement
    gives the layout the placer would have chosen, and riding on THOSE offsets
    preserves it. Measured: an exclusive satellite usually follows anyway
    (mcu_dec_bank, bq25622 — +0.0 mm at a 74 mm host move), but not always
    (tps25810's R1/R2 strand +59/+61 mm, lm2662's C1 +43 mm). The reference
    solve runs only when an entry carries; without one ⇒ no extra rules ⇒
    byte-identical. ``solve_layout`` is passed in: the placer imports nothing
    from here and this module imports nothing from the placer."""
    rigid = rigid_rules(intents, parts, catalog) + list(extra_rigid)   # #405: pins
    if carried(intents, circuit):
        reference = solve_layout(nodes, edges, flow, align_constraints=align)
        rigid += satellite_rules(intents, circuit, reference)
    return solve_layout(nodes, edges, flow, align_constraints=align,
                        rigid=rigid or None, diag=diag)

"""SR-3383 — a foreign wire drawn across a small part's lead.

A *lead* is the line from one of a small part's pin tips to the part's origin
(its body centre for a passive). On ``opamp_difference`` with Cvn seated at the
op-amp's pin 4 (``open_lanes`` ``Cvn:7.62,1.27``) the OUT wire runs straight
across Cvn's lower lead, between the capacitor plate and the pin tip: the sheet
reads as V- tied to OUT. KiCad connects nothing there and the netlist is right,
and no kind prices it — ``wire_over_pin_stub`` is scoped to the ``PIN_STUB``
obstacles of >=3-pin symbols (a two-pin part's pins are not obstacles), the
wire-vs-body kinds stop at the body box, which ends where the pin starts, and
``wire_through_foreign_pin`` needs the wire through the TIP. That sheet reads
(0, 1, 0, 4) in the selector and ink lenses with nothing naming it.

The geometry is :func:`lead_hits`, the one test ``open_lanes.wires_through_leads``
(the SR-3166 step guard that refused that sheet) also counts with, so the guard and
this detector agree on every lead they both see: a wire of another net whose
segment box meets the lead's box. The guard reads the in-memory build; this
reads the serialized sheet:

* a part is *small* when the spec gives it at most :data:`MAX_PINS` connected
  pins (the guard's ``_MAX_PINS``), its tip is the pool's ``PIN_TIP`` and its
  origin the ``BODY`` obstacle's anchor (the symbol's ``(at …)``);
* a pin's net is the spec's; a wire's nets are the names reachable over its
  endpoint-connected run — labels and power glyphs (``_infer_wire_nets``) and the
  spec nets of the pin tips the run ends on. A wire with no such name is not
  judged (the guard always knows its wire's net; here an unnamed run is
  ambiguous, so it is left out rather than guessed);
* a wire foreign to the lead carries names, none of them the lead's net;
* only a STRAIGHT lead is judged (tip and origin on one axis — every two-pin
  passive). A connector stand-in (``Conn_01x03`` for a regulator or a FET) has
  its origin at the body centre, off its pins' axis, so tip-to-origin is a
  diagonal and its box a rectangle that holds the neighbouring pin's own wire:
  on main's 101 routine goldens every one of the 30 firings such leads gave was
  that neighbour, none a wire across a lead. The guard still counts them; it
  compares a step with the sheet before it, so a constant count cancels there.

Only the stretch between the pin tip and the body counts — the issue's defect
(:func:`on_pin_line`): a wire through the tip itself is
``wire_through_foreign_pin``'s, one through the body box is priced by the body
kinds (``wire_through_body`` and family), and counting them here again
double-charged every body crossing on the ``good_placement`` hand references
(tps61088: one COMP run through R2, C3 and R3, five leads). The guard counts
the whole tip-to-origin line; on a straight lead the detector's hits are a
subset of the guard's.

One HARD ``wire_through_lead`` per lead (every foreign wire across it listed in
``items``), located where the first of them meets the lead. HARD, the
``wire_along_own_pin`` rung: a line across a part's lead reads as joining it,
but the drawing says what the netlist says (it is not the ERC-invisible bond
of ``wire_through_foreign_pin``, LETHAL). The >=3-pin twin,
``wire_over_pin_stub``, is LETHAL for an IC's pin column, where the stub is a
keep-out every router respects. Measured on main's 101 routine goldens
(SR-3383): 4 sheets carry it (bq25622, crystal_rotated, lt8640s, max38641), each
eyeballed — a foreign wire across a capacitor's lead beside its plate.

REPORTER, the ``wire_along_own_pin`` shape: ``score_schematic(
detect_wire_through_lead=True)`` runs it, which the eyeball lens does
(``schematic_inspect.EYEBALL_SCORE_KWARGS`` and ``corpus_render.diagnose``'s
default ink frame). ``detect_wire_through_lead=None`` (``score_schematic``'s
default, and the ``diagnose(..., ink_overlaps=False)`` frame) follows
:data:`IN_SHIP_FRAMES`, OFF: the production scorer and the selector's frame do
not price it. Measured both ways through production ``golden.select_combo`` on
the 101 goldens: OFF moves no selection; ON moves 8, and only crystal_rotated
loses the kind while tps546c25 gains one (ink HARD 3 -> 6) and tps546c23 and
opamp_inverter read worse in the ink lens — the legacy selector frame trades it
for kinds it cannot see. The SR-126 guard's ink clause (SR-2481) and ``open_lanes``'s
``shipped_tiers_held`` read the ink lens, so a step that buys this HARD is
refused there.
"""
from __future__ import annotations

from collections.abc import Iterable

from .boundary_score_model import Tier, Violation, ViolationKind, _wire_endpoints
from .obstacle_pool import Kind, ObstaclePool

#: A/B switch (SR-3383). ``True``: ``score_schematic``'s default and the
#: ``diagnose(..., ink_overlaps=False)`` frame price it too — the production
#: scorer and the selector's frame. ``False``: the ink / eyeball lens only.
IN_SHIP_FRAMES: bool = False

#: A part with more connected pins than this is not *small* (``open_lanes._MAX_PINS``).
MAX_PINS = 3

_EPS = 1e-6
#: How far off one axis a lead may be and still be :func:`straight`.
STRAIGHT_TOL_MM = 0.01
#: :func:`on_pin_line`: how near the tip / how deep inside the body box a meet
#: point is still the tip's / the body's, not the pin line's.
ON_TOL_MM = 0.05


def straight(tip, origin) -> bool:
    """The lead runs along one axis (tip and origin share x or y)."""
    return abs(tip[0] - origin[0]) <= STRAIGHT_TOL_MM or abs(tip[1] - origin[1]) <= STRAIGHT_TOL_MM


def lead_hits(leads: Iterable, wires: Iterable, *,
              straight_only: bool = False) -> list[tuple[int, int]]:
    """``[(lead index, wire index)]`` — each wire drawn across each lead.

    ``leads`` are ``(tip, origin, net)``, ``wires`` are ``(a, b, nets)`` with
    ``nets`` a collection of net names (empty: not judged). A wire is across a
    lead when it is foreign (``nets`` non-empty and without the lead's net) and
    its segment box meets the lead's box, a shared point included; only a lead of
    zero length (tip on the origin) is exempt where the wire passes the tip.
    This is ``open_lanes.wires_through_leads``'s test, factored out so the step
    guard and the scorer agree. ``straight_only`` skips a lead that is not
    :func:`straight`: its box is a rectangle, not a line (see the module
    docstring)."""
    wires = list(wires)
    out: list[tuple[int, int]] = []
    for i, ((tx, ty), (cx, cy), net) in enumerate(leads):
        if straight_only and not straight((tx, ty), (cx, cy)):
            continue
        x0, x1, y0, y1 = min(tx, cx), max(tx, cx), min(ty, cy), max(ty, cy)
        for j, (a, b, nets) in enumerate(wires):
            if not nets or net in nets:
                continue
            wx0, wx1 = sorted((a[0], b[0]))
            wy0, wy1 = sorted((a[1], b[1]))
            if (wx0 <= x1 + _EPS and wx1 >= x0 - _EPS and wy0 <= y1 + _EPS
                    and wy1 >= y0 - _EPS
                    and not (wx0 <= tx <= wx1 and wy0 <= ty <= wy1
                             and x1 - x0 < _EPS and y1 - y0 < _EPS)):
                out.append((i, j))
    return out


def _meet(lead, wire) -> tuple[float, float]:
    """Centre of where the wire's box meets the lead's box (the location)."""
    (tx, ty), (cx, cy), _n = lead
    a, b, _ns = wire
    x0 = max(min(tx, cx), min(a[0], b[0]))
    x1 = min(max(tx, cx), max(a[0], b[0]))
    y0 = max(min(ty, cy), min(a[1], b[1]))
    y1 = min(max(ty, cy), max(a[1], b[1]))
    return ((x0 + x1) / 2.0, (y0 + y1) / 2.0)


def pool_leads(pool: ObstaclePool, pin_nets: dict) -> list[tuple]:
    """``[(tip, origin, net, tip uuid, body box)]`` for every connected pin of a
    small part (at most :data:`MAX_PINS` spec pins) whose body the pool holds."""
    count: dict[str, int] = {}
    for key in pin_nets:
        ref = key.rsplit(".", 1)[0]
        count[ref] = count.get(ref, 0) + 1
    bodies = {b.uuid: b for b in pool.iter_kind(Kind.BODY)}
    out: list[tuple] = []
    for tip in pool.iter_kind(Kind.PIN_TIP):
        net = pin_nets.get(tip.name)
        if net is None or tip.name.startswith("#"):
            continue
        if count.get(tip.name.rsplit(".", 1)[0], 0) > MAX_PINS:
            continue
        body = bodies.get(tip.uuid.split("/", 1)[0])
        if body is None:
            continue
        out.append((tip.anchor, body.anchor, net, tip.uuid, body.bbox))
    return out


def pool_wire_nets(pool: ObstaclePool, pin_nets: dict) -> list[tuple]:
    """``[(a, b, nets, wire uuid)]`` — every Manhattan wire with the names its
    endpoint-connected run carries: labels and power glyphs at its ends
    (``_infer_wire_nets``) and the spec nets of the pin tips the run ends on."""
    from .boundary_score_wires import _build_wire_connectivity, _infer_wire_nets
    conn = _build_wire_connectivity(pool)
    parent, find, wires_with_keys = conn
    named = _infer_wire_nets(pool, conn)
    by_root: dict = {}
    for tip in pool.iter_kind(Kind.PIN_TIP):
        net = pin_nets.get(tip.name)
        key = (round(tip.anchor[0], 3), round(tip.anchor[1], 3))
        if net is not None and key in parent:
            by_root.setdefault(find(key), set()).add(net)
    out: list[tuple] = []
    for wire, ka, _kb in wires_with_keys:
        ends = _wire_endpoints(wire)
        if ends is None:
            continue
        nets = set(named.get(wire.uuid, ())) | by_root.get(find(ka), set())
        out.append((ends[0], ends[1], frozenset(nets), wire.uuid))
    return out


def detect_wires_through_leads(pool: ObstaclePool, pin_nets: dict) -> list[Violation]:
    """HARD ``wire_through_lead`` per (small part's lead, foreign wire) — see
    the module docstring. ``pin_nets`` is ``{"REF.PAD": net}`` from the spec;
    without it nothing is judged. Deterministic order (pool order of the tips,
    then of the wires)."""
    if not pin_nets:
        return []
    leads = pool_leads(pool, pin_nets)
    if not leads:
        return []
    wires = pool_wire_nets(pool, pin_nets)
    per_lead: dict[int, list] = {}
    for i, j in lead_hits([ld[:3] for ld in leads], [w[:3] for w in wires],
                          straight_only=True):
        at = _meet(leads[i][:3], wires[j][:3])
        if on_pin_line(at, leads[i][0], leads[i][4]):
            per_lead.setdefault(i, []).append((j, at))
    out: list[Violation] = []
    for i, hits in sorted(per_lead.items()):
        tip, _origin, net, tip_uuid, _box = leads[i]
        at = hits[0][1]
        nets = sorted({n for j, _at in hits for n in wires[j][2]})
        out.append(Violation(
            tier=Tier.HARD,
            kind=ViolationKind.WIRE_THROUGH_LEAD,
            items=(tip_uuid, *(wires[j][3] for j, _at in hits)),
            overlap_area_mm2=0.0,
            location=at,
            description=(
                f"wire of {'/'.join(nets)} drawn across the lead of "
                f"{tip_uuid} (net {net}, tip ({tip[0]:.2f}, {tip[1]:.2f})) at "
                f"({at[0]:.2f}, {at[1]:.2f}): reads as joining the part"),
        ))
    return out


def on_pin_line(at, tip, body) -> bool:
    """``at`` is on the lead's stretch between the pin tip and the body: not at
    the tip (a wire through the tip is ``wire_through_foreign_pin``'s) and not
    inside the body box (a wire through the body is the body kinds')."""
    if abs(at[0] - tip[0]) <= ON_TOL_MM and abs(at[1] - tip[1]) <= ON_TOL_MM:
        return False
    x0, y0, x1, y1 = body
    return not (x0 + ON_TOL_MM < at[0] < x1 - ON_TOL_MM
                and y0 + ON_TOL_MM < at[1] < y1 - ON_TOL_MM)


def resolve(flag: bool | None) -> bool:
    """``score_schematic``'s ``detect_wire_through_lead``: ``None`` follows
    :data:`IN_SHIP_FRAMES`."""
    return IN_SHIP_FRAMES if flag is None else bool(flag)

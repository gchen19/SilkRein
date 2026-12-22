"""User-facing anchor-relative poses — the spec-level ``draw`` field (SR-693).

The agent/user says *how* one sub-circuit is drawn, in the SR-688 pose
vocabulary, and the solver does the rest::

    "draw": [
      {"anchor": "U1.6",
       "chain": [{"series": "R11"}, {"shunt_down": "C2"}]}
    ]

reads: anchor a frame at ``U1`` pin ``6`` (outward axis = that pin's
direction, quantized to ±X), walk outward — ``R11`` lies on the axis with
its nearer pad toward the anchor, the node advances to R11's far pad;
``C2`` hangs BELOW that node, its nearer pad toward the node. Every step
is resolved by the same grid-native ``PoseFrame`` the motif library uses
(snap-before-wires, pins queried never inverse-rotated), then treated
exactly like a Layer-2 emission: the group is placed as drawn, the
generic placer fills around it, and ERC + netlist-equivalence + the
geometric diag still gate the output.

Verbs (v0, deliberately small — every verb is one ``PoseFrame`` call):

* ``{"series": REF, "gap_mm": G}`` — 2-pin part along the axis; the node
  advances past it. ``gap_mm`` (default 6.35) is the wire run before it.
* ``{"shunt_down": REF, "drop_mm": D}`` — 2-pin part hanging +Y from the
  current node (default drop = its half-span — the near pad lands ON the
  node row).
* ``{"shunt_up": REF, "drop_mm": D}`` — the same, −Y.
* ``{"gap_mm": G}`` — advance the node along the axis with a bare wire.
* ``{"label": true}`` — END the chain here on a net label (SR-1207): the
  current net is rendered as per-pin labels (every member connects by
  name), so a chain can stop at a part whose far side goes elsewhere on
  the sheet — the connector fan-out ``J1.2 → 100 Ω → label``.
  SR-1857: when the chain DREW some of that net first (a gap or a shunt before
  the ``label``), the run is kept and carries one label at the node the chain
  stopped on; only the pins it did not reach are labelled one by one.
  SR-1967: on a power RAIL the run ends on the rail's power symbol and the other
  pins keep theirs — a local label would rename the net (``/+3V3``).
* An entry with ``"captions": true`` (SR-1211) also anchors its parts'
  Reference/Value captions (stacked ±1.905 mm, clearance-gated against the
  pose's own geometry) — opt-in because on dense carriers the serializer's
  occupancy search places captions better than the frame can (measured).
* ``{"branch": [[...], [...]]}`` — the node splits (SR-1207): each sub-chain
  continues from THIS node with the frame's axis; the first usually runs
  on along the axis, the others start with a shunt. Must be last.
* ``{"to": "REF.PIN", "corner": "hv"|"vh", "jog_mm": D}`` — END the chain on
  an existing PIN (SR-1237) instead of on a name. The other half of the
  ``label`` choice: with only ``label``, a cross-coupling could not be SAID,
  so the label-vs-wire decision was forced by the grammar. The target pad
  joins the chain's net membership (so the claim rule can claim a net whose
  far member the pose never placed) and the target part is FROZEN where it
  stands — a wire has been drawn onto it. One orthogonal knee by default
  (``corner`` picks which axis the long leg lies on; the engine falls back to
  the other knee when the preferred one is blocked); ``jog_mm`` displaces
  that long leg and makes the run three legs, which is the only way past a
  row both ends share. Must be last.
* ``"mirror": "x"|"y"`` / ``"face": "left"|"right"`` on the ENTRY flips the
  ANCHOR part before the frame is read (SR-1237), so the frame's outward axis
  is read from the mirrored pin — that reversal is how the two halves of a
  cross-coupled pair are made to face each other. ``mirror`` on a
  ``series`` / ``shunt_*`` / ``to`` step flips that part instead. Flips ship
  through ``LocalLayout.placed_mirror`` (the op-amp gate's plumbing) and are
  applied to ``ctx.part_at`` immediately, so the generic router that wires
  the part's OTHER nets sees the geometry that ships.
* ``{"place": REF, "relative_to": REF|"sheet", "side": ...}`` (SR-1556) poses a
  PART, not a chain. Glue does the geometry before and inside the solve
  (``sch_gd/user_place.py``); here it becomes a net-less emission, so the
  part is frozen downstream and gated by SR-1205 like any other pose.

Contract (inherited from every sch_gd seam, non-negotiable):

* **Default-absent ⇒ byte-identical.** No ``draw`` ⇒ ``detect`` returns
  nothing and nothing downstream changes.
* **Never a silent short or open.** A net is CLAIMED (drawn here, skipped by
  the generic router) only when every one of its member pins is a pin this
  pose wired. A net the chain touches but does not cover is left to the
  generic router — the parts are still placed as posed, so the drawing
  survives, but the router owns that net's wires and the SR-271 fuse gate /
  netlist gates keep their authority. The SR-1149 lesson: a Layer-2 template
  that claims a net promises to draw ALL of it.
* **A pose that cannot resolve declines loudly** (``diag`` record, the
  entry is skipped) — a vertical entry pin, an unknown ref/pin, a part
  that is not 2-pin. It never emits a partial drawing.
* **A pose that would land a pad on, or run a wire across, a foreign pin
  tip declines** (SR-1191) — foreign = the anchor part's other pins and every
  part an earlier motif/pose already placed. Both shapes were measured as
  silent merges on sonde_u before this check existed.
* **A pose whose OWN parts stack pad on pad declines** (SR-1955) — two shunts
  off one node with ``drop_mm`` short of the half-span straddle the run and
  coincide; the foreign-geometry check above cannot see it because both
  owners are this entry's. Measured on the SR-1814 pilot: GND, MGT_0V85 and a
  feedback node shipped as one net, ``ok: True``.
* **A pose over a FIRED recognizer declines unless the entry carries
  ``"override": true``** (SR-1205). Measured: on crystal_load_caps the
  oscillator motif's own emit (0,0,0,2) beats the hand gold, and a partial
  pose over it lands (0,4,1,10). The gate lives in ``apply_templates`` (the
  only place that knows what fired); its ``declined`` record supersedes
  this emit's ``posed`` record for the same ``draw[i]``.
"""
from __future__ import annotations

import dataclasses

from ...sch.power_symbols import power_symbol_for
from .._util import _emitted_pads, _lib_id
from ..draw_keys import chain_entry_keys_error
from ..ir import LabelGlyph, LocalLayout, PowerSym
from ..occupancy import justify_for_label_outward, rotation_for_label_outward
from . import user_pose_knee as _knee
from . import user_rail
from .pose_dsl import PoseFrame, pad_axis, rotations_for, snap
from .primitive import Match, Primitive, TemplateContext, register
from .primitive import _pin_net as _pin_net_map

_XY = tuple[float, float]

#: Default axis run before a series part (mm). A shunt's default drop is its
#: own measured half-span, so its near pad lands ON the node row.
_SERIES_GAP_MM = 6.35


def _parse_pin(s: str) -> tuple[str, str] | None:
    if not isinstance(s, str) or "." not in s:
        return None
    ref, pad = s.rsplit(".", 1)
    return (ref.strip(), pad.strip()) if ref and pad else None


def _two_pads(ctx: TemplateContext, ref: str) -> tuple[str, str] | None:
    part = ctx.part_at.get(ref)
    if part is None:
        return None
    try:
        pads = [str(p) for p in ctx.catalog.pin_numbers(_lib_id(part))]
    except Exception:
        return None
    if len(pads) != 2:
        return None
    return pads[0], pads[1]


def _caption_hints(ctx, frame) -> dict:
    """SR-1211: caption anchors for the pose's own parts — OPT-IN per entry
    (``"captions": true``) and emitted only where the band is clear of the
    pose's own geometry.

    Why opt-in: MEASURED on sonde_u's 9-leg example, every default-on
    variant raised HARD vs the caption-less pose (stacked ±1.905: 29→35;
    one-line: 29→37; clearance-gated at the real caption width: still 35) —
    the frame cannot see the obstacles that matter there (the anchor
    connector's pin-name text, the router's per-pin labels), while the
    serializer's occupancy search can. On an isolated pose (the toy) the
    same hints clear the serializer's own ref/value self-collision to
    (0,0,0,0). So the author asks for captions where the pose is the whole
    neighbourhood, and draw_ab adjudicates."""
    hints: dict = {}
    bodies = {}
    for ref, (center, rot) in frame.placed_parts.items():
        t = _part_tips(ctx, ref, center, rot, frame.mirrors)
        if len(t) == 2:
            bodies[ref] = (t[0][1], t[1][1])
    #: caption band half-extent around its anchor (measured: the emitted
    #: Reference/Value box is ~2.9 x ~5 mm with padding)
    H, W = 1.45, 2.54

    def band_clear(ref, cx, cy) -> bool:
        lo, hi = cy - H, cy + H
        xlo, xhi = cx - W, cx + W
        for other, (a, b) in bodies.items():
            if other == ref:
                continue
            if (min(a[1], b[1]) - 1.0 <= hi and max(a[1], b[1]) + 1.0 >= lo
                    and min(a[0], b[0]) - 1.0 <= xhi and max(a[0], b[0]) + 1.0 >= xlo):
                return False
        for w in frame._wires:
            if (min(w.a[1], w.b[1]) <= hi and max(w.a[1], w.b[1]) >= lo
                    and min(w.a[0], w.b[0]) <= xhi and max(w.a[0], w.b[0]) >= xlo):
                return False
        return True

    for ref, (center, _rot) in frame.placed_parts.items():
        if ref not in bodies:
            continue
        a, b = bodies[ref]
        horizontal = abs(a[0] - b[0]) >= abs(a[1] - b[1])
        cx, cy = center
        if horizontal:
            if band_clear(ref, cx, cy - 1.905) and band_clear(ref, cx, cy + 1.905):
                hints[ref] = ((0.0, -1.905, ""), (0.0, 1.905, ""))
        else:
            dx = 2.54 * (1.0 if frame.ox >= 0 else -1.0)   # outward only: the
            just = "left" if dx > 0 else "right"           # inward side MEASURED a HARD
            if band_clear(ref, cx + dx, cy - 1.905) and band_clear(ref, cx + dx, cy + 1.905):
                hints[ref] = ((dx, -1.905, just), (dx, 1.905, just))
    return hints


def _chain_refs(chain) -> list[str]:
    """Every part ref a chain names, through ``branch`` sub-chains (SR-1207) —
    the set the override / hide pre-check is decided on.

    A ``to`` target is deliberately NOT in it (SR-1237): the pose does not
    re-place the part it wires into, it freezes it where whoever placed it
    put it. Counting it would make wiring into an earlier pose's capacitor —
    the composition this verb exists for — read as an overlap and decline the
    whole entry (MEASURED on the flasher: both LED chains declined against
    the two half-poses they were meant to join)."""
    out: list[str] = []
    for step in chain if isinstance(chain, list) else ():
        if not isinstance(step, dict):
            continue
        out.extend(str(step[k]) for k in ("series", "shunt_down", "shunt_up") if step.get(k))
        subs = step.get("branch") if isinstance(step.get("branch"), list) else ()
        out.extend(r for sub in subs for r in _chain_refs(sub))
    return out


def _resolve_two_pin(ctx, pin_net, ref, cur_net):
    """``(pads, near, far)`` for a 2-pin part entering the chain on
    ``cur_net`` — or the decline reason."""
    pads = _two_pads(ctx, ref)
    if pads is None:
        return f"'{ref}' is not a placed 2-pin part"
    if pin_net.get((ref, pads[0])) == cur_net:
        return pads, pads[0], pads[1]
    if pin_net.get((ref, pads[1])) == cur_net:
        return pads, pads[1], pads[0]
    return f"{ref} has no pin on net {cur_net}"


def _mirror_error(value, where: str) -> str | None:
    """``mirror`` is the KiCad flag, not a free-form word (SR-1237)."""
    if value in ("x", "y"):
        return None
    return f"{where}: 'mirror' must be \"x\" or \"y\", not {value!r}"


def _to_step_error(step, cur_net: str, pin_net: dict) -> str | None:
    """Shape rules for ``to`` (SR-1237): a real ``REF.PIN`` on the CHAIN'S net
    (wiring to a pin on another net would be a short), plus the optional
    ``mirror`` / ``corner`` / ``jog_mm`` tuning keys."""
    target = _parse_pin(str(step["to"]))
    if target is None:
        return f"'to' takes a \"REF.PIN\", not {step['to']!r}"
    if "mirror" in step and (err := _mirror_error(step["mirror"], f"'to' {step['to']}")):
        return err
    if step.get("corner") not in (None, "hv", "vh"):
        return f"'corner' must be \"hv\" or \"vh\", not {step['corner']!r}"
    jog = step.get("jog_mm", 0.0)
    if isinstance(jog, bool) or not isinstance(jog, (int, float)):
        return f"'jog_mm' must be a number, not {jog!r}"
    if pin_net.get(target) != cur_net:
        return (f"'to' {step['to']}: that pin is on "
                f"{pin_net.get(target)!r}, the chain is on {cur_net!r}")
    return None


def _terminal_step_error(step, is_last: bool, cur_net: str, pin_net: dict) -> str | None:
    """Shape rules for the chain-ending verbs ``label`` / ``branch`` / ``to``
    (SR-1207, SR-1237)."""
    if not is_last:
        return "'label' / 'branch' / 'to' must be the last step of its chain"
    if "to" in step:
        return _to_step_error(step, cur_net, pin_net)
    if "mirror" in step:
        return _mirror_error(step["mirror"], "'label' / 'branch'")
    if "label" in step:
        return None if cur_net in pin_net.values() else f"'label' on {cur_net!r}: not a spec net"
    subs = step["branch"]
    if not isinstance(subs, list) or not subs or not all(isinstance(c, list) for c in subs):
        return "'branch' needs a non-empty list of sub-chains"
    return None


def _part_tips(ctx, ref, center=None, rot=None, mirrors=None) -> list[tuple[str, _XY]]:
    import dataclasses

    from ...sch.geometry import pin_world_position
    part = ctx.part_at.get(ref)
    if part is None:
        return []
    if center is not None:
        part = dataclasses.replace(part, at_mm=center, rotation_deg=rot)
    # SR-1237: a pose's own mirror flags are not on ``ctx.part_at`` yet (they
    # ship through ``LocalLayout.placed_mirror``), so every occupancy query
    # has to be told about them or the check runs against geometry that will
    # not be emitted.
    if mirrors and ref in mirrors:
        part = dataclasses.replace(part, mirror=mirrors[ref])
    out = []
    try:
        # SR-1861: the pads this unit RENDERS. ``pin_numbers(symbol)`` is every
        # unit's pads at this unit's pose — a per-unit op-amp gate carried its
        # siblings' congruent pins (a ``to`` into U1#u2.6 hit U1#u2.13, unit 4's
        # IN-, on its own endpoint) and the supply unit's V+/V- above and below
        # its body. Identical for a single-unit part.
        for pad in _emitted_pads(part, ctx.catalog):
            w = pin_world_position(part, str(pad), ctx.catalog)
            out.append((str(pad), (round(w[0], 2), round(w[1], 2))))
    except Exception:
        pass
    return out


def _tips_and_bodies(ctx, placed: dict, mirrors=None) -> tuple[dict, dict]:
    """``({tip_xy: "REF.pad"}, {ref: (pad_a_xy, pad_b_xy)})`` for placed
    parts; a 2-pin body is modelled as its pad-to-pad segment."""
    tips: dict = {}
    bodies: dict = {}
    for ref, (center, rot) in placed.items():
        t = _part_tips(ctx, ref, center, rot, mirrors)
        tips.update({xy: f"{ref}.{pad}" for pad, xy in t})
        if len(t) == 2:
            bodies[ref] = (t[0][1], t[1][1])
    return tips, bodies


def _foreign_geometry(ctx, frame, anchor_ref) -> tuple[list, dict]:
    """Foreign pin tips ``[(name, xy)]`` and foreign 2-pin bodies."""
    mine = set(frame.placed_parts)
    node = (round(frame.node[0], 2), round(frame.node[1], 2))
    # SR-1965: the anchor's OTHER pins where the anchor stands now, not at its seed.
    foreign = [(f"{anchor_ref}.{pad}", xy)
               for pad, xy in _part_tips(ctx, anchor_ref,
                                         *_current_pose(ctx, frame, anchor_ref),
                                         mirrors=frame.mirrors)
               if xy != node]
    others = {ref: pose for ref, pose in getattr(ctx, "placed_so_far", {}).items()
              if ref not in mine and ref != anchor_ref}
    tips, bodies = _tips_and_bodies(ctx, others, frame.mirrors)
    foreign.extend((name, xy) for xy, name in tips.items())
    return foreign, bodies


def _on_seg(pt, a, b) -> bool:
    x, y = pt
    return (min(a[0], b[0]) - 1e-6 <= x <= max(a[0], b[0]) + 1e-6
            and min(a[1], b[1]) - 1e-6 <= y <= max(a[1], b[1]) + 1e-6
            and abs((b[0] - a[0]) * (y - a[1]) - (b[1] - a[1]) * (x - a[0])) < 1e-6)


def _label_on_run(nodes, segs, net) -> bool:
    """SR-1857: every node a ``label`` step stopped on lies on a wire the chain
    drew for ``net`` — so the label has a run to name. A ``label`` straight off
    a pad (``series R1`` then ``label``) drew nothing of that net and keeps the
    SR-1207 rendering: per-pin labels on every member."""
    run = [(a, b) for a, b, n in segs if n == net and (a[0], a[1]) != (b[0], b[1])]
    return bool(run) and all(any(_on_seg(nd, a, b) for a, b in run) for nd in nodes)


def _claims(wired, segs, label_nets, net_pins) -> tuple[set, set]:
    """``(claimed, partial)`` — the nets whose walked segments the pose emits.

    CLAIMED: the chain wired every member pin (SR-1218). PARTIAL (SR-1857): it did
    not, but it ENDS the net on a ``label`` and drew something of it. The
    author said where the wire stops and that the rest connects by name, so
    the drawn part is kept: the run carries one label at the node the chain
    stopped on, and only the pins it did not reach get per-pin labels. Without
    the ``label`` the old rule stands — the router owns the whole net."""
    claimed = {n for n, pins in wired.items()
               if n in net_pins and net_pins[n] <= pins}
    partial = {n for n in label_nets
               if n in net_pins and n not in claimed
               and _label_on_run(label_nets[n], segs, n)}
    return claimed, partial


def _undrawn(segs, drawn, net_pins) -> list:
    """SR-2018: the nets the chain walked a wire along and did NOT emit.

    The claim rule (SR-1218) keeps a run only when the chain reached every pin of
    its net, or ended it on ``label`` (SR-1857); otherwise the whole net is the
    router's and the walked wires are dropped. That is the contract, but the
    record said only ``posed`` and ``left to the router`` — the same words a
    shunt's merely-touched GND pad gets — so a run ending ``to`` one pin of a
    19-pin rail shipped with no wire of it and nothing saying so."""
    return sorted({n for a, b, n in segs if n in net_pins and n not in drawn
                   and (a[0], a[1]) != (b[0], b[1])})


def _run_ends(label_nets, drawn, ox) -> tuple[list, list]:
    """``(labels, power_symbols)`` — what each ``label`` step puts on the run the
    pose drew, at the node the chain stopped on, reading onward along the axis.

    A signal net gets a net label (SR-1857). SR-1967: a RAIL's name is carried by
    its power symbols — a local label on the run names it ``/+3V3``, a different
    net from the ``+3V3`` every other pin's glyph names — so on a rail the run
    ends on the rail's own power symbol instead."""
    stops = [(n, (nd[0], nd[1])) for n in sorted(label_nets) if n in drawn
             for nd in dict.fromkeys(label_nets[n])]
    out = (ox, 0.0)
    return ([LabelGlyph(at=at, net=n, rotation=float(rotation_for_label_outward(out)),
                        justify=justify_for_label_outward(out))
             for n, at in stops if not power_symbol_for(n)],
            [PowerSym(at=at, net=n, outward=out)
             for n, at in stops if power_symbol_for(n)])


def _crosses(p, q, a, b) -> bool:
    """Segments p-q and a-b share a point (proper crossing, T, or overlap)."""
    def orient(o, u, v):
        return (u[0] - o[0]) * (v[1] - o[1]) - (u[1] - o[1]) * (v[0] - o[0])
    d1, d2 = orient(a, b, p), orient(a, b, q)
    d3, d4 = orient(p, q, a), orient(p, q, b)
    if ((d1 > 1e-6 and d2 < -1e-6) or (d1 < -1e-6 and d2 > 1e-6)) and \
            ((d3 > 1e-6 and d4 < -1e-6) or (d3 < -1e-6 and d4 > 1e-6)):
        return True
    return any(_on_seg(pt, a, b) for pt in (p, q)) or any(_on_seg(pt, p, q) for pt in (a, b))


def _wire_on_tip(a, b, net, name, xy, pin_net) -> str:
    """The decline reason for a posed wire of ``net`` lying on pin tip ``name``.

    SR-2016: a pin of the wire's OWN net is not foreign, and saying so sent the
    author looking for a short that is not there. It still declines: a gap that
    lands on a pin would connect it without the pose owning that pin (nothing
    freezes the part, the pin keeps its own label or glyph on the same point).
    Wiring into an existing pin is what ``to`` says."""
    if (pin_net or {}).get(_parse_pin(name)) != net:
        return f"posed wire {a}->{b} crosses foreign pin tip {name}"
    ends = {(round(p[0], 2), round(p[1], 2)) for p in (a, b)}
    return (f"posed wire {a}->{b} {'ends on' if xy in ends else 'runs across'} pin tip "
            f"{name} of its own net {net!r} — not a short, but a gap does not wire "
            f"into an existing pin: end the chain with {{\"to\": \"{name}\"}}, or stop "
            "the run short of the pin")


def _own_stack(ctx, frame, pin_net) -> str | None:
    """SR-1955: the first place two of the pose's OWN parts stack — a pad of one
    on a pad of another carrying a different net, or a pad inside another's
    2-pin body. Two shunts off one node with ``drop_mm`` short of the
    half-span straddle the run and land pad on pad (measured on the SR-1814
    pilot `vme_wren_power_supply_2_sheet`: R214 and R215, posed by one
    ``branch`` with ``drop_mm: 0``, shipped GND, MGT_0V85 and the feedback
    node as one net with ``ok: True``). No foreign-geometry test can see it:
    both owners are this entry's. A same-net pad-on-pad touch is a connection
    KiCad honours and is left alone."""
    tips: list[tuple[str, str, _XY]] = []
    bodies: dict[str, tuple[_XY, _XY]] = {}
    for ref, (center, rot) in frame.placed_parts.items():
        t = _part_tips(ctx, ref, center, rot, frame.mirrors)
        tips.extend((ref, pad, xy) for pad, xy in t)
        if len(t) == 2:
            bodies[ref] = (t[0][1], t[1][1])
    for i, (r1, p1, xy1) in enumerate(tips):
        n1 = pin_net.get((r1, p1), f"\0open:{r1}.{p1}")
        for r2, p2, xy2 in tips[i + 1:]:
            if r2 == r1 or xy2 != xy1:
                continue
            n2 = pin_net.get((r2, p2), f"\0open:{r2}.{p2}")
            if n1 != n2:
                return (f"posed pad {r1}.{p1} lands on posed pad {r2}.{p2} at {xy1} "
                        f"— nets {n1} and {n2} would merge")
        for ref, (a, b) in bodies.items():
            if ref != r1 and xy1 != a and xy1 != b and _on_seg(xy1, a, b):
                return f"posed pad {r1}.{p1} lands on the body of posed {ref} at {xy1}"
    return None


def _first_hit(own_tips, own_bodies, foreign, foreign_bodies, segs, wires, pin_net=None):
    """The first collision reason, in the order that matters most (a pad on a
    foreign tip is a MERGE; the rest are wire-through-body lethals)."""
    def hits():
        for name, xy in foreign:
            if xy in own_tips:
                yield f"posed pad {own_tips[xy]} lands on foreign pin tip {name} at {xy}"
            for ref, (a, b) in own_bodies.items():
                if _on_seg(xy, a, b):
                    yield f"posed body {ref} covers foreign pin tip {name} at {xy}"
        for xy, own_name in own_tips.items():
            for ref, (a, b) in foreign_bodies.items():
                if _on_seg(xy, a, b):
                    yield f"posed pad {own_name} lands on the body of {ref}"
        for a, b, net in segs:
            if (a[0], a[1]) == (b[0], b[1]):
                continue
            for name, xy in foreign:
                if _on_seg(xy, a, b):
                    yield _wire_on_tip(a, b, net, name, xy, pin_net)
            for ref, (p, q) in foreign_bodies.items():
                if _crosses(p, q, a, b):
                    yield f"posed wire {a}->{b} runs through the body of {ref}"
        for wa, wb in wires:
            if wa == wb:
                continue
            for ref, (p, q) in own_bodies.items():
                if _crosses(p, q, wa, wb):
                    yield f"foreign wire {wa}->{wb} runs through posed body {ref}"
    return next(hits(), None)


def _anchor_mirror(ctx, entry, a_ref, a_pad):
    """``(mirror, error)`` — the flip an entry asks of its ANCHOR part (SR-1237).

    ``"mirror": "x"|"y"`` is the literal KiCad flag; ``"face": "left"|"right"``
    is the same thing said in the frame's own terms — "make this pin's outward
    axis point that way" — and resolves to ``"y"`` (the flip that reverses
    screen X) or to no flip at all when the pin already faces that way. The
    two are mutually exclusive.

    Declines (never silently ignores) when the anchor already carries a mirror
    an earlier emission put there: un-mirroring somebody else's part is a
    decision this surface does not get to make.
    """
    mir, face = entry.get("mirror"), entry.get("face")
    if mir is not None and face is not None:
        return None, "entry carries both 'mirror' and 'face' — pick one"
    if mir is not None:
        return (None, err) if (err := _mirror_error(mir, f"anchor {a_ref}")) else (mir, None)
    if face is None:
        return None, None
    return _face_mirror(ctx, a_ref, a_pad, face)


def _face_mirror(ctx, a_ref, a_pad, face):
    """``face`` resolved against the anchor pin's CURRENT outward axis."""
    if face not in ("left", "right"):
        return None, f"'face' must be \"left\" or \"right\", not {face!r}"
    part = ctx.part_at.get(a_ref)
    stood = (getattr(ctx, "placed_so_far", None) or {}).get(a_ref)
    if stood is not None and part is not None:      # SR-1965: its current rotation
        part = dataclasses.replace(part, rotation_deg=stood[1])
    if getattr(part, "mirror", None) is not None:
        return None, (f"'face': {a_ref} is already mirrored "
                      f"{part.mirror!r} by an earlier emission")
    from ...sch.geometry import pin_outward_unit
    try:
        ox, oy = pin_outward_unit(part, a_pad, ctx.catalog)
    except Exception:
        return None, f"'face': cannot read the outward axis of {a_ref}.{a_pad}"
    if abs(ox) < abs(oy):
        return None, (f"'face': {a_ref}.{a_pad} points vertically — a face is "
                      "a ±X decision")
    want = 1.0 if face == "right" else -1.0
    return (None if (1.0 if ox >= 0 else -1.0) == want else "y"), None


def _current_pose(ctx, frame, ref) -> tuple[_XY, float]:
    """Where ``ref`` stands RIGHT NOW, in the order the pass updates it: this
    pose's own placement, then an earlier motif/pose's (``placed_so_far``),
    then the generic seed on ``ctx.part_at``.

    ``ctx.part_at`` is not enough and the difference is not cosmetic (SR-1237):
    a motif's positions reach ``part_at`` only after ``apply_templates``
    returns, so a ``to`` that read them there wired into the seed position of
    a part an earlier pose had already moved — and then FROZE it back onto
    the seed, silently undoing that pose (MEASURED on the flasher: C1 posed
    at x=218.44 shipped at 179.07)."""
    pose = frame.placed_parts.get(ref) or getattr(ctx, "placed_so_far", {}).get(ref)
    if pose is not None:
        return (pose[0][0], pose[0][1]), pose[1]
    part = ctx.part_at[ref]
    return (part.at_mm[0], part.at_mm[1]), part.rotation_deg


def _l_path(node: _XY, tip: _XY, corner: str, jog: float = 0.0
            ) -> list[tuple[_XY, _XY]]:
    """The orthogonal run from ``node`` to a pin ``tip``.

    ``corner`` names which axis the LONG leg lies on: ``"hv"`` puts it on the
    node's row, ``"vh"`` on the node's column. Without ``jog`` that is a
    single knee (and colinear endpoints need none). ``jog`` displaces that
    long leg — ``jog_mm`` mm down for ``"hv"``, right for ``"vh"``, negative
    the other way — turning the run into three legs.

    The jog is the difference between "can be said" and "cannot" whenever the
    two ends share a row: on the flasher BOTH knees of every cross-coupling
    ran along the transistor row and pierced the far transistor's own pin, so
    an L-only vocabulary declined every one of them.
    """
    if not jog and (abs(node[0] - tip[0]) < 1e-6 or abs(node[1] - tip[1]) < 1e-6):
        return [(node, tip)]
    if not jog:
        knee = (node[0], tip[1]) if corner == "vh" else (tip[0], node[1])
        return [(node, knee), (knee, tip)]
    if corner == "vh":
        x = snap(node[0] + jog)
        a, b = (x, node[1]), (x, tip[1])
    else:
        y = snap(node[1] + jog)
        a, b = (node[0], y), (tip[0], y)
    return [(node, a), (a, b), (b, tip)]


def _path_blocked(ctx, frame, path, extra_tips=(), exempt_names=frozenset()) -> bool:
    """Would this ``to`` run cross a pin tip or a 2-pin body?

    The same geometry the emission-level SR-1191 check uses, asked one run at a
    time so the knee can be CHOSEN rather than the whole entry declined. A
    run's own endpoints — and the body of whatever part each endpoint belongs
    to — are never obstacles: every terminating wire touches them."""
    ends = {(round(p[0], 2), round(p[1], 2)) for seg in path for p in seg}
    foreign, foreign_bodies = _foreign_geometry(ctx, frame, frame.anchor[0])
    _own_tips, own_bodies = _tips_and_bodies(ctx, frame.placed_parts, frame.mirrors)
    bodies = {**foreign_bodies, **own_bodies}
    tips = [(n, xy) for n, xy in list(foreign) + list(extra_tips)
            if n not in exempt_names and xy not in ends]
    for a, b in path:
        if (a[0], a[1]) == (b[0], b[1]):
            continue
        if any(_on_seg(xy, a, b) for _n, xy in tips):
            return True
        for p, q in bodies.values():
            if (round(p[0], 2), round(p[1], 2)) in ends or \
                    (round(q[0], 2), round(q[1], 2)) in ends:
                continue
            if _crosses(p, q, a, b):
                return True
    return False


def _touched_refs(entry) -> set:
    """Every part a chain entry reads the position of: its anchor, the parts
    it places, and its ``to`` targets (through ``branch`` sub-chains)."""
    def tos(chain):
        for step in chain if isinstance(chain, list) else ():
            if not isinstance(step, dict):
                continue
            pin = _parse_pin(step.get("to", "")) if isinstance(step.get("to"), str) else None
            if pin:
                yield pin[0]
            for sub in step.get("branch") if isinstance(step.get("branch"), list) else ():
                yield from tos(sub)
    anchor = _parse_pin(entry.get("anchor", ""))
    return {*( [anchor[0]] if anchor else []), *_chain_refs(entry.get("chain")),
            *tos(entry.get("chain"))}


def _order_places(places: list, chains: list) -> list:
    """SR-1858: the emission order — every ``place`` first (so a chain sees a
    placed part as foreign geometry whatever order the list was written in),
    EXCEPT a place whose leader a chain poses: that one goes right after the
    chain, where the leader's final position is known (``_follow_leader``).

    A placement that some chain at or before that point reads — anchors on,
    places, or runs ``to`` — cannot wait: the chain needs it first. It stays in
    front and is marked ``stale`` so its record names the entry that moved the
    leader out from under it.

    SR-1966: the places in front run leader-first too (``_leader_first``), not
    in list order — a follow reads its leader's pose as of the moment it runs,
    and a leader that has its OWN ``place`` is only where it will stay once
    that entry has run."""
    if not places:
        return chains
    head: list = []
    after: dict[int, list] = {}                # chain position -> places behind it
    slot_of: dict[str, int] = {}               # deferred placed ref -> its slot
    pending = list(places)
    progress = True
    while pending and progress:                # leader-first, like parse_places
        progress = False
        for m in list(pending):
            rel = m.meta["entry"].get("relative_to")
            if any(p.meta["place"] == rel for p in pending):
                continue                       # its leader is a place not yet ordered
            pending.remove(m)
            progress = True
            posing = [k for k, c in enumerate(chains) if rel in c.member_refs]
            slot = max(posing + ([slot_of[rel]] if rel in slot_of else []), default=None)
            if slot is None:
                head.append(m)
                continue
            ref = m.meta["place"]
            readers = [c.meta["index"] for c in chains[:slot + 1]
                       if ref in _touched_refs(c.meta["entry"])]
            if readers:
                m.meta["stale"] = {"leader": rel, "moved_by": chains[slot].meta["index"],
                                   "needed_by": readers}
                head.append(m)
                continue
            slot_of[ref] = slot
            after.setdefault(slot, []).append(m)
    head.extend(pending)                       # a cycle glue already declined
    out = _leader_first(head)
    for k, c in enumerate(chains):
        out.append(c)
        out.extend(after.get(k, ()))
    return out


def _leader_first(head: list) -> list:
    """SR-1966: ``head`` in list order, except that a ``place`` whose leader is
    itself placed by an entry of ``head`` runs after that entry.

    Until a leader's own ``place`` has run, ``ctx.placed_so_far`` holds whatever
    an earlier recognizer made of it (the decoupler stands a bypass cap beside
    its IC, rotated) — a pose that entry is about to retract. A follower listed
    first followed THAT, landed off a position its leader never occupies, and
    its record reported the side it was asked for. A list already written
    leader-first comes back in list order, unchanged."""
    by_ref = {m.meta["place"]: m for m in head}
    out: list = []
    seen: set[int] = set()

    def visit(m, trail=()):
        if id(m) in seen:
            return
        lead = by_ref.get(m.meta["entry"].get("relative_to"))
        if lead is not None and lead is not m and id(lead) not in trail:
            visit(lead, (*trail, id(m)))
        if id(m) not in seen:
            seen.add(id(m))
            out.append(m)

    for m in sorted(head, key=lambda m: m.meta["index"]):
        visit(m)
    return out


def _follow_leader(ctx, match, xy):
    """SR-1858: ``(xy, report)`` for a ``place`` whose leader an earlier emission
    of this pass moved. ``report`` is ``None`` when the leader stands where
    glue last saw it (the pose is already exact)."""
    from .. import user_place as _up
    ref, idx, entry = match.meta["place"], match.meta["index"], match.meta["entry"]
    rel = entry.get("relative_to")
    so_far = getattr(ctx, "placed_so_far", {}) or {}
    lead = ctx.part_at.get(rel) if isinstance(rel, str) else None
    stale = match.meta.get("stale")
    if stale and lead is not None:
        # Emitted BEFORE the chain that poses its leader (that chain reads this
        # part), so there is no new position to follow yet — only the fact.
        # SR-1965: a reader that is NOT the posing chain is only listed too early.
        early = [i for i in stale["needed_by"] if i != stale["moved_by"]]
        return xy, {"leader": rel, "followed": False, "note": (
            f"leader {rel} is posed by draw[{stale['moved_by']}], but "
            f"draw{stale['needed_by']} reads {ref} first, so {ref} stands off where {rel} "
            f"was BEFORE that chain — pose {ref} from the chain, or place it relative to "
            "a part no chain moves"
            + (f", or list draw{early} after draw[{stale['moved_by']}]" if early else ""))}
    pose = so_far.get(rel)
    if lead is None or pose is None:
        return xy, None
    now = ((round(pose[0][0], 2), round(pose[0][1], 2)), float(pose[1]) % 360.0)
    was = ((round(lead.at_mm[0], 2), round(lead.at_mm[1], 2)),
           float(lead.rotation_deg) % 360.0)
    if now == was:
        return xy, None
    report = {"leader": rel, "from": [list(was[0]), was[1]], "to": [list(now[0]), now[1]]}
    occupied = {}
    for r, p in ctx.part_at.items():
        if r == ref:
            continue
        at, rot = so_far.get(r, (p.at_mm, p.rotation_deg))
        occupied[r] = _up.ink_box(dataclasses.replace(p, rotation_deg=rot), ctx.catalog, at)
    wires = [(w.a, w.b) for w in getattr(ctx, "wires_so_far", ())]
    new, why = _up.follow(idx, entry, ctx.part_at, ctx.catalog, pose, occupied, wires)
    if new is None:
        report.update(followed=False, note=(
            f"leader {rel} moved after this placement was resolved and {ref} could not "
            f"follow: {why}"))
        return xy, report
    report.update(followed=True, note=f"followed {rel} to its posed position")
    return (new[0], new[1]), report


def _reference_pose(ctx, ref) -> dict:
    """SR-1976: ``{ref: [[x, y], rot]}`` — where the part an entry is measured
    from stands at this point of the pass (an earlier emission's pose, else the
    placement's). ``{}`` for ``"sheet"`` / an unknown ref."""
    part = ctx.part_at.get(ref) if isinstance(ref, str) else None
    if part is None:
        return {}
    (x, y), rot = (getattr(ctx, "placed_so_far", None) or {}).get(
        ref, (part.at_mm, part.rotation_deg))
    return {ref: [[round(x, 2), round(y, 2)], float(rot) % 360.0]}


class UserPosePrimitive:
    """Resolve each spec ``draw`` entry as one Layer-2 emission."""

    name = "user_pose"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        poses = tuple(getattr(ctx, "user_poses", ()) or ())
        placed = getattr(ctx, "user_placed", None) or {}
        from ..ir import PinRef
        # SR-1556: the ``place`` entries glue already applied come FIRST, so every
        # chain pose sees a placed part as foreign geometry (``placed_so_far``)
        # whatever order the list was written in. A ``place`` entry glue
        # declined has its record already and emits nothing here.
        places: list[Match] = [
            Match(primitive_name=self.name, anchor=PinRef(ref=ref, pin=""),
                  member_refs=(ref,),
                  meta={"index": i, "entry": poses[i], "place": ref})
            for i, ref in sorted(placed.items()) if i < len(poses)]
        out: list[Match] = []
        rails: list[Match] = []
        for i, entry in enumerate(poses):
            if not isinstance(entry, dict) or "place" in entry:
                continue
            if user_rail.is_rail_entry(entry):      # #442: after every pose
                if err := user_rail.rail_keys_error(entry):
                    self._decline(ctx, i, err)
                else:
                    rails.append(Match(primitive_name=self.name,
                                       anchor=PinRef(ref=str(entry["rail"]), pin=""),
                                       member_refs=(), meta={"index": i, "entry": entry,
                                                             "rail": entry["rail"]}))
                continue
            # SR-2138: a key outside the grammar (on the entry or any step)
            # declines the whole entry, naming it — never silently dropped.
            if err := chain_entry_keys_error(entry):
                self._decline(ctx, i, err)
                continue
            anchor = _parse_pin(entry.get("anchor", ""))
            chain = entry.get("chain")
            if anchor is None or not isinstance(chain, list) or not chain:
                self._decline(ctx, i, "entry needs 'anchor' \"REF.PIN\" and a "
                                      "non-empty 'chain'")
                continue
            refs = _chain_refs(chain)
            out.append(Match(primitive_name=self.name,
                             anchor=PinRef(ref=anchor[0], pin=anchor[1]),
                             member_refs=tuple(refs),
                             meta={"index": i, "entry": entry}))
        return _order_places(places, out) + rails

    # -- emission ------------------------------------------------------

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        if "place" in match.meta:
            return self._emit_place(match, ctx)
        if "rail" in match.meta:
            return user_rail.emit_rail(ctx, match.meta["index"], match.meta["entry"],
                                       _pin_net_map(ctx))
        return self._emit_chain(match, ctx)

    def _emit_chain(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        entry = match.meta["entry"]
        idx = match.meta["index"]
        a_ref, a_pad = match.anchor.ref, match.anchor.pin
        if a_ref not in ctx.part_at:
            self._decline(ctx, idx, f"anchor part {a_ref} is not in the spec")
            return LocalLayout()

        # Net membership, by pin — the claim rule below is decided against it.
        pin_net: dict[tuple[str, str], str] = {}
        net_pins: dict[str, set] = {}
        for net in getattr(ctx.circuit, "nets", []) or []:
            for r, p in net.nodes:
                pin_net[(str(r), str(p))] = net.name
                net_pins.setdefault(net.name, set()).add((str(r), str(p)))
        anchor_net = pin_net.get((a_ref, a_pad))
        if anchor_net is None:
            self._decline(ctx, idx, f"anchor pin {a_ref}.{a_pad} is on no net")
            return LocalLayout()

        a_mirror, err = _anchor_mirror(ctx, entry, a_ref, a_pad)
        # SR-1965: an earlier emission of this pass may have moved the anchor part
        # (a ``place`` that followed its leader, another chain, a recognizer) —
        # the chain hangs off where it stands NOW. ``ctx.part_at`` is the seed.
        frame = None if err else PoseFrame.at_pin(
            ctx, a_ref, a_pad, net=anchor_net, mirror=a_mirror,
            pose=(getattr(ctx, "placed_so_far", None) or {}).get(a_ref))
        if frame is None:
            self._decline(ctx, idx, err or f"anchor pin {a_ref}.{a_pad} has no "
                                           "horizontal outward axis (vertical entry)")
            return LocalLayout()

        walked = self._walk_chain(ctx, frame, entry["chain"], pin_net, anchor_net,
                                  (a_ref, a_pad))
        if isinstance(walked, str):
            self._decline(ctx, idx, walked)
            return LocalLayout()
        wired, segs, label_nets, tos = walked

        # Claim rule FIRST (SR-1218): a net is ours only when we wired EVERY
        # member pin — and only claimed nets' segments are ever emitted, so
        # the occupancy check below must see exactly those. Testing every
        # walked segment declined chains on PHANTOM wires (the flasher demo:
        # a second LED chain off a power-header pin declined on its VCC axis
        # gap, a wire the claim rule was always going to drop).
        claimed, partial = _claims(wired, segs, label_nets, net_pins)
        drawn = claimed | partial
        drawn_segs = [t for t in segs if t[2] in drawn]

        # SR-1191 occupancy self-check: a posed pad on a foreign pin tip, or a
        # posed wire running across one, is a merge KiCad will honour (both
        # measured on sonde_u: equal gaps put C5's GND pad on the U1.11 wire;
        # gap 7.62 hung a cap across the DIP pin field). Decline here, before
        # the netlist gate has to catch it.
        # SR-1237: a ``to`` target the pose actually wired is ADOPTED — frozen
        # where it stands, exactly like a part the pose placed. It has to be:
        # the pose drew a wire onto that pin, so a downstream mover would tear
        # the wire off it. Only targets on a CLAIMED net are adopted (an
        # unclaimed net's segments are dropped, so nothing was drawn to
        # freeze). Their pins are foreign geometry for the rest of this pose —
        # all but the pad being wired, which is where the run is meant to end.
        adopted: dict[str, tuple[_XY, float]] = {}
        extra_foreign: list[tuple[str, _XY]] = []
        for t_ref, t_pad, t_net, t_mirror in tos:
            if t_net not in drawn:
                # nothing was drawn onto this pin, so nothing about its part
                # changes — including a flip the step asked for.
                if t_mirror is not None and frame.mirrors.get(t_ref) == t_mirror \
                        and t_ref not in frame.placed_parts:
                    frame.mirrors.pop(t_ref, None)
                continue
            center, rot = _current_pose(ctx, frame, t_ref)
            tips = _part_tips(ctx, t_ref, center, rot, mirrors=frame.mirrors)
            # SR-1860: …and, when the target is the anchor's OWN part (a feedback
            # run back into the IC it left), all but the pin the chain STARTS
            # on. ``_foreign_geometry`` already leaves that tip out; listing it
            # here put the chain's first segment on a "foreign" tip every time.
            # The start pin is still foreign to every OTHER net — checked below.
            extra_foreign.extend((f"{t_ref}.{pad}", xy) for pad, xy in tips
                                 if pad != t_pad and (t_ref, pad) != (a_ref, a_pad))
            if t_ref not in frame.placed_parts:
                adopted[t_ref] = (center, rot)

        # SR-1191 occupancy self-check: a posed pad on a foreign pin tip, or a
        # posed wire running across one, is a merge KiCad will honour (both
        # measured on sonde_u: equal gaps put C5's GND pad on the U1.11 wire;
        # gap 7.62 hung a cap across the DIP pin field). Decline here, before
        # the netlist gate has to catch it.
        drawn_tos = [t for t in tos if t[2] in drawn]
        hit = self._collision(ctx, frame, a_ref, drawn_segs, extra_foreign,
                              drawn_tos, pin_net)
        if hit is None and any(t[0] == a_ref for t in drawn_tos):
            # SR-1860: the start pin is exempt for its own net only. A ``to`` back
            # into the anchor part can bring a run of ANOTHER net across it, and
            # that is a merge. (Scoped to the case the exemption above opens: a
            # ``to`` into a FOREIGN part has always been able to draw this — the
            # corpus's ``to_pin_end`` does — and ships only because a later
            # hygiene pass reroutes the posed wire, which is SR-1855's to settle.)
            hit = next(
                (f"posed wire {a}->{b} crosses foreign pin tip {a_ref}.{a_pad}"
                 for a, b, net in drawn_segs
                 if net != anchor_net and (a[0], a[1]) != (b[0], b[1])
                 and _on_seg(frame.node, a, b)), None)
        if hit is not None:
            self._decline(ctx, idx, hit)
            return LocalLayout()
        for a, b, net in drawn_segs:
            if (a[0], a[1]) != (b[0], b[1]):
                frame.wire(a, b, net=net)
        placed = dict(frame.placed_parts)
        placed.update(adopted)
        # SR-1857: one label per ``label`` step on a net the pose drew — on the
        # wire, at the node the chain stopped on, its text growing onward
        # along the frame's axis (away from the run it names).
        (named, rail_ends), undrawn = (_run_ends(label_nets, drawn, frame.ox),
                                       _undrawn(segs, drawn, net_pins))
        wired_pins = frozenset(p for n in partial for p in wired[n])
        # SR-1976: what the chain placed and drew hangs off the anchor pin where
        # the anchor part stands NOW. A chain that emitted nothing holds nothing.
        stands = (_reference_pose(ctx, a_ref)
                  if a_ref not in placed and (placed or drawn_segs) else {})
        if ctx.diag is not None:
            touched = sorted(n for n in wired if n in net_pins)
            ctx.diag.record(
                component="user_pose", subject=f"draw[{idx}]", decision="posed",
                rule="spec_draw",
                rationale=f"anchor {a_ref}.{a_pad}; placed "
                          f"{sorted(frame.placed_parts)}; adopted "
                          f"{sorted(adopted)}; mirrored "
                          f"{sorted(frame.mirrors)}; claimed "
                          f"{sorted(claimed)}; left to the router "
                          f"{sorted(set(touched) - drawn)}"
                          + (f"; drawn and labelled {sorted(partial)} (the pins "
                             "the chain did not reach connect by name)"
                             if partial else "")
                          + (f"; run NOT drawn on {undrawn} (the chain did not reach "
                             "every pin of the net and did not end it on 'label', so "
                             "the router owns the whole net)" if undrawn else ""),
                features={"placed": {r: [list(xy), rot] for r, (xy, rot)
                                     in frame.placed_parts.items()},
                          # frozen, not positioned — the geometry invariants
                          # that hold for a part the pose PLACED (it lies on
                          # the anchor's outward side) say nothing about one
                          # it merely wired into.
                          "adopted": {r: [list(xy), rot] for r, (xy, rot)
                                      in adopted.items()},
                          **({"reference": stands} if stands else {}),
                          "mirrored": dict(frame.mirrors),
                          **({"partial": sorted(partial)} if partial else {}),
                          **({"undrawn": undrawn} if undrawn else {}),
                          **({"labelled": sorted({g.net for g in named + rail_ends})}
                             if named or rail_ends else {}),
                          # SR-1855: a ``to`` whose asked-for knee was dirty and moved
                          **({"knees": frame.knees} if getattr(frame, "knees", None) else {}),
                          "claimed": sorted(claimed)})
        return dataclasses.replace(frame.layout(handled=frozenset(claimed)),
                                   placed_parts=placed,
                                   labels=named,
                                   power_symbols=rail_ends,
                                   handled_pins=wired_pins,
                                   reference_parts=frozenset(stands),
                                   # SR-1856: adopted AND not flipped — a ``to`` that mirrors
                                   # its target moved the pins, which is a re-pose.
                                   adopted_parts=frozenset(r for r in adopted
                                                           if r not in frame.mirrors),
                                   label_nets=frozenset(label_nets),
                                   annotation_hints=(_caption_hints(ctx, frame)
                                                     if entry.get("captions") else {}))

    def _walk_chain(self, ctx, frame, chain, pin_net, anchor_net, anchor_pin):
        """Resolve the chain step by step. Returns ``(wired, segs, label_nets,
        tos)`` — every pin the pose connects grouped by net, the ``(a, b,
        net)`` wire segments to draw, ``{net: [node, ...]}`` for the nodes a
        ``label`` ends on and the
        ``(ref, pad, net)`` pins a ``to`` wired into — or a decline REASON
        string (nothing is emitted)."""
        wired: dict[str, set] = {anchor_net: {anchor_pin}}
        segs: list[tuple[_XY, _XY, str]] = []
        label_nets: dict = {}
        tos: list[tuple[str, str, str]] = []
        err = self._walk(ctx, frame, chain, pin_net, frame.node, 0.0, anchor_net,
                         wired, segs, label_nets, tos)
        return err or (wired, segs, label_nets, tos)

    def _walk(self, ctx, frame, chain, pin_net, node, dist, cur_net,
              wired, segs, label_nets, tos):
        """One (sub-)chain from ``node``; mutates the accumulators, returns a
        decline reason or ``None``. ``branch`` recurses here per sub-chain
        from a snapshot of the node; ``label`` / ``to`` must be the last
        step."""
        for n, step in enumerate(chain):
            if not isinstance(step, dict):
                return f"chain step {step!r} is not an object"
            if "label" in step or "branch" in step or "to" in step:
                err = _terminal_step_error(step, n == len(chain) - 1, cur_net, pin_net)
                if err:
                    return err
                if "label" in step:
                    label_nets.setdefault(cur_net, []).append(node)
                    continue
                if "to" in step:
                    err = self._walk_to(ctx, frame, step, node, cur_net,
                                        wired, segs, tos)
                    if err:
                        return err
                    continue
                for sub in step["branch"]:
                    err = self._walk(ctx, frame, sub, pin_net, node, dist, cur_net,
                                     wired, segs, label_nets, tos)
                    if err:
                        return err
                continue
            if "gap_mm" in step and len(step) == 1:
                nxt = frame.along(dist + float(step["gap_mm"]))
                segs.append((node, nxt, cur_net))
                node, dist = nxt, dist + float(step["gap_mm"])
                continue
            advanced = self._walk_part_step(ctx, frame, step, pin_net, node, dist,
                                            cur_net, wired, segs)
            if isinstance(advanced, str):
                return advanced
            node, dist, cur_net = advanced
        return None

    def _walk_part_step(self, ctx, frame, step, pin_net, node, dist, cur_net,
                        wired, segs):
        """One ``series`` / ``shunt_down`` / ``shunt_up`` step: place the part,
        wire the node to its near pad, and return the advanced ``(node, dist,
        cur_net)`` — or a decline reason."""
        verb = next((k for k in ("series", "shunt_down", "shunt_up") if k in step), None)
        if verb is None:
            return f"unknown chain step {sorted(step)}"
        ref = str(step[verb])
        mirror = step.get("mirror")
        if mirror is not None and (err := _mirror_error(mirror, f"'{verb}' {ref}")):
            return err
        resolved = _resolve_two_pin(ctx, pin_net, ref, cur_net)
        if isinstance(resolved, str):
            return resolved
        pads, near, far = resolved
        if verb == "series":
            gap = float(step.get("gap_mm", _SERIES_GAP_MM))
            half, nat_v = pad_axis(ctx, ref, pads)
            center = frame.along(dist + gap + half)
            near_w = frame.place(ctx.part_at[ref], ref, center, pad=near, far=far,
                                 toward=node, mirror=mirror,
                                 rotations=rotations_for(nat_v, along_axis=True))
            segs.append((node, near_w, cur_net))
            wired.setdefault(cur_net, set()).add((ref, near))
            # advance: the far pad is the new node, on the far pad's net
            node = self._pad_world(ctx, frame, ref, far)
            cur_net = pin_net.get((ref, far), f"\0open:{ref}.{far}")
            wired.setdefault(cur_net, set()).add((ref, far))
            dist = dist + gap + 2 * half
        else:
            half, nat_v = pad_axis(ctx, ref, pads)
            drop = float(step.get("drop_mm", half))   # near pad ON the node row
            center = frame.below(node, drop if verb == "shunt_down" else -drop)
            near_w = frame.place(ctx.part_at[ref], ref, center, pad=near, far=far,
                                 toward=node, mirror=mirror,
                                 rotations=rotations_for(nat_v, along_axis=False))
            segs.append((node, near_w, cur_net))
            wired.setdefault(cur_net, set()).add((ref, near))
            # the far pad's net is touched but NOT covered by this pose
            # (a GND pad gets its glyph from the generic power pass).
            wired.setdefault(pin_net.get((ref, far), f"\0open:{ref}.{far}"),
                             set()).add((ref, far))
        return node, dist, cur_net

    def _walk_to(self, ctx, frame, step, node, cur_net, wired, segs, tos):
        """``{"to": "REF.PIN"}`` (SR-1237) — END the chain by wiring the node
        into an EXISTING pin instead of onto a name.

        This is the verb the cross-coupling of a mirrored pair needs: today
        ``label`` is the only terminal, so the label-vs-wire choice is forced
        on the author by the grammar rather than chosen for the drawing. The
        run is one orthogonal knee (``corner``, defaulting to arriving along
        the target pin's own outward axis), the target pad joins the chain's
        net membership — so the claim rule can now claim a net whose far
        member the pose never placed — and ``emit`` freezes ("adopts") the
        target part where it stands, since a wire has been drawn onto it.

        ``{"mirror": "x"|"y"}`` on the step flips the target part first: the
        pin's tip moves, so the wire is computed against the geometry that
        actually ships.
        """
        t_ref, t_pad = _parse_pin(str(step["to"]))
        mirror = step.get("mirror")
        if t_ref not in ctx.part_at:
            return f"'to' {step['to']}: {t_ref} is not in the spec"
        if mirror is not None:
            if t_ref in frame.mirrors and frame.mirrors[t_ref] != mirror:
                return (f"'to' {step['to']}: {t_ref} is already mirrored "
                        f"{frame.mirrors[t_ref]!r} by this pose")
            frame.mirrors[t_ref] = mirror
        center, rot = _current_pose(ctx, frame, t_ref)
        tips = dict(_part_tips(ctx, t_ref, center, rot, mirrors=frame.mirrors))
        tip = tips.get(t_pad)
        if tip is None:
            return f"'to' {step['to']}: {t_ref} has no pin {t_pad}"
        # The knee: the author's if they said, else the one that arrives
        # along the pin's axis — falling back to the other when THAT one is
        # blocked. Choosing here rather than declining the whole entry is
        # what makes the verb usable on a real sheet: on sonde_u the
        # axis-preferred knee runs back across the DB25's own pin field, and
        # the perpendicular one does not.
        exempt = {f"{t_ref}.{t_pad}"}
        other = _part_tips(ctx, t_ref, center, rot, mirrors=frame.mirrors)
        extra = [(f"{t_ref}.{pad}", xy) for pad, xy in other if pad != t_pad]
        jog = float(step.get("jog_mm", 0.0))
        prefer = self._corner_for(ctx, frame, t_ref, t_pad, node, tip)
        corner = step.get("corner")
        if corner is None:
            corner = prefer
            for cand in (prefer, "hv" if prefer == "vh" else "vh"):
                if not _path_blocked(ctx, frame, _l_path(node, tip, cand, jog),
                                     extra, exempt):
                    corner = cand
                    break
        # SR-1855: a run the repair pass would redraw gets a wider knee search.
        obs = _knee.obstacles(ctx, frame, t_ref, cur_net, segs, lambda r, c, o: _part_tips(
            ctx, r, c, o, mirrors=frame.mirrors))
        corner, jog, moved = _knee.choose(
            node, tip, corner, jog, obs, _l_path,
            lambda path: _path_blocked(ctx, frame, path, extra, exempt))
        if moved is not None:
            frame.knees = [*getattr(frame, "knees", []), {"to": str(step["to"]), **moved}]
        for a, b in _l_path(node, tip, corner, jog):
            segs.append((a, b, cur_net))
        wired.setdefault(cur_net, set()).add((t_ref, t_pad))
        tos.append((t_ref, t_pad, cur_net, mirror))
        return None

    def _emit_place(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        """A ``place`` entry (SR-1556) — glue has ALREADY put the part at its
        pose (the solve filled around it, Layer-2 ran against it); this emits
        that pose as a placement with NO nets. That is the whole job: the part
        joins ``handled_parts`` and the user-posed set, so no downstream mover
        shifts it, and the SR-1205 gate in ``apply_templates`` has already run
        on it — a recognizer that re-placed the part wins unless the entry
        says ``override``, in which case that recognizer's nets through the
        part are retracted and fall back to the router."""
        ref, idx, entry = match.meta["place"], match.meta["index"], match.meta["entry"]
        part = ctx.part_at[ref]
        xy, rot = (part.at_mm[0], part.at_mm[1]), float(part.rotation_deg)
        mirror = {ref: entry["mirror"]} if entry.get("mirror") in ("x", "y") else {}
        rel = entry.get("relative_to")
        xy, followed = _follow_leader(ctx, match, xy)
        # SR-1976: the offset is only true where the reference stands NOW, so the
        # reference is held from here on — exactly like a part a pose placed.
        stands = _reference_pose(ctx, rel)
        if ctx.diag is not None:
            ctx.diag.record(
                component="user_pose", subject=f"draw[{idx}]", decision="posed",
                rule="spec_draw_place",
                rationale=f"place {ref} {entry.get('side')} of {rel} at "
                          f"({xy[0]:.2f}, {xy[1]:.2f}) rot {rot:g}"
                          + (f" mirror {entry['mirror']}" if mirror else "")
                          + (f", align {entry['align']}" if entry.get("align") else "")
                          + (f"; {followed['note']}" if followed else ""),
                features={"placed": {ref: [list(xy), rot]},
                          **({"leader_moved": followed} if followed else {}),
                          **({"reference": stands} if stands else {}),
                          "place": {"ref": ref, "relative_to": rel,
                                    "side": entry.get("side"),
                                    "align": entry.get("align")},
                          "mirrored": dict(mirror),
                          "claimed": []})
        return LocalLayout(placed_parts={ref: (xy, rot)}, placed_mirror=mirror,
                           reference_parts=frozenset(stands),
                           handled_nets=frozenset())

    # -- helpers -------------------------------------------------------

    @staticmethod
    def _corner_for(ctx, frame, ref, pad, node, tip) -> str:
        """Which knee a ``to`` run uses when the author didn't say (SR-1237).

        The pretty answer — arrive ALONG the pin's own outward axis — is only
        pretty when the node is on that side of the pin. Coming from the other
        side, that last leg runs straight back over the part's body and its
        other pins (MEASURED on the flasher: every collector run arriving
        along the transistor row pierced the far transistor's base tip). So
        the default is: approach along the axis when the node is outward of
        the pin, and perpendicular to it otherwise.
        """
        import dataclasses

        from ...sch.geometry import pin_outward_unit
        part = ctx.part_at.get(ref)
        if ref in frame.mirrors:
            part = dataclasses.replace(part, mirror=frame.mirrors[ref])
        try:
            ox, oy = pin_outward_unit(part, pad, ctx.catalog)
        except Exception:
            ox, oy = 1.0, 0.0
        if abs(ox) >= abs(oy):
            outward_side = (node[0] - tip[0]) * ox > 0
            return "vh" if outward_side else "hv"
        outward_side = (node[1] - tip[1]) * oy > 0
        return "hv" if outward_side else "vh"

    @staticmethod
    def _orient_pads(pin_net, ref, pads, net):
        """(near, far): the pad of ``ref`` on ``net`` and the other one."""
        if pin_net.get((ref, pads[0])) == net:
            return pads[0], pads[1]
        if pin_net.get((ref, pads[1])) == net:
            return pads[1], pads[0]
        return None, None

    @staticmethod
    def _pad_world(ctx, frame, ref, far):
        """World position of pad ``far`` at the pose ``place`` just recorded."""
        import dataclasses

        from ...sch.geometry import pin_world_position
        center, rot = frame.placed_parts[ref]
        flip = ({"mirror": frame.mirrors[ref]} if ref in frame.mirrors else {})
        try:
            trial = dataclasses.replace(ctx.part_at[ref], at_mm=center,
                                        rotation_deg=rot, **flip)
            fw = pin_world_position(trial, far, ctx.catalog)
            return (fw[0], fw[1])
        except Exception:
            return center

    @staticmethod
    def _collision(ctx, frame, anchor_ref, segs, extra_foreign=(), tos=(), pin_net=None):
        """The first foreign geometry a pose collides with, as a decline
        reason — or ``None``. Foreign = every pin of the anchor part except the
        anchor pin, every pin/body/wire an EARLIER motif or pose placed
        (``ctx.placed_so_far`` / ``ctx.wires_so_far``), and the OTHER pins of
        every part a ``to`` wired into (SR-1237 — the pose freezes those, so
        they are real obstacles). Parts still at their generic seed are not
        checked — they will be placed around this pose.

        A ``to``'s own target pad is NOT foreign, and neither is the body of a
        2-pin target: the run is meant to end there, and every terminating
        wire touches both. The target's other pin tips stay foreign, which is
        what catches a run that sails past the pad it was aimed at.

        SR-1955: the pose's OWN parts are checked against each other first
        (:func:`_own_stack`) — a merge the foreign-geometry tests cannot see,
        because both owners are this entry's. ``pin_net`` is the spec's
        pin → net map."""
        exempt = {f"{t[0]}.{t[1]}" for t in tos}
        stack = _own_stack(ctx, frame, pin_net or {})
        if stack is not None:
            return stack
        to_refs = {t[0] for t in tos}
        own_tips, own_bodies = _tips_and_bodies(ctx, frame.placed_parts, frame.mirrors)
        foreign, foreign_bodies = _foreign_geometry(ctx, frame, anchor_ref)
        foreign = [(n, xy) for n, xy in list(foreign) + list(extra_foreign)
                   if n not in exempt]
        foreign_bodies = {r: b for r, b in foreign_bodies.items() if r not in to_refs}
        wires = [((round(w.a[0], 2), round(w.a[1], 2)), (round(w.b[0], 2), round(w.b[1], 2)))
                 for w in getattr(ctx, "wires_so_far", ())]
        return _first_hit(own_tips, own_bodies, foreign, foreign_bodies, segs, wires,
                          pin_net)

    @staticmethod
    def _decline(ctx, idx, why):
        if ctx.diag is not None:
            ctx.diag.record(component="user_pose", subject=f"draw[{idx}]",
                            decision="declined", rule="spec_draw", rationale=why)


_user_pose: Primitive = register(UserPosePrimitive())

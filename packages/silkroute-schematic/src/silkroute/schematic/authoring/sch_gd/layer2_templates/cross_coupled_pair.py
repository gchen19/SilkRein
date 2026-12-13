"""cross_coupled_pair — the mirrored discrete pair (SR-1251, lane 3 of SR-1237).

Two identical discrete halves whose OUTPUT feeds the other's INPUT: the
two-transistor astable multivibrator, the discrete flip-flop, a cross-coupled
load pair. Nothing in the library saw it — ``coupled_mirror`` faces an IC to
its consumer, ``current_mirror`` needs the bases TIED, ``push_pull_output``
needs OPPOSITE polarity — so the generic placer drew the two halves
independently and every cross-coupling became a per-pin LABEL or a wire hauled
across the sheet.

Why this is a PLACEMENT motif and not more drawing vocabulary — MEASURED on
``flasher_astable`` under SR-1237: the ``to`` + ``jog_mm`` draw verbs can wire all
six signal nets (zero labels) and STILL ship one ``inter_net_wire_crossing``,
in every one of 144 jog combinations, because the generic placer leaves the two
transistors ~74 mm apart on ONE row and both couplings have to traverse it. The
user's hand gold has no crossing for exactly one reason: the halves are
STACKED. Only something that places the transistors can do that.

The drawing (the hand gold's structure, regularized)::

      VCC-[LED1]-[RL1]--o--[C1]--o--[RB2]-VCC        <- TOP strip: COL_A, B_B
                        |        |                  |
                        |        (up to VCC)        |  B's base climbs the
      VCC-[LED2]-[RL2]--+-[C2]-o-+--[RB1]  [Q_A]    |  RIGHT margin and
                   |            |    |      |  \\    |  turns in at the top
                 (rail)         |  (up)     +--+ base
                                |
                             [Q_B] collector, base --> right, up, left ------+

Each strip is one half, left to right: load chain, the collector node, the
coupling element, the OTHER half's base node, and that half's bias resistor
standing up to the rail. ``Q_A`` sits on the second strip's row with its
collector rising to the first strip's collector node and its base reaching one
grid left into the second strip's base node — both short and straight. ``Q_B``
sits a row lower, MIRRORED, so its base faces right and takes the outside
route: right, up the margin, then left into the top strip's base node. That
asymmetry is what makes the figure crossing-free — the two couplings never
share a corridor.

Recognition is connectivity, never isomorphism, and every net the motif claims
it wires in full (the SR-1149 rule). GND and the +V rail are left to the
power-symbol router, as everywhere else.
"""
from __future__ import annotations

from ...sch.power_symbols import power_symbol_for
from .._util import _is_transistor_ref, _lib_id
from ..ir import LocalLayout, PinRef
from .pose_dsl import PoseFrame, pad_axis, rotations_for, snap
from .primitive import Match, Primitive, TemplateContext, register

_XY = tuple[float, float]

#: Vertical centre-to-centre distance between the two half-strips — the hand
#: gold's own 22.86 mm (18 grid), deep enough that a transistor's GND glyph and
#: its stub clear the strip below.
_ROW_PITCH = 22.86
#: Wire run between adjacent pads on a strip (5 grid).
_LEAD_MM = 6.35
#: Clearance from ``Q_A``'s base pin to the strip end it reaches for, and from
#: a strip's right end to the margin column ``Q_B``'s base run climbs. The
#: second is wider: that column has to clear the bias resistor's body AND the
#: rail glyph standing on top of it.
_REACH_MM = 7.62
_MARGIN_MM = 10.16
#: A load chain longer than this is not a shape this drawing can hold.
_MAX_LOAD_PARTS = 3


def _pads_of(circuit, ref) -> dict:
    """``{pad: net_name}`` for every pad of ``ref``."""
    out: dict = {}
    for net in circuit.nets or []:
        for r, p in net.nodes:
            if str(r) == ref:
                out[str(p)] = net.name
    return out


def _net_members(circuit) -> dict:
    """``{net: {(ref, pad), ...}}`` — what the claim rule is decided against."""
    return {net.name: {(str(r), str(p)) for r, p in net.nodes}
            for net in circuit.nets or []}


def _two_pin(ctx, ref) -> tuple[str, str] | None:
    part = ctx.part_at.get(ref)
    if part is None:
        return None
    try:
        pads = [str(p) for p in ctx.catalog.pin_numbers(part.symbol)]
    except Exception:
        return None
    return (pads[0], pads[1]) if len(pads) == 2 else None


def _twopin_on(ctx, members, net, exclude) -> list[tuple[str, str, str]]:
    """Every 2-pin part with a pad on ``net``: ``[(ref, near_pad, far_pad)]``."""
    out = []
    for ref, pad in sorted(members.get(net, ())):
        if ref in exclude:
            continue
        pads = _two_pin(ctx, ref)
        if pads is None:
            continue
        out.append((ref, pad, pads[0] if pads[1] == pad else pads[1]))
    return out


def _load_chain(ctx, circuit, members, col_net, exclude):
    """The series run from a collector node out to a supply rail, listed FROM
    the collector: ``[(ref, near, far, far_net), ...]``.

    Every hop must be unambiguous — exactly one candidate 2-pin part on the
    node, and past the first a node with exactly two members — so a branchy
    collector network declines instead of being drawn as a line it is not."""
    chain: list[tuple[str, str, str, str]] = []
    seen = set(exclude)
    net = col_net
    for _hop in range(_MAX_LOAD_PARTS):
        cands = _twopin_on(ctx, members, net, seen)
        if len(cands) != 1:
            return None
        ref, near, far = cands[0]
        far_net = _pads_of(circuit, ref).get(far)
        if far_net is None:
            return None
        chain.append((ref, near, far, far_net))
        seen.add(ref)
        if power_symbol_for(far_net):
            return chain
        if len(members.get(far_net, ())) != 2:
            return None            # a branch: not a series run
        net = far_net
    return None


def _on_seg(pt, a, b, tol: float = 1e-6) -> bool:
    """Is ``pt`` on the axis-aligned segment ``a``-``b``?"""
    return (min(a[0], b[0]) - tol <= pt[0] <= max(a[0], b[0]) + tol
            and min(a[1], b[1]) - tol <= pt[1] <= max(a[1], b[1]) + tol
            and abs((b[0] - a[0]) * (pt[1] - a[1])
                    - (b[1] - a[1]) * (pt[0] - a[0])) < 1e-3)


class CrossCoupledPairPrimitive:
    """Two mirrored discrete halves, each half's output coupled to the other's
    input, drawn as two stacked strips with the transistors PLACED."""

    name = "cross_coupled_pair"

    # -- recognition ---------------------------------------------------

    def _roles(self, ctx, circuit, ref) -> dict | None:
        """The three pads of a 3-terminal device by ROLE: the pin the symbol
        types ``input`` (base/gate), the pad sitting on a power net
        (emitter/source), and the remaining one (collector/drain). Never a
        hard-coded pad string — this install's BJTs use 1/2/3, others B/C/E."""
        pads = _pads_of(circuit, ref)
        if len(pads) != 3:
            return None
        lib = _lib_id(ctx.part_at.get(ref))
        in_pad = None
        for p in sorted(pads):
            try:
                if (ctx.catalog.pin_type(lib, p) or "").lower() == "input":
                    in_pad = p
                    break
            except Exception:
                pass
        if in_pad is None or power_symbol_for(pads[in_pad]):
            return None
        rest = [p for p in sorted(pads) if p != in_pad]
        ref_pads = [p for p in rest if power_symbol_for(pads[p])]
        if len(ref_pads) != 1:
            return None
        out_pad = next(p for p in rest if p != ref_pads[0])
        if power_symbol_for(pads[out_pad]):
            return None
        return {"in": in_pad, "out": out_pad, "ref_pad": ref_pads[0],
                "in_net": pads[in_pad], "out_net": pads[out_pad],
                "ref_net": pads[ref_pads[0]]}

    @staticmethod
    def _coupler(ctx, circuit, members, out_net, in_net, exclude):
        """The 2-pin element bridging one half's output to the other's input."""
        for ref, near, far in _twopin_on(ctx, members, out_net, exclude):
            if _pads_of(circuit, ref).get(far) == in_net:
                return (ref, near, far)
        return None

    def _half(self, ctx, circuit, members, q, roles, coupler) -> dict | None:
        """One half: its bias resistor standing on its base node, and the load
        chain running from its collector node out to a rail."""
        bias = None
        for ref, near, far in _twopin_on(ctx, members, roles["in_net"], {coupler}):
            far_net = _pads_of(circuit, ref).get(far)
            if far_net and power_symbol_for(far_net) and far_net != roles["ref_net"]:
                bias = (ref, near, far)
                break
        if bias is None:
            return None
        chain = _load_chain(ctx, circuit, members, roles["out_net"],
                            {coupler, q, bias[0]})
        if chain is None:
            return None
        return {"q": q, "roles": roles, "bias": bias, "chain": chain}

    def detect(self, ctx: TemplateContext) -> list[Match]:
        circuit, parts = ctx.circuit, ctx.part_at
        members = _net_members(circuit)

        devs = []
        for q in sorted(parts):
            if not _is_transistor_ref(q, parts):
                continue
            roles = self._roles(ctx, circuit, q)
            if roles is not None:
                devs.append((q, roles))

        for i, (qa, ra) in enumerate(devs):
            for qb, rb in devs[i + 1:]:
                # The pair is MATCHED (same symbol) and its two halves are
                # DISTINCT. A tied-base pair belongs to current_mirror; a
                # complementary stack to push_pull_output; neither can reach
                # here, and this cannot reach theirs.
                if _lib_id(parts[qa]) != _lib_id(parts[qb]):
                    continue
                if ra["in_net"] == rb["in_net"] or ra["out_net"] == rb["out_net"]:
                    continue
                if ra["ref_net"] != rb["ref_net"]:
                    continue
                # THE fingerprint: one 2-pin element from A's output to B's
                # input, a DIFFERENT one from B's output to A's input.
                xa = self._coupler(ctx, circuit, members, ra["out_net"],
                                   rb["in_net"], set())
                if xa is None:
                    continue
                xb = self._coupler(ctx, circuit, members, rb["out_net"],
                                   ra["in_net"], {xa[0]})
                if xb is None:
                    continue
                half_a = self._half(ctx, circuit, members, qa, ra, xa[0])
                half_b = self._half(ctx, circuit, members, qb, rb, xb[0])
                if half_a is None or half_b is None:
                    continue
                half_a["coupler"], half_b["coupler"] = xa, xb
                if len(half_a["chain"]) != len(half_b["chain"]):
                    self._decline(ctx, qa, qb,
                                  "the halves' load chains differ in length "
                                  f"({len(half_a['chain'])} vs "
                                  f"{len(half_b['chain'])}) — not a mirrored pair")
                    continue
                plan = {"a": half_a, "b": half_b}
                missing = self._unclaimable(plan, members)
                if missing:
                    self._decline(ctx, qa, qb, f"nets {sorted(missing)} carry pins "
                                  "outside the figure — claiming one would promise "
                                  "a drawing this motif does not make")
                    continue
                refs = [qa, qb] + [r for h in (half_a, half_b)
                                   for r in [h["bias"][0], h["coupler"][0]]
                                   + [c[0] for c in h["chain"]]]
                return [Match(primitive_name=self.name,
                              anchor=PinRef(qa, ra["in"]),
                              member_refs=tuple(refs), meta=plan)]
        return []

    # -- the claim ------------------------------------------------------

    @staticmethod
    def _wired(plan) -> dict:
        """``{net: {(ref, pad)}}`` — every pin the drawing below connects."""
        wired: dict = {}

        def add(net, ref, pad):
            if net is not None and not power_symbol_for(net):
                wired.setdefault(net, set()).add((str(ref), str(pad)))

        for key, other in (("a", "b"), ("b", "a")):
            h, o = plan[key], plan[other]
            r, (xr, xn, xf) = h["roles"], h["coupler"]
            add(r["out_net"], h["q"], r["out"])          # collector into the node
            add(r["out_net"], xr, xn)                    # coupler's near pad
            add(o["roles"]["in_net"], xr, xf)            # coupler's far pad
            add(o["roles"]["in_net"], o["q"], o["roles"]["in"])
            add(r["in_net"], h["bias"][0], h["bias"][1])  # bias on its own base
            node = r["out_net"]
            for cref, cnear, cfar, cfar_net in h["chain"]:
                add(node, cref, cnear)
                add(cfar_net, cref, cfar)
                node = cfar_net
        return wired

    def _unclaimable(self, plan, members) -> set:
        wired = self._wired(plan)
        return {n for n, pins in wired.items()
                if n in members and not members[n] <= pins}

    def _claimed(self, plan) -> set:
        return set(self._wired(plan))

    # -- emission ------------------------------------------------------

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        parts = ctx.part_at
        a, b = match.meta["a"], match.meta["b"]
        qa, qb = a["q"], b["q"]
        if qa not in parts or qb not in parts:
            return LocalLayout()

        # Orientation first: the anchor upright (collector UP, base LEFT), the
        # partner MIRRORED so its base faces RIGHT into the outside run. Both
        # resolved by querying a trial, never by inverse-rotating.
        pose_a = self._upright(ctx, qa, a["roles"], mirror=None)
        pose_b = self._upright(ctx, qb, b["roles"], mirror="y")
        if pose_a is None or pose_b is None:
            return LocalLayout()

        # The figure is rigid, so where it LANDS is the only freedom left, and
        # it has to land clear of the parts this motif does not own. It cannot
        # simply decline on a collision (that would give the pair back to the
        # generic placer, which is the defect) and it cannot rely on the
        # downstream declash, which only separates coincident PIN TIPS —
        # MEASURED on the flasher: J1's GND pin landed on the top strip's base
        # node and the SR-271 fuse gate had to give B2 back to labels. So the
        # anchor is SEARCHED: the natural spot first, then a row at a time
        # away from it.
        base_x = snap(parts[qa].at_mm[0])
        base_y = snap(parts[qa].at_mm[1])
        built = None
        for dx, dy in self._anchor_candidates():
            trial = self._figure(ctx, a, b, pose_a, pose_b,
                                 snap(base_x + dx), snap(base_y + dy))
            if built is None:
                built = (trial, (dx, dy))          # the fallback: never nothing
            if self._clear_of_foreign(ctx, trial):
                built = (trial, (dx, dy))
                break
        frame, offset = built
        ax, ay = frame.node

        claimed = self._claimed(match.meta)
        if ctx.diag is not None:
            ctx.diag.record(
                component="cross_coupled_pair", subject=f"{qa}<->{qb}",
                decision="posed", rule=self.name,
                rationale=(f"cross-coupled pair {qa}/{qb} STACKED: {qa} upright "
                           f"on its own row, {qb} mirrored a row below; couplers "
                           f"{a['coupler'][0]}/{b['coupler'][0]}; figure at "
                           f"{(ax, ay)} (offset {offset} from {qa}'s seed); "
                           f"claimed {sorted(claimed)}"),
                features={"placed": sorted(frame.placed_parts),
                          "offset": list(offset),
                          "claimed": sorted(claimed)})
        return frame.layout(handled=frozenset(claimed))

    @staticmethod
    def _anchor_candidates():
        """Where to try landing the figure, nearest first: on the anchor's own
        seed, then a row down / up, widening. Down before up because the strips
        grow UPWARD from the anchor (the top strip is a row above it), so
        moving down is what opens space where the figure already reaches."""
        yield (0.0, 0.0)
        for k in range(1, 5):
            yield (0.0, -k * _ROW_PITCH)
            yield (0.0, k * _ROW_PITCH)
        for k in range(1, 4):
            yield (k * _ROW_PITCH, 0.0)
            yield (-k * _ROW_PITCH, 0.0)

    def _figure(self, ctx, a, b, pose_a, pose_b, ax, ay) -> PoseFrame:
        """The whole drawing, built around the anchor transistor at ``ax, ay``.
        Pure: it touches nothing outside the frame it returns, so a candidate
        placement can be built, measured and thrown away."""
        qa, qb = a["q"], b["q"]
        y_top, y_mid, y_bot = ay - _ROW_PITCH, ay, ay + _ROW_PITCH
        # A's collector column anchors the whole figure: it rises from where A
        # already stands to the TOP strip's collector node.
        col_a_x = snap(ax + pose_a["in_out"]["out"][0])
        # The MID strip ENDS one reach left of A's base pin, so A's base run is
        # a straight short wire along its own row into the bias resistor
        # standing there. Everything else on that strip follows leftward.
        mid_end_x = snap(ax + pose_a["in_out"]["in"][0] - _REACH_MM)
        col_b_x = snap(mid_end_x - 2 * _LEAD_MM - 2 * self._coupler_half(ctx, b))
        bx = snap(col_b_x - pose_b["in_out"]["out"][0])

        frame = PoseFrame(ctx, (ax, ay), 1.0, a["roles"]["out_net"])
        frame.placed_parts[qa] = ((ax, ay), pose_a["rot"])
        frame.placed_parts[qb] = ((bx, y_bot), pose_b["rot"])
        frame.mirrors[qb] = "y"

        top_end = self._strip(ctx, frame, a, b, col_a_x, y_top)
        mid_end = self._strip(ctx, frame, b, a, col_b_x, y_mid)

        # A: collector straight UP into the top strip, base straight LEFT into
        # the mid strip's end. One segment each.
        frame.wire((col_a_x, snap(ay + pose_a["in_out"]["out"][1])), (col_a_x, y_top),
                   net=a["roles"]["out_net"])
        frame.wire((snap(ax + pose_a["in_out"]["in"][0]), ay), mid_end,
                   net=a["roles"]["in_net"])

        # B: collector UP into the mid strip; base out to the RIGHT margin, up
        # past both strips, then back left into the top strip's end — the one
        # run that has to cross the figure, taken OUTSIDE it.
        frame.wire((col_b_x, snap(y_bot + pose_b["in_out"]["out"][1])),
                   (col_b_x, y_mid), net=b["roles"]["out_net"])
        margin_x = snap(max(top_end[0], mid_end[0], ax) + _MARGIN_MM)
        b_base = (snap(bx + pose_b["in_out"]["in"][0]), y_bot)
        for seg in ((margin_x, y_bot), (margin_x, y_top), top_end):
            frame.wire(b_base, seg, net=b["roles"]["in_net"])
            b_base = seg
        return frame

    def _clear_of_foreign(self, ctx, frame) -> bool:
        """Does this candidate figure keep away from every part it does NOT
        own? Three ways it can fail, all measured on real emits: a foreign pin
        tip ON one of our wires (a silent merge the fuse gate can only repair
        by giving the net back to labels), a foreign BODY overlapping one of
        ours (a HARD), and one of our wires crossing a foreign body (a
        LETHAL)."""
        import dataclasses

        from ...sch.geometry import (
            bbox_overlap,
            body_world_bbox,
            pin_world_position,
            segment_crosses_bbox,
        )
        cat = ctx.catalog
        mine = []
        for ref, (xy, rot) in frame.placed_parts.items():
            part = ctx.part_at.get(ref)
            if part is None:
                continue
            flip = {"mirror": frame.mirrors[ref]} if ref in frame.mirrors else {}
            trial = dataclasses.replace(part, at_mm=xy, rotation_deg=rot, **flip)
            try:
                mine.append(body_world_bbox(trial, _lib_id(trial), cat))
            except Exception:
                continue
        segs = [(w.a, w.b) for w in frame._wires if w.a != w.b]
        for ref, part in ctx.part_at.items():
            if ref in frame.placed_parts:
                continue
            try:
                box = body_world_bbox(part, _lib_id(part), cat)
            except Exception:
                continue
            if any(bbox_overlap(box, m, margin=0.01) for m in mine):
                return False
            if any(segment_crosses_bbox(a, b, box) for a, b in segs):
                return False
            try:
                pads = [str(p) for p in cat.pin_numbers(part.symbol)]
            except Exception:
                continue
            for pad in pads:
                try:
                    tip = pin_world_position(part, pad, cat)
                except Exception:
                    continue
                if any(_on_seg(tip, a, b) for a, b in segs):
                    return False
                if any(m[0] <= tip[0] <= m[2] and m[1] <= tip[1] <= m[3]
                       for m in mine):
                    return False
        return True

    # -- geometry -------------------------------------------------------

    def _upright(self, ctx, q, roles, *, mirror) -> dict | None:
        """``{rot, in_out}`` — the rotation (with ``mirror`` applied) that puts
        this device's collector UP and its emitter DOWN with the base
        horizontal, plus each role pad's offset from the part centre there."""
        import dataclasses

        from ...sch.geometry import pin_world_position
        part = ctx.part_at[q]
        for rot in (0.0, 180.0, 90.0, 270.0):
            trial = dataclasses.replace(part, at_mm=(0.0, 0.0), rotation_deg=rot,
                                        mirror=mirror)
            try:
                off = {k: pin_world_position(trial, roles[k], ctx.catalog)
                       for k in ("in", "out", "ref_pad")}
            except Exception:
                continue
            if off["out"][1] < off["ref_pad"][1] and abs(off["in"][1]) < 1e-6:
                return {"rot": rot, "in_out": off}
        return None

    def _strip(self, ctx, frame, half, other, col_x, y) -> _XY:
        """One half along row ``y``: the load chain walking LEFT from the
        collector node at ``col_x`` out to its rail, the coupler to the RIGHT
        of that node, and the OTHER half's bias resistor standing one lead
        further right on the row (the gold's own 10.16 mm coupler-to-bias run —
        standing it ON the node crowds the two captions into a HARD).

        Returns the strip's right end: the bias resistor's bottom pad, which is
        where that half's transistor base run comes in."""
        node: _XY = (col_x, y)
        net = half["roles"]["out_net"]
        x = col_x
        for cref, near, far, far_net in half["chain"]:
            hs, nat_v = pad_axis(ctx, cref, (near, far))
            cx = snap(x - _LEAD_MM - hs)
            near_w = frame.place(ctx.part_at[cref], cref, (cx, y), pad=near,
                                 toward=node,
                                 rotations=rotations_for(nat_v, along_axis=True))
            frame.wire(node, near_w, net=net)
            x = snap(cx - hs)
            node, net = (x, y), far_net
            if far_net is None or power_symbol_for(far_net):
                break              # the rail pad is the glyph pass's, as ever

        xref, xnear, xfar = half["coupler"]
        hs, nat_v = pad_axis(ctx, xref, (xnear, xfar))
        cx = snap(col_x + _LEAD_MM + hs)
        near_w = frame.place(ctx.part_at[xref], xref, (cx, y), pad=xnear,
                             toward=(col_x, y),
                             rotations=rotations_for(nat_v, along_axis=True))
        frame.wire((col_x, y), near_w, net=half["roles"]["out_net"])

        base_net = other["roles"]["in_net"]
        base_node = (snap(cx + hs), y)
        bref, bnear, bfar = other["bias"]
        bhs, bnat_v = pad_axis(ctx, bref, (bnear, bfar))
        b_x = snap(base_node[0] + _LEAD_MM)
        b_w = frame.place(ctx.part_at[bref], bref, (b_x, snap(y - bhs)),
                          pad=bnear, toward=base_node,
                          rotations=rotations_for(bnat_v, along_axis=False))
        frame.wire(base_node, b_w, net=base_net)
        return (b_x, y)

    @staticmethod
    def _coupler_half(ctx, half) -> float:
        xref, xnear, xfar = half["coupler"]
        return pad_axis(ctx, xref, (xnear, xfar))[0]

    @staticmethod
    def _decline(ctx, qa, qb, why) -> None:
        if getattr(ctx, "diag", None) is not None:
            ctx.diag.record(component="cross_coupled_pair", subject=f"{qa}<->{qb}",
                            decision="declined", rule="cross_coupled_pair",
                            rationale=why)


_cross_coupled_pair: Primitive = register(CrossCoupledPairPrimitive())

"""timer_555 motif (SR-467) — the 555 timing core: ASTABLE posed, PWM recognized.

The 555's charge/discharge loop (Ra to the rail, the DISCH→THRES chain —
a plain Rb, or the diode-steered pot of the constant-frequency PWM — and
the timing cap to ground) is the circuit a reader looks for first, and
today it scatters into label-connected islands (`ne555_pwm` template
through ``engine="sch_gd"``: R1/D1/D2/RV1 parked far from U1, joined only
by DISCH/TIMING labels). This recognizer names that loop so a pose can
draw it as the canonical ladder.

Detection contract (DON'T-FIRE discipline, pin NAMES not part numbers —
the SR-385 vocabulary route, so NE555/TLC555/LM555/NA555 all anchor):

* the anchor exposes DISCH-, THRES- and TRIG-named pins (normalized
  segments; ``DIS``/``THR``/``TR`` variants accepted);
* THRES and TRIG share one net — the TIMING node (the astable/PWM form;
  a monostable splits them and DECLINES in v1, scoped in SR-467);
* exactly one 2-pin timing cap from the TIMING node to a ground net;
* the DISCH net reaches the TIMING node through a chain of 2-pin
  passives/diodes and/or a potentiometer (Rb, or D1/D2+RV1) that touches
  no other IC pin — the discharge path. A direct DISCH=TIMING tie (no
  chain) declines: there is no loop to draw.

Recorded meta: the anchor + its three pads, the timing/discharge nets, the
cap, the ordered chain refs, and — when present — Ra (the 2-pin R from the
discharge net to a rail) and the CONT/CV filter cap.

Emission — the pose is DEFAULT ON but draws only ``_POSED_FORMS``, the
forms it measured-wins. ``TemplateContext.use_timer_555`` remains as a
kill switch. Measured 2026-07-24 (diagnose() superset lex, controlled
interleaved same-process A/B):

===============  ==================  ==================  ========
carrier          base                pose                verdict
===============  ==================  ==================  ========
astable ladder   (0, 1, 3, 8)        (0, 1, 1, 3)        POSED
timer_555_pwm    (0, 0, 8, 9)        (0, 0, 12, 12)      declined
  (bare combo)   (0, 0, 8, 11)       (1, 1, 9, 12)       declined
===============  ==================  ==================  ========

The astable ladder is a strict lex win and, by eye, the difference between
"R1 and R2 are two DISCH-labelled islands" and the textbook
VCC→Ra→tap→Rb→C ladder wired straight into DISCH.

The PWM diamond regresses on its carrier and stays recognizer-only. Root
cause is the CARRIER, not the drawing: NE555P puts DISCH/THRES/TRIG/CONT
all on one edge, and on ``timer_555_pwm`` that edge is already owned by J1
plus the CV/VCC decap traffic, so every corridor candidate costs ~100
(>= one foreign pin/stub crossing). Two independent arms confirm it —
the wired diamond adds a lethal ``inter_net_wire_crossing``, and a
placement-only variant (co-locate, let Layer 1 route) is worse still at
+2 lethal ``wire_through_body`` because the relocated bodies land on J1.
Unblocking it needs carrier-level block relocation (move J1 off the DISCH
edge first) — the same prerequisite SR-402's channel pose blocked on.

Corridor COST does not separate the two forms (pwm min 100.254 vs astable
min 100.305), so the gate is the form, not the cost: a "decline unless a
fully-clear corridor" guard would decline the measured win too.

The drawn geometry (all placement occupancy-chosen via ``pose_corridor``,
plan_cost MIN-select per SR-401's trap — a first-clear search declines
everywhere the anchor pin is crowded):

  PWM diamond (chain = D1 + D2 + pot)::

         [Ra]                (rail pad unwired — the power router's)
          |
    DISCH-+----+----+        (row A, tapped horizontally off the pin)
          |    |    |
         [D]  [D]            (DISCH pads face UP to row A)
          |    |
          +---[==POT==]---+  (horizontal, end pads matched BY NET)
                 |wiper
                [C]          (TIMING pad coincident with the wiper;
                 |            GND side is the glyph router's)

  ASTABLE ladder (chain = single Rb): Ra above row A, Rb below it, the
  timing cap under Rb with its TIMING pad coincident with Rb's — one
  column, same corridor machinery.

No TIMING wires are drawn (U1's THRES/TRIG pins are not ours; wiring
only the wiper→cap leg while Layer-1 labels the net double-draws).
``handled_nets`` claims the DISCH net and the diode-bottom chain nets
ONLY when every pin of that net is inside the posed set — checked per
net, not assumed.
"""
from __future__ import annotations

import dataclasses
from typing import Optional

from ..ir import LocalLayout, PinRef, WireSeg
from . import pose_corridor
from .por_rc import _C_SYMS, _R_SYMS, _is_rail
from .primitive import Match, Primitive, TemplateContext, register

# Normalized pin-name segments that identify the three timing-core pins.
_DISCH_SEGS = {"DISCH", "DIS", "DISCHARGE"}
_THRES_SEGS = {"THRES", "THR", "TH", "THRESHOLD"}
_TRIG_SEGS = {"TRIG", "TR", "TRIGGER"}
_CONT_SEGS = {"CONT", "CV", "CTRL", "CONTROL"}

_DIODE_SYMS = {"Device:D", "Device:D_Small", "Diode:1N4148", "Diode:1N4148W",
               "Diode:1N4448", "Diode:BAT54", "Device:D_Schottky"}
_POT_SYMS = {"Device:R_Potentiometer", "Device:R_Potentiometer_Small"}

# Discharge-chain walk bound: Rb is 1 part, the PWM steering network is 3
# (D1 + D2 + pot); anything past 6 is not a 555 timing loop.
_MAX_CHAIN_PARTS = 6

_GRID_MM = 1.27
# One ladder row — the R/D/pot symbols' pin-to-pin span (pads at ±3.81).
_ROW_MM = 7.62

# Which recognized forms the pose actually DRAWS. The astable ladder is
# measured-positive; the PWM diamond is measured-NEGATIVE on its carrier and
# stays recognizer-only until the DISCH edge can be cleared (see the module
# docstring's measurement table). Both planners are kept live — re-enabling
# the diamond is adding "pwm" back here once the carrier blocker lands.
_POSED_FORMS = ("astable",)


def _snap(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


class Timer555Primitive:
    """555 astable/PWM timing core (DISCH chain + timing cap), by pin names."""

    name = "timer_555"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        from silkroute.core.authoring.sch.net_roles import is_ground_net
        from silkroute.core.authoring.sch.pin_roles import normalize_pin_segments

        from ...sch.power_symbols import power_symbol_for

        circuit = ctx.circuit
        nets = list(getattr(circuit, "nets", []) or [])
        parts_by_ref = {p.ref: p for p in getattr(circuit, "parts", [])}
        if not nets or not parts_by_ref:
            return []

        sym_of = {r: (ctx.symbol_of(r) or "") for r in parts_by_ref}
        net_nodes: dict[str, list[tuple[str, str]]] = {}
        for net in nets:
            net_nodes[net.name] = [(r, str(p)) for r, p in net.nodes]

        def net_of(ref: str, pad: str) -> Optional[str]:
            for n, nodes in net_nodes.items():
                if (ref, pad) in nodes:
                    return n
            return None

        def nets_of(ref: str) -> list[str]:
            return [n for n, nodes in net_nodes.items()
                    if any(r == ref for r, _ in nodes)]

        def kind(ref: str) -> Optional[str]:
            s = sym_of.get(ref, "")
            if s in _R_SYMS:
                return "R"
            if s in _C_SYMS:
                return "C"
            if s in _DIODE_SYMS:
                return "D"
            if s in _POT_SYMS:
                return "POT"
            return None

        def _gnd(name: Optional[str]) -> bool:
            return bool(name) and (is_ground_net(name)
                                   or power_symbol_for(name) == "power:GND")

        out: list[Match] = []
        claimed: set[str] = set()
        for aref in sorted(parts_by_ref):
            sym = sym_of.get(aref, "")
            if not sym or kind(aref) is not None:
                continue
            try:
                pads = ctx.catalog.pin_numbers(sym)
            except Exception:
                continue

            dis_pad = thr_pad = tr_pad = cont_pad = None
            for pad in pads:
                try:
                    segs = set(normalize_pin_segments(
                        ctx.catalog.pin_name(sym, pad)))
                except Exception:
                    continue
                if segs & _DISCH_SEGS and dis_pad is None:
                    dis_pad = pad
                elif segs & _THRES_SEGS and thr_pad is None:
                    thr_pad = pad
                elif segs & _TRIG_SEGS and tr_pad is None:
                    tr_pad = pad
                elif segs & _CONT_SEGS and cont_pad is None:
                    cont_pad = pad
            if dis_pad is None or thr_pad is None or tr_pad is None:
                continue

            timing_net = net_of(aref, thr_pad)
            if timing_net is None or timing_net != net_of(aref, tr_pad):
                continue                      # monostable / split form: v1 declines
            dis_net = net_of(aref, dis_pad)
            if dis_net is None or dis_net == timing_net:
                continue                      # no discharge chain to draw

            # Exactly one 2-pin timing cap TIMING → ground.
            cap_ref = None
            for mref, mpad in net_nodes[timing_net]:
                if mref == aref or kind(mref) != "C":
                    continue
                far = next((n for n in nets_of(mref) if n != timing_net), None)
                if len(nets_of(mref)) == 2 and _gnd(far):
                    if cap_ref is not None:
                        cap_ref = None        # two ground caps: ambiguous
                        break
                    cap_ref = mref
            if cap_ref is None or cap_ref in claimed:
                continue

            # Walk the discharge chain dis_net → timing_net through 2-pin
            # passives/diodes and pots only; any foreign IC pin on an
            # intermediate net breaks the loop.
            # Walk the WHOLE reachable component (no early exit on reaching
            # TIMING): every intermediate net must validate, or a foreign IC
            # hiding on an unvisited chain net would slip through.
            chain: list[str] = []
            visited_nets = {dis_net}
            frontier = [dis_net]
            reached = False
            ok = True
            while frontier and ok:
                cur = frontier.pop()
                for mref, mpad in net_nodes[cur]:
                    if mref == aref:
                        if cur == dis_net:
                            continue          # the anchor's own DISCH pin
                        ok = False            # chain re-enters the IC elsewhere
                        break
                    k = kind(mref)
                    if k in (None,):
                        # A non-passive on an INTERMEDIATE chain net breaks the
                        # loop; on dis_net itself it's tolerated (e.g. a test
                        # point / driver share) only if it isn't another IC pin —
                        # keep v1 strict: any foreign non-passive declines.
                        if cur != dis_net:
                            ok = False
                            break
                        continue
                    if k == "C" or mref in chain:
                        continue              # caps hang off nodes; not the chain
                    if k == "R":
                        far = next((n for n in nets_of(mref) if n != cur), None)
                        if far is None or _is_rail(far, power_symbol_for) \
                                or _gnd(far):
                            continue          # Ra / pull-to-rail: not chain
                        nxt = [far]
                    else:                      # D or POT: all other nets
                        nxt = [n for n in nets_of(mref) if n != cur]
                    chain.append(mref)
                    if len(chain) > _MAX_CHAIN_PARTS:
                        ok = False
                        break
                    for n in nxt:
                        if n == timing_net:
                            reached = True
                        elif n not in visited_nets and not _is_rail(
                                n, power_symbol_for) and not _gnd(n):
                            visited_nets.add(n)
                            frontier.append(n)
            if not ok or not reached or not chain:
                continue
            if any(r in claimed for r in chain):
                continue

            # Optional meta: Ra (2-pin R from the discharge net to a rail) and
            # the CONT/CV filter cap.
            ra_ref = rail = None
            for mref, _ in net_nodes[dis_net]:
                if kind(mref) == "R" and len(nets_of(mref)) == 2:
                    far = next((n for n in nets_of(mref) if n != dis_net), None)
                    if far is not None and _is_rail(far, power_symbol_for) \
                            and not _gnd(far):
                        ra_ref, rail = mref, far
                        break
            cv_cap_ref = None
            if cont_pad is not None:
                cnet = net_of(aref, cont_pad)
                if cnet is not None:
                    for mref, _ in net_nodes[cnet]:
                        if mref != aref and kind(mref) == "C" \
                                and len(nets_of(mref)) == 2:
                            far = next((n for n in nets_of(mref) if n != cnet),
                                       None)
                            if _gnd(far):
                                cv_cap_ref = mref
                                break

            claimed.update({cap_ref, *chain})
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(aref, dis_pad),
                member_refs=(cap_ref, *chain),
                meta={
                    "anchor_ref": aref,
                    "dis_pad": dis_pad, "thr_pad": thr_pad, "tr_pad": tr_pad,
                    "timing_net": timing_net, "dis_net": dis_net,
                    "cap_ref": cap_ref, "chain": tuple(chain),
                    "ra_ref": ra_ref, "rail": rail,
                    "cv_cap_ref": cv_cap_ref,
                },
            ))
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        # Default ON (SR-467, module docstring): the pose draws only the form it
        # measured-wins (astable), so every corpus fixture — the sole 555
        # carrier is the PWM `timer_555_pwm` — stays byte-identical. The flag
        # remains a kill switch, not an opt-in.
        if not getattr(ctx, "use_timer_555", True):
            return LocalLayout()
        from ...sch.geometry import pin_outward_unit

        m = match.meta
        aref, dis_pad = m["anchor_ref"], m["dis_pad"]
        dis_net, timing_net = m["dis_net"], m["timing_net"]
        icpart = ctx.part_at.get(aref)
        if icpart is None:
            return LocalLayout()
        node = ctx.pin_world(aref, dis_pad)
        if node is None:
            return LocalLayout()
        try:
            ox, oy = pin_outward_unit(icpart, dis_pad, ctx.catalog)
        except Exception:
            return LocalLayout()
        # The ladder is tapped HORIZONTALLY off the DISCH pin (row A). A
        # vertical DISCH pin would need a different drawing; bail rather than
        # draw a wrong one (fb_divider's discipline for a vertical FB).
        if abs(ox) < abs(oy):
            return LocalLayout()
        ux = 1.0 if ox >= 0 else -1.0
        nx, ny = _snap(node[0]), _snap(node[1])

        # Classify the chain into the two drawn forms; anything else no-ops.
        chain = list(m["chain"])
        sym = lambda r: ctx.symbol_of(r) or ""            # noqa: E731
        diodes = [r for r in chain if sym(r) in _DIODE_SYMS]
        pots = [r for r in chain if sym(r) in _POT_SYMS]
        rs = [r for r in chain if sym(r) in _R_SYMS]
        if len(chain) == 3 and len(diodes) == 2 and len(pots) == 1:
            form = "pwm"
        elif len(chain) == 1 and len(rs) == 1:
            form = "astable"
        else:
            return LocalLayout()

        if form not in _POSED_FORMS:
            return LocalLayout()

        cap_ref, ra_ref = m["cap_ref"], m.get("ra_ref")
        own = set(chain) | {cap_ref} | ({ra_ref} if ra_ref else set())
        if any(ctx.part_at.get(r) is None for r in own):
            return LocalLayout()

        # Net ownership is TESTED per net, never assumed: a net is ours only
        # if every one of its pins is inside the posed set (posed members +
        # the anchor DISCH pin the tap starts at). All of DISCH's copper is
        # drawn by the pose, so a foreign pin on DISCH means the whole pose
        # would double-draw — no-op. A foreign pin on a diode-bottom chain
        # net only drops that net's wires + ownership (Layer-1 routes it).
        anchor_pin = (aref, str(dis_pad))
        if not self._net_owned(ctx, dis_net, own, anchor_pin):
            return LocalLayout()
        bots: dict[str, str] = {}                  # diode -> its bottom net
        if form == "pwm":
            for d in diodes:
                others = [n for n in self._nets_of(ctx, d) if n != dis_net]
                if len(others) != 1:
                    return LocalLayout()
                bots[d] = others[0]
            if len(set(bots.values())) != 2:
                return LocalLayout()
        owned_nets = {dis_net} | {
            n for n in bots.values() if self._net_owned(ctx, n, own, anchor_pin)}

        # --- occupancy-aware corridor choice (SR-419 via the shared search) ---
        # Bodies + foreign pin tips + stub rays; exempt our own members'
        # bodies AND pins plus the anchor IC's BODY (the tap starts at its
        # edge) but keep its other PINS — THRES/TRIG/OUT stubs are exactly
        # what the ladder must avoid. Rank by plan_cost and keep the MINIMUM
        # (SR-401's trap: the ladder is tall, so a first-clear-or-decline
        # search declines everywhere the DISCH pin is crowded).
        pool = pose_corridor.build_occupancy(
            ctx,
            exclude_bodies=own | {aref},
            exclude_pins=own,
            own_pin=(aref, dis_pad))
        best, best_cost = None, None
        for cand in pose_corridor.candidates((nx, ny), (ux, 0.0)):
            if form == "pwm":
                plan = self._plan_pwm(cand, m, ctx, bots, owned_nets)
            else:
                plan = self._plan_astable(cand, m, ctx, owned_nets)
            if plan is None:
                continue
            cost = pose_corridor.plan_cost(plan, pool, dis_net,
                                           (aref, dis_pad))
            if best_cost is None or cost < best_cost:
                best, best_cost = plan, cost
                if cost == 0.0:
                    break                  # a fully-clear corridor; take it
        if best is None:
            return LocalLayout()

        placed, wires = best["placed"], best["wires"]
        wires = [w for w in wires
                 if abs(w.a[0] - w.b[0]) > 1e-6 or abs(w.a[1] - w.b[1]) > 1e-6]
        return LocalLayout(
            placed_parts=placed,
            wires=wires,
            # DISCH + the fully-posed chain nets ONLY. TIMING is U1's
            # THRES/TRIG (Layer-1's), Ra's rail is the power router's, and
            # the cap's ground side is the GND glyph router's.
            handled_nets=frozenset(owned_nets),
        )

    # --- per-candidate geometry (the motif-specific half of the seam) -------

    def _plan_pwm(self, cand, m, ctx, bots, owned_nets):
        """The PWM diamond for one corridor candidate, or None.

        Ra one row ABOVE row A at the first column; the two steering diodes
        BELOW row A (DISCH pads up); the pot HORIZONTAL under them, end pads
        matched to the diode columns BY NET; the timing cap under the wiper
        with its TIMING pad coincident. Only a downward column makes sense
        (Ra owns the up side), so ``col_dir`` must be (0, +1)."""
        (nx, ny) = cand["node"]
        ux, _uy = cand["tap_dir"]
        cxd, cyd = cand["col_dir"]
        if cxd != 0.0 or cyd <= 0.0:
            return None

        dis_net, timing_net = m["dis_net"], m["timing_net"]
        pot = next(r for r in m["chain"]
                   if (ctx.symbol_of(r) or "") in _POT_SYMS)
        col1 = _snap(nx + ux * cand["tap_len"])
        col2 = _snap(col1 + ux * _ROW_MM)
        dio_y = _snap(ny + _ROW_MM)
        pot_y = _snap(ny + 2 * _ROW_MM)
        cap_y = _snap(pot_y + _ROW_MM)
        pot_x = _snap((col1 + col2) / 2.0)

        # Pot: horizontal, wiper DOWN (the cap hangs under it). Exactly one
        # of 90/270 puts the wiper below the body; that rotation also fixes
        # which end pad lands on which side.
        potp = ctx.part_at[pot]
        wiper_pad = self._pad_on(ctx, pot, timing_net)
        if wiper_pad is None:
            return None
        pot_rot = wiper_w = None
        for rot in (90.0, 270.0):
            w = pose_corridor.pad_world(potp, (pot_x, pot_y), rot,
                                        wiper_pad, ctx.catalog)
            if w is not None and w[1] > pot_y:
                pot_rot, wiper_w = rot, w
                break
        if pot_rot is None:
            return None

        # Column assignment BY NET: each diode goes to the column over the
        # pot end pad that carries its bottom net.
        col_of: dict[str, tuple[float, tuple[float, float]]] = {}
        for d, bnet in bots.items():
            ppad = self._pad_on(ctx, pot, bnet)
            if ppad is None:
                return None
            w = pose_corridor.pad_world(potp, (pot_x, pot_y), pot_rot,
                                        ppad, ctx.catalog)
            if w is None:
                return None
            col_of[d] = (col1 if abs(w[0] - col1) <= abs(w[0] - col2)
                         else col2, w)
        if len({c for c, _ in col_of.values()}) != 2:
            return None

        placed = {pot: ((pot_x, pot_y), pot_rot)}
        far_col = col2 if abs(col2 - nx) > abs(col1 - nx) else col1
        wires = [WireSeg(a=(nx, ny), b=(far_col, ny), net=dis_net)]  # row A
        boxes = []
        bb = self._body(potp, (pot_x, pot_y), pot_rot, ctx)
        if bb is None:
            return None
        boxes.append(bb)

        for d, (colx, pot_end_w) in sorted(col_of.items()):
            dpart = ctx.part_at[d]
            dpad = self._pad_on(ctx, d, dis_net)
            bpad = self._pad_on(ctx, d, bots[d])
            if dpad is None or bpad is None:
                return None
            rot, top_w = pose_corridor.orient(
                dpart, (colx, dio_y), dpad, (colx, ny),
                (0.0, 90.0, 180.0, 270.0), ctx.catalog)
            bot_w = pose_corridor.pad_world(dpart, (colx, dio_y), rot,
                                            bpad, ctx.catalog)
            if bot_w is None:
                return None
            placed[d] = ((colx, dio_y), rot)
            wires.append(WireSeg(a=(colx, ny), b=top_w, net=dis_net))
            if bots[d] in owned_nets:
                # Diode bottom down + across to the matching pot end —
                # orthogonal L-jog (collapses to one vertical when aligned).
                if abs(bot_w[0] - pot_end_w[0]) > 1e-6:
                    knee = (bot_w[0], pot_end_w[1])
                    wires.append(WireSeg(a=bot_w, b=knee, net=bots[d]))
                    wires.append(WireSeg(a=knee, b=pot_end_w, net=bots[d]))
                else:
                    wires.append(WireSeg(a=bot_w, b=pot_end_w, net=bots[d]))
            bb = self._body(dpart, (colx, dio_y), rot, ctx)
            if bb is None:
                return None
            boxes.append(bb)

        # Timing cap directly under the wiper, TIMING pad up — coincident
        # with the wiper pad, so the leg connects WITHOUT a drawn TIMING
        # wire (Layer-1 labels the net; drawing it too would double-draw).
        ok = self._add_cap(placed, boxes, ctx, m["cap_ref"], timing_net,
                           (_snap(wiper_w[0]), cap_y), wiper_w)
        if not ok:
            return None
        if not self._add_ra(placed, wires, boxes, ctx, m, col1, (nx, ny)):
            return None
        return {"placed": placed, "wires": wires, "boxes": boxes}

    def _plan_astable(self, cand, m, ctx, owned_nets):
        """The plain-Rb ladder: Ra above row A, Rb below it, the cap under
        Rb with its TIMING pad coincident with Rb's bottom pad."""
        (nx, ny) = cand["node"]
        ux, _uy = cand["tap_dir"]
        cxd, cyd = cand["col_dir"]
        if cxd != 0.0 or cyd <= 0.0:
            return None

        dis_net, timing_net = m["dis_net"], m["timing_net"]
        (rb,) = m["chain"]
        col1 = _snap(nx + ux * cand["tap_len"])
        rb_y = _snap(ny + _ROW_MM)
        cap_y = _snap(ny + 2 * _ROW_MM)

        rbpart = ctx.part_at[rb]
        dpad = self._pad_on(ctx, rb, dis_net)
        tpad = self._pad_on(ctx, rb, timing_net)
        if dpad is None or tpad is None:
            return None
        rot, top_w = pose_corridor.orient(rbpart, (col1, rb_y), dpad,
                                          (col1, ny), (0.0, 180.0),
                                          ctx.catalog)
        bot_w = pose_corridor.pad_world(rbpart, (col1, rb_y), rot, tpad,
                                        ctx.catalog)
        if bot_w is None:
            return None
        placed = {rb: ((col1, rb_y), rot)}
        wires = [WireSeg(a=(nx, ny), b=(col1, ny), net=dis_net),
                 WireSeg(a=(col1, ny), b=top_w, net=dis_net)]
        boxes = []
        bb = self._body(rbpart, (col1, rb_y), rot, ctx)
        if bb is None:
            return None
        boxes.append(bb)

        ok = self._add_cap(placed, boxes, ctx, m["cap_ref"], timing_net,
                           (_snap(bot_w[0]), cap_y), bot_w)
        if not ok:
            return None
        if not self._add_ra(placed, wires, boxes, ctx, m, col1, (nx, ny)):
            return None
        return {"placed": placed, "wires": wires, "boxes": boxes}

    # --- shared plan pieces -------------------------------------------------

    def _add_cap(self, placed, boxes, ctx, cap_ref, timing_net, centre,
                 target) -> bool:
        """Timing cap at ``centre``, TIMING pad oriented toward ``target``
        (coincident when the geometry lines up). The ground pad is left to
        the GND glyph router — deliberately unwired."""
        cpart = ctx.part_at[cap_ref]
        tpad = self._pad_on(ctx, cap_ref, timing_net)
        if tpad is None:
            return False
        rot, _tw = pose_corridor.orient(cpart, centre, tpad, target,
                                        (0.0, 180.0), ctx.catalog)
        placed[cap_ref] = (centre, rot)
        bb = self._body(cpart, centre, rot, ctx)
        if bb is None:
            return False
        boxes.append(bb)
        return True

    def _add_ra(self, placed, wires, boxes, ctx, m, col1, node) -> bool:
        """Ra (when recognized) vertical at the first column, one row ABOVE
        row A, DISCH pad facing down and wired to the row; its rail pad is
        the power router's — deliberately unwired."""
        ra = m.get("ra_ref")
        if not ra:
            return True
        (nx, ny) = node
        rpart = ctx.part_at[ra]
        rpad = self._pad_on(ctx, ra, m["dis_net"])
        if rpad is None:
            return False
        ra_y = _snap(ny - _ROW_MM)
        rot, rw = pose_corridor.orient(rpart, (col1, ra_y), rpad,
                                       (col1, ny), (0.0, 180.0), ctx.catalog)
        placed[ra] = ((col1, ra_y), rot)
        wires.append(WireSeg(a=(col1, ny), b=rw, net=m["dis_net"]))
        bb = self._body(rpart, (col1, ra_y), rot, ctx)
        if bb is None:
            return False
        boxes.append(bb)
        return True

    # --- small resolvers (the fb_divider `_pad_on` / `_body` patterns) ------

    @staticmethod
    def _nets_of(ctx, ref: str) -> list[str]:
        return [n.name for n in (getattr(ctx.circuit, "nets", []) or [])
                if any(r == ref for r, _ in n.nodes)]

    @staticmethod
    def _net_owned(ctx, net_name: str, posed: set, anchor_pin) -> bool:
        """True iff every pin of ``net_name`` is inside the pose (a posed
        member, or the anchor DISCH pin the tap starts at)."""
        for net in getattr(ctx.circuit, "nets", []) or []:
            if net.name != net_name:
                continue
            return all(r in posed or (r, str(p)) == anchor_pin
                       for r, p in net.nodes)
        return False

    @staticmethod
    def _body(part, centre, rot, ctx):
        from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

        from ...sch.geometry import body_world_bbox
        lib = getattr(part, "symbol", None) or default_symbol_for(
            part.ref, getattr(part, "footprint", ""))
        trial = dataclasses.replace(part, at_mm=centre, rotation_deg=rot)
        try:
            return body_world_bbox(trial, lib, ctx.catalog)
        except Exception:
            return None

    @staticmethod
    def _pad_on(ctx, ref: str, net_name: str) -> Optional[str]:
        """Resolve a pad by NET ROLE, never by pad number."""
        for net in getattr(ctx.circuit, "nets", []) or []:
            if net.name != net_name:
                continue
            for r, pad in net.nodes:
                if r == ref:
                    return str(pad)
        return None


_timer_555: Primitive = register(Timer555Primitive())

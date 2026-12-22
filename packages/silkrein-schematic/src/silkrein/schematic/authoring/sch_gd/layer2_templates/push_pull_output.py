"""push_pull_output motif — recognize-then-draw (motif-library sprint).

The complementary totem-pole output stage (research note
``design/greenfield/motif_library/research/bjt_mosfet_stages.md`` §8): an
**NPN(top)/PNP(bottom)** — or **N-FET(top)/P-FET(bottom)** — complementary
emitter-follower pair stacked vertically about a shared OUTPUT node. The upper
N-type device's **collector/drain ties to a ``+V`` rail**; the lower P-type
device's **collector/drain ties to GND/the low rail**; their **emitters/sources
meet at the shared OUTPUT node** (the middle); their **bases/gates are tied to a
common DRIVE node** entering from the LEFT. This is the idiomatic class-AB/B
output buffer / gate-driver totem-pole.

The DEFINING fingerprint — and the disambiguation from every single-device
discrete stage and from the same-polarity ``coupled_mirror`` — is the
**complementary pair sharing BOTH a drive node AND an output node, stacked
rail-to-GND**:

* vs the single-device motifs (``mosfet_low_side_switch`` / ``high_side_switch``
  / ``source_follower`` / ``common_source_amp``, research §1/§2/§4/§5): those are
  ONE transistor. This motif requires a COMPLEMENTARY PAIR (one N-type + one
  P-type) wired into a shared totem — the partnered second device is the
  keystone the single-device detectors never look for, so they cannot fire here
  (their gate-series-R / source-on-GND / drain-on-rail-with-Rs tests all fail on
  the directly-tied complementary stack), and this motif never fires on their
  lone-transistor fixtures (no complementary partner).
* vs ``coupled_mirror`` (research §6): that is a same-polarity matched pair (or a
  two-IC bus). This motif demands OPPOSITE polarity — a same-polarity totem /
  mirror is rejected by the polarity guard, so the two never co-fire.

Idiomatic drawing (research note §8): VERTICALLY SYMMETRIC about the output
line. The NPN/N-FET on TOP at canonical rotation (collector/drain UP to the
rail, emitter/source DOWN to the output, base/gate LEFT); the PNP/P-FET on
BOTTOM mirrored about the horizontal axis (emitter/source UP to the output,
collector/drain DOWN to GND, base/gate LEFT). The two emitters meet at the
shared OUTPUT junction in the middle; OUTPUT exits RIGHT from it; the two bases
are tied by a vertical trunk on the LEFT whose midpoint takes the DRIVE input
exiting LEFT — a mirror image top↔bottom.

Terminals are resolved by NET ROLE (base/gate = the ``input`` pin sharing the
DRIVE net; emitter/source = the shared OUTPUT net; collector/drain = the rail/
GND pad), NEVER by a hardcoded pad string (research note §0.2: this install's
``Device:Q_NPN`` / ``Q_PNP`` use LETTER pads ``B/C/E``). GND and the ``+V`` rail
are left to the power-symbol router (never claimed in ``handled_nets``, per
``decoupler.py``); only the internal signal nets DRIVE + OUTPUT are wired here.

Recognition is connectivity + role/polarity heuristics, NOT subgraph
isomorphism.
"""
from __future__ import annotations

from dataclasses import replace

from ...sch.geometry import pin_world_position
from ...sch.power_symbols import power_symbol_for
from .._util import _is_transistor_ref, _lib_id
from ..ir import LabelGlyph, LocalLayout, PinRef, WireSeg
from .primitive import Match, Primitive, TemplateContext, register

_GRID = 7.62        # one 0.3in pin pitch — the stub/label lengths
_STACK = 15.24      # vertical centre-to-centre spread of the two devices (2 grid).
                    # Symmetric: each device sits one grid above/below the output
                    # line, so the emitters meet a half-grid either side of centre.


def _is_gnd(net_name: str) -> bool:
    if not power_symbol_for(net_name):
        return False
    u = net_name.upper()
    return "GND" in u or "VSS" in u or "VEE" in u


def _is_rail(net_name: str) -> bool:
    """A +V supply rail: backed by a power symbol but NOT a GND/VSS/VEE rail."""
    return bool(power_symbol_for(net_name)) and not _is_gnd(net_name)


def _polarity(part) -> str | None:
    """``'N'`` / ``'P'`` / ``None`` from the device lib_id (+ value). The
    complementary-pair keystone: N-type = NPN/NMOS/NJFET, P-type = PNP/PMOS/PJFET."""
    u = ((getattr(part, "value", "") or "") + " " + (_lib_id(part) or "")).upper()
    if "PNP" in u or "PMOS" in u or "PJFET" in u or "PCH" in u:
        return "P"
    if "NPN" in u or "NMOS" in u or "NJFET" in u or "NCH" in u:
        return "N"
    return None


def _net_index(circuit):
    """(pin_counts, nets_of): ref → #pin-appearances, ref → [nets touching it]."""
    pin_counts: dict = {}
    nets_of: dict = {}
    for net in circuit.nets:
        seen: set = set()
        for r, _p in net.nodes:
            pin_counts[r] = pin_counts.get(r, 0) + 1
            if r not in seen:
                seen.add(r)
                nets_of.setdefault(r, []).append(net)
    return pin_counts, nets_of


def _pads_of(circuit, ref) -> dict:
    """{pad: net_name} for every pad of ``ref`` (one net per pad)."""
    out: dict = {}
    for net in circuit.nets:
        for r, p in net.nodes:
            if r == ref:
                out[str(p)] = net.name
    return out


class PushPullOutputPrimitive:
    """Complementary push-pull / totem-pole output stage drawn vertically
    symmetric about the output line (N-type on top, P-type on bottom, emitters
    meeting at the shared OUTPUT in the middle, bases tied on the LEFT)."""

    name = "push_pull_output"

    def _input_pad(self, ctx, lib, qpads) -> str | None:
        """The base/gate pad — the pin the symbol types ``input``."""
        for p in qpads:
            try:
                if (ctx.catalog.pin_type(lib, p) or "").lower() == "input":
                    return p
            except Exception:
                pass
        return None

    def detect(self, ctx: TemplateContext) -> list[Match]:
        circuit = ctx.circuit
        parts = ctx.part_at
        pin_counts, _nets_of = _net_index(circuit)

        # Partition the 3-terminal transistors by polarity. The motif is a
        # COMPLEMENTARY pair, so we only ever match one N-type against one
        # P-type — a same-polarity pair (a totem-pole or a current mirror) is
        # rejected here, the separator from coupled_mirror (research §6/§8).
        n_devs: list[str] = []
        p_devs: list[str] = []
        for q in sorted(parts):
            if not _is_transistor_ref(q, parts) or pin_counts.get(q, 0) != 3:
                continue
            if len(_pads_of(circuit, q)) != 3:
                continue
            pol = _polarity(parts[q])
            if pol == "N":
                n_devs.append(q)
            elif pol == "P":
                p_devs.append(q)

        out: list[Match] = []
        used: set = set()
        for qn in n_devs:
            if qn in used:
                continue
            n_pads = _pads_of(circuit, qn)
            n_gate = self._input_pad(ctx, _lib_id(parts[qn]), n_pads)
            if n_gate is None:
                continue
            for qp in p_devs:
                if qp in used:
                    continue
                p_pads = _pads_of(circuit, qp)
                p_gate = self._input_pad(ctx, _lib_id(parts[qp]), p_pads)
                if p_gate is None:
                    continue

                # 1. SHARED DRIVE: both bases/gates on the same signal net.
                drive_net = n_pads[n_gate]
                if drive_net != p_pads[p_gate] or power_symbol_for(drive_net):
                    continue

                # 2. SHARED OUTPUT: a non-gate pad of EACH device on the same
                #    NON-power net (the emitters/sources meeting in the middle).
                out_pair = None
                for pn in n_pads:
                    if pn == n_gate:
                        continue
                    for pp in p_pads:
                        if pp == p_gate:
                            continue
                        if (n_pads[pn] == p_pads[pp]
                                and not power_symbol_for(n_pads[pn])):
                            out_pair = (pn, pp)
                            break
                    if out_pair is not None:
                        break
                if out_pair is None:
                    continue
                n_emit, p_emit = out_pair
                out_net = n_pads[n_emit]

                # 3. RAIL-to-GND STACK: the N device's remaining pad sits on a
                #    +V rail (it sources from the top); the P device's remaining
                #    pad sits on GND (it sinks to the bottom).
                n_coll = next((p for p in n_pads if p not in (n_gate, n_emit)), None)
                p_coll = next((p for p in p_pads if p not in (p_gate, p_emit)), None)
                if n_coll is None or p_coll is None:
                    continue
                if not _is_rail(n_pads[n_coll]) or not _is_gnd(p_pads[p_coll]):
                    continue

                used.add(qn)
                used.add(qp)
                out.append(Match(
                    primitive_name=self.name,
                    anchor=PinRef(qn, n_gate),
                    member_refs=(qn, qp),
                    meta={
                        "qn": qn, "qp": qp,
                        "n_gate": n_gate, "n_emit": n_emit, "n_coll": n_coll,
                        "p_gate": p_gate, "p_emit": p_emit, "p_coll": p_coll,
                        "drive_net": drive_net, "out_net": out_net,
                        "rail_net": n_pads[n_coll], "gnd_net": p_pads[p_coll],
                    },
                ))
                break
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        cat = ctx.catalog
        parts = ctx.part_at
        m = match.meta
        qn, qp = m["qn"], m["qp"]
        np_ = parts.get(qn)
        pp_ = parts.get(qp)
        if np_ is None or pp_ is None:
            return LocalLayout()
        qx, qy = np_.at_mm

        # The N-type on TOP at the rotation putting its collector/drain UP (to the
        # rail) and its emitter/source DOWN (to the output) — geometry-resolved so
        # it holds for any transistor symbol. The base/gate lands on the LEFT.
        def _orient_top():
            for rot in (0.0, 180.0):
                cand = replace(np_, at_mm=(qx, qy), rotation_deg=rot, mirror=None)
                try:
                    c = pin_world_position(cand, m["n_coll"], cat)
                    e = pin_world_position(cand, m["n_emit"], cat)
                except Exception:
                    continue
                if c[1] < e[1]:           # collector above emitter ⇒ device upright
                    return rot, None
            return 0.0, None

        n_rot, n_mir = _orient_top()
        n0 = replace(np_, at_mm=(qx, qy), rotation_deg=n_rot, mirror=n_mir)
        try:
            n_e = pin_world_position(n0, m["n_emit"], cat)
            n_b = pin_world_position(n0, m["n_gate"], cat)
        except Exception:
            return LocalLayout()

        # The P-type on BOTTOM, MIRRORED about the horizontal axis so it is the
        # vertical reflection of the top device: emitter/source UP (to the shared
        # output), collector/drain DOWN (to GND), base/gate LEFT — the idiomatic
        # totem reflection. Place it _STACK below the top device, x-aligned, then
        # pick the (rot, mirror) that lands its emitter ABOVE its collector AND
        # its base on the SAME side (left) as the top device's base.
        p_cx, p_cy = qx, qy + _STACK

        def _orient_bottom():
            best = None
            for rot in (0.0, 180.0):
                for mir in (None, "x"):
                    cand = replace(pp_, at_mm=(p_cx, p_cy),
                                   rotation_deg=rot, mirror=mir)
                    try:
                        c = pin_world_position(cand, m["p_coll"], cat)
                        e = pin_world_position(cand, m["p_emit"], cat)
                        b = pin_world_position(cand, m["p_gate"], cat)
                    except Exception:
                        continue
                    # emitter ABOVE collector (so it reaches up to the output) and
                    # base on the LEFT (same side as the top device's base).
                    if e[1] < c[1] and b[0] < p_cx:
                        # prefer the emitter/base x-aligned with the top device's.
                        score = abs(e[0] - n_e[0]) + abs(b[0] - n_b[0])
                        if best is None or score < best[0]:
                            best = (score, rot, mir)
            if best is None:
                return 0.0, "x"
            return best[1], best[2]

        p_rot, p_mir = _orient_bottom()
        p0 = replace(pp_, at_mm=(p_cx, p_cy), rotation_deg=p_rot, mirror=p_mir)
        try:
            p_e = pin_world_position(p0, m["p_emit"], cat)
            p_b = pin_world_position(p0, m["p_gate"], cat)
        except Exception:
            return LocalLayout()

        placed: dict = {qn: ((qx, qy), n_rot), qp: ((p_cx, p_cy), p_rot)}
        placed_mirror: dict = {}
        if n_mir:
            placed_mirror[qn] = n_mir
        if p_mir:
            placed_mirror[qp] = p_mir
        wires: list[WireSeg] = []
        labels: list[LabelGlyph] = []

        # --- OUTPUT (middle): the two emitters meet at a junction on the output
        #     column, midway between them (vertically symmetric). OUTPUT exits
        #     RIGHT from the junction to its owned label.
        out_x = n_e[0]
        jy = (n_e[1] + p_e[1]) / 2.0
        wires.append(WireSeg(a=(n_e[0], n_e[1]), b=(out_x, jy), net=m["out_net"]))
        wires.append(WireSeg(a=(p_e[0], p_e[1]), b=(out_x, jy), net=m["out_net"]))
        out_lbl = (out_x + _GRID, jy)
        wires.append(WireSeg(a=(out_x, jy), b=out_lbl, net=m["out_net"]))
        labels.append(LabelGlyph(at=out_lbl, net=m["out_net"]))

        # --- DRIVE (left): the two bases are tied by a vertical trunk; its
        #     midpoint (symmetric with the output junction) takes the DRIVE input
        #     exiting LEFT to its owned label — a mirror image of the output side.
        drv_x = n_b[0]
        bjy = (n_b[1] + p_b[1]) / 2.0
        wires.append(WireSeg(a=(n_b[0], n_b[1]), b=(drv_x, bjy), net=m["drive_net"]))
        wires.append(WireSeg(a=(p_b[0], p_b[1]), b=(drv_x, bjy), net=m["drive_net"]))
        drv_lbl = (drv_x - _GRID, bjy)
        wires.append(WireSeg(a=(drv_x, bjy), b=drv_lbl, net=m["drive_net"]))
        labels.append(LabelGlyph(at=drv_lbl, net=m["drive_net"]))

        # The N collector points UP (its +V rail glyph) and the P collector points
        # DOWN (its GND glyph) — both left to the power-symbol router (never
        # claimed). Only the internal signal nets DRIVE + OUTPUT are wired here.
        return LocalLayout(
            placed_parts=placed,
            wires=wires,
            labels=labels,
            placed_mirror=placed_mirror,
            handled_nets=frozenset({m["drive_net"], m["out_net"]}),
        )


_push_pull_output: Primitive = register(PushPullOutputPrimitive())

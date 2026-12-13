"""multi_channel_repeat motif — congruent per-channel posing (SR-402).

Multi-channel PMICs (``adp5052`` 5ch, ``tps65263`` 3ch, ``tps59124`` 2ch,
``ltm4644`` 4ch) are the largest fixtures in the corpus and carry 29% of the
legibility-floor residue — most of it ``divider_as_floaters`` (9 of the 12
corpus-wide occurrences sit on these three boards). They are drawn today as one
undifferentiated blob because every per-channel motif (``fb_divider``,
``compensation_network``) DECLINES the multi-channel case: posing each channel's
column independently against the same static occupancy pool lets two channels
pick the SAME corridor and collide, trading the cleared defect for new LETHALs
(measured: ``fb_divider`` on ``adp5052`` (0,2,11,36) -> (4,5,17,67), +4 LETHAL).

THE RECOGNIZER (issue SR-402, prototyped there)
---------------------------------------------
Regulator fixtures carry role information in NET NAMES and the channel index is
a numeric suffix (``FB1``/``FB2``/``FB3``). Grouping nets by
``(role_stem, channel_index)`` and keeping stems shared by >=2 indices recovers
the channel structure exactly. Requiring **>=3 shared role stems across >=2
indices** is the whole false-positive story — it rejects ``tps546c25``'s two
mode-select straps (1 shared stem) and every single-channel part (0).

STATUS: recognizer SHIPPED; congruent-block pose SHIPPED for the banded case
----------------------------------------------------------------------------
The recognizer + congruence detector above (``has_multi_channel_pmic`` /
``congruent_channels``) are exact on the corpus and fully tested.

The pose is ``_apply_multi_channel_repeat`` at the bottom of this module — a
glue-level region mutator (the ``coupled_mirror`` shape), NOT a Primitive
emit. History that shaped it, all measured on this corpus:

* the first cut (a Primitive emit posing the dividers sequentially against a
  shared occupancy pool, near the FB pins) REGRESSED all three carriers
  (tps65263 (0,3,8,30)->(2,8,6,35); tps59124 (0,3,6,49)->(1,1,5,48); adp5052
  (0,2,11,36)->(4,8,9,55)) — near-pin columns collide with the IC body and
  the other channels' scattered passives;
* relocating the WHOLE congruent core per channel into blocks beside each
  channel's own pin band, with the FB net WIRED and everything else left
  labelled, is what wins: tps65263 (0,3,8,30) -> (0,2,11,35), strict
  (lethal,HARD) improvement, divider_as_floaters 3->1;
* adp5052 and tps59124 still REGRESS under this banded pose and are declined.
  The "per-topology block template" framing this docstring used to carry for
  them was WRONG — re-measured 2026-07-30, both lose on WIRE COLLATERAL, not on
  the block model: tps59124 gained 3 ``wire_through_body`` LETHALs (wires
  crossing U1's and a Q's body) and adp5052 gained an ``inter_net_wire_crossing``
  plus a ``label_inside_body``. In BOTH the divider count still dropped, i.e.
  the pose was doing its job and paying for it elsewhere.
  tps59124's cause is now fixed (the body-width bug below); adp5052's crossing
  is open.

THE BODY-WIDTH BUG (fixed 2026-07-30)
-------------------------------------
The slot/lane collision tests used the ``_SLOT_HALF_W`` constant instead of each
item's real ``label_aware_half_extents``. That constant is calibrated for the
2-pin passives that make up tps65263's core (half-widths 3.63-5.03). tps59124's
core ALSO contains its Q1-Q4 half-bridge FETs, and since the regulator fixtures
carry no ``_lib_symbols`` those render as a ``Conn_01x06`` placeholder measuring
**hw = 16.08 mm, 4.2x the constant** — so the pose tested a +-3.81 mm box and
dropped a ~32 mm body across U1/Q. Lane occupancy had the mirror-image blind
spot: keyed by lane x, it never compared items in DIFFERENT lanes, while a 32 mm
body spans three of the 10.16 mm lanes. Both tests are width-aware now;
tps59124 consequently cannot slot its FETs and declines the fixture outright,
which is this module's own rule and is byte-identical.

⚠ THE POSE SHIPS ON NO FIXTURE TODAY (SR-734, re-measured 2026-08-06)
--------------------------------------------------------------------
``multi_channel_repeat`` appears in **0 of the recorded combo goldens** and in
no floor-baseline entry, so every published SR-402 number — including this
docstring's — is a BAKED-COMBO measurement, not the artifact any user receives.
Measured at the selector's real decision point on tps65263 (chosen =
``{connection_aware_orient}``):

    chosen        serial_lex (0, 3, 44, 27)   overlay 0
    chosen + mcr  serial_lex (0, 0, 50, 32)   overlay 2   <- clears ALL 3 HARD

``trigger`` and ``improves`` both pass; historically the pose was rejected by
``GuardPolicy`` on the ``overlay`` dimension. SR-734's correction thread + the
2026-08-06 re-measure named both halves of that precisely:

* the kind is ``wire_over_power_glyph`` (a wire across a GND glyph — measured
  at (181.61, 82.55) and (171.45, 87.63)), NOT glyph-on-glyph stacking; and
* the count is FRAME-DEPENDENT. The candidate frame (``_build_candidate``
  builds with the cosmetic last-actors OFF for scoring neutrality) carries 2;
  the same combo through ``cached_run_once`` (build actors ON, plain
  serialize) carries 1; the FULL ship frame (``golden.SERIALIZE_KW`` —
  ``pierce_clear`` et al., the sheet a user receives) carries **0**. Both
  "overlays" are transient candidate-frame artifacts, so there is no
  shipped-frame defect for the pose to fix.

The rank-18 lever therefore declares ``GuardPolicy(overlay_final_frame=True)``
(SR-734): ``Lever.accept`` re-judges a sole-overlay decline on the final frame
(``registry._final_frame_overlay``), which ACCEPTS ``chosen+mcr`` here —
overlay stays never-declinable in the frame it is judged on. What still
keeps the pose out of production is the SR-708 size gate: tps65263 (31 parts)
and adp5052 (34) sit above ``_AUTO_LEVER_MAX_PARTS = 30``, so a bare
``run_on_spec`` never runs selection on them (and ``golden.select_combo``
mirrors that — SR-826); tps59124 declines at the pose level (body-width rule
below) and ltm4644's chosen build is (0, 0) so the trigger never fires.

SELECTOR-GATED LEVER (rank 18)
------------------------------
It repositions a region of an already-solved layout, so like ``fb_divider`` /
``compensation_network`` it earns its place per-fixture
through the registry's strictly-fewer-(lethal,HARD) accept, and is byte-identical
when not selected. Rank 18 (after all three per-channel motifs) because it is the
most cascade-prone — it repositions across whole channels.
"""
from __future__ import annotations

import dataclasses

from silkroute.core.authoring.sch.net_roles import channel_index, is_ground_net, role_stem

from ..ir import LocalLayout, PinRef
from .primitive import Match, Primitive, TemplateContext, register

_MIN_SHARED_STEMS = 3
_MIN_CHANNELS = 2

_GRID_MM = 1.27


def _snap(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


def _shared_channel_stems(circuit) -> dict:
    """``{role_stem: sorted[channel_idx]}`` for stems shared by >=2 channels.

    Channel index is the trailing numeric net suffix; ground nets are excluded
    (``PGND1``/``PGND2`` are per-channel returns, not a repeated role)."""
    from collections import defaultdict
    stems: dict = defaultdict(set)
    for net in getattr(circuit, "nets", []) or []:
        ci = channel_index(net.name)
        if ci is not None and not is_ground_net(net.name):
            stems[role_stem(net.name)].add(ci)
    return {s: sorted(idx) for s, idx in stems.items() if len(idx) >= _MIN_CHANNELS}


def has_multi_channel_pmic(circuit) -> bool:
    """True when the sheet is a multi-channel PMIC: >=3 role stems each shared by
    >=2 channel indices. This threshold is the entire false-positive story
    (rejects ``tps546c25``'s 1 mode-select stem and every single-channel part)."""
    shared = _shared_channel_stems(circuit)
    if len(shared) < _MIN_SHARED_STEMS:
        return False
    all_idx = set().union(*shared.values()) if shared else set()
    return len(all_idx) >= _MIN_CHANNELS


def _channel_part_sigs(circuit) -> dict:
    """``{channel_idx: {ref: role_sig}}`` for every non-IC part on a
    channel-indexed net. A part's role_sig is ``(type_prefix,
    sorted(connected role-stems, GND folded))`` — the congruence alphabet."""
    from collections import defaultdict
    nets = list(getattr(circuit, "nets", []) or [])
    nets_of: dict = defaultdict(list)
    for net in nets:
        for ref, _pad in net.nodes:
            nets_of[ref].append(net.name)

    def sig(ref):
        conns = {("GND" if is_ground_net(nm) else role_stem(nm))
                 for nm in nets_of[ref]}
        return (ref[0].upper(), tuple(sorted(conns)))

    chan_parts: dict = defaultdict(dict)
    for net in nets:
        ci = channel_index(net.name)
        if ci is None:
            continue
        for ref, _pad in net.nodes:
            if ref.startswith("U"):
                continue
            chan_parts[ci][ref] = sig(ref)
    return chan_parts


def congruent_channels(circuit) -> dict:
    """The congruent CORE: for each channel, the multiset of per-part role
    signatures ``(type_prefix, sorted(connected role-stems, GND folded))`` that
    is shared (with equal multiplicity) by >=2 channels. Channels missing a core
    role (e.g. ``adp5052`` ch5 = LDO) are dropped. Returns ``{channels, core}``.

    This is the congruence contract: every returned channel carries the same
    core role multiset, so channel *k* IS a structural repeat of channel 1."""
    from collections import defaultdict
    if not has_multi_channel_pmic(circuit):
        return {"channels": [], "core": {}}
    chan_parts = _channel_part_sigs(circuit)

    per_chan_ms: dict = {}
    for ci, parts in chan_parts.items():
        m: dict = defaultdict(int)
        for s in parts.values():
            m[s] += 1
        per_chan_ms[ci] = m
    if not per_chan_ms:
        return {"channels": [], "core": {}}
    all_sigs = set().union(*[set(m) for m in per_chan_ms.values()])
    core: dict = {}
    for s in all_sigs:
        present = [m.get(s, 0) for m in per_chan_ms.values() if m.get(s, 0)]
        if len(present) >= _MIN_CHANNELS:
            core[s] = min(present)
    congruent = sorted(ci for ci, m in per_chan_ms.items()
                       if all(m.get(s, 0) >= mult for s, mult in core.items()))
    if len(congruent) < _MIN_CHANNELS or not core:
        return {"channels": [], "core": {}}
    return {"channels": congruent, "core": dict(sorted(core.items(),
                                                       key=lambda kv: str(kv[0])))}


class MultiChannelRepeatPrimitive:
    """Congruent per-channel divider posing for multi-channel PMICs (SR-402)."""

    name = "multi_channel_repeat"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        # OPT-IN / selector-gated — byte-identical when the lever is off.
        if not getattr(ctx, "use_multi_channel_repeat", False):
            return []
        if not has_multi_channel_pmic(ctx.circuit):
            return []

        # Delegate divider RECOGNITION to fb_divider (its FB-stem + top/bottom-leg
        # discriminators are the authority). fb_divider marks these multi_channel
        # and declines them in emit — we take ownership here.
        from .fb_divider import FbDividerPrimitive
        fb_ctx = dataclasses.replace(ctx, use_fb_divider=True)
        divs = [m.meta for m in FbDividerPrimitive().detect(fb_ctx)
                if m.meta.get("channel")]
        if len(divs) < _MIN_CHANNELS:
            return []
        # A single Match for the whole set — emit poses all channels together so
        # they share ONE growing occupancy pool.
        first = divs[0]
        members = tuple(r for d in divs
                        for r in (d["r_top"], d["r_bot"])
                        if r) + tuple(d["c_ff"] for d in divs if d.get("c_ff"))
        return [Match(
            primitive_name=self.name,
            anchor=PinRef(first["ic_ref"], str(first["ic_pad"])),
            member_refs=members,
            meta={"dividers": divs},
        )]

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        # The pose lives in ``_apply_multi_channel_repeat`` (glue-level region
        # mutator, same flag): it relocates the WHOLE congruent core per channel
        # before centering/templates/routing, so by the time templates run the
        # divider already sits beside its band and Layer-1 wires it directly.
        # Emitting a second, near-pin divider pose here would fight it — the
        # sequential near-pin pose (the measured first cut, numbers in the
        # module docstring) lived here and REGRESSED all three carriers.
        # detect() still owns recognition (and the tests that pin it).
        return LocalLayout()


_multi_channel_repeat: Primitive = register(MultiChannelRepeatPrimitive())


# ---------------------------------------------------------------------------
# The congruent channel-block pose (SR-402, glue-level region mutator)
# ---------------------------------------------------------------------------
# Runs from ``glue._run_once`` under ``if multi_channel_repeat:`` (the
# coupled_mirror shape), BEFORE sheet-centering/templates/routing, so the
# router + classifier see the relocated blocks and wire the short intra-block
# nets directly — a WIRED FB tap is what actually clears divider_as_floaters
# (a label-connected far block keeps >=2 labels on the tap net = still a
# floater, measured in the SR-402 closeout).
#
# The pose model (probed 2026-07-24, scratchpad/mcr_pin_band_probe.py): each
# channel's IC pins form y-grouped bands on one edge, but the bands are NOT
# uniformly pitched (tps65263 ch2/ch3/ch1 top-to-bottom), NOT identically
# ordered (ch3's band is ch1's reflected), and NOT always contiguous
# (tps59124 ch1 splits around ch2; adp5052's FB pins sit far from the power
# group). So each channel's block is derived from ITS OWN band geometry —
# every core part is slotted beside the rows of the pins it connects to —
# which makes corresponding blocks congruent up to the band's own
# translation/reflection instead of forcing a uniform stack the pins don't
# have.

# Lane offsets from the band's pin-tip x, nearest first (multiples of the
# 1.27 mm grid). Pitch is calibrated to the tps65263 HAND GOLD, which spreads
# parts on ~10-20 mm pitches — the measured v1 with 6.35 mm lanes packed the
# blocks so tight the GND glyphs under the caps were pierced by every through
# wire (+7 wire_through_own_power_body).
_LANE_OFFSETS = (11.43, 21.59, 31.75, 41.91, 52.07, 62.23, 72.39, 82.55)
# Vertical room a slotted part claims inside its lane (body + clearance).
_SLOT_HALF_H = 6.35
# Extra room reserved BELOW a grounded part for its GND glyph — a glyph is
# ~5 mm tall and a wire through it is a HARD (wire_through_own_power_body).
_GLYPH_ROOM = 5.08
# Horizontal half-extent used for the static-collision test of a slot.
_SLOT_HALF_W = 3.81


def _pmic_ref(circuit) -> str | None:
    """The multi-channel PMIC: the U-part on the most channel-indexed nets."""
    from collections import Counter
    counts: Counter = Counter()
    for net in getattr(circuit, "nets", []) or []:
        if channel_index(net.name) is None:
            continue
        for ref, _pad in net.nodes:
            if ref.startswith("U"):
                counts[ref] += 1
    if not counts:
        return None
    # Deterministic: highest count, then lowest ref.
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]


def _apply_multi_channel_repeat(parts, circuit, catalog, *, diag=None) -> set:
    """Relocate every congruent channel's core into a tidy per-band block.

    Pure geometry over ``parts`` (no wires — Layer-1 wires the short nets
    directly once the parts sit beside their pins). Returns the set of refs it
    moved; the caller threads it through the decap de-collision / legibility
    exclusion unions so downstream passes leave the blocks alone. Empty set =
    declined (no multi-channel PMIC, or the geometry didn't resolve)."""
    from dataclasses import replace

    from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

    from ...sch.geometry import body_world_bbox, pin_world_position
    from ...sch.keepout import label_aware_half_extents

    cong = congruent_channels(circuit)
    channels = cong["channels"]
    core = cong["core"]
    if not channels or not core:
        return set()
    ic_ref = _pmic_ref(circuit)
    if ic_ref is None or ic_ref not in parts:
        return set()
    icpart = parts[ic_ref]
    ic_x = icpart.at_mm[0]

    chan_parts = _channel_part_sigs(circuit)

    # --- per-channel band geometry off the live placement ------------------
    # band[ci] = {stem: [pin (x, y), ...]} for the PMIC's pins on channel nets.
    bands: dict = {}
    for net in getattr(circuit, "nets", []) or []:
        ci = channel_index(net.name)
        if ci is None or ci not in channels or is_ground_net(net.name):
            continue
        for ref, pad in net.nodes:
            if ref != ic_ref:
                continue
            try:
                xy = pin_world_position(icpart, str(pad), catalog)
            except Exception:
                continue
            bands.setdefault(ci, {}).setdefault(role_stem(net.name), []).append(xy)

    # Static obstacles: bodies of everything we are NOT moving (the IC body
    # itself sits inboard of the pin tips, so it never overlaps an outboard
    # lane, but shared input banks / EN straps / neighbouring channels' NON-core
    # parts can sit exactly where a block wants to go).
    owned: set = set()
    for ci in channels:
        for ref, s in chan_parts.get(ci, {}).items():
            if s in core and ref in parts:
                owned.add(ref)
    static_boxes: list = []
    for ref, part in sorted(parts.items()):
        if ref in owned or ref == ic_ref:
            continue
        lib = getattr(part, "symbol", None) or default_symbol_for(
            part.ref, getattr(part, "footprint", ""))
        try:
            bb = body_world_bbox(part, lib, catalog)
        except Exception:
            continue
        static_boxes.append(bb)

    def _clear_of_static(x, lo, hi, hw=_SLOT_HALF_W):
        # SR-402 follow-up: ``hw`` is the item's REAL label-aware half-width. It
        # used to be the _SLOT_HALF_W constant, which is calibrated for the 2-pin
        # passives that make up tps65263's core (hw 3.6-5.0) and is wildly wrong
        # for a core containing multi-pin bodies: tps59124's congruent core
        # includes its Q1-Q4 half-bridge FETs, whose placeholder symbol
        # (Conn_01x06, the regulator fixtures carry no _lib_symbols) measures
        # hw=16.08 — 4.2x the constant. The pose therefore tested a +-3.81 mm box,
        # dropped a 32 mm-wide body on top of U1/Q, and the wires that then had to
        # cross it were tps59124's three wire_through_body LETHALs.
        for (x0, y0, x1, y1) in static_boxes:
            if (x - hw < x1 + 2.54 and x + hw > x0 - 2.54
                    and lo < y1 + 2.54 and hi > y0 - 2.54):
                return False
        return True

    moved: dict = {}
    # Lane occupancy is GLOBAL (keyed by the snapped lane x), not per-channel:
    # neighbouring bands can nearly touch (tps65263 ch3's band ends 2.5 mm above
    # ch1's), so two channels' blocks in the same lane must see each other.
    #
    # SR-402 follow-up: keyed by lane x, this only ever compared items in the SAME
    # lane. With _LANE_OFFSETS on a ~10.16 mm pitch that is sound for a 2-pin
    # passive (hw<=5) but not for a wide body — a relocated tps59124 FET spans
    # ~32 mm, i.e. three lanes, and two of them in adjacent lanes overlapped
    # without either seeing the other. ``placed_rects`` is the width-aware twin:
    # every accepted item's real (x0, x1, lo, hi) box, tested against the
    # candidate's real box regardless of lane.
    lane_used: dict = {}
    placed_rects: list = []

    def _clear_of_placed(x, lo, hi, hw):
        for (px0, px1, plo, phi) in placed_rects:
            if x - hw < px1 and x + hw > px0 and lo < phi and hi > plo:
                return False
        return True
    # Tap corridors: each placed item's wire back to its pin row is a
    # horizontal strip (y, x_from, x_to) nothing later may park on. Without
    # this the taps criss-cross the neighbouring blocks and the crossing-trunk
    # cleaner demotes the wires straight back to labels — measured: FB2/FB3/
    # BST2/BST3 trunks all label-demoted, divider_as_floaters back to 3.
    corridors: list = []
    # Body spans per lane — finer than lane_used's slot intervals. A tap may
    # legitimately pass through a column's own tap-row GAP (between its two
    # bodies); only an actual body (or the glyph zone under a grounded part)
    # blocks it. Checking whole slots instead declines everything.
    lane_bodies: dict = {}

    def _corridor_clear(lx, body_spans, hw):
        for (cy, x0, x1) in corridors:
            if lx - hw < x1 and lx + hw > x0:
                for (blo, bhi) in body_spans:
                    if blo < cy + 1.27 and bhi > cy - 1.27:
                        return False
        return True

    def _crosses_used(lx, tap_y, tip):
        """Would a horizontal tap at tap_y from lane lx to the pin tips run
        through an already-placed BODY in a nearer lane — or through a STATIC
        body that was never relocated? (tps59124's three wire_through_body
        LETHALs were FB taps raking unmoved non-core parts.)"""
        x0, x1 = (lx, tip) if lx <= tip else (tip, lx)
        for ox, spans in lane_bodies.items():
            if not (x0 < ox < x1):
                continue
            for (blo, bhi) in spans:
                if blo - 1.27 < tap_y < bhi + 1.27:
                    return True
        for (sx0, sy0, sx1, sy1) in static_boxes:
            if sx1 > x0 and sx0 < x1 and sy0 - 1.27 < tap_y < sy1 + 1.27:
                return True
        return False

    # Channels pack in band-y order (top first) so contention resolves the same
    # way every build.
    edges: dict = {}
    for ci in channels:
        pts = [p for pts in bands.get(ci, {}).values() for p in pts]
        if pts:
            edges[ci] = (min(p[1] for p in pts), max(p[1] for p in pts))
    order = sorted(edges, key=lambda c: edges[c][0])

    # --- phase 1: group every channel's core into COLUMN PAIRS + singles ----
    # A column pair = two passives sharing a stem, exactly one grounded: the
    # FB divider (R over R at the FB row), the comp network (R over C), the
    # output filter (L over C_out). Drawing each as ONE vertical unit is both
    # the idiom and what makes the packing tractable — 8 loose parts never fit
    # beside an 18 mm band, 3 columns + 2 singles do.
    from .fb_divider import _FB_STEM
    all_items: list = []   # (prio, band_rank, anchor, kind, refs, ci, tip_x, sign)
    geo: dict = {}         # ci -> (tip_x, sign)
    for rank, ci in enumerate(order):
        band = bands.get(ci)
        if not band:
            continue
        pin_pts = [p for pts in band.values() for p in pts]
        tip_x = sum(p[0] for p in pin_pts) / len(pin_pts)
        band_cy = (min(p[1] for p in pin_pts) + max(p[1] for p in pin_pts)) / 2.0
        sign = -1.0 if tip_x <= ic_x else 1.0     # lanes go outboard
        geo[ci] = (tip_x, sign)
        stem_row = {s: sum(p[1] for p in pts) / len(pts)
                    for s, pts in band.items()}
        sig_of = chan_parts[ci]
        refs = sorted(r for r, s in sig_of.items() if s in core and r in parts)

        used_in_pair: set = set()
        for s in sorted({t for r in refs for t in sig_of[r][1] if t != "GND"}):
            sharers = [r for r in refs if r not in used_in_pair
                       and sig_of[r][0] in "RCL"
                       and s in sig_of[r][1] and "GND" in sig_of[r][1]]
            partners = [r for r in refs if r not in used_in_pair
                        and sig_of[r][0] in "RCL"
                        and s in sig_of[r][1] and "GND" not in sig_of[r][1]]
            if len(sharers) != 1 or not partners:
                continue
            top, bot = sorted(partners)[0], sharers[0]
            tap = stem_row.get(s)
            if tap is None:      # internal stem (N_COMP): tap at the top
                rows = [stem_row[t] for t in sig_of[top][1] if t in stem_row]
                tap = sum(rows) / len(rows) if rows else band_cy
            # Divider columns place FIRST, globally: the wired FB tap is the
            # whole point of the pose, so they get the inner lanes.
            prio = 0 if _FB_STEM.match(s) else 1
            all_items.append((prio, rank, tap, "col", (top, bot), ci))
            used_in_pair |= {top, bot}
        for r in refs:
            if r in used_in_pair:
                continue
            rows = [stem_row[t] for t in sig_of[r][1] if t in stem_row]
            anchor = sum(rows) / len(rows) if rows else band_cy
            grounded = "GND" in sig_of[r][1]
            all_items.append((3 if grounded else 2, rank, anchor,
                              "single", (r,), ci))

    def _extent(r, rot):
        part = parts[r]
        lib = getattr(part, "symbol", None) or default_symbol_for(
            part.ref, getattr(part, "footprint", ""))
        try:
            return label_aware_half_extents(
                replace(part, rotation_deg=rot), lib, catalog)
        except Exception:
            return (_SLOT_HALF_W, _SLOT_HALF_H)

    # --- phase 2: place items globally, dividers first ----------------------
    # Columns take the INNERMOST free lane; grounded singles terminate at a
    # GND glyph (nothing routes past them) so they go OUTERMOST. Slots are
    # intervals of the parts' real label-aware extents + glyph room below
    # anything grounded. Each placement also (a) keeps its body off every
    # earlier item's tap corridor and (b) keeps its own tap corridor off every
    # earlier body — the crossings this avoids are what previously got the
    # wires label-demoted by the crossing-trunk cleaner.
    declined: set = set()
    for prio, rank, anchor, kind, refs_t, ci in sorted(
            all_items, key=lambda t: (t[0], t[1], t[2], t[4])):
        if ci in declined:
            continue
        tip_x, sign = geo[ci]
        sig_of = chan_parts[ci]
        placed_at = None
        if kind == "col":
            a, b = refs_t
            hh_top = _extent(a, 0.0)[1]
            hh_bot = _extent(b, 0.0)[1]
            lanes = _LANE_OFFSETS
        else:
            a, = refs_t
            grounded = "GND" in sig_of[a][1]
            rot_s = 90.0 if sig_of[a][0] == "L" else 0.0
            hh_s = _extent(a, rot_s)[1]
            lanes = (tuple(reversed(_LANE_OFFSETS)) if grounded
                     else _LANE_OFFSETS)
        # All (lane, y-shift) candidates ranked by a combined cost — a
        # lane-first scan slides items 25+ mm down the sheet before trying the
        # next lane (measured: ch2's comp column landed in ch3's strip). A
        # y-shift costs double a lane-shift: tap alignment is the wiring. The
        # lane term uses the item's own preference position, not the raw
        # offset — grounded singles prefer OUTER lanes.
        cands = []
        for li, off in enumerate(lanes):
            for step in range(49):     # 0, ±1.27 … ±30.48 (grid pairs)
                dy = (step + 1) // 2 * 1.27 * (1 if step % 2 else -1)
                cands.append((2.0 * abs(dy) + li * 10.16, li, step, off, dy))
        for _cost, _li, _step, off, dy in sorted(cands):
            lx = _snap(tip_x + sign * off)
            used = lane_used.setdefault(lx, [])
            tap_y = _snap(anchor + dy)
            if kind == "col":
                top_y = _snap(anchor + dy - 7.62)
                bot_y = _snap(anchor + dy + 7.62)
                lo = top_y - hh_top
                hi = bot_y + hh_bot + _GLYPH_ROOM
                hw = max(_extent(a, 0.0)[0], _extent(b, 0.0)[0])
                bodies = [(top_y - hh_top, top_y + hh_top),
                          (bot_y - hh_bot, bot_y + hh_bot + _GLYPH_ROOM)]
            else:
                lo = tap_y - hh_s
                hi = tap_y + hh_s + (_GLYPH_ROOM if grounded else 0.0)
                hw = _extent(a, rot_s)[0]
                bodies = [(lo, hi)]
            if any(lo < uhi and hi > ulo for (ulo, uhi) in used):
                continue
            if not _clear_of_static(lx, lo, hi, hw):
                continue
            # Width-aware neighbour test (SR-402 follow-up) — catches the wide
            # body that straddles lanes, which lane_used cannot see.
            if not _clear_of_placed(lx, lo, hi, hw):
                continue
            # Corridor discipline applies to the FB TAPS only — they are the
            # only nets drawn as wires (glue wires FB, labels the rest), so
            # they are the only crossings that can exist. Every body must stay
            # off an FB corridor; only an FB column's own tap must not run
            # through an earlier body.
            if not _corridor_clear(lx, bodies, hw):
                continue
            if prio == 0 and _crosses_used(lx, tap_y, tip_x):
                continue
            placed_at = (lx, lo, hi, tap_y, bodies,
                         (top_y, bot_y) if kind == "col" else (tap_y,))
            break
        if placed_at is None:
            # A channel that cannot be fully slotted is not posed at all — a
            # half-relocated block is worse than the scattered default.
            import os
            if os.environ.get("MCR_DEBUG"):
                print(f"[mcr] ch{ci} DECLINED at {refs_t} "
                      f"(anchor {anchor:.1f}, kind {kind})")
            declined.add(ci)
            continue
        lx, lo, hi, tap_y, bodies, ys = placed_at
        lane_used[lx].append((lo, hi))
        lane_bodies.setdefault(lx, []).extend(bodies)
        placed_rects.append((lx - hw, lx + hw, lo, hi))
        if prio == 0:      # only the FB taps become wires (corridor to guard)
            corridors.append((tap_y, min(lx, tip_x), max(lx, tip_x)))
        if kind == "col":
            moved[a] = ((lx, ys[0]), 0.0)
            moved[b] = ((lx, ys[1]), 0.0)
        else:
            moved[a] = ((lx, ys[0]), rot_s)
    for ci in declined:
        for rr in list(moved):
            if rr in chan_parts.get(ci, {}):
                del moved[rr]

    if len([ci for ci in channels
            if any(r in moved for r in chan_parts.get(ci, {}))]) < _MIN_CHANNELS:
        return set()

    for r, (xy, rot) in moved.items():
        parts[r] = replace(parts[r], at_mm=xy, rotation_deg=rot)
    if diag is not None and moved:
        diag.record(component="multi_channel_repeat", subject=ic_ref,
                    decision="posed", rule="congruent_channel_blocks",
                    rationale=f"{len(moved)} part(s) in "
                              f"{len(channels)} channel block(s)")
    return set(moved)

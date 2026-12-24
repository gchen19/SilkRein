"""The lever declarations: ``GuardPolicy``, ``Improvement``, ``Lever``, every trigger / improvement
predicate, and the ``LEVERS`` table.

Split out of :mod:`registry` (SR-1820); re-exported there.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import replace as _dc_replace
from typing import Optional

from . import build_deadline as _build_deadline
from . import lead_clear as _lead_clear
from . import lever_fan_out as _fan_out
from . import lever_wire_first as _wire_first
from . import name_lens as _name_lens
from . import ship_guard as _ship_guard
from .layer3_judgment.detectors import (
    _BUS_ALIGNED_CEIL_MM,
    _BUS_SCATTER_TRIGGER_MM,
    _coupled_pair_for_mirror,
    _current_mirror_pair,
    _dropped_port_nets,
    _has_comb_bank,
    _has_compensation_network,
    _has_fb_divider,
    _has_fb_divider_column,
    _has_indicator_motif,
    _signal_bus_scatter,
)
from .registry_frames import (
    _diag_lex_final,
    _family,
    _final_frame_overlay,
    _netlist_preserved_or_unknown,
)
from .scoring import _orient_override_metrics, _serialized_caption_overlaps
from .selection import _override_holds

# Build tuple indices (see selection._build_candidate):
# [0]=combo [1]=RunResult [2]=honest_area [3]=serial lex [4]=xnet [5]=overlay [6]=crossing


@dataclass(frozen=True)
class _Ctx:
    """Per-selection constants every lever predicate may read."""
    spec: dict
    circuit: object
    ref_map: dict


#: SR-1634 A/B switch: when True every lever's guard also holds the wire-cost
#: dimension (``objective.wire_holds``). Default False = byte-identical selection.
WIRE_GUARD_ALL = False
#: SR-1634 arm 2 A/B switch (default OFF): re-rank the folded pick on routed wire
#: cost within its floor — see ``objective.wire_prefer_rerank``.
WIRE_PREFER = False
WIRE_PREFER_MIN_GAIN = 0.15


@dataclass(frozen=True)
class GuardPolicy:
    """The declarative no-regression contract (kickoff slice 2): which dimensions
    of the shared ``_override_holds`` predicate this lever must HOLD (``<=``) on.
    Lethal + HARD are not represented — they are never declinable (enforced
    inside ``_override_holds``; slice 3's absolute floor tightens there).
    Defaults = the historical override contract (what stages 3-8 always used).

    ``overlay_final_frame`` (SR-734, opt-in): when a candidate that strictly
    improves its lever's metric is declined on the overlay dimension ALONE,
    re-judge that one dimension on the FINAL emit frame of both combos
    (``_final_frame_overlay``) instead of the candidate frame. The candidate
    frame is built with the cosmetic last-actors OFF (scoring neutrality), so
    its overlay count can carry TRANSIENT defects the shipped emit clears —
    measured on tps65263, ``chosen+mcr`` reads overlay 0→2 there while the
    ship frame carries 0→0. Overlay stays never-declinable in the frame it is
    judged on. OPT-IN per lever rather than universal, and deliberately so:
    the unscoped variant was swept over the full corpus (2026-08-06) and its
    one pick change — tps56a37, where per-step final-frame holds let a
    pin_anchor merge through whose LATER composition (fb_divider + host_nudge
    rescue) shipped overlay 0→1 — was a shipped-frame regression. A per-step
    lens cannot see composition, so it is declared only on levers whose
    improvement is the strict serialized (lethal, HARD) drop and whose decline
    was measured to be a pure frame artifact (multi_channel_repeat,
    cap_caption_decrowd and fb_divider today)."""
    soft: bool = False
    soft_final_frame: bool = False
    #: SR-1661 — re-judge the never-declinable tiers on the FINAL emits when a
    #: candidate that recovers a net's only name is declined on them alone.
    #: Mechanism, measurements and the trap: ``name_lens`` + its design note.
    lethal_final_frame: bool = False
    cosmetic: bool = False
    overlay: bool = True
    overlay_final_frame: bool = False
    #: SR-2841 — a candidate about to be ACCEPTED is also asked, on the sheet it
    #: SHIPS (``ship_guard.shipped_lethal_holds``), not to carry more LETHALs
    #: than the incumbent's shipped sheet. Tightens only: it can turn an accept
    #: into a decline, never the reverse. Opt-in, declared where the stage the
    #: candidate frame skips (``glyph_pierce_refine``) was measured to mint one.
    lethal_shipped_hold: bool = False
    crossing: bool = True
    xnet: bool = True
    wofp: bool = True
    wops: bool = True
    wtb: bool = True
    wob: bool = True
    wire: bool = False   # SR-1634: hold routed wire cost within tolerance

    def holds(self, ctx, cand, chosen, *, lethal: bool = True,
              hard: bool = True) -> bool:
        return _override_holds(
            cand, chosen, ctx.circuit, soft=self.soft, cosmetic=self.cosmetic,
            overlay=self.overlay, crossing=self.crossing, xnet=self.xnet,
            wofp=self.wofp, wops=self.wops, wtb=self.wtb, wob=self.wob,
            lethal=lethal, hard=hard, wire=self.wire or WIRE_GUARD_ALL)


@dataclass(frozen=True)
class Improvement:
    """The lever's named improvement metric + direction — what it must STRICTLY
    deliver for a candidate to displace the chosen (the guard alone never
    advances a lever; ties keep the incumbent). ``fn(ctx, cand, chosen)`` returns
    True when the candidate improves the named metric."""
    name: str
    fn: Callable


@dataclass(frozen=True)
class Lever:
    """One declarative lever. ``trigger``/``candidates``/``improvement``/``guard``
    all read the CURRENT chosen build (and the ctx constants) — never hidden
    sequential state.

    - ``rank``: stage priority (data — the fold sorts by it; list order is inert).
    - ``trigger(ctx, chosen) -> bool``: strict motif/condition detector.
    - ``candidates(ctx, chosen) -> tuple[dict, ...]``: combos to build, tried in
      declared sequence, EACH judged against the then-current chosen (the comb's
      iterative rebase falls out of this for free).
    - ``improvement``: named metric + direction (or None for trigger-only levers
      whose win IS the trigger condition resolved, e.g. fb/stat/mirror).
    - ``guard``: the GuardPolicy routed through the ONE shared
      ``_override_holds`` predicate (single-sourced acceptance, kickoff #4 —
      orient + comb included, as policy data instead of bespoke control flow).

    On top of both, ``accept`` enforces one NON-declinable CORRECTNESS floor: a
    candidate may never change the netlist partition (SR-770).
    """
    name: str
    rank: int
    trigger: Callable
    candidates: Callable
    improvement: Optional[Improvement]
    guard: GuardPolicy

    def accept(self, ctx, cand, chosen) -> bool:
        # #498: judging a candidate costs ship passes; past the deadline it is declined.
        if _build_deadline.stop("lever_accept", taking=True) or (
                self.improvement is not None and not self.improvement.fn(ctx, cand, chosen)):
            return False
        if not self.guard.holds(ctx, cand, chosen):
            # SR-734 — the overlay FRAME re-check (see
            # GuardPolicy.overlay_final_frame for the full rationale and the
            # measured collateral that keeps it OPT-IN). Reached only when the
            # lever declares it, the candidate improves, and the decline is on
            # overlay ALONE; every other decline path is byte-identical to the
            # historical contract. Each side costs a full ``cached_run_once``
            # emit (memoised); an unmeasurable final frame (None) keeps the
            # incumbent. A lens-accepted candidate still falls through to the
            # SR-770 netlist floor below — the lens relaxes ONE legibility
            # dimension's frame, never the correctness floor.
            if (self.guard.overlay and self.guard.overlay_final_frame
                    and cand[5] > chosen[5]
                    and _dc_replace(self.guard, overlay=False).holds(ctx, cand,
                                                                     chosen)):
                co = _final_frame_overlay(ctx.spec, cand[0])
                ho = _final_frame_overlay(ctx.spec, chosen[0])
                if co is None or ho is None or co > ho:
                    return False
            # SR-954 — the SOFT frame re-check, the SR-734 lens applied to the soft
            # dimension. The port-label placement fix (SR-954: never bury a port
            # label in a foreign body) moves labels to HONEST positions the
            # CANDIDATE frame prices at +1 soft where the buried position
            # scored nothing — while the FINAL emit is strictly cleaner
            # (opamp_inverter ship diag (0,0,0,3)→(0,0,0,2); same shape on the
            # other five movers). Without the lens the guard declines
            # ``port_labels`` and the port drops entirely — trading a graze
            # for a DROPPED port, the exact defect the lever exists to fix.
            # Same contract as the overlay lens: opt-in per lever
            # (``soft_final_frame``, declared on port_labels only), reached
            # only when the candidate improves and the decline is on soft
            # ALONE, judged on ``_diag_lex_final``'s soft slot of BOTH final
            # emits, unmeasurable keeps the incumbent, and a lens-accepted
            # candidate still passes the SR-770 netlist floor below (plus the
            # SR-997 whole-pick short floor downstream).
            elif (self.guard.soft and self.guard.soft_final_frame
                    and cand[3][2] > chosen[3][2]
                    and _dc_replace(self.guard, soft=False).holds(ctx, cand,
                                                                  chosen)):
                # The final-frame re-judgment holds (lethal, HARD, soft) — not
                # soft alone. A soft-only compare re-created the tps56a37
                # composition trap SR-734's docstring warns about, measured on
                # this very lens: the admitted candidate's COMPOSED ship frame
                # gained +2 HARD (wire_through_own_power_body +
                # label_inside_body) on tps56a37 and +1 HARD (label_over_label)
                # on tps546c25, both invisible to a soft slot compare.
                cs = _diag_lex_final(ctx.spec, cand[0])
                hs = _diag_lex_final(ctx.spec, chosen[0])
                if cs is None or hs is None or cs[:3] > hs[:3]:
                    return False
            # SR-1661 — the NAME lens: under the adopted ink ruler the candidate
            # frame reports defects the final emit clears, and because lethal/HARD
            # are never declinable the selector answers by dropping the lever that
            # supplies a net's ONLY name. Re-framed (not relaxed) on the artifact;
            # inert under today's pinned ruler. See ``name_lens``.
            elif _name_lens.lens_opens(self.guard, ctx, cand, chosen,
                                       dc_replace=_dc_replace):
                if not _name_lens.final_frame_holds(
                        ctx, cand, chosen, diag_lex_final=_diag_lex_final,
                        final_frame_overlay=_final_frame_overlay):
                    return False
            else:
                return False
        # SR-770 — the CORRECTNESS floor the selector was missing entirely.
        #
        # Every dimension above is a LEGIBILITY preference: a lex tuple, an
        # overlay count, a wire-on-family total. None of them can see a lever
        # that draws a prettier sheet by simply not connecting something. On
        # ``tlv70033`` the ``comb_planner`` candidate splits R1.1 off the
        # {C1.1, R1.1, U1.1} VIN net — the EN pull-up is left with no wire and
        # no same-named label — and every scorer read that as an IMPROVEMENT
        # (ship lex (0,0,0,3) -> (0,0,0,1)) because the defects it "cleared"
        # were the wires it deleted. So the fold accepted it over the
        # netlist-correct ``connector_ic_compact`` pick the golden records.
        # ``rescue_levers`` has checked ``_netlist_preserved`` on its own
        # candidates since SR-102; the registry fold never did.
        #
        # Checked LAST because it is the most expensive predicate here (one
        # geometric union-find over the build), so only candidates that already
        # passed improvement + guard — i.e. are about to be accepted — pay it.
        #
        # ``is not False`` on purpose: an UNMEASURABLE build (the harness threw)
        # must not be read as "broken". Declining on a measurement failure would
        # turn a harness error into a silent corpus-wide pick change — the blind
        # oracle trap. Only a MEASURED partition change rejects.
        #
        # SR-2841 — then, last because it is the dearest predicate here (a
        # full-default build + ship step per side, memoised): only a candidate
        # that every check above would accept pays the shipped-LETHAL hold. See
        # ``GuardPolicy.lethal_shipped_hold``.
        return (_netlist_preserved_or_unknown(cand[1], ctx.spec) is not False
                and (not self.guard.lethal_shipped_hold
                     or _ship_guard.shipped_lethal_holds(ctx.spec, cand[0],
                                                         chosen[0])))


# --------------------------------------------------------------------------
# The 8 lever declarations — each replicates its cascade stage EXACTLY.
# Rationale comments live with the cascade (selection.py) and the kickoff;
# here each lever carries only its contract.
# --------------------------------------------------------------------------

def _metrics(build, ctx):
    """(overlay, wofp, wops, wtb, wob) of a build — the faithful wire-on family."""
    return _orient_override_metrics(build[1], ctx.circuit)


def _orient_trigger(ctx, chosen):
    return _metrics(chosen, ctx)[0] > 0


def _comb_trigger(ctx, chosen):
    # SR-3245: also when the incumbent left a label standing in for a crossed wire.
    return ((chosen[5] + chosen[6] > 0 or _wire_first.comb_after_label(ctx, chosen))
            and _has_comb_bank(ctx.circuit))


def _comb_improves(ctx, cand, chosen):
    # SR-3496: a comb that stands a cap's lead in its neighbour's body is no improvement.
    if _lead_clear.comb_stacks(cand, chosen):
        return False
    return (cand[5] + cand[6] < chosen[5] + chosen[6]
            or _wire_first.comb_beats_label(ctx, cand, chosen))


def _bus_trigger(ctx, chosen):
    return _signal_bus_scatter(chosen[1], ctx.circuit) > _BUS_SCATTER_TRIGGER_MM


def _fb_trigger(ctx, chosen):
    return (_has_fb_divider(ctx.circuit, ctx.ref_map)
            and not chosen[0].get("pin_anchor"))


def _caption_trigger(ctx, chosen):
    # SR-2452: fires when either slot of (caption × foreign, caption × caption) is set.
    return any(_serialized_caption_overlaps(chosen[1], ctx.circuit))


def _caption_improves(ctx, cand, chosen):
    """SR-2452: lexicographic on ``(caption × foreign defects, caption × caption)``
    — a candidate that lowers caption × caption by putting a caption on foreign
    ink is NOT an improvement."""
    return (_serialized_caption_overlaps(cand[1], ctx.circuit)
            < _serialized_caption_overlaps(chosen[1], ctx.circuit))


def _port_trigger(ctx, chosen):
    return bool(_dropped_port_nets(chosen[1], ctx.circuit))


def _mirror_trigger(ctx, chosen):
    return _coupled_pair_for_mirror(ctx.circuit, ctx.ref_map) is not None


def _current_mirror_trigger(ctx, chosen):
    # STRICT fingerprint (base/gate-tied + reference leg diode-connected):
    # exactly bjt_current_mirror on the corpus; every other transistor fixture
    # is decoy-pinned in tests/test_current_mirror.py. Trigger-only (like
    # coupled_mirror, rank 8): the win IS the motif resolved — the mirrored
    # twin + tucked feed-R idiom — with the default GuardPolicy holding the
    # lex/wire dims (the SR-107 label-quality trio is what made the lever build
    # (0,0)-clean so the guard stopped rejecting it).
    try:
        return _current_mirror_pair(ctx.circuit, ctx.ref_map) is not None
    except Exception:
        return False


def _glyph_only_count(ctx, build) -> int:
    from .scorecard import _decap_glyph_only
    return _decap_glyph_only(build[1], ctx.circuit)


def _hop_trigger(ctx, chosen):
    # A bypass cap whose SUPPLY pad connects only through a floating power
    # glyph reads as disconnected (Phase C Finding C; gold = 0). Historically
    # four_sided reached 0 as a SIDE EFFECT of the comb being selected for its
    # visual shorts; the canonical-order world is visually cleaner, the comb
    # stops triggering, and the intent metric regressed — so the hop gets its
    # own declaration (this is the registry's whole point: a lever is a row).
    return _glyph_only_count(ctx, chosen) > 0


def _lane_trigger(ctx, chosen):
    # THE multi-group single-edge IC exists (slice 5; strict — exactly
    # regulator_with_fb_and_indicator + mosfet_gate_drive on the corpus).
    from ._util import _catalog_for
    from .layer2_templates.lane_arbiter import detect_multi_group_ic
    try:
        catalog = _catalog_for(ctx.circuit, ctx.spec.get("_lib_symbols", {}))
        return detect_multi_group_ic(ctx.ref_map, ctx.circuit, catalog) is not None
    except Exception:
        return False


def _lane_improves(ctx, cand, chosen):
    # Strictly better on (lethal, HARD, faithful family, soft) — the arbiter
    # exists to retire the through-body family (regulator wtb/wob) and the
    # shared-edge crowding (mosfet soft); higher tiers always dominate.
    if ((_family(ctx, cand) + (cand[3][2],))
            >= (_family(ctx, chosen) + (chosen[3][2],))):
        return False
    # SR-1471 — and it must still be better on the frame the USER RECEIVES.
    #
    # The tuple above is the CANDIDATE frame (``_build_candidate`` builds with
    # ``glyph_pierce_refine=False`` so selection stays neutral to a cosmetic last
    # actor). That frame is not conservative: it can under-report HARD relative
    # to the shipped emit, because the final-emit settings (centering,
    # crossing-stub relocate, horizontal Reference/Value text) create defects the
    # candidate frame never applies. Measured on tps61088, candidate
    # {decap_anchor, port_labels, lane_arbiter} vs incumbent {decap_anchor,
    # port_labels}:
    #
    #     build[3]    candidate frame  (0, 0, 3, 10)   <- HARD 0
    #     shipped_lex ship frame       (0, 2, 3, 12)   <- HARD 2
    #
    # The two HARDs are ``label_over_annotation``, invisible here. This lever
    # declares that "its lex improvement makes a regression structurally
    # unacceptable"; on the candidate frame alone that claim is not true of the
    # artifact. So re-judge lethal/HARD on the FINAL emit of BOTH sides, the same
    # instrument and posture the SR-954 soft lens uses (``_diag_lex_final``;
    # unmeasurable keeps the incumbent).
    #
    # Deliberately scoped to THIS lever, per the SR-734/SR-954 precedent that a frame
    # re-judgment is opt-in per lever and measured. Blast radius on the corpus is
    # the two fixtures whose recorded combo carries the arbiter, and BOTH still
    # accept — their final-frame HARD strictly improves with it
    # (regulator_with_fb_and_indicator 2 vs 4, lt8640 5 vs 7).
    cf = _diag_lex_final(ctx.spec, cand[0])
    hf = _diag_lex_final(ctx.spec, chosen[0])
    return cf is not None and hf is not None and cf[:2] <= hf[:2]


def _pullup_trigger(ctx, chosen):
    # A pull-up FAN exists AND the chosen build still carries a serialized
    # lethal/HARD (⑦). The corpus has FOUR genuine pull-up fans (i2c, bq,
    # four_sided, mcu); pinning the cluster to its seed only HELPS the one the
    # solver broke (i2c — clean seed scattered into the SDA-climbs-the-rail
    # crossing). The others are already (0,0) and were HELPED by the solve, so
    # pinning them to seed could only regress — gating on a present lethal/HARD
    # scopes the lever to a BROKEN fan (i2c) and skips the wasted build on clean
    # fans (no fan → no-op; clean fan → trigger False).
    if chosen[3][0] + chosen[3][1] == 0:
        return False
    from ._util import _catalog_for
    from .layer2_templates.lane_arbiter import detect_pullup_fan
    try:
        catalog = _catalog_for(ctx.circuit, ctx.spec.get("_lib_symbols", {}))
        return detect_pullup_fan(ctx.ref_map, ctx.circuit, catalog) is not None
    except Exception:
        return False


def _pullup_improves(ctx, cand, chosen):
    # Strictly fewer SERIALIZED (lethal, HARD) — the authoritative floor signal.
    # NOT _lane_improves: pinning the fan leaves the IN-MEMORY wire family
    # (overlay/crossing/wtb) reading high on i2c (the pre-serialize geometry has
    # crossings serialize's wire_cleanup resolves), so the in-memory family
    # mis-reports a regression. The serialized lex (build[3]) is the truth the
    # corpus floor is measured on; the guard relaxes the in-memory wire dims for
    # the same reason (the never-declinable serialized lethal/HARD still gates).
    return cand[3][:2] < chosen[3][:2]



def _fb_divider_trigger(ctx, chosen):
    # SR-401. Gate on BOTH a present two-resistor FB column AND a residual serialized
    # lethal/HARD on the chosen build: this family REPOSITIONS parts in an
    # already-solved layout and its effect is global rather than local, so it must
    # never spend a build on a fixture the default placement already got right. Note this is a
    # DIFFERENT probe from the older `_has_fb_divider` (which drives the rank-4
    # pin_anchor_fb lever): that one is a loose structural "is there a divider-ish
    # thing on an IC pin" test that fires on regulator_with_fb_and_indicator only,
    # while this one requires the FB-stem net name plus a genuine top+bottom leg.
    if chosen[3][0] + chosen[3][1] == 0:
        return False
    try:
        return _has_fb_divider_column(ctx.circuit, ctx.ref_map)
    except Exception:
        return False


def _fb_divider_improves(ctx, cand, chosen):
    # Strictly fewer SERIALIZED (lethal, HARD), the standard floor signal.
    return cand[3][:2] < chosen[3][:2]


def _compensation_network_trigger(ctx, chosen):
    # SR-405. Same gating shape as ⑯ fb_divider: a present type-II
    # COMP network AND a residual serialized lethal/HARD on the chosen build. This
    # motif repositions control passives inside an already-solved layout, so it
    # must never spend a build on a fixture the default placement already got right.
    if chosen[3][0] + chosen[3][1] == 0:
        return False
    try:
        return _has_compensation_network(ctx.circuit, ctx.ref_map)
    except Exception:
        return False


def _compensation_network_improves(ctx, cand, chosen):
    # Strictly fewer SERIALIZED (lethal, HARD) — the standard floor signal for
    # this family. Fixtures where the pose would regress are declined and stay
    # byte-identical.
    return cand[3][:2] < chosen[3][:2]


def _multi_channel_repeat_trigger(ctx, chosen):
    # SR-402. Same gating shape as ⑯/⑰: a multi-channel PMIC is present AND the
    # chosen build still carries a serialized lethal/HARD the congruent pose can
    # clear. It repositions across whole channels, so it must never spend a build
    # on a fixture the default already got right.
    if chosen[3][0] + chosen[3][1] == 0:
        return False
    try:
        from .layer2_templates.multi_channel_repeat import has_multi_channel_pmic
        return has_multi_channel_pmic(ctx.circuit)
    except Exception:
        return False


def _multi_channel_repeat_improves(ctx, cand, chosen):
    # Strictly fewer SERIALIZED (lethal, HARD) — the standard floor signal.
    return cand[3][:2] < chosen[3][:2]


def _connector_ic_trigger(ctx, chosen):
    # A small connector-as-IC PLACEHOLDER is present AND the chosen build still
    # carries a serialized lethal/HARD the compact placement can clear. Like
    # ⑦ pullup_column, gate on a residual lethal/HARD so the lever only fires on
    # a fixture the default placement left broken (tlv70033's NC→GND glyph pierce
    # + the flung EN pull-up) and skips the wasted build on an already-clean
    # connector-as-IC (ams1117 = (0,0) → False). No placeholder → no-op.
    # SR-3245: or a companion is flung behind the body — the lever's own geometry.
    if chosen[3][0] + chosen[3][1] == 0 and not _wire_first.connector_ic_flung(ctx, chosen):
        return False
    from ._util import _catalog_for
    from .layer2_templates.connector_ic import detect_connector_ic
    try:
        catalog = _catalog_for(ctx.circuit, ctx.spec.get("_lib_symbols", {}))
        return detect_connector_ic(ctx.ref_map, ctx.circuit, catalog) is not None
    except Exception:
        return False


def _connector_ic_improves(ctx, cand, chosen):
    # Strictly fewer SERIALIZED (lethal, HARD) — the same floor signal pullup_column
    # uses. The compaction also collapses the honest area (the 40 mm fling), but the
    # lethal/HARD floor is the authoritative accept gate; a connector-as-IC whose HARD
    # doesn't strictly drop (same_net_doubled_wire holds its (0,1)) keeps the default,
    # byte-identical. SR-3245: or fewer companions flung behind the body.
    return (cand[3][:2] < chosen[3][:2]
            or _wire_first.connector_ic_unflings(ctx, cand, chosen))


def _avoid_wire_trigger(ctx, chosen):
    # Fire ONLY when a wire-on-glyph overlay short is the SOLE family defect: the chosen
    # build has overlay > 0 AND is otherwise visual-short / wire-on clean (no different-
    # net crossing, no wire-over-foreign-pin / -pin-stub / -body). power_avoid_wires
    # cascades the whole pick (it perturbs anchor positions + re-arms the absolute-floor
    # rescue), so scoping it to sole-overlay fixtures keeps it to the genuine R2 carriers
    # (crystal_load_caps, indicator_not_anchored) and OUT of fixtures whose family also
    # carries a different defect — i2c_bidir_ports (wob=2, the R1 pull-up-body issue) and
    # same_net_doubled_wire (a wofp/wops residual the rescue resolves on its own). Without
    # this scope the lever re-armed those two fixtures' floor rescue and churned their
    # picks (selection-lock divergence, 2026-06-15 gate). chosen[6]=diff-net crossing;
    # _metrics[1:]=(wofp, wops, wtb, wob). Overlay-driven like orient (rank 1), NOT keyed
    # off the production lex (which kept detect_overlay_short OFF by design, R3, until
    # SR-1536 made it the default; the override stays its own gate).
    if chosen[5] <= 0:
        return False
    return chosen[6] == 0 and sum(_metrics(chosen, ctx)[1:]) == 0


def _merge(lever_flags: dict):
    """Candidate constructor: the lever's flags merged onto the current combo."""
    return lambda ctx, chosen: ({**chosen[0], **lever_flags},)


LEVERS: tuple[Lever, ...] = (
    # 1-2: REPLACE the combo. Their improvement is a REDUCTION metric (kickoff:
    # "express orient's and comb's improvement as registry data — a metric + a
    # direction"); the dimensions their strict reduction already covers are
    # declined from the guard (orient: overlay; comb: overlay — and the cascade
    # never guarded orient on wob nor comb on xnet, preserved here exactly).
    Lever("connection_aware_orient", 1, _orient_trigger,
          lambda ctx, chosen: ({"connection_aware_orient": True},),
          Improvement("overlay_short ↓",
                      lambda ctx, cand, chosen:
                          _metrics(cand, ctx)[0] < _metrics(chosen, ctx)[0]),
          GuardPolicy(overlay=False, wob=False)),
    Lever("comb_planner", 2, _comb_trigger,
          lambda ctx, chosen: ({"comb_planner": True},
                               {"comb_planner": True, "pin_anchor": True}),
          Improvement("visual_short (overlay+crossing) ↓, or beats a last-resort label",
                      _comb_improves),
          GuardPolicy(overlay=False, xnet=False)),
    # 3-8: MERGE onto the combo, historical default guard.
    Lever("pin_anchor_bus", 3, _bus_trigger, _merge({"pin_anchor": True}),
          Improvement("bus_scatter → aligned (≤ ceil)",
                      lambda ctx, cand, chosen:
                          _signal_bus_scatter(cand[1], ctx.circuit) <= _BUS_ALIGNED_CEIL_MM),
          GuardPolicy()),
    Lever("pin_anchor_fb", 4, _fb_trigger, _merge({"pin_anchor": True}),
          None, GuardPolicy()),
    Lever("stat_fanout", 5,
          lambda ctx, chosen: _has_indicator_motif(ctx.spec),
          _merge({"stat_fanout": True}), None, GuardPolicy()),
    # overlay_final_frame (SR-1956): with the refine's caption × foreign veto the
    # decrowd descent on tps546c23 ends where the CANDIDATE frame draws one more
    # wire_over_power_glyph (overlay 1→2; pierce refine is OFF there) while both
    # FINAL emits carry 0 — a sole-overlay decline that dropped the lever and
    # shipped a sheet worse in the selector's own lens ((0,0,4,33) for (0,0,3,26)).
    Lever("cap_caption_decrowd", 6, _caption_trigger,
          _merge({"cap_caption_decrowd": True}),
          Improvement("caption_overlaps (foreign, caption) ↓ lex", _caption_improves),
          GuardPolicy(overlay_final_frame=True)),
    # port_labels holds SOFT (its own de-crowd target) but DECLINES cosmetic
    # (2026-06-12): the bonded port stub grazes its own label sub-threshold —
    # report-only residue a cleaner canonical-order default would otherwise
    # weaponize to de-select the lever (opamp dropped all 3 ports for one
    # 0.18 mm² graze). Mirrors the cascade stage; see selection.py.
    Lever("port_labels", 7, _port_trigger, _merge({"port_labels": True}),
          Improvement("dropped_ports → 0",
                      lambda ctx, cand, chosen:
                          not _dropped_port_nets(cand[1], ctx.circuit)),
          # soft_final_frame (SR-954): a sole-soft decline is re-judged on the
          # FINAL emits — the honest (body-clear) port-label positions cost a
          # candidate-frame graze the buried ones never scored, and declining
          # on that frame drops the recovered port entirely. See Lever.accept.
          GuardPolicy(soft=True, soft_final_frame=True,
                      lethal_final_frame=True)),
    Lever("coupled_mirror", 8, _mirror_trigger,
          _merge({"coupled_mirror": True}), None, GuardPolicy()),
    Lever("decap_power_hop", 9, _hop_trigger, _merge({"decap_power_hop": True}),
          Improvement("decap_glyph_only ↓",
                      lambda ctx, cand, chosen:
                          _glyph_only_count(ctx, cand) < _glyph_only_count(ctx, chosen)),
          GuardPolicy()),
    # 10 (slice 5): the multi-group lane arbiter — registry-only, like the hop
    # (the cascade predates it; deleted with the cascade in slice 6). Runs
    # LAST: it re-places whole groups, so it must judge against the fully
    # composed incumbent, and its lex improvement makes a regression
    # structurally unacceptable rather than merely guarded.
    Lever("lane_arbiter", 10, _lane_trigger, _merge({"lane_arbiter": True}),
          Improvement("(lethal,HARD,family,soft) lex ↓ strictly", _lane_improves),
          GuardPolicy()),
    # 11 (⑦): the pull-up fan pin — pin a BROKEN pull-up cluster to its clean
    # seed so the solver can't scatter it into the SDA-climbs-the-rail crossing.
    # Registry-only correctness lever (like lane_arbiter); its improvement is the
    # SERIALIZED lethal/HARD (the floor signal) and its guard relaxes the
    # in-memory wire dims (the pre-serialize geometry mis-reports them on the
    # pinned i2c layout; serialized lethal/HARD stays never-declinable). Trigger
    # gates on a present lethal/HARD, so it fires only where it can help.
    Lever("pullup_column", 11, _pullup_trigger, _merge({"pullup_column": True}),
          Improvement("serialized (lethal,HARD) ↓ strictly", _pullup_improves),
          GuardPolicy(overlay=False, crossing=False, xnet=False,
                      wofp=False, wops=False, wtb=False, wob=False)),
    # 12 (R2): the GND/PWR_FLAG-on-foreign-wire overlay-short clear. When the chosen
    # build still draws a power glyph (_place_power_keepout) or PWR_FLAG (_place_flags)
    # ON a foreign net's wire, turn on power_avoid_wires — it adds the routed wires to
    # those placers' occupancy AND (via avoid_wires_hard) makes a wire under the glyph
    # FOOTPRINT a HARD reject, so the glyph/flag relocates clear of the wire (the gold
    # pattern: the GND escape faces off the signal-rail axis). Runs LAST so it merges
    # onto the fully-composed pick. Improvement = serialized overlay strictly down
    # (chosen[5]); the default GuardPolicy holds lethal/HARD + the whole wire-on family
    # + crossing/xnet (so a relocate that traded the overlay for a wire-on-pin or a
    # crossing is rejected), leaving soft/cosmetic report-only (power_avoid_wires
    # reroutes anchors → it trades soft). Overlay-triggered like orient, so it is
    # byte-identical on every overlay-clean fixture (crystal_load_caps + indicator are
    # the only carriers). Pairs with the R3 close-off (tighten the two ceilings to 0).
    Lever("power_avoid_wires", 12, _avoid_wire_trigger,
          _merge({"power_avoid_wires": True}),
          Improvement("overlay_short ↓",
                      lambda ctx, cand, chosen: cand[5] < chosen[5]),
          GuardPolicy()),
    # 13: the small connector-as-IC compact placement — registry-only correctness
    # lever (like pullup_column ⑦). Its improvement is the SERIALIZED lethal/HARD
    # and its guard relaxes the in-memory wire dims (compacting re-places the whole
    # cluster, so the pre-serialize geometry mis-reports the wire family the way the
    # pinned i2c layout does; serialized lethal/HARD stays never-declinable). Trigger
    # gates on a present lethal/HARD + a detected placeholder, so it fires only where
    # it strictly helps — on the corpus, tlv70033 alone (the flung EN pull-up + NC→GND
    # glyph pierce → (0,1)→(0,0)); byte-identical everywhere else.
    Lever("connector_ic_compact", 13, _connector_ic_trigger,
          _merge({"connector_ic_compact": True}),
          Improvement("serialized (lethal,HARD) ↓ strictly", _connector_ic_improves),
          GuardPolicy(overlay=False, crossing=False, xnet=False,
                      wofp=False, wops=False, wtb=False, wob=False)),
    # 14 (SR-107, Tier-B research #6): the matched current-mirror pair. Modeled on
    # coupled_mirror (rank 8) — trigger-only, strict recognizer, default guard.
    # Places the diode-connected reference + output transistor as a symmetric
    # mirrored twin with the feed-R tucked above the reference collector
    # (_apply_current_mirror). Enrollment was blocked until the SR-107 label-
    # quality trio (R3 kept-vertical guard, thresholded own-body label slide,
    # annotation-aware cm glyph placement) took the lever build from (0,2,4,4)
    # to (0,0,·,·) on bjt_current_mirror; OFF baseline (0,0,6,6) unchanged.
    Lever("current_mirror", 14, _current_mirror_trigger,
          _merge({"current_mirror": True}), None, GuardPolicy()),
    # 15 is retired (SR-2842): `bootstrap_cap` (SR-404). No fold accepted it on any of
    # its 10 carriers and no recorded combo carried it. The motif is still in
    # `layer2_templates/bootstrap_cap.py`, reachable only by forcing it
    # (`sch_gd_levers={"bootstrap_cap": True}`). To restore it, put the Lever, its
    # trigger and its improvement back from the commit that removed them. The other
    # ranks keep their numbers.
    # 16 (SR-401): pose the regulator feedback divider as a column attached to the
    # FB pin, targeting `divider_as_floaters` (12 corpus occurrences, all on
    # regulator fixtures). Cascade-prone (it moves parts inside an already-solved
    # layout), so it judges against the fully composed pick.
    Lever("fb_divider", 16, _fb_divider_trigger,
          _merge({"fb_divider": True}),
          Improvement("serialized (lethal,HARD) ↓ strictly", _fb_divider_improves),
          # lethal_shipped_hold (SR-2841): on lmr33630 the posed column reads
          # (0,4) -> (0,2) in the candidate frame and the pierce refine, which
          # that frame skips, then cost the shipped sheet a wire crossing —
          # lethal 0 -> 1 in the selector's own ruler. SR-2857 fixed that at the
          # refine's gate; the hold is the backstop.
          # overlay_final_frame (SR-3369, SR-2842 Q2): three declines were on
          # candidate-frame overlay ALONE — lt8640 lone vs {}, and the
          # {decap_anchor, pin_anchor} seed on tps56a37 and tps7h4012 — and each
          # reads 0→0 on the final frame. The improvement is the strict
          # (lethal, HARD) drop, the class the lens is declared for. Measured
          # with the flag on: 0 of 11 carriers move their shipped combo, and the
          # closure it admits on tps56a37 is the combo that fixture already
          # ships, so the composition trap in GuardPolicy's docstring does not
          # recur.
          GuardPolicy(lethal_shipped_hold=True, overlay_final_frame=True)),
    # 17 (SR-405): pose the type-II loop compensation R+C off the regulator's
    # COMP/ITH/VC pin as a column under the pin. Cascade-prone like ⑯, so same
    # gating discipline. Registered NOW rather than later because the shape is
    # structurally identical to `rc_lowpass` — SR-407 step 4 would otherwise hand
    # rc_lowpass 5 of the 6 corpus COMP networks the moment the recognizer seam
    # widens (measured). `rc_lowpass` carries the reciprocal guard.
    Lever("compensation_network", 17, _compensation_network_trigger,
          _merge({"compensation_network": True}),
          Improvement("serialized (lethal,HARD) ↓ strictly",
                      _compensation_network_improves),
          GuardPolicy()),
    # 18 (SR-402): on a multi-channel PMIC, own the per-channel FB dividers
    # fb_divider declines and pose them SEQUENTIALLY against one shared occupancy
    # pool (so the columns avoid each other — the direct fix for why fb_divider
    # declines multi-channel). Rank LAST: it repositions across whole channels, so
    # it is the most cascade-prone motif in the family and must judge against the
    # fully composed pick. Same strict (lethal,HARD) gate; declines → byte-identical.
    # overlay_final_frame (SR-734): the pose's overlay 0→2 on tps65263 is a pure
    # candidate-frame artifact (ship frame 0→0, wire_over_power_glyph cleared by
    # the final-emit actors), and the improvement is the strict (lethal, HARD)
    # floor drop — the exact class the final-frame lens exists for.
    Lever("multi_channel_repeat", 18, _multi_channel_repeat_trigger,
          _merge({"multi_channel_repeat": True}),
          Improvement("serialized (lethal,HARD) ↓ strictly",
                      _multi_channel_repeat_improves),
          GuardPolicy(overlay_final_frame=True)),
    # 19 (#443): the decoupler fan-out (#427) for a sheet that draws something in
    # an IC's pin-name strip. Rank LAST: it re-lays the snapped caps of the fully
    # composed pick. Its trigger is OFF (``lever_fan_out.OFFERED``) — see there.
    Lever("decap_fan_out", 19, _fan_out.trigger, _merge({_fan_out.FLAG: True}),
          Improvement("pin-name strip intrusions ↓, SOFT not ↑", _fan_out.improves),
          GuardPolicy()),
)

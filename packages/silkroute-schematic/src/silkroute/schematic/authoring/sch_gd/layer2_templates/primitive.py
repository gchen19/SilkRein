"""The ``Primitive`` protocol + registry + runner (migration Step 5).

A ``Primitive`` is one recognized sub-circuit motif. It knows how to (a) *detect*
its instances and (b) *emit* a placed `LocalLayout` for each. This turns today's
special-cased one-offs (``sch/oscillator_template.py``,
``sch/pin_local_decoupler.py``, ``sch/placement/decoupler_snap.py``) into uniform,
registrable units, and `apply_templates` is the single place the pipeline runs
them.

Detection/emission need geometry (the symbol catalog + placed part positions +
pin world-coords), so both take a :class:`TemplateContext`. This keeps the
protocol honest about what recognize-then-draw actually requires, while the
concrete motifs reuse the proven ``sch/*`` geometry rather than reimplementing it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional, Protocol, runtime_checkable

from ..diagnostics import Diagnostics
from ..ir import LocalLayout, PinRef, WireSeg
from . import pin_yield
from .cluster_clear import clear_earlier_clusters
from .declared import refuses as _declared_refuses
from .reserved import enters_reserved

_XY = tuple[float, float]


@dataclass
class TemplateContext:
    """Everything a motif needs to recognize itself and lay itself out.

    ``part_at`` maps ref → the placed part object (a ``PartSpec`` carrying its
    current ``at_mm`` / rotation), so ``pin_world``/``symbol_of`` resolve against
    the *current* placement. Kept as plain objects to avoid the IR depending on
    the authoring types.
    """

    circuit: object                                   # CircuitSpec
    catalog: object                                   # SymbolCatalog
    part_at: dict[str, object]                        # ref → PartSpec @ placement
    pin_world: Callable[[str, str], Optional[_XY]]    # (ref, pad) → world xy
    symbol_of: Callable[[str], Optional[str]]         # ref → lib_id
    # OPT-IN (default OFF): slide each left/right-edge decap along its wire so its
    # signal pin lines up with the bypassed pin (kills the left-column stub rake;
    # bq25622 SOFT 23→8). Cascade-prone — the shift feeds the de-collision and the
    # downstream power-glyph placer, which can land a GND glyph on a subsystem
    # title (mcu/four_sided label_over_annotation HARD) that no align-time local
    # guard foresees. A clean default needs joint cap+glyph placement. Lever only.
    align_decap_pins: bool = False
    # PRIVATE (#427, ``_RunOptions._decap_fan_out``): the decoupler snap lays each IC
    # edge's caps as one row running out past the pins' net-name column.
    fan_out_decaps: bool = False
    # OPT-IN (default OFF): lay a consumer IC's bypass-cap banks as cap rows off a
    # supply rail offset from the pin band (BypassCapRailPrimitive), instead of the
    # fan-along-the-band that lets the trunk weave the caps. Cascade-prone; lever only.
    use_bypass_rail: bool = False
    # OPT-IN (default OFF): extend the bypass-rail row motif to LEFT-edge cap banks
    # (pin outward -X — dual_ldo's VIN/VDD input-side decaps), mirrored in x. Right
    # edge alone is the default; this lever is selector-gated so it only applies
    # where it emit-scores better (no cascade).
    bypass_rail_all_edges: bool = False
    # OPT-IN (default OFF): admit bypass banks whose supply rail taps SEVERAL
    # pins of ONE consumer (SR-838 case A — LMR33630 VIN on U1.2+U1.3, an MCU's
    # VDD on four pins, ltm4644's four channels). V1 required EXACTLY ONE
    # multi-pin consumer pin, which rejects the most textbook decoupling shape
    # in the corpus. Detection-side relaxation; the row motif then declines any
    # pad group straddling two body edges (it claims the net, so it must be able
    # to draw every pin of it). Lever only until a gate train measures the 17
    # affected fixtures.
    bypass_bank_multi_pin: bool = False
    # OPT-IN (default OFF): pose a buck's bootstrap cap tight against its BST/BOOT
    # pin (BootstrapCapPrimitive, SR-404). Cascade-prone in exactly the bypass_rail
    # way, and measured so: overriding the cap's position on an already-solved
    # dense buck perturbs the WHOLE downstream solve (power-glyph placement +
    # routing), not just the cap's neighbourhood — on lt8640 the new defects land
    # on GND glyphs and U1.12's pin stub, nowhere near the cap. FORCED-ONLY since
    # SR-2842 retired the registry lever: no automatic path sets it.
    use_bootstrap_cap: bool = False
    # OPT-IN (default OFF): pose the regulator feedback divider as a column
    # attached to the FB pin (FbDividerPrimitive, SR-401). Cascade-prone for the
    # same reason as use_bootstrap_cap — it repositions parts inside an
    # already-solved layout. Lever only.
    use_fb_divider: bool = False
    # OPT-IN (default OFF): pose the type-II loop compensation R+C hanging off a
    # regulator's COMP/ITH/VC pin as a column under the pin
    # (CompensationNetworkPrimitive, SR-405). Same cascade class as the two above —
    # it repositions parts inside an already-solved layout. Lever only.
    #
    # It is registered (rather than left for later) because the shape is
    # structurally identical to ``rc_lowpass``, and SR-407 step 4 would otherwise
    # hand rc_lowpass 5 of the 6 corpus COMP networks the moment the recognizer
    # seam widens. Owning COMP first is the point.
    use_compensation_network: bool = False
    # OPT-IN (default OFF): on a multi-channel PMIC, take ownership of the
    # per-channel FB dividers fb_divider declines and pose them sequentially
    # against one shared occupancy pool so the columns avoid each other
    # (MultiChannelRepeatPrimitive, SR-402). The most cascade-prone motif in the
    # family — it repositions across whole channels. Lever only.
    use_multi_channel_repeat: bool = False
    # OPT-IN (default OFF): pose the 555's charge/discharge loop — Ra + the
    # DISCH chain (plain Rb, or the diode-steered pot of the PWM form) + the
    # timing cap — as the canonical ladder/diamond beside the IC
    # (Timer555Primitive, SR-467). Same cascade class as use_fb_divider (it
    # repositions parts inside an already-solved layout), but it CANNOT ride
    # the registry's lever rungs: those trigger on chosen lethal+HARD > 0 and
    # accept only a strict serialized (lethal, HARD) drop, while the loop
    # scatter this pose exists for is entirely SOFT-tier on its carrier
    # (timer_555_pwm baseline (0,0,19,8)) — the rung would never fire and a
    # soft-only win can't be accepted (SR-467 gating analysis). Shipped as a
    # measured opt-in ctx flag instead; byte-identical when off.
    use_timer_555: bool = True
    # OPT-IN (default OFF): for an IC with connected pins on >=3 axis-quantized
    # sides, pose every 2-pin non-cap companion in its OWN anchor pin's outward
    # corridor, so a companion lands on the side its pin lives on
    # (QuadIcCarrierPrimitive, SR-396). Same cascade class as the three above — it
    # repositions parts inside an already-solved layout — so it is a
    # selector-gated lever and SR-396's own acceptance criterion demands
    # byte-identity when untriggered. Caps stay decoupler's/comb's; the IC
    # itself is never moved. Lever only.
    use_quad_ic_carrier: bool = False
    # Scope E: decaps the coupled-mirror lever already placed cleanly against the
    # mirrored IC's power pins. The decoupler primitive must NOT re-snap these (it
    # would shove the cap back to a position the power router can't wire on a mirrored
    # pin → ERC pin_not_connected). Empty by default ⇒ byte-identical.
    exclude_decaps: frozenset = frozenset()
    # Positions parts have been given by motifs EARLIER in this same pass —
    # ``{ref: (xy, rot_deg)}``, filled by ``apply_templates`` as it merges each
    # emission. This is the positional twin of ``placed_mirror``'s
    # apply-immediately treatment, and SR-396 is why it exists: a per-side carrier
    # poses companions into a corridor the ``decoupler`` has ALREADY claimed for
    # a bypass cap, but ``ctx.part_at`` still holds that cap's pre-decoupler
    # seed, so an occupancy pool built from ``part_at`` alone cannot see it (the
    # measured cause of `annotation_over_annotation` on four_sided_chip).
    #
    # DELIBERATELY additive rather than mutating ``part_at``: nothing but an
    # opt-in reader touches it, so every pre-SR-396 motif sees exactly what it saw
    # before and the corpus is byte-identical by construction. A consumer that
    # wants the updated geometry patches its own copy — see
    # ``quad_ic_carrier._patched_ctx``.
    placed_so_far: dict = field(default_factory=dict)
    # SR-1191: wires EARLIER motifs/poses in this pass drew, so a later user pose
    # can refuse to put a body across one. Additive like ``placed_so_far``;
    # only ``user_pose`` reads it ⇒ byte-identical for every existing motif.
    wires_so_far: list = field(default_factory=list)
    # SR-3000: boxes earlier motifs in this pass asked to keep (``LocalLayout.reserved``).
    reserved_so_far: list = field(default_factory=list)
    # SR-864: the plan's ``AlignConstraint``s (``LayoutPlan.align_constraints``),
    # so a motif that RE-PLACES parts the solver aligned can keep the row instead
    # of silently destroying it. Only ``decoupler`` reads it today (the measured
    # destroyer — see ``align_groups``); every other motif ignores it. Empty by
    # default (``align_rail_banks`` is opt-in) ⇒ byte-identical.
    align_constraints: tuple = ()
    # SR-864: optional recorder so a motif can report a declined / grouped move.
    # ``apply_templates`` takes ``diag`` as an argument, but ``detect`` — where
    # the decoupler decides its positions — never sees it. None ⇒ byte-identical.
    diag: object = None
    # SR-693: the spec's ``draw`` entries (user/agent-facing anchor-relative
    # poses), consumed only by ``user_pose``. Empty ⇒ byte-identical.
    user_poses: tuple = ()
    # SR-1556: ``{draw index: ref}`` for the ``place`` entries glue already
    # applied before Layer-2 (the part stands at its placed pose on
    # ``part_at``). ``user_pose`` turns each into a net-less emission, so the
    # pose is frozen downstream and gated like any other (SR-1205). Empty ⇒
    # byte-identical.
    user_placed: dict = field(default_factory=dict)


@dataclass
class Match:
    """One detected instance of a motif. ``meta`` carries motif-specific detail
    (e.g. the underlying ``OscillatorMotif``) for ``emit``."""

    primitive_name: str
    anchor: PinRef
    member_refs: tuple[str, ...]
    meta: dict = field(default_factory=dict)


@runtime_checkable
class Primitive(Protocol):
    """A registrable recognize-then-draw motif."""

    name: str

    def detect(self, ctx: TemplateContext) -> list[Match]:
        """Find instances of this motif. Connectivity + roles, NOT isomorphism."""
        ...

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        """Lay out one instance (positions + wires + handled nets)."""
        ...


# --- registry ---------------------------------------------------------------

PRIMITIVES: list[Primitive] = []


def register(primitive: Primitive) -> Primitive:
    """Register a motif. Returns it so it can be used as a decorator too."""
    PRIMITIVES.append(primitive)
    return primitive


def iter_primitives() -> tuple[Primitive, ...]:
    """All registered motifs, in registration order."""
    return tuple(PRIMITIVES)


# --- runner -----------------------------------------------------------------

@dataclass
class TemplateApplication:
    """Accumulated result of running every registered motif over a context."""

    position_overrides: dict[str, tuple[_XY, float]] = field(default_factory=dict)
    wires: list[WireSeg] = field(default_factory=list)
    handled_nets: set[str] = field(default_factory=set)
    handled_parts: set[str] = field(default_factory=set)
    # Motif-emitted power symbols (an op-amp's V± PWR_FLAGs) + labels, merged into
    # the geometry by glue. Mirror overrides per ref, applied to ctx.part_at.
    power_symbols: list = field(default_factory=list)
    labels: list = field(default_factory=list)
    placed_mirror: dict[str, str] = field(default_factory=dict)
    # SR-586 — Reference/Value anchor overrides co-planned by the motifs themselves,
    # keyed by ref, as OFFSETS from each part's ``at_mm``. Spliced into
    # ``geometry.annotation_hints`` by glue alongside the lever-computed hint dicts
    # (``fanned_indicator_hints`` / ``lane_hints``), which run LATER and therefore
    # win on a contested ref. Empty for every registered motif ⇒ byte-identical.
    annotation_hints: dict = field(default_factory=dict)
    # SR-1207: nets a user pose ends on a label (forced label render). Empty ⇒ byte-identical.
    label_nets: set = field(default_factory=set)
    # SR-324 diagnostic-only engagement report: one entry per emitted match —
    # ``{"template", "anchor_ref", "owns_refs", "owns_nets"}``. Additive metadata;
    # nothing downstream reads it for placement/routing decisions.
    engaged: list[dict] = field(default_factory=list)
    recognizers_tried: int = 0   # registered primitives whose detect() ran
    recognizers_fired: int = 0   # of those, how many emitted >=1 instance


def _retract_overlapping(app: TemplateApplication, ctx: TemplateContext,
                         local: LocalLayout, emitted: list, *, diag=None,
                         cause=None, relink=None, refs=None) -> None:
    """SR-693/SR-1192: withdraw what a user pose invalidates of earlier emissions —
    PARTIALLY where the emission is separable by net.

    An earlier motif's wires were computed for placements the pose replaces,
    but only on the nets those parts belong to. Per overlapped emission:
    a handled net whose spec members include a re-posed ref is DROPPED (its
    wires / power symbols / labels removed by net, the router owns it again
    unless the pose re-claims it); every other handled net — and every part
    the pose did not re-place — is KEPT (SR-1192: re-posing one cap used to
    withdraw bypass_rail's whole 5-net row). An emission with nothing left
    is removed outright.

    SR-1856: a part the pose merely ADOPTED (a ``to`` target, frozen where it
    stands) is not re-posed — nothing drawn to it is stale. Counting it withdrew
    an earlier chain's net into the same part, and the ``place`` that put it
    there, every time a later chain ended ``to`` it.

    SR-2182: ``refs`` narrows the re-posed set — a later MOTIF (not a user pose)
    passes only the parts it actually moved off an earlier emission's pose."""
    mine = set(local.placed_parts) - set(getattr(local, "adopted_parts", ()) or ())
    if refs is not None:
        mine &= set(refs)
    why = "user pose" if refs is None else "a later motif"
    net_members: dict[str, set] = {}
    for net in getattr(ctx.circuit, "nets", []) or []:
        net_members[net.name] = {str(r) for r, _p in net.nodes}
    for name, prev in list(emitted):
        if not (set(prev.placed_parts) & mine):
            continue
        dropped = {n for n in prev.handled_nets
                   if net_members.get(n, set()) & mine or n not in net_members}
        retained = set(prev.handled_nets) - dropped
        # SR-1857: a net the emission drew PART of and labelled (``handled_pins``)
        # is not in ``handled_nets`` — the router still labels its other pins —
        # but its wires and label stand or fall by the same test.
        pin_net = _pin_net(ctx)
        kept_part = {n for n in _nets_of(ctx, prev.handled_pins)
                     if not net_members.get(n, set()) & mine}
        handled_kept = set(retained)
        retained = retained | kept_part
        # wires: an emission's wire belongs to a net by its ``net`` field;
        # anything not on a RETAINED net goes (internal/qualified names too —
        # they cannot be proven independent of the moved parts).
        gone_w = {id(w) for w in prev.wires if w.net not in retained}
        app.wires[:] = [w for w in app.wires if id(w) not in gone_w]
        ctx.wires_so_far[:] = [w for w in ctx.wires_so_far if id(w) not in gone_w]
        gone_p = {id(x) for x in prev.power_symbols if x.net not in retained}
        app.power_symbols[:] = [x for x in app.power_symbols if id(x) not in gone_p]
        gone_l = {id(x) for x in prev.labels if x.net not in retained}
        app.labels[:] = [x for x in app.labels if id(x) not in gone_l]
        app.handled_nets -= dropped
        kept_pins = frozenset(p for p in prev.handled_pins
                              if pin_net.get((str(p[0]), str(p[1]))) in kept_part)
        app.label_nets -= {n for n in (getattr(prev, "label_nets", ()) or ())
                           if n not in retained}
        for ref in list(prev.placed_parts):
            if ref in mine:
                app.annotation_hints.pop(ref, None)
        kept_refs = sorted(set(prev.placed_parts) - mine)
        for e in app.engaged:
            if e.get("template") == name and e.get("owns_refs") == sorted(prev.placed_parts):
                e["owns_refs"] = kept_refs
                e["owns_nets"] = sorted(handled_kept)
                if "wired_pins" in e:
                    e["wired_pins"] = sorted(kept_pins)
                    e["partial_nets"] = sorted(kept_part)
        remaining = _dc_replace_local(prev, kept_refs, retained, handled_kept, kept_pins)
        emitted.remove((name, prev))
        if relink is not None:
            relink(prev, remaining)            # SR-2150: the runner tracks what is left
        if remaining is not None:
            emitted.append((name, remaining))
        else:
            app.engaged[:] = [e for e in app.engaged
                              if not (e.get("template") == name
                                      and e.get("owns_refs") == kept_refs)]
        if diag is not None:
            diag.record(component="templates", subject=f"{name}",
                        decision="retracted" if remaining is None else "partially_retracted",
                        rule="user_pose" if refs is None else "motif_repose",
                        rationale=f"{why} re-posed {sorted(set(prev.placed_parts) & mine)}; "
                                  f"{name} dropped nets {sorted(dropped)}"
                                  + (f", kept nets {sorted(retained)} and parts {kept_refs}"
                                     if remaining is not None else " (nothing retained)"),
                        # SR-1854: structured for the build result's ``draw`` block —
                        # which entry caused it and what it cost. Report-only.
                        features={"cause": cause, "dropped_nets": sorted(dropped),
                                  "kept_nets": sorted(retained),
                                  "reposed": sorted(set(prev.placed_parts) & mine)})


def _pin_net(ctx) -> dict:
    return {(str(r), str(p)): n.name
            for n in getattr(ctx.circuit, "nets", []) or [] for r, p in n.nodes}


def _nets_of(ctx, pins) -> set:
    """The spec nets a set of ``(ref, pad)`` pins sit on."""
    if not pins:
        return set()
    pin_net = _pin_net(ctx)
    return {pin_net[k] for k in ((str(r), str(p)) for r, p in pins) if k in pin_net}


def _dc_replace_local(prev: LocalLayout, kept_refs: list, retained: set,
                      handled: set | None = None, kept_pins: frozenset = frozenset()):
    """The surviving remainder of a partially-retracted emission, or ``None``
    when nothing survives. Kept in ``emitted`` so a LATER pose overlapping the
    remainder retracts only what is still standing."""
    import dataclasses
    if not kept_refs and not retained:
        return None
    return dataclasses.replace(
        prev,
        placed_parts={r: xy for r, xy in prev.placed_parts.items() if r in kept_refs},
        wires=[w for w in prev.wires if w.net in retained],
        power_symbols=[x for x in prev.power_symbols if x.net in retained],
        labels=[x for x in prev.labels if x.net in retained],
        handled_nets=frozenset(retained if handled is None else handled),
        handled_pins=kept_pins,
        label_nets=frozenset(n for n in (getattr(prev, "label_nets", ()) or ())
                             if n in retained),
    )


def _user_pose_precheck(prim, m: Match, ctx: TemplateContext, emitted: list, *, diag=None,
                        adopters: frozenset = frozenset()):
    """SR-1205 / SR-1191, decided BEFORE ``user_pose`` emits, on the chain's refs.

    Returns ``(hidden, saved)``: ``hidden`` is the list of earlier emissions
    that overlap the chain and will be retracted (their wires/parts are hidden
    from the pose's occupancy view for the emit — they would otherwise read as
    foreign and false-decline), ``saved`` the pre-hide ``(wires_so_far,
    placed_so_far)`` to restore. ``hidden is None`` ⇒ the pose overlaps a fired
    recognizer without ``"override": true`` and is declined (recorded).

    SR-2150: ``adopters`` are ids of emissions that are hidden and retracted like
    any other overlap but do NOT own the part — LATER entries of the list that
    merely wired ``to`` a part this entry poses (``_SecondPass.adopters``). In
    list order this entry would have posed the part first and they would have
    wired into that pose; the runner re-runs them once it has."""
    if getattr(prim, "name", "") != "user_pose":
        return (), None
    refs = set(m.member_refs)
    # SR-3437: a generated side comb names every part its chains pose (``_clear``).
    # A decoupler among them is hidden for this emit too: its own chain moves
    # it, and where it stands now is not where it will be.
    clear = set((m.meta.get("entry") or {}).get("_clear") or ())
    overlapping = [(n, prev) for n, prev in emitted if set(prev.placed_parts) & refs
                   or (n == "decoupler" and set(prev.placed_parts) & clear)]
    owners = sorted({n for n, p in overlapping if n != "decoupler" and id(p) not in adopters})
    if owners and not (m.meta.get("entry") or {}).get("override"):
        if diag is not None:
            diag.record(
                component="user_pose", subject=f"draw[{m.meta.get('index')}]",
                decision="declined", rule="spec_draw",
                rationale=f"recognizer(s) {owners} already draw {sorted(refs)}; "
                          f"pass \"override\": true to replace their pose")
        return None, None
    saved = (list(ctx.wires_so_far), dict(ctx.placed_so_far))
    if overlapping:
        hw = {id(w) for _n, prev in overlapping for w in prev.wires}
        ctx.wires_so_far[:] = [w for w in saved[0] if id(w) not in hw]
        for _n, prev in overlapping:
            for ref in prev.placed_parts:
                # SR-1965: …but not the chain's own ANCHOR when the chain does not
                # re-place it — that part keeps the earlier emission's pose, and
                # the chain has to start from the pin where it stands.
                if ref == m.anchor.ref and ref not in refs:
                    continue
                ctx.placed_so_far.pop(ref, None)
    return tuple(overlapping), saved


class _SecondPass:
    """SR-1858: a chain pose that declined in list order gets ONE more try after
    every other entry has run.

    Chains run in the order the ``draw`` list was written and each sees only
    what ran before it, so a chain could decline against geometry a LATER entry
    removes (an ``override`` retracting a recognizer's wire) — and reordering
    the list fixed it, which nothing told the caller. The retry runs the same
    pre-check and the same collision test against the final frame, i.e. exactly
    what moving the entry to the end of the list would have run, so it can
    draw nothing the list could not already have asked for.

    The first attempt's records stay in place until a retry SUCCEEDS; only then
    are they superseded, and the posed record says the entry was order-bound.
    A retry that declines again leaves no trace ⇒ a spec whose declines are
    real, and every spec with none, is byte-identical.

    SR-2150 — the retry runs AFTER entries listed later than it, and those may
    have READ a part it poses: a chain that ended ``to`` one of its pins (and
    adopted it where the placer had left it), a chain anchored on it, a
    ``place`` measured from it. Each of them resolved against the part's
    provisional position; the retry then moved it, and the sheet shipped with
    the part where the retry put it and the earlier wire or offset where the
    part used to be (daq_node round 5: R31 drift 315 mm, FB1 through U6A's
    body; rp2040: SW1 placed 100 mm off R6). So a retry — and a re-run — that
    MOVES a part re-runs every already-run entry that read it: the entry's
    emission is withdrawn, its records dropped, and it is queued again behind
    the mover in list order, exactly as if the list had been written with the
    mover first. Its new record says so (``RE-RUN`` / ``order_bound_rerun``);
    a re-run that declines keeps that decline, loudly, instead of a stale wire."""

    def __init__(self, prim, diag, ctx=None) -> None:
        # No diag ⇒ no decline record to read ⇒ nothing to retry.
        self.on = getattr(prim, "name", "") == "user_pose" and diag is not None
        self.diag = diag
        self.waiting: list = []                # [(match, records, engaged, n_posed)]
        self.first: dict[int, tuple] = {}      # id(match) -> (records, engaged) on its retry
        self.n_posed = 0
        self._mark = self._n_engaged = 0
        self._held = self._scratch = None
        # SR-2150: every entry that POSED — its match, the records and engaged
        # rows the attempt left, its emission as merged (``orig``) and as it
        # stands now (``local``: an override may have cut it down or removed
        # it) — so a mover can withdraw it and run it again.
        self.done: dict[int, dict] = {}
        self._before: tuple = ({}, {})         # (placed_so_far, placed_mirror) at begin()
        self._seed_mirror = ({r: getattr(p, "mirror", None) for r, p in ctx.part_at.items()}
                             if self.on and ctx is not None else {})

    @staticmethod
    def _said(records, m, decision) -> bool:
        subject = f"draw[{(m.meta or {}).get('index')}]"
        return any(r.component == "user_pose" and r.subject == subject
                   and r.decision == decision for r in records)

    def begin(self, m, ctx, app):
        """The diag this attempt records into (a scratch one on a retry)."""
        self._scratch = None
        if not self.on:
            return self.diag
        self._mark, self._n_engaged = len(self.diag.records), len(app.engaged)
        self._before = (dict(ctx.placed_so_far), dict(app.placed_mirror))
        if id(m) in self.first:
            self._scratch = Diagnostics()
            self._held, ctx.diag = ctx.diag, self._scratch
        return self._scratch if self._scratch is not None else self.diag

    def adopters(self, m) -> frozenset:
        """SR-2150: on a retry or re-run of entry ``i``, the ids of emissions of
        LATER entries that only ADOPTED a part ``i`` poses (a ``to`` froze it
        where it stood) — hidden and retracted like any overlap, but not owners
        whose ``override`` the entry must carry: in list order ``i`` would have
        posed the part first. They are re-run once ``i`` has moved it."""
        meta = m.meta or {}
        if not self.on or not (id(m) in self.first or meta.get("rerun_after")):
            return frozenset()
        idx, refs = meta.get("index"), set(m.member_refs)
        out = set()
        for d in self.done.values():
            local = d["local"]
            if local is None or idx is None or (d["m"].meta or {}).get("index", -1) <= idx:
                continue
            hit = set(local.placed_parts) & refs
            if hit and hit <= set(getattr(local, "adopted_parts", ()) or ()):
                out.add(id(local))
        return frozenset(out)

    def relink(self, old, new) -> None:
        """SR-2150: an override cut emission ``old`` down to ``new`` (``None`` ⇒ gone)."""
        for d in self.done.values():
            if d["local"] is old:
                d["local"] = new

    def end(self, m, ctx, app, local, queue) -> bool:
        """After the emit. False ⇒ nothing to merge: the pre-check declined, or
        this was a retry that declined again."""
        if self._scratch is None:
            if local is None:
                self._annotate_rerun(m)
                self._requeue(queue)
            return local is not None
        ctx.diag = self._held
        records, engaged = self.first.pop(id(m))
        if local is None or not self._said(self._scratch.records, m, "posed"):
            self._requeue(queue)
            return False
        self._supersede(m, app, records, engaged)
        return True

    def after(self, m, ctx, app, local, queue, emitted) -> None:
        """After the emission is merged: count a pose, remember a decline —
        and (SR-2150) when a retry or a re-run MOVED a part, withdraw and queue
        again every entry that had already read it."""
        if not self.on:
            return
        self._annotate_rerun(m)
        recs = self.diag.records[self._mark:]
        if self._scratch is not None or self._said(recs, m, "posed"):
            self.n_posed += 1
            self.done[id(m)] = {"m": m, "recs": list(recs),
                                "engaged": list(app.engaged[self._n_engaged:]),
                                "orig": local, "local": local}
            if self._scratch is not None or (m.meta or {}).get("rerun_after"):
                self._rerun_readers(m, ctx, app, local, queue, emitted)
        elif "place" not in (m.meta or {}) and self._said(recs, m, "declined"):
            self.waiting.append((m, list(recs), list(app.engaged[self._n_engaged:]),
                                 self.n_posed))
        self._requeue(queue)

    def _requeue(self, queue) -> None:
        if queue or not self.waiting:
            return
        for m, recs, engaged, n in self.waiting:
            if self.n_posed > n:               # something was drawn after it declined
                self.first[id(m)] = (recs, engaged)
                queue.append(m)
        self.waiting = []

    def _forget(self, drop: set) -> None:
        """Drop records by id, keeping ``_mark`` on the same record."""
        self._mark -= sum(1 for r in self.diag.records[:self._mark] if id(r) in drop)
        self.diag.records[:] = [r for r in self.diag.records if id(r) not in drop]

    def _supersede(self, m, app, records, engaged) -> None:
        idx = (m.meta or {}).get("index")
        why = next((r.rationale for r in records
                    if r.component == "user_pose" and r.decision == "declined"), "")
        self._forget({id(r) for r in records})
        for r in self._scratch.records:
            if r.component == "user_pose" and r.decision == "posed" \
                    and r.subject == f"draw[{idx}]":
                r.rationale += ("; ORDER-BOUND: declined in list order and posed once the "
                                f"entries after it had run (was: {why})")
                r.features = {**r.features, "order_bound": why}
            self.diag.records.append(r)
        drop_e = {id(e) for e in engaged}
        app.engaged[:] = [e for e in app.engaged if id(e) not in drop_e]

    # -- SR-2150: entries that read a part a retry moved ----------------------

    def _annotate_rerun(self, m) -> None:
        """Say on this attempt's records that the entry is a re-run, and why."""
        why = (m.meta or {}).get("rerun_after")
        if not why:
            return
        subject = f"draw[{(m.meta or {}).get('index')}]"
        for r in self.diag.records[self._mark:]:
            if r.component == "user_pose" and r.subject == subject \
                    and "order_bound_rerun" not in r.features:
                r.rationale += f"; RE-RUN: {why['note']}"
                r.features = {**r.features,
                              "order_bound_rerun": {k: v for k, v in why.items()
                                                    if k != "note"}}

    def _moved(self, ctx, local) -> set:
        """Refs this emission PLACED somewhere other than where they stood when
        the attempt began (an adopted part is frozen, not moved)."""
        before, before_mir = self._before
        adopted = set(getattr(local, "adopted_parts", ()) or ())
        moved = set()
        for ref, (xy, rot) in local.placed_parts.items():
            if ref in adopted:
                continue
            was = before.get(ref)
            if was is None:
                part = ctx.part_at.get(ref)
                was = (((part.at_mm[0], part.at_mm[1]), part.rotation_deg)
                       if part is not None else None)
            if was is None or _pose_differs(was, (xy, rot)):
                moved.add(ref)
                continue
            mir = local.placed_mirror.get(ref)
            if mir is not None and before_mir.get(ref, self._seed_mirror.get(ref)) != mir:
                moved.add(ref)
        return moved

    def _rerun_readers(self, m, ctx, app, local, queue, emitted) -> None:
        moved = self._moved(ctx, local)
        if not moved:
            return
        idx = (m.meta or {}).get("index")
        cause = ("was posed ORDER-BOUND" if self._scratch is not None else "was re-run")
        readers = []
        for d in list(self.done.values()):
            m2, orig = d["m"], d["orig"]
            if m2 is m:
                continue
            reads = set(getattr(orig, "reference_parts", ()) or ()) \
                | set(getattr(orig, "adopted_parts", ()) or ())
            hit = sorted(reads & moved)
            if hit:
                readers.append(((m2.meta or {}).get("index"), m2, d, hit))
        for i2, m2, d, hit in sorted(readers, key=lambda t: (t[0] is None, t[0] or 0)):
            how = _reads_how(m2, hit)
            n = (m2.meta or {}).get("reruns", 0)
            if n >= _RERUN_CAP:
                self.diag.record(
                    component="templates", subject=f"user_pose:draw[{i2}]",
                    decision="rerun_capped", rule="user_pose",
                    rationale=f"draw[{idx}] {cause} after draw[{i2}] had run and moved "
                              f"{hit}, which draw[{i2}] {how}; draw[{i2}] has already been "
                              f"re-run {n} times behind entries that moved what it reads, "
                              f"so it keeps its last pose and what it drew onto {hit} is "
                              f"stale — list draw[{i2}] after draw[{idx}] or `place` {hit}")
                continue
            _withdraw_emission(app, ctx, d, emitted, self._seed_mirror)
            subject = f"draw[{i2}]"
            self._forget({id(r) for r in d["recs"]
                          if (r.component == "user_pose" and r.subject == subject)
                          or (r.component == "templates" and r.decision == "instantiated"
                              and r.rule == "user_pose")})
            self.done.pop(id(m2), None)
            m2.meta["reruns"] = n + 1
            m2.meta["rerun_after"] = {
                "after": idx, "moved": hit,
                "note": f"draw[{idx}] {cause} after this entry had run and moved {hit}, "
                        f"which this entry {how}; withdrawn and run again against where "
                        f"{', '.join(hit)} stand{'s' if len(hit) == 1 else ''} now"}
            queue.append(m2)


#: SR-2150: how many times one entry is re-run behind movers of a part it reads.
#: Every re-run wave is caused by an entry listed EARLIER than the reader, so a
#: real chain of them is bounded by the list; the cap is against a cycle no
#: spec can express today, and hitting it is recorded (``rerun_capped``).
_RERUN_CAP = 4


def _reposed_by(local: LocalLayout, emitted: list) -> set:
    """SR-2182: refs ``local`` places somewhere OTHER than where an earlier
    emission in this pass placed them. ``position_overrides`` lets the later
    motif win the pose, but the earlier motif's wires were drawn to the old
    one — merged as-is they end on nothing (ne555_astable: rc_lowpass drew
    R2/C1's TIMING junction, timer_555 then stacked R2/C1 elsewhere, and a
    dangling TIMING stub shipped). A re-place at the SAME pose leaves nothing
    stale, so it is not counted."""
    adopted = set(getattr(local, "adopted_parts", ()) or ())
    moved = set()
    for _name, prev in emitted:
        for ref, pose in local.placed_parts.items():
            was = prev.placed_parts.get(ref)
            if ref not in adopted and was is not None and _pose_differs(was, pose):
                moved.add(ref)
    return moved


def _pose_differs(a, b) -> bool:
    (ax, ay), ar = a
    (bx, by), br = b
    return (abs(ax - bx) > 0.01 or abs(ay - by) > 0.01
            or abs((float(ar) - float(br)) % 360.0) > 0.01)


def _reads_how(m, hit: list) -> str:
    """How entry ``m`` read the moved parts ``hit``, for its re-run record."""
    meta = m.meta or {}
    entry = meta.get("entry") or {}
    if "place" in meta:
        return f"is placed relative to {entry.get('relative_to')}"
    anchor = str(entry.get("anchor", "")).split(".")[0]
    parts = []
    if anchor in hit:
        parts.append(f"is anchored on {anchor}")
    tos = [r for r in hit if r != anchor]
    if tos:
        parts.append(f"wired `to` {', '.join(tos)}")
    return " and ".join(parts) or f"reads {hit}"


def _withdraw_emission(app, ctx, d: dict, emitted: list, seed_mirror: dict) -> None:
    """SR-2150: take one user_pose emission back out of the application and the
    pass's running view — wires, labels, power symbols, placements, handled
    nets, mirrors, engaged rows — leaving whatever OTHER emissions still say.

    ``d["orig"]`` is the emission as merged (an override may since have cut it
    down to ``d["local"]``, which shares its objects); every removal is by
    identity or by ownership among the emissions that remain, so what another
    entry placed or handles is untouched."""
    import dataclasses as _dc
    orig, local = d["orig"], d["local"]
    if local is not None:
        emitted[:] = [(n, p) for n, p in emitted if p is not local]
    others = [p for _n, p in emitted]
    gone_w = {id(w) for w in orig.wires}
    app.wires[:] = [w for w in app.wires if id(w) not in gone_w]
    ctx.wires_so_far[:] = [w for w in ctx.wires_so_far if id(w) not in gone_w]
    gone_p = {id(x) for x in orig.power_symbols}
    app.power_symbols[:] = [x for x in app.power_symbols if id(x) not in gone_p]
    gone_l = {id(x) for x in orig.labels}
    app.labels[:] = [x for x in app.labels if id(x) not in gone_l]
    for ref in orig.placed_parts:
        owner = next((p for p in reversed(others) if ref in p.placed_parts), None)
        if owner is None:
            app.position_overrides.pop(ref, None)
            ctx.placed_so_far.pop(ref, None)
            app.handled_parts.discard(ref)
        else:
            app.position_overrides[ref] = owner.placed_parts[ref]
            ctx.placed_so_far[ref] = owner.placed_parts[ref]
        if ref in orig.annotation_hints:
            hint = next((p for p in reversed(others) if ref in p.annotation_hints), None)
            if hint is None:
                app.annotation_hints.pop(ref, None)
            else:
                app.annotation_hints[ref] = hint.annotation_hints[ref]
    still = set().union(*(set(p.handled_nets) for p in others)) if others else set()
    app.handled_nets -= set(orig.handled_nets) - still
    still_l = (set().union(*(set(getattr(p, "label_nets", ()) or ()) for p in others))
               if others else set())
    app.label_nets -= set(getattr(orig, "label_nets", ()) or ()) - still_l
    for ref in orig.placed_mirror:
        o = next((p for p in reversed(others) if ref in p.placed_mirror), None)
        mir = o.placed_mirror[ref] if o is not None else seed_mirror.get(ref)
        if o is not None:
            app.placed_mirror[ref] = mir
        else:
            app.placed_mirror.pop(ref, None)
        if ref in ctx.part_at:
            ctx.part_at[ref] = _dc.replace(ctx.part_at[ref], mirror=mir)
    drop_e = {id(e) for e in d["engaged"]}
    app.engaged[:] = [e for e in app.engaged if id(e) not in drop_e]


def _merge_emission(app, ctx, prim, m, local, diag) -> None:
    """Fold one motif's emission into the application and into the pass's
    running view (``placed_so_far`` / ``wires_so_far`` / mirrors)."""
    app.position_overrides.update(local.placed_parts)
    app.wires.extend(local.wires)
    app.handled_nets |= set(local.handled_nets)
    app.label_nets |= set(getattr(local, "label_nets", ()) or ())
    app.handled_parts |= set(local.placed_parts.keys())
    app.power_symbols.extend(local.power_symbols)
    app.labels.extend(local.labels)
    # SR-586 — caption anchors this motif co-planned for its own parts. Later
    # motifs in the same pass win a contested ref, matching how
    # ``position_overrides`` already resolves. Empty for every registered
    # motif ⇒ byte-identical.
    app.annotation_hints.update(local.annotation_hints)
    # Record this motif's placements so a LATER motif in the same pass can
    # see them (SR-396). Additive: ctx.part_at is untouched, so no existing
    # motif's view changes and emission stays byte-identical.
    ctx.placed_so_far.update(local.placed_parts)
    ctx.wires_so_far.extend(local.wires)
    ctx.reserved_so_far.extend(local.reserved)
    # Apply this motif's mirror flags to ctx.part_at IMMEDIATELY so a later
    # motif in the same pass sees the mirrored pin geometry (the decoupler
    # snapping bypass caps to a now-mirrored op-amp's V± pins). Empty for
    # every existing motif ⇒ byte-identical.
    if local.placed_mirror:
        import dataclasses as _dc
        app.placed_mirror.update(local.placed_mirror)
        for _ref, _mir in local.placed_mirror.items():
            if _ref in ctx.part_at:
                ctx.part_at[_ref] = _dc.replace(ctx.part_at[_ref], mirror=_mir)
    app.engaged.append({
        "template": prim.name,
        "anchor_ref": m.anchor.ref,
        "owns_refs": sorted(local.placed_parts),
        "owns_nets": sorted(local.handled_nets),
        **({"reserved": [list(b) for b in local.reserved]} if local.reserved else {}),  # SR-3000
        # SR-1976: parts the emission is measured from — held like ``owns_refs``
        # by the downstream movers, owned by nobody. Only ``user_pose`` sets it.
        **({"holds_refs": sorted(local.reference_parts)}
           if getattr(local, "reference_parts", None) else {}),
        # SR-1857: pins of nets the emission drew only part of — connected by its
        # wire, so the per-pin label stage skips them.
        **({"wired_pins": sorted(local.handled_pins),
            "partial_nets": sorted(_nets_of(ctx, local.handled_pins))}
           if local.handled_pins else {}),
    })
    if diag is not None:
        diag.record(
            component="templates",
            subject=f"{prim.name}:{m.anchor.ref}",
            decision="instantiated",
            rule=prim.name,
            rationale=(f"{len(local.placed_parts)} parts placed, "
                       f"{len(local.handled_nets)} nets handled"),
            features={"parts": sorted(local.placed_parts),
                      "handled_nets": sorted(local.handled_nets)},
        )


def _record_frame(ctx, diag) -> None:
    """SR-3441: where every motif-placed part stood when the pass ended
    (``placed``), and where every other part stood then (``seed``). Later
    movers shift a decoupler off the pin it was stood at, so the shipped sheet
    does not say what a ``draw`` chain met at template time; ``side_comb``
    plans against this record."""
    if diag is None or not ctx.placed_so_far:
        return

    def pose(xy, rot):
        return [round(xy[0], 2), round(xy[1], 2), float(rot)]

    placed = ctx.placed_so_far
    diag.record(
        component="templates", subject="frame", decision="recorded", rule="template_frame",
        rationale=f"{len(placed)} motif-placed parts",
        features={"placed": {r: pose(xy, rot) for r, (xy, rot) in sorted(placed.items())},
                  "seed": {r: pose(p.at_mm, p.rotation_deg)
                           for r, p in sorted(ctx.part_at.items()) if r not in placed}})


def _declined_after_emit(prim, m, local, ctx, diag) -> bool:
    """An emission the pass drops unmerged: its drawing enters a box an earlier motif
    reserved (SR-3000), or it would place a part of a cluster that declares another
    motif (#406, ``declared.refuses``), or it is withdrawn (``_withdrawn``)."""
    if prim.name != "user_pose" and _withdrawn(diag, prim, m, local, ctx):
        return True
    return _declared_refuses(prim, m, local, ctx, diag)


def _record_reserved(diag, prim, m) -> None:
    if diag is not None:
        diag.record(component="templates", subject=f"{prim.name}:{m.anchor.ref}",
                    decision="declined", rule=prim.name,
                    rationale="its drawing enters a box an earlier motif reserved")


def _withdrawn(diag, prim, m, local, ctx) -> bool:
    """Is ``local`` withdrawn — it enters a reserved box (SR-3000), or it moves a
    part an authored ``sch_*`` pose pins (#405)? Records why."""
    if enters_reserved(local, ctx):
        _record_reserved(diag, prim, m)
        return True
    pinned = pin_yield.moved_pins(local, ctx)
    if pinned:
        pin_yield.record(diag, prim, m, pinned)
    return bool(pinned)


def apply_templates(
    ctx: TemplateContext, *, diag: Optional[Diagnostics] = None
) -> TemplateApplication:
    """Run every registered primitive over ``ctx`` and merge their emissions.

    Each motif's ``emit`` supplies canonical positions for its parts (overriding
    the generic placement), the wires it draws, and the nets it fully handles
    (which the generic router must then skip). A primitive whose ``detect``
    returns nothing — or that isn't implemented yet — is simply skipped.
    """
    app = TemplateApplication()
    _emitted: list[tuple[str, LocalLayout]] = []   # (motif, emission) in order
    for prim in iter_primitives():
        try:
            matches = prim.detect(ctx)
        except NotImplementedError:
            continue
        app.recognizers_tried += 1
        emitted_any = False
        queue = list(matches)
        again = _SecondPass(prim, diag, ctx)
        while queue:
            m = queue.pop(0)
            run_diag = again.begin(m, ctx, app)
            hidden, saved = _user_pose_precheck(prim, m, ctx, _emitted, diag=run_diag,
                                                adopters=again.adopters(m))
            if hidden is None:
                again.end(m, ctx, app, None, queue)
                continue                      # SR-1205: declined before emit
            try:
                local = prim.emit(m, ctx)
            except NotImplementedError:
                again.end(m, ctx, app, None, queue)
                continue
            finally:
                if hidden:
                    ctx.wires_so_far[:] = saved[0]
                    ctx.placed_so_far.clear()
                    ctx.placed_so_far.update(saved[1])
            if not again.end(m, ctx, app, local, queue):
                continue                      # SR-1858: declined again — the first record stands
            if _declined_after_emit(prim, m, local, ctx, diag):
                continue                      # reserved, pinned (#405) or declared (#406)
            if prim.name != "user_pose" and not hidden:
                local = clear_earlier_clusters(prim, m, ctx, local, _emitted, diag=diag)
            emitted_any = True
            if hidden and local.placed_parts:
                _retract_overlapping(app, ctx, local, _emitted, diag=diag,
                                     cause=(m.meta or {}).get("index"), relink=again.relink)
            elif local.placed_parts:
                reposed = (set(local.placed_parts) if getattr(prim, "takes_over", False)
                           else _reposed_by(local, _emitted))
                if reposed:
                    _retract_overlapping(app, ctx, local, _emitted, diag=diag,
                                         relink=again.relink, refs=reposed)
            _emitted.append((prim.name, local))
            _merge_emission(app, ctx, prim, m, local, diag)
            again.after(m, ctx, app, local, queue, _emitted)
        if emitted_any:
            app.recognizers_fired += 1
    _record_frame(ctx, diag)
    return app

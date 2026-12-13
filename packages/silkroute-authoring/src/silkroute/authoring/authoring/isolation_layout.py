"""SR-751 (Layer 4 of the SR-747 safety epic) — isolation spacing feeds the PLACER.

The routing half of SR-751 lives in ``autorouter/isolation_dsn.py``. This is the
half that runs *before* copper exists: turn the SR-750 domain-pair table into a
**floorplan**.

A board with an isolation barrier is not a board with a wide clearance rule on
it. It is a board with two regions and a corridor between them that nothing may
enter, spanned only by parts certified to span it. Expressed that way the
spacing stops being something the router has to be talked out of violating and
becomes a property of where the parts are:

* :func:`plan_isolation_regions` partitions the outline into one region per
  domain, separated by a **barrier corridor** whose width is the *derived*
  creepage — read from the rule set, never a constant. Change the working
  voltage or the insulation level and the corridor moves.
* Barrier parts (optocouplers, transformers) are constrained to **straddle** the
  corridor, which is the only legal way to be in both regions at once.
* :meth:`IsolationFloorplan.to_constraints` hands the whole thing to
  ``board_placer.place_board`` through the ``.constraints.json`` region
  mechanism the placer already honours — no new placer pass, no fork of a
  4700-line cascade.

**And when it does not fit, it says so.** A floorplan that cannot hold two
regions plus the corridor inside the given outline raises
:class:`IsolationFloorplanError` **with a creepage-slot proposal attached** — a
routed slot ≥ 1 mm wide interrupts the surface path, and KiCad's creepage engine
credits the longer path around it (SR-750 measured a 0.4 mm slot taking a 2 mm gap
from 1.5 mm to 6.11 mm of creepage on ``kicad-cli`` 10.0.0). The proposal is
**reported, never applied silently**: a slot changes the mechanical outline, the
panelisation and the routing cost, and "the tool quietly cut a hole in my board
to make a safety check pass" is not a sentence anyone should have to say.

Provenance discipline (carried from SR-750): every corridor width and slot
dimension surfaced here carries the note that the 60601-1 distances behind it
are **vendor-application-note sourced, not hand-read from the paywalled IEC
document**. These are engineering aids, not certified numbers.

Scope, stated honestly
----------------------
The partition in THIS module handles **two** net-owning domains with a 1-D
split. Three or more is a genuinely different problem — the corridors form a
graph, not a line, and the widths differ per pair — and is a different
algorithm: :func:`plan_isolation_regions` hands a 3+-domain spec to
``isolation_partition.plan_multi_domain_regions`` (SR-2596), which builds a
region tree with one corridor per boundary. The two-domain path below does not
go through it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

from silkroute.layout.authoring.pcb.footprint_geom import courtyard_size_half_extents

# A KiCad-routable slot needs a real end mill. 1.0 mm is the width SR-751 names
# and the width every board house quotes as a standard slot cutter; below ~0.8
# most fabs surcharge or refuse. It is a MANUFACTURING floor, not a safety
# number — the safety credit comes from the path length around the slot, which
# KiCad measures.
MIN_SLOT_WIDTH_MM = 1.0

# How much of a region's area a shelf-packer can actually fill with courtyards.
# Empirical and deliberately pessimistic: an optimistic figure would declare a
# floorplan feasible that the placer then cannot realise, and the failure would
# surface as a DRC violation on a board rather than as a refusal here.
_PACK_EFFICIENCY = 0.6

# Slack on a barrier part's straddle constraint (mm). The part is pinned to the
# corridor centreline; this is how far the legalizer may nudge it along the
# split axis while still spanning the corridor.
_STRADDLE_TOLERANCE_MM = 0.25

_PROVENANCE = (
    "IEC 60601-1 spacing reproduced from vendor application notes (Mean Well, "
    "Advanced Energy) — NOT hand-read from the paywalled IEC document. See "
    "authoring/isolation_rules.py for the exact quotes. Engineering aid, not a "
    "certified dimension.")


class IsolationFloorplanError(ValueError):
    """The declared isolation spacing cannot be met in the given outline.

    Carries ``proposals`` — a list of :class:`CreepageSlotProposal` — so the
    refusal is actionable rather than merely correct. Raised loudly on purpose:
    a floorplan that quietly shrinks the corridor to whatever fits is the
    SR-544 defect wearing a geometry costume.
    """

    def __init__(self, message: str, *, proposals=None, detail: dict | None = None):
        super().__init__(message)
        self.proposals = list(proposals or [])
        self.detail = dict(detail or {})

    def as_dict(self) -> dict:
        return {
            "error": str(self),
            "proposals": [p.as_dict() for p in self.proposals],
            "detail": self.detail,
        }


@dataclass(frozen=True)
class CreepageSlotProposal:
    """A routed slot proposed to buy creepage the floorplan cannot buy with area.

    ``rect_mm`` is the slot outline in board mm; it is emitted into
    ``Edge.Cuts`` (a closed shape inside the outline is a cut-out to KiCad) by
    :func:`emit_creepage_slots`.

    ``credited_creepage_mm`` is deliberately ``None``. We do **not** compute the
    surface path around a slot — KiCad ≥ 9 does that natively and SR-750's whole
    design rests on not reimplementing it. The honest loop is propose → emit →
    re-run ``kicad-cli pcb drc`` and read the verdict, which is what
    :func:`verify_slot_credit` does. A number we made up here would look like
    an authority we do not have.
    """
    name: str
    rect_mm: tuple[float, float, float, float]
    width_mm: float
    reason: str
    required_creepage_mm: float
    achievable_creepage_mm: float
    provenance: str = _PROVENANCE
    credited_creepage_mm: float | None = None

    @property
    def shortfall_mm(self) -> float:
        return round(self.required_creepage_mm - self.achievable_creepage_mm, 4)

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "rect_mm": list(self.rect_mm),
            "width_mm": self.width_mm,
            "reason": self.reason,
            "required_creepage_mm": self.required_creepage_mm,
            "achievable_creepage_mm": self.achievable_creepage_mm,
            "shortfall_mm": self.shortfall_mm,
            "credited_creepage_mm": self.credited_creepage_mm,
            "provenance": self.provenance,
        }


@dataclass(frozen=True)
class BarrierCorridor:
    """The strip of board neither domain may enter.

    ``axis`` is the axis the split runs ALONG (``"x"`` ⇒ the corridor is a
    vertical band and the two regions sit left and right of it). ``width_mm``
    is the derived creepage for the pair — the widest one when several pairs
    share the boundary, because the corridor must satisfy all of them.
    """
    axis: str
    width_mm: float
    lo: float
    hi: float
    rect_mm: tuple[float, float, float, float]
    domains: tuple[str, str]
    creepage_mm: float
    clearance_mm: float
    row_source: str = ""
    provenance: str = _PROVENANCE

    @property
    def centre(self) -> float:
        return (self.lo + self.hi) / 2.0

    def as_dict(self) -> dict:
        return {
            "axis": self.axis, "width_mm": self.width_mm,
            "lo": self.lo, "hi": self.hi, "rect_mm": list(self.rect_mm),
            "domains": list(self.domains),
            "creepage_mm": self.creepage_mm, "clearance_mm": self.clearance_mm,
            "row_source": self.row_source, "provenance": self.provenance,
        }


@dataclass
class IsolationFloorplan:
    """A two-region + corridor partition, ready to hand to the placer."""
    corridor: BarrierCorridor | None
    board_rect: tuple[float, float, float, float]
    domain_regions: dict[str, tuple[float, float, float, float]] = field(
        default_factory=dict)
    part_domain: dict[str, str] = field(default_factory=dict)
    regions: dict[str, tuple[float, float, float, float]] = field(
        default_factory=dict)
    barrier_refs: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    proposals: list[CreepageSlotProposal] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "corridor": self.corridor.as_dict() if self.corridor else None,
            "board_rect": list(self.board_rect),
            "domain_regions": {d: list(r)
                               for d, r in sorted(self.domain_regions.items())},
            "part_domain": dict(sorted(self.part_domain.items())),
            "regions": {r: list(v) for r, v in sorted(self.regions.items())},
            "barrier_refs": list(self.barrier_refs),
            "warnings": list(self.warnings),
            "proposals": [p.as_dict() for p in self.proposals],
            "counts": {"regions": len(self.regions),
                       "barriers": len(self.barrier_refs),
                       "warnings": len(self.warnings),
                       "proposals": len(self.proposals)},
        }

    def to_constraints(self, path=None):
        """Render as a :class:`~kicad_mcp.constraints.Constraints` sidecar.

        A ``region`` entry is a HARD keep-in box in the placer — the legalizer
        and the refine both hold the part's courtyard inside it, and an
        infeasible one surfaces as a scored ``region_violation`` rather than a
        silent escape. That is exactly the semantics an isolation region needs,
        which is why this rides the existing mechanism instead of adding a
        placer pass.

        Barrier parts additionally get a soft point anchor on the corridor
        centreline (``lock=False``) so the cascade seeds them straddling and
        the region keeps them there.
        """
        from silkroute.core.constraints import SCHEMA_VERSION, Constraint, Constraints

        fixed: dict[str, Constraint] = {}
        for ref, rect in sorted(self.regions.items()):
            c = Constraint(
                ref=ref, region=rect, lock=False,
                reason=(f"isolation region for domain "
                        f"{self.part_domain.get(ref, '?')}"))
            if ref in self.barrier_refs and self.corridor is not None:
                x0, y0, x1, y1 = rect
                if self.corridor.axis == "x":
                    c.x_mm, c.y_mm = self.corridor.centre, (y0 + y1) / 2.0
                else:
                    c.x_mm, c.y_mm = (x0 + x1) / 2.0, self.corridor.centre
                c.reason = (f"isolation barrier — straddles the "
                            f"{self.corridor.width_mm:g} mm creepage corridor")
            fixed[ref] = c
        return Constraints(version=SCHEMA_VERSION,
                           path=Path(path) if path else Path("<isolation>"),
                           fixed=fixed)


# --- domain membership ------------------------------------------------------


def part_domains(circuit, ruleset) -> tuple[dict[str, str], list[str], list[str]]:
    """``(ref -> domain, barrier_refs, warnings)``.

    A part's domain is its explicit ``isolation_domain`` tag when it has one,
    else inherited from the nets it touches — using the rule set's
    ``net_domains``, which is the Layer-2 checker's assignment. Going through
    the checker's map rather than re-deriving means the floorplan, the
    ``.kicad_dru`` and the DSN are partitioning the same nets; a second
    independent derivation is how two stages end up enforcing different things.

    A part touching nets of two domains and carrying no ``isolation_rating`` is
    not placed by this planner — Layer 2 already refuses that build — but it is
    reported here rather than assigned to whichever domain sorts first.
    """
    net_domains = dict(getattr(ruleset, "net_domains", {}) or {})
    part_nets: dict[str, set[str]] = {}
    for n in circuit.nets:
        for (ref, _pad) in n.nodes:
            part_nets.setdefault(ref, set()).add(n.name)

    out: dict[str, str] = {}
    barriers: list[str] = []
    warnings: list[str] = []
    for p in circuit.parts:
        if getattr(p, "isolation_rating", None):
            barriers.append(p.ref)
            continue
        explicit = getattr(p, "isolation_domain", None)
        if explicit:
            out[p.ref] = explicit
            continue
        touched = {net_domains[n] for n in part_nets.get(p.ref, ())
                   if n in net_domains}
        if len(touched) == 1:
            out[p.ref] = next(iter(touched))
        elif len(touched) > 1:
            warnings.append(
                f"part {p.ref!r} touches nets in domains {sorted(touched)} and "
                f"declares no isolation_rating — not assigned to a region "
                f"(Layer 2 refuses this build; the floorplan does not paper "
                f"over it by picking a side)")
    return out, sorted(barriers), warnings


def _board_rect(circuit) -> tuple[float, float, float, float] | None:
    """The board outline as an AABB, or ``None`` when none was declared.

    Deliberately does NOT fall back to "the bounding box of wherever the parts
    happen to be". An implicit outline grows to fit whatever it is given, which
    would make the infeasible case — the one this planner exists to detect —
    literally unreachable: there would always be room. SR-751's third acceptance
    criterion is a board that *cannot* meet spacing, so the outline has to be
    an input, not an output.
    """
    board = getattr(circuit, "board", None)
    if board is None:
        return None
    size = getattr(board, "size_mm", None)
    if size and len(size) == 2 and all(size):
        return (0.0, 0.0, float(size[0]), float(size[1]))
    poly = getattr(board, "outline_polygon", None)
    if poly and len(poly) >= 3:
        xs = [float(p[0]) for p in poly]
        ys = [float(p[1]) for p in poly]
        return (min(xs), min(ys), max(xs), max(ys))
    return None


def _split_extents(rect, *, axis: str, margin_mm: float
                   ) -> tuple[float, float, float]:
    """``(span_lo, span_hi, perp_extent)`` for a split along ``axis``."""
    x0, y0, x1, y1 = (float(v) for v in rect)
    if axis == "x":
        return x0 + margin_mm, x1 - margin_mm, (y1 - y0) - 2 * margin_mm
    return y0 + margin_mm, y1 - margin_mm, (x1 - x0) - 2 * margin_mm


def _axis_demand(circuit, part_domain, domain: str, perp: float) -> float:
    """How much extent along the split axis one domain's parts need.

    Enough area to shelf-pack its courtyards into (at a deliberately pessimistic
    fill factor), and never less than its widest single part — a region that
    cannot hold one part is infeasible however much area it has.
    """
    area, widest_hw, _ = _domain_demand(circuit, part_domain, domain)
    by_area = (area / (perp * _PACK_EFFICIENCY)) if perp > 0 else float("inf")
    return max(2.0 * widest_hw, by_area)


def _domain_demand(circuit, part_domain, domain) -> tuple[float, float, float]:
    """``(courtyard_area_mm2, widest_hw, tallest_hh)`` for one domain's parts."""
    area = 0.0
    widest = tallest = 0.0
    by_ref = {p.ref: p for p in circuit.parts}
    for ref, dom in part_domain.items():
        if dom != domain or ref not in by_ref:
            continue
        hw, hh = courtyard_size_half_extents(by_ref[ref])    # SR-1901: the real area
        area += 4.0 * hw * hh
        widest, tallest = max(widest, hw), max(tallest, hh)
    return area, widest, tallest


def _corridor_requirement(ruleset, domains: tuple[str, str]):
    """The widest derived creepage across every rule joining ``domains``."""
    want = set(domains)
    joining = [r for r in getattr(ruleset, "rules", [])
               if {r.domain_a, r.domain_b} == want]
    if not joining:
        return None
    return max(joining, key=lambda r: r.creepage_mm)


def plan_isolation_regions(circuit, ruleset, *, axis: str = "x",
                           board_rect=None,
                           margin_mm: float = 0.0,
                           slot_width_mm: float = MIN_SLOT_WIDTH_MM,
                           ) -> IsolationFloorplan:
    """Partition the outline into one region per domain plus a barrier corridor.

    ``ruleset`` is a SR-750 :class:`~.isolation_rules.IsolationRuleSet`; the
    corridor width is that rule set's derived creepage for the pair, so it
    tracks the working voltage / insulation level / pollution degree the spec
    declared. It is never a constant in this module.

    ``axis`` (``"x"`` default) is the axis the split runs along. ``margin_mm``
    insets both regions from the board edge.

    Raises :class:`IsolationFloorplanError` — with slot proposals attached —
    when the outline cannot hold both regions plus the corridor, or when a
    barrier part is physically narrower than the creepage it must span. Both
    are real "this board cannot be built to this standard as drawn" verdicts,
    and both have the same remedy: buy the surface path with a slot instead of
    with area.
    """
    if axis not in ("x", "y"):
        msg = f"axis must be 'x' or 'y', got {axis!r}"
        raise ValueError(msg)

    pdomain, barriers, warnings = part_domains(circuit, ruleset)
    domains = sorted(set(pdomain.values()))
    rect = tuple(board_rect) if board_rect else _board_rect(circuit)

    if not domains:
        return IsolationFloorplan(
            corridor=None, board_rect=rect or (0.0, 0.0, 0.0, 0.0),
            part_domain=pdomain, barrier_refs=barriers,
            warnings=[*warnings, ("no part is assigned to an isolation "
                                  "domain — nothing to partition")])
    if len(domains) < 2:
        msg = (f"plan_isolation_regions needs at least two net-owning "
               f"isolation domains to partition; this spec has "
               f"{len(domains)} ({domains}).")
        raise IsolationFloorplanError(msg, detail={"domains": domains})
    if rect is None:
        msg = ("plan_isolation_regions needs an explicit board outline "
               "(board.size_mm or board.outline_polygon). An outline inferred "
               "from where the parts currently sit grows to fit anything, "
               "which would make an infeasible floorplan undetectable — and "
               "detecting it is the point.")
        raise IsolationFloorplanError(msg)

    if len(domains) > 2:
        # SR-2596: three or more is a region TREE with per-boundary widths — a
        # different algorithm, in its own module. Two domains stay on the 1-D
        # split below, untouched.
        from silkroute.authoring.authoring.isolation_partition import plan_multi_domain_regions
        return plan_multi_domain_regions(
            circuit, ruleset, pdomain=pdomain, barriers=barriers,
            warnings=warnings, rect=rect, axis=axis, margin_mm=margin_mm,
            slot_width_mm=slot_width_mm)

    da, db = domains
    req = _corridor_requirement(ruleset, (da, db))
    if req is None:
        return IsolationFloorplan(
            corridor=None, board_rect=rect, part_domain=pdomain,
            barrier_refs=barriers,
            warnings=[*warnings, (
                f"domains {da}/{db} own parts but the rule set derived no "
                f"spacing rule for the pair (functional insulation, or the "
                f"pair is undeclared) — no corridor is required, so no region "
                f"partition was imposed")])

    x0, y0, x1, y1 = (float(v) for v in rect)
    span_lo, span_hi, perp = _split_extents(rect, axis=axis, margin_mm=margin_mm)
    span = span_hi - span_lo
    corridor_w = float(req.creepage_mm)
    need = {d: _axis_demand(circuit, pdomain, d, perp) for d in (da, db)}

    slack = span - (need[da] + need[db] + corridor_w)
    if slack < 0:
        shortfall = -slack
        proposal = _slot_for_corridor(
            rect, axis=axis, corridor_w=corridor_w, span_lo=span_lo,
            span_hi=span_hi, need=need, slot_width_mm=slot_width_mm, req=req)
        msg = (f"isolation floorplan does not fit: domains {da} and {db} need "
               f"{need[da]:.2f} mm + {need[db]:.2f} mm of {axis}-extent plus a "
               f"{corridor_w:g} mm creepage corridor = "
               f"{need[da] + need[db] + corridor_w:.2f} mm, but the outline "
               f"gives {span:.2f} mm — short by {shortfall:.2f} mm. Widening "
               f"the board or shrinking the corridor are the two obvious "
               f"moves and only one of them is legal; the third is to buy the "
               f"surface path with a routed slot (proposal attached). "
               f"{_PROVENANCE}")
        raise IsolationFloorplanError(
            msg, proposals=[proposal],
            detail={"domains": [da, db], "axis": axis, "span_mm": span,
                    "need_mm": need, "corridor_mm": corridor_w,
                    "shortfall_mm": round(shortfall, 4)})

    # Distribute the slack proportionally to demand so neither side is starved.
    total_need = need[da] + need[db]
    share = {d: (need[d] / total_need if total_need > 0 else 0.5) for d in (da, db)}
    w_a = need[da] + slack * share[da]
    lo = span_lo + w_a
    hi = lo + corridor_w

    if axis == "x":
        region_a = (span_lo, y0 + margin_mm, lo, y1 - margin_mm)
        region_b = (hi, y0 + margin_mm, span_hi, y1 - margin_mm)
        corridor_rect = (lo, y0, hi, y1)
    else:
        region_a = (x0 + margin_mm, span_lo, x1 - margin_mm, lo)
        region_b = (x0 + margin_mm, hi, x1 - margin_mm, span_hi)
        corridor_rect = (x0, lo, x1, hi)

    corridor = BarrierCorridor(
        axis=axis, width_mm=corridor_w, lo=lo, hi=hi, rect_mm=corridor_rect,
        domains=(da, db), creepage_mm=req.creepage_mm,
        clearance_mm=req.clearance_mm, row_source=req.row_source)

    plan = IsolationFloorplan(
        corridor=corridor, board_rect=(x0, y0, x1, y1),
        domain_regions={da: region_a, db: region_b},
        part_domain=pdomain, barrier_refs=barriers, warnings=list(warnings))
    for ref, dom in pdomain.items():
        plan.regions[ref] = region_a if dom == da else region_b

    # Barrier parts straddle. Whether one CAN is a question about the part, not
    # about the floorplan: the distance that has to cover the requirement is
    # the gap between its two declared pad sides. A package whose sides sit
    # closer than the required creepage has no placement that satisfies it.
    _constrain_barriers(plan, circuit, margin_mm=margin_mm,
                        slot_width_mm=slot_width_mm)
    return plan


def _constrain_barriers(plan: IsolationFloorplan, circuit, *, margin_mm: float,
                        slot_width_mm: float) -> None:
    """Pin each barrier part across the corridor, or refuse if it cannot span it.

    Splits out of :func:`plan_isolation_regions` because it answers a different
    question: the region partition is about the *board*, this is about the
    *parts*. Mutates ``plan.regions``; raises
    :class:`IsolationFloorplanError` with a slot-under-the-package proposal for
    every barrier whose two pad sides sit closer than the required creepage.
    """
    corridor = plan.corridor
    if corridor is None:
        return
    x0, y0, x1, y1 = plan.board_rect
    corridor_w = corridor.width_mm
    axis = corridor.axis
    by_ref = {p.ref: p for p in circuit.parts}
    too_narrow: list[tuple[str, float]] = []
    for ref in plan.barrier_refs:
        part = by_ref.get(ref)
        if part is None:
            continue
        hw, hh = courtyard_size_half_extents(part)
        if axis == "x":
            plan.regions[ref] = (corridor.centre - hw - _STRADDLE_TOLERANCE_MM,
                                 y0 + margin_mm,
                                 corridor.centre + hw + _STRADDLE_TOLERANCE_MM,
                                 y1 - margin_mm)
        else:
            plan.regions[ref] = (x0 + margin_mm,
                                 corridor.centre - hh - _STRADDLE_TOLERANCE_MM,
                                 x1 - margin_mm,
                                 corridor.centre + hh + _STRADDLE_TOLERANCE_MM)
        span = barrier_side_gap_mm(part)
        if span is not None and span < corridor_w:
            too_narrow.append((ref, span))
            continue
        # A CERTIFIED figure satisfies the planner but not the board: KiCad
        # measures copper, and a netclass-conditioned rule fires between the
        # barrier's own terminals too. Measured on a real Freerouting run
        # (SR-751): an SOIC-8 opto with pad rows 1.94 mm apart under a 2.5 mm
        # rule left all four of its connections UNROUTED — Freerouting could
        # not legally attach to a pad already inside the other domain's
        # class-to-class clearance. Warn here rather than let that surface as
        # an unexplained routing failure, and attach the slot that fixes it.
        measured = _measured_side_gap_mm(part)
        if measured is not None and measured < corridor_w:
            plan.warnings.append(
                f"barrier {ref} declares a CERTIFIED {barrier_side_gap_mm(part):g} mm "
                f"creepage, but its pads sit {measured:.2f} mm apart on the "
                f"board — below the {corridor_w:g} mm rule. Stock DRC and "
                f"Freerouting both measure copper, so expect "
                f"iso_creepage/iso_clearance violations on {ref}'s own "
                f"terminals AND for the router to leave {ref}'s nets "
                f"unrouted. Two resolutions: pass the certified figure to "
                f"check_routed_isolation(certified_barriers=…) so the gate "
                f"records the component-certification exemption explicitly, "
                f"or cut the proposed slot under the package.")
            plan.proposals.append(
                _slot_under_barrier(plan, ref, measured, corridor_w,
                                    slot_width_mm))
    if not too_narrow:
        return

    proposals = [_slot_under_barrier(plan, ref, span, corridor_w, slot_width_mm)
                 for ref, span in too_narrow]
    listing = ", ".join(f"{r} ({a:.2f} mm between pad sides)"
                        for r, a in too_narrow)
    msg = (f"barrier part(s) cannot span the {corridor_w:g} mm creepage "
           f"the pair requires: {listing}. A package whose two pad sides "
           f"sit closer than the required creepage has no placement that "
           f"puts them the required distance apart — this is a "
           f"part-selection verdict, not a placement one. Three legal "
           f"moves: pick a wide-body barrier, declare the part's CERTIFIED "
           f"creepage in its isolation_rating (a datasheet figure covers "
           f"the internal path a footprint cannot show), or cut a routed "
           f"slot under the package (proposal attached). {_PROVENANCE}")
    raise IsolationFloorplanError(
        msg, proposals=proposals,
        detail={"barriers": dict(too_narrow),
                "corridor_mm": corridor_w, "plan": plan.as_dict()})


def barrier_side_gap_mm(part) -> float | None:
    """The creepage a barrier part actually provides, or ``None`` if unknown.

    Two sources, in order:

    1. the part's **certified** ``isolation_rating.creepage_mm``. A datasheet
       figure is authoritative and a footprint cannot contradict it — a
       certified opto's external creepage accounts for package geometry we do
       not model (notches, the moulding profile, the internal path). SR-748 put
       the field on ``BarrierRating`` for exactly this consumer.
    2. failing that, the measured edge-to-edge gap between the pads of its two
       declared ``sides``. This is the honest fallback: it is what KiCad's own
       creepage engine will measure on the emitted board, so a part that fails
       it here is a part that will fail the DRC gate.

    ``None`` when neither is available (an unknown footprint, or fewer than two
    populated sides) — the caller then asserts nothing rather than inventing a
    verdict about a part it cannot see.
    """
    rating = getattr(part, "isolation_rating", None)
    if rating is None:
        return None
    certified = getattr(rating, "creepage_mm", None)
    if certified:
        return float(certified)
    return _measured_side_gap_mm(part)


def _measured_side_gap_mm(part) -> float | None:
    """The pad-side gap a footprint actually provides, ignoring any certificate.

    Separate from :func:`barrier_side_gap_mm` because the two answer different
    questions and the difference between them is load-bearing: the certificate
    says whether the PART is adequate, this says what KiCad's DRC and
    Freerouting will MEASURE. A certified part whose measured gap is short is
    perfectly legal and still breaks the router — see
    :func:`_constrain_barriers`.
    """
    from silkroute.layout.authoring.pcb.footprint_geom import (
        pad_rect_world,
        pad_world_positions,
        rect_gap,
    )

    rating = getattr(part, "isolation_rating", None)
    if rating is None:
        return None
    sides = [list(s) for s in (getattr(rating, "sides", None) or [])]
    if len(sides) < 2:
        return None
    try:
        centres = pad_world_positions(part, at=(0.0, 0.0), rot_deg=0.0)
    except (KeyError, TypeError):
        return None
    rects: list[list[tuple]] = []
    for group in sides:
        got = []
        for pad in group:
            c = centres.get(str(pad))
            if c is None:
                continue
            r = pad_rect_world(part, pad, c, 0.0)
            if r is not None:
                got.append(r)
        rects.append(got)
    if not rects[0] or not rects[1]:
        return None
    return min(rect_gap(a, b) for a in rects[0] for b in rects[1])


# --- creepage slots ---------------------------------------------------------


def _slot_for_corridor(rect, *, axis, corridor_w, span_lo, span_hi, need,
                       slot_width_mm, req) -> CreepageSlotProposal:
    """A slot down the middle of the (too narrow) barrier region.

    Land bridges are left at both ends so the board stays one piece; the
    surface path from one domain to the other must then travel around a slot
    end, which is the detour KiCad credits.
    """
    x0, y0, x1, y1 = (float(v) for v in rect)
    width = max(float(slot_width_mm), MIN_SLOT_WIDTH_MM)
    # Centre the slot in whatever gap the outline can actually give.
    available = (span_hi - span_lo) - sum(need.values())
    centre = span_lo + (span_hi - span_lo) / 2.0
    achievable = max(0.0, available)
    if axis == "x":
        # Leave a land bridge of one slot width at each end.
        sy0, sy1 = y0 + width, y1 - width
        slot = (centre - width / 2.0, sy0, centre + width / 2.0, sy1)
    else:
        sx0, sx1 = x0 + width, x1 - width
        slot = (sx0, centre - width / 2.0, sx1, centre + width / 2.0)
    return CreepageSlotProposal(
        name="iso_creepage_slot",
        rect_mm=slot, width_mm=width,
        reason=(f"the outline cannot give the {corridor_w:g} mm creepage "
                f"corridor the {req.domain_a}/{req.domain_b} pair requires "
                f"({req.insulation} @ {req.working_voltage_v:g} V). A slot "
                f"through the barrier region forces the surface path around "
                f"its ends, buying creepage without buying area. Clearance "
                f"(through air) is NOT affected by a slot and still needs "
                f"{req.clearance_mm:g} mm."),
        required_creepage_mm=req.creepage_mm,
        achievable_creepage_mm=round(achievable, 4))


def _slot_under_barrier(plan, ref, along_mm, corridor_w,
                        slot_width_mm) -> CreepageSlotProposal:
    """A slot under a barrier package too narrow to span the corridor itself."""
    x0, y0, x1, y1 = plan.regions[ref]
    width = max(float(slot_width_mm), MIN_SLOT_WIDTH_MM)
    c = plan.corridor
    if c is not None and c.axis == "x":
        slot = (c.centre - width / 2.0, y0, c.centre + width / 2.0, y1)
    else:
        centre = c.centre if c else (y0 + y1) / 2.0
        slot = (x0, centre - width / 2.0, x1, centre + width / 2.0)
    return CreepageSlotProposal(
        name=f"iso_creepage_slot_{ref}",
        rect_mm=slot, width_mm=width,
        reason=(f"barrier {ref} is {along_mm:.2f} mm across, less than the "
                f"{corridor_w:g} mm creepage it must span. A slot under the "
                f"package between its two pad sides lengthens the surface path "
                f"so the pads can stay where the footprint puts them. Verify "
                f"the package's own certified creepage/DTI covers the "
                f"requirement too — a board slot cannot fix an under-rated "
                f"part."),
        required_creepage_mm=corridor_w,
        achievable_creepage_mm=round(along_mm, 4))


def slot_edge_cuts_sexpr(slot: CreepageSlotProposal, *,
                         stroke_width: float = 0.05) -> str:
    """The ``Edge.Cuts`` geometry for one slot, as four ``gr_line`` segments.

    Four lines rather than a ``gr_rect`` because a closed polyline is the form
    SR-750's oracle already measured KiCad crediting (its toy board draws the
    slot exactly this way and ``kicad-cli`` 10.0.0 took the pair's creepage
    from 1.5 mm to 6.11 mm). Using the shape that is known to be credited
    beats using the shape that is tidier.
    """
    x0, y0, x1, y1 = slot.rect_mm
    ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    return "".join(
        f'\t(gr_line (start {a[0]:g} {a[1]:g}) (end {b[0]:g} {b[1]:g}) '
        f'(stroke (width {stroke_width:g}) (type solid)) (layer "Edge.Cuts"))\n'
        for a, b in pairwise(ring))


def emit_creepage_slots(pcb_in, slots, pcb_out=None) -> dict:
    """Cut the proposed slots into a board's ``Edge.Cuts``.

    **Explicit, never automatic.** Nothing in the plan/route path calls this;
    it exists so that an agent (or a human) who has read the proposal can act
    on it in one step. A slot changes the mechanical outline, the panelisation
    and the assembly cost — a tool that cut one silently to make a safety check
    pass would be doing the worst possible thing with this feature.

    The input board is never modified. Returns ``{ok, pcb_out, slots}``; the
    caller should re-run DRC (see :func:`verify_slot_credit`) to find out what
    creepage KiCad actually credits, because we do not compute it.
    """
    src = Path(pcb_in)
    dst = Path(pcb_out) if pcb_out else src.with_name(
        src.stem + ".slotted.kicad_pcb")
    text = src.read_text()
    idx = text.rstrip().rfind(")")
    if idx < 0:
        msg = f"{src} does not look like a .kicad_pcb (no closing paren)"
        raise ValueError(msg)
    geo = "".join(slot_edge_cuts_sexpr(s) for s in slots)
    dst.write_text(text[:idx] + geo + text[idx:])
    for ext in (".kicad_pro", ".kicad_dru"):
        sib = src.with_suffix(ext)
        if sib.exists() and not dst.with_suffix(ext).exists():
            dst.with_suffix(ext).write_text(sib.read_text())
    return {"ok": True, "pcb_in": str(src), "pcb_out": str(dst),
            "slots": [s.as_dict() for s in slots],
            "note": ("creepage credit is NOT computed here — re-run "
                     "kicad-cli pcb drc against the board's iso_creepage_* "
                     "rules to find out what KiCad credits")}


def verify_slot_credit(pcb_path, *, cli=None, report_path=None) -> dict:
    """Did the emitted slot actually buy the creepage? Ask KiCad, not us.

    Thin wrapper over :func:`..autorouter.isolation_dsn.check_routed_isolation`
    kept here so the propose → emit → verify loop reads as one story. A slot
    that does not clear the rule comes back with the surviving violations
    attached, which is the only honest answer available: the surface-path
    geometry is KiCad's to compute.
    """
    from silkroute.route.autorouter.isolation_dsn import check_routed_isolation
    return check_routed_isolation(pcb_path, cli=cli, report_path=report_path)


# --- corridor verification --------------------------------------------------


def check_corridor_clear(plan: IsolationFloorplan, circuit, placement=None, *,
                         positions=None, rotations=None) -> dict:
    """Is the barrier corridor free of everything but the barrier parts?

    ``placement`` is a ``board_placer.BoardPlacement`` (its ``positions`` /
    ``rotations`` are read; it carries no parts, so ``circuit`` supplies the
    footprint geometry). A part whose courtyard overlaps the corridor and which
    is not a declared barrier is an ``intruder`` — the corridor's whole purpose
    is that nothing else is in it, so this is the placement-side analogue of
    the routed-board DRC gate.

    Returns ``{ok, intruders, checked, corridor}``. ``ok`` is True for a plan
    with no corridor (nothing was asserted).
    """
    if getattr(plan, "corridors", None):          # SR-2596: a region tree
        from silkroute.authoring.authoring.isolation_partition import check_corridors_clear
        return check_corridors_clear(plan, circuit, placement,
                                     positions=positions, rotations=rotations)
    if plan.corridor is None:
        return {"ok": True, "checked": 0, "intruders": [],
                "corridor": None, "reason": "plan has no barrier corridor"}
    if positions is None:
        positions = dict(getattr(placement, "positions", {}) or {})
    if rotations is None:
        rotations = dict(getattr(placement, "rotations", {}) or {})
    by_ref = {p.ref: p for p in circuit.parts}

    cx0, cy0, cx1, cy1 = plan.corridor.rect_mm
    intruders: list[dict] = []
    checked = 0
    for ref, pos in sorted(positions.items()):
        if ref in plan.barrier_refs:
            continue
        part = by_ref.get(ref)
        if part is None:
            continue
        checked += 1
        from silkroute.layout.authoring.pcb.footprint_geom import courtyard_rect_world
        x0, y0, x1, y1 = courtyard_rect_world(
            part, at=pos, rot_deg=rotations.get(ref))
        if x1 > cx0 and x0 < cx1 and y1 > cy0 and y0 < cy1:
            intruders.append({
                "ref": ref, "domain": plan.part_domain.get(ref),
                "courtyard": [x0, y0, x1, y1],
                "detail": (f"{ref} courtyard overlaps the "
                           f"{plan.corridor.width_mm:g} mm creepage corridor "
                           f"between {plan.corridor.domains[0]} and "
                           f"{plan.corridor.domains[1]}")})
    return {"ok": not intruders, "checked": checked, "intruders": intruders,
            "corridor": plan.corridor.as_dict()}


__all__ = [
    "MIN_SLOT_WIDTH_MM",
    "BarrierCorridor",
    "CreepageSlotProposal",
    "IsolationFloorplan",
    "IsolationFloorplanError",
    "barrier_side_gap_mm",
    "check_corridor_clear",
    "emit_creepage_slots",
    "part_domains",
    "plan_isolation_regions",
    "slot_edge_cuts_sexpr",
    "verify_slot_credit",
]

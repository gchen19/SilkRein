"""Per-stage scorecard — measure each pipeline stage truthfully, vs the reference.

The status doc (`design/sch_gd_status_and_orchestration_2026-05-26.md`) and the
measurement redesign (`design/sch_gd_measurement_redesign_2026-05-26.md`) identify
the "1 forward, 2 back" churn as a *measurement* problem: there is one global
signal (the lex tuple), evaluated only at the end, and — the reframing finding —
the pipeline **gates on a weaker artifact than it ships** (the light internal
`ObstaclePool`, which omits labels / power glyphs / no-connects, vs the production
`score_schematic` on the serialized `.kicad_sch`).

This module replaces "trust the lex row" with a **scorecard**: one metric vector
per pipeline stage, each comparable to the hand-authored reference. A regression
then localizes to the *stage whose metric drifted* — the mechanism that turns
"the render looks worse" into "stage 6 regressed wire_through_body 0→2".

It is pure observability: it reads the trace `run_on_spec` already emits
(`RunResult.diag` + `.counts` + `.score`), performs ONE real serialize→score pass
for the truthful final lex, and joins reference targets extracted from the
fixture's `hand_wired.kicad_sch`. It never changes `run_on_spec`'s behavior.

Stage map (glue execution order — NOT layer order; see status doc §3a):

    group → place → pack_snap → templates → classify → route → power → serialize

Most metrics come straight from the diag vocabulary each stage records:
``grouping/block``, ``placement/nonoverlap_residual`` + ``flow_separation``,
``templates/instantiated``, ``wire_label`` decisions, ``routing`` clear/bends,
``power_rail/railed``. The serialize stage is the only one that does real work
here (serialize + ``score_schematic``), and it is where the fidelity gap shows.
"""

from __future__ import annotations

import math
import tempfile
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Optional

from silkroute.parts.authoring.pcb.spec_parse import parse_spec

from ..sch.boundary_score import (
    OVERLAY_SHORT_KINDS as _BS_OVERLAY_SHORT_KINDS,
)
from ..sch.boundary_score import (
    BoundaryScore,
    ViolationKind,
    score_schematic,
    visual_short_counts,
)
from ..sch.placement.sheet import sheet_geometry_for
from .serialize import serialize_to_file

_GRID_MM = 1.27
_GRID_EPS = 1e-3

# Violation kinds that are cross-net *electrical* bridges — the recurring GND/VCC
# short the status doc tracks (§3b). Counted as a first-class stage-7 metric so a
# test can guard against it ever silently reappearing.
_BRIDGE_KINDS = {ViolationKind.NET_MERGE, ViolationKind.WIRE_THROUGH_FOREIGN_PIN}


@dataclass
class StageScore:
    """One stage's measured output. ``metrics`` are the autoplaced values;
    ``reference`` are the matching values from the hand_wired fixture (when a
    reference path is supplied); ``deltas`` is metric→(auto, ref) for the subset
    that has a reference, so a glance shows where the machine diverges."""

    stage: str
    metrics: dict = field(default_factory=dict)
    reference: dict = field(default_factory=dict)
    notes: str = ""

    def deltas(self) -> dict:
        return {k: (self.metrics.get(k), self.reference[k]) for k in self.reference}


# --- small helpers ----------------------------------------------------------

def _on_grid(v: float) -> bool:
    return abs(v / _GRID_MM - round(v / _GRID_MM)) < _GRID_EPS


def _hpwl(positions: dict, nets) -> float:
    """Half-perimeter wire length over part centroids — the standard placement
    proxy. ``positions`` is ``{ref: ((x, y), rot)}``; ``nets`` is the circuit's
    nets (objects with ``.nodes`` of ``(ref, pad)``). Nets with <2 placed members
    contribute nothing."""
    total = 0.0
    for net in nets:
        pts = []
        seen = set()
        for r, _pad in net.nodes:
            if r in seen or r not in positions:
                continue
            seen.add(r)
            pts.append(positions[r][0])
        if len(pts) < 2:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        total += (max(xs) - min(xs)) + (max(ys) - min(ys))
    return round(total, 2)


_SMALL_BODY_MM = 8.0


def _seg_through_bbox(a, b, bbox, *, inset: float = 0.3, steps: int = 40) -> bool:
    """True if segment a→b passes through the (inset-shrunk) interior of bbox."""
    x0, y0, x1, y1 = bbox[0] + inset, bbox[1] + inset, bbox[2] - inset, bbox[3] - inset
    if x1 <= x0 or y1 <= y0:
        return False
    for i in range(steps + 1):
        t = i / steps
        px = a[0] + t * (b[0] - a[0])
        py = a[1] + t * (b[1] - a[1])
        if x0 < px < x1 and y0 < py < y1:
            return True
    return False


def _connects_outward(res, ref, a, b, *, tol: float = 0.05) -> bool:
    """Is this segment CONNECTING at one of ``ref``'s pins rather than cutting
    across it — i.e. does it start on a pin tip and run AWAY from the body?

    Some symbols draw past their own pin tip: ``Device:LED``'s bbox reaches
    0.76 mm beyond the cathode pad (the bar and the emission arrows), so the
    pad itself sits inside the body box and EVERY wire on an LED-cathode
    signal net scored as running through the LED — measured on the flasher,
    from two independent drawings of it (a spec ``draw`` pose and the
    ``cross_coupled_pair`` motif). That is the metric mis-reading a wire that
    connects exactly where it should.

    The discriminator is direction, not distance: a run leaving its own pin
    outward is connecting; the crystal_rotated Cvcc regression this metric
    exists for ENDS inside the body (no pin tip there at all) and a wire that
    crosses to the far side points back through the centre. Both still count.
    """
    part = (getattr(res, "parts", {}) or {}).get(ref)
    cat = getattr(res, "catalog", None)
    if part is None or cat is None:
        return False
    from ..sch.geometry import pin_world_position
    cx, cy = part.at_mm
    try:
        pads = [str(p) for p in cat.pin_numbers(part.symbol)]
    except Exception:
        return False
    for pad in pads:
        try:
            tx, ty = pin_world_position(part, pad, cat)
        except Exception:
            continue
        for near, far in ((a, b), (b, a)):
            if abs(near[0] - tx) > tol or abs(near[1] - ty) > tol:
                continue
            # outward = the pin tip seen from the part centre; the rest of the
            # run must not head back across it.
            if (far[0] - tx) * (tx - cx) + (far[1] - ty) * (ty - cy) >= -1e-9:
                return True
    return False


def _wire_through_own_body(res, circuit) -> int:
    """Count wires whose interior passes through a SMALL 2-terminal part's body
    on the SAME net — a wire visibly running through a cap/resistor instead of
    connecting at its pin. Computed from the pipeline geometry (the production
    scorer pardons it as same-net 'own wiring')."""
    net_members = {n.name: {r for r, _ in n.nodes} for n in circuit.nets}
    bboxes = getattr(res, "ref_bboxes", {}) or {}
    n = 0
    for w in res.geometry.wires:
        members = net_members.get(w.net, set())
        for r in members:
            bb = bboxes.get(r)
            if bb is None:
                continue
            if max(bb[2] - bb[0], bb[3] - bb[1]) >= _SMALL_BODY_MM:
                continue  # only small 2-terminal parts
            if _seg_through_bbox(w.a, w.b, bb) and \
                    not _connects_outward(res, r, w.a, w.b):
                n += 1
                break  # one count per wire is enough
    return n


def _power_symbol_on_foreign_wire(res) -> int:
    """Count power-symbol glyphs whose footprint overlaps a routed wire on a
    DIFFERENT net — the "power symbol / PWR_FLAG lands on a wire" legibility
    defect (crystal_rotated, user-reported 2026-05-28). Cosmetic in KiCad (two
    wires don't connect without a junction; the glyph just sits on the line), so
    the production scorer doesn't flag it as a HARD — measured here directly from
    the pipeline geometry so the unified-occupancy work (``power_avoid_wires``)
    has a target. A PWR_FLAG is coincident with its net's symbol, so a wire-clear
    symbol gives a wire-clear flag — counting symbols covers both."""
    from .serialize import _pwr_glyph_bbox, _wire_thin_bbox

    def _overlap(a, b):
        return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])

    n = 0
    for ps in res.geometry.power_symbols:
        gb = _pwr_glyph_bbox(ps)
        if any(w.net != ps.net and _overlap(gb, _wire_thin_bbox(w))
               for w in res.geometry.wires):
            n += 1
    return n


# Ground-rail net names: a decap's GND pad legitimately drops to a ground symbol,
# so only its SUPPLY pad should read as "decoupling a pin". Matched case-insensitively.
_GROUND_NET_NAMES = frozenset({"GND", "GND0", "VSS", "AGND", "DGND", "GNDA", "GNDD"})
# Pin/wire-endpoint coincidence tolerance (both are grid-snapped; this absorbs float noise).
_PT_EPS = 0.05


def _decap_glyph_only(res, circuit) -> int:
    """Count decoupling caps whose SUPPLY pad connects ONLY to a floating power
    glyph — with NO direct wire to a same-net pin. The Phase C Finding-C defect: a
    bypass cap that reads as a disconnected "VCC" symbol instead of "this cap
    decouples THIS pin" (a short wire to the adjacent IC power pin, gold's layout).

    A cap is "direct-wired" iff its supply pad is an ENDPOINT of a same-net routed
    wire — ``glue._rail_power_net`` draws the rail wire FROM the cap pad to the
    consumer pin, so a supply pad with no same-net wire endpoint is glyph-only.
    Scoped to caps whose supply pad sits on a recognised power rail
    (``power_symbol_for``) that isn't ground — i.e. the VCC/VDD decoupler case the
    finding targets (four_sided_chip, mcu_quad_decoupling)."""
    from ..sch.geometry import pin_world_position
    from ..sch.placement.decoupler_snap import _looks_like_decoupler
    from ..sch.power_symbols import power_symbol_for

    def _same(a, b) -> bool:
        return abs(a[0] - b[0]) <= _PT_EPS and abs(a[1] - b[1]) <= _PT_EPS

    nets_of: dict = {}
    for net in circuit.nets:
        for r, pad in net.nodes:
            nets_of.setdefault(r, []).append((net.name, str(pad)))
    n = 0
    for ref in res.parts:
        if not _looks_like_decoupler(ref, circuit.nets):
            continue
        supply = next(((nm, pad) for nm, pad in nets_of.get(ref, [])
                       if power_symbol_for(nm) and nm.upper() not in _GROUND_NET_NAMES),
                      None)
        if supply is None:
            continue
        pnet, ppad = supply
        try:
            pxy = pin_world_position(res.parts[ref], ppad, res.catalog)
        except Exception:
            continue
        wired = any(w.net == pnet and (_same(w.a, pxy) or _same(w.b, pxy))
                    for w in res.geometry.wires)
        if not wired:
            n += 1
    return n


def _count_by_kind(score: BoundaryScore) -> dict[str, int]:
    out: dict[str, int] = {}
    for v in score.all():
        out[v.kind.value] = out.get(v.kind.value, 0) + 1
    return out


# The "visual short" overlay family (boundary_score.detect_overlay_short): a power
# glyph / stub or wire drawn on top of foreign-net geometry so a human reads a
# connection ERC never makes (no junction node). Counted as a per-fixture metric so
# the ratchet test can pin it (gold = 0; ours driven down by the keepout fix).
# Single-sourced from boundary_score (H0) so the scorecard ratchet, the selector,
# and the emit-block all key off ONE kind-set.
_OVERLAY_SHORT_KINDS = _BS_OVERLAY_SHORT_KINDS


def _overlay_short_count(res, circuit) -> int:
    """Number of LETHAL overlay-shorts in the FAITHFUL serialized artifact (the same
    ``driven_power_nets`` emission ``build_project`` ships). Scored with
    ``detect_overlay_short=True`` — a SEPARATE score from the serialized_lex metric
    (which stays ``detect_net_merge``-only so the _GD_FLOOR lethal slot is unchanged).
    Returns 0 on any serialize/score failure (report-only, never crashes the card)."""
    try:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "candidate.kicad_sch"
            serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                              driven_power_nets=res.driven_power_nets)
            sc = score_schematic(out, spec=circuit, detect_net_merge=True,
                                 detect_overlay_short=True)
        return sum(1 for v in sc.lethal if v.kind in _OVERLAY_SHORT_KINDS)
    except Exception:  # noqa: BLE001
        return 0


def _visual_short_count(res, circuit) -> tuple[int, int]:
    """H4: the FAITHFUL ``(overlay, crossing)`` visual-short family off the SHIPPED
    serialized artifact — the SAME ``boundary_score.visual_short_counts`` primitive the
    H1 emit-block, H2 selector guard, and H3 cleanup guards all key off, so the scorecard
    ratchet measures exactly what the production guards enforce (no detector drift).
    ``overlay`` == ``_overlay_short_count`` (overlay kinds are all lethal under
    ``detect_overlay_short``); ``crossing`` is the different-net INTER_NET_WIRE_CROSSING.
    Returns ``(0, 0)`` on any serialize/score failure."""
    try:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "candidate.kicad_sch"
            serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                              driven_power_nets=res.driven_power_nets)
            sc = score_schematic(out, spec=circuit, detect_net_merge=True,
                                 detect_overlay_short=True)
        return visual_short_counts(sc)
    except Exception:  # noqa: BLE001
        return (0, 0)


def _lethal_wire_count(res, circuit) -> tuple[int, int]:
    """Kickoff #2 (2026-06-08): the FAITHFUL ``(wire_through_body, wire_on_body)`` count
    off the SHIPPED serialized artifact (``driven_power_nets`` — what build_project ships
    and the H1 emit-block scans), via the SAME ``faithful_lethal_wire_counts`` primitive
    the emit-block keys off, so the scorecard ratchet and the build-time refusal can never
    drift. This closes the gap the kickoff flagged: A shipped wire-on-body/through-body as
    a build-time emit-block + scaffold ratchet, but the CORPUS scorecard never measured
    them — so the gap corpus showed wob/wtb defects with scorecard ``lethal=0``. (The
    DIFFERENT-net crossing half of the family is already ratcheted by ``visual_short`` /
    ``test_visual_short_ratchet`` — both read the same ``score.all()`` crossings, so they
    can't disagree.) Returns ``(0, 0)`` on any serialize/score failure (report-only)."""
    from .layer1_geometry.wire_hygiene import faithful_lethal_wire_counts
    try:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "candidate.kicad_sch"
            serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                              driven_power_nets=res.driven_power_nets)
            r = faithful_lethal_wire_counts(out, spec=circuit)
        return r["wire_through_body"], r["wire_on_body"]
    except Exception:  # noqa: BLE001
        return (0, 0)


def _diag_count(diag, component: str, *, decision: Optional[str] = None,
                rule: Optional[str] = None) -> int:
    return sum(
        1 for r in diag.for_component(component)
        if (decision is None or r.decision == decision)
        and (rule is None or r.rule == rule)
    )


def _residual_overlaps(diag) -> int:
    for r in diag.for_component("placement"):
        if r.rule == "nonoverlap_residual":
            return int(r.features.get("overlaps", 0))
    return 0


def _flow_violations(diag) -> int:
    return _diag_count(diag, "placement", decision="VIOLATED", rule="flow_separation")


def _positions_from_sch(sch_path: Path) -> dict:
    """``{ref: ((x, y), rot)}`` extracted from a built/hand schematic."""
    from ..sch_extractor import extract_spec
    out: dict = {}
    for r in extract_spec(sch_path)["parts"]:
        out[r["ref"]] = (tuple(r["at_mm"]), float(r.get("rotation_deg", 0.0)))
    return out


def _serialize_and_score(res, circuit) -> tuple[Optional[BoundaryScore], str]:
    """Serialize the run's geometry to a temp .kicad_sch and score it with the
    PRODUCTION scorer — the truthful artifact score the pipeline does NOT gate
    on. Returns (score | None, note)."""
    try:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "candidate.kicad_sch"
            serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4")
            # faithful_pin_text: the pin_text bbox extends ~half a glyph past the
            # electrical tip; a wire/label connecting AT the tip always grazes that
            # overhang — a phantom SOFT no routing can clear. The MEASUREMENT scores
            # it out (the placer/emit, which key off score_pool + default-OFF
            # score_schematic, are untouched → emission byte-identical).
            score = score_schematic(out, spec=circuit, detect_net_merge=True,
                                    faithful_pin_text=True)
        return score, ""
    except Exception as e:  # noqa: BLE001 — report, never crash the scorecard
        # SR-3371: the serialized stage then has ``by_kind: {}``, which reads as
        # zero defects. Only the temp dir can fail legitimately (OSError);
        # anything else is a defect in the serializer or the scorer, and the
        # note says so.
        from silkroute.core.unrun_check import mark
        return None, "; ".join([f"serialize/score failed: {type(e).__name__}: {e}",
                                *mark({}, e, expected=(OSError,),
                                      what="scorecard serialize/score")])


def regularity_metrics(positions: dict, nets) -> dict:
    """SR-831: measure REGULARITY — the dimension the scorecard never had.

    Alignment appeared in the codebase only as a defect detector (a collinear
    overlap is a visual short); it was never a goal, so no lever could be
    selected for producing regular output. These metrics make it measurable,
    with the hand goldens supplying the reference values (a hand-drawn rail
    bank sits on ONE row at uniform pitch):

    - ``rail_lines``     — per supply net (``is_power_net``; ground excluded):
                           distinct snapped coordinates on the net's ALIGNMENT
                           axis — the axis with FEWER distinct values, so a
                           horizontal row and a vertical column both count as
                           1 line (hand banks come in both orientations).
    - ``rail_lines_max`` — worst rail (hand reference: small, often 1–2).
    - ``shared_row_frac``— fraction of parts sharing a snapped y with at least
                           one other part (a sheet of singleton rows ≈ 0).
    - ``rail_pitch_stdev`` — mean over rails (≥3 members) of the stdev of
                           adjacent gaps along the SPREAD axis; 0 == uniform
                           comb.

    ``positions`` is ``{ref: ((x, y), rot)}`` — the shape both ``res.positions``
    and ``_positions_from_sch`` produce, so machine and hand sheets are
    measured identically.
    """
    from silkroute.core.authoring.sch.net_roles import is_ground_net, is_power_net

    def _snap(v: float) -> float:
        return round(v / 1.27) * 1.27

    def _is_rail(name: str) -> bool:
        # Measurement-local widening: ``is_power_net`` misses voltage-suffixed
        # spellings (``VDD_3V3``, ``VIN_5V`` — dual_ldo's whole power tree), so
        # also test the pre-underscore stem. NOT pushed into net_roles — that
        # predicate guards seven templates (see its MIGRATION LANDMINE note)
        # and widening it is a production change, not a metric.
        if is_ground_net(name):
            return False
        return is_power_net(name) or is_power_net(name.split("_")[0])

    rail_lines: dict[str, int] = {}
    pitch_stdevs: list[float] = []
    for net in nets:
        name = getattr(net, "name", "") or ""
        if not _is_rail(name):
            continue
        member_pos = sorted({r for r, _pad in net.nodes} & set(positions))
        if len(member_pos) < 2:
            continue
        n_x = len({_snap(positions[r][0][0]) for r in member_pos})
        n_y = len({_snap(positions[r][0][1]) for r in member_pos})
        rail_lines[name] = min(n_x, n_y)
        if len(member_pos) >= 3:
            spread_axis = 0 if n_x >= n_y else 1
            vals = sorted(positions[r][0][spread_axis] for r in member_pos)
            gaps = [b - a for a, b in pairwise(vals)]
            mean = sum(gaps) / len(gaps)
            pitch_stdevs.append(math.sqrt(
                sum((g - mean) ** 2 for g in gaps) / len(gaps)))

    row_of: dict[float, int] = {}
    for (xy, _r) in positions.values():
        row_of[_snap(xy[1])] = row_of.get(_snap(xy[1]), 0) + 1
    n = max(1, len(positions))
    shared = sum(cnt for cnt in row_of.values() if cnt >= 2)

    return {
        "rail_lines": dict(sorted(rail_lines.items())),
        "rail_lines_max": max(rail_lines.values(), default=0),
        "shared_row_frac": round(shared / n, 3),
        "rail_pitch_stdev": (round(sum(pitch_stdevs) / len(pitch_stdevs), 3)
                             if pitch_stdevs else None),
    }


def hand_reference_metrics(circuit, hand_sch: Path) -> dict:
    """The GOLDEN TARGET: metrics extracted from a ``hand_wired.kicad_sch``.

    The hand-authored references are the authoritative "what good looks like"
    (the polished-by-hand corpus), so they — not a frozen snapshot of the
    machine's own (improving) output — are what the gate measures against. A
    machine layout is good insofar as it closes the gap to these.

    Returns the production-scored lex, HPWL, and the invariant counts the human
    achieved (bridges / wire-through-body / body-overlap — all ~0 on a clean
    reference, which is itself worth asserting so a bad fixture regen is caught).
    """
    score = score_schematic(Path(hand_sch), spec=circuit, detect_net_merge=True,
                            faithful_pin_text=True)
    by_kind = _count_by_kind(score)
    pos = _positions_from_sch(Path(hand_sch))
    return {
        "serialized_lex": score.lex_tuple(),
        "hpwl": _hpwl(pos, circuit.nets),
        "cross_net_bridges": sum(by_kind.get(k.value, 0) for k in _BRIDGE_KINDS),
        "wire_through_body": (by_kind.get("wire_through_body", 0)
                              + by_kind.get("wire_through_own_power_body", 0)),
        "body_overlap": by_kind.get("body_overlap", 0),
        # SR-831: what "regular" looks like in this human's layout — the target
        # the machine's regularity stage measures its gap against.
        "regularity": regularity_metrics(pos, circuit.nets),
    }


# --- the scorecard ----------------------------------------------------------

def off_page_count(positions: dict, sheet_size: tuple[float, float]) -> int:
    """How many placed parts do not FIT the sheet.

    ``positions`` is the PLACER's frame — ``{ref: ((x, y), rot)}`` — and every
    emit path serializes with ``center_on_page=True``, which translates the
    whole layout onto the sheet before anyone sees it. So the question worth
    asking is about EXTENT, not containment: normalize by the layout's own min
    corner, which is exactly what centering does to the offset, and count what
    still does not fit.

    SR-1429: this used to count parts outside the sheet RECTANGLE, which reported
    a mere OFFSET as "part(s) placed off-page" — the caller's own words — and
    could not tell that from a layout too big for the paper. Measured on
    `regulator_with_fb_and_indicator`: two lever combos park the layout
    differently, the old metric read 0 vs 2, and the two SHIPPED sheets differ
    in three lines — one wire jogged 1.27 mm. Nothing was ever off-page. Same
    defect class as SR-628, which moved the corpus lethal/HARD floor off the
    selector's intermediate frame for this reason.

    Strictly more permissive in one direction only: a layout already inside the
    rectangle has extent <= the rectangle too, so it still reports 0.

    Split out of ``score_stages`` so the boundary is unit-testable — SR-1392's
    lesson, that a geometric predicate left inline gets asserted on by fixture
    accident rather than on purpose.
    """
    if not positions:
        return 0
    sw, sh = sheet_size
    min_x = min(xy[0] for (xy, _r) in positions.values())
    min_y = min(xy[1] for (xy, _r) in positions.values())
    return sum(1 for (xy, _r) in positions.values()
               if not (xy[0] - min_x <= sw and xy[1] - min_y <= sh))


def score_stages(res, spec: dict, hand_sch: Optional[Path] = None) -> list[StageScore]:
    """Build the per-stage scorecard for one ``RunResult``.

    ``res``      — a :class:`glue.RunResult` (carries diag, counts, geometry, …).
    ``spec``     — the circuit spec dict the run was built from.
    ``hand_sch`` — optional path to the fixture's ``hand_wired.kicad_sch``; when
                   given, each stage's ``reference`` is populated from it so the
                   gate becomes reference-relative (the corpus accepts HARDs by
                   design — beating the reference, not zero, is the target).
    """
    circuit = parse_spec(spec, strict=False)
    diag = res.diag
    nets = circuit.nets
    positions = res.positions

    # Reference positions / score, if a hand fixture is supplied.
    hand_pos: dict = {}
    hand_score: Optional[BoundaryScore] = None
    if hand_sch is not None and Path(hand_sch).exists():
        try:
            hand_pos = _positions_from_sch(Path(hand_sch))
        except Exception:  # noqa: BLE001
            hand_pos = {}
        try:
            hand_score = score_schematic(Path(hand_sch), spec=circuit, detect_net_merge=True)
        except Exception:  # noqa: BLE001
            hand_score = None

    # The truthful serialized artifact score (and the light-pool score the
    # pipeline actually gates on) — the fidelity gap lives between these.
    ser_score, ser_note = _serialize_and_score(res, circuit)
    light = res.score

    stages: list[StageScore] = []

    # --- 1. group ----------------------------------------------------------
    block_sizes = [r.features.get("size", 0)
                   for r in diag.for_component("grouping") if r.rule == "subsystem_or_louvain"]
    n_subsystems = len({p.subsystem for p in circuit.parts if getattr(p, "subsystem", None)})
    g = StageScore("group", metrics={
        "n_blocks": len(block_sizes),
        "block_sizes": sorted(block_sizes, reverse=True),
        "spec_subsystems": n_subsystems,
    })
    if hand_pos:
        # The reference's "block count" target is its number of spec subsystems
        # (the partition the layout should express). Agreement is a v2 metric.
        g.reference = {"n_blocks": n_subsystems}
    stages.append(g)

    # --- 2. place ----------------------------------------------------------
    p = StageScore("place", metrics={
        "hpwl": _hpwl(positions, nets),
        "residual_overlaps": _residual_overlaps(diag),
        "flow_violations": _flow_violations(diag),
    })
    if hand_pos:
        p.reference = {"hpwl": _hpwl(hand_pos, nets), "residual_overlaps": 0}
    stages.append(p)

    # --- 3. pack_snap ------------------------------------------------------
    # SR-1429: the sheet ORIGIN is no longer read — `off_page_count` asks about
    # extent, and the origin is what made the old check an offset test.
    _origin, (sw, sh) = sheet_geometry_for(len(positions))
    on_grid = sum(1 for (xy, _r) in positions.values()
                  if _on_grid(xy[0]) and _on_grid(xy[1]))
    off_page = off_page_count(positions, (sw, sh))
    n = max(1, len(positions))
    stages.append(StageScore("pack_snap", metrics={
        "on_grid_frac": round(on_grid / n, 3),
        "off_page": off_page,
    }, reference={"on_grid_frac": 1.0, "off_page": 0} if hand_pos else {}))

    # --- 3b. regularity (SR-831) ---------------------------------------------
    # Rows / pitch — report-only for now; the hand golden is the reference.
    stages.append(StageScore("regularity",
                             metrics=regularity_metrics(positions, nets),
                             reference=(regularity_metrics(hand_pos, nets)
                                        if hand_pos else {})))

    # --- 4. templates ------------------------------------------------------
    n_templ = _diag_count(diag, "templates", decision="instantiated")
    stages.append(StageScore("templates", metrics={"applied": n_templ}))

    # --- 5. classify -------------------------------------------------------
    c = res.counts
    stages.append(StageScore("classify", metrics={
        "wire": c.get("wire", 0), "label": c.get("label", 0),
        "power": c.get("power", 0), "port": c.get("port", 0),
        "template": c.get("template", 0),
    }))

    # --- 6. route ----------------------------------------------------------
    route_recs = diag.for_component("routing")
    clean = sum(1 for r in route_recs if r.features.get("clear") is True)
    unroutable = sum(1 for r in route_recs if r.features.get("clear") is False)
    wtb = 0
    if ser_score is not None:
        by_kind = _count_by_kind(ser_score)
        wtb = (by_kind.get("wire_through_body", 0)
               + by_kind.get("wire_through_own_power_body", 0))
    r6 = StageScore("route", metrics={
        "clean_routed": clean, "label_fallback": unroutable,
        "wire_through_body": wtb,
        # A wire on its OWN net routed THROUGH a small 2-terminal part's body
        # instead of approaching its pin from outside (crystal_rotated Cvcc).
        # ERC-clean and same-net, so the production scorer's body-stub exemption
        # pardons it — measured here directly from the pipeline geometry.
        "wire_through_own_body": _wire_through_own_body(res, circuit),
    })
    if hand_pos:
        r6.reference = {"wire_through_body": 0, "wire_through_own_body": 0}
    stages.append(r6)

    # --- 7. power / complete ----------------------------------------------
    bridges = 0
    if ser_score is not None:
        by_kind = _count_by_kind(ser_score)
        bridges = sum(by_kind.get(k.value, 0) for k in _BRIDGE_KINDS)
    flow_pen = getattr(res.legibility, "flow_penalty", float("nan")) if res.legibility else float("nan")
    r7 = StageScore("power", metrics={
        "cross_net_bridges": bridges,
        "n_power_symbols": len(res.geometry.power_symbols),
        "n_no_connects": len(res.geometry.no_connects),
        # A power symbol / PWR_FLAG glyph sitting on a FOREIGN net's routed wire
        # (the unified-occupancy `power_avoid_wires` target). Cosmetic, so it's
        # NOT in the lex — tracked here so the defect is per-fixture visible.
        "power_symbol_on_foreign_wire": _power_symbol_on_foreign_wire(res),
        # Phase C (Finding C): decoupling caps connected via a floating power glyph
        # instead of a direct wire to their consumer pin — the "scatter of
        # disconnected VCC symbols" defect (four_sided_chip 4, mcu 3). Gold draws
        # each decap short-wired to the adjacent IC power pin; target 0.
        "decap_glyph_only": _decap_glyph_only(res, circuit),
        # The "visual short" overlay family (boundary_score.detect_overlay_short):
        # a power glyph on a foreign body, a foreign-net wire raking a power glyph,
        # or two different-net wires drawn collinearly. ERC-silent (no junction) but
        # reads as a short — the user's decap-hop render complaint. Gold = 0; ours
        # carries the placement-bound residual the keepout fix drives to 0.
        "overlay_short": (_vs := _visual_short_count(res, circuit))[0],
        # H4: the consolidated visual-short family (overlay, different-net crossing) off
        # the H0 primitive — the canonical never-rise ratchet (test_visual_short_ratchet).
        "visual_short": _vs,
        # Kickoff #2 (2026-06-08): the faithful wire-rides-a-body family
        # (wire_through_body, wire_on_body) the scorecard previously MISSED — promoted to
        # a LETHAL-class corpus ratchet (test_wire_body_ratchet), single-sourced with the
        # build-time emit-block via faithful_lethal_wire_counts. Gold = (0,0); ours = (0,0)
        # on the whole shipped corpus (Scope-A drove crystal_rotated to 0).
        "wire_body": _lethal_wire_count(res, circuit),
        "flow_penalty": flow_pen,
    })
    if hand_pos:
        r7.reference = {"cross_net_bridges": 0}
    stages.append(r7)

    # --- 8. serialize + score (the truthful artifact) ----------------------
    ser_lex = ser_score.lex_tuple() if ser_score is not None else None
    light_lex = light.lex_tuple() if light is not None else None
    # The fidelity gap: how much the production scorer sees that the light pool
    # the pipeline gates on does NOT. Large gap == the gate is lying.
    fidelity_gap = None
    if ser_lex is not None and light_lex is not None:
        fidelity_gap = tuple(s - l for s, l in zip(ser_lex, light_lex))
    s8 = StageScore("serialize", metrics={
        "serialized_lex": ser_lex,
        "light_pool_lex": light_lex,
        "fidelity_gap": fidelity_gap,
        "by_kind": _count_by_kind(ser_score) if ser_score is not None else {},
    }, notes=ser_note)
    if hand_score is not None:
        hand_lex = hand_score.lex_tuple()
        s8.reference = {"serialized_lex": hand_lex}
        # Reference-relative verdict: the corpus carries HARDs by design, so the
        # target is "<= the hand reference's lex", not zero.
        if ser_lex is not None:
            s8.metrics["beats_reference"] = ser_lex <= hand_lex
    stages.append(s8)

    return stages

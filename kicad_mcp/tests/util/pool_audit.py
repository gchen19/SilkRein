"""Count obstacle-pair overlaps in an ObstaclePool, grouped by Kind pair.

The single audit metric every ``test_audit_<concern>.py`` module asserts
against. Returns a dict keyed by sorted ``(Kind, Kind)`` so tests can
write ``overlaps[(Kind.BODY, Kind.WIRE_SEGMENT)] == 0`` regardless of
which obstacle was registered first.

See ``design/phase_4_toy_test_fixtures_scope.md`` for context.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.geometry import bbox_overlap
from kicad_mcp.authoring.sch.obstacle_pool import Kind, ObstaclePool


def count_overlaps_by_pair(
    pool: ObstaclePool,
    *,
    margin_mm: float = 0.01,
) -> Counter[tuple[Kind, Kind]]:
    """Pairwise scan; count overlapping pairs grouped by sorted Kind pair.

    Same-kind pairs (e.g. ``WIRE_SEGMENT × WIRE_SEGMENT``) are counted
    too — useful for catching trace crossings. The Kind pair is sorted
    by enum-value string so the key is order-independent.
    """
    counts: Counter[tuple[Kind, Kind]] = Counter()
    obs = list(pool.iter_obstacles())
    for i, a in enumerate(obs):
        for b in obs[i + 1:]:
            if bbox_overlap(a.bbox, b.bbox, margin=margin_mm):
                key = tuple(sorted((a.kind, b.kind), key=lambda k: k.value))
                counts[key] += 1
    return counts


def format_overlap_report(counts: Counter[tuple[Kind, Kind]]) -> str:
    """Render a deterministic table for assertion failure messages."""
    if not counts:
        return "(no overlaps)"
    lines = [f"{a.value:>16} × {b.value:<16} : {n}"
             for (a, b), n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]
    return "\n".join(lines)


def _power_symbol_net_at(
    pool: ObstaclePool, coord: tuple[float, float], *, tol: float = 0.1,
) -> str | None:
    """If a power_symbol's anchor coincides with ``coord``, return its
    ``net_name``; otherwise None. Used to detect same-net wire-power-pin
    crossings (which KiCad bonds correctly via connect-by-name — not a
    real short)."""
    import math
    for ps in pool.iter_kind(Kind.POWER_SYMBOL):
        if math.hypot(ps.anchor[0] - coord[0], ps.anchor[1] - coord[1]) < tol:
            return ps.name
    return None


def count_wire_interior_through_pin_tips(
    pool: ObstaclePool,
    *,
    endpoint_tol_mm: float = 0.1,
) -> list[tuple[str, str, tuple[float, float], tuple[float, float]]]:
    """Return wires whose INTERIOR (strictly between endpoints) passes
    through a pin tip — each is an unintended electrical bond under
    KiCad's connect-by-coord rule.

    Different from a generic ``pin_text × wire_segment`` bbox overlap
    (which is too noisy — legitimate wire endpoints terminate at pin
    tips and graze the pin_text bbox edge). This helper only counts
    wires that PASS THROUGH a pin tip while neither endpoint coincides
    with it.

    Same-net crossings are skipped: when both the wire's endpoint AND
    the crossed pin tip resolve to power-symbol anchors of the same
    net, KiCad's connect-by-name + connect-by-coord agree and there's
    no electrical mismatch. The audit only flags cross-net crossings
    (e.g. a +3V3 wire interior passing through a GND rail anchor).

    Returns a list of ``(wire_uuid, pin_name, wire_a, wire_b)`` tuples
    suitable for inclusion in an audit-failure message. Empty list ⇒
    no violations.

    Requires :data:`Kind.PIN_TIP` obstacles to be registered in the
    pool (populated by :mod:`obstacle_pool_parser` for every pin).
    Caller decides the policy (fail if non-empty, count, etc.).
    """
    import math

    def _seg_passes_through(
        a: tuple[float, float], b: tuple[float, float],
        p: tuple[float, float], *, tol: float,
    ) -> bool:
        # Endpoint check first — reject if p coincides with a or b.
        if math.hypot(p[0] - a[0], p[1] - a[1]) < tol:
            return False
        if math.hypot(p[0] - b[0], p[1] - b[1]) < tol:
            return False
        # Axis-aligned segments only (KiCad schematics are Manhattan).
        if abs(a[0] - b[0]) < tol:
            # Vertical segment at x ≈ a[0]: p must share x, sit in y range.
            if abs(p[0] - a[0]) > tol:
                return False
            lo, hi = (a[1], b[1]) if a[1] < b[1] else (b[1], a[1])
            return lo + tol < p[1] < hi - tol
        if abs(a[1] - b[1]) < tol:
            # Horizontal segment at y ≈ a[1]: p must share y, sit in x range.
            if abs(p[1] - a[1]) > tol:
                return False
            lo, hi = (a[0], b[0]) if a[0] < b[0] else (b[0], a[0])
            return lo + tol < p[0] < hi - tol
        # Non-axis-aligned segments: rare in our emitter (only L-detour
        # corners produce them, never long stretches). Skip — bbox-
        # based check would already catch nothing useful here.
        return False

    pin_tips = list(pool.iter_kind(Kind.PIN_TIP))
    wires = list(pool.iter_kind(Kind.WIRE_SEGMENT))
    out: list[tuple[str, str, tuple[float, float], tuple[float, float]]] = []
    for wire in wires:
        # Wire bbox is a thin rectangle along the segment; recover the
        # endpoints from the bbox corners. The factory adds ~0.05 mm
        # thickness padding for 1D segments so an axis-aligned wire has
        # bbox width ≈ 0.1 mm (vertical) or height ≈ 0.1 mm (horizontal).
        x0, y0, x1, y1 = wire.bbox
        w = x1 - x0
        h = y1 - y0
        if w < 0.2 and h >= 0.2:
            xm = (x0 + x1) / 2
            a, b = (xm, y0), (xm, y1)
        elif h < 0.2 and w >= 0.2:
            ym = (y0 + y1) / 2
            a, b = (x0, ym), (x1, ym)
        else:
            # Either a point-like wire (both axes tiny) or a diagonal —
            # outside scope of this audit.
            continue
        # Pre-compute the wire's endpoint nets (if any). A wire that
        # terminates at a power_symbol anchor carries that symbol's
        # net by KiCad's connect-by-coord rule.
        wire_a_net = _power_symbol_net_at(pool, a)
        wire_b_net = _power_symbol_net_at(pool, b)
        wire_nets = {n for n in (wire_a_net, wire_b_net) if n is not None}
        for tip in pin_tips:
            if not _seg_passes_through(a, b, tip.anchor, tol=endpoint_tol_mm):
                continue
            # Skip same-net crossings — KiCad bonds them correctly,
            # not a real short. Same-net check: the crossed pin must
            # be a power_symbol pin AND its net must match one of the
            # wire's endpoint-net resolutions.
            tip_net = _power_symbol_net_at(pool, tip.anchor)
            if tip_net is not None and tip_net in wire_nets:
                continue
            out.append((wire.uuid, tip.name, a, b))
    return out


def measure_total_wire_length_mm(pool: ObstaclePool) -> float:
    """Sum of every WIRE_SEGMENT's length, in mm.

    Used by Suite D (placement optimization) — the optimizer's whole
    point is to drag total wire length down toward the layout's
    Steiner-tree floor, and Suite D asserts each fixture stays below
    a documented ceiling. Wire endpoints recovered from the bbox the
    same way :func:`count_wire_through_power_symbol_bodies` does it:
    the factory pads 1D segments to ~0.1 mm thickness, so the longer
    axis of the bbox is the segment length.
    """
    total = 0.0
    for wire in pool.iter_kind(Kind.WIRE_SEGMENT):
        x0, y0, x1, y1 = wire.bbox
        w = x1 - x0
        h = y1 - y0
        # Thin-wire convention: the longer axis is the segment length.
        # Point-like or diagonal wires (both axes large or both tiny)
        # don't contribute — emitter is Manhattan-only and degenerate
        # zero-length wires are skipped upstream.
        if w < 0.2 and h >= 0.2:
            total += h
        elif h < 0.2 and w >= 0.2:
            total += w
    return total


def count_wire_through_power_symbol_bodies(
    pool: ObstaclePool,
    *,
    endpoint_tol_mm: float = 0.1,
    interior_margin_mm: float = 0.3,
) -> list[tuple[str, str, tuple[float, float], tuple[float, float]]]:
    """Return wires that pass through a power_symbol's body bbox.

    Distinct from :func:`count_wire_interior_through_pin_tips`: the bug
    here isn't a wire passing through a foreign pin coord, but a wire
    terminating at a power_symbol's OWN anchor whose body extends BACK
    along the wire (instead of perpendicular to it). Visually the
    trace appears to bisect the power-symbol glyph.

    Surfaced when the annotation resolver swapped a rail symbol's
    rotation from 0 (body perpendicular to horizontal wire) to 90
    (body parallel) to escape an unrelated collision — the resolver
    has no wire-orientation context. Phase 4g-followup locked rail
    rotations; this audit codifies the invariant so the next
    regression is caught at test time, not eyeball time.

    Predicate: the wire shares an endpoint with a power_symbol's
    anchor AND extends INTO the body's bbox (rather than away from
    it). Shrink the wire by ``interior_margin_mm`` at the anchor end
    so a wire merely touching the body's edge isn't flagged; then
    test whether the shrunk segment intersects the body bbox.

    Returns ``(wire_uuid, power_symbol_net, wire_a, wire_b)`` tuples
    suitable for inclusion in audit failure messages. Empty list ⇒
    no violations.
    """
    import math

    def _segment_intersects_bbox(
        a: tuple[float, float], b: tuple[float, float],
        bbox: tuple[float, float, float, float],
    ) -> bool:
        """Axis-aligned segment vs axis-aligned bbox intersection.

        Our wires are Manhattan, so a/b differ on at most one axis.
        Reduces to a simple range-overlap check.
        """
        bx0, by0, bx1, by1 = bbox
        # Horizontal segment (same y).
        if abs(a[1] - b[1]) < 1e-6:
            y = a[1]
            if not (by0 < y < by1):
                return False
            lo, hi = (a[0], b[0]) if a[0] < b[0] else (b[0], a[0])
            return hi > bx0 and lo < bx1
        # Vertical segment (same x).
        if abs(a[0] - b[0]) < 1e-6:
            x = a[0]
            if not (bx0 < x < bx1):
                return False
            lo, hi = (a[1], b[1]) if a[1] < b[1] else (b[1], a[1])
            return hi > by0 and lo < by1
        # Diagonal — outside scope; emitter is Manhattan-only.
        return False

    wires = list(pool.iter_kind(Kind.WIRE_SEGMENT))
    power_symbols = list(pool.iter_kind(Kind.POWER_SYMBOL))
    out: list[tuple[str, str, tuple[float, float], tuple[float, float]]] = []
    for wire in wires:
        x0, y0, x1, y1 = wire.bbox
        w = x1 - x0
        h = y1 - y0
        if w < 0.2 and h >= 0.2:
            xm = (x0 + x1) / 2
            a, b = (xm, y0), (xm, y1)
        elif h < 0.2 and w >= 0.2:
            ym = (y0 + y1) / 2
            a, b = (x0, ym), (x1, ym)
        else:
            continue
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        if length <= 2 * interior_margin_mm:
            continue
        for ps in power_symbols:
            # Anchor must be at one endpoint of the wire (wire-pass-
            # through-foreign-anchor is the pin-tip audit's job).
            a_at_anchor = math.hypot(
                a[0] - ps.anchor[0], a[1] - ps.anchor[1]) < endpoint_tol_mm
            b_at_anchor = math.hypot(
                b[0] - ps.anchor[0], b[1] - ps.anchor[1]) < endpoint_tol_mm
            if not (a_at_anchor or b_at_anchor):
                continue
            # Shrink the wire at the anchor end by interior_margin_mm
            # so a wire that just grazes the body's edge (legit
            # connection touching the anchor's bbox corner) isn't
            # flagged. The bug is about the BODY lying along the
            # wire INTERIOR, not the anchor-edge touch.
            anchor = ps.anchor
            other = b if a_at_anchor else a
            length = math.hypot(other[0] - anchor[0], other[1] - anchor[1])
            if length <= interior_margin_mm:
                continue
            ux = (other[0] - anchor[0]) / length
            uy = (other[1] - anchor[1]) / length
            shrunk_anchor = (anchor[0] + ux * interior_margin_mm,
                             anchor[1] + uy * interior_margin_mm)
            if _segment_intersects_bbox(shrunk_anchor, other, ps.bbox):
                out.append((wire.uuid, ps.name, a, b))
                break  # one violation per wire is enough for reporting
    return out


# ERC violation types that the audit treats as HARD failures.
# ``isolated_pin_label`` is omitted because it's structural for
# external-interface pins in 1-pin label fixtures (the canonical
# Suite B pattern). Anything left in this set indicates broken
# emit topology (a wire that doesn't reach its target, a label
# placed at the wrong coord, a power_symbol with a dangling pin).
_HARD_ERC_TYPES: set[str] = {
    "pin_not_connected",
    "label_dangling",
    "hier_label_unconnected",
    "unconnected_wire_endpoint",
    "global_label_dangling",
    "different_nets_in_same_label",
    "power_pin_not_driven",
    "duplicate_sheet_names",
    "endpoint_off_grid",
    "lib_symbol_issues",
    "lib_footprint_issues",
}


def count_hard_erc_violations(sch_path: Path) -> list[tuple[str, str]]:
    """Run ``kicad-cli sch erc`` and return ``(type, description)``
    tuples for HARD violations only.

    The audit suite's bbox-overlap metrics catch GEOMETRIC bugs
    (wires through bodies, labels stacked on labels) but miss
    TOPOLOGY bugs (a wire that visually ends at a pin coord but
    is actually 0.01 mm off — or worse, the wire endpoint is at
    the right coord but the label that's supposed to bridge two
    halves of a net was placed at a different coord). ERC is the
    canonical check for the latter; this helper makes it easy to
    plug into the audit pipeline.

    Returns ``[]`` if kicad-cli isn't available — same skip-on-
    absent posture the rendering helpers use.
    """
    if shutil.which("kicad-cli") is None:
        return []
    out_path = sch_path.with_suffix(".erc.txt")
    try:
        subprocess.run(
            ["kicad-cli", "sch", "erc", str(sch_path),
             "-o", str(out_path), "--severity-all"],
            capture_output=True, text=True, check=False, timeout=30,
        )
    except subprocess.TimeoutExpired:
        return [("erc_timeout", f"kicad-cli sch erc timed out on {sch_path.name}")]
    if not out_path.exists():
        return []
    report = out_path.read_text()
    # Parse blocks of the form:
    #   [violation_type]: Description
    #       ; severity
    #       @(x mm, y mm): Symbol/Label …
    violations: list[tuple[str, str]] = []
    for match in re.finditer(
        r"\[(?P<type>[a-z_]+)\]:\s*(?P<desc>[^\n]+)\n"
        r"\s*;\s*error\b[^\n]*\n"
        r"(?P<loc>\s*@[^\n]+)",
        report,
    ):
        vtype = match.group("type")
        if vtype not in _HARD_ERC_TYPES:
            continue
        loc = match.group("loc").strip()
        violations.append((vtype, f"{match.group('desc')} {loc}"))
    return violations


def assert_bars_are_answerable(
    pool: ObstaclePool,
    *,
    require_any,
    fixture: str,
) -> None:
    """SR-1410: refuse to let an overlap-bar assertion pass on a pool that cannot
    contain the things the suite is about.

    A bars check is ``actual = overlaps.get(pair, 0)`` then ``actual > target``
    — on a pool with none of the relevant kinds every bar reads 0 and the test
    passes having examined nothing. Two live instances when this was written:

    * ``density_grid_4x4_clustered`` auto-splits into four sub-sheets
      (``[auto-split] sheet '_flat' -> [sheet_p1..p4]``) and
      :func:`tests.util.fixture_pool.build_and_pool` reads only the TOP sheet,
      so its pool is entirely empty — 0 wires, 0 bodies, 0 labels.
    * ``mcu_dense_left_bus`` emits **zero** labels, global labels and power
      symbols (its sibling ``mcu_left_side_bus`` emits 8 labels), so every
      annotation bar in the label-placement audit was vacuous — while the same
      build warned "annotation-dedup: 8 item(s) still overlap … label
      'MCU_GPIO1' (x2)" and reported 7 body-overlap pairs.

    ⚠ ``require_any`` is passed by the CALLER and must name what that suite is
    about — it is deliberately NOT derived from the bars. Deriving it is too
    weak: the bars include ``(BODY, WIRE_SEGMENT)``, and ``mcu_dense_left_bus``
    has 9 bodies, so a bars-derived check sees "a barred kind is present" and
    lets the label-less fixture through. That is precisely the bug, so the
    requirement has to be the suite's subject, not its coverage.

    Sized against the corpus so it cannot fail an honest fixture:
    ``power_symbol_dense`` has 0 labels but 10 power symbols, and
    ``bus_with_clearance`` has none of the three annotation kinds but 20 wires
    and 3 bodies — which is why the label suite requires an ANNOTATION kind and
    the trace suite requires geometry.

    ⚠ This does not assert the bars are met; the caller still does that. It
    asserts the question was asked of something. A fixture that legitimately
    has none of its suite's subject belongs out of the parametrization, not
    silenced here.
    """
    present = Counter(o.kind for o in pool.iter_obstacles())
    if not present:
        pytest.fail(
            f"{fixture}: the obstacle pool is EMPTY — every bar would read 0 "
            f"and this test would pass having measured nothing (SR-1410). A "
            f"sheet that auto-splits puts its content in sub-sheets that "
            f"build_and_pool does not read."
        )
    if not (set(require_any) & set(present)):
        pytest.fail(
            f"{fixture}: the pool contains none of "
            f"{sorted(k.value for k in require_any)} — the kinds this suite is "
            f"about — so its bars read 0 vacuously (SR-1410). Pool holds: "
            f"{ {k.value: n for k, n in present.items()} }"
        )

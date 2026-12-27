"""P0 — the placement↔routing feedback loop (the structural unlock).

Stages 3 (placement) and 4 (routing) have been a pipeline a human chains by
hand: ``diagnose_routability`` could *score* a placement's routability but
nothing turned "net SDA is boxed by U3" into a placement delta. This module
closes that seam.

:func:`refine_pcb_by_routability` takes an *emitted* ``.kicad_pcb`` (the real
board the router will see — recipe keepouts/copper included), asks KRT's
read-only diagnostic probe which nets are **placement-bound** (boxed by static
obstacles, not congestion — the actionable subset), nudges the offending parts
to open a channel, re-probes, and keeps a move **iff the real probe says it
helped**. The acceptance signal is the router itself — there is no proxy to game
(cf. the proxy-trust misses documented in the sch_gd work). KRT's probe is
deterministic, so the loop's accept gate and its tests are reproducible.

Why file-level (move footprints in the emitted pcb) rather than re-place +
re-emit: the placement-bound signal comes from the recipe's stamped copper /
keepouts, which a bare ``build_pcb`` re-emit does NOT reproduce (measured: the
genuine bq25622 shows 2 placement-bound nets in the build_project pcb but 0 when
re-emitted bare). The loop must diagnose the exact board that will be routed.

Cost model: each trial is one in-place footprint edit (text) + one KRT probe
(~1-2 s). Bounded by ``max_iters``; stops early at a local optimum (no single
move improves the probe) or when zero placement-bound nets remain.
"""

from __future__ import annotations

import re
import tempfile
import time as _time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Optional

from silkrein.core.authoring.board_record import write_text
from silkrein.core.drc import carry_project
from silkrein.core.drc_delta import match_violations
from silkrein.core.keepout_zone_flags import shut_during
from silkrein.route.autorouter.routability import KiCadRoutingToolsBackend, diagnose_routability

from ..pcb_writer import CircuitSpec, PartSpec
from ..recipes.ground_truth_runner import parse_pcb
from . import footprint_geom as geom
from .board_net_names import followed_names

# Probe geometry. The grid is the router's routing resolution (not a fab rule) —
# pinned for a deterministic, stable accept gate. Clearance + track are the
# geometry the autorouter will actually route with, so they MUST track the
# board's own design rules: a board that ships economy rules (e.g. track 0.3 /
# clearance 0.25) is congestion-bound at those rules but probes clean at the old
# fixed-fine 0.15/0.2 — the loop then no-ops on a whole class of boards it was
# meant to help (the gap documented in mcu_decoupling_congestion). These fixed
# values are the fallback when the spec carries no ``board`` (≡ generic_2layer
# defaults, so the genuine bq25622 probe is unchanged).
_PROBE_GRID_MM = 0.05
_PROBE_CLEARANCE_MM = 0.15
_PROBE_TRACK_MM = 0.2


@dataclass(frozen=True)
class _ProbeRules:
    """The geometry the KRT probe routes with: grid resolution + the board's
    actual default clearance/track. Resolved from the spec's ``board`` so the
    probe sees the rules the real fab/autorouter will use."""
    grid_mm: float = _PROBE_GRID_MM
    clearance_mm: float = _PROBE_CLEARANCE_MM
    track_mm: float = _PROBE_TRACK_MM
    #: the board the probed text came from: its rules say which keep-outs KRT gets shut
    rules_from: Path | None = None


def _resolve_probe_rules(circuit: CircuitSpec) -> _ProbeRules:
    """Probe clearance/track from the circuit's board design rules (the geometry
    the autorouter routes with); fall back to the pinned fine defaults when the
    spec carries no ``board`` (byte-identical for board-less specs). The grid
    stays pinned — it's routing resolution, not a manufacturability rule."""
    board = getattr(circuit, "board", None)
    if board is None:
        return _ProbeRules()
    from silkrein.core.authoring.board_spec import resolve_design_rules
    dr = resolve_design_rules(board)
    return _ProbeRules(
        grid_mm=_PROBE_GRID_MM,
        clearance_mm=dr.default_clearance_mm or _PROBE_CLEARANCE_MM,
        track_mm=dr.default_track_width_mm or _PROBE_TRACK_MM,
    )

# DRC types the build deliberately suppresses as cosmetic (project_writer ships
# rule_severities for these), plus the unrouted-board noise (dangling vias/the
# ratsnest) that a placement move can't be blamed for. The hard-DRC guard counts
# only what's left — a real clearance/overlap/short a move must not introduce.
_DRC_IGNORE = frozenset({
    "silk_over_copper", "lib_footprint_issues", "silk_overlap",
    "via_dangling", "track_dangling",
})

# A part with at least this many pads is a placement anchor (IC) and is never
# moved — the loop opens channels by relocating the small parts around it.
_ANCHOR_PAD_COUNT = 8

# Fallback clamp margin (mm) beyond the part envelope when no Edge.Cuts is found.
_ENVELOPE_MARGIN_MM = 2.0


@dataclass
class _Probe:
    n_placement_bound: int
    unconnected_pads: int
    placement_bound: list[str]
    raw: dict
    # SR-1584: did KRT actually produce a census for this candidate? A probe that
    # started and then died (timeout, no ``JSON_SUMMARY``, missing board) comes
    # back from ``diagnose_routability`` as ``{"ok": False, "available": True,
    # "reason": ...}`` with no ``summary`` and no ``placement_bound`` key, and
    # the ``.get(..., 0)`` defaults below then read it as ZERO boxed nets and
    # ZERO unconnected pads — which is ``key == (0, 0)``, the global minimum of
    # a lower-is-better comparison. The best score this loop can award would go
    # to the one candidate nothing is known about.
    measured: bool = True

    @property
    def key(self) -> tuple[float, float]:
        # Lexicographic, lower is better: drive placement-bound nets to zero
        # first, then claw back any remaining unconnected pads.
        #
        # An UNMEASURED probe sorts strictly worse than every measured one
        # (SR-1584). The module's contract is "the acceptance signal is the router
        # itself — there is no proxy to game", and a census-less probe is
        # precisely a proxy with a perfect score: it would be accepted, its move
        # committed to ``<stem>.route_refined.kicad_pcb``, and the board mutated
        # on the strength of no measurement at all.
        if not self.measured:
            return (float("inf"), float("inf"))
        # ints on the measured path: ``before``/``after`` are serialized
        # straight out of this tuple, and an unmeasured probe never becomes
        # ``best`` (the baseline guard returns, a trial loses every compare),
        # so the infinities never reach a result dict.
        return (self.n_placement_bound, self.unconnected_pads)


@dataclass
class RouteFeedbackResult:
    accepted: bool
    iterations: int
    moves: list[dict] = field(default_factory=list)        # accepted moves only
    drc_rejected: int = 0                                  # moves vetoed by DRC guard
    drc_unchecked: int = 0                                 # not taken: KiCad gave no report
    before: Optional[tuple[int, int]] = None
    after: Optional[tuple[int, int]] = None
    placement_bound_before: list[str] = field(default_factory=list)
    placement_bound_after: list[str] = field(default_factory=list)
    positions: dict[str, tuple[float, float]] = field(default_factory=dict)
    out_pcb: Optional[str] = None
    available: bool = True
    reason: Optional[str] = None
    probe_rules: Optional[dict] = None    # {grid_mm, clearance_mm, track_mm}
    # SR-1044 — an agent must be able to tell a no-op from a timeout. ``rounds``
    # counts the OUTER hill-climb rounds (one accepted move each); ``iterations``
    # counts probes. ``stopped_because`` is one of:
    #   converged     — zero placement-bound nets left (the win)
    #   local_optimum — a full round found no improving move (the honest no-op)
    #   drc_unchecked — moves improved the probe, but KiCad could not check them, or
    #                   the DRC guard could not run at all (``reason`` says which)
    #   iter_cap / round_cap / time_cap — a bound bit; the search was TRUNCATED
    #                   and the result may be improvable, not final
    rounds: int = 0
    stopped_because: str = "local_optimum"

    def to_dict(self) -> dict:
        return {
            "accepted": self.accepted,
            "iterations": self.iterations,
            "moves": self.moves,
            "drc_rejected": self.drc_rejected,
            "drc_unchecked": self.drc_unchecked,
            "before": list(self.before) if self.before else None,
            "after": list(self.after) if self.after else None,
            "placement_bound_before": self.placement_bound_before,
            "placement_bound_after": self.placement_bound_after,
            "out_pcb": self.out_pcb,
            "available": self.available,
            "reason": self.reason,
            "probe_rules": self.probe_rules,
            "rounds": self.rounds,
            "stopped_because": self.stopped_because,
        }


# --- net / ref helpers ------------------------------------------------------

def _is_ground(net_name: str) -> bool:
    return (net_name or "").upper() in {"GND", "PGND", "AGND", "DGND", "GNDA",
                                        "GNDD", "GND_EARTH", "VSS"}


def _net_members(circuit: CircuitSpec, net_name: str,
                 board_names: dict[str, str] | None = None) -> list[str]:
    """The refs on the spec net the board calls ``net_name`` — the spec's own name,
    or the KiCad auto-name ``board_names`` maps it to (SR-2943, SR-3170)."""
    board_names = board_names or {}
    refs: list[str] = []
    for net in circuit.nets:
        if board_names.get(net.name, net.name) != net_name:
            continue
        for node in net.nodes:
            ref = node[0] if isinstance(node, (list, tuple)) else None
            if ref and ref not in refs:
                refs.append(ref)
    return refs


def _movable(part: PartSpec) -> bool:
    pads = geom.pad_world_positions(part, at=(0.0, 0.0), rot_deg=part.rotation_deg)
    return len(pads) < _ANCHOR_PAD_COUNT


def offending_refs(diag: dict, circuit: CircuitSpec,
                   by_ref: dict[str, PartSpec],
                   board_names: dict[str, str] | None = None) -> list[str]:
    """Movable parts to perturb, most-specific first: the component owning a
    failed pad → named blockers → other members of the placement-bound net (the
    boxing is often a neighbor the router couldn't name). Ground nets and anchor
    ICs are excluded. ``diag`` names nets as the board does; ``board_names``
    (``{spec net: board net}``, SR-3170) finds a followed net's spec members."""
    ordered: list[str] = []

    def _add(ref: Optional[str]) -> None:
        if (ref and ref in by_ref and ref not in ordered
                and _movable(by_ref[ref])):
            ordered.append(ref)

    failed = {f["net"]: f for f in diag.get("failed", [])}
    for net in diag.get("placement_bound", []):
        if _is_ground(net):
            continue
        f = failed.get(net, {})
        for pad in f.get("failed_pads", []) or []:
            _add(pad.get("component"))
        for b in f.get("blockers", []) or []:
            _add(b)
    for net in diag.get("placement_bound", []):
        if _is_ground(net):
            continue
        for ref in _net_members(circuit, net, board_names):
            _add(ref)
    return ordered


# --- geometry ---------------------------------------------------------------

def _box(part: PartSpec, rot: float):
    """``((ox, oy), (hw, hh))`` — the part's REAL courtyard at ``rot``: its
    centre's offset from the footprint origin and its true half-size. SR-1901:
    this sized a part by the box centred on its origin, ~2x too big along a
    pin-1-origin header, so a nudge that left real room was called an overlap.
    Offset ``(0, 0)`` and the same half-size for an origin-centred part."""
    x0, y0, x1, y1 = geom.courtyard_offset_rect(part, rot_deg=rot)
    return ((x0 + x1) / 2.0, (y0 + y1) / 2.0), ((x1 - x0) / 2.0, (y1 - y0) / 2.0)


def _aabb(pos, box):
    (x, y), ((ox, oy), (hw, hh)) = pos, box
    return (x + ox - hw, y + oy - hh, x + ox + hw, y + oy + hh)


def _overlaps(a, b, *, slack: float = 0.0) -> bool:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    return (ax0 < bx1 - slack and bx0 < ax1 - slack
            and ay0 < by1 - slack and by0 < ay1 - slack)


def _introduces_overlap(ref, cand_pos, positions, rotations, by_ref) -> bool:
    if ref not in by_ref:
        return True
    moved = _aabb(cand_pos, _box(by_ref[ref], rotations.get(ref, 0.0)))
    for other, opos in positions.items():
        if other == ref or other not in by_ref:
            continue
        if _overlaps(moved, _aabb(opos, _box(by_ref[other],
                                             rotations.get(other, 0.0)))):
            return True
    return False


def _nearest_neighbor_dir(ref, positions, by_ref):
    x, y = positions[ref]
    best_d2, best = None, None
    for other, (ox, oy) in positions.items():
        if other == ref:
            continue
        d2 = (x - ox) ** 2 + (y - oy) ** 2
        if best_d2 is None or d2 < best_d2:
            best_d2, best = d2, (ox, oy)
    if best is None or best_d2 < 1e-12:
        return None
    dx, dy = x - best[0], y - best[1]
    n = (dx * dx + dy * dy) ** 0.5
    return (dx / n, dy / n)


def _snap(v: float, grid: float) -> float:
    return round(v / grid) * grid if grid else v


def _clamp(pos, box, outline):
    """Keep the courtyard inside ``outline``; ``pos`` / the result are the
    footprint origin, the clamp works on the courtyard centre."""
    (ox, oy), (hw, hh) = box
    x, y = pos[0] + ox, pos[1] + oy
    x0, y0, x1, y1 = outline
    return (min(max(x, x0 + hw), x1 - hw) - ox, min(max(y, y0 + hh), y1 - hh) - oy)


def _candidate_moves(ref, positions, rotations, by_ref, outline, step, grid):
    """Channel-opening move (away from nearest neighbor) first, then 4 axis
    kicks (escape a pocket)."""
    x, y = positions[ref]
    box = _box(by_ref[ref], rotations.get(ref, 0.0))
    dirs: list[tuple[float, float]] = []
    nd = _nearest_neighbor_dir(ref, positions, by_ref)
    if nd:
        dirs.append(nd)
    dirs += [(1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0)]
    seen, out = set(), []
    for ux, uy in dirs:
        cand = _clamp((_snap(x + ux * step, grid), _snap(y + uy * step, grid)),
                      box, outline)
        key = (round(cand[0], 4), round(cand[1], 4))
        if key in seen or key == (round(x, 4), round(y, 4)):
            continue
        seen.add(key)
        out.append(cand)
    return out


# --- pcb text I/O -----------------------------------------------------------

_EDGE_RE = re.compile(
    r'\(gr_\w+[^()]*?\(start ([-\d.]+) ([-\d.]+)\)[^()]*?\(end '
    r'([-\d.]+) ([-\d.]+)\)(?:(?!\(gr_).)*?"Edge\.Cuts"', re.S)


def _outline_from_text(text: str, positions: dict) -> tuple[float, float, float, float]:
    xs, ys = [], []
    for x0, y0, x1, y1 in _EDGE_RE.findall(text):
        xs += [float(x0), float(x1)]
        ys += [float(y0), float(y1)]
    if xs and ys:
        return (min(xs), min(ys), max(xs), max(ys))
    # fallback: part-center envelope + margin
    px = [p[0] for p in positions.values()]
    py = [p[1] for p in positions.values()]
    m = _ENVELOPE_MARGIN_MM
    return (min(px) - m, min(py) - m, max(px) + m, max(py) + m)


def _set_footprint_at(text: str, ref: str, x: float, y: float, rot: float) -> str:
    """Rewrite the footprint-position ``(at …)`` of footprint ``ref`` (the first
    ``(at …)`` in its block; property/pad ``(at …)`` are footprint-local and
    untouched)."""
    j = text.find(f'"Reference" "{ref}"')
    if j < 0:
        raise KeyError(f"footprint {ref} not found")
    start = text.rfind("(footprint", 0, j)
    m = re.search(r"\(at [-\d.]+ [-\d.]+(?: [-\d.]+)?\)", text[start:j])
    if not m:
        raise ValueError(f"no footprint (at …) for {ref}")
    rot_s = f" {rot:g}" if abs(rot) > 1e-9 else ""
    new_at = f"(at {x:.4f} {y:.4f}{rot_s})"
    a, b = start + m.start(), start + m.end()
    return text[:a] + new_at + text[b:]


def _probe_text(text: str, work_dir: Path, tag: str, route_nets,
                backend, rules: "_ProbeRules") -> tuple[_Probe, Path]:
    pcb = work_dir / f"{tag}.kicad_pcb"
    pcb.write_text(text)
    with shut_during(pcb, rules.rules_from):
        diag = diagnose_routability(
            pcb, route_nets=route_nets, grid_step=rules.grid_mm,
            clearance=rules.clearance_mm, track_width=rules.track_mm,
            backend=backend)
    # ``ok`` is the key that says a census EXISTS; ``available`` only says a KRT
    # checkout is installed (SR-1584 — the same distinction SR-1578 fixed in the
    # placement-fidelity grader, and the one
    # ``cooperative._partition_residual`` has always made).
    measured = bool(diag.get("ok"))
    summ = diag.get("summary", {}) or {}
    return _Probe(
        n_placement_bound=int(summ.get("placement_bound_nets", 0)),
        unconnected_pads=int(summ.get("pads_total", 0))
        - int(summ.get("pads_connected", 0)),
        placement_bound=list(diag.get("placement_bound", [])),
        raw=diag, measured=measured), pcb


def _guard_gap(unchecked: int) -> str | None:
    """What the DRC guard could not say of the moves it was asked about, or ``None``."""
    if unchecked:
        return (f"{unchecked} move(s) that improve the probe were not taken because KiCad could "
                "not check them; run it again")
    return None


def _hard_drc(cli, pcb: Path, work_dir: Path, tag: str, rules_from: Path,
              why: list[str] | None = None) -> list[dict] | None:
    """The actionable DRC violations (everything outside ``_DRC_IGNORE``) of the probe copy
    ``pcb``, or ``None`` when kicad-cli can't run or gives no report; ``why`` then gets the
    reason. Never raises.

    ``rules_from`` is the board the copy was made from: its project and rules are put beside
    the copy for the check. The copy has none of its own, and DRC refuses such a board
    (SR-2410), which used to switch the guard off on every run (#953). They are not left
    there, so the router's probe reads the same files as before."""
    from silkrein.core.run_report import require_report
    try:
        rep = require_report(cli.drc(pcb, report_path=work_dir / f"{tag}.drc.json",
                                     schematic_parity=False, rules_from=rules_from))
    except Exception as exc:
        if why is not None:
            why.append(f"{type(exc).__name__}: {exc}")
        return None
    return [v for v in rep.get("violations", []) if v.get("type") not in _DRC_IGNORE]


def _guard_baseline(base_pcb: Path, work_dir: Path,
                    rules_from: Path) -> tuple[object, list[dict] | None, str | None]:
    """``(cli, the input's hard violations, None)``, or ``(cli, None, why)`` when the guard
    cannot run: no kicad-cli, no project beside the input, or no report, asked twice."""
    from silkrein.core.cli import KiCadCli
    try:
        cli = KiCadCli()
    except Exception as exc:
        return None, None, f"the DRC guard did not run, so no move was taken: {exc}"
    why: list[str] = []
    for _ in range(2):                       # once more: a lost baseline ends the loop
        base = _hard_drc(cli, base_pcb, work_dir, "iter0", rules_from, why)
        if base is not None:
            return cli, base, None
    said = why[-1] if why else "it gave no report"
    return cli, None, ("the DRC guard did not run, so no move was taken: KiCad could not check "
                       f"the baseline board: {said}")


# --- the loop ---------------------------------------------------------------

def refine_pcb_by_routability(
    pcb: Path | str,
    circuit: CircuitSpec,
    *,
    backend: Optional[KiCadRoutingToolsBackend] = None,
    max_iters: int = 16,
    max_rounds: int | None = None,
    time_budget_s: float | None = None,
    steps_mm: tuple[float, ...] = (0.5, 1.0, 2.0),
    grid_mm: float = 0.05,
    route_nets: Optional[list[str]] = None,
    drc_guard: bool = True,
    out_pcb: Optional[Path | str] = None,
    work_dir: Optional[Path | str] = None,
) -> RouteFeedbackResult:
    """Close the placement↔routing loop on the emitted board ``pcb``.

    Greedy hill-climb whose objective is the **real KRT probe**: each iteration
    perturbs one placement-bound part (in-file footprint move) and commits the
    move only if the probe key ``(n_placement_bound, unconnected_pads)`` strictly
    improves and no courtyard overlap is introduced. The input ``pcb`` is never
    mutated; the improved board is written to ``out_pcb`` (default: alongside, as
    ``<stem>.route_refined.kicad_pcb``) when any move is accepted.

    ``drc_guard`` (default on): before committing a routability-improving move,
    run kicad-cli DRC and **reject it if it adds an actionable violation**
    (anything outside ``_DRC_IGNORE`` — i.e. a real clearance/overlap/short, not
    the cosmetic silk the build already suppresses). Runs DRC only on
    would-commit candidates (≈one per accepted move), so the cost is small. The
    check runs under the input board's own project and rules. Where it cannot run (no
    kicad-cli, no ``.kicad_pro`` beside ``pcb``, no report), **no move is accepted**:
    ``stopped_because`` is ``drc_unchecked`` and ``reason`` says why (#953). Only
    ``drc_guard=False`` takes moves nobody checked.

    ``route_nets`` defaults to ``["*", "!GND", "!PGND"]`` (poured grounds aren't
    routed as tracks). When KRT is unavailable the call returns
    ``available=False`` rather than failing — diagnosis is advisory.

    **Bounds (SR-1044).** ``max_iters`` caps total probes (the historical bound);
    ``max_rounds`` additionally caps accepted-move rounds; ``time_budget_s`` caps
    wall clock, checked before each probe so a slow board can't run away. Both
    new bounds default to ``None`` (off) — the loop is byte-identical without
    them. The result reports ``rounds`` and ``stopped_because`` so a caller can
    distinguish a genuine local optimum from a truncated search: a ``*_cap``
    verdict means the answer may be improvable, a ``local_optimum`` /
    ``converged`` verdict means the search finished.
    """
    pcb = Path(pcb)
    backend = backend or KiCadRoutingToolsBackend()
    avail, reason = backend.available()
    if route_nets is None:
        route_nets = ["*", "!GND", "!PGND"]

    text = pcb.read_text()
    parsed = parse_pcb(text)
    fps = parsed.get("footprints", {})
    positions = {r: tuple(v["at"]) for r, v in fps.items()}
    rotations = {r: float(v.get("rot", 0.0)) for r, v in fps.items()}
    by_ref = {p.ref: p for p in circuit.parts}
    board_names = followed_names(circuit, pcb)
    outline = _outline_from_text(text, positions)
    probe_rules = replace(_resolve_probe_rules(circuit), rules_from=pcb)
    probe_rules_d = {
        "grid_mm": probe_rules.grid_mm,
        "clearance_mm": probe_rules.clearance_mm,
        "track_mm": probe_rules.track_mm,
    }

    if not avail:
        return RouteFeedbackResult(
            accepted=False, iterations=0, positions=positions,
            available=False, reason=reason, probe_rules=probe_rules_d)

    tmp_ctx = (tempfile.TemporaryDirectory(prefix="p0_route_feedback_")
               if work_dir is None else None)
    wd = Path(tmp_ctx.name) if tmp_ctx else Path(work_dir)
    try:
        best, base_pcb = _probe_text(text, wd, "iter0", route_nets, backend,
                                     probe_rules)
        if not best.measured:
            # SR-1584: the baseline probe produced no census. Without it
            # ``best.n_placement_bound`` is 0, the hill-climb's ``while ... > 0``
            # guard never fires, and the loop returns ``stopped="converged"`` —
            # a board reported as having no placement-bound nets that was never
            # measured. No measurement is no verdict: degrade exactly like an
            # absent KRT, carrying KRT's own reason.
            return RouteFeedbackResult(
                accepted=False, iterations=0, positions=positions,
                available=False, probe_rules=probe_rules_d,
                reason=("KRT produced no routability census for the baseline "
                        f"board: {best.raw.get('reason') or 'unknown'}"))
        before_key, before_pb = best.key, list(best.placement_bound)
        cli, hard, no_guard = (_guard_baseline(base_pcb, wd, pcb) if drc_guard
                               else (None, None, None))
        if no_guard:                             # a move nobody can check is not taken (#953)
            return RouteFeedbackResult(
                accepted=False, iterations=0, before=before_key, after=before_key,
                placement_bound_before=before_pb, placement_bound_after=list(before_pb),
                positions=positions, probe_rules=probe_rules_d, reason=no_guard,
                stopped_because="drc_unchecked" if best.n_placement_bound else "converged")
        drc_rejected = drc_unchecked = 0
        moves: list[dict] = []

        it = 0
        rounds = 0
        deadline = (_time.monotonic() + time_budget_s
                    if time_budget_s is not None else None)
        stopped = "converged" if best.n_placement_bound == 0 else "local_optimum"

        def _out_of_time() -> bool:
            return deadline is not None and _time.monotonic() >= deadline

        while it < max_iters and best.n_placement_bound > 0:
            if max_rounds is not None and rounds >= max_rounds:
                stopped = "round_cap"
                break
            if _out_of_time():
                stopped = "time_cap"
                break
            rounds += 1
            unchecked_before = drc_unchecked
            refs = offending_refs(best.raw, circuit, by_ref, board_names)
            improved = False
            # Escalate the displacement: a small nudge rarely clears a boxed
            # pad, but the same direction at 1-2 mm opens the channel (measured:
            # the bq25622 SYS net needs the inductor moved ~1 mm, not 0.5).
            cand_seq = [(ref, cand)
                        for ref in refs
                        for step in steps_mm
                        for cand in _candidate_moves(
                            ref, positions, rotations, by_ref, outline,
                            step, grid_mm)]
            for ref, cand in cand_seq:
                if _introduces_overlap(ref, cand, positions, rotations, by_ref):
                    continue
                if _out_of_time():
                    stopped = "time_cap"
                    break
                it += 1
                rot = rotations.get(ref, 0.0)
                trial = _set_footprint_at(text, ref, cand[0], cand[1], rot)
                probe, trial_pcb = _probe_text(trial, wd, f"iter{it}",
                                               route_nets, backend, probe_rules)
                if probe.key < best.key:
                    # Hard-DRC guard: a routability win must not introduce a real
                    # (non-cosmetic) DRC violation. Checked only here, on the
                    # would-commit candidate.
                    if drc_guard:
                        now = _hard_drc(cli, trial_pcb, wd, f"iter{it}", pcb)
                        if now is None or match_violations(hard, now).added:
                            drc_rejected += now is not None
                            drc_unchecked += now is None
                            if it >= max_iters:
                                break
                            continue
                        hard = now
                    moves.append({
                        "ref": ref, "from": list(positions[ref]),
                        "to": list(cand), "key_before": list(best.key),
                        "key_after": list(probe.key),
                        "placement_bound": probe.placement_bound})
                    text = trial
                    positions[ref] = cand
                    best = probe
                    improved = True
                    break
                if it >= max_iters:
                    break
            if stopped == "time_cap":
                break
            if not improved:
                lost = drc_unchecked > unchecked_before
                stopped = ("iter_cap" if it >= max_iters else
                           "drc_unchecked" if lost else "local_optimum")
                break
        else:
            # the ``while`` guard ended it: either everything cleared, or probes ran out
            stopped = ("converged" if best.n_placement_bound == 0 else "iter_cap")

        accepted = best.key < before_key
        out_path = None
        if accepted:
            out_path = Path(out_pcb) if out_pcb else \
                pcb.with_suffix(".route_refined.kicad_pcb")
            write_text(out_path, text)          # noted: the build passes its own board
            carry_project(out_path, pcb)        # SR-3263: not a detached board

        return RouteFeedbackResult(
            accepted=accepted, iterations=it, moves=moves,
            drc_rejected=drc_rejected,
            before=before_key, after=best.key,
            placement_bound_before=before_pb,
            placement_bound_after=list(best.placement_bound),
            positions=positions,
            out_pcb=str(out_path) if out_path else None,
            available=True, probe_rules=probe_rules_d,
            drc_unchecked=drc_unchecked,
            reason=_guard_gap(drc_unchecked),
            rounds=rounds, stopped_because=stopped)
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()

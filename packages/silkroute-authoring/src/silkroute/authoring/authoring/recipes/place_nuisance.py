"""``place_best_by_nuisance``: choose among near-equivalent placements with the router (SR-1722).

SR-1720 measured that three spacing knobs a designer would call equivalent move a
frontier board's Freerouting residual by 3–8 nets. The knobs are ``cluster_gap_mm``
1.5 ± 0.5, ``rel_anchor_gap_mm`` 0.5 ± 0.25 and ``grid_mm`` 0.5 / 0.25, and they
move it by more than any placement lever on record. No setting wins on every
board. So the spread is a free portfolio: build K members, keep the one the
router likes, and do it per board. Measured on the four frontier boards, picking by
FR within a grade floor took the residual 8→4, 6→4, 9→8 and 6→4
(``design/router_bench/2026-09-23-1720-ensemble.md``).

This differs from :func:`place_best.place_best_by_rules`' seed axis, which was
measured to yield ONE placement per board (SR-1453). Every member here is a distinct
board: all 8 members on each of the four frontier boards, measured on the default
intent-refine path. It differs from the SR-1453 portfolio because it perturbs the
placer's INPUTS and lets the placer re-solve, instead of jittering its output.

The members ride ``build_project(placer_overrides=)`` on top of the recipe flow's
own intent/considerations config. They are not passed as ``placer=``, which would
replace that config and silently drop the refine.

**The arbiter is Freerouting.** SR-1720 found that KRT ranks these members AGAINST
FR on 3 of 4 boards: the KRT-worst member was FR's best. KRT's floor there was
mostly its own unmodelled ``hole_clearance`` grazes.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from pathlib import Path

from silkroute.layout.authoring.pcb_writer import parse_spec
from silkroute.layout.authoring.recipes.considerations_grader import score_layout_considerations

#: ``{knob: (default, jitter grid)}``. These are the three knobs that MOVE the
#: recipe-path board (SR-1720). On these boards ``inter_cluster_gap_mm`` and
#: ``pack_aspect`` are inert (one cluster) and ``board_margin_mm`` moves 1 board in 4.
NUISANCE: dict[str, tuple[float, tuple[float, ...]]] = {
    "cluster_gap_mm": (1.5, (-0.5, -0.25, 0.0, 0.25, 0.5)),
    "rel_anchor_gap_mm": (0.5, (-0.25, -0.125, 0.0, 0.125, 0.25)),
    "grid_mm": (0.5, (-0.25, 0.0)),
}


def nuisance_members(k: int, seed: int = 1720) -> list[dict]:
    """``k`` distinct knob dicts. ``members[0]`` is the default config, the
    candidate every other member has to beat."""
    rng = random.Random(seed)
    out = [{n: base for n, (base, _g) in NUISANCE.items()}]
    seen = {tuple(sorted(out[0].items()))}
    cap = 1
    for _base, grid in NUISANCE.values():
        cap *= len(grid)
    while len(out) < min(k, cap):
        m = {n: round(base + rng.choice(grid), 3) for n, (base, grid) in NUISANCE.items()}
        key = tuple(sorted(m.items()))
        if key not in seen:
            seen.add(key)
            out.append(m)
    return out


@dataclass
class NuisanceCandidate:
    idx: int
    member: dict
    pack_order: str
    pcb: Path | None = None
    placement_mean: float | None = None
    acceptable: bool = False
    m3: float | None = None
    pad_short: bool | None = None
    within_floor: bool = False
    routability: dict | None = None
    dropped: str | None = None

    @property
    def unrouted(self) -> int | None:
        r = self.routability or {}
        return r.get("score") if r.get("ok") else None


@dataclass
class NuisanceSelection:
    """``pcb`` is the adopted board. It is candidate 0 (the default build) unless
    another candidate routes STRICTLY better. ``candidates`` is the full census,
    so "was there a choice" and "what did it cost" are on the result."""
    pcb: Path | None
    adopted: bool
    chosen: int | None
    candidates: list = field(default_factory=list)
    reason: str | None = None

    def census(self) -> list[dict]:
        return [{"idx": c.idx, "member": c.member, "pack_order": c.pack_order,
                 "placement_mean": c.placement_mean, "acceptable": c.acceptable,
                 "m3": c.m3, "pad_short": c.pad_short,
                 "within_floor": c.within_floor, "unrouted": c.unrouted,
                 "dropped": c.dropped} for c in self.candidates]


def place_best_by_nuisance(
    spec: dict,
    layout_recipes: list,
    bound,
    *,
    out_dir: Path,
    project_name: str,
    part: str = "",
    extra_lib_symbols=None,
    k: int = 8,
    pack_orders: tuple[str, ...] = ("height", "power_flow"),
    seed: int = 1720,
    grade_tolerance: float = 0.02,
    routability_kwargs: dict | None = None,
    **build_kwargs,
) -> NuisanceSelection:
    """Build ``k`` nuisance members × ``pack_orders``, gate them, route the
    survivors with a Freerouting probe, and adopt the least-unrouted one.

    A candidate is routed only if it passes both gates:

    * **physically no worse than the default.** No cross-net pad short, and an
      ``m3_orient`` of at least ``min(place_best's broken floor, the default's)``.
      The gate is RELATIVE because the absolute one says nothing on some boards.
      On tps59124 every candidate is below the floor, the default included, and an
      absolute gate adopted the default by forfeit (measured 2026-09-23).
    * **the grade floor.** ``placement_mean`` may be no more than
      ``grade_tolerance`` below the default build's. This is the SR-1453
      portfolio's floor. The router may buy nets with a little rule score, never
      a lot.

    Selection is ``(unrouted, -placement_mean)``. Ties go to the default build,
    so an alternative must WIN outright. When the FR toolchain is absent, the
    default build is returned with the reason.

    Cost is ``k × len(pack_orders)`` builds (legacy schematic engine, ~20 s
    each on the frontier boards) plus one FR probe per surviving candidate
    (20–50 s each; FR is one user per box). That comes to roughly 10–15 min per
    board at the defaults.

    Extra ``build_kwargs`` go to :func:`build_project`. ``routability_kwargs``
    go to the probe (e.g. ``route_nets=["*", "!GND"]`` on poured boards).
    """
    from silkroute.authoring.authoring import build_project  # local import avoids the package cycle
    from silkroute.authoring.authoring.recipes.place_best import _routability_sort

    out_dir = Path(out_dir)
    circ = parse_spec(spec, strict=True)
    cands: list[NuisanceCandidate] = []
    default = nuisance_members(1)[0]
    # Candidate 0 is the build the caller would have got: no overrides at all.
    grid = [(default, "height")] + [(m, po) for m in nuisance_members(k, seed)
                                    for po in pack_orders
                                    if not (m == default and po == "height")]
    for m, po in grid:
        c = NuisanceCandidate(idx=len(cands), member=m, pack_order=po)
        cands.append(c)
        overrides = {} if c.idx == 0 else {**m, "pack_order": po}
        try:
            # SR-710 / SR-1732: the candidate's schematic is irrelevant to the board —
            # build the board only, as place_best's sweep does (SR-1728).
            res = build_project(
                spec, out_dir / f"{project_name}_n{c.idx}", project_name=project_name,
                schematic=False, place_board=True, layout_recipes=layout_recipes,
                extra_lib_symbols=extra_lib_symbols,
                placer_overrides=overrides or None, **build_kwargs)
            c.pcb = Path(res["files"]["pcb"])
            s = score_layout_considerations(c.pcb, bound, circ, part=part)
            c.placement_mean = s.placement_mean
            c.m3, c.pad_short = _physical_parts(c.pcb, bound, circ, spec)
        except Exception as exc:      # one failed build is a census row
            c.dropped = f"build: {type(exc).__name__}: {exc}"[:200]
    base = cands[0]
    if base.pcb is None:
        return NuisanceSelection(None, False, None, cands,
                                 reason=f"the default build failed: {base.dropped}")
    from silkroute.authoring.authoring.recipes.place_best import _M3_BROKEN_FLOOR
    m3_bar = min(_M3_BROKEN_FLOOR, base.m3 if base.m3 is not None else 1.0)
    for c in cands:
        c.acceptable = (c.pcb is not None and not c.pad_short
                        and (c.m3 is None or c.m3 >= m3_bar - 1e-9))
    floor = (base.placement_mean - grade_tolerance
             if base.placement_mean is not None else None)
    for c in cands:
        if c.pcb is None:
            continue
        c.within_floor = (floor is None or c.idx == 0
                          or (c.placement_mean is not None and c.placement_mean >= floor))
        if not c.acceptable and c.idx != 0:
            c.dropped = c.dropped or (
                "physical: cross-net pad short" if c.pad_short
                else f"physical: m3_orient {c.m3} < {m3_bar} (min of floor, default)")
            continue
        if not c.within_floor:
            c.dropped = f"grade {c.placement_mean} < floor {floor:.4f}"
            continue
        _sort, c.routability = _routability_sort(c.pcb, routability_kwargs, "fr")
    if base.unrouted is None:
        return NuisanceSelection(base.pcb, False, 0, cands, reason=(
            "no FR verdict on the default build: "
            f"{(base.routability or {}).get('reason')}; returned it unselected"))
    ranked = sorted((c for c in cands if c.unrouted is not None),
                    key=lambda c: (c.unrouted, -(c.placement_mean or 0.0), c.idx))
    win = ranked[0]
    if win.idx == 0 or win.unrouted >= base.unrouted:
        return NuisanceSelection(base.pcb, False, 0, cands,
                                 reason="no candidate routed strictly better than the default")
    return NuisanceSelection(win.pcb, True, win.idx, cands)


def _physical_parts(pcb: Path, bound, circuit, spec: dict) -> tuple[float | None, bool]:
    """``(m3_orient, pad_short)``, the two halves of ``place_best._physical_quality``,
    kept apart so the gate can be relative to the default build. ``m3`` is ``None``
    when unmeasurable, which ``place_best`` also treats as acceptable."""
    from silkroute.authoring.authoring.recipes.place_best import _has_pad_short
    m3 = None
    try:
        from silkroute.layout.authoring.recipes.placement_suite import extract_poses, m3_orient
        m3 = m3_orient(extract_poses(pcb, bound, spec))[0]
    except Exception:
        pass
    return m3, bool(_has_pad_short(pcb, circuit))

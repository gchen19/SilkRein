"""``place_best_by_rules`` — robust, GOLD-FREE placement selection.

The board placer's refine is stochastic (an annealer seeded by ``refine_seed``).
On dense boards it can converge to a poor basin, so a single fixed seed is a
*sample*, not a guarantee — e.g. bq25622 scores 0.97 on some seeds and fails the
rules on others (and cranking ``refine_restarts`` makes it WORSE: it enters the
global-recompaction regime). The good basin IS reliably reachable; it just has to
be SELECTED.

This helper builds the board across ``n_seeds`` RNG seeds and keeps the one that
scores best under :func:`score_layout_considerations` — the same first-principles
datasheet rules the gate uses. It reads NO hand reference: selection is by the
rules, not by resemblance to a gold. This is how a board would actually ship — try
a few floorplans, keep the best by your quality metric.
"""
from __future__ import annotations

import math as _math
from dataclasses import dataclass
from itertools import product as _product
from pathlib import Path
from typing import Optional

from silkrein.layout.authoring.pcb_writer import parse_spec
from silkrein.layout.authoring.recipes.considerations_grader import (
    ConsiderationScore,
    score_layout_considerations,
)

_PAD_SHORT_CLEAR_MM = 0.05    # cross-net pad edges closer than this ⇒ short/bridge


def _has_pad_short(pcb: Path, circuit) -> bool:
    """True if any two CROSS-NET pads are closer than ``_PAD_SHORT_CLEAR_MM`` edge-to-
    edge (a short / mask bridge) — the placement-bug class ``placement_mean`` can't
    see. Pad sizes come from ``FOOTPRINT_CATALOG``; the conservative radius is half the
    pad's LARGEST dimension (rotation-invariant), so two pads short iff
    ``center_dist − (rᵃ + rᵇ) < clear``. The radius is half the pad's SMALLEST
    dimension — it UNDER-estimates pad size, so it never false-positives on a
    DRC-legal board (which would wrongly demote a good candidate); it still catches a
    gross stacked-pad short (the annealing failure mode). Best-effort: any parse
    failure ⇒ False (the real DRC in the gate is authoritative)."""
    try:
        from silkrein.layout.authoring.pcb import footprint_geom as geom
        from silkrein.layout.authoring.pcb.pad_apertures import lead_apertures
        from silkrein.layout.authoring.pcb_writer import FOOTPRINT_CATALOG
        from silkrein.layout.authoring.recipes.grader import _parse_footprint_placements
        pl = _parse_footprint_placements(Path(pcb).read_text())
        by_ref = {p.ref: p for p in getattr(circuit, "parts", [])}
        net_of = {}
        for nn in getattr(circuit, "nets", []):
            for (r, pd) in nn.nodes:
                net_of[(str(r), str(pd))] = nn.name
        pads = []   # (x, y, r, net, ref)
        for ref, (x, y, rot) in pl.items():
            part = by_ref.get(ref)
            if part is None or part.footprint not in FOOTPRINT_CATALOG:
                continue
            sizes = {num: 0.5 * min(wh)   # SR-2826: the size of the aperture placed
                     for num, (_c, wh) in lead_apertures(
                         FOOTPRINT_CATALOG[part.footprint]["pads"]).items()}
            for num, (px, py) in geom.pad_world_positions(part, at=(x, y), rot_deg=rot).items():
                pads.append((px, py, sizes.get(str(num), 0.25),
                             net_of.get((ref, str(num))), ref))
        for i in range(len(pads)):
            xi, yi, ri, ni, refi = pads[i]
            for j in range(i + 1, len(pads)):
                xj, yj, rj, nj, refj = pads[j]
                if refi == refj or (ni is not None and ni == nj):
                    continue
                if _math.hypot(xi - xj, yi - yj) - (ri + rj) < _PAD_SHORT_CLEAR_MM:
                    return True
    except Exception:
        return False
    return False


_M3_BROKEN_FLOOR = 0.85    # m3_orient below this ⇒ a clearly-broken (multi-cap) broadside


def _physical_quality(pcb: Path, bound, circuit, spec: dict) -> bool:
    """``True`` if the candidate is physically ACCEPTABLE — no cross-net pad short and
    no clearly-broken broadside (``m3_orient ≥`` :data:`_M3_BROKEN_FLOOR`). Used as a
    THRESHOLD ahead of placement_mean: best-of-N never picks a shorting / badly-
    broadside board over an acceptable one that scores a hair lower (the annealing
    failure mode), but a legit best-scoring board with one cap a touch off (m3 ~0.91,
    still above the floor) is NOT demoted — placement_mean decides among acceptable
    boards. The floor is a coarse "broken vs not" gate, not the per-part ``min_orient``
    bar (which only the gate test knows). Defaults to acceptable when unmeasurable."""
    m3 = 1.0
    try:
        from silkrein.layout.authoring.recipes.placement_suite import extract_poses, m3_orient
        m3 = m3_orient(extract_poses(pcb, bound, spec))[0]
    except Exception:
        pass
    return (m3 >= _M3_BROKEN_FLOOR) and not _has_pad_short(pcb, circuit)


@dataclass
class BestPlacement:
    pcb: Path
    seed: int
    score: ConsiderationScore
    placement_mean: float
    all_seed_means: list  # (seed, placement_mean) for every attempt — the spread
    topology: Optional[tuple] = None    # (cluster_output_caps, inductor_side) when topology search ran
    all_topologies: Optional[list] = None  # [(cluster, side, seed, placement_mean), …]
    strip_side_hints: Optional[bool] = None  # winning strip arm (routability selection only)
    #: SR-1327 winning ``infer_connectors`` arm (connector selection only). ``True``
    #: means the inferred-connector build beat the main default outright.
    infer_connectors: bool | None = None
    pad_short: bool | None = None    # SR-1222: winner still has a cross-net pad overlap
    routability: Optional[dict] = None  # winner's KRT oracle score dict (routability selection only)
    #: SR-1453 — the portfolio pass over the seed winner: ``{adopted, candidate,
    #: input_key, best_key, unique_poses, router_separated, slate}``.
    portfolio: dict | None = None
    #: #162: the winner's placement report, for a spec with a ``placement`` block.
    placement: dict | None = None


def _routability_sort(pcb: Path, routability_kwargs: Optional[dict],
                      arbiter: str = "fr") -> "tuple[float, Optional[dict]]":
    """``(sort_term, score_dict)`` for a candidate: the arbiter's routability
    score NEGATED so "bigger is better" composes with the intent-score
    max-selection. Unavailable/failed candidates get ``-inf`` — they sort
    below every scored one, and when the arbiter's toolchain is absent
    entirely EVERY candidate ties at ``-inf`` so selection degrades to the
    intent score (the pre-SR-308 behaviour) instead of raising.

    ``arbiter="fr"`` (the default) probes with plain Freerouting — the only
    arbiter measured directionally faithful to production routing.
    ``arbiter="occupancy"`` scores the pin-ring escape-corridor occupancy — a
    pure-geometry congestion signal (~ms, no router) that ranks the SR-297
    ground-truth arm pairs correctly on BOTH boards; FR ×3 validation of the
    full selection loop is still pending, so it stays opt-in research grade.
    ``arbiter="krt"`` keeps the KRT oracle for research/reproduction only: it
    is MEASURED-NEGATIVE on the SR-297 arm pair (prefers the FR-worse arm on
    tps546c23, blind on tps59124 — design/routability_selection_308_2026-07-18.md)."""
    from silkrein.layout.authoring.pcb import routability_oracle as ro
    scorer = {"krt": ro.score_placement_routability,
              "occupancy": ro.score_placement_escape_occupancy,
              }.get(arbiter, ro.score_placement_fr_probe)
    r = scorer(pcb, **(routability_kwargs or {}))
    return (-r["score"] if r.get("ok") else float("-inf")), r


def _arbiter_mode(select_by_routability) -> Optional[str]:
    """Normalize the ``select_by_routability`` flag: falsy → None (score-only
    selection), ``True``/``"fr"`` → the FR probe, ``"occupancy"`` → the
    geometric escape-corridor occupancy signal, ``"krt"`` → the KRT oracle."""
    if not select_by_routability:
        return None
    return select_by_routability if isinstance(select_by_routability, str) else "fr"


def place_best_by_rules(
    spec: dict,
    layout_recipes: list,
    bound,
    *,
    out_dir: Path,
    project_name: str,
    part: str,
    extra_lib_symbols=None,
    n_seeds: int = 6,
    place_considerations: bool = True,
    refine_anneal: bool = False,
    select_by_routability: bool = False,
    routability_kwargs: Optional[dict] = None,
    select_infer_connectors: bool = False,
    portfolio_k: int = 0,
    portfolio_seed: int = 0,
    **build_kwargs,
) -> Optional[BestPlacement]:
    """Build ``spec`` ``n_seeds`` times (``refine_seed`` 0…n-1) and return the
    placement with the highest ``score_layout_considerations.placement_mean``.

    ``portfolio_k`` (OPT-IN, default 0 — SR-1453): the seed axis is measured to
    produce ONE placement per config on every fast gold (the move set is empty,
    the search converges from any seed, or nothing is accepted), so ``n_seeds``
    never gave the selector a choice. With ``portfolio_k > 0`` the seed winner
    is perturbed into up to ``k`` legal, grade-preserving, diverse candidates
    (:func:`authoring.pcb.placement_portfolio.build_portfolio`, the recipe's IC
    locked), each probe-routed by KRT, and a candidate replaces the winner only
    if it beats it on the fab key — the M5 key ``(unconnected, DRC errors, vias,
    track mm)`` behind a DRC-error veto tier (SR-1721).
    Measured 2026-09-06 on the four fast golds: 7–12 unique poses per board
    where seeds gave 1, the router separates 4–8 of 8, and on tps61235 the
    portfolio's pick takes the routed board from 4 DRC errors / 13 vias to
    1 / 8 at equal grade. ``best.portfolio`` records the pass.

    ``bound`` is the recipe bound on this circuit (for scoring). With
    ``place_considerations`` (default on) each build optimises the GATE's own
    placement scorer in the refine + the coarse re-side move (the fine-arrangement
    levers — see ``board_placer``). ``refine_anneal`` (OPT-IN, default OFF) lets that
    refine accept cost-raising moves with a cooling Metropolis probability to cross
    barriers a strict hill-climb can't (bq25622 0.983→0.995); it is NOT on by default
    because the considerations scorer (the selection metric) doesn't capture m3_orient
    over UNANCHORED caps or pad-edge DRC, so an annealed lower-cost basin can read as
    broadside/short — safe default-on would need a full physical-quality gate in
    selection (see design/placer_fine_arrangement_result_2026-06-26.md). Extra
    ``build_kwargs`` pass through to :func:`build_project`. Returns ``None`` if no
    build produced a scorable placement.

    ``select_by_routability`` (OPT-IN, default OFF — SR-308): intent score alone
    provably mis-ranks candidates whose score win costs routability (PR SR-297: a
    +0.22 intent lever regresses FR unrouted 7→8 / 8→14, ×3 interleaved). With
    the flag on, the candidate set doubles to {seeds} × {``strip_unreliable_
    side_hints`` off, on} and selection goes LEXICOGRAPHIC: physical
    acceptability, then routability (arbiter score, lower = better), then
    intent score. So the score only arbitrates among equally-routable
    candidates. ``True``/``"fr"`` arbitrates with a plain Freerouting probe
    (~30–60 s/candidate, the arbiter measured directionally faithful);
    ``"occupancy"`` arbitrates with the router-free escape-corridor occupancy
    signal (~ms/candidate — ranks the SR-297 ground-truth arms correctly on both
    boards, FR validation of the full loop pending, research grade);
    ``"krt"`` keeps the cheap KRT oracle for research only — it is
    measured-UNABLE to rank the SR-297 arms (see
    design/routability_selection_308_2026-07-18.md). Arbiter-toolchain-absent
    degrades to intent-score selection over the doubled arm set (never
    raises). ``routability_kwargs`` passes through to the arbiter (e.g.
    ``route_nets=["*", "!GND"]`` on ground-poured boards)."""
    from silkrein.authoring.authoring import (
        build_project,  # local import avoids the package cycle
    )

    arbiter = _arbiter_mode(select_by_routability)
    best: Optional[BestPlacement] = None
    best_key = None
    spread: list = []
    # Arm order (strip=False first) + strict > selection ⇒ ties break toward the
    # main-default placement, so the strip arm must WIN outright to be chosen.
    strip_arms = (False, True) if arbiter else (None,)
    # SR-1327: same shape as the strip axis — OFF first, and selection is strict
    # `>`, so the inferred arm must WIN outright. A board whose connector was
    # already at the edge therefore keeps its main-default placement rather than
    # paying wirelength for an unchanged gap (updi3 +33 % HPWL, usb_c_breakout
    # +36 %, both with the gap unmoved). The measurement is on SR-1327.
    conn_arms = (False, True) if select_infer_connectors else (None,)
    block = spec.get("placement")
    if block is not None and portfolio_k > 0:
        msg = ("portfolio_k moves parts, and a spec with a placement block says where "
               "they go: leave it out, the seeds are the block's variants")
        raise ValueError(msg)
    if block is not None:      # #162: its placer has variants, and no seed or arm changes them
        strip_arms = conn_arms = (None,)
    for seed in range(n_seeds):
        here = spec if block is None else {
            **spec, "placement": {**block, "variant": block.get("variant", 0) + seed}}
        for strip, conn in _product(strip_arms, conn_arms):
            tag = f"{project_name}_s{seed}" if strip is None else \
                f"{project_name}_s{seed}_{'strip' if strip else 'keep'}"
            if conn is not None:
                tag += "_conn" if conn else "_noconn"
            bk = dict(build_kwargs)
            if strip is not None:
                bk["strip_unreliable_side_hints"] = strip
            if conn is not None:
                bk["infer_connectors"] = conn
            # SR-710: the sweep scores the BOARD; the schematic engine is
            # irrelevant here and the flipped default would re-run the sch_gd
            # pipeline once per seed x strip arm. SR-1728: so build the board
            # ONLY (this used to pin engine="legacy" for the same reason); the
            # WINNING build is re-emitted by the caller's own engine choice.
            res = build_project(
                here, out_dir / tag, project_name=project_name, schematic=False,
                place_board=True, layout_recipes=layout_recipes,
                extra_lib_symbols=extra_lib_symbols, refine_seed=seed,
                place_considerations=place_considerations, refine_anneal=refine_anneal,
                **bk)
            pcb = Path(res["files"]["pcb"])
            circ = parse_spec(spec, strict=True)
            s = score_layout_considerations(pcb, bound, circ, part=part)
            pm = s.placement_mean or 0.0
            # Selection: gate by physical legality FIRST (no cross-net pad short / no
            # broken broadside), then placement_mean. This used to apply only with
            # ANNEALING on, on the recorded assumption that the strict path's boards
            # "are already DRC-clean" — SR-1222 measured a strict-path board with three
            # shorting_items at placement_mean 0.79 winning over nothing, so the gate
            # is unconditional now. (A fixed m3 floor can't be the per-part min_orient
            # bar; it only separates "clearly broken" from "fine".)
            acceptable = _physical_quality(pcb, bound, circ, spec)
            if arbiter:
                krt_sort, krt = _routability_sort(pcb, routability_kwargs, arbiter)
                # The conn arm is inserted ONLY when the axis is selected, so
                # the existing 4-tuple shape (seed, strip, pm, krt) is
                # unchanged for every caller that does not opt in.
                spread.append((seed, strip, round(pm, 4),
                               krt["score"] if krt.get("ok") else None)
                              if conn is None else
                              (seed, strip, conn, round(pm, 4),
                               krt["score"] if krt.get("ok") else None))
            else:
                krt_sort, krt = 0.0, None
                spread.append((seed, conn, round(pm, 4)) if conn is not None
                              else (seed, round(pm, 4)))
            key = (acceptable, krt_sort, pm)
            if best_key is None or key > best_key:
                best_key = key
                best = BestPlacement(pcb=pcb, seed=seed, score=s, placement_mean=pm,
                                     all_seed_means=spread, strip_side_hints=strip,
                                     infer_connectors=conn, routability=krt,
                                     placement=res.get("placement") if block is not None else None)
    if best is not None:
        best.all_seed_means = spread
        if portfolio_k > 0:
            _apply_portfolio(best, spec, layout_recipes, bound, out_dir=out_dir,
                             project_name=project_name, k=portfolio_k, seed=portfolio_seed,
                             route_nets=(routability_kwargs or {}).get("route_nets"))
    return best


def _ic_refs(bound) -> list[str]:
    items = bound if isinstance(bound, (list, tuple)) else [bound]
    return sorted({b.ic_ref for b in items if getattr(b, "ic_ref", None)})


def _apply_portfolio(best: BestPlacement, spec: dict, layout_recipes: list, bound, *,
                     out_dir: Path, project_name: str, k: int, seed: int,
                     route_nets=None) -> None:
    """SR-1453: the portfolio pass over the seed winner. Adopts a candidate only
    when its M5 key is strictly lower than the input's; records the pass
    either way so "was there a choice" is on the result."""
    import shutil

    from silkrein.layout.authoring.pcb.placement_portfolio import build_portfolio
    from silkrein.route.autorouter.engines import fab_key  # SR-1721: errors are a veto tier
    recipe = layout_recipes[0] if layout_recipes else None
    res = build_portfolio(best.pcb, spec, recipe, k=k, seed=seed, lock_refs=_ic_refs(bound),
                          route_nets=route_nets, work_dir=out_dir / f"{project_name}_portfolio")
    keys = {c.idx: c.m5_key for c in res.candidates if c.m5_key}
    summary = {"adopted": False, "candidate": None, "input_key": keys.get(0),
               "best_key": keys.get(res.best) if res.best is not None else None,
               "unique_poses": res.unique_poses, "router_separated": res.router_separated,
               "slate": res.slate, "reason": res.reason}
    if (res.ok and res.best not in (None, 0) and keys.get(0) is not None
            and fab_key(keys[res.best]) < fab_key(keys[0])):
        win = next(c for c in res.candidates if c.idx == res.best)
        dst = out_dir / f"{project_name}_portfolio.kicad_pcb"
        shutil.copy(win.pcb, dst)
        for ext in (".kicad_pro", ".kicad_dru"):
            side = Path(win.pcb).with_suffix(ext)
            if side.exists():
                shutil.copy(side, dst.with_suffix(ext))
        best.pcb = dst
        if win.placement_mean is not None:
            best.placement_mean = win.placement_mean
        summary.update(adopted=True,
                       candidate={"idx": win.idx, "tag": win.tag, "moves": win.moves,
                                  "placement_mean": win.placement_mean})
    best.portfolio = summary


_CARDINALS = ("N", "E", "S", "W")


def place_best_by_topology(
    spec: dict,
    layout_recipes: list,
    bound,
    *,
    out_dir: Path,
    project_name: str,
    part: str,
    extra_lib_symbols=None,
    n_seeds: int = 1,
    sides: "Optional[tuple]" = None,
    place_considerations: bool = True,
    refine_anneal: bool = False,
    select_by_routability: bool = False,
    routability_kwargs: Optional[dict] = None,
    **build_kwargs,
) -> Optional[BestPlacement]:
    """Best-of placement at the **topology** level, not just the seed level.

    The placer is a constructive heuristic + LOCAL refine: it hard-commits each
    companion to its natural IC edge (``_apply_relative_anchors``) and, with
    ``cluster_output_caps``, chains the output caps off the inductor and freezes
    them. So the better *arrangement* — e.g. the output caps tapped at the IC's
    output/sense pin instead of strung off the inductor — is NEVER a candidate the
    refine can reach (no move crosses the IC body). This enumerates the topology
    degrees of freedom the heuristic otherwise fixes:

    * ``cluster_output_caps`` ∈ {on, off}  — chain COUT off the inductor, OR let
      them fall to their own natural (output-pin) edge;
    * the **inductor's** ``side_hint`` ∈ {natural} ∪ cardinals  — which IC edge the
      power cluster anchors to.

    Each topology is built (× ``n_seeds`` refine seeds) and scored by
    :func:`score_layout_considerations` — the SAME rules the gold gate uses — and
    the best is kept (gold-free selection by the rules). On a part with no inductor
    companion the topology axes collapse and this reduces to ``place_best_by_rules``
    over the requested seeds.

    Returns a :class:`BestPlacement` whose ``topology`` is the winning
    ``(cluster_output_caps, inductor_side)`` and ``all_topologies`` the full spread.

    ``select_by_routability`` / ``routability_kwargs``: same OPT-IN lexicographic
    selection as :func:`place_best_by_rules` (SR-308) — candidate set doubles with a
    ``strip_unreliable_side_hints`` arm per (topology, seed), key = (acceptable,
    arbiter routability, intent score); ``True``/``"fr"`` = FR probe,
    ``"occupancy"`` = geometric corridor signal, ``"krt"`` =
    research-only KRT oracle. Spread entries grow to
    ``(cluster, side, seed, strip, score, routability_score)``.
    """
    import copy

    from silkrein.authoring.authoring import build_project
    from silkrein.layout.authoring.recipes.datasheet_intent import score_datasheet_intent

    recs = layout_recipes
    has_ind = any(c.get("role") == "inductor"
                  for r in recs if isinstance(r, dict)
                  for c in r.get("companions", []))
    side_set = (None,) + (sides or _CARDINALS) if has_ind else (None,)
    if has_ind:
        cluster_opts = (True, False)
    else:
        cluster_opts = (bool(build_kwargs.get("cluster_output_caps", False)),)
    build_kwargs.pop("cluster_output_caps", None)
    has_cons = bool(getattr(getattr(bound, "recipe", None), "layout_considerations", None))

    def _score(pcb: Path) -> "tuple[float, ConsiderationScore]":
        circ = parse_spec(spec, strict=True)
        if has_cons:
            s = score_layout_considerations(pcb, bound, circ, part=part)
            return (s.placement_mean or 0.0, s)
        s = score_datasheet_intent(pcb, bound, circ, part=part)
        return (s.placement_score or 0.0, s)

    arbiter = _arbiter_mode(select_by_routability)
    best: Optional[BestPlacement] = None
    best_key = None
    spread: list = []
    strip_arms = (False, True) if arbiter else (None,)
    for cluster in cluster_opts:
        for side in side_set:
            cand = [copy.deepcopy(r) for r in recs]
            for r in cand:
                if isinstance(r, dict):
                    for c in r.get("companions", []):
                        if c.get("role") == "inductor":
                            c["side_hint"] = side
            for seed in range(max(1, n_seeds)):
                for strip in strip_arms:
                    tag = f"{project_name}_c{int(cluster)}_{side or 'nat'}_s{seed}"
                    bk = dict(build_kwargs)
                    if strip is not None:
                        tag += "_strip" if strip else "_keep"
                        bk["strip_unreliable_side_hints"] = strip
                    # SR-710 / SR-1728: same as above — board-scoring sweep, board only.
                    res = build_project(
                        spec, out_dir / tag, project_name=project_name,
                        schematic=False, place_board=True,
                        layout_recipes=cand, extra_lib_symbols=extra_lib_symbols,
                        refine_seed=seed, cluster_output_caps=cluster,
                        place_considerations=place_considerations,
                        refine_anneal=refine_anneal, **bk)
                    pcb = Path(res["files"]["pcb"])
                    pm, sc = _score(pcb)
                    # (acceptable, score) — physical legality first (same as
                    # place_best_by_rules, unconditional since SR-1222) so the topology
                    # search can't pick a short/broadside board.
                    acceptable = _physical_quality(
                        pcb, bound, parse_spec(spec, strict=True), spec)
                    if arbiter:
                        krt_sort, krt = _routability_sort(pcb, routability_kwargs, arbiter)
                        spread.append((cluster, side, seed, strip, round(pm, 4),
                                       krt["score"] if krt.get("ok") else None))
                    else:
                        krt_sort, krt = 0.0, None
                        spread.append((cluster, side, seed, round(pm, 4)))
                    key = (acceptable, krt_sort, pm)
                    if best_key is None or key > best_key:
                        best_key = key
                        best = BestPlacement(
                            pcb=pcb, seed=seed, score=sc, placement_mean=pm,
                            all_seed_means=spread, topology=(cluster, side),
                            all_topologies=spread, strip_side_hints=strip,
                            routability=krt)
    if best is not None:
        best.all_seed_means = spread
        best.all_topologies = spread
    return best


__all__ = ["place_best_by_rules", "place_best_by_topology", "BestPlacement"]

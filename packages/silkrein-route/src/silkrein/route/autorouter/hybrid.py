"""Two-stage router pipelines: one router routes, a second finishes (SR-3389).

``krt_then_fr`` (:func:`.engines.route_krt_then_fr`) was the one hybrid arm.
With Trouting and GridLess registered as engines (SR-3283) there are more pairs
to try, and this module runs any of them the same way:

1. **Stage A** routes the whole board with its own engine
   (:func:`.engines.route_with_engine`) and is graded by KiCad's DRC.
2. **Rip-up.** The copper stage A ADDED on every net named by a net-new DRC
   error is taken off (a short, a clearance, a hole graze), so stage B can
   route those nets again. Copper the input board already had (stamped
   escapes, return vias) is never touched.
3. **Nothing left?** When stage A's board, after the rip-up, has no open
   connection and no error, it IS the result and stage B never runs.
4. **Stage B** finishes around stage A's copper, locked
   (:func:`.residual_route.lock_for_router`): Freerouting routes the open
   connections of a DSN whose locked copper is ``(type fix)`` (the
   ``krt_then_fr`` mechanism, so the same jar floor applies), KRT routes only
   the open nets with everything else pinned, Trouting runs with
   ``--keep-tracks`` (it keeps every existing track and via, routes only
   what is missing, and treats the kept copper as obstacles and as
   connection points: ``trouting/board.py`` at f8c9a95).
5. The locks are taken off again (SR-2106) and the board is graded against the
   CALLER's input, never stage A's.

The result says how much of stage A's copper survived stage B
(``first_copper_kept``) — the check that stage B honoured the fixed copper.

Budget: stage B is promised :data:`SECOND_RESERVE` of ``timeout_s`` (a share,
capped for Freerouting at :data:`.engines.FR_FINISH_TIMEOUT_S`), stage A gets
the rest, and stage B then runs on whatever stage A left unspent.

What the router bench measured on these pipelines is
``design/router_bench/2026-12-08-3389-hybrid-pipelines.md``.
"""
from __future__ import annotations

import re
import shutil
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from silkrein.core.cli import KiCadCli
from silkrein.core.keepout_zone_flags import reopen_areas, shut_areas

#: ``engine name: (stage A, stage B)``. ``krt_then_fr`` is not here: it is the
#: older built-in (:func:`.engines.route_krt_then_fr`) and keeps its own code.
HYBRIDS: dict[str, tuple[str, str]] = {
    "trouting_then_fr": ("trouting", "freerouting"),
    "trouting_then_krt": ("trouting", "krt"),
    "fr_then_trouting": ("freerouting", "trouting"),
    "krt_then_trouting": ("krt", "trouting"),
    "gridless_then_fr": ("gridless", "freerouting"),
    "gridless_then_trouting": ("gridless", "trouting"),
}

#: The share of ``timeout_s`` held back for stage B, by stage B's router.
#: Freerouting's finish is also capped at FR_FINISH_TIMEOUT_S (krt_then_fr's
#: rule); Trouting needs its 180 s deadline headroom (SR-3324) plus room to route.
SECOND_RESERVE: dict[str, float] = {"freerouting": 0.3, "krt": 0.3, "trouting": 0.5}
#: Stage B is not started with less than this left.
MIN_SECOND_S = 30.0

_NET_IN_DESC = re.compile(r"\[([^\]]+)\]")


def hybrid_engines() -> tuple[str, ...]:
    return tuple(HYBRIDS)


def _error_keys(report: dict | None) -> set[tuple]:
    from .route_verdict import is_routing_error  # #186: pad-only mask bridges are warnings
    return {(v.get("type"), tuple(sorted(str(i.get("description", ""))
                                         for i in v.get("items") or [])))
            for v in (report or {}).get("violations") or []
            if is_routing_error(v)}


def new_error_nets(before: dict | None, after: dict | None) -> list[str]:
    """Nets named by an ERROR violation of ``after`` that ``before`` (the
    input board's report) does not have. Sorted."""
    from .route_verdict import is_routing_error
    old = _error_keys(before)
    nets: set[str] = set()
    for v in (after or {}).get("violations") or []:
        if not is_routing_error(v):
            continue
        key = (v.get("type"), tuple(sorted(str(i.get("description", ""))
                                           for i in v.get("items") or [])))
        if key in old:
            continue
        for it in v.get("items") or []:
            nets.update(n for n in _NET_IN_DESC.findall(str(it.get("description", "")))
                        if n and n != "<no net>")
    return sorted(nets)


def open_nets(report: dict | None) -> list[str]:
    """Nets with an unconnected item in ``report``. Sorted."""
    nets: set[str] = set()
    for v in (report or {}).get("unconnected_items") or []:
        for it in v.get("items") or []:
            nets.update(n for n in _NET_IN_DESC.findall(str(it.get("description", "")))
                        if n and n != "<no net>")
    return sorted(nets)


def rip_up_added(input_text: str, routed_text: str, nets: list[str] | set[str]) -> tuple[str, int]:
    """``routed_text`` without the tracks, arcs and vias on ``nets`` that are
    not in ``input_text`` (compared by geometry, uuid and lock flag aside).
    Returns ``(text, blocks removed)``."""
    from .finish_adoption import (
        _block_net,
        _copper_spans,
        _drop_spans,
        _geometry,
        _net_names,
    )
    nets = set(nets)
    if not nets:
        return routed_text, 0
    had = {_geometry(input_text[a:b]) for a, b in _copper_spans(input_text)}
    names = _net_names(routed_text)
    drop = [(a, b) for a, b in _copper_spans(routed_text)
            if _block_net(routed_text[a:b], names) in nets
            and _geometry(routed_text[a:b]) not in had]
    return (_drop_spans(routed_text, drop) if drop else routed_text), len(drop)


def reusable(res: dict | None) -> bool:
    """Is ``res`` a board :func:`route_hybrid` can take as its stage A? (One
    with no DRC report is graded there.)"""
    return bool(res and res.get("ok") and res.get("pcb_out")
                and Path(res["pcb_out"]).exists())


def _stage_summary(res: dict) -> dict:
    keys = ("ok", "engine", "stage", "reason", "route_secs", "budget_s", "timed_out",
            "partial", "unconnected_after", "drc_unrun", "vias", "track_mm", "drc_errors_by_type",
            "hole_clearance_rule")
    return {k: res.get(k) for k in keys if k in res}


def _refusal(engine: str, second: str, fr_version: str | None) -> dict | None:
    """Refuse up front (before stage A spends anything) when stage B cannot run."""
    if second == "freerouting":
        from .engines import fr_fit_for_locked_copper
        fit, why = fr_fit_for_locked_copper(fr_version)
        if not fit:
            return {"ok": False, "engine": engine, "stage": "fr_unfit_for_locked_copper",
                    "reason": why, "fr_version": fr_version}
    return None


def _unavailable(engine: str, routers: tuple[str, str]) -> dict | None:
    """An external router of the pair that is not installed: a free census row."""
    from .base import get_backend
    from .external_arm import registered_engines
    for name in routers:
        if name in registered_engines():
            ok, why = get_backend(name).available()
            if not ok:
                return {"ok": False, "engine": engine, "stage": "unavailable",
                        "reason": f"{name}: {why}"}
    return None


def route_hybrid(
    pcb: Path | str,
    engine: str,
    *,
    out_pcb: Path | str,
    fr_route: Callable[[Path, Path, float], dict],
    krt_backend=None,
    krt_options: dict | None = None,
    route_nets: list[str] | None = None,
    timeout_s: float = 600.0,
    verify: bool = True,
    cli: KiCadCli | None = None,
    fr_version: str | None = None,
    allow_plane_layer_routing: bool = False,
    first_result: dict | None = None,
) -> dict:
    """Run the two-stage pipeline ``engine`` (a key of :data:`HYBRIDS`) on
    ``pcb`` into ``out_pcb``; see the module docstring. ``fr_route`` and
    ``fr_version`` are the caller's Freerouting call and jar version, as for
    :func:`.engines.route_with_engine`.

    The result is stage B's board graded against ``pcb`` (or stage A's when B
    was not needed), with ``stages`` (``first`` / ``second`` summaries),
    ``ripped`` (nets and blocks taken off), ``locked`` / ``first_copper_kept``
    and ``budget``. Stage A is always graded, even with ``verify=False``: its
    open nets and DRC errors decide the rip-up and whether B runs at all.

    ``first_result``: stage A already ran — ``best`` hands over its own arm of
    the same router on the same board (a graded result whose ``pcb_out``
    exists), so the pipeline costs only stage B there (``budget.first_reused``)."""
    from .engines import FR_FINISH_TIMEOUT_S, _copy_sidecars, grade_routed, route_with_engine
    first, second = HYBRIDS[engine]
    pcb = Path(pcb).resolve()
    out_pcb = Path(out_pcb)
    refused = _refusal(engine, second, fr_version) or _unavailable(engine, (first, second))
    if refused:
        return {**refused, "pcb_in": str(pcb)}
    cli = cli or KiCadCli()
    t0 = time.time()
    reserve = SECOND_RESERVE[second] * timeout_s
    if second == "freerouting":
        reserve = min(reserve, FR_FINISH_TIMEOUT_S)
    first_s = round(max(timeout_s - reserve, MIN_SECOND_S), 1)
    budget: dict[str, Any] = {"timeout_s": timeout_s, "first_s": first_s}
    out_pcb.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f"kicad_mcp_{engine}_") as td:
        work = Path(td)
        a_out = work / f"{pcb.stem}.{first}.kicad_pcb"
        if reusable(first_result):
            shutil.copy(first_result["pcb_out"], a_out)
            _copy_sidecars(pcb, a_out)       # #1130: stage B routes to the board's rules
            a, budget["first_reused"] = dict(first_result), True
        else:
            a = route_with_engine(pcb, first, out_pcb=a_out, fr_route=fr_route,
                                  krt_backend=krt_backend, krt_options=krt_options,
                                  route_nets=route_nets, timeout_s=first_s, verify=True,
                                  cli=cli, fr_version=fr_version,
                                  allow_plane_layer_routing=allow_plane_layer_routing)
        budget["first_wall_s"] = round(time.time() - t0, 1)
        base: dict[str, Any] = {"engine": engine, "pcb_in": str(pcb), "budget": budget,
                                "stages": {"first": _stage_summary(a)}}
        if not a.get("ok") or not a_out.exists():
            return {**base, "ok": False, "stage": "first",
                    "timed_out": bool(a.get("timed_out")), "reason": a.get("reason")
                    or f"{first} produced no board"}
        if a.get("drc_after") is None:       # a caller's fr_route run with verify=False
            a.update(grade_routed(pcb, a_out, cli, workdir=work))
        graded = a.get("drc_after") is not None
        if not graded:                       # #683: which nets are open is unknown
            base["warnings"] = [f"{second} not run: {first}'s board was not graded"]
        rip_nets = new_error_nets(a.get("drc_before"), a.get("drc_after"))
        text, removed = rip_up_added(pcb.read_text(errors="replace"),
                                     a_out.read_text(errors="replace"), rip_nets)
        if removed:
            a_out.write_text(text)
        base["ripped"] = {"nets": rip_nets, "blocks": removed}
        residual = sorted(set(open_nets(a.get("drc_after"))) | set(rip_nets))
        base["residual_nets"] = residual
        if not residual and not removed:
            return _first_is_final(a, a_out, pcb, out_pcb, base, cli, verify, work,
                                   allow_plane_layer_routing, **(
                                       {} if graded else {"stage": "first_not_graded"}))
        left = timeout_s - (time.time() - t0)
        second_s = min(left, FR_FINISH_TIMEOUT_S) if second == "freerouting" else left
        budget["second_s"] = round(second_s, 1)
        if second_s < MIN_SECOND_S:
            base["warnings"] = [f"{second} not run: {second_s:.0f}s left of timeout_s"]
            return _first_is_final(a, a_out, pcb, out_pcb, base, cli, True, work,
                                   allow_plane_layer_routing, stage="second_out_of_time")
        shut = shut_areas(a_out, rules_from=pcb)
        b = _run_second(second, a_out, out_pcb, work, residual=residual, fr_route=fr_route,
                        krt_backend=krt_backend, krt_options=krt_options,
                        timeout_s=second_s, cli=cli,
                        allow_plane_layer_routing=allow_plane_layer_routing, base=base)
        reopen_areas(out_pcb, shut)
        if b is None:
            return _second_failed(base, second, out_pcb)
        result = {**b, **base, "ok": True, "stage": f"{second}_finished_around_{first}",
                  "pcb_out": str(out_pcb), "route_secs": round(time.time() - t0, 1)}
        return _grade_final(result, pcb, out_pcb, cli, verify, work,
                            allow_plane_layer_routing, first_planes=a.get("plane_layers"))


def _run_second(second: str, a_out: Path, out_pcb: Path, work: Path, *, residual: list[str],
                fr_route, krt_backend, krt_options, timeout_s: float, cli,
                allow_plane_layer_routing: bool, base: dict) -> dict | None:
    """Stage B on stage A's (ripped) board, its copper locked; unlocks on the
    way out. Returns stage B's raw result, or ``None`` when it failed."""
    from .engines import _copy_sidecars, route_krt
    from .external_arm import route_external
    from .residual_route import lock_for_router, unlock_copper
    locked = work / f"{a_out.stem}.locked.kicad_pcb"
    shutil.copy(a_out, locked)
    _copy_sidecars(a_out, locked)
    # KRT rips and re-routes the nets it is given; the others stay pinned
    locks = lock_for_router(locked, exclude_nets=residual if second == "krt" else ())
    base["locked"] = len(locks)
    t0 = time.time()
    if second == "freerouting":
        b = fr_route(locked, out_pcb, timeout_s)
    elif second == "krt":
        b = route_krt(locked, out_pcb=out_pcb, krt_backend=krt_backend,
                      krt_options={**(krt_options or {}),
                                   **({"allow_plane_layer_routing": True}
                                      if allow_plane_layer_routing else {})},
                      route_nets=residual, timeout_s=timeout_s, verify=False, cli=cli)
    else:
        b = route_external(locked, second, out_pcb=out_pcb, route_nets=None,
                           timeout_s=timeout_s, verify=False, cli=cli,
                           allow_plane_layer_routing=allow_plane_layer_routing)
    b = dict(b or {})
    b.setdefault("route_secs", round(time.time() - t0, 1))
    base["stages"]["second"] = _stage_summary({**b, "engine": second})
    if not b.get("ok") or not out_pcb.exists():
        if out_pcb.exists():        # refused, or KRT's copy of its input: not with our locks
            unlock_copper(out_pcb, locks)
        return None
    released = unlock_copper(out_pcb, locks)
    base["first_copper_kept"] = {"locked": len(locks), "found_after": released,
                                 "all_kept": released == len(locks)}
    return b


def _second_failed(base: dict, second: str, out_pcb: Path) -> dict:
    """The pipeline's result when stage B failed. A refusal keeps its own stage."""
    from .route_verdict import came_with_board, stopped_with_board
    told = base["stages"]["second"]
    refused = stopped_with_board(told, out_pcb)
    graded = ("unconnected_after", "drc_errors_by_type", "drc_unrun")
    came = came_with_board(told) and out_pcb.exists()
    return {**base, "ok": False, "stage": told["stage"] if refused else "second",
            "timed_out": bool(told.get("timed_out")),
            "reason": told.get("reason") or f"{second} produced no board",
            **({"pcb_out": str(out_pcb), **{k: told[k] for k in graded if k in told}}
               if came else {})}


def _first_is_final(a: dict, a_out: Path, pcb: Path, out_pcb: Path, base: dict, cli,
                    verify: bool, work: Path, allow_plane_layer_routing: bool,
                    stage: str = "first_complete_second_skipped") -> dict:
    """Stage A's board is the result (nothing open, or no time for B)."""
    from .engines import _copy_sidecars
    shutil.copy(a_out, out_pcb)
    _copy_sidecars(pcb, out_pcb)
    result = {**a, **base, "ok": True, "stage": stage, "pcb_out": str(out_pcb)}
    return _grade_final(result, pcb, out_pcb, cli, verify and bool(base.get("ripped", {})
                                                                   .get("blocks")),
                        work, allow_plane_layer_routing)


def _grade_final(result: dict, pcb: Path, out_pcb: Path, cli, verify: bool, work: Path,
                 allow_plane_layer_routing: bool, first_planes: dict | None = None) -> dict:
    """Grade against the caller's board and re-read the plane-layer block
    (stage B's own was counted against stage A's board; ``first_planes`` is
    stage A's, whose copper is on the board too)."""
    from .engines import _copy_sidecars, _warn_plane_tracks, grade_routed
    from .plane_layers import detect_plane_layers, plane_layer_report, stages_verdict
    _copy_sidecars(pcb, out_pcb)
    if verify:
        result.update(grade_routed(pcb, out_pcb, cli, workdir=work))
    result["plane_layers"] = plane_layer_report(
        detect_plane_layers(pcb), pcb, out_pcb, allow_routing=allow_plane_layer_routing,
        **stages_verdict(first_planes, result.get("plane_layers")))
    _warn_plane_tracks(result)
    return result

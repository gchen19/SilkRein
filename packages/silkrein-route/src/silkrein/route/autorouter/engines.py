"""Routing engines as first-class arms, and a per-board winner (SR-1451).

Until SR-1451 the production route was Freerouting, with KiCadRoutingTools
allowed only to *finish* FR's residual (:mod:`cooperative`) or *diagnose*.
That policy was set on KRT 0.15.11 (June 2026). The 2026-09-06 bench
(``design/router_bench/2026-09-06.md``) re-measured it on KRT 0.22.0 held to
the board's own rules: parity on six golds, a win on bq25622 (1 unconnected vs
FR's 3) and tps546c23 (4 vs 6), a loss on tps65263 (6 vs 4), and adp5052 hinging
on one rule KRT does not model. No engine wins everywhere, so the honest
design is not a flag-day swap but **the same board through each engine, judged
by KiCad's DRC in place, and the better board kept** — the M5 key
``(unconnected, DRC errors, vias, track mm)`` that ``placement_suite`` and the
``SR-1045`` ledger already treat as routability truth.

Three arms, one grader, one selector:

* ``freerouting`` — :func:`orchestrator.autoroute` exactly as today (DSN/SES,
  margin pad, cooperative finish, SI/isolation gates). Nothing here changes it.
* ``krt`` — KRT routes the whole board natively (``--escalation board``, the
  project file staged beside the output, zones refilled — SR-1450), then the
  same before/after DRC verdict the FR path reports.
* ``krt_then_fr`` — the inverse of :func:`cooperative.cooperative_route`: KRT
  routes first, every track and via it laid is ``(locked yes)``, and
  Freerouting routes the residual around that copper (the DSN export turns
  locked copper into ``(type fix)``; the SES import preserves it — the
  mechanism ``cooperative_route_netclass`` stage 3 verified).
* ``krt_guarded`` — ``krt`` with ``hole_clearance_guard`` on (SR-1455/SR-1529):
  a per-net clearance map that keeps KRT's via-in-pad vias off foreign
  copper-to-hole. Bench 2026-09-13 (``design/router_bench/2026-09-13-1529-krt-guarded.md``):
  DRC errors to 0 on all four frontier boards, but open nets up on three —
  on the M5 key it wins tps65263 only (6u/0e vs 6u/4e). So it is an ARM the
  selector arbitrates (opt-in via ``best_arms``), not a default of ``krt``.
  Since #1018 ``krt`` holds the board's hole clearance too, by a rule KRT routes to
  (:mod:`.krt_hole_rule`): fewer open nets than the guard on 4 of 14 boards, more on 2.
* ``best`` — run a list of arms (default: :data:`DEFAULT_BEST_ARMS`)
  on the SAME input and keep the board with the lowest
  :func:`fab_key` — the M5 key behind a DRC-error VETO tier (SR-1721): a board with
  zero DRC errors beats any board with errors, however many nets it leaves open.
  The result is the
  winner's, plus ``engine_chosen`` and an
  ``engines`` census (every arm's key, so a caller can see how close it was
  and why a loser lost — ``drc_errors_by_type`` per arm).
  Every arm of one call sees the same pass-cap memo and no two arms share a
  memo key (the ``krt_then_fr`` finish routes a KRT-locked DSN), but the
  Freerouting arm's key is the plain route's: a board routed before runs that
  arm capped, faster, with more time for its finish — and the KRT arms'
  budgets scale with its wall. The census names it per arm (``pass_cap``,
  SR-2971); pin the memo (:func:`.fr_pass_cap.pinned`) to compare two calls.

The verdict is never a router's own summary. KRT 0.22 reports ``failed: 0``
on bq25622 under its default escalation while KiCad counts 23 violations; a
Freerouting SES can import clean and leave a plane-tied pad open until the
zones are refilled. Every arm here is graded the one way the bench grades:
``kicad-cli pcb drc`` in place, after a refill, against the board's own rules.
"""
from __future__ import annotations

import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from silkrein.core.arc_geometry import arc_circle
from silkrein.core.cli import KiCadCli

from ..router_settings import running
from .orchestrator import (
    _has_copper_pour,
    keep_route_artifacts,
)
from .routability import KiCadRoutingToolsBackend
from .route_verdict import (
    STOPPED_WITH_BOARD,
    graded_result,
    is_routing_error,
    stopped_with_board,
)

ENGINES = ("freerouting", "krt", "krt_guarded", "krt_then_fr", "best")
#: What ``best`` runs unless told otherwise. ``krt_then_fr`` joined in SR-1527,
#: when it won tps65263 on the bare M5 key in 2 of 4 runs (3 open / 4 errors vs
#: FR 2.2.4's 4 / 0; measured 2026-09-11 on Freerouting 2.4.1) and tied KRT on
#: bq25622. Under SR-1721's fab key that tps65263 board is VETOED (errors), so its
#: recorded standing is the bq25622 tie. It stays because it is free where it
#: cannot run: on a jar below :data:`FR_LOCKED_COPPER_MIN_VERSION` it refuses in
#: milliseconds and the census marks it ``skipped``. SR-2117 (2026-10-30, pinned
#: 2.5.0): it now runs — 8 open over the 10-board bench but with KRT's
#: ``hole_clearance`` grazes on three boards, so the fab veto discards it there;
#: under ``best`` it costs 5-85 s and, with the via-menu fix, has not been the chosen arm on
#: bq25622 / lmr33630 / tps65263 (design/router_bench/2026-10-30-2117-fr250.md).
#: ``trouting`` (SR-3283, 2026-12-06 bench, design/router_bench/2026-12-06-3283-external-routers.md):
#: zero net-new DRC errors on all 10 boards it finished and the winning fab key on
#: adp5052 (0 open vs FR 3), tps65263 (1 vs 2) and tps61235 (tie on opens and vias,
#: 43 vs 53 mm). It costs 5 s on a small board and 2.5-10 min on 4 cores on a
#: 30+ part one, so it is the slowest arm; where it is not installed
#: (``.github/provision_trouting.py``) the census row is ``unavailable`` in ms.
#: SR-3323: ``--plane-layers`` (SR-147) makes ``--plane-cost`` price the board's
#: plane layers, not Trouting's own guess (B.Cu on 8 of the 11 bench boards).
#: ``gridless`` is NOT a default (SR-3388, design/router_bench/2026-12-08-3388-gridless-best-arm.md):
#: it clears the zero-error bar on lm2662 and tps25810, but only on tie-breakers
#: (2.7 mm less track; one via less for 15.7 mm more), costs up to 470 s on
#: solar_charger, and where Trouting has no board it would win solar_charger's
#: all-errored tier with 5 open / 288 errors / 10 shorts over KRT's 14 / 81 / 0.
#: Pass it in ``best_arms`` to opt in.
#: ``trouting_then_krt`` (SR-3389, design/router_bench/2026-12-08-3389-hybrid-pipelines.md):
#: KRT finishes the nets Trouting leaves open, Trouting's copper pinned. It gave the
#: first 0 open / 0 error tps65263 board (3 of 3 runs; every single arm leaves 1-4
#: open there) and moved no other pick. It must come after ``trouting``: ``best``
#: then starts it from that arm's board (``_route_arm``), so it costs a DRC plus a
#: KRT finish of seconds, not a second Trouting run.
DEFAULT_BEST_ARMS = ("freerouting", "krt", "krt_then_fr", "trouting", "trouting_then_krt")


def known_engines() -> tuple[str, ...]:
    """Every value ``engine=`` accepts: the built-in arms, then each router
    registered with :func:`~.base.register_backend` (SR-3283 — the
    :mod:`.external` built-ins and ``$SILKREIN_ROUTERS``). An external engine
    joins :data:`DEFAULT_BEST_ARMS` only after the router bench shows it winning
    a board with zero net-new DRC errors (``trouting`` has). That bar is
    necessary, not sufficient: ``gridless`` clears it and stays out (SR-3388).
    Until then pass it in ``best_arms``."""
    from .external_arm import registered_engines
    from .hybrid import hybrid_engines
    return ENGINES + hybrid_engines() + registered_engines()
#: The first Freerouting release whose ``PolylineTrace.combine`` is iterative.
#: Below it (2.2.4, the jar KiCad's PCM ships) a DSN carrying ``(type fix)``
#: wires — exactly what KRT's locked copper exports as — recurses until the
#: JVM's stack overflows, over and over, for the whole timeout (upstream
#: freerouting#759, fixed by freerouting#764 on 2026-08-03; the fix commit is
#: an ancestor of v2.3.0). Measured 2026-09-11 (``$S/e1527``, recorded in
#: ``design/router_bench/2026-09-11-1527-krt-then-fr.md``): 2.2.4 timed out
#: at 180 s on tps65263 and bq25622 with 25 passes, with 1 pass, and with the
#: seven coincident return vias de-duplicated — the ``duplicate via skipped``
#: line was a red herring; 2.4.1 finished both in 82 s / 24 s.
FR_LOCKED_COPPER_MIN_VERSION = (2, 3, 0)
#: Cap on the Freerouting finish inside ``krt_then_fr`` (see its docstring).
FR_FINISH_TIMEOUT_S = 180.0

#: SR-2186 — the KRT arms' wall clock. Measured on rp2040_min (40 parts, QFN-56,
#: KRT 0.22.1, 2026-10-22): the main pass is done in ~18 s and the per-net
#: rescue then grinds 41 candidates at 5-35 s each; ``krt`` hit the 600 s wall
#: with no board, and ``best`` paid all 600 s for an arm it discarded beside a
#: ~150 s Freerouting arm. Under ``best`` a KRT arm that runs after a graded
#: Freerouting arm gets ``min(timeout_s, max(KRT_ARM_MIN_S, min(KRT_ARM_FR_MULT
#: x that arm's wall, KRT_ARM_MAX_SHARE x timeout_s)))``: KRT wins its boards in
#: seconds (bq25622 9.8 s vs FR 21 s, bench 2026-09-05), so three times FR's
#: wall is room to win, not to grind. The share cap is there because FR's wall
#: moves with box load — the same rp2040_min FR arm took 593 s at load ~35
#: (2026-10-22), and 3x that would hand KRT the whole timeout again.
KRT_ARM_FR_MULT = 3.0
KRT_ARM_MAX_SHARE = 0.5
KRT_ARM_MIN_S = 240.0
#: SR-2186 — inside any KRT run, this share of ``timeout_s`` is held back for a
#: fallback run when the full-effort run times out with no board: KRT's own
#: rescue and terminal-escalation passes off (its env knobs, KRT unchanged).
#: On rp2040_min that run writes its board at ~88 s. Below KRT_FALLBACK_MIN_S
#: of reserve there is no fallback and the full run gets the whole timeout.
KRT_FALLBACK_SHARE = 0.3
KRT_FALLBACK_MIN_S = 60.0
#: SR-2731 — the reserve is sized from the main pass's own speed once the full
#: run has timed it (``main_pass_s``, read off KRT's log). The fallback is
#: stopped the moment ITS main pass ends (SR-2566), so it needs roughly that main
#: pass again plus slack for box load and for a Phase 3 net already under way
#: when it looks: KRT_FALLBACK_MAIN_PASS_MULT x ``main_pass_s``, never under
#: KRT_FALLBACK_MIN_S, never over the 30 % it started as. The full run gets the
#: rest. On bga216 (``timeout_s=900``, main pass 11-36 s) that keeps 60-108 s
#: back instead of 270 s; a main pass over 0.1 x ``timeout_s`` keeps it all.
KRT_FALLBACK_MAIN_PASS_MULT = 3.0
#: #980 — KRT 0.25.1's plan of the nets together is off here as well. It comes before
#: the main pass and can take minutes (~230 s on rp2040_min). Our KRT stops it at the
#: time limit, but this run only has to bring a board back: without the plan that takes
#: 5-10 s on that board.
KRT_FALLBACK_ENV = {"KICAD_NET_RESCUE": "0", "KICAD_TERMINAL_ESCALATION": "0",
                    "KICAD_PLAN_TOGETHER": "0"}

#: Lower is better. ``unconnected`` first (an open net is a board that does
#: not work), then DRC errors (a board the fab rejects), then vias, then
#: track length — the ledger's tie-breakers, in the ledger's order. This is the
#: CENSUS key; selection ranks by :func:`fab_key`, which puts a veto in front.
M5Key = tuple[int, int, int, float]
FabKey = tuple[bool, int, int, int, float]


def fab_key(m5: M5Key | list) -> FabKey:
    """The SELECTION key (SR-1721): ``(has_drc_errors, *m5)``, lower is better.

    The plain M5 key ranked one open net above any number of DRC errors, so
    ``best`` could hand back a board the fab rejects while a clean one existed:
    adp5052 KRT 2 open / 16 ``hole_clearance`` over FR 7 / 0 (bench 2026-09-06),
    tps65263 ``krt_then_fr`` 3 / 4 over FR 4 / 0 on the 2.4.1 jar (SR-118). An open
    net is VISIBLE — it is in the result, and a finish pass or a hand route closes
    it. A copper-to-hole graze is not, and it fails at the fab. So the errors are
    a veto tier, not a tie-breaker: among error-free boards the M5 order is
    unchanged, and when EVERY arm has errors they still compete on the M5 order.
    Everything that picks a routed board by M5 uses this key (``select_best``,
    the SR-1453 portfolio's ranking and ``place_best``'s adoption)."""
    unc, errs, vias, track = m5
    return (int(errs) > 0, int(unc), int(errs), int(vias), float(track))


def fr_fit_for_locked_copper(version: str | None) -> tuple[bool, str]:
    """``(fit, why)`` — may this Freerouting be handed a board whose copper is
    locked? An unparsable / unknown version is let through (the finish is
    bounded by :data:`FR_FINISH_TIMEOUT_S` either way); a parsed version below
    :data:`FR_LOCKED_COPPER_MIN_VERSION` is refused with the upstream trail."""
    from .routability import _version_tuple
    v = _version_tuple(version or "")
    if v and v < FR_LOCKED_COPPER_MIN_VERSION:
        floor = ".".join(str(x) for x in FR_LOCKED_COPPER_MIN_VERSION)
        return (False, (
            f"Freerouting {version} recurses forever in PolylineTrace.combine on a DSN "
            f"with existing (fixed) wiring — upstream freerouting#759, fixed in {floor} "
            f"(freerouting#764). Point FREEROUTING_JAR at a {floor}+ jar for this arm."))
    return True, ""


def _copy_sidecars(src_pcb: Path, dst_pcb: Path) -> None:
    for ext in (".kicad_pro", ".kicad_dru"):
        s = src_pcb.with_suffix(ext)
        if s.exists() and not dst_pcb.with_suffix(ext).exists():
            shutil.copy(s, dst_pcb.with_suffix(ext))


def _count_copper(pcb: Path) -> tuple[int, float]:
    """``(vias, track_mm)`` read off the board text — the ledger's two
    continuous tie-breakers. Arcs count by their length (SR-3283: Topola and
    GridLess lay arcs, and a chord-free count read them as 0 mm)."""
    import math
    import re
    txt = pcb.read_text(errors="replace")
    vias = len(re.findall(r"\(via\s", txt))
    num = r"(-?[\d.]+)"
    seg = re.compile(rf"\(segment\s*\(start {num} {num}\)\s*\(end {num} {num}\)")
    length = sum(math.hypot(float(m.group(3)) - float(m.group(1)),
                            float(m.group(4)) - float(m.group(2)))
                 for m in seg.finditer(txt))
    arc = re.compile(rf"\(arc\s*\(start {num} {num}\)\s*\(mid {num} {num}\)\s*"
                     rf"\(end {num} {num}\)")
    length += sum(_arc_length(*(float(v) for v in m.groups())) for m in arc.finditer(txt))
    return vias, round(length, 2)


def _arc_length(x1: float, y1: float, xm: float, ym: float, x2: float, y2: float) -> float:
    """Length of the circular arc start→mid→end (the chord sum when collinear)."""
    import math
    arc = arc_circle((x1, y1), (xm, ym), (x2, y2))
    if arc is None:
        return math.hypot(xm - x1, ym - y1) + math.hypot(x2 - xm, y2 - ym)
    # start == end is a whole turn, 2 pi r: the length KiCad's DRC reports for
    # such an arc track (SR-3346)
    return arc.length


def m5_key(result: dict) -> M5Key | None:
    """The selection key of one arm's result, or ``None`` when the arm did not
    produce a graded board (``ok`` False with no ``drc_after``, or ``verify``
    off). ``None`` never wins."""
    if not result.get("ok") and not result.get("drc_after"):
        return None
    after = result.get("drc_after") or {}
    if not after and result.get("unconnected_after") is None:
        return None
    unconnected = result.get("unconnected_after")
    if unconnected is None:
        unconnected = len(after.get("unconnected_items", []) or [])
    errors = sum((result.get("drc_errors_by_type") or {}).values()) if result.get(
        "drc_errors_by_type") is not None else sum(
        1 for v in after.get("violations", []) if is_routing_error(v))
    vias, track = result.get("vias"), result.get("track_mm")
    if vias is None or track is None:
        out = result.get("pcb_out")
        if out and Path(out).exists():
            vias, track = _count_copper(Path(out))
        else:
            vias, track = 0, 0.0
    return (int(unconnected), int(errors), int(vias), float(track))


def plane_veto(result: dict) -> bool:
    """SR-3323 — does this arm's board carry signal tracks on a plane layer the
    caller did not open (``allow_plane_layer_routing`` off)?

    Freerouting and KRT are held off the plane layers (SR-1824), so for them this
    is 0 unless the caller opted in. An external router is only priced off them
    (Trouting's ``--plane-cost``) or not steered at all, and KiCad's DRC does
    not see a track that splits a pour: the pour refills around it. Before
    SR-3323 Trouting's solar_charger board, with ~950 mm of signal in its two
    planes, was ``best``'s pick on a clean DRC."""
    rep = result.get("plane_layers") or {}
    return bool(rep.get("signal_segments_on_plane_layers")) and not rep.get(
        "allow_plane_layer_routing")


def selection_key(key: M5Key, result: dict) -> FabKey:
    """:func:`fab_key` with the veto widened to a plane cut (SR-3323): a board
    that splits a plane is not fab-ready either, so it loses to any arm with
    neither DRC errors nor plane cuts, and vetoed arms still compete on M5.
    So does a board the isolation check would not pass."""
    fk = fab_key(key)
    refused = result.get("stage") in STOPPED_WITH_BOARD
    return (fk[0] or plane_veto(result) or refused, *fk[1:])


def select_best(results: dict[str, dict]) -> tuple[str | None, dict[str, Any]]:
    """``(winner, census)`` over ``{engine: result}``, by :func:`selection_key`.
    The census carries every arm's key (or the reason it has none) and is what
    the caller reports — a selection nobody can audit is a memo."""
    census: dict[str, Any] = {}
    best: tuple[str | None, FabKey | None] = (None, None)
    for name, res in results.items():
        key = m5_key(res)
        ungraded = res.get("drc_unrun") if key is None else None
        census[name] = {
            "m5_key": list(key) if key else None,
            # SR-1721: an arm with DRC errors loses to any error-free arm.
            "fab_veto": bool(key and key[1] > 0),
            # an arm that refused before routing (e.g. ``krt_then_fr`` on a jar
            # below FR_LOCKED_COPPER_MIN_VERSION) is SKIPPED, not a failed route.
            "skipped": res.get("stage") in ("fr_unfit_for_locked_copper",
                                            "skipped_krt_timed_out"),
            "ok": bool(res.get("ok")),
            "stage": res.get("stage"),
            "reason": (res.get("reason") or (res.get("backend_result") or {}).get("reason")
                       or ungraded),
            # #683: routed, but its DRC gave no report — excluded, never read as 0u/0e
            "ungraded": ungraded,
            "unconnected": key[0] if key else None,
            "drc_errors": key[1] if key else None,
            "drc_errors_by_type": res.get("drc_errors_by_type"),
            # SR-1903: the verdict per arm — ``ok`` is only "the arm produced a board".
            "drc_clean": None if ungraded else bool(key and key[0] == 0 and key[1] == 0),
            "vias": key[2] if key else None,
            "track_mm": key[3] if key else None,
            "route_secs": res.get("route_secs"),
            # SR-2971: a Freerouting arm launched under a remembered pass cap ran a
            # shorter search and left more time for its finish than a first route
            # of the same board — box history, so it is reported beside the key.
            "pass_cap": res.get("pass_cap"),
            # SR-1824: tracks on the board's plane layers (0 unless opted in).
            "signal_segments_on_plane_layers": (res.get("plane_layers") or {}).get(
                "signal_segments_on_plane_layers"),
            # SR-3323: those tracks without the opt-in veto the arm like DRC errors.
            "plane_veto": plane_veto(res),
        }
        if key is not None and (best[1] is None or selection_key(key, res) < best[1]):
            best = (name, selection_key(key, res))
    return best[0], census


# --------------------------------------------------------------------------
# the KRT-native arm and its grader
# --------------------------------------------------------------------------

def grade_routed(pcb_in: Path, pcb_out: Path, cli: KiCadCli, *, workdir: Path) -> dict:
    """The orchestrator's verdict for a board some engine other than the DSN
    path produced: before/after DRC in place, refill first when the board has
    a pour, ``drc_delta`` + the SR-1229 verdict keys."""
    drc_before = cli.drc(pcb_in, report_path=workdir / "before.drc.json",
                         schematic_parity=False, rules_from=pcb_in)
    from silkrein.core.zone_fill_transplant import refill_and_drc  # SR-2718: keep untouched fills
    drc_after, extra = refill_and_drc(cli, pcb_out, baseline=pcb_in, rules_from=pcb_in,
                                      report_path=workdir / "after.drc.json",
                                      before_report=drc_before.report,
                                      refill=_has_copper_pour(pcb_out))
    out: dict[str, Any] = graded_result(drc_before, drc_after)[0]   # #683: None, not clean
    out.update(extra)                    # refill_renetted_vias (SR-1753), zone_fill_transplant
    vias, track = _count_copper(pcb_out)
    out.update(vias=vias, track_mm=track)
    return out


def _warn_plane_tracks(result: dict) -> None:
    """SR-1824 — the warning the FR arm carries, for the KRT arms: signal tracks
    on a plane layer, named once in ``warnings``."""
    from .plane_layers import plane_layer_warning
    warn = plane_layer_warning(result.get("plane_layers") or {})
    if warn and warn not in (result.get("warnings") or []):
        result.setdefault("warnings", []).append(warn)


def route_krt(
    pcb: Path | str,
    *,
    out_pcb: Path | str,
    krt_backend: KiCadRoutingToolsBackend | None = None,
    krt_options: dict | None = None,
    route_nets: list[str] | None = None,
    timeout_s: float = 600.0,
    verify: bool = True,
    cli: KiCadCli | None = None,
    timeout_fallback: bool = True,
) -> dict:
    """KRT routes the whole board (SR-1450's backend: ``--escalation board``,
    project staged, refilled), graded like the FR path. ``krt_options`` are
    :meth:`KiCadRoutingToolsBackend.route_pcb`'s (grid_step 0.05, max_ripup 8,
    escalation \"board\" by default), plus ``confirm_pour_traces`` (SR-2802, off):
    ``True`` or a width in mm lays a thin confirming trace through every
    pour-served net and keeps it, reported under ``pour_confirm``.

    **A timeout still returns a board when one can be had (SR-2186).** The
    full-effort run gets ``timeout_s`` minus a reserve of
    :data:`KRT_FALLBACK_SHARE` (none below :data:`KRT_FALLBACK_MIN_S`). If it
    is killed after KRT wrote the board, that board comes back (``partial``).
    If it is killed before any write, a second run with
    :data:`KRT_FALLBACK_ENV` (rescue, terminal escalation and plan off, on top of the
    caller's ``krt_env``) gets the reserve, and ITS board comes back. Either way
    the board is graded by KiCad's DRC like any other, so ``unconnected_after``
    is honest, and the result carries ``timed_out`` / ``partial`` / ``timeout_fallback`` /
    ``krt_progress`` (the phase the full run was in when it was cut). With no
    board at all the result is ``ok: False``, ``stage: "krt_timed_out"``.

    **Both runs are asked to stop before they are killed (SR-2566).** KRT writes
    the board only at the end of a run, so a kill in a late phase (the
    multi-point taps, the rescue, the terminal escalation) used to throw away
    a main pass that had routed most nets. Each run gets KRT's stop file a
    grace before its deadline (``checkpoint_stop``,
    :func:`~kicad_mcp.autorouter.krt_run.stop_after_s`); KRT then skips what
    is left and writes. A full run can still overrun the grace — Phase 3
    only stops between nets, and one BGA net's rip-up cascade took 198 s —
    so the fallback is asked to stop the moment its main pass ends
    (``"main_pass"``): its job is to bring back the main pass's board.
    ``checkpoint_stop`` on the result says when the file was touched, the
    phase KRT stopped before, and the main pass's own wall.
    ``krt_options={"checkpoint_stop": False}`` turns it off.

    **The split follows the main pass (SR-2731).** The 70/30 split is where the
    full run starts. Once its main pass is over, the reserve shrinks to
    :data:`KRT_FALLBACK_MAIN_PASS_MULT` x ``main_pass_s`` (at least
    :data:`KRT_FALLBACK_MIN_S`) and the full run's deadline, and its stop,
    move out by the difference; a fallback, if it still runs, gets what is
    left of ``timeout_s``. ``budget_split`` on the result records it. The
    total stays ``timeout_s``."""
    import time
    pcb = Path(pcb).resolve()
    out_pcb = Path(out_pcb)
    krt = krt_backend or KiCadRoutingToolsBackend()
    ok, reason = krt.available()
    if not ok:
        return {"ok": False, "engine": "krt", "backend": krt.name, "reason": reason}
    cli = cli or KiCadCli()
    opts = {"grid_step": 0.05, "max_ripup": 8, "checkpoint_stop": True}
    opts.update(krt_options or {})
    confirm_pour = opts.pop("confirm_pour_traces", False)            # SR-2802
    out_pcb.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    reserve = KRT_FALLBACK_SHARE * timeout_s
    if not timeout_fallback or reserve < KRT_FALLBACK_MIN_S:
        reserve = 0.0
    primary_s = round(timeout_s - reserve, 1)
    primary_opts = {**opts, **_reserve_follows_main_pass(timeout_s, reserve)}
    br = krt.route_pcb(pcb, out_pcb, nets=route_nets, options=primary_opts,
                       timeout_s=primary_s)
    primary_stats = br.stats or {}
    split = _budget_split(timeout_s, primary_s, primary_stats)
    primary_s, reserve = split["primary_s"], split["reserve_s"]
    fallback: dict[str, Any] | None = None
    if reserve and not br.ok and primary_stats.get("timed_out"):
        fallback = {
            "why": (f"the full-effort run was cut at {primary_s}s with no board written "
                    f"({br.reason}); re-run with KRT's rescue, terminal escalation and plan "
                    f"off for the {round(reserve, 1)}s reserve, stopped and written "
                    f"the moment its main pass ends"),
            "primary_budget_s": primary_s, "budget_s": round(reserve, 1),
            # #632: the caller's own KRT knobs stay on, bar the three this run is about
            "env": {**(opts.get("krt_env") or {}), **KRT_FALLBACK_ENV},
            "primary_progress": primary_stats.get("krt_progress"),
        }
        fb_opts = {**opts, "krt_env": dict(fallback["env"])}
        if fb_opts.get("checkpoint_stop"):
            # SR-2566: the fallback's job is A board — the main pass's, written
            # the moment it ends, not a second run of the passes that cut the first
            fb_opts["checkpoint_stop"] = "main_pass"
        br = krt.route_pcb(pcb, out_pcb, nets=route_nets, options=fb_opts,
                           timeout_s=round(reserve, 1))
        fallback.update(ok=bool(br.ok), timed_out=bool((br.stats or {}).get("timed_out")),
                        partial=bool((br.stats or {}).get("partial")),
                        checkpoint_stop=(br.stats or {}).get("checkpoint_stop"))
    stats = br.stats or {}
    _copy_sidecars(pcb, out_pcb)
    result: dict[str, Any] = {
        "ok": bool(br.ok), "engine": "krt", "backend": krt.name,
        "backend_version": krt.version, "backend_result": br.to_dict(),
        "pcb_in": str(pcb), "pcb_out": str(out_pcb),
        "route_secs": round(time.time() - t0, 1),
        "escalation": (br.stats or {}).get("escalation"),
        "design_rules": (br.stats or {}).get("design_rules"),
        "sub_rule_rescued": (br.stats or {}).get("sub_rule_rescued"),
        "hole_clearance_guard": (br.stats or {}).get("hole_clearance_guard"),
        "hole_clearance_rule": (br.stats or {}).get("hole_clearance_rule"),   # #1018
        # SR-1824: plane layers, whether KRT was kept off them, tracks added there.
        "plane_layers": (br.stats or {}).get("plane_layers"),
        # SR-2186: was the full-effort run cut, and is this board its last word?
        "budget_s": timeout_s,
        "timed_out": bool(primary_stats.get("timed_out")),
        "partial": bool(stats.get("partial")) or fallback is not None,
        "timeout_fallback": fallback,
        "krt_progress": primary_stats.get("krt_progress"),
        # SR-2566: the full run's stop request — due / touched / taken, before what
        "checkpoint_stop": primary_stats.get("checkpoint_stop"),
        # SR-2731: how timeout_s was split, and whether the main pass moved it
        "budget_split": split,
    }
    if not br.ok:
        result["reason"] = br.reason
        if result["timed_out"]:
            result["stage"] = "krt_timed_out"
            if fallback:
                result["reason"] = (f"KRT timed out: full-effort run cut at {primary_s}s "
                                    f"with no board, and the no-rescue fallback "
                                    f"({round(reserve, 1)}s) produced none either: {br.reason}")
        return result
    if result["partial"]:
        result.setdefault("warnings", []).append(
            "KRT did not finish inside its budget: this is a PARTIAL board ("
            + _partial_board_source(fallback, stats)
            + "), graded as it stands — see timeout_fallback / krt_progress / "
              "checkpoint_stop.")
    _warn_plane_tracks(result)
    if confirm_pour:
        result["pour_confirm"] = _confirm_pour_traces(pcb, out_pcb, krt, cli, confirm_pour)
    if verify:
        with tempfile.TemporaryDirectory(prefix="kicad_mcp_krt_grade_") as td:
            result.update(grade_routed(pcb, out_pcb, cli, workdir=Path(td)))
    pro = out_pcb.with_suffix(".kicad_pro")
    if pro.exists():
        result["pro_out"] = str(pro)
    return result


def _confirm_pour_traces(pcb: Path, out_pcb: Path, krt, cli, opt) -> dict:
    """SR-2802 — ``krt_options={"confirm_pour_traces": True | width_mm}``: a thin
    trace through every pour-served net of the routed board, kept on it
    (:func:`.pour_confirm.confirm_pour_nets`, graded under ``pcb``'s rules).
    Runs before the grade, so ``drc_delta`` covers the added copper."""
    from .pour_confirm import confirm_pour_nets
    from .pour_confirm_stage import confirm_width
    return confirm_pour_nets(out_pcb, None, out_pcb=out_pcb, rules_from=pcb,
                             width_mm=confirm_width(opt), backend=krt, cli=cli)


def route_krt_guarded(
    pcb: Path | str,
    *,
    out_pcb: Path | str,
    krt_backend: KiCadRoutingToolsBackend | None = None,
    krt_options: dict | None = None,
    route_nets: list[str] | None = None,
    timeout_s: float = 600.0,
    verify: bool = True,
    cli: KiCadCli | None = None,
) -> dict:
    """``route_krt`` with SR-1455's ``hole_clearance_guard`` on (SR-1529). Refuses
    with stage ``guard_unsupported`` on a checkout without ``--net-clearances``:
    the guard is that flag, so routing anyway would hand ``best`` the plain
    ``krt`` board again under another name."""
    krt_backend = krt_backend or KiCadRoutingToolsBackend()
    if krt_backend.available()[0] and not krt_backend._script_speaks(
            "route.py", "--net-clearances"):
        return {"ok": False, "engine": "krt_guarded", "stage": "guard_unsupported",
                "backend_version": krt_backend.version, "pcb_in": str(Path(pcb)),
                "reason": f"KRT {krt_backend.version} has no --net-clearances, so "
                          "hole_clearance_guard cannot apply (needs KRT 0.22+; point "
                          "KICAD_ROUTING_TOOLS_DIR at the pinned submodule)"}
    res = route_krt(pcb, out_pcb=out_pcb, krt_backend=krt_backend,
                    krt_options={**(krt_options or {}), "hole_clearance_guard": True},
                    route_nets=route_nets, timeout_s=timeout_s, verify=verify, cli=cli)
    res["engine"] = "krt_guarded"
    return res


def route_krt_then_fr(
    pcb: Path | str,
    *,
    out_pcb: Path | str,
    fr_route: Callable[[Path, Path, float], dict],
    krt_backend: KiCadRoutingToolsBackend | None = None,
    krt_options: dict | None = None,
    route_nets: list[str] | None = None,
    timeout_s: float = 600.0,
    verify: bool = True,
    cli: KiCadCli | None = None,
    fr_version: str | None = None,
    confirm_pour: bool | float | None = None,
) -> dict:
    """KRT first, then Freerouting finishes the residual around KRT's copper,
    locked. ``fr_route(pcb_in, out_pcb)`` is the caller's Freerouting call
    (so the FR arm keeps every DSN-side option the caller set); ``fr_version``
    is that backend's jar version, when the caller knows it.

    Three guards. **Version** (SR-1527): a Freerouting below
    :data:`FR_LOCKED_COPPER_MIN_VERSION` never terminates on the locked board
    (``PolylineTrace.combine`` recursion, upstream freerouting#759), so the arm
    refuses up front — before KRT runs — with stage
    ``fr_unfit_for_locked_copper`` and the fix in ``reason``; a caller who
    wants KRT's board alone has the ``krt`` engine. **Nothing open**: when
    KRT's board is already fully connected FR is not run at all (the result is
    KRT's, graded). **Bound**: the inner FR call is capped at
    ``FR_FINISH_TIMEOUT_S`` unless the caller's timeout is shorter, so an
    unknown-version jar with the same defect costs three minutes, not ten.

    ``confirm_pour`` (SR-2888, off): SR-2802's confirming trace on the FINAL board
    (KRT's when FR is skipped, else FR's after the unlock), before its grade.
    """
    from .pour_confirm_stage import confirm_routed
    from .residual_route import lock_for_router, unlock_copper
    pcb = Path(pcb).resolve()
    out_pcb = Path(out_pcb)
    fit, why = fr_fit_for_locked_copper(fr_version)
    if not fit:
        return {"ok": False, "engine": "krt_then_fr", "stage": "fr_unfit_for_locked_copper",
                "reason": why, "fr_version": fr_version, "pcb_in": str(pcb)}
    out_pcb.parent.mkdir(parents=True, exist_ok=True)
    cli = cli or KiCadCli()
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_krt_then_fr_") as td:
        work = Path(td)
        krt_out = work / f"{pcb.stem}.krt.kicad_pcb"
        k = route_krt(pcb, out_pcb=krt_out, krt_backend=krt_backend,
                      krt_options=krt_options, route_nets=route_nets,
                      timeout_s=timeout_s, verify=verify, cli=cli)
        if not k.get("ok"):
            return {"ok": False, "engine": "krt_then_fr", "stage": "krt",
                    "reason": k.get("reason"), "timed_out": bool(k.get("timed_out")),
                    "budget": {"timeout_s": timeout_s}, "krt": k}
        if verify and k.get("unconnected_after") == 0:
            # nothing left for FR: the KRT board IS the result
            shutil.copy(krt_out, out_pcb)
            _copy_sidecars(krt_out, out_pcb)
            result = dict(k)
            result.update({"engine": "krt_then_fr", "stage": "krt_complete_fr_skipped",
                           "pcb_out": str(out_pcb),
                           "krt": {k2: k.get(k2) for k2 in ("backend_version", "escalation",
                                                             "design_rules", "sub_rule_rescued",
                                                             "hole_clearance_rule", "route_secs")}})
            if out_pcb.with_suffix(".kicad_pro").exists():
                result["pro_out"] = str(out_pcb.with_suffix(".kicad_pro"))
            return confirm_routed(result, pcb, confirm_pour, cli=cli, backend=krt_backend,
                                  regrade=verify)
        locked = work / f"{pcb.stem}.krt_locked.kicad_pcb"
        shutil.copy(krt_out, locked)
        _copy_sidecars(pcb, locked)
        krt_locks = lock_for_router(locked)
        lock_summary = {"locked": len(krt_locks)}
        import time
        t0 = time.time()
        fr = fr_route(locked, out_pcb, min(timeout_s, FR_FINISH_TIMEOUT_S))
        result = dict(fr)
        result.setdefault("route_secs", round(time.time() - t0, 1))
        if not fr.get("ok") and not result.get("reason"):
            result["reason"] = ((fr.get("backend_result") or {}).get("reason")
                                or f"freerouting arm failed at stage {fr.get('stage')!r}")
        result.update({
            "engine": "krt_then_fr", "pcb_in": str(pcb),
            "krt": {k2: k.get(k2) for k2 in ("backend_version", "escalation", "design_rules",
                                              "sub_rule_rescued", "hole_clearance_rule",
                                              "route_secs")},
            "krt_locked": lock_summary,
            "budget": {**(fr.get("budget") or {}), "timeout_s": timeout_s},
        })
        if not fr.get("ok"):
            return _fr_stopped(result, out_pcb, krt_locks)
        result["stage"] = "fr_finished_around_locked_krt"
        if Path(out_pcb).exists():           # SR-2106: the input's lock state ships
            lock_summary["released"] = unlock_copper(Path(out_pcb), krt_locks)
        result["pcb_out"] = str(out_pcb)       # SR-2888: confirm before the re-grade
        confirm_routed(result, pcb, confirm_pour, cli=cli, backend=krt_backend, regrade=False)
        # The FR arm graded against ``locked`` as its "before"; the honest
        # before is the caller's board, so re-grade against it.
        if verify and Path(out_pcb).exists():
            result.update(grade_routed(pcb, Path(out_pcb), cli, workdir=work))
        # SR-1824: likewise the plane-layer block — FR's was counted against the
        # KRT-locked board, so re-read it against the caller's.
        if Path(out_pcb).exists():
            from .plane_layers import detect_plane_layers, plane_layer_report, stages_verdict
            result["plane_layers"] = plane_layer_report(
                detect_plane_layers(pcb), pcb, Path(out_pcb),
                allow_routing=bool((krt_options or {}).get("allow_plane_layer_routing")),
                **stages_verdict(k.get("plane_layers"), fr.get("plane_layers")))
            _warn_plane_tracks(result)
        result["pcb_out"] = str(out_pcb)
        return result


def _fr_stopped(result: dict, out_pcb: Path, krt_locks) -> dict:
    """``result`` of a Freerouting finish that failed. A refusal keeps its own stage, and its
    board loses the locks we put on it."""
    from .residual_route import unlock_copper
    if stopped_with_board(result, out_pcb):
        result["krt_locked"]["released"] = unlock_copper(out_pcb, krt_locks)
        return result
    return {**result, "stage": "fr_around_locked_krt"}


def _reserve_follows_main_pass(timeout_s: float, reserve: float) -> dict:
    """The full run's ``extend_budget`` option (SR-2731): it may take all of
    ``timeout_s`` but what a fallback of its main pass would need. Nothing
    when there is no reserve to give back."""
    if not reserve:
        return {}
    return {"extend_budget": {"total_s": timeout_s, "keep_min_s": KRT_FALLBACK_MIN_S,
                              "keep_mult": KRT_FALLBACK_MAIN_PASS_MULT}}


def _budget_split(timeout_s: float, primary_s: float, stats: dict) -> dict:
    """How ``timeout_s`` ended up split between the full run and the reserve
    (SR-2731): the full run's deadline as it ended (later than ``primary_s``
    when its main pass earned more), the rest as the fallback's budget."""
    stop = stats.get("checkpoint_stop") or {}
    ran_s = stop.get("extended_to_s") or primary_s
    return {"primary_s": ran_s, "reserve_s": round(max(timeout_s - ran_s, 0.0), 1),
            "planned_primary_s": primary_s, "extended": ran_s != primary_s,
            "main_pass_s": stop.get("main_pass_s")}


def _partial_board_source(fallback: dict | None, stats: dict) -> str:
    """Whose board a PARTIAL KRT result is, for its warning (SR-2186, SR-2566)."""
    who = "the no-rescue fallback run's" if fallback else "the full-effort run's"
    stop = stats.get("checkpoint_stop") or {}
    if stop.get("stopped"):
        return (f"{who} board, written when KRT took the checkpoint stop at "
                f"{stop.get('requested_s')}s, before {stop.get('before')}")
    if fallback:
        return who
    return "the last board KRT wrote before the cut"


KRT_ARMS = frozenset({"krt", "krt_guarded", "krt_then_fr"})


def krt_arm_budget(timeout_s: float, results: dict[str, dict],
                   walls: dict[str, float]) -> tuple[float, str]:
    """``(budget_s, rule)`` for a KRT arm of ``best`` (SR-2186).

    When a Freerouting arm already ran and produced a graded board, the KRT arm
    gets ``min(timeout_s, max(KRT_ARM_MIN_S, min(KRT_ARM_FR_MULT x FR's wall,
    KRT_ARM_MAX_SHARE x timeout_s)))``; otherwise (no FR arm yet, or it
    produced nothing to beat) the full ``timeout_s``. ``rule`` is the sentence
    the census reports."""
    fr = results.get("freerouting")
    fr_wall = walls.get("freerouting")
    if fr is None or fr_wall is None or m5_key(fr) is None:
        return timeout_s, "full timeout_s: no graded freerouting arm ran before this arm"
    scaled = min(KRT_ARM_FR_MULT * fr_wall, KRT_ARM_MAX_SHARE * timeout_s)
    budget = round(min(timeout_s, max(KRT_ARM_MIN_S, scaled)), 1)
    return budget, (f"min(timeout_s={timeout_s:g}, max({KRT_ARM_MIN_S:g}, "
                    f"min({KRT_ARM_FR_MULT:g} x freerouting wall {fr_wall:g}s, "
                    f"{KRT_ARM_MAX_SHARE:g} x timeout_s))) = {budget:g}s")


def _skip_after_krt_timeout(arm: str, results: dict[str, dict],
                            fr_version: str | None = None) -> dict | None:
    """``krt_then_fr`` starts with the very ``krt`` run the ``krt`` arm just
    made — same board, options and budget. When that run timed out, running it
    again is the same timeout paid twice; the arm is skipped with that reason.
    A jar the arm would refuse anyway is left to refuse (free, and its reason
    names the jar fix)."""
    krt_res = results.get("krt")
    if arm != "krt_then_fr" or not krt_res or not krt_res.get("timed_out"):
        return None
    if not fr_fit_for_locked_copper(fr_version)[0]:
        return None
    return {"ok": False, "engine": arm, "stage": "skipped_krt_timed_out",
            "reason": "skipped: its KRT stage is the krt arm's run, which timed out "
                      "inside the same budget"}


# --------------------------------------------------------------------------
# the switch
# --------------------------------------------------------------------------

def route_with_engine(pcb: Path | str, engine: str, *, out_pcb: Path | str,
                      board_edge_clearance_mm: float | None = None,
                      krt_options: dict | None = None, **kw) -> dict:
    """Route ``pcb`` with ``engine`` — :func:`_route_with_engine` documents the
    engines and options — with the board-edge clearance resolved once and
    handed to every KRT run in ``krt_options`` (:func:`.krt_edge.krt_edge_options`): the caller's
    ``board_edge_clearance_mm``, else the rule KiCad's DRC will grade. What was
    passed lands on the result as ``krt_edge_clearance``."""
    from .krt_edge import krt_edge_options
    from .pair_notice import stamp_uncoupled_pairs
    krt_options, edge = krt_edge_options(pcb, krt_options, board_edge_clearance_mm)
    with running(engine):                        # #143: names the run in the settings log
        res = _route_with_engine(pcb, engine, out_pcb=out_pcb, krt_options=krt_options, **kw)
    if isinstance(res, dict):
        res.setdefault("krt_edge_clearance", edge)
    return stamp_uncoupled_pairs(res, pcb)                   # #687, every engine


def _route_with_engine(
    pcb: Path | str,
    engine: str,
    *,
    out_pcb: Path | str,
    fr_route: Callable[[Path, Path, float], dict],
    krt_backend: KiCadRoutingToolsBackend | None = None,
    krt_options: dict | None = None,
    route_nets: list[str] | None = None,
    timeout_s: float = 600.0,
    verify: bool = True,
    best_arms: tuple[str, ...] = DEFAULT_BEST_ARMS,
    cli: KiCadCli | None = None,
    fr_version: str | None = None,
    allow_plane_layer_routing: bool = False,
    confirm_pour: bool | float | None = None,
) -> dict:
    """Route ``pcb`` with ``engine`` (one of :func:`known_engines`) into ``out_pcb``.

    A name in :data:`.hybrid.HYBRIDS` is a two-stage pipeline (SR-3389): one
    router routes, the next finishes around its copper (:func:`.hybrid.route_hybrid`).
    Any other name outside :data:`ENGINES` is a registered router (SR-3283, :mod:`.external`):
    :func:`~.external_arm.route_external` runs its ``route_pcb`` and grades the
    board like the KRT arm. It can be a ``best`` arm by naming it in ``best_arms``.

    Every arm keeps signal tracks off the board's plane layers (SR-1824,
    :mod:`plane_layers`) unless ``allow_plane_layer_routing``: the KRT arms get
    it here through ``krt_options``; ``fr_route`` is the caller's closure, so
    the caller passes the same flag to its Freerouting call. Each arm's result
    carries ``plane_layers`` and the ``best`` census repeats
    ``signal_segments_on_plane_layers`` per arm.

    ``fr_route(pcb_in, out_pcb, timeout_s) -> dict`` is the Freerouting arm as
    the caller would run it (the MCP tool builds it from :func:`orchestrator.autoroute`
    with its SI / isolation / keep-out options), ``fr_version`` its jar's
    version (``krt_then_fr`` refuses a jar that cannot route around locked
    copper, see :func:`fr_fit_for_locked_copper`); ``krt_options`` go to
    :meth:`KiCadRoutingToolsBackend.route_pcb`. ``best`` runs every arm in
    ``best_arms`` on the same input, keeps the lowest :func:`fab_key`, and reports the
    census under ``engines`` with ``engine_chosen``; an arm that is unavailable
    (no KRT checkout, no jar) is recorded with its reason and never wins.

    ``confirm_pour`` (SR-2888, off; ``True`` or a width in mm): every arm lays
    SR-2802's thin confirming trace through each pour-served net of its routed
    board before that board is graded, so ``best`` selects on the copper that
    ships. The ``fr_route`` closure should NOT also confirm — this does it.
    """
    from .external_arm import route_external
    from .hybrid import HYBRIDS, route_hybrid
    from .pour_confirm_stage import confirm_option, confirm_routed
    confirm_pour = confirm_option(confirm_pour)
    if engine not in known_engines():
        msg = f"engine must be one of {known_engines()}, got {engine!r}"
        raise ValueError(msg)
    pcb = Path(pcb).resolve()
    out_pcb = Path(out_pcb)
    cli = cli or KiCadCli()
    if engine in HYBRIDS or engine not in ENGINES:
        if engine in HYBRIDS:                        # SR-3389: router A, then B finishes
            res = route_hybrid(pcb, engine, out_pcb=out_pcb, fr_route=fr_route,
                               krt_backend=krt_backend, krt_options=krt_options,
                               route_nets=route_nets, timeout_s=timeout_s, verify=verify,
                               cli=cli, fr_version=fr_version,
                               allow_plane_layer_routing=allow_plane_layer_routing)
        else:                                        # SR-3283: a registered router
            res = route_external(pcb, engine, out_pcb=out_pcb, route_nets=route_nets,
                                 timeout_s=timeout_s, verify=verify, cli=cli,
                                 allow_plane_layer_routing=allow_plane_layer_routing)
        return confirm_routed(res, pcb, confirm_pour, cli=cli, backend=krt_backend,
                              regrade=verify)
    if allow_plane_layer_routing:
        krt_options = {**(krt_options or {}), "allow_plane_layer_routing": True}
    if confirm_pour and engine in ("krt", "krt_guarded"):
        krt_options = {**(krt_options or {}), "confirm_pour_traces": confirm_pour}
    if engine == "freerouting":
        import time
        t0 = time.time()
        res = fr_route(pcb, out_pcb, timeout_s)
        res.setdefault("engine", "freerouting")
        res.setdefault("route_secs", round(time.time() - t0, 1))
        return confirm_routed(res, pcb, confirm_pour, cli=cli, backend=krt_backend,
                              regrade=verify)
    if engine == "krt":
        return route_krt(pcb, out_pcb=out_pcb, krt_backend=krt_backend,
                         krt_options=krt_options, route_nets=route_nets,
                         timeout_s=timeout_s, verify=verify, cli=cli)
    if engine == "krt_guarded":
        return route_krt_guarded(pcb, out_pcb=out_pcb, krt_backend=krt_backend,
                                 krt_options=krt_options, route_nets=route_nets,
                                 timeout_s=timeout_s, verify=verify, cli=cli)
    if engine == "krt_then_fr":
        return route_krt_then_fr(pcb, out_pcb=out_pcb, fr_route=fr_route,
                                 krt_backend=krt_backend, krt_options=krt_options,
                                 route_nets=route_nets, timeout_s=timeout_s,
                                 verify=verify, cli=cli, fr_version=fr_version,
                                 confirm_pour=confirm_pour)
    # best: every arm on the same input, graded, lowest key kept.
    if not verify:
        msg = "engine='best' needs verify=True — the selection IS the DRC verdict"
        raise ValueError(msg)
    return _route_best(pcb, out_pcb=out_pcb, fr_route=fr_route, krt_backend=krt_backend,
                       krt_options=krt_options, route_nets=route_nets, timeout_s=timeout_s,
                       best_arms=best_arms, cli=cli, fr_version=fr_version,
                       confirm_pour=confirm_pour)


def _route_arm(pcb: Path, arm: str, results: dict[str, dict], *, out_pcb: Path,
               confirm_pour, **kw) -> dict:
    """One ``best`` arm. A two-stage pipeline whose first router already ran
    as an arm of this call starts from that arm's board (SR-3389): Trouting is
    deterministic on the bench (SR-3296), so re-running it would pay its
    minutes twice for the same copper."""
    from .hybrid import HYBRIDS, reusable, route_hybrid
    first = results.get(HYBRIDS[arm][0]) if arm in HYBRIDS else None
    if not confirm_pour and reusable(first):
        with running(arm):
            return route_hybrid(pcb, arm, out_pcb=out_pcb, verify=True, first_result=first, **kw)
    return route_with_engine(pcb, arm, out_pcb=out_pcb, verify=True,
                             confirm_pour=confirm_pour, **kw)


def _route_best(
    pcb: Path,
    *,
    out_pcb: Path,
    fr_route: Callable[[Path, Path, float], dict],
    krt_backend: KiCadRoutingToolsBackend | None,
    krt_options: dict | None,
    route_nets: list[str] | None,
    timeout_s: float,
    best_arms: tuple[str, ...],
    cli: KiCadCli,
    fr_version: str | None,
    confirm_pour: bool | float | None = None,
) -> dict:
    """``engine="best"`` (see :func:`route_with_engine`): every arm on the same
    input, graded, lowest :func:`fab_key` kept; KRT arms on the
    :func:`krt_arm_budget` (SR-2186), reported per arm under ``arm_budgets``."""
    import time
    results: dict[str, dict] = {}
    walls: dict[str, float] = {}
    budgets: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_best_of_") as td:
        work = Path(td)
        for arm in best_arms:
            if arm == "best":
                continue
            arm_out = work / arm / f"{pcb.stem}.routed.kicad_pcb"
            arm_out.parent.mkdir(parents=True)
            arm_timeout, rule = timeout_s, "full timeout_s"
            if arm in KRT_ARMS:
                arm_timeout, rule = krt_arm_budget(timeout_s, results, walls)
                skip = _skip_after_krt_timeout(arm, results, fr_version)
                if skip:
                    results[arm] = skip
                    budgets[arm] = {"budget_s": 0.0, "rule": skip["reason"], "cut": True}
                    continue
            budgets[arm] = {"budget_s": arm_timeout, "rule": rule,
                            "cut": arm_timeout < timeout_s}
            t0 = time.time()
            try:
                results[arm] = _route_arm(
                    pcb, arm, results, out_pcb=arm_out, fr_route=fr_route,
                    krt_backend=krt_backend, krt_options=krt_options, route_nets=route_nets,
                    timeout_s=arm_timeout, cli=cli, fr_version=fr_version,
                    confirm_pour=confirm_pour)
            except Exception as exc:                 # one arm's crash is a census row
                results[arm] = {"ok": False, "engine": arm,
                                "reason": f"{type(exc).__name__}: {exc}"}
            walls[arm] = round(time.time() - t0, 1)
            budgets[arm].update(wall_s=walls[arm],
                                timed_out=bool(results[arm].get("timed_out")),
                                partial=bool(results[arm].get("partial")))
        winner, census = select_best(results)
        for arm, b in budgets.items():
            census[arm].update(budget_s=b["budget_s"], budget_rule=b["rule"],
                               wall_s=b.get("wall_s"), timed_out=b.get("timed_out", False),
                               partial=b.get("partial", False))
        if winner is None:
            return {"ok": False, "engine": "best", "engine_chosen": None,
                    "engines": census, "arm_budgets": budgets, "pcb_in": str(pcb),
                    "timed_out": any(b.get("timed_out") for b in budgets.values()),
                    "reason": "no engine produced a graded board: "
                              + "; ".join(f"{k}: {v.get('reason')}" for k, v in census.items())}
        chosen = results[winner]
        src = Path(chosen["pcb_out"])
        out_pcb.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, out_pcb)
        # SR-1864: the rules files that ship with the winner are the INPUT board's,
        # never the arm's working copies (a KRT arm's project file is whatever
        # KRT's writeback and our restore left) — and a route written back beside
        # its own input does not touch the user's files at all.
        for ext in (".kicad_pro", ".kicad_dru"):
            s, d = pcb.with_suffix(ext), out_pcb.with_suffix(ext)
            if s.exists() and s.resolve() != d.resolve():
                shutil.copy(s, d)
        result = dict(chosen)
        result.update({"engine": "best", "engine_chosen": winner, "engines": census,
                       "arm_budgets": budgets, "pcb_out": str(out_pcb)})
        if (left_out := {k: v["ungraded"] for k, v in census.items() if v["ungraded"]}):
            result["warnings"] = [*(result.get("warnings") or []), *(
                f"engine {k!r} is not in the comparison: {why}" for k, why in left_out.items())]
        # SR-2203: a Freerouting winner's DSN/SES sit beside its arm board in
        # ``work``, deleted on return — keep them beside ``out_pcb`` instead.
        if "backend_result" in result:
            result["backend_result"] = dict(result["backend_result"] or {})
        keep_route_artifacts(result, out_pcb)
        if out_pcb.with_suffix(".kicad_pro").exists():
            result["pro_out"] = str(out_pcb.with_suffix(".kicad_pro"))
        return result

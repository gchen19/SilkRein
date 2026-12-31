"""Capability-dispatched cooperative routing (phase18 #1, lead 4).

Ties the standardized backends together into one policy:

1. **Freerouting** routes the whole board (its measured strength on dense
   fine-pitch — ``capabilities().full_board``).
2. The **KRT diagnosis** classifies whatever FR left unrouted: each residual
   net is *congestion* (blocked by routed copper — a routing-order problem) or
   *placement-bound* (boxed in by static obstacles — no router can help).
3. **KRT finishes** the congestion-class residuals via its native ``route_pcb``
   while FR's whole output is locked immovable (the locked-copper fix makes this
   honest). Placement-bound residuals are reported as needing a placement fix —
   the (b) experiment proved a router cannot close clearance/placement-bound
   geometry; that belongs to the placement loop (the #1 mainline).

This is the policy layer the standardization (route_pcb + capabilities) was
built to enable: FR and KRT are interchangeable plugins; this dispatches work
to each by capability and by the diagnosis, instead of hard-coding one router.
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Optional

from silkrein.core.cli import KiCadCli
from silkrein.core.keepout_zone_flags import shut_during
from silkrein.core.run_report import read_report

from . import deadline as _dl
from .fanout_prepass import fanout_then_krt, generate_fanout
from .freerouting import FreeroutingJarBackend
from .routability import KiCadRoutingToolsBackend, diagnose_routability
from .tools import list_unrouted_nets

# route.py's own defaults — route_pcb otherwise forces a 0.05 mm grid + 8 rip-ups
# (~4x slower), enough to time out a 1095-net board on the fine-pitch subset.
_KRT_FP_OPTS = {"grid_step": 0.1, "max_ripup": 3}

# Sidecars carried alongside a routed board so kicad-cli DRC uses the project's
# real netclass rules instead of falling back to defaults.
_SIDECAR_SUFFIXES = (".kicad_pro", ".kicad_dru")


def _copy_sidecars(src_pcb: Path, dst_pcb: Path) -> None:
    for suf in _SIDECAR_SUFFIXES:
        sc = src_pcb.with_suffix(suf)
        if sc.exists():
            try:
                shutil.copy(sc, dst_pcb.with_suffix(suf))
            except OSError:
                pass


def _rules_integrity(br) -> dict:
    """The SR-1108 disclosure block, lifted off a KRT :class:`AutorouterResult`.

    A KRT finish pass can close a net by dropping below the geometry the run
    asked for (its per-net fine-parameter rescue: track necked toward the fab
    floor, vias stepped down). That copper ships. KRT's own answer was to
    rewrite the board's ``.kicad_pro`` down to match so the result graded
    clean; :func:`KiCadRoutingToolsBackend.route_pcb` no longer lets it, which
    means the caller's DRC delta now correctly reds on that copper — so the
    caller has to be TOLD which nets it was, not left to reverse-engineer it
    from a violation list. Omits the keys entirely when the backend reported
    nothing (an older result shape), so callers can test with ``.get``.
    """
    st = getattr(br, "stats", None) or {}
    out = {}
    for key in ("sub_rule_rescued", "design_rules_rewritten",
                "design_rules_preserved", "min_clearance_used", "hole_clearance_rule"):
        if key in st:
            out[key] = st[key]
    return out


def _partition_residual(residual_nets: list[str], diagnosis: dict) -> dict:
    """Split FR's residual nets using the KRT diagnosis.

    Only nets KRT classifies **placement-bound** are excluded from the KRT
    finish attempt (a router genuinely can't close them). Everything else —
    congestion, unknown, or nets KRT itself could route — is *finishable*: KRT
    routing them while FR's copper is locked can only help or no-op. Returns
    ``{"finish": [...], "needs_placement": [...], "detail": {net: kind}}``.
    """
    placement_bound = set(diagnosis.get("placement_bound", []) or []) \
        if diagnosis.get("ok") else set()
    kind_by_net = {f["net"]: f.get("blocker_kind", "unknown")
                   for f in (diagnosis.get("failed", []) or [])} \
        if diagnosis.get("ok") else {}

    finish, needs_placement, detail = [], [], {}
    for net in residual_nets:
        kind = kind_by_net.get(net, "routable" if net not in placement_bound
                               else "placement")
        detail[net] = kind
        if net in placement_bound:
            needs_placement.append(net)
        else:
            finish.append(net)
    # SR-2478: whether the split above rests on a diagnosis at all. A probe that
    # died (a timeout under load) puts every net in ``finish``, a DIFFERENT
    # net list from the run whose probe finished — that was half of solar's
    # run-to-run variance, so it is reported, never silent.
    probe = {"ok": bool(diagnosis.get("ok")), "elapsed_s": diagnosis.get("elapsed_s")}
    if not diagnosis.get("ok"):
        probe["reason"] = diagnosis.get("reason")
    return {"finish": finish, "needs_placement": needs_placement, "detail": detail,
            "diagnosis": probe}


def _fine_pitch_nets(copper) -> list[str]:
    nets = {s["net"] for s in copper.segments} | {v["net"] for v in copper.vias}
    return sorted(n for n in nets if n)


def _open_nets(board: Path, cli: KiCadCli) -> list[str] | None:
    """The unrouted nets of ``board``, or ``None`` when its DRC gave no report —
    which nets are open is then unknown, not none (#683)."""
    got = list_unrouted_nets(board, cli=cli)
    return None if got.get("ok") is False else [n["name"] for n in got.get("nets", [])]


def _not_graded(board: Path, res: dict) -> dict:
    """The result of a stage whose board could not be graded, so nothing after it
    can run: the residual is unknown (``None``) and no finish is attempted."""
    return {"stage": "not_graded", "pcb_out": str(board), "closed": [],
            "reason": "the DRC of the routed board gave no report, so its open nets "
                      "are unknown; no KRT finish was tried",
            "final_residual": None, "final_residual_count": None,
            "needs_placement": [], **res}


def _count(nets: list[str] | None) -> int | None:
    return None if nets is None else len(nets)


def _closed(before: list[str], after: list[str] | None) -> list[str]:
    """The nets of ``before`` no longer open; none is claimed on an ungraded board."""
    return [] if after is None else sorted(set(before) - set(after))


def _fp_unrouted(board: Path, fp_nets: set, cli: KiCadCli) -> int:
    """How many of ``fp_nets`` are still unrouted on ``board`` (all of them when it
    cannot be graded)."""
    unrouted = _open_nets(board, cli)
    return len(fp_nets if unrouted is None else fp_nets & set(unrouted))


def cooperative_route_netclass(
    pcb: Path | str,
    *,
    out_pcb: Optional[Path | str] = None,
    fr_backend: Optional[FreeroutingJarBackend] = None,
    krt_backend: Optional[KiCadRoutingToolsBackend] = None,
    fr_options: Optional[dict] = None,
    krt_options: Optional[dict] = None,
    fanout_options: Optional[dict] = None,
    escape_gate: bool = True,
    finish_pass: bool = True,
    timeout_s: float = 600.0,
    cli: Optional[KiCadCli] = None,
    deadline: _dl.Deadline | None = None,
) -> dict:
    """**N1 net-class cooperative route**: KRT owns the fine-pitch escaped nets,
    Freerouting routes the bulk around them.

    This is the configuration the K1 re-measurement pointed to
    (``design/k1_fanout_prepass_2026-06-20.md``): the dogbone fanout's completion
    win is *KRT-router-specific*, so KRT — not FR — must consume the fanout. The
    pipeline:

    1. **Fanout + identify the fine-pitch nets** (the nets of the escaped pads).
       If a board has none (escape-insensitive, e.g. a power-plane-bound buck),
       fall through to the FR-first :func:`cooperative_route`.
    2. **N2 escape-sensitivity gate** (``escape_gate``): route the fine-pitch
       nets with KRT *with* vs *without* the fanout and keep whichever routes
       more of them. If the fanout doesn't help, drop it (no ``via_dangling``
       overhead) — the gate is empirical per-board, not a heuristic.
    3. **FR routes the bulk** with the KRT fine-pitch copper injected as
       ``(type fix)`` so FR routes *around* it (FR never has to route *from* the
       escape vias — the failure mode that sank fanout→FR). The exact KRT
       geometry is re-stamped onto FR's output (its SES drops fixed copper).
    4. Optional **KRT finish pass** on FR's residual (the existing cooperative
       finish), FR copper locked.

    Returns a structured per-stage dict (``stage``, ``fine_pitch_nets``,
    ``gate``, ``bulk_residual``, ``final_residual``, ``closed`` …).
    ``hole_clearance_rule`` is the finish's; the fine-pitch copper, routed without
    that rule, has its own in ``gate``. Degrades to
    :func:`cooperative_route` when there is no fine-pitch escape or KRT is
    unavailable.

    SR-2700: ``timeout_s`` is the budget of every stage together (the fanout,
    both KRT fine-pitch routes, the Freerouting bulk and the finish), as in
    :func:`cooperative_route`; ``result["budget"]`` is the ledger.
    """
    dl = _dl.start(timeout_s, deadline)
    cli = cli or KiCadCli()
    fr = fr_backend or FreeroutingJarBackend()
    krt = krt_backend or KiCadRoutingToolsBackend()
    pcb = Path(pcb).resolve()
    res = {"backends": {"fr": fr.version, "krt": krt.version}, "mode": "netclass"}

    fr_ok, fr_reason = fr.available()
    if not fr_ok:
        return {"ok": False, "stage": "freerouting_unavailable", "reason": fr_reason, **res}
    krt_ok, krt_reason = krt.available()
    if not krt_ok:
        out = cooperative_route(pcb, out_pcb=out_pcb, fr_backend=fr, krt_backend=krt,
                                fr_options=fr_options, timeout_s=timeout_s, cli=cli,
                                deadline=dl)
        out["stage"] = "krt_unavailable_fell_back:" + out.get("stage", "")
        return out

    # Stage 1 — fanout + fine-pitch net identification.
    fanout_options = _fanout_within(fanout_options, dl)
    if fanout_options is None:
        return {"ok": False, "stage": "budget_spent", "reason": dl.spent_reason("the fanout"),
                "budget": dl.to_dict(), **res}
    fo = generate_fanout(pcb, **fanout_options)
    fp_nets = _fine_pitch_nets(fo.copper) if fo.ok else []
    res["fine_pitch_nets"] = fp_nets
    res["fanout"] = fo.to_dict()
    if not fp_nets:
        out = cooperative_route(pcb, out_pcb=out_pcb, fr_backend=fr, krt_backend=krt,
                                fr_options=fr_options, krt_options=krt_options,
                                timeout_s=timeout_s, cli=cli, deadline=dl)
        out["stage"] = "no_fine_pitch_fell_back:" + out.get("stage", "")
        out.setdefault("fine_pitch_nets", [])
        return out

    if out_pcb is None:
        # SR-867 audit — DELIBERATELY outlives this call: the routed board IS the
        # deliverable and its path comes back in ``pcb_out``. Name ``out_pcb``
        # and nothing temporary is created at all.
        tmp = tempfile.mkdtemp(prefix="kicad_mcp_nc_")
        routed = Path(tmp) / "routed.kicad_pcb"
    else:
        routed = Path(out_pcb).resolve()
        routed.parent.mkdir(parents=True, exist_ok=True)
    work = routed.parent
    fp_set = set(fp_nets)
    krt_opts = {**_KRT_FP_OPTS, **(krt_options or {})}

    # Stage 2 — KRT routes the fine-pitch nets; N2 gate picks fanout vs not.
    fan_board = work / "fp_fanout.kicad_pcb"
    if (fan_s := dl.grant("krt_fine_pitch_fanout")) is None:
        return {"ok": False, "stage": "budget_spent", "budget": dl.to_dict(),
                "reason": dl.spent_reason("the fine-pitch KRT route"), **res}
    # fanout_then_krt runs the fanout again, then KRT: both inside fan_s.
    fo_s = min(float(fanout_options["timeout_s"]), fan_s / 2)
    fan = fanout_then_krt(pcb, fan_board, fanout_options={**fanout_options, "timeout_s": fo_s},
                          nets=fp_nets, options=krt_opts, timeout_s=round(fan_s - fo_s, 1))
    fan_unrouted = _fp_unrouted(fan_board, fp_set, cli)
    gate = {"with_fanout_fp_unrouted": fan_unrouted, "fp_total": len(fp_nets),
            "hole_clearance_rule": ((fan.get("backend_result") or {}).get("stats") or {}).get(
                "hole_clearance_rule")}
    chosen, chosen_unrouted = fan_board, fan_unrouted
    gate["used_fanout"] = True
    if escape_gate and (base_s := dl.grant("krt_fine_pitch_base")) is not None:
        base_board = work / "fp_base.kicad_pcb"
        # without the hole rule (#1018), like the fanout's run, or the gate compares two rules
        base = krt.route_pcb(pcb, base_board, nets=fp_nets, timeout_s=base_s,
                             options={"hole_clearance_rule": False, **krt_opts})
        base_unrouted = _fp_unrouted(base_board, fp_set, cli)
        gate["no_fanout_fp_unrouted"] = base_unrouted
        # Keep the fanout only if it routes strictly more fine-pitch nets.
        if base_unrouted <= fan_unrouted:
            chosen, chosen_unrouted = base_board, base_unrouted
            gate["used_fanout"] = False
            gate["hole_clearance_rule"] = _rules_integrity(base).get("hole_clearance_rule")
    gate["fp_routed"] = len(fp_nets) - chosen_unrouted
    res["gate"] = gate

    # N2 floor: if KRT routes *no* fine-pitch nets (escape-insensitive board —
    # e.g. power-plane-bound nets KRT can't track-route), the net-class split
    # only adds interfering partial copper. Fall back to the FR-first flow.
    if gate["fp_routed"] == 0:
        out = cooperative_route(pcb, out_pcb=out_pcb, fr_backend=fr, krt_backend=krt,
                                fr_options=fr_options, krt_options=krt_options,
                                timeout_s=timeout_s, cli=cli, deadline=dl)
        out["stage"] = "no_fp_routed_fell_back:" + out.get("stage", "")
        out["gate"] = gate
        out["fine_pitch_nets"] = fp_nets
        return out

    # Stage 3 — FR routes the bulk around the locked KRT fine-pitch copper.
    # Lock the chosen board's KRT copper: FR's DSN export turns (locked yes) into
    # (type fix) so FR routes *around* it (never *from* it — the failure mode that
    # sank fanout→FR), and KiCad's SES import preserves locked tracks, so the
    # exact KRT geometry (incl. inner-layer via spans) lands on the final board
    # natively — no per-segment fixed-wire injection or re-stamping. (Verified:
    # locked copper survives the FR round-trip.)
    from .residual_route import lock_for_router, unlock_copper
    locked_in = work / "fp_locked.kicad_pcb"
    shutil.copy(chosen, locked_in)
    _copy_sidecars(pcb, locked_in)
    fp_locks = lock_for_router(locked_in)
    if (fr_s := dl.grant("freerouting_bulk", reserve_s=dl.finish_reserve()
                         if finish_pass else 0.0)) is None:
        return {"ok": False, "stage": "budget_spent", "budget": dl.to_dict(),
                "reason": dl.spent_reason("the Freerouting bulk route"),
                "pcb_out": str(chosen), **res}
    fr_res = fr.route_pcb(locked_in, routed, options=fr_options or {}, timeout_s=fr_s)
    if not fr_res.ok:
        return {"ok": False, "stage": "fr_bulk_failed",
                "reason": fr_res.reason, "pcb_out": str(routed), **res}
    unlock_copper(routed, fp_locks)              # SR-2106: the input's lock state ships
    _copy_sidecars(pcb, routed)

    bulk_residual = _open_nets(routed, cli)
    if bulk_residual is None:
        return {"ok": True, **_not_graded(routed, {**res, "budget": dl.to_dict()})}
    res.update(bulk_residual=bulk_residual, bulk_residual_count=len(bulk_residual),
               pcb_out=str(routed), budget=dl.to_dict())

    # Stage 4 — optional KRT finish on FR's residual (FR + KRT copper locked).
    fin_s = dl.grant("krt_finish") if finish_pass and bulk_residual else None
    if fin_s is None:
        if finish_pass and bulk_residual:
            res.update(budget=dl.to_dict(), reason=dl.spent_reason("the KRT finish"))
        return {"ok": True, "stage": "netclass_complete",
                "final_residual": bulk_residual,
                "final_residual_count": len(bulk_residual), "closed": [], **res}
    finished = routed.with_name(routed.stem + ".finished.kicad_pcb")
    fin = krt.route_pcb(routed, finished, nets=bulk_residual, locked_nets=bulk_residual,
                        options=krt_opts, timeout_s=fin_s)
    res["budget"] = dl.to_dict()
    if not fin.ok:
        return {"ok": True, "stage": "netclass_finish_failed", "reason": fin.reason,
                "final_residual": bulk_residual,
                "final_residual_count": len(bulk_residual), "closed": [], **res}
    _copy_sidecars(pcb, finished)
    final_residual = _open_nets(finished, cli)
    return {"ok": True, "stage": "netclass_finished",
            "closed": _closed(bulk_residual, final_residual),
            "final_residual": final_residual, "final_residual_count": _count(final_residual),
            "pcb_out": str(finished), **_rules_integrity(fin), **res}


def _standalone_grader(pcb: Path, cli: KiCadCli, workdir: Path, reports: dict):
    """``grade(board) -> DRC report`` for the standalone finish gate (SR-1903),
    ``None`` when kicad-cli gave none: a refilled COPY of ``board`` (the original
    is untouched), graded against the INPUT board's rules files — never the
    candidate's own sidecars, which are whatever the finish left beside it
    (SR-1864). Every report is kept in ``reports`` by board path, so the shipped
    board's verdict is a lookup."""
    from .orchestrator import _has_copper_pour

    def grade(board: Path) -> dict | None:
        probe = workdir / (Path(board).stem + ".coopcount.kicad_pcb")
        shutil.copy(board, probe)
        if _has_copper_pour(probe):
            cli.refill_zones(probe, rules_from=pcb)
        rep = read_report(cli.drc(probe, schematic_parity=False, rules_from=pcb))
        reports[str(board)] = rep
        return rep
    return grade


def _stamp_verdict(out: dict, before: dict | None, after: dict | None, pcb: Path) -> dict:
    """SR-1903: the SR-1229 verdict keys on a standalone ``cooperative_route``
    result — ``drc_errors_by_type``, ``drc_errors_added_by_type``,
    ``unconnected_after``, ``drc_clean`` + ``not_clean_reasons`` — for the board
    in ``pcb_out``, plus the route-side net-class floor check."""
    from .orchestrator import drc_verdict
    from .route_verdict import (
        netclass_floor_check,
        not_clean_reasons,
        stamp_netclass_floor_check,
        stamp_routed_track_widths,
    )
    v = drc_verdict(before, after, None)
    out.update(v["result"])
    if after is None:                        # #683: not graded is not clean
        out["drc_unrun"] = v["warning"]
    out["not_clean_reasons"] = ([v["warning"]] if after is None else not_clean_reasons(
        out["drc_errors_by_type"], out["unconnected_after"]))
    if v["warning"]:
        out.setdefault("warnings", []).append(v["warning"])
    return stamp_routed_track_widths(
        stamp_netclass_floor_check(out, netclass_floor_check(pcb)), pcb)


def cooperative_route(
    pcb: Path | str,
    *,
    out_pcb: Optional[Path | str] = None,
    fr_backend: Optional[FreeroutingJarBackend] = None,
    krt_backend: Optional[KiCadRoutingToolsBackend] = None,
    route_nets: Optional[list[str]] = None,
    fr_options: Optional[dict] = None,
    krt_options: Optional[dict] = None,
    timeout_s: float = 600.0,
    cli: Optional[KiCadCli] = None,
    per_net_finish: object = None,
    deadline: _dl.Deadline | None = None,
) -> dict:
    """Freerouting routes the board; KRT finishes congestion-class residuals.

    ``route_nets`` is passed to the KRT diagnosis/finish (e.g.
    ``["*", "!GND"]`` on ground-poured boards). Returns::

        {
          "ok": bool, "stage": str, "pcb_out": str|None,
          "fr_residual": [...], "fr_residual_count": int,
          "classification": {finish, needs_placement, detail},
          "finish_attempted": [...], "closed": [...],
          "final_residual": [...], "final_residual_count": int,
          "needs_placement": [...],   # router can't close these — placement does
          "backends": {fr, krt},
          "adoption": {...},          # the finish gate, when a finish ran
          "drc_errors_by_type", "drc_errors_added_by_type",
          "unconnected_after", "drc_clean", "not_clean_reasons",
        }

    **The finish is adopted on the fab-legal verdict (SR-1864, here since SR-1903).**
    The Freerouting board and the finished board are each refilled (a copy) and
    graded by ``kicad-cli pcb drc`` against the INPUT board's rules files; the
    finish is kept iff it leaves fewer unconnected items AND adds no DRC error
    the Freerouting board lacks. Pads it only starves first get a short track
    into their pour (``adoption["pad_spokes"]``, #1138). A finish that routes
    more but adds other errors has
    the offending closures, then the offending nets, put back to their
    Freerouting copper and is graded again
    (:func:`finish_adoption.judge_finish`); if it still adds errors the
    Freerouting board is what ``pcb_out`` names (``stage:
    "krt_finish_rejected"``, ``closed: []``) and the refused candidate is left
    at ``adoption["rejected_pcb"]``. The rules files beside every board this
    returns are the input's, byte for byte.

    **A refused finish falls back to one net at a time (SR-2472,
    :mod:`per_net_finish`)**, reported as ``adoption["per_net_finish"]``; a net
    is kept only if it lowers unconnected and raises no error type. When any
    net is kept, ``stage`` is ``"per_net_finished"``. ``per_net_finish=False``
    switches it off; a dict sets ``max_nets`` / ``budget_s``.

    ``ok`` means a board was produced; ``drc_clean`` (zero unconnected AND zero
    DRC errors on the board in ``pcb_out``) is the verdict.

    **``timeout_s`` is the whole route's budget (SR-2700)**: Freerouting gets
    what is left of it, the KRT diagnosis, finish and per-net fallback each
    what is left after that, and a stage the remainder cannot hold is not
    started (``stage: "budget_spent"``, the Freerouting board ships). The
    ledger is ``result["budget"]``; ``deadline`` is a caller's, when this is
    one stage of a longer route.

    Degrades honestly: if FR is unavailable it stops at stage
    ``freerouting_unavailable``; if KRT is unavailable it returns FR's board +
    residual unclassified (``stage="krt_unavailable"``).
    """
    dl = _dl.start(timeout_s, deadline)
    cli = cli or KiCadCli()
    fr = fr_backend or FreeroutingJarBackend()
    krt = krt_backend or KiCadRoutingToolsBackend()
    pcb = Path(pcb).resolve()
    res = {"backends": {"fr": fr.version, "krt": krt.version}}

    fr_ok, fr_reason = fr.available()
    if not fr_ok:
        return {"ok": False, "stage": "freerouting_unavailable",
                "reason": fr_reason, **res}

    tmp = None
    if out_pcb is None:
        # SR-867 audit — DELIBERATELY outlives this call, same as the fine-pitch
        # path above: ``routed`` is returned as ``pcb_out``.
        tmp = tempfile.mkdtemp(prefix="kicad_mcp_coop_")
        routed = Path(tmp) / "routed.kicad_pcb"
    else:
        routed = Path(out_pcb).resolve()
        routed.parent.mkdir(parents=True, exist_ok=True)

    # Stage 1 — Freerouting full board (via the standardized route_pcb).
    if (fr_s := dl.grant("freerouting", reserve_s=dl.finish_reserve())) is None:
        return {"ok": False, "stage": "budget_spent", "budget": dl.to_dict(),
                "reason": dl.spent_reason("Freerouting"), **res}
    fr_res = fr.route_pcb(pcb, routed, options=fr_options or {}, timeout_s=fr_s)
    if not fr_res.ok:
        return {"ok": False, "stage": "fr_route_failed",
                "reason": fr_res.reason, "pcb_out": str(routed), **res}
    _copy_sidecars(pcb, routed)
    # SR-1824: both stages keep signals off the board's plane layers unless
    # ``fr_options`` / ``krt_options`` carry ``allow_plane_layer_routing``.
    res["plane_layers"] = (fr_res.stats or {}).get("plane_layers")

    fr_residual = _open_nets(routed, cli)
    res.update(fr_residual=fr_residual, fr_residual_count=_count(fr_residual),
               pcb_out=str(routed))

    with tempfile.TemporaryDirectory(prefix="kicad_mcp_coop_grade_") as td:
        reports: dict[str, dict] = {}
        grade = _standalone_grader(pcb, cli, Path(td), reports)
        before = read_report(cli.drc(pcb, schematic_parity=False, rules_from=pcb))
        fr_report = grade(routed)

        def done(payload: dict, board: Path = routed) -> dict:
            payload["budget"] = dl.to_dict()                       # SR-2700
            return _stamp_verdict(payload, before, reports.get(str(board), fr_report), pcb)

        def spent(what: str) -> dict:
            return done({"ok": True, "stage": "budget_spent", "reason": dl.spent_reason(what),
                         "final_residual": fr_residual, "closed": [],
                         "final_residual_count": len(fr_residual),
                         "needs_placement": [], **res})

        if fr_residual is None:
            return done({"ok": True, **_not_graded(routed, res)})
        if not fr_residual:
            return done({"ok": True, "stage": "fr_complete",
                         "final_residual": [], "final_residual_count": 0,
                         "closed": [], "needs_placement": [], **res})

        # Stage 2 — classify the residual with the KRT diagnosis.
        krt_ok, krt_reason = krt.available()
        if not krt_ok:
            return done({"ok": True, "stage": "krt_unavailable", "krt_reason": krt_reason,
                         "final_residual": fr_residual,
                         "final_residual_count": len(fr_residual), "closed": [],
                         "needs_placement": [], **res})
        if (diag_s := dl.grant("krt_diagnosis")) is None:
            return spent("the KRT diagnosis")
        diag = diagnose_routability(
            routed, route_nets=route_nets, backend=krt,
            timeout_s=diag_s,                    # SR-2478: never the probe's 180 s
            allow_plane_layer_routing=bool(      # SR-1824: probe as the finish routes
                (krt_options or {}).get("allow_plane_layer_routing")))
        plan = _partition_residual(fr_residual, diag)
        res["classification"] = plan

        # Stage 3 — KRT finishes the finishable residuals, FR's copper locked.
        if not plan["finish"]:
            return done({"ok": True, "stage": "all_placement_bound",
                         "finish_attempted": [], "closed": [],
                         "final_residual": fr_residual,
                         "final_residual_count": len(fr_residual),
                         "needs_placement": plan["needs_placement"], **res})

        finished = routed.with_name(routed.stem + ".finished.kicad_pcb")
        if (fin_s := dl.grant("krt_finish")) is None:
            return spent("the KRT finish")
        fin = krt.route_pcb(
            routed, finished, nets=plan["finish"],
            locked_nets=fr_residual,                  # truthy ⇒ pin all FR copper
            options=krt_options or {}, timeout_s=fin_s)
        # SR-1864: whatever the finish wrote beside either board, the rules files
        # that ship are the input's.
        _copy_sidecars(pcb, routed)
        _copy_sidecars(pcb, finished)
        if not fin.ok:
            return done({"ok": True, "stage": "krt_finish_failed", "reason": fin.reason,
                         "timed_out": _cut(fin),                       # SR-2970
                         "finish_attempted": plan["finish"], "closed": [],
                         "final_residual": fr_residual,
                         "final_residual_count": len(fr_residual),
                         "needs_placement": plan["needs_placement"], **res})

        return _adopt_finish(pcb, routed, finished, fin, fr_report=fr_report, grade=grade,
                             reports=reports, workdir=Path(td), cli=cli, plan=plan,
                             res=res, done=done, per_net=(per_net_finish, krt, krt_options),
                             deadline=dl)


def _adopt_finish(pcb: Path, routed: Path, finished: Path, fin, *, fr_report: dict, grade,
                  reports: dict, workdir: Path, cli: KiCadCli, plan: dict, res: dict,
                  done, per_net: tuple = (False, None, None),
                  deadline: _dl.Deadline | None = None) -> dict:
    """SR-1903 — the SR-1864 adoption gate for the standalone ``cooperative_route``:
    the finish is kept iff it leaves fewer unconnected AND adds no DRC error
    against the input's rules, the offending nets rolled back first
    (:func:`finish_adoption.judge_finish`). Returns the stage result, stamped by
    ``done`` with the verdict of whichever board ``pcb_out`` names."""
    from . import finish_adoption as _fa
    fr_residual = res["fr_residual"]
    # SR-2478: the finish's signal tracks on plane layers go back to FR copper
    # before it is judged, unless the caller opted in to plane routing.
    plane_info = None
    if not (per_net[2] or {}).get("allow_plane_layer_routing"):
        from .plane_layers import detect_plane_layers
        plane_info = detect_plane_layers(pcb)
    from ..pad_spokes import within
    adopt, adoption = _fa.judge_finish_off_planes(
        routed, finished, fr_report=fr_report, grade=grade, workdir=workdir,
        plane_info=plane_info, spokes=within(deadline, rules_from=pcb, cli=cli))
    adoption = {"adopted": adopt is not None,
                "fr_unrouted": _fa.unconnected(fr_report), **adoption}
    base = {"ok": True, "finish_attempted": plan["finish"],
            "needs_placement": plan["needs_placement"], "adoption": adoption,
            **_rules_integrity(fin), "fr_residual": fr_residual,
            "fr_residual_count": len(fr_residual), "classification": plan,
            "backends": res["backends"]}
    if adopt is None:
        adoption["rejected_pcb"] = str(finished)
        if deadline is not None:              # SR-2700: inside what is left
            per_net = (_dl.cap_per_net(per_net[0], deadline), *per_net[1:])
        adopt = _per_net_after_refusal(pcb, routed, plan, per_net, fr_report=fr_report,
                                       grade=grade, workdir=workdir, adoption=adoption)
        if adopt is not None:                 # the refused batch stays at rejected_pcb
            finished = routed.with_name(routed.stem + ".per_net.kicad_pcb")
            _copy_sidecars(pcb, finished)
    if adopt is None:
        return done({**base, "stage": "krt_finish_rejected", "closed": [],
                     "final_residual": fr_residual,
                     "final_residual_count": len(fr_residual),
                     "pcb_out": str(routed), "plane_layers": res.get("plane_layers"),
                     "warnings": [("cooperative finish NOT adopted — "
                                   f"{adoption.get('rejected_reason')}; pcb_out is the "
                                   "Freerouting board")]})
    shipped_report = reports[str(adopt)]
    if adopt != finished:                     # nets were rolled back
        from .orchestrator import _has_copper_pour
        shutil.copy(adopt, finished)
        if _has_copper_pour(finished):        # the rollback left a stale fill
            from silkrein.core.zone_fill_transplant import refill_keeping_fills  # SR-2718
            refill_keeping_fills(cli, finished, baseline=pcb, rules_from=pcb)
    reports[str(finished)] = shipped_report
    final_residual = _open_nets(finished, cli)
    planes = res.get("plane_layers")
    if planes:
        from .plane_layers import detect_plane_layers, plane_layer_report, stages_verdict
        planes = plane_layer_report(              # re-read on the FINAL board
            detect_plane_layers(pcb), pcb, finished,
            allow_routing=planes.get("allow_plane_layer_routing", False),
            **stages_verdict(planes, (fin.stats or {}).get("plane_layers")))
    return done({**base, "stage": ("per_net_finished" if adoption.get("per_net_adopted")
                                   else "krt_finished"),
                 "closed": _closed(fr_residual, final_residual),
                 "final_residual": final_residual,
                 "final_residual_count": _count(final_residual),
                 "pcb_out": str(finished), "plane_layers": planes}, finished)


def _per_net_after_refusal(pcb: Path, routed: Path, plan: dict, per_net: tuple, *,
                           fr_report: dict, grade, workdir: Path,
                           adoption: dict) -> Path | None:
    """SR-2472 for the standalone route: the batch finish was refused, so try the
    residual one net at a time against the Freerouting board. Returns the board
    to adopt (inside ``workdir``; the caller copies it out) or ``None``; the
    summary lands in ``adoption["per_net_finish"]``."""
    from .per_net_finish import after_refusal
    option, krt, krt_options = per_net
    board, pn = after_refusal(pcb, routed, {"classification": plan}, base_report=fr_report,
                              grade=grade, workdir=workdir, option=option,
                              krt_options=krt_options, krt_backend=krt)
    if pn is None:
        return None
    adoption["per_net_finish"] = pn
    if board is None:
        return None
    adoption["per_net_adopted"] = True
    return board


def poured_plane_nets(pcb: Path | str) -> list[str]:
    """Net names that carry a *copper pour* on ``pcb`` (so the KRT finish can
    exclude them — a poured plane already connects its pads; track-routing it is
    noise). Recognises both our emitter form (``(net_name "GND")``) and the
    SES-imported name-form (``(net "GND")``); a keep-out area carries neither a
    non-empty quoted name, so it's excluded. Cheap text scan; deterministic order."""
    import re
    try:
        text = Path(pcb).read_text()
    except OSError:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for m in re.finditer(r"\(zone\b", text):
        window = text[m.start():m.start() + 400]
        nm = re.search(r'\(net_name\s+"([^"]+)"\)', window) \
            or re.search(r'\(net\s+"([^"]+)"\)', window)
        if nm and nm.group(1).strip() and nm.group(1) not in seen:
            seen.add(nm.group(1))
            out.append(nm.group(1))
    return out


def krt_finish_residual(
    routed: Path | str,
    *,
    out_pcb: Optional[Path | str] = None,
    krt_backend: Optional[KiCadRoutingToolsBackend] = None,
    route_nets: Optional[list[str]] = None,
    sidecar_src: Optional[Path | str] = None,
    krt_options: Optional[dict] = None,
    timeout_s: float = 600.0,
    cli: Optional[KiCadCli] = None,
) -> dict:
    """KRT finishes the congestion-class residual of an **already-routed** board.

    The finish half of :func:`cooperative_route`, factored so an existing FR route
    can be augmented WITHOUT re-running Freerouting (the orchestrator already has
    the margin-padded, refilled FR board — re-routing it would discard that copper
    and the load-bearing clearance pad). Classifies the residual with the KRT
    diagnosis, then KRT routes the congestion-class nets while every existing track
    is locked immovable — so it can only *add* copper, never disturb the FR route
    (the strict best-of "never worse" property the cooperative finish relies on).

    ``route_nets`` is forwarded to the KRT diagnosis/finish (poured planes should be
    excluded, e.g. ``["*", "!GND"]``). ``sidecar_src`` is the board whose
    ``.kicad_pro`` / ``.kicad_dru`` carry the real rules (defaults to ``routed``).
    Degrades honestly: KRT unavailable ⇒ ``finished=False`` + the input board
    unchanged; nothing finishable ⇒ same. Returns ``{ok, stage, finished, pcb_out,
    residual, closed, final_residual, needs_placement, classification?}``.

    SR-2700: ``timeout_s`` is the budget of the diagnosis AND the finish together
    (``autoroute`` hands it what is left of its own); a stage the budget cannot
    hold is not started (``stage: "budget_spent"``)."""
    dl = _dl.Deadline(timeout_s)
    cli = cli or KiCadCli()
    krt = krt_backend or KiCadRoutingToolsBackend()
    routed = Path(routed).resolve()
    src = Path(sidecar_src).resolve() if sidecar_src else routed
    res = {"backend": krt.version}

    residual = _open_nets(routed, cli)
    res["residual"] = residual
    if not residual:
        return {"ok": True, "stage": "already_complete", "finished": False,
                "pcb_out": str(routed), "closed": [], "final_residual": [],
                "needs_placement": [], **res,
                **({"ok": False, **_not_graded(routed, res)} if residual is None else {})}

    krt_ok, krt_reason = krt.available()
    if not krt_ok:
        return {"ok": False, "stage": "krt_unavailable", "reason": krt_reason,
                "finished": False, "pcb_out": str(routed),
                "final_residual": residual, "needs_placement": [], **res}

    with shut_during(routed, rules_from=src):     # probe the areas the finish will be given
        plan, early = _finish_plan(dl, routed, residual, krt, route_nets, krt_options, res)
    if early is not None:
        return early

    out = (Path(out_pcb).resolve() if out_pcb
           else routed.with_name(routed.stem + ".finished.kicad_pcb"))
    if (fin_s := dl.grant("krt_finish")) is None:
        return {**_budget_spent(dl, "the KRT finish", routed, residual, res),
                "needs_placement": plan["needs_placement"]}
    _copy_sidecars(src, routed)                   # KRT reads the board's real rules
    fin = krt.route_pcb(routed, out, nets=plan["finish"], locked_nets=residual,
                        options=krt_options or {}, timeout_s=fin_s)
    _copy_sidecars(src, out)
    if not fin.ok:
        return {"ok": True, "stage": "krt_finish_failed", "reason": fin.reason,
                "finished": False, "pcb_out": str(routed), "timed_out": _cut(fin),
                "final_residual": residual,
                "needs_placement": plan["needs_placement"], **res}

    final_residual = _open_nets(out, cli)
    return {"ok": True, "stage": "krt_finished", "finished": True,
            "pcb_out": str(out), "closed": _closed(residual, final_residual),
            "timed_out": _cut(fin),   # SR-2970
            "final_residual": final_residual,
            "needs_placement": plan["needs_placement"],
            "plane_layers": (fin.stats or {}).get("plane_layers"),   # SR-1824
            **_rules_integrity(fin), **res}


def _budget_spent(dl: _dl.Deadline, what: str, routed: Path, residual: list[str],
                  res: dict) -> dict:
    """SR-2700: :func:`krt_finish_residual`'s result when ``what`` cannot start
    inside the budget — the input board unchanged, nothing finished."""
    return {"ok": True, "stage": "budget_spent", "reason": dl.spent_reason(what),
            "finished": False, "pcb_out": str(routed), "closed": [],
            "final_residual": residual, "needs_placement": [], "budget": dl.to_dict(),
            "budget_stage": next((r["stage"] for r in reversed(dl.stages)   # SR-2970
                                  if r.get("skipped")), None),
            **res}


def _cut(fin) -> bool:
    """SR-2970: was this KRT run cut by its budget (killed, or checkpoint-stopped)?"""
    return bool((fin.stats or {}).get("timed_out"))


def _fanout_within(fanout_options: dict | None, dl: _dl.Deadline) -> dict | None:
    """``fanout_options`` with the KRT fanout's own timeout (180 s by default)
    held inside what is left of ``dl``; ``None`` when that cannot hold it."""
    from inspect import signature
    opts = dict(fanout_options or {})
    cap = opts.get("timeout_s", signature(generate_fanout).parameters["timeout_s"].default)
    if (got := dl.grant("fanout", cap)) is None:
        return None
    opts["timeout_s"] = got
    return opts


def _finish_plan(dl: _dl.Deadline, routed: Path, residual: list[str], krt, route_nets,
                 krt_options: dict | None, res: dict) -> tuple[dict | None, dict | None]:
    """:func:`krt_finish_residual`'s diagnosis: ``(plan, None)``, or ``(None,
    result)`` when it cannot start inside ``dl`` or leaves nothing to finish."""
    if (diag_s := dl.grant("krt_diagnosis")) is None:
        return None, _budget_spent(dl, "the KRT diagnosis", routed, residual, res)
    diag = diagnose_routability(
        routed, route_nets=route_nets, backend=krt,
        timeout_s=diag_s,                    # SR-2478: never the probe's 180 s
        allow_plane_layer_routing=bool(      # SR-1824: probe as the finish routes
            (krt_options or {}).get("allow_plane_layer_routing")))
    plan = _partition_residual(residual, diag)
    res["classification"] = plan
    if not plan["finish"]:
        return None, {"ok": True, "stage": "all_placement_bound", "finished": False,
                      "pcb_out": str(routed), "closed": [], "final_residual": residual,
                      "needs_placement": plan["needs_placement"], **res}
    return plan, None

"""Per-net greedy fallback for a REFUSED cooperative KRT finish (SR-2472).

The whole-residual finish (:mod:`cooperative`, adopted by
:func:`finish_adoption.judge_finish`) is all-or-nothing once its rollbacks run
out. On solar_charger under Freerouting 2.5.0 (SR-2430) it closes 114 -> 51
unconnected and is refused: it adds 10 ``starved_thermal`` errors that name
zone thermals, not KRT copper, so neither the closure rollback (SR-1933) nor the
net rollback can attribute them. Finished one at a time, SWDIO alone was
adoptable (113, no added error) while MCU_RESET and DISPLAY_RESET alone each
added one ``starved_thermal``. The batch verdict threw SWDIO away with them.

**This module is that one-net-at-a-time finish, run only after the batch is
refused.** It never touches a result the batch finish adopted.

**The loop** (:func:`run_per_net_finish`). Starting from the board the batch
finish was judged against (the *accepted* board), for each residual net in
:func:`order_nets` order:

1. route THAT net alone (``route_one``; by default KRT with every other piece
   of copper on the accepted board locked — what the batch finish does, one
   net wide);
2. if the router added no copper, or laid signal track copper on one of the
   board's plane layers (SR-1824 — the batch finish's own guard,
   :func:`.plane_layers.signal_tracks_added_by_net`, SR-2478; KRT's stub layer
   swap used to ignore the FORBIDDEN layer cost, which is how VBUS reached the
   In1.Cu GND plane on solar), refuse without grading;
3. otherwise refill and grade the candidate with KiCad DRC against the INPUT
   board's rules (the caller's ``grade``, the same one the batch was judged
   by);
4. adopt the net iff :func:`finish_adoption.adoption_verdict` against the
   *current accepted board* says so: unconnected strictly drops AND no DRC
   error type count rises. The candidate becomes the accepted board;
5. otherwise drop the candidate. The candidate is a whole-board copy, so
   dropping it rolls back exactly that net's copper (and anything else the
   router moved), byte for byte.

Each adoption is judged against the board before it, so the chain is
monotone: unconnected falls with every adopted net and no error type ever
rises. The final board is checked once more against the original board's
report (a pure comparison, no DRC); if that fails the whole fallback is
discarded.

**Order** (:func:`order_nets`): nets the refused batch finish DID close come
first (it showed a route exists), then shortest MEAN open length (the
straight-line distance between the two items of each of the net's
``unconnected_items`` in the refilled report, averaged over them), then more
open items, then name. Shortest-first is the classic sequential-routing order:
a short connection has the fewest alternative paths, so it should get its
corridor before a long net spends it; it lays the least copper, so it blocks
the fewest later nets; and it cuts the least pour, which is how a finish
strands a pad (``starved_thermal``, the GND opens of SR-2430). The mean, not the
sum, because every net costs about one router run and one DRC whatever its
size: +3V0 on solar has 16 opens of 3.5 mm each and closes 12 of them in one
run, and by summed length it sorted behind 40 single-open nets. More opens
breaks a tie for the same reason. Under the budget cap this spends the time on
the likeliest, largest wins (measured on solar's 62 residual nets: 72 vs 88
unconnected at the 600 s mark, 62 vs 80 at 900 s, the same 59 uncapped).

**Budget**: at most ``max_nets`` routed and graded, and no new net started
after ``budget_s`` wall seconds. Nets not reached are reported ``not_tried``.

The router is engine-agnostic: the loop sees a routed board and a grader,
never which router laid the board. It is wired where a batch finish can be
refused: ``autoroute(cooperative=True)`` and the standalone
``cooperative_route``.
"""
from __future__ import annotations

import math
import re
import shutil
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from . import finish_adoption as _fa

#: Nets routed + graded at most, per call.
DEFAULT_MAX_NETS = 64

#: Wall seconds after which no new net is started (a net already started
#: finishes). One KRT run plus one refilled DRC per net is 15-30 s on
#: solar_charger (busy box), so the default reaches ~45 of its 62 nets there.
DEFAULT_BUDGET_S = 900.0

#: Upper bound on one net's router run.
DEFAULT_NET_TIMEOUT_S = 120.0

_NET_RE = re.compile(r"\[([^\]]+)\]")


def settings(option: Any) -> dict[str, Any] | None:
    """The fallback's settings from the caller's ``per_net_finish`` option, or
    ``None`` when it is switched off.

    ``None`` / ``True`` (and an absent option) mean ON with the defaults;
    ``False`` means OFF; a dict is ON with ``max_nets`` / ``budget_s`` /
    ``net_timeout_s`` overridden, and ``{"enabled": False}`` is OFF."""
    if option is False:
        return None
    cfg = {"max_nets": DEFAULT_MAX_NETS, "budget_s": DEFAULT_BUDGET_S,
           "net_timeout_s": DEFAULT_NET_TIMEOUT_S}
    if isinstance(option, dict):
        if option.get("enabled") is False:
            return None
        cfg.update({k: option[k] for k in cfg if option.get(k) is not None})
    return cfg


def open_items_by_net(report: dict | None) -> dict[str, dict[str, float]]:
    """``{net: {"opens": n, "ratsnest_mm": mm}}`` over ``report``'s
    ``unconnected_items``: how many open pairs name the net, and the summed
    straight-line distance between each pair's two items (the mean open
    length is ``ratsnest_mm / opens``)."""
    out: dict[str, dict[str, float]] = {}
    for v in ((report or {}).get("unconnected_items") or []):
        items = v.get("items") or []
        nets = {n for it in items for n in _NET_RE.findall(str(it.get("description", "")))
                if n and n != "<no net>"}
        pts = [(float((it.get("pos") or {}).get("x", 0.0)),
                float((it.get("pos") or {}).get("y", 0.0))) for it in items
               if "x" in (it.get("pos") or {})]
        dist = math.dist(pts[0], pts[1]) if len(pts) >= 2 else 0.0
        for n in nets:
            row = out.setdefault(n, {"opens": 0, "ratsnest_mm": 0.0})
            row["opens"] += 1
            row["ratsnest_mm"] += dist
    return out


def order_nets(candidates: Iterable[str], report: dict | None,
               batch_closed: Iterable[str] = ()) -> list[dict[str, Any]]:
    """The candidates in the order the loop tries them (module docstring):
    nets the batch finish closed first, then shortest mean open length, more
    open items, name. Each row is ``{net, opens, ratsnest_mm, mean_open_mm,
    batch_closed}``;
    a candidate with no open item in ``report`` gets ``opens: 0`` and is kept
    (the loop reports it, it does not route it)."""
    stats = open_items_by_net(report)
    closed = set(batch_closed)
    rows = []
    for net in dict.fromkeys(candidates):            # de-dup, keep first
        s = stats.get(net, {"opens": 0, "ratsnest_mm": 0.0})
        opens = int(s["opens"])
        rows.append({"net": net, "opens": opens, "ratsnest_mm": round(s["ratsnest_mm"], 3),
                     "mean_open_mm": round(s["ratsnest_mm"] / opens, 3) if opens else 0.0,
                     "batch_closed": net in closed})
    rows.sort(key=lambda r: (not r["batch_closed"], r["mean_open_mm"], -r["opens"], r["net"]))
    return rows


RouteOne = Callable[[Path, Path, str, float], tuple[bool, str | None]]


def krt_route_one(krt_backend, krt_options: dict | None = None) -> RouteOne:
    """``route_one(board, out, net, timeout_s) -> (ok, reason)`` over KRT:
    route ``net`` alone with every other piece of copper on ``board`` locked
    (``locked_nets`` truthy pins all copper but the routed nets', the batch
    finish's own mechanism)."""
    def route_one(board: Path, out: Path, net: str, timeout_s: float) -> tuple[bool, str | None]:
        br = krt_backend.route_pcb(board, out, nets=[net], locked_nets=[net],
                                   options=dict(krt_options or {}), timeout_s=timeout_s)
        return bool(br.ok and out.exists()), (None if br.ok else str(br.reason))
    return route_one


def _copy_rules(src_pcb: Path, dst_pcb: Path) -> None:
    for ext in (".kicad_pro", ".kicad_dru"):
        sc = src_pcb.with_suffix(ext)
        if sc.exists():
            shutil.copy(sc, dst_pcb.with_suffix(ext))


def run_per_net_finish(
    pcb: Path,
    board: Path,
    *,
    base_report: dict,
    candidates: Iterable[str],
    grade: Callable[[Path], dict],
    route_one: RouteOne,
    workdir: Path,
    batch_closed: Iterable[str] = (),
    max_nets: int = DEFAULT_MAX_NETS,
    budget_s: float = DEFAULT_BUDGET_S,
    net_timeout_s: float = DEFAULT_NET_TIMEOUT_S,
    plane_layers: Iterable[str] | dict = (),
    clock: Callable[[], float] = time.monotonic,
) -> tuple[Path | None, dict[str, Any]]:
    """The per-net greedy loop (module docstring) over ``board``, whose
    refilled DRC report is ``base_report``.

    ``pcb`` is the INPUT board: its rules files are staged beside every
    candidate (the router reads the board's real rules) and ``grade`` must
    judge against them. ``board`` is never written. ``plane_layers`` are the
    layers no candidate may add signal track copper to (empty = no such check):
    :func:`.plane_layers.detect_plane_layers`'s dict, whose plane nets may tap
    their own plane (SR-2478, the batch finish's rule), or bare layer names. Returns ``(accepted board
    | None, summary)``: the path of the last adopted candidate inside
    ``workdir``, or ``None`` when no net was adopted. ``summary``::

        {"order": "batch_closed, mean_open_mm, -opens, name",
         "max_nets", "budget_s",
         "nets": [{net, opens, ratsnest_mm, mean_open_mm, batch_closed,
                   outcome, reason,
                   unconnected_before, unconnected_after,
                   errors_added_by_type, secs}, ...],
         "tried", "adopted", "refused", "not_tried", "adopted_nets",
         "unconnected_before", "unconnected_after",
         "errors_by_type_before", "errors_by_type_after",
         "stopped_by": None | "max_nets" | "budget_s", "secs"}

    ``outcome`` is ``adopted`` / ``refused`` / ``not_tried``; a ``refused``
    row with ``unconnected_after: None`` was not graded (the router failed or
    added nothing)."""
    pcb, board, workdir = Path(pcb), Path(board), Path(workdir)
    t0 = clock()
    rows = order_nets(candidates, base_report, batch_closed)
    cur = workdir / "pernet.base.kicad_pcb"
    shutil.copy(board, cur)
    _copy_rules(pcb, cur)
    cur_report, tried, stopped_by = base_report, 0, None
    for i, row in enumerate(rows):
        row.update(outcome="not_tried", reason=None, unconnected_before=None,
                   unconnected_after=None, errors_added_by_type={}, secs=0.0)
        if row["opens"] == 0:
            row["reason"] = "no open item names this net on the accepted board"
            continue
        if stopped_by is None and tried >= max_nets:
            stopped_by = "max_nets"
        if stopped_by is None and clock() - t0 >= budget_s:
            stopped_by = "budget_s"
        if stopped_by is not None:
            row["reason"] = f"budget: stopped by {stopped_by}"
            continue
        tried += 1
        t_net = clock()
        timeout = max(1.0, min(net_timeout_s, budget_s - (t_net - t0)))
        cand = workdir / f"pernet.{i:03d}.kicad_pcb"
        rep = _try_net(pcb, cur, cur_report, cand, row, grade, route_one, timeout,
                       plane_layers if isinstance(plane_layers, dict) else tuple(plane_layers))
        if rep is not None:
            cur, cur_report = cand, rep
        row["secs"] = round(clock() - t_net, 1)
    adopted = _final_check(_summary(rows, base_report, cur_report, tried, stopped_by,
                                    max_nets, budget_s), base_report, cur_report)
    adopted[1]["secs"] = round(clock() - t0, 1)
    return (cur if adopted[0] else None), adopted[1]


def _try_net(pcb: Path, cur: Path, cur_report: dict, cand: Path, row: dict,
             grade: Callable[[Path], dict], route_one: RouteOne,
             timeout_s: float, plane_layers: tuple | dict = ()) -> dict | None:
    """Route ``row["net"]`` alone from the accepted board ``cur`` into
    ``cand``, grade it, and fill ``row``. Returns the candidate's report when
    it is adopted, else ``None`` (the candidate is simply not used — that IS
    the rollback)."""
    row["unconnected_before"] = _fa.unconnected(cur_report)
    row["outcome"] = "refused"
    ok, why = route_one(cur, cand, row["net"], timeout_s)
    if not ok:
        row["reason"] = f"router failed: {why}"
        return None
    if not _fa.changed_nets(cur.read_text(), cand.read_text()):
        row["reason"] = "router added no copper"
        return None
    if (on_planes := _plane_tracks_added(cur, cand, plane_layers)):
        row["reason"] = f"router laid track copper on plane layer(s) {on_planes}"
        return None
    _copy_rules(pcb, cand)
    rep = grade(cand)
    verdict = _fa.adoption_verdict(cur_report, rep)
    row["unconnected_after"] = verdict["finished_unrouted"]
    row["errors_added_by_type"] = verdict["errors_added_by_type"]
    if not verdict["adopt"]:
        b, a = row["unconnected_before"], row["unconnected_after"]
        added = row["errors_added_by_type"]
        row["reason"] = (verdict["reason"] if a is None else
                         f"unconnected {b} -> {a}: routes no more" if a >= b else
                         f"unconnected {b} -> {a} but ADDS DRC errors {added}")
        return None
    row["outcome"] = "adopted"
    return rep


def _plane_tracks_added(cur: Path, cand: Path, layers: tuple | dict) -> dict[str, int]:
    """``{layer: n}``: signal track items ``cand`` has on each plane layer
    beyond what ``cur`` already had there — the reader the batch finish uses
    too (:func:`.plane_layers.signal_tracks_added_by_net`, SR-2478). ``layers``
    is :func:`.plane_layers.detect_plane_layers`'s dict (a plane's own nets
    may tap it, as SR-1824 counts them) or a bare tuple of layer names (every
    track counts)."""
    info = layers if isinstance(layers, dict) else {"layers": list(layers), "detail": {}}
    if not info.get("layers"):
        return {}
    from .plane_layers import signal_tracks_added_by_net
    out: dict[str, int] = {}
    for per in signal_tracks_added_by_net(info, cur, cand).values():
        for lay, n in per.items():
            out[lay] = out.get(lay, 0) + n
    return dict(sorted(out.items()))


def _summary(rows: list[dict], base_report: dict, cur_report: dict, tried: int,
             stopped_by: str | None, max_nets: int, budget_s: float) -> dict[str, Any]:
    return {
        "order": "batch_closed, mean_open_mm, -opens, name",
        "max_nets": max_nets, "budget_s": budget_s, "nets": rows, "tried": tried,
        "adopted": sum(r["outcome"] == "adopted" for r in rows),
        "refused": sum(r["outcome"] == "refused" for r in rows),
        "not_tried": sum(r["outcome"] == "not_tried" for r in rows),
        "adopted_nets": [r["net"] for r in rows if r["outcome"] == "adopted"],
        "unconnected_before": _fa.unconnected(base_report),
        "unconnected_after": _fa.unconnected(cur_report),
        "errors_by_type_before": _fa.errors_by_type(base_report),
        "errors_by_type_after": _fa.errors_by_type(cur_report),
        "stopped_by": stopped_by}


def _final_check(summary: dict[str, Any], base_report: dict,
                 cur_report: dict) -> tuple[bool, dict[str, Any]]:
    """Whether the accepted board ships: some net was adopted AND the board
    still passes :func:`finish_adoption.adoption_verdict` against the board
    the fallback started from. The chain is monotone, so the second half is
    defensive; when it fails nothing ships and ``discarded`` says why."""
    if not summary["adopted_nets"]:
        return False, summary
    final = _fa.adoption_verdict(base_report, cur_report)
    if final["adopt"]:
        return True, summary
    summary.update(discarded=final["reason"], adopted_nets=[],
                   unconnected_after=summary["unconnected_before"],
                   errors_by_type_after=summary["errors_by_type_before"])
    return False, summary


def after_refusal(pcb: Path, board: Path, fin: dict, *, base_report: dict,
                  grade: Callable[[Path], dict], workdir: Path, option: Any = None,
                  krt_options: dict | None = None, krt_backend=None,
                  route_one: RouteOne | None = None,
                  ) -> tuple[Path | None, dict[str, Any] | None]:
    """The fallback as the cooperative finishes call it, once their batch
    finish was REFUSED. ``fin`` is the batch finish's result
    (:func:`cooperative.krt_finish_residual`'s shape): its
    ``classification["finish"]`` is the candidate list (placement-bound nets
    stay out, as they did from the batch) and its ``closed`` the nets the
    batch closed. ``option`` is the caller's ``per_net_finish`` option
    (:func:`settings`). Returns ``(None, None)`` when switched off or there is
    nothing to try, else :func:`run_per_net_finish`'s pair."""
    cfg = settings(option)
    candidates = list(((fin or {}).get("classification") or {}).get("finish") or [])
    if cfg is None or not candidates:
        return None, None
    planes: dict = {}
    if not (krt_options or {}).get("allow_plane_layer_routing"):
        from .plane_layers import detect_plane_layers
        planes = detect_plane_layers(pcb)        # SR-2478: the batch finish's guard
    if route_one is None:
        if krt_backend is None:
            from .routability import KiCadRoutingToolsBackend
            krt_backend = KiCadRoutingToolsBackend()
        route_one = krt_route_one(krt_backend, krt_options)
    return run_per_net_finish(
        pcb, board, base_report=base_report, candidates=candidates, grade=grade,
        route_one=route_one, workdir=workdir, batch_closed=fin.get("closed") or (),
        max_nets=int(cfg["max_nets"]), budget_s=float(cfg["budget_s"]),
        net_timeout_s=float(cfg["net_timeout_s"]), plane_layers=planes)

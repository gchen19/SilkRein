"""diagnose_routability: the placement-vs-routing diagnostic entry point.

Split out of :mod:`routability` (SR-1686); re-exported there.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Optional

from silkrein.core.keepout_zone_flags import shut_copy

from . import krt_hole_rule, krt_net_args, krt_pth_layers
from .krt_run import main_pass_order
from .routability_backend import (
    KiCadRoutingToolsBackend,
)
from .routability_board_rules import (
    _board_netclass_rules,
    _stage_project_file,
)
from .routability_census import probe_census
from .routability_finalize import (
    CONFIRM_POUR_MODES,
    confirm_pour_census,
    credit_finalize_closed,
)
from .routability_locate import BoardGeometry, routing_layers
from .routability_summary import (
    _decode,
    _merge_failures,
    _reconciled_summary,
    _split_net_blocks,
    _sub_rule_rescued,
)

#: A probe's time limit. It was 180 s; KRT 0.25 needs 160-260 s on a busy machine
#: for the UFBGA-81 test board, and a probe that is cut off explains nothing (#908).
PROBE_TIMEOUT_S = 360.0

# --- the diagnostic entry point ---------------------------------------------


def diagnose_routability(
    pcb: Path | str,
    *,
    route_nets: Optional[list[str]] = None,
    grid_step: Optional[float] = 0.05,
    clearance: Optional[float] = None,
    track_width: Optional[float] = None,
    max_ripup: int = 8,
    timeout_s: float = PROBE_TIMEOUT_S,
    backend: Optional[KiCadRoutingToolsBackend] = None,
    keep_log: Optional[Path | str] = None,
    allow_plane_layer_routing: bool = True,
    check_stability: bool = False,
    ordering: str | None = None,
    confirm_pour: str | None = None,
    confirm_width_mm: float | None = None,
) -> dict:
    """Probe ``pcb`` for routability and return a structured failure report.

    ``allow_plane_layer_routing`` (SR-1824): ``False`` probes with track copper
    forbidden on the board's plane layers (:mod:`.plane_layers`), which is what
    ``autoroute`` routes under; the cooperative finish passes it so its
    congestion/placement split matches the finish it then runs. The standalone
    default stays ``True`` (the probe as it has always run) because placement
    scoring is calibrated on it.

    READ-ONLY: KRT routes into a discarded temp file; ``pcb`` is never touched.
    The value is the diagnosis, not the route — use the production
    :func:`autoroute` (Freerouting) to actually route.

    Parameters
    ----------
    route_nets
        KRT net patterns (fnmatch; ``!`` prefix excludes). ``None`` = all nets.
        On boards where ground is poured rather than routed, pass
        ``["*", "!GND"]`` so GND-as-tracks doesn't show up as noise failures
        (mirrors the Freerouting plane-net contract).
    grid_step, clearance, track_width
        Probe geometry. ``grid_step`` defaults to 0.05 mm (fine enough to
        resolve a 0.4 mm-pitch corridor; KRT's own default 0.1 mm over-reports
        blocking on fine-pitch parts). For ``clearance``/``track_width``:
        an explicit value always wins; when left ``None`` we auto-read the
        board's own Default-netclass clearance/width from the sibling
        ``.kicad_pro`` (see :func:`_board_netclass_rules`) so the probe
        reflects the board's actual design rules rather than KRT's generic
        0.25/0.3 mm defaults. If no project file is found we fall through to
        KRT's defaults — identical to the prior behavior. The
        ``rules_source`` key in the result reports which path was taken per
        dimension. The placement-vs-congestion classification is qualitative
        and robust to the exact values; they mainly affect borderline pads.
    max_ripup
        How hard KRT tries before declaring a failure (higher = fewer
        false-positive congestion failures).

    Returns
    -------
    dict with::

        {
          "ok": bool, "available": bool, "pcb": str, "router": "KRT vX.Y.Z",
          "summary": {nets_routed, nets_failed, pads_connected, pads_total,
                      placement_bound_nets, congestion_nets},
          "probe_geometry": {clearance, track_width},  # mm actually used (None=KRT default)
          "rules_source": {"clearance": src, "track_width": src},
              # src is "explicit" | "kicad_pro" | "krt_default"
          "routed_nets": [...],
          "failed": [ {net, multipoint, failed_pads:[{component,pad,pos_mm}],
                       stuck_at:[...], blockers:[net...], blocking_objects:[...],
                       blocker_kind, krt_verdict, placement_bound,
                       placement_bound_reason, boxed_by, stable, hint},
                      ... ],
          "placement_bound": [net...],   # placement_bound is True — the placer's subset
          "undetermined": [net...],      # placement_bound is None — see below
          "stability": {...},            # only with check_stability=True
          "sub_rule_rescued": [net...],  # normally [] — see below
          "plane_layers": {layers, detail, rule, allow_plane_layer_routing,
                           restricted, note?},   # SR-1903 — see below
          "census": {complete, nets_expected, nets_reported, pads_expected,
                     missing, already_connected},  # SR-2572 — see below
          "elapsed_s": float,
        }

    **The census is checked against the board (SR-2572).** ``census`` counts the
    board's multi-pad nets the ``route_nets`` selection takes and the nets the
    probe gave a verdict on. When any is missing the result is ``ok: False``,
    ``partial: True`` and ``reason`` names them — a partial read of KRT's
    output is never returned as the answer. ``complete: None`` means the board
    could not be parsed, so the census went unchecked.

    **Failures are located (SR-2041).** Per failed net:

    * ``failed_pads`` — the pads left unconnected, board mm. KRT lists them for
      a multipoint net; for a single-ended net they are the net's pads.
    * ``stuck_at`` — where the search died: ``{side: source|target, pos_mm,
      layer, component, pad, iterations, neighbors_blocked: [n, 8],
      start_blocked}``.
    * ``blocking_objects`` — what KRT named in the way, resolved against the
      board: ``{kind: pad|track|via|keepout_zone|copper, net, ref, pad, pos_mm,
      layer, origin: footprint|probe_laid|pre_existing|unknown, distance_mm,
      evidence, [segment_mm], [same_footprint], [unresolved]}``. ``origin:
      probe_laid`` is a track in the probe's output that the input board did
      not have. Track positions are read off the probe's FINAL copper.
      ``blockers`` stays the flat list of the nets involved.
    * ``placement_bound`` is ``True`` only with a static blocker named (a
      footprint pad, copper the board already carried, a keep-out). It is
      ``False`` when the blocker is the probe's own track — KRT calls that
      "no rippable blockers" too — and ``None`` when nothing could be named;
      ``placement_bound_reason`` says which. **Never ``True`` with nothing
      named.** ``krt_verdict`` keeps KRT's own word.
    * ``boxed_by`` says whose copper it is: ``other_parts`` (the placer's to
      fix), ``own_footprint_pins`` (every static blocker is a neighbouring
      pin of the stuck pad's own part, or pre-existing copper reaching such a
      pin — a pin-pitch / design-rule limit that moving parts does not
      change), ``pre_existing_copper`` (no other part's pad; copper the board
      already carried, not traced to those pins — a re-route, not a move),
      ``probe_tracks``, or ``None`` (SR-2094).

    **Stability is opt-in (``check_stability=True``).** A second probe runs
    concurrently under a different KRT net order and each failure gets
    ``stable``: ``True`` if it failed under both orders, ``False`` if only
    under this one (an order effect — do not move parts for it). The
    ``stability`` block lists both orders, the nets that failed only under the
    alternate one, and both runtimes. When KRT took the nets in the same order in
    both probes (its ``inside_out`` sorts a ball-grid's nets only, and leaves the rest
    in the board's order), the second is no evidence: ``checked`` is ``False`` with
    a ``reason`` and ``stable`` stays ``None``. It costs a second KRT process (about one
    extra probe of CPU; wall-clock grows only by the slower of the two).
    ``ordering`` pins the primary order (KRT ``--ordering``; default KRT's own,
    ``mps``).

    What the probe cannot say, because KRT does not: which obstacle closes an
    escape corridor beyond the stuck cell's 8 neighbours, and whether a board
    outline or keep-out (rather than copper) blocked a cell.

    **The probe is rules-bound (SR-1074).** KRT >= 0.16 ends a run with a
    per-net fine-parameter rescue that re-routes each failed net below the
    board's design rules (narrowed track, clearance stepped to the fab floor)
    and then rewrites the sibling ``.kicad_pro`` down to match, so the run
    reports the net *routed*. On the T8 ``boxed_pad`` toy that turned a
    genuine ``placement_bound`` verdict into "4/4 routed" while the copper it
    produced carries 17 DRC errors against the board's own rules — and
    Freerouting still leaves the net unconnected. We therefore run KRT with
    ``KICAD_NET_RESCUE=0``, and any net a KRT rescues anyway is counted as
    failed and listed in ``sub_rule_rescued``. KRT >= 0.25.1 asks the same finer
    grid and narrower sizes for a boxed net in its plan of the nets together,
    before the main pass, so the probe runs with ``KICAD_PLAN_TOGETHER=0`` too
    (#980). Actual *routing* (``route_pcb``
    / the cooperative router) is unaffected: there the rescue is a feature.

    **Plane layers are reported, not assumed (SR-1903).** ``plane_layers`` names
    the layers :mod:`.plane_layers` detects as planes and whether the probe was
    kept off them (``restricted``). With the standalone default they are left
    routable and ``note`` says so.

    **Pour nets can be confirmed with a thin trace (SR-2802, opt-in).**
    ``confirm_pour="report"`` routes, on the probe's own board, a thin trace
    (``confirm_width_mm``, default the board's ``min_track_width``) through
    every routed net that owns a zone and whose pads KiCad does not join with
    the zone fills stripped, and reports it under ``pour_confirm``
    (:mod:`.pour_confirm`: ``confirmed`` / ``unconfirmed`` with reasons /
    ``track_complete``). The census is unchanged. ``"require"`` also moves an
    ``unconfirmed`` net from routed to failed (``pour_confirm["withheld"]``).
    Off by default: one extra KRT run and two DRCs, ~15-40 s on a board with
    pours.

    When KRT isn't installed the call returns ``{"ok": False, "available":
    False, "reason": ...}`` rather than raising — callers treat it as "no
    diagnosis available", never as a routing failure.
    """
    confirm_pour = _confirm_mode(confirm_pour)
    pcb = Path(pcb).resolve()
    backend = backend or KiCadRoutingToolsBackend()
    avail, reason = backend.available()
    base = {"available": avail, "pcb": str(pcb),
            "router": f"KRT v{backend.version}"}
    if not avail:
        return {"ok": False, "reason": reason, **base}
    if not pcb.exists():
        return {"ok": False, "available": True,
                "reason": f"pcb not found: {pcb}", **base}

    # Resolve probe geometry: explicit arg wins; else auto-read the board's
    # Default-netclass rules from the sibling .kicad_pro; else KRT's defaults.
    auto_clearance, auto_track_width = _board_netclass_rules(pcb)

    def _resolve(explicit, auto):
        if explicit is not None:
            return explicit, "explicit"
        if auto is not None:
            return auto, "kicad_pro"
        return None, "krt_default"

    clearance, clearance_src = _resolve(clearance, auto_clearance)
    track_width, track_width_src = _resolve(track_width, auto_track_width)

    def _run(order: str | None, log: Path | str | None, main: bool = True) -> dict:
        return _probe_once(
            pcb, backend, route_nets=route_nets, grid_step=grid_step,
            clearance=clearance, track_width=track_width, max_ripup=max_ripup,
            timeout_s=timeout_s, keep_log=log, ordering=order,
            allow_plane_layer_routing=allow_plane_layer_routing,
            confirm=(confirm_pour if main else None, confirm_width_mm))

    alt: dict | None = None
    alt_order = _alternate_ordering(ordering)
    if check_stability:
        # Two KRT processes side by side: the second one is the whole cost.
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_main = pool.submit(_run, ordering, keep_log)
            f_alt = pool.submit(_run, alt_order, None, False)
            run, alt = f_main.result(), f_alt.result()
    else:
        run = _run(ordering, keep_log)
    if "error" in run:
        return {"ok": False, "available": True, **run["error"], **base}

    summary, failed, plane = run["summary"], run["failed"], run["plane"]
    stability = None
    if alt is not None:
        stability = _stability(failed, run, alt,
                               ordering or _KRT_DEFAULT_ORDERING, alt_order)
    placement_bound = [f.net for f in failed if f.placement_bound]
    undetermined = [f.net for f in failed if f.placement_bound is None]
    congestion = [f.net for f in failed if f.blocker_kind == "congestion"]
    rescued = _sub_rule_rescued(summary)
    # A sub-rule rescue is a failure, not a route — keep both tallies honest
    # even on a KRT that ignored KICAD_NET_RESCUE=0.
    routed_nets = [n for n in (summary.get("routed_single", []) or [])
                   if n not in set(rescued)]

    out = {
        "ok": True,
        **base,
        "summary": {
            "nets_routed": len(routed_nets),
            "nets_failed": len(failed),
            "pads_connected": summary.get("multipoint_pads_connected"),
            "pads_total": summary.get("multipoint_pads_total"),
            "placement_bound_nets": len(placement_bound),
            "congestion_nets": len(congestion),
        },
        "probe_geometry": {"clearance": clearance, "track_width": track_width},
        "rules_source": {"clearance": clearance_src,
                         "track_width": track_width_src},
        "routed_nets": routed_nets,
        "failed": [f.to_dict() for f in failed],
        "placement_bound": placement_bound,
        # placement_bound is None: the probe could not name what is in the way,
        # or could not tell a static blocker from its own copper. NOT a
        # placement verdict (SR-2041) — each entry's reason says which.
        "undetermined": undetermined,
        # Non-empty ⇒ this KRT ran its rescue despite KICAD_NET_RESCUE=0 and
        # the named nets connect only below the board's rules. They are already
        # counted as failures above; this is the audit trail.
        "sub_rule_rescued": rescued,
        # SR-2723: pour nets the main pass left open and KRT's in-run plane
        # finalize closed, the KiCad oracle verifying them — counted routed.
        "finalize_closed": summary.get("finalize_closed") or [],
        "plane_layers": _probe_plane_layers(*plane, allow_plane_layer_routing),
        "elapsed_s": run["elapsed_s"],
    }
    if stability is not None:
        out["stability"] = stability
    if run.get("pour_confirm") is not None:
        out["pour_confirm"] = run["pour_confirm"]
    return _apply_census(out, pcb, summary, route_nets)


def _apply_census(out: dict, pcb: Path, summary: dict, route_nets) -> dict:
    """SR-2572 — reconcile the census against the board before returning it.

    A result whose routed + failed nets do not cover the board's multi-pad
    nets is a PARTIAL read of KRT's output, not a diagnosis: it comes back
    ``ok: False``, ``partial: True``, with ``census`` giving both sides. The
    routed/failed lists are kept — they are what the probe did see."""
    out["census"] = probe_census(
        pcb, routed=out["routed_nets"], failed=[f["net"] for f in out["failed"]],
        already_connected=summary.get("already_connected") or (),
        route_nets=route_nets)
    if out["census"]["complete"] is False:
        c = out["census"]
        out.update(ok=False, partial=True, reason=(
            f"census incomplete: the probe reported on {c['nets_reported']} of "
            f"the board's {c['nets_expected']} multi-pad nets; no verdict on "
            f"{', '.join(c['missing'][:12])}"
            + (f" (+{len(c['missing']) - 12} more)" if len(c["missing"]) > 12 else "")))
    return out


_KRT_DEFAULT_ORDERING = "mps"


def _confirm_mode(mode: str | None) -> str | None:
    """SR-2802: ``None`` / ``"off"`` → ``None``; a known mode as is; else raise."""
    if mode in (None, "off"):
        return None
    if mode not in CONFIRM_POUR_MODES:
        msg = f"confirm_pour must be one of {CONFIRM_POUR_MODES}, 'off' or None, got {mode!r}"
        raise ValueError(msg)
    return mode


def _alternate_ordering(primary: str | None) -> str:
    """The net order the stability probe runs under: KRT's ``inside_out``,
    unless that is the primary, in which case its default ``mps``."""
    return "mps" if primary == "inside_out" else "inside_out"


def _stability(failed: list, run: dict, alt: dict, order: str, alt_order: str) -> dict:
    """Mark each failure ``stable`` (failed under both net orders) and return
    the ``stability`` block. A dead alternate probe marks nothing: an order
    that produced no verdict is not evidence that a failure is real. Neither is a
    second run in the same order (#1010)."""
    block = {"checked": "error" not in alt, "orderings": [order, alt_order],
             "elapsed_s": [run["elapsed_s"], alt.get("elapsed_s")]}
    if "error" in alt:
        block["reason"] = alt["error"].get("reason")
        return block
    if run["net_order"] == alt["net_order"]:
        block.update(checked=False, reason=(
            f"KRT took the nets in the same order under {order} and {alt_order}, so the "
            f"second probe cannot tell an order effect from a real failure"))
        return block
    theirs = {f.net for f in alt["failed"]}
    for f in failed:
        f.stable = f.net in theirs
    ours = {f.net for f in failed}
    block.update({
        "failed_both": [f.net for f in failed if f.stable],
        "failed_only_under": {
            order: [f.net for f in failed if not f.stable],
            alt_order: [f.net for f in alt["failed"] if f.net not in ours]},
        "nets_failed": [len(failed), len(alt["failed"])],
    })
    return block


def _probe_once(pcb: Path, backend: KiCadRoutingToolsBackend, *, route_nets,
                grid_step, clearance, track_width, max_ripup, timeout_s,
                keep_log, ordering, allow_plane_layer_routing,
                confirm=(None, None)) -> dict:
    """One KRT run. ``{"summary", "failed", "plane", "elapsed_s", "net_order"}`` or
    ``{"error": {...}}`` with the keys the caller reports. ``net_order``: the nets
    as the main pass took them up."""
    with (tempfile.TemporaryDirectory(prefix="kicad_mcp_routability_") as td,
          shut_copy(pcb) as pcb):            # as the routers are given it
        # SR-1756: probe a copy that shows KRT the inner-layer copper of every
        # F&B.Cu through-hole pad; the caller's board is never edited.
        # The copy is also where the rules file with the hole clearance stands (#1285).
        probe_in = Path(td) / Path(pcb).name
        shutil.copy(pcb, probe_in)
        _stage_project_file(Path(pcb), probe_in)
        if "F&B.Cu" in probe_in.read_text(errors="replace"):
            krt_pth_layers.normalize(probe_in)
        probe_out = Path(td) / "discarded.kicad_pcb"
        cmd = [backend.python, str(backend.script("route.py")), str(probe_in),
               str(probe_out)]
        cmd += ["--verbose", "--max-ripup", str(max_ripup)]
        # SR-1450: the probe is a routability verdict at the BOARD's rules —
        # a descent below them would read as "routable" for copper KiCad's
        # DRC then rejects.
        cmd += backend._escalation_flags({})
        # SR-1824: the probe routes under the same layer set the routers get —
        # a net that only closes across a plane layer is not "routable".
        cmd += (plane := backend._plane_layer_flags(
            probe_in, {"allow_plane_layer_routing": allow_plane_layer_routing}))[1]
        if grid_step is not None:
            cmd += ["--grid-step", str(grid_step)]
        if clearance is not None:
            cmd += ["--clearance", str(clearance)]
        if track_width is not None:
            cmd += ["--track-width", str(track_width)]
        if ordering:
            cmd += ["--ordering", ordering]
        if route_nets:
            cmd += ["--nets", *krt_net_args.names(route_nets)]

        # Diagnostic honesty (SR-1074): KRT's per-net fine-parameter rescue would
        # re-route a failed net BELOW the board's rules (0.127 mm track / vias
        # at the fab floor on a 0.25 mm-track board) and report it routed —
        # 17 DRC errors on the T8 toy, and the placement_bound classification
        # the caller asked for erased. The probe answers a rules-bound
        # question, so the rescue is off here. Unknown to KRT < 0.16 (inert).
        # #980: KRT 0.25.1's plan of the nets together does the same to a boxed
        # net before the main pass (T8: 0.15 mm track, 0.1875 mm clearance), and
        # takes no notice of the net order check_stability changes: with it on, two
        # orders lay the same copper where without it they fail other nets (#1010).
        # Off as well.
        env = dict(os.environ, KICAD_NET_RESCUE="0", KICAD_PLAN_TOGETHER="0")
        t0 = time.monotonic()
        try:
            with krt_hole_rule.held(
                    probe_in, pcb, off=krt_hole_rule.off_because(None),
                    reads_rules=krt_hole_rule.reads_hole_rules(backend.script("route.py"))):
                proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True,
                                      text=True, timeout=timeout_s, cwd=str(backend.dir),
                                      env=env)
        except subprocess.TimeoutExpired as e:
            return {"error": {"reason": f"KRT timed out after {timeout_s}s",
                              "stdout_tail": (_decode(e.stdout))[-500:]}}
        elapsed = round(time.monotonic() - t0, 2)

        stdout = proc.stdout or ""
        if keep_log is not None:
            Path(keep_log).write_text(
                stdout + "\n--- STDERR ---\n" + (proc.stderr or ""))

        summary = krt_hole_rule.without_ours(_reconciled_summary(stdout))
        if summary is None:
            tail = ((proc.stderr or "") + stdout)[-500:]
            return {"error": {
                "elapsed_s": elapsed,
                "reason": f"KRT produced no JSON_SUMMARY (rc={proc.returncode})",
                "stdout_tail": tail}}
        # SR-2723: a pour net KRT's plane finalize closed (oracle-verified) is routed.
        summary = credit_finalize_closed(summary, stdout)
        # SR-2802: a thin trace through each routed pour net, before relying on it.
        pour = None
        if confirm[0]:
            summary, pour = confirm_pour_census(summary, probe_out, pcb, mode=confirm[0],
                                                width_mm=confirm[1], backend=backend)

        # SR-2041: locate the failures while the probe's copper still exists —
        # the temp dir (and with it the only record of which tracks the probe
        # laid) is gone when this block exits. Skipped on a clean run.
        any_failed = bool(summary.get("failed_single") or summary.get("failed_multipoint")
                          or _sub_rule_rescued(summary))
        geom = BoardGeometry.load(pcb, probe_out) if any_failed else None
        failed = _merge_failures(summary, _split_net_blocks(stdout), geom=geom,
                                 grid_step=grid_step, layers=routing_layers(stdout))
    return {"summary": summary, "failed": failed, "plane": plane, "elapsed_s": elapsed,
            "pour_confirm": pour, "net_order": main_pass_order(stdout)}


def _probe_plane_layers(info: dict, flags: list, why: str | None, allow: bool) -> dict:
    """SR-1903 — what the probe did about the board's plane layers (SR-1824): the
    layers detected (and why), and whether the probe was kept off them. The
    standalone default probes with them ROUTABLE, so the block says so in
    ``note`` — a net this probe calls routable may close only across a plane,
    which ``autoroute`` will not do."""
    from .plane_layers import plane_layer_report
    rep = plane_layer_report(info, "", None, allow_routing=bool(allow),
                             restricted=bool(flags), unrestricted_reason=why)
    if rep["layers"] and not rep["restricted"]:
        rep["note"] = (
            f"plane layer(s) {rep['layers']} were left ROUTABLE for this probe"
            + (" (the standalone default — placement scoring is calibrated on it)"
               if allow else f" ({why})" if why else "")
            + "; autoroute keeps signal tracks off them, so a net reported routable "
            "here may close only across a plane layer")
    return rep

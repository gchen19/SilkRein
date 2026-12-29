"""Plane routing orchestration (SR-411 lane 2).

Wraps three plane tools that run on KRT's engine in the repo's standard mutation
contract — DRC before → mutate → DRC after → structured delta:

* :func:`route_planes` — CREATE pour zones for named nets on named layers
  (``route_planes.py``: zones, via arrays under thermal pads, multi-net Voronoi
  planes via ``"A|B"`` net groups). KRT 0.20+ leaves SMD pads on other layers
  open here; :func:`repair_planes` connects them.
* :func:`repair_planes` — REPAIR existing pours (``route_disconnected_planes
  .py``: bridge regions that vias/foreign traces have electrically split, and
  tap plane-net pads with no connection to their pour).
* :func:`stitch_planes` — FINISH a routed board against its existing pours
  (SilkRein's own ``krt_tools/stitch_planes.py``: stitching vias + short taps from
  stranded plane-net pads down to the fill; no new pours; pour-less boards are a
  clean no-op).

DRC notes mirror the other router wrappers: sidecar ``.kicad_pro`` /
``.kicad_dru`` are staged next to the mutated copy so DRC reads the board's
real rules, and zones are refilled before the after-DRC — load-bearing here,
since kicad-cli DRC is zone-blind on unfilled pours and every one of these
tools exists to serve a pour. DRC does not see a via that lands in a stale fill
of another net (KiCad moves it onto that net and reports nothing), so ``verify``
also runs :func:`silkrein.core.via_net_check.check_via_nets` (#264).
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any, Optional

from silkrein.core.cli import KiCadCli
from silkrein.core.via_net_check import attach, check_via_nets

from ._verify import drc_before_after, ship_routed
from .routability import KiCadRoutingToolsBackend

#: Why an option of :func:`route_planes` that a caller set changed nothing (#1095).
_NO_EFFECT = {
    ("max_rip_nets", "reroute_ripped_nets"): "the pour rips no nets",
    ("power_nets", "power_net_widths"): "KRT's pour lays no tracks to widen",
}


def _name_unused_options(result: dict, unused: list[str]) -> None:
    """``options_not_used`` and a warning, as a board placed by a ``placement`` block has
    them for the placer options it has no use for. Nothing is added when there are none."""
    if not unused:
        return
    result["options_not_used"] = list(unused)
    result.setdefault("warnings", []).extend(
        f"{', '.join(named)} had no effect: {why}" for names, why in _NO_EFFECT.items()
        if (named := [n for n in names if n in unused]))


def _run_plane_tool(pcb, out_pcb, default_suffix: str, stats_keys: tuple,
                    call, verify: bool, backend, cli,
                    result_key: str) -> dict:
    """Shared skeleton: availability → temp workdir → backend call →
    via-net check + DRC delta (``verify``) → ship board + rule sidecars. A via KiCad
    would load on another net makes ``ok`` False (``via_net_changed``, #264); the
    board is shipped all the same, for the caller to look at."""
    backend = backend or KiCadRoutingToolsBackend()
    ok, reason = backend.available()
    if not ok:
        return {"ok": False, "backend": backend.name, "reason": reason}
    pcb = Path(pcb).resolve()
    if not pcb.exists():
        return {"ok": False, "backend": backend.name,
                "reason": f"{pcb} does not exist"}
    cli = cli or KiCadCli()
    out_final = (Path(out_pcb).resolve() if out_pcb
                 else pcb.with_name(f"{pcb.stem}.{default_suffix}.kicad_pcb"))

    with tempfile.TemporaryDirectory(prefix="kicad_mcp_planes_") as td:
        workdir = Path(td)
        routed = workdir / f"{pcb.stem}.{default_suffix}.kicad_pcb"
        br = call(backend, pcb, routed)
        result: dict[str, Any] = {
            "ok": bool(br.ok),
            "backend": backend.name,
            "backend_result": br.to_dict(),
            "pcb_in": str(pcb),
            result_key: {k: br.stats.get(k) for k in stats_keys},
        }
        _name_unused_options(result, br.stats.get("options_not_used") or [])
        if not br.ok:
            result["reason"] = br.reason
            return result
        # #264: the board as KRT wrote it, BEFORE the verify below refills and saves it
        # with any re-netted via already on its new net
        attach(result, check_via_nets(routed, baseline=pcb, cli=cli) if verify else
               {"checked": False, "skipped": True, "reason": "verify=False"})
        if verify:
            result.update(drc_before_after(pcb, routed, cli, workdir))
        result.update(ship_routed(pcb, routed, out_final))
    return result


def route_planes(
    pcb: Path | str,
    *,
    nets: list[str],
    plane_layers: list[str],
    out_pcb: Optional[Path | str] = None,
    clearance_mm: Optional[float] = None,
    track_width_mm: Optional[float] = None,
    via_size_mm: Optional[float] = None,
    via_drill_mm: Optional[float] = None,
    zone_clearance_mm: Optional[float] = None,
    board_edge_clearance_mm: Optional[float] = None,
    grid_step_mm: Optional[float] = None,
    skip_existing_zones: bool = False,
    rip_blocker_nets: Optional[list[str]] = None,
    max_rip_nets: Optional[int] = None,
    reroute_ripped_nets: bool = False,
    power_nets: Optional[list[str]] = None,
    power_net_widths: Optional[list[float]] = None,
    add_gnd_vias: bool = False,
    gnd_via_net: Optional[str] = None,
    gnd_via_distance_mm: Optional[float] = None,
    add_teardrops: bool = False,
    verify: bool = True,
    timeout_s: float = 600.0,
    backend=None,
    cli: Optional[KiCadCli] = None,
) -> dict:
    """Create pour zones for ``nets`` on ``plane_layers`` and return a DRC
    delta.

    ``nets`` and ``plane_layers`` pair positionally (one net or ``"A|B"``
    multi-net Voronoi group per layer). Returns ``{ok, backend_result,
    pcb_out, pro_out?, dru_out?, planes, drc_delta?, drc_before?,
    drc_after?}``. The input board is never modified; the poured board lands
    at ``out_pcb`` (default: sibling ``<stem>.planes.kicad_pcb``) with both
    rule sidecars.

    ``rip_blocker_nets`` is refused with a ``reason``: KRT takes no names of
    nets to rip (#1042). ``max_rip_nets`` / ``reroute_ripped_nets`` only qualify
    it and do nothing alone. ``power_nets`` / ``power_net_widths`` reach KRT, whose
    pour lays no tracks to widen.
    ``options_not_used`` and ``warnings`` name each of these four that was set and had
    no effect (#1095), whenever KRT ran, also when it failed or timed out (#1113); a call
    refused before that returns only its ``reason``. KRT up to 0.19 could use the power
    widths, so there they are not named.
    """
    options = {
        "clearance": clearance_mm,
        "track_width": track_width_mm,
        "via_size": via_size_mm,
        "via_drill": via_drill_mm,
        "zone_clearance": zone_clearance_mm,
        "board_edge_clearance": board_edge_clearance_mm,
        "grid_step": grid_step_mm,
        "skip_existing_zones": skip_existing_zones,
        "rip_blocker_nets": rip_blocker_nets,
        "max_rip_nets": max_rip_nets,
        "reroute_ripped_nets": reroute_ripped_nets,
        "power_nets": power_nets,
        "power_net_widths": power_net_widths,
        "add_gnd_vias": add_gnd_vias,
        "gnd_via_net": gnd_via_net,
        "gnd_via_distance": gnd_via_distance_mm,
        "add_teardrops": add_teardrops,
    }
    return _run_plane_tool(
        pcb, out_pcb, "planes",
        ("nets", "plane_layers", "min_clearance_used",
         "intentional_edge_band_nets"),
        lambda b, src, dst: b.route_planes(
            src, dst, nets=nets, plane_layers=plane_layers, options=options,
            timeout_s=timeout_s),
        verify, backend, cli, "planes")


def repair_planes(
    pcb: Path | str,
    *,
    out_pcb: Optional[Path | str] = None,
    nets: Optional[list[str]] = None,
    plane_layers: Optional[list[str]] = None,
    clearance_mm: Optional[float] = None,
    track_width_mm: Optional[float] = None,
    max_track_width_mm: Optional[float] = None,
    min_track_width_mm: Optional[float] = None,
    via_size_mm: Optional[float] = None,
    via_drill_mm: Optional[float] = None,
    zone_clearance_mm: Optional[float] = None,
    board_edge_clearance_mm: Optional[float] = None,
    grid_step_mm: Optional[float] = None,
    repair_pads: bool = True,
    verify: bool = True,
    timeout_s: float = 600.0,
    backend=None,
    cli: Optional[KiCadCli] = None,
) -> dict:
    """Repair the board's existing plane zones and return a DRC delta.

    Omit ``nets``/``plane_layers`` to auto-detect every net and layer with
    pours. Returns ``{ok, backend_result, pcb_out, pro_out?, dru_out?,
    plane_repair, drc_delta?, …}``; the repaired board lands at ``out_pcb``
    (default: sibling ``<stem>.plane_repair.kicad_pcb``).
    """
    options = {
        "clearance": clearance_mm,
        "track_width": track_width_mm,
        "max_track_width": max_track_width_mm,
        "min_track_width": min_track_width_mm,
        "via_size": via_size_mm,
        "via_drill": via_drill_mm,
        "zone_clearance": zone_clearance_mm,
        "board_edge_clearance": board_edge_clearance_mm,
        "grid_step": grid_step_mm,
        "repair_pads": repair_pads,
    }
    return _run_plane_tool(
        pcb, out_pcb, "plane_repair",
        ("total_routes", "total_regions", "min_clearance_used"),
        lambda b, src, dst: b.repair_planes(
            src, dst, nets=nets, plane_layers=plane_layers, options=options,
            timeout_s=timeout_s),
        verify, backend, cli, "plane_repair")


def stitch_planes(
    pcb: Path | str,
    *,
    out_pcb: Optional[Path | str] = None,
    clearance_mm: Optional[float] = None,
    track_width_mm: Optional[float] = None,
    via_size_mm: Optional[float] = None,
    via_drill_mm: Optional[float] = None,
    hole_to_hole_clearance_mm: Optional[float] = None,
    grid_step_mm: Optional[float] = None,
    plane_via_size_mm: float | None = None,
    plane_via_drill_mm: float | None = None,
    verify: bool = True,
    timeout_s: float = 600.0,
    backend=None,
    cli: Optional[KiCadCli] = None,
) -> dict:
    """Via-stitch stranded plane-net pads to the board's existing pours and
    return a DRC delta.

    ``plane_via_size_mm``/``plane_via_drill_mm`` override the fine-pitch
    escape via; omitted, the tool takes the fab fine-via floor raised to the
    board's own min via diameter / drill / annular ring (SR-1913). Either via may be
    named by its size alone; one too small for a ring around the board's smallest drill
    is refused with a reason, and no board is written (#937).

    ``stitch.pads_off_pour`` names the pads no via could tie to their pour, by net
    (#1056). A net in ``fill_not_known`` was judged by its pour's outline, since its
    fill could not be worked out.

    Returns ``{ok, backend_result, pcb_out, pro_out?, dru_out?, stitch,
    drc_delta?, …}``; the stitched board lands at ``out_pcb`` (default:
    sibling ``<stem>.stitched.kicad_pcb``). Boards without pours no-op clean.
    """
    options = {
        "clearance": clearance_mm,
        "track_width": track_width_mm,
        "via_size": via_size_mm,
        "via_drill": via_drill_mm,
        "hole_to_hole_clearance": hole_to_hole_clearance_mm,
        "grid_step": grid_step_mm,
        "plane_via_size": plane_via_size_mm,
        "plane_via_drill": plane_via_drill_mm,
    }
    return _run_plane_tool(
        pcb, out_pcb, "stitched",
        ("pours", "plane_nets", "vias", "traces", "pads_needing_vias",
         "escaped_pads", "escape_vias", "pads_off_pour", "fill_not_known",
         "via_geometry"),
        lambda b, src, dst: b.stitch_planes(
            src, dst, options=options, timeout_s=timeout_s),
        verify, backend, cli, "stitch")

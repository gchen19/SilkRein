"""Differential-pair routing orchestration (SR-310 lane 1).

Wraps :meth:`KiCadRoutingToolsBackend.route_diff_pairs` (KRT's
``route_diff.py`` — coupled P/N A* with automatic polarity resolution and GND
return vias) in the repo's standard mutation contract: DRC before → route →
DRC after → structured delta. Two orchestration steps ride on top of the raw
backend call:

* **Single-ended follow-up** — ``route_diff.py`` peels electrically-short or
  far-apart terminal pads off the coupled chain (they aren't a coupled
  differential connection) and names them in ``single_ended_followup_nets``.
  KRT's own prescribed workflow routes those with ``route.py`` next; the
  wrapper sequences that second pass automatically (``followup_single_ended``,
  default on) so the returned board is as-routed-as-possible, not half-done.
* **Polarity-swap surfacing** — with ``fix_polarity`` (default on, KRT's
  headline feature) KRT may swap P/N **pad net assignments** to uncross a
  pair. That is a board mutation beyond copper, so the result names every
  swapped pair; pass ``schematic_dir`` to have KRT apply the same swaps to
  the ``.kicad_sch`` sources (else the schematic goes stale and must be
  reconciled by hand).

DRC notes mirror ``orchestrator.autoroute``: sidecar ``.kicad_pro`` /
``.kicad_dru`` are staged next to the routed copy so DRC reads the board's
real rules, and poured boards are refilled before the after-DRC (kicad-cli
DRC is zone-blind on unfilled pours).
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any, Optional

from silkrein.core.cli import KiCadCli
from silkrein.core.drc import UnreadableProjectError
from silkrein.core.run_report import no_report_reason, read_report

from . import krt_impedance
from ._verify import drc_before_after, ship_routed
from .routability import KiCadRoutingToolsBackend

#: The layers KRT's ``route_diff.py`` lays coupled copper on when it is given
#: no ``--layers`` (its argparse default; this wrapper passes none). Every other
#: board copper layer is appended FORBIDDEN by its full-stack normalization.
COUPLED_PASS_LAYERS = ("F.Cu", "B.Cu")


def _stamp_plane_layers(result: dict, pcb: Path, routed: Path, allow: bool) -> None:
    """SR-1824/SR-1903 — ``result["plane_layers"]``: which layers are planes, whether
    the passes were kept off them, and what the routed board carries there
    (``signal_segments_on_plane_layers`` 0 is the gate; anything else warns)."""
    from .plane_layers import detect_plane_layers, plane_layer_report, plane_layer_warning
    rep = plane_layer_report(detect_plane_layers(pcb), pcb, routed, allow_routing=allow)
    rep["coupled_pass_layers"] = list(COUPLED_PASS_LAYERS)
    result["plane_layers"] = rep
    warn = plane_layer_warning(rep)
    if warn:
        result.setdefault("warnings", []).append(warn)


def _sch_root(schematic_dir: Path, stem: str):
    """The root ``.kicad_sch`` to ERC: the board-stem-named sheet, else the
    directory's single sheet, else ``None`` (ambiguous — caller warns)."""
    named = schematic_dir / f"{stem}.kicad_sch"
    if named.exists():
        return named
    sheets = sorted(schematic_dir.glob("*.kicad_sch"))
    return sheets[0] if len(sheets) == 1 else None


def _erc(cli, sch: Path, report: Path):
    """The ERC run, or, when the schematic's project cannot be read, the refusal in its
    place (#1061): it carries no report, and the board is still routed."""
    try:
        return cli.erc(sch, report_path=report)
    except UnreadableProjectError as exc:
        return exc


def _erc_violation_count(report) -> int:
    """Total ERC violations in a kicad-cli ERC JSON report (per-sheet form
    ``{"sheets": [{"violations": [...]}]}`` or a flat ``violations`` list)."""
    if not isinstance(report, dict):
        return 0
    if isinstance(report.get("sheets"), list):
        return sum(len(s.get("violations", []) or [])
                   for s in report["sheets"] if isinstance(s, dict))
    return len(report.get("violations", []) or [])


def _erc_count_delta(before, after) -> dict:
    """``{before_count, after_count, net}`` of two ERC runs, or ``{"checked": False,
    "reason"}`` when either gave no report: no report is not zero violations."""
    why = next((str(r) for r in (before, after) if isinstance(r, UnreadableProjectError)), None)
    why = why or no_report_reason(before, "ERC") or no_report_reason(after, "ERC")
    if why:
        return {"checked": False, "reason": why}
    b, a = (_erc_violation_count(read_report(r)) for r in (before, after))
    return {"before_count": b, "after_count": a, "net": a - b}


def route_diff_pairs(
    pcb: Path | str,
    *,
    out_pcb: Optional[Path | str] = None,
    nets: Optional[list[str]] = None,
    gap_mm: Optional[float] = None,
    track_width_mm: Optional[float] = None,
    clearance_mm: Optional[float] = None,
    via_size_mm: Optional[float] = None,
    via_drill_mm: Optional[float] = None,
    impedance_ohms: Optional[float] = None,
    grid_step_mm: float = 0.1,
    intra_pair_match: bool = False,
    fix_polarity: bool = True,
    polarity_swap_nets: Optional[list[str]] = None,
    gnd_vias: bool = True,
    add_teardrops: bool = False,
    board_edge_clearance_mm: Optional[float] = None,
    ac_couple_match: bool = False,
    bus: bool = False,
    bus_min_nets: int | None = None,
    schematic_dir: Optional[str] = None,
    followup_single_ended: bool = True,
    allow_plane_layer_routing: bool = False,
    verify: bool = True,
    timeout_s: float = 600.0,
    backend=None,
    cli: Optional[KiCadCli] = None,
) -> dict:
    """Route the differential pairs on ``pcb`` and return a DRC delta.

    Returns ``{ok, backend_result, pcb_out, pro_out?, dru_out?, diff_pairs,
    followup?, drc_delta?, drc_before?, drc_after?, erc_delta?}`` where
    ``diff_pairs`` carries the routed / failed / single-ended pair lists plus
    polarity- and target-swap reports, and ``erc_delta`` (present when
    ``schematic_dir`` is set and ``verify``) is the before/after ERC count on
    the root sheet — the verification signal for the in-place schematic
    polarity swaps. The input board is never modified; the routed board lands
    at ``out_pcb`` (default: sibling ``<stem>.diff_routed.kicad_pcb``) with
    both rule sidecars.

    **Plane layers (SR-1824, here since SR-1903).** Signal tracks stay off the
    board's plane layers (:mod:`plane_layers` states the rule). The coupled
    pass routes on KRT ``route_diff.py``'s own layer set — ``F.Cu`` / ``B.Cu``,
    every other copper layer an obstacle — so it cannot lay copper on an inner
    plane either way; the single-ended follow-up (``route.py``, which routes
    every copper layer) is the pass the rule restricts.
    ``allow_plane_layer_routing=True`` lets that follow-up use plane layers
    again. ``result["plane_layers"]`` is the same block ``autoroute`` returns
    (``layers``, ``detail``, ``restricted``, ``segments_added``,
    ``signal_segments_on_plane_layers`` measured on the routed board, plus
    ``coupled_pass_layers``), and a warning names any signal track that did
    land on a plane layer.

    **Impedance (#704).** With ``impedance_ohms``, nets whose class the build solved
    for that target are routed at the build's width and gap; otherwise KRT solves a
    width with its own model. ``result["impedance_model"]`` says which, and what this
    repo reads for each layer (:mod:`krt_impedance`).

    ``ac_couple_match`` (SR-411 lane 4) length-matches AC-coupled pairs split by
    series DC-blocking caps **end-to-end** across the cap, instead of per-side;
    ``bus`` / ``bus_min_nets`` (SR-411 lane 3) let KRT detect bus groups and pull
    their members along a shared corridor. Both are opt-in and both require a
    KRT that speaks them — any other checkout is refused by name rather than
    crashing in argparse. KRT 0.25 dropped its bus mode, so there ``bus`` is
    refused (#908).
    """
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
                 else pcb.with_name(f"{pcb.stem}.diff_routed.kicad_pcb"))

    options = {
        "gap": gap_mm,
        "track_width": track_width_mm,
        "clearance": clearance_mm,
        "via_size": via_size_mm,
        "via_drill": via_drill_mm,
        "impedance": impedance_ohms,
        "grid_step": grid_step_mm,
        "intra_pair_match": intra_pair_match,
        "fix_polarity": fix_polarity,
        "polarity_swap_nets": polarity_swap_nets,
        "gnd_vias": gnd_vias,
        "add_teardrops": add_teardrops,
        "board_edge_clearance": board_edge_clearance_mm,
        # SR-411 lanes 3/4 — both opt-in; off ⇒ the command is unchanged.
        "ac_couple_match": ac_couple_match,
        "bus": bus,
        "bus_min_nets": bus_min_nets,
        "schematic_dir": schematic_dir,
    }
    geometry, why_not = krt_impedance.build_geometry(     # #704
        pcb, impedance_ohms, nets, differential=True, width_mm=track_width_mm, gap_mm=gap_mm)
    krt_impedance.apply_build_geometry(options, geometry)

    with tempfile.TemporaryDirectory(prefix="kicad_mcp_diffpair_") as td:
        workdir = Path(td)
        routed = workdir / f"{pcb.stem}.diff_routed.kicad_pcb"
        # ERC is the verification signal for schematic work: with
        # schematic_dir set, KRT may rewrite the .kicad_sch sources in place
        # (polarity swaps), so capture the before-ERC now — the mutation
        # happens during the backend call.
        erc_before = erc_root = None
        erc_warning = None
        if schematic_dir is not None and verify:
            erc_root = _sch_root(Path(schematic_dir).resolve(), pcb.stem)
            if erc_root is not None:
                erc_before = _erc(cli, erc_root, workdir / "before.erc.json")
            else:
                erc_warning = (
                    f"schematic_dir has no {pcb.stem}.kicad_sch and is not a "
                    "single-sheet project — polarity swaps applied WITHOUT an "
                    "ERC delta; verify the schematic yourself")
        br = backend.route_diff_pairs(
            pcb, routed, nets=nets, options=options, timeout_s=timeout_s)
        result: dict[str, Any] = {
            "ok": bool(br.ok),
            "backend": backend.name,
            "backend_result": br.to_dict(),
            "pcb_in": str(pcb),
            "diff_pairs": {
                "routed": br.stats.get("routed_diff_pairs", []),
                "failed": br.stats.get("failed_diff_pairs", []),
                "single_ended": br.stats.get("single_ended_diff_pairs", []),
                "polarity_swapped": br.stats.get("polarity_swapped_pairs", []),
                "target_swaps": br.stats.get("target_swaps", []),
            },
        }
        if not br.ok:
            result["reason"] = br.reason
            return result

        # Single-ended follow-up: the pads route_diff peeled off the coupled
        # chain still need P->P / N->N copper. KRT's prescribed sequence is
        # route.py on the diff-routed board; keep the second pass only when it
        # succeeds so a follow-up failure can't destroy the diff-pair result.
        followup_nets = list(br.stats.get("single_ended_followup_nets", []) or [])
        if followup_nets and followup_single_ended:
            followed = workdir / f"{pcb.stem}.diff_followup.kicad_pcb"
            # The routed copy lives in this tempdir with no .kicad_pro
            # sibling, so route_pcb's netclass auto-read would find nothing
            # and fall back to KRT defaults — hand it the geometry the
            # coupled pass actually resolved (explicit-or-netclass), from
            # probe_geometry.
            pg = br.stats.get("probe_geometry") or {}
            fu = backend.route_pcb(
                routed, followed, nets=followup_nets,
                options={"grid_step": grid_step_mm,
                         "clearance": pg.get("clearance", clearance_mm),
                         "track_width": pg.get("track_width", track_width_mm),
                         # the follow-up board is the one shipped — keep the
                         # same finish options as the coupled pass (SR-411)
                         "add_teardrops": add_teardrops,
                         "board_edge_clearance": board_edge_clearance_mm,
                         # bus grouping applies to the single-ended follow-up
                         # too (route.py speaks --bus); ac_couple_match does
                         # NOT — it is a diff-pair XNet pass with no route.py
                         # equivalent, so it deliberately stops here.
                         "bus": bus,
                         "bus_min_nets": bus_min_nets,
                         # SR-1824/SR-1903: route.py routes every copper layer, so
                         # the plane-layer rule applies here (default: off them).
                         "allow_plane_layer_routing": bool(allow_plane_layer_routing)},
                timeout_s=timeout_s)
            result["followup"] = {
                "nets": followup_nets,
                "ok": bool(fu.ok),
                "routed": fu.stats.get("routed_single", []),
                "failed": fu.stats.get("failed_single", []),
            }
            if fu.ok and followed.exists():
                routed = followed
        elif followup_nets:
            result["followup"] = {"nets": followup_nets, "ok": None,
                                  "skipped": "followup_single_ended=False"}

        _stamp_plane_layers(result, pcb, routed, bool(allow_plane_layer_routing))
        krt_impedance.stamp_impedance(result, routed, impedance_ohms, nets, geometry=geometry,
                                      why_not=why_not, stats=br.stats, differential=True)

        if verify:
            result.update(drc_before_after(pcb, routed, cli, workdir))
        if schematic_dir is not None and verify:
            # Close the schematic-mutation loop with the ERC delta (the
            # CLAUDE.md contract: ERC for schematic work, DRC for PCB work).
            if erc_root is not None:
                erc_after = _erc(cli, erc_root, workdir / "after.erc.json")
                result["erc_delta"] = {"sch": str(erc_root),
                                       **_erc_count_delta(erc_before, erc_after)}
                result["erc_after"] = read_report(erc_after)
            else:
                result["erc_delta"] = None
                result.setdefault("warnings", []).append(erc_warning)

        # Ship board + BOTH rule sidecars so a caller-run DRC reproduces
        # drc_after (shared epilogue with route_length_matched).
        result.update(ship_routed(pcb, routed, out_final))

    return result

"""RF stitching-fence generator (SR-310 lane 4) — the A3 checker's dual.

:func:`analysis.rf_rules.check_rf_structure_layout`'s ``stitching_fence``
rule grades an RF structure's perimeter for a reference-via ring at pitch
≤ λ_g/10 (nearest-via form: every perimeter sample within λ_g/20 of a
reference via) — the field-validated electric-wall condition
(``design/openems_via_fence_2026-07-13.md``, SR-269). This module *generates*
that ring on an existing routed board, sized so the checker passes by
construction, then re-runs the checker as the gate.

Geometry: vias sit on the region perimeter expanded outward by
``offset_mm``. A perimeter sample's worst distance to the ring is
``sqrt(offset² + (pitch/2)²)``, so the pitch is auto-sized to
``2·sqrt((λ_g/20)² − offset²)`` (capped at the nominal λ_g/10) — the widest
spacing that still satisfies the check. ``offset_mm`` must therefore stay
below λ_g/20; that's validated, not guessed.

Same post-route text-append contract as :mod:`authoring.return_path` (the
targeted return-via sibling): the input board is never modified, candidate
vias with no legal site are skipped (reported — a skip can open a fence gap,
which the after-check will honestly fail), and the result carries the fence
check before/after, a DRC delta and the via-net check (#264).

Legal means what it means for a return-path companion (#265,
:class:`.return_path_sites.SiteChecker`): clear of foreign copper in its real
shape (turned and custom pads, arcs, stored pour fills), of every hole, of the
``Edge.Cuts`` outline and of via-barring rule areas, under the board's own
``.kicad_pro`` / ``.kicad_dru`` rules, and inside the reference pour.
"""
from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path
from typing import Any, Optional

from silkroute.core.analysis.board_stackup import resolve_board_stackup
from silkroute.analysis.analysis.pdn import _parse_pcb
from silkroute.core.analysis.pdn_parse import _loads_board_text, _net_ref_tokens
from silkroute.analysis.analysis.rf_rules import (
    _region_of_nets, check_rf_structure_layout, lambda_g_mm)
from silkroute.core.via_net_check import attach, check_via_nets
from silkroute.layout.authoring.pcb_writer import (
    _STITCH_VIA_DRILL_MM,
    _STITCH_VIA_SIZE_MM,
    _emit_via,
)
from silkroute.authoring.authoring.return_path import _insert_before_final_paren
from silkroute.authoring.authoring.return_path_sites import (
    SiteChecker,
    read_site_rules,
    tally,
)
from silkroute.authoring.project_file import ensure_project_file

def _perimeter_ring(region, offset_mm, pitch_mm) -> list[tuple[float, float]]:
    """Via centers on the region rect expanded by ``offset_mm``, spaced ≤
    ``pitch_mm`` per side with corners always included (deterministic)."""
    x0, y0, x1, y1 = region
    x0, y0, x1, y1 = (x0 - offset_mm, y0 - offset_mm,
                      x1 + offset_mm, y1 + offset_mm)
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    pts: list[tuple[float, float]] = []
    for i, (ax, ay) in enumerate(corners):
        bx, by = corners[(i + 1) % 4]
        side = math.hypot(bx - ax, by - ay)
        n = max(1, math.ceil(side / pitch_mm))
        for k in range(n):        # corner included, next corner owned by next side
            t = k / n
            pts.append((round(ax + (bx - ax) * t, 4),
                        round(ay + (by - ay) * t, 4)))
    return pts


def _fence_sites(pcb_path: Path, reference_net: str, ring: list, via_size_mm: float,
                 via_drill_mm: float, clearance_mm: float | None) -> dict:
    """The ring positions where a through via is legal (#265): ``{added: [{at}],
    skipped: [{at, blocked_by}], rules, warnings}``.

    The via must land in the reference pour on two layers, or on as many as the
    net is poured on when that is fewer: a fence is also drawn before its pours
    exist, and then there is nothing to test it against."""
    rules = read_site_rules(pcb_path)
    if clearance_mm is not None:
        rules = replace(rules, clearance_mm=max(rules.clearance_mm, clearance_mm))
    checker = SiteChecker(pcb_path, reference_net, via_size_mm=via_size_mm,
                          via_drill_mm=via_drill_mm, rules=rules,
                          unfilled_pours_block=False)
    span = checker.order
    poured = checker.poured_layers(span)
    warnings = []
    if not checker.outline:
        warnings.append("no Edge.Cuts outline found (none, or it does not close) — fence "
                        "positions not checked against the board edge")
    if len(poured) < 2:
        warnings.append(
            f"{reference_net} is poured on {poured[0] if poured else 'no copper layer'}"
            f"{' only' if poured else ''}: the fence vias join no two planes until "
            "it is poured on a second layer")
    added: list[dict] = []
    skipped: list[dict] = []
    for x, y in ring:
        why = checker.check(x, y, span, [v["at"] for v in added],
                            min_pours=min(2, len(poured)))
        if why is None:
            added.append({"at": [x, y]})
        else:
            skipped.append({"at": [x, y], "blocked_by": why})
    if skipped:
        by = ", ".join(f"{n} {k}" for k, n in sorted(tally(
            v["blocked_by"] for v in skipped).items()))
        warnings.append(f"{len(skipped)} fence via(s) skipped ({by}) — the fence check "
                        "grades the resulting gap(s)")
    return {"added": added, "skipped": skipped, "rules": rules.as_dict(),
            "warnings": warnings}


def generate_rf_fence(
    pcb_path: Path | str,
    *,
    f_max_hz: float,
    nets: Optional[list[str]] = None,
    region: Optional[tuple] = None,
    out_pcb: Optional[Path | str] = None,
    reference_net: str = "GND",
    offset_mm: float = 0.5,
    pitch_mm: Optional[float] = None,
    via_size_mm: float = _STITCH_VIA_SIZE_MM,
    via_drill_mm: float = _STITCH_VIA_DRILL_MM,
    clearance_mm: float | None = None,
    dielectric_eps_r: Optional[float] = None,
    verify: bool = True,
) -> dict:
    """Drop a λ_g/10 reference-via fence around an RF structure and verify.

    The structure is named by signal ``nets`` (region = their routed copper's
    snug bbox) and/or an explicit ``region`` ``(x0, y0, x1, y1)`` in mm —
    the same convention as ``check_rf_structure_layout``. Returns
    ``{ok, pcb_out, pro_out, vias_added, vias_skipped, skipped_by, rules,
    pitch_mm, lambda_g_mm, fence_check_before?, fence_check_after?, drc_delta?,
    via_net_check, warnings}``.

    A ring position is taken only where a via is legal under the board's own
    rules (``rules`` says which; ``clearance_mm`` raises the copper clearance
    above them, never below). The rest are in ``vias_skipped``, each with
    ``blocked_by``. ``ok`` is ``False`` with ``error: "via_net_changed"`` when
    KiCad loads an emitted via on another net.
    """
    pcb_path = Path(pcb_path).resolve()
    if not pcb_path.exists():
        return {"ok": False, "reason": f"{pcb_path} does not exist"}
    if f_max_hz <= 0:
        return {"ok": False, "reason": "f_max_hz must be > 0"}

    warnings: list[str] = []
    pcb = _parse_pcb(pcb_path)
    name_to_id = {name: nid for nid, name in pcb["net_names"].items()}
    ref_id = name_to_id.get(reference_net)
    if ref_id is None:
        return {"ok": False,
                "reason": f"reference net {reference_net!r} not in board"}
    sig_ids = {name_to_id[n] for n in (nets or []) if n in name_to_id}
    for n in (nets or []):
        if n not in name_to_id:
            warnings.append(f"signal net {n!r} not found in board net table")

    # λ_g sizing mirrors the checker exactly: largest dielectric εr wins.
    # SR-2886: declared layers only — this writes copper, so a board without a
    # stackup is refused, never sized on an assumed one.
    board_stack = resolve_board_stackup(pcb_path, allow_assumed=False)
    eps_candidates = [l.eps_r for l in board_stack.layers
                      if l.kind == "dielectric" and l.eps_r]
    eps = dielectric_eps_r if dielectric_eps_r is not None else (
        max(eps_candidates) if eps_candidates else None)
    if eps is None:
        return {"ok": False, **board_stack.provenance(), "reason":
                "no dielectric eps_r resolvable — pass dielectric_eps_r"}
    prov = (board_stack.provenance() if dielectric_eps_r is None
            else {"stackup_source": "argument"})
    lam = lambda_g_mm(f_max_hz, eps)
    fence_thresh = lam / 20.0

    if region is not None:
        x0, y0, x1, y1 = region
        region = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
    else:
        region = _region_of_nets(pcb, sig_ids)
    if region is None:
        return {"ok": False, "reason":
                "no region — pass region= or nets with routed copper"}

    if offset_mm >= fence_thresh:
        return {"ok": False, "reason": (
            f"offset_mm={offset_mm:g} ≥ λ_g/20={fence_thresh:.3f} mm at "
            f"{f_max_hz:g} Hz — a ring that far out cannot satisfy the fence "
            "check; reduce offset_mm or f_max_hz")}
    auto_pitch = 2.0 * math.sqrt(fence_thresh ** 2 - offset_mm ** 2)
    pitch = min(pitch_mm or auto_pitch, auto_pitch, lam / 10.0)

    sites = _fence_sites(pcb_path, reference_net, _perimeter_ring(region, offset_mm, pitch),
                         via_size_mm, via_drill_mm, clearance_mm)
    warnings.extend(sites["warnings"])

    # SR-1905 — write the vias in the board's own net dialect. ``ref_id`` is a
    # synthetic id on a board KiCad 10 saved (no net table); a bare ``(net N)``
    # there loads on no net, or on an unrelated one, while our own re-read of
    # it still resolves — so the fence check below would pass on copper KiCad
    # does not put on the reference net.
    text = pcb_path.read_text()
    ref_tok = _net_ref_tokens(_loads_board_text(text)).get(reference_net, ref_id)
    added, skipped = sites["added"], sites["skipped"]
    blocks = [_emit_via(ref_tok, *v["at"], size_mm=via_size_mm, drill_mm=via_drill_mm)
              for v in added]

    out = (Path(out_pcb).resolve() if out_pcb
           else pcb_path.with_name(f"{pcb_path.stem}.fenced.kicad_pcb"))
    out.write_text(_insert_before_final_paren(text, blocks))
    # SR-3263: the project travels with the fenced board, or the next tool on it
    # (DRC, a keep-out, another fence) is refused as a detached board.
    carried = ensure_project_file(out, rules_from=pcb_path)
    if not carried.get("ok"):
        warnings.append(f"{out.name} has no .kicad_pro: {carried.get('reason')} "
                        "— DRC refuses it until ensure_project_file makes one")

    result: dict[str, Any] = {
        "ok": True,
        "pcb_in": str(pcb_path),
        "pcb_out": str(out),
        "pro_out": carried.get("project"),
        **prov,
        "eps_r": eps,
        "lambda_g_mm": round(lam, 3),
        "fence_threshold_mm": round(fence_thresh, 3),
        "pitch_mm": round(pitch, 3),
        "region": [round(v, 3) for v in region],
        "vias_added": added,
        "vias_skipped": skipped,
        "skipped_by": tally(v["blocked_by"] for v in skipped),
        "rules": sites["rules"],
        "warnings": warnings,
    }

    if verify:
        check_kw = dict(f_max_hz=f_max_hz, nets=nets, region=region,
                        rules=("stitching_fence",),
                        reference_nets=(reference_net,),
                        dielectric_eps_r=dielectric_eps_r)
        result["fence_check_before"] = check_rf_structure_layout(
            pcb_path, **check_kw)["rules"]["stitching_fence"]
        result["fence_check_after"] = check_rf_structure_layout(
            out, **check_kw)["rules"]["stitching_fence"]
        # DRC delta — late import to keep authoring/ free of a hard
        # autorouter dependency at import time.
        import shutil
        import tempfile
        from silkroute.core.cli import KiCadCli
        from silkroute.route.autorouter._verify import drc_before_after
        cli = KiCadCli()
        with tempfile.TemporaryDirectory(prefix="kicad_mcp_rffence_") as td:
            staged = Path(td) / out.name
            shutil.copy(out, staged)
            result.update(drc_before_after(pcb_path, staged, cli, Path(td)))
        return attach(result, check_via_nets(out, baseline=pcb_path, cli=cli))
    return attach(result, {"checked": False, "skipped": True, "reason": "verify=False"})

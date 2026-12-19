"""Copper thieving — balancing copper in the sparse cells the balance report names (SR-2630).

:func:`kicad_mcp.copper_balance.copper_balance_report` (SR-2594) measures each layer's
copper on a grid and names the cells under a density threshold. This module is the
second step, and it is a board MUTATION: it adds hatched (or solid) copper zones to
those cells and returns the DRC delta, the way every PCB mutation here does.

**Contract.**

* The input board is never written. The result goes to an explicit ``out_pcb``
  (refused when it is the input), with the input's ``.kicad_pro`` / ``.kicad_dru``
  copied beside it so the output is graded — and refilled — under the same rules.
* Before and after are both refilled and DRC-checked under the input's rules. A new
  violation of any severity, or a new unconnected item, REFUSES the write; so does
  thieving copper that reaches into a keep-out or the RF keep-away. The one expected
  new item is KiCad's ``isolated_copper`` warning on a thieving zone with no net
  (floating copper is what unconnected thieving is) — it is listed under
  ``drc.expected_new``, never hidden.
* The balance report is re-run on the output and compared cell by cell.

**Where the copper goes.** Only cells below ``target_pct`` on a chosen layer, minus
(each grown by its distance): the board edge, every copperpour-barring rule area on
any layer (antenna keep-outs; the board's own and, since SR-3528, the ones a footprint
carries — named ``<ref>:<name>`` in ``keep_away``), every existing zone outline on
that layer, and all
copper of controlled-impedance / RF nets and antenna footprints on ANY layer
(:mod:`kicad_mcp.copper_thieving_board`). KiCad's own filler then keeps the zone's
clearance from all other copper and holes. Which layers: the outer two, except the
heavier side of a mirrored pair the report flags (adding copper there would widen the
imbalance); an inner layer only when it is the lighter side of a flagged pair and not
a plane.

**No net or GND.** ``net=None`` (default) is floating thieving — the classic plating-
balance pattern, and what board houses add on their own panel rails. Tying it to a net
(``net="GND"``) is what EMC/SI reviewers usually ask for, since floating copper can
couple; KiCad then drops every island that does not touch that net's copper on the
same layer, so in an empty cell a GND-tied zone fills little or nothing. Neither is
a fab rule — ask the fab.

**No via-net check (#264).** KiCad moves a via that touches another net's stored fill
onto that net without a DRC error. This tool writes zones and no via, and the only fill
it stores is the one KiCad's filler carved round the vias already there, so it cannot
make that case.
"""
from __future__ import annotations

import math
import shutil
import tempfile
import uuid as _uuid
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
from silkroute.core import sexpr
from silkroute.core.copper_geometry import read_board_copper
from silkroute.core.copper_raster import Raster
from silkroute.fab.copper_balance import _board_mask, copper_balance_report
from silkroute.fab.copper_thieving_board import BoardFeatures, read_features
from silkroute.fab.copper_thieving_region import draw_grown, grow_polygon, region_polygons

#: The ``(name …)`` every thieving zone carries — how a re-run, a reviewer or the DRC
#: classification below recognises it.
THIEVING_ZONE_NAME = "kicad_mcp_thieving"

#: Working raster pitch (mm). The cell edge is snapped to a whole number of pixels.
REGION_PX_MM = 0.05

_NS = _uuid.UUID("6f1d2c1e-2630-4c0a-9b1e-7468696576e5")


def hatch_gap_mm(fill_pct: float, thickness_mm: float) -> float:
    """Gap of a square hatch of ``thickness_mm`` lines whose copper is ``fill_pct``.

    A hatch of line width ``t`` and gap ``g`` leaves square holes of ``g × g`` on a
    ``(t + g)`` pitch, so its copper fraction is ``1 − (g / (t + g))²``.
    """
    s = math.sqrt(1.0 - fill_pct / 100.0)
    return round(thickness_mm * s / (1.0 - s), 4)


def _refusal(pcb: Path, out: Path, kw: dict) -> dict | None:
    err: dict | None = None
    if not pcb.is_file():
        err = {"error": "pcb_not_found", "pcb": str(pcb)}
    elif out.suffix != ".kicad_pcb":
        err = {"error": "bad_out_pcb", "reason": "out_pcb must end in .kicad_pcb"}
    elif out.resolve() == pcb.resolve():
        err = {"error": "out_pcb_is_input",
               "reason": "thieving never writes the input board; pass another out_pcb"}
    elif not pcb.with_suffix(".kicad_pro").is_file():
        err = {"error": "no_project", "reason": (
            f"no {pcb.with_suffix('.kicad_pro').name} beside the board: the fill and the "
            "DRC would run under KiCad's built-in rules, not the board's")}
    elif not 0 < kw["target_pct"] < 100:
        err = {"error": "bad_target_pct", "reason": "target_pct must be in (0, 100)"}
    elif not 0 < kw["fill_pct"] <= 100:
        err = {"error": "bad_fill_pct", "reason": "fill_pct must be in (0, 100]"}
    elif kw["fill_mode"] not in ("hatch", "solid"):
        err = {"error": "bad_fill_mode", "reason": "fill_mode must be 'hatch' or 'solid'"}
    elif min(kw["clearance_mm"], kw["edge_clearance_mm"], kw["keepout_margin_mm"]) < 0:
        err = {"error": "bad_clearance", "reason": "clearances must be >= 0"}
    return {"ok": False, **err} if err else None


def _rf_clearance(feats: BoardFeatures, given: float | None) -> tuple[float, str]:
    if given is not None:
        return float(given), "given"
    if feats.outer_dielectric_mm:
        h = max(feats.outer_dielectric_mm)
        return round(min(8.0, max(1.0, 5.0 * h)), 3), (
            f"5x the {h:g} mm outer dielectric (coplanar copper within ~3-5 h of a "
            "microstrip changes its impedance), clamped to [1, 8] mm")
    return 3.0, "no stackup on the board; a 3 mm default"


def _choose_layers(report: dict, feats: BoardFeatures, plane_frac: dict[str, float],
                   layers: list[str] | None) -> tuple[list[str], list[dict]]:
    names = report["copper_layers"]
    outer = {names[0], names[-1]}
    pair_of: dict[str, dict] = {}
    for p in report["symmetric_pairs"]:
        for name in p["layers"]:
            pair_of[name] = p
    chosen: list[str] = []
    skipped: list[dict] = []
    for layer in names:
        p = pair_of.get(layer)
        flagged = bool(p and p["flagged"])
        heavier = bool(p and p["heavier"] == layer)
        plane = feats.layer_types.get(layer) == "power" or plane_frac.get(layer, 0) >= 0.5
        if layers is not None:
            if layer not in layers:
                continue
            why = None
        elif layer in outer:
            why = ("the heavier side of a flagged mirrored pair — thieving it would widen "
                   "the imbalance") if flagged and heavier else None
        elif not flagged:
            why = "inner layer whose mirrored pair is not flagged"
        elif heavier:
            why = "the heavier side of its flagged mirrored pair"
        else:
            why = None
        if why is None and layer not in outer and plane:
            why = (f"a plane layer ({feats.layer_types.get(layer)}, "
                   f"{100 * plane_frac.get(layer, 0):.0f} % of the board inside zone outlines)")
        if why:
            skipped.append({"layer": layer, "reason": why})
        else:
            chosen.append(layer)
    return chosen, skipped


def _zone_block(layer: str, poly: dict, net_tok: tuple[str, str] | None, no_net: str,
                kw: dict, gap: float | None) -> tuple[str, str]:
    seed = f"{layer}/" + "/".join(f"{x}:{y}" for x, y in poly["outline"])
    zid = str(_uuid.uuid5(_NS, seed))
    if net_tok is None:
        net = no_net
        island = 1
    else:
        tok, name = net_tok
        net = (f"\t\t(net {tok})\n\t\t(net_name \"{name}\")\n" if tok.isdigit()
               else f"\t\t(net {tok})\n")
        island = 0
    if gap is None:
        fill = f"\t\t(fill yes\n\t\t\t(island_removal_mode {island})\n\t\t)\n"
    else:
        fill = (f"\t\t(fill yes\n\t\t\t(mode hatch)\n"
                f"\t\t\t(hatch_thickness {kw['hatch_thickness_mm']:g})\n"
                f"\t\t\t(hatch_gap {gap:g})\n\t\t\t(hatch_orientation 0)\n"
                f"\t\t\t(hatch_border_algorithm hatch_thickness)\n"
                f"\t\t\t(hatch_min_hole_area 0.3)\n"
                f"\t\t\t(island_removal_mode {island})\n\t\t)\n")

    def pts(loop):
        xy = " ".join(f"(xy {x:.4f} {y:.4f})" for x, y in loop)
        return f"\t\t(polygon\n\t\t\t(pts\n\t\t\t\t{xy}\n\t\t\t)\n\t\t)\n"

    block = (f"\t(zone\n{net}"
             f"\t\t(layer \"{layer}\")\n\t\t(uuid \"{zid}\")\n"
             f"\t\t(name \"{THIEVING_ZONE_NAME}\")\n\t\t(hatch edge 0.5)\n"
             f"\t\t(connect_pads{'' if net_tok is None else ' yes'}\n"
             f"\t\t\t(clearance {kw['clearance_mm']:g})\n\t\t)\n"
             f"\t\t(min_thickness {kw['min_thickness_mm']:g})\n"
             f"\t\t(filled_areas_thickness no)\n{fill}"
             + pts(poly["outline"]) + "".join(pts(h) for h in poly["holes"]) + "\t)")
    return block, zid


def _net_token(doc: list, net: str | None) -> tuple[tuple[str, str] | None, str, str | None]:
    """``(token, no-net text, error)`` in the board's own net dialect (SR-1905)."""
    from silkroute.core.analysis.pdn_parse import _declared_nets, _net_ref_tokens

    no_net = "\t\t(net 0)\n\t\t(net_name \"\")\n" if _declared_nets(doc) else ""
    if net is None:
        return None, no_net, None
    tok = _net_ref_tokens(doc).get(net)
    if tok is None:
        return None, no_net, f"net {net!r} is not on the board"
    return (tok, net), no_net, None


def _exclusion(raster: Raster, layer: str, feats: BoardFeatures, kw: dict,
               rf_mm: float) -> tuple[np.ndarray, np.ndarray]:
    """``(excluded, must_stay_clear)`` for ``layer``. The second is the keep-out and RF
    keep-away proper, used to check the FILLED result."""
    ex = raster.new()
    clear = raster.new()
    for ra in feats.rule_areas:
        if ra.blocks_copperpour and len(ra.outline) >= 3:
            grow_polygon(raster, ex, ra.outline, kw["keepout_margin_mm"])
            raster.polygon(clear, ra.outline)
    for z in feats.zones:
        if layer in z.layers and len(z.outline) >= 3:
            grow_polygon(raster, ex, z.outline, kw["clearance_mm"])
    if feats.sensitive_shapes:
        draw_grown(raster, ex, feats.sensitive_shapes, rf_mm)
        # The check allows one pixel of rasterisation slack.
        draw_grown(raster, clear, feats.sensitive_shapes, max(0.0, rf_mm - 2 * raster.px))
    return ex, clear


def _candidate(raster: Raster, report: dict, layer: str, target: float,
               cell_px: int) -> tuple[np.ndarray, list[dict]]:
    grid = report["layers"][layer]["grid"]["pct"]
    cand = raster.new()
    cells = []
    for j, row in enumerate(grid):
        for i, v in enumerate(row):
            if v is not None and v < target:
                cand[j * cell_px:(j + 1) * cell_px, i * cell_px:(i + 1) * cell_px] = True
                cells.append({"row": j, "col": i, "copper_pct": v})
    return cand, cells


def _plan(pcb: Path, report: dict, feats: BoardFeatures, kw: dict, rf_mm: float) -> dict:
    bc = read_board_copper(pcb)
    x0, y0, x1, y1 = report["board"]["bbox_mm"]
    cell_mm = report["method"]["cell_mm"]
    cell_px = max(1, round(cell_mm / REGION_PX_MM))
    px = cell_mm / cell_px
    raster = Raster(x0, y0, x1 - x0, y1 - y0, px)
    board, _ = _board_mask(bc, raster)
    edge = raster.new()
    for loop in bc.outline_loops:
        for p, q in zip(loop, loop[1:] + loop[:1], strict=True):
            raster.capsule(edge, p, q, 2.0 * kw["edge_clearance_mm"])
    inside = board & ~edge
    area = float(board.sum()) * raster.pixel_area
    plane_frac = {}
    for layer in feats.copper_layers:
        m = raster.new()
        for z in feats.zones:
            if layer in z.layers and len(z.outline) >= 3:
                raster.polygon(m, z.outline)
        plane_frac[layer] = float((m & board).sum()) * raster.pixel_area / area if area else 0
    chosen, skipped = _choose_layers(report, feats, plane_frac, kw["layers"])
    tile_px = max(1, round(kw["tile_mm"] / px))
    plan: dict[str, Any] = {"raster": raster, "layers": {}, "skipped": skipped,
                            "clear": {}}
    for layer in chosen:
        cand, cells = _candidate(raster, report, layer, kw["target_pct"], cell_px)
        ex, clear = _exclusion(raster, layer, feats, kw, rf_mm)
        allowed = cand & inside & ~ex
        polys = region_polygons(allowed, raster, tile_px, kw["min_area_mm2"])
        plan["clear"][layer] = clear
        plan["layers"][layer] = {"sparse_cells": cells, "zones": polys}
        if not cells:
            skipped.append({"layer": layer, "reason": f"no cell below {kw['target_pct']} %"})
        elif not polys:
            skipped.append({"layer": layer, "reason": (
                "every sparse cell is inside a keep-out, a pour outline, the RF keep-away "
                "or the edge clearance (or what is left is under min_area_mm2)")})
    return plan


def _violation_key(v: dict) -> tuple:
    items = tuple(sorted((str(i.get("description", "")),
                          round(float((i.get("pos") or {}).get("x", 0)), 3),
                          round(float((i.get("pos") or {}).get("y", 0)), 3))
                         for i in v.get("items") or []))
    return (str(v.get("type")), items)


def drc_delta(before: dict, after: dict, ours: set[str], *, floating: bool = True) -> dict:
    """New/removed DRC items, with the isolated-copper warning on OUR zones separated
    out as expected when they are ``floating`` (no net: isolated is what they are).

    Violations are matched by type and items, so a moved or new one counts. For
    unconnected items only the COUNT is the verdict: a GND-tied zone that joins two
    GND pads re-draws the remaining ratsnest, which is not a new missing connection.
    """
    out: dict[str, Any] = {}
    for kind in ("violations", "unconnected_items"):
        b = Counter(_violation_key(v) for v in before.get(kind) or [])
        a_list = after.get(kind) or []
        a = Counter(_violation_key(v) for v in a_list)
        new_keys = a - b
        new, expected = [], []
        for v in a_list:
            k = _violation_key(v)
            if new_keys.get(k, 0) <= 0:
                continue
            new_keys[k] -= 1
            uu = {str(i.get("uuid")) for i in v.get("items") or []}
            if (floating and kind == "violations" and v.get("type") == "isolated_copper"
                    and uu and uu <= ours):
                expected.append(v)
            else:
                new.append(v)
        bt = Counter(str(v.get("type")) for v in before.get(kind) or [])
        at = Counter(str(v.get("type")) for v in a_list)
        out[kind] = {"before": sum(bt.values()), "after": sum(at.values()),
                     "by_type": {t: {"before": bt.get(t, 0), "after": at.get(t, 0)}
                                 for t in sorted(set(bt) | set(at))},
                     "new": new[:25], "new_count": len(new),
                     "expected_new": expected, "removed_count": sum((b - a).values())}
    un = out["unconnected_items"]
    un["new_count"] = max(0, un["after"] - un["before"])
    out["clean"] = out["violations"]["new_count"] == 0 and un["new_count"] == 0
    return out


def _our_fills(pcb: Path, ours: set[str]) -> dict[str, list[tuple[str, list]]]:
    """``{uuid: [(layer, points), …]}`` — the fill KiCad computed for each of OUR zones."""
    from silkroute.core.copper_geometry import _pts

    out: dict[str, list[tuple[str, list]]] = {}
    for node in sexpr.load(pcb):
        if sexpr.tag_of(node) != "zone":
            continue
        zid = str(sexpr.value_of(node, "uuid", ""))
        if zid not in ours:
            continue
        for fp in node:
            if sexpr.tag_of(fp) == "filled_polygon":
                pts = _pts(fp, 0.005)
                if len(pts) >= 3:
                    out.setdefault(zid, []).append((str(sexpr.value_of(fp, "layer", "")), pts))
    return out


def _with_fill(block: str, fills: list[tuple[str, list]]) -> str:
    """``block`` with its ``(filled_polygon …)`` children, written in the input's own
    file format (the board is never re-saved by KiCad, so its version is kept)."""
    text = "".join(
        f"\t\t(filled_polygon\n\t\t\t(layer \"{layer}\")\n\t\t\t(pts\n\t\t\t\t"
        + " ".join(f"(xy {x:.6f} {y:.6f})" for x, y in pts) + "\n\t\t\t)\n\t\t)\n"
        for layer, pts in fills)
    assert block.endswith("\t)")
    return block[:-2] + text + "\t)"


def _fill_masks(fills: dict[str, list[tuple[str, list]]], raster: Raster) -> dict:
    masks: dict[str, np.ndarray] = {}
    for polys in fills.values():
        for layer, pts in polys:
            raster.polygon(masks.setdefault(layer, raster.new()), pts)
    return masks


def _fill_and_verify(pcb: Path, out: Path, blocks: dict[str, str], plan: dict,
                     cli, *, floating: bool) -> dict:
    """Fill the thieving under the board's rules, splice the fills into the INPUT text,
    and DRC input and output alike (both refilled in memory). Returns the record and,
    under ``"_text"``, the output board text."""
    from silkroute.core.drc import run_refill_zones
    from silkroute.core.sexpr import insert_before_final_paren as _insert_before_final_paren

    src = pcb.read_text()
    with tempfile.TemporaryDirectory(prefix="copper_thieving_") as tmp:
        work = Path(tmp)
        for sub in ("fill", "in", "out"):
            (work / sub).mkdir()
        fills: dict[str, list] = {}
        if blocks:
            filled = work / "fill" / out.name
            filled.write_text(_insert_before_final_paren(src, list(blocks.values())))
            res = run_refill_zones(filled, cli=cli, rules_from=pcb)
            if not res.ok:
                return {"error": "refill_failed", "reason": (res.stderr or res.stdout)[-400:]}
            fills = _our_fills(filled, set(blocks))
        text = (_insert_before_final_paren(
            src, [_with_fill(b, fills.get(z, [])) for z, b in blocks.items()])
            if blocks else src)
        base, final = work / "in" / pcb.name, work / "out" / out.name
        shutil.copyfile(pcb, base)
        final.write_text(text)
        reports = []
        for board, name in ((base, "before"), (final, "after")):
            r = cli.drc(board, report_path=work / f"{name}.json", schematic_parity=False,
                        rules_from=pcb, refill_zones=True)
            if r.report is None:
                return {"error": "drc_failed", "reason": (r.stderr or r.stdout or "")[-400:]}
            reports.append(r.report)
    raster = plan["raster"]
    masks = _fill_masks(fills, raster)
    touched = {layer: round(float((m & plan["clear"].get(layer, raster.new())).sum())
                            * raster.pixel_area, 4) for layer, m in masks.items()}
    return {"drc": drc_delta(reports[0], reports[1], set(blocks), floating=floating),
            "touched": touched,
            "fill_mm2": {layer: round(float(m.sum()) * raster.pixel_area, 3)
                         for layer, m in masks.items()},
            "_text": text}


def _balance_diff(before: dict, after: dict, plan: dict, target: float) -> dict:
    layers = {}
    for name, b in before["layers"].items():
        a = after["layers"][name]
        rec = {"copper_pct": [b["copper_pct"], a["copper_pct"]],
               "cells_below_target": [b["grid"]["cells_below_sparse_threshold"],
                                      a["grid"]["cells_below_sparse_threshold"]]}
        targeted = plan["layers"].get(name)
        if targeted:
            ag = a["grid"]["pct"]
            rec["targeted_cells"] = [
                {**c, "copper_pct": [c["copper_pct"], ag[c["row"]][c["col"]]]}
                for c in targeted["sparse_cells"]]
        layers[name] = rec
    pairs = [{"layers": pb["layers"], "delta_pct_points": [pb["delta_pct_points"],
                                                          pa["delta_pct_points"]],
              "flagged": [pb["flagged"], pa["flagged"]]}
             for pb, pa in zip(before["symmetric_pairs"], after["symmetric_pairs"],
                               strict=True)]
    return {"target_pct": target, "layers": layers, "symmetric_pairs": pairs}


def _write_outputs(text: str, pcb: Path, out: Path) -> dict:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text)
    keys = {"pcb_out": str(out)}
    for ext, key in ((".kicad_pro", "pro_out"), (".kicad_dru", "dru_out")):
        src = pcb.with_suffix(ext)
        if src.is_file():
            shutil.copyfile(src, out.with_suffix(ext))
            keys[key] = str(out.with_suffix(ext))
    return keys


def _preflight(pcb: Path, out: Path, kw: dict, net: str | None, rep_kw: dict) -> dict:
    """Every refusal that needs no write: ``{"error", …}`` or the working inputs."""
    refusal = _refusal(pcb, out, kw)
    if refusal:
        refusal.pop("ok")
        return refusal
    net_tok, no_net, err = _net_token(sexpr.load(pcb), net)
    if err:
        return {"error": "unknown_net", "reason": err}
    before = copper_balance_report(pcb, **rep_kw)
    if not before.get("ok"):
        return {"error": "balance_report_failed", "report": before}
    if before["board"]["outline"] != "edge_cuts":
        return {"error": "no_closed_outline",
                "reason": "Edge.Cuts does not close; there is no edge to keep clear of"}
    layers = kw["layers"]
    if layers is not None and (bad := sorted(set(layers) - set(before["copper_layers"]))):
        return {"error": "unknown_layer", "unknown": bad}
    return {"before": before, "net_tok": net_tok, "no_net": no_net}


def add_copper_thieving(
    pcb: Path | str,
    out_pcb: Path | str,
    *,
    target_pct: float = 10.0,
    fill_pct: float = 50.0,
    fill_mode: str = "hatch",
    net: str | None = None,
    cell_mm: float = 5.0,
    clearance_mm: float = 0.5,
    edge_clearance_mm: float = 1.0,
    rf_clearance_mm: float | None = None,
    keepout_margin_mm: float = 1.0,
    hatch_thickness_mm: float = 0.5,
    min_thickness_mm: float = 0.25,
    tile_mm: float = 0.5,
    min_area_mm2: float = 4.0,
    layers: list[str] | None = None,
    avoid_nets: list[str] | None = None,
    avoid_net_classes: list[str] | None = None,
    cli=None,
) -> dict:
    """Add thieving copper to the cells below ``target_pct``; see the module doc."""
    pcb, out = Path(pcb).resolve(), Path(out_pcb).resolve()
    kw = {"target_pct": target_pct, "fill_pct": fill_pct, "fill_mode": fill_mode,
          "clearance_mm": clearance_mm, "edge_clearance_mm": edge_clearance_mm,
          "keepout_margin_mm": keepout_margin_mm, "hatch_thickness_mm": hatch_thickness_mm,
          "min_thickness_mm": min_thickness_mm, "tile_mm": max(tile_mm, clearance_mm),
          "min_area_mm2": min_area_mm2, "layers": layers}
    if cli is None:
        from silkroute.core.cli import KiCadCli
        cli = KiCadCli()
    rep_kw = {"zone_fill": "refill", "cell_mm": cell_mm, "cross_check": False,
              "thresholds": {"sparse_cell_pct": target_pct}, "cli": cli}
    pre = _preflight(pcb, out, kw, net, rep_kw)
    if "error" in pre:
        return {"ok": False, **pre}
    before, net_tok, no_net = pre["before"], pre["net_tok"], pre["no_net"]
    feats = read_features(pcb, avoid_nets=avoid_nets, avoid_net_classes=avoid_net_classes)
    rf_mm, rf_why = _rf_clearance(feats, rf_clearance_mm)
    plan = _plan(pcb, before, feats, kw, rf_mm)
    gap = None if fill_mode == "solid" or fill_pct >= 100 else hatch_gap_mm(
        fill_pct, hatch_thickness_mm)
    blocks: dict[str, str] = {}
    added: list[dict] = []
    for layer, rec in plan["layers"].items():
        for poly in rec["zones"]:
            block, zid = _zone_block(layer, poly, net_tok, no_net, kw, gap)
            blocks[zid] = block
            added.append({"layer": layer, "uuid": zid, "outline_area_mm2": poly["area_mm2"],
                          "holes": len(poly["holes"]),
                          "bbox_mm": [min(p[0] for p in poly["outline"]),
                                      min(p[1] for p in poly["outline"]),
                                      max(p[0] for p in poly["outline"]),
                                      max(p[1] for p in poly["outline"])]})
    result: dict[str, Any] = {
        "pcb_in": str(pcb), "zones_added": added, "layers_skipped": plan["skipped"],
        "pattern": {"fill_mode": "solid" if gap is None else "hatch",
                    "hatch_thickness_mm": None if gap is None else hatch_thickness_mm,
                    "hatch_gap_mm": gap, "pattern_copper_pct": 100.0 if gap is None else
                    fill_pct, "net": net, "zone_name": THIEVING_ZONE_NAME},
        "keep_away": {"clearance_mm": clearance_mm, "edge_clearance_mm": edge_clearance_mm,
                      "keepout_margin_mm": keepout_margin_mm, "rf_clearance_mm": rf_mm,
                      "rf_clearance_source": rf_why,
                      "sensitive_nets": feats.sensitive_nets,
                      "antenna_footprints": feats.antenna_footprints,
                      "copperpour_rule_areas": [r.label for r in feats.rule_areas
                                                if r.blocks_copperpour]},
        "warnings": list(before.get("warnings") or []),
    }
    v = _fill_and_verify(pcb, out, blocks, plan, cli, floating=net is None)
    if "error" in v:
        return {"ok": False, **v, **result}
    delta, touched = v["drc"], v["touched"]
    result["drc"] = delta
    result["keep_away"]["thieving_inside_keepaway_mm2"] = touched
    result["thieving_fill_mm2"] = v["fill_mm2"]
    if not delta["clean"] or any(x > 0 for x in touched.values()):
        why = []
        if not delta["clean"]:
            why.append(f"{delta['violations']['new_count']} new DRC violation(s), "
                       f"{delta['unconnected_items']['new_count']} new unconnected")
        if any(x > 0 for x in touched.values()):
            why.append(f"thieving reached a keep-out / RF keep-away: {touched}")
        return {"ok": False, "error": "not_clean", "written": False,
                "reason": "; ".join(why) + " — nothing was written", **result}
    result.update(_write_outputs(v["_text"], pcb, out))
    after = copper_balance_report(out, **rep_kw)
    result["written"] = True
    result["ok"] = True
    if after.get("ok"):
        result["balance"] = _balance_diff(before, after, plan, target_pct)
        for pb, pa in zip(before["symmetric_pairs"], after["symmetric_pairs"], strict=True):
            if abs(pa["delta_pct_points"]) > abs(pb["delta_pct_points"]) + 0.05:
                result["warnings"].append(
                    f"mirrored pair {'/'.join(pb['layers'])} moved further apart: "
                    f"{pb['delta_pct_points']} → {pa['delta_pct_points']} points")
    else:
        result["balance"] = {"error": "the after report failed", "report": after}
    if not added:
        result["warnings"].append("no thieving was added (see layers_skipped); the "
                                  "output is a byte copy of the input")
    return result


__all__ = ["REGION_PX_MM", "THIEVING_ZONE_NAME", "add_copper_thieving", "drc_delta",
           "hatch_gap_mm"]

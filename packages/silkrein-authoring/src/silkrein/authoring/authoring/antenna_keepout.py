"""PCB-antenna keep-out generator (SR-1106) — the C1/C2 checker's dual.

:func:`~..analysis.antenna_rules.antenna_keepout_report` grades two rules that
are about a ``copperpour not_allowed`` **rule area** over a radiator:

* ``antenna_keepout_declared`` — one covers the radiator on *every* copper
  layer. Explicitly not inferable from pour outlines (SR-662): an outline spans
  the board whether or not a rule area stops the copper, so the rule area is
  the only record that the plane was ever meant to stop.
* ``antenna_keepout_matches_footprint`` — that area matches the keepout the
  footprint itself ships on ``Dwgs.User`` (SWRA117D 4.3).

Both **fail** on the tracked asset tag, and both are the defect that put its
antenna at 2.787 GHz against a 2.45 GHz target
(``design/pcb_antenna_verification_2026-07-28.md``, SR-662). The checker shipped;
the author did not — sweeping the live tool surface for anything that writes a
``(zone … (keepout …))`` block found nothing, so an agent handed that board
could diagnose the defect in a second and then had no way to fix it. That is a
**tool gap**, and it is the class an eval is meant to surface (SR-562).

Same contract as :func:`~.rf_fence.generate_rf_fence`, the other
checker-dual in this package: the input board is never modified, the output is
a sibling file, the graded rules are re-run **before and after**, and
``after.status == "pass"`` is the gate — not the fact that a zone was written.

A **ceramic chip** antenna has neither a drawn radiator nor a ``Dwgs.User``
outline: its keep-out is the vendor's clearance rectangle, which only the
catalog knows. ``mpn`` sizes the area from it
(:func:`~silkrein.em.openems.chip_antenna_static.chip_antenna_keepout_rect`),
and with no other reference an area already drawn over the antenna is never
made smaller — the pad box used to replace a correct 4 x 6.5 mm clearance.

Two things here are not in the fence's shape, and both are load-bearing:

* **The rectangle is the union of the vendor hint and the radiator**, not the
  hint alone. C1 samples the radiator bbox — which includes the antenna's feed
  and shorting **pads**, and those sit slightly outside TI's drawn outline —
  so an area at exactly the hint leaves C1 failing. C2 tolerates the
  difference (``overreach_tol_mm``, default 0.5 mm) and the result reports the
  overreach either way, so an author can see what the union cost.
* **A stale area is replaced, not accumulated.** C2 merges the bbox of *every*
  copperpour-barring rule area on the board, so leaving a hand-drawn one in
  place keeps the rule failing no matter how right the new one is — the asset
  tag's own area over-clears by 5.05 mm in −y. Only areas that bar
  ``copperpour`` **and** overlap the new rectangle are dropped; a switcher
  keep-out keeps ``copperpour allowed`` by design and is never touched.
"""
from __future__ import annotations

import math
import re
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path
from typing import Any

from silkrein.analysis.analysis.antenna_rules import antenna_keepout_report
from silkrein.analysis.analysis.pdn import _parse_graphic_polys, _parse_pcb
from silkrein.authoring.authoring.return_path import _insert_before_final_paren
from silkrein.authoring.authoring.silk_ladder import _block_span
from silkrein.authoring.project_file import ensure_project_file
from silkrein.core import sexpr
from silkrein.core.analysis.pdn_parse import pad_rect_of
from silkrein.core.drc import DRC_COULD_NOT_RUN
from silkrein.core.run_report import read_report
from silkrein.core.unrun_check import check_error_warnings, unrun
from silkrein.core.zone_ids import changed_warning
from silkrein.layout.authoring.pcb.zones import _emit_keepout_zone

#: Default rule-area name. Matches the name the asset-tag experiment script
#: used, so re-running the tool on that board replaces its area rather than
#: stacking a second one beside it.
DEFAULT_KEEPOUT_NAME = "ANTENNA_KEEPOUT"

__all__ = ["DEFAULT_KEEPOUT_NAME", "generate_antenna_keepout"]


def _bbox(points) -> tuple | None:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


def _merge(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _overlaps(a: tuple, b: tuple) -> bool:
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


def _antenna_boxes(pcb_path: Path, pcb: dict, antenna_ref: str) -> dict:
    """``{radiator, hint}`` bboxes for ``antenna_ref``, in world mm.

    Deliberately the same extraction the checker does
    (:func:`~..analysis.antenna_rules._antenna_geometry`), re-derived here from
    the same primitives rather than imported: the generator must size its area
    from *exactly* what the rule will sample, and a private helper is not a
    contract. ``radiator`` merges the footprint's copper graphics **and** its
    pads — SWRA117D's radiator is one 53-point ``fp_poly`` plus two small pads,
    and either alone under-states it (SR-651).
    """
    doc = sexpr.load(pcb_path)
    copper = pcb["copper_layers"]
    radiator = None
    drawn = False
    for g in _parse_graphic_polys(doc, copper):
        if g.owner == antenna_ref:
            drawn = True
            radiator = _merge(radiator, _bbox(g.outline))
    for (ref, _pad), pad in pcb["pads"].items():
        if ref != antenna_ref:
            continue
        # the pad as it lies on the board, not (size w h) at 0° (SR-3460)
        radiator = _merge(radiator, pad_rect_of(pad).aabb())
    hint = None
    for g in _parse_graphic_polys(doc, copper, layers=("Dwgs.User",)):
        if g.owner == antenna_ref:
            hint = _merge(hint, _bbox(g.outline))
    return {"radiator": radiator, "hint": hint, "drawn": drawn}


def _strip_keepout_zones(text: str, rect: tuple,
                         removable: Callable[[dict], bool] = lambda _area: True,
                         ) -> tuple[str, list[dict]]:
    """Remove every ``(zone …)`` that bars ``copperpour`` and overlaps ``rect``.

    Matched on the block's own **geometry**, not on its ``(name …)``: a rule
    area is not required to carry one, and the asset-tag class of defect —
    somebody's hand-written rectangle — is exactly the case that might not.
    Balanced-paren scanning plus a real parse of each candidate block, because
    a rule area's polygon is nested parens and a regex over them is a guess.

    Returns the new text and one row per removed area, in file order.
    """
    removed: list[dict] = []
    out = text
    at = 0
    while True:
        start = out.find("(zone", at)
        if start == -1:
            return out, removed
        try:
            end = _block_span(out, start)
        except ValueError:
            return out, removed
        block = out[start:end]
        area = _keepout_area_of(block)
        if area is None or not _overlaps(area["bbox"], rect) or not removable(area):
            at = start + 5
            continue
        head = out.rfind("\n", 0, start)
        cut = head if head != -1 and not out[head + 1:start].strip() else start
        out = out[:cut] + out[end:]
        removed.append(area)
        at = cut


def _keepout_area_of(block: str) -> dict | None:
    """``{name, bbox, layers}`` when ``block`` is a copperpour-barring rule
    area, else None. Parsed with the same reader the checker uses, so "is this
    the kind of zone that counts against C2" is answered once."""
    try:
        node = sexpr.loads(block)
    except Exception:
        return None
    if sexpr.tag_of(node) != "zone":
        return None
    ko = sexpr.first(node, "keepout")
    pour = sexpr.first(ko, "copperpour") if ko is not None else None
    if pour is None or len(pour) < 2 or sexpr._sym(pour[1]) != "not_allowed":
        return None
    polygon = sexpr.first(node, "polygon")
    pts = sexpr.first(polygon, "pts") if polygon is not None else None
    outline = [(float(q[1]), float(q[2])) for q in (pts[1:] if pts else [])
               if isinstance(q, list) and sexpr.tag_of(q) == "xy" and len(q) >= 3]
    box = _bbox(outline)
    if box is None or len(outline) < 3:
        return None
    single, multi = sexpr.first(node, "layer"), sexpr.first(node, "layers")
    layers = ([str(x).strip('"') for x in multi[1:]] if multi is not None
              else [str(single[1]).strip('"')]
              if single is not None and len(single) >= 2 else [])
    name = sexpr.first(node, "name")
    return {
        "name": (str(name[1]).strip('"')
                 if name is not None and len(name) > 1 else ""),
        "bbox": [round(v, 3) for v in box],
        "layers": layers,
    }


_RULE_BLOCK_RE = re.compile(r'\(rule\s+"(?P<name>(?:[^"\\]|\\.)*)"')


def _drop_dru_rule(text: str, rule_name: str) -> str:
    """Drop a ``(rule "<rule_name>" …)`` block (and a leading ``#`` comment)."""
    for m in _RULE_BLOCK_RE.finditer(text):
        if m.group("name") != rule_name:
            continue
        start = m.start()
        end = _block_span(text, start)
        head = text.rfind("\n", 0, start)
        cut = head + 1 if head != -1 else 0
        while True:                      # eat an immediately preceding comment
            prev = text.rfind("\n", 0, max(cut - 1, 0))
            line = text[prev + 1:cut] if prev != -1 else text[:cut]
            if line.lstrip().startswith("#"):
                cut = prev + 1 if prev != -1 else 0
                continue
            break
        return _drop_dru_rule(text[:cut] + text[end:].lstrip("\n"), rule_name)
    return text


def generate_antenna_keepout(
    pcb_path: Path | str,
    *,
    antenna_ref: str,
    out_pcb: Path | str | None = None,
    rect_mm: tuple | None = None,
    mpn: str | None = None,
    margin_mm: float = 0.0,
    name: str = DEFAULT_KEEPOUT_NAME,
    layers: list[str] | None = None,
    replace_existing: bool = True,
    tracks: str | None = None,
    vias: str = "not_allowed",
    pads: str = "allowed",
    copperpour: str = "not_allowed",
    footprints: str = "allowed",
    allow_nets: list[str] | None = None,
    reference_nets: tuple = ("GND",),
    write_dru: bool = True,
    overreach_tol_mm: float = 0.5,
    verify: bool = True,
    drc: bool = True,
    refill: bool = True,
) -> dict:
    """Draw the antenna keep-out rule area the C1/C2 rules grade, and verify.

    ``antenna_ref`` is the antenna footprint's designator — **not** a net: a
    library antenna's radiator is an ``fp_poly`` carrying no net and cannot be
    selected by net name (SR-651). Returns ``{ok, pcb_in, pcb_out, rect_mm,
    rect_source, layers, removed_areas, stale_fills_dropped, zone_refill,
    dru_path, pro_out, geometry, rules_before?, rules_after?, drc_delta?, warnings}``.

    **The saved board carries no stale fill inside the new area (SR-3224).** A
    pour's stored ``filled_polygon`` predates the keep-out, so writing the zone
    alone ships copper inside it: KiCad DRC without a refill reports
    ``items_not_allowed``, and an agent that trusts the tool ships it. Every
    fill island on a covered layer that enters the rectangle is dropped before
    the save (``stale_fills_dropped``), and ``refill`` (default) then refills
    the saved board in place under its own rules (``zone_refill``) so the pour
    comes back clear of the keep-out. Without kicad-cli, or with
    ``refill=False``, those pours are left UNFILLED on that layer and a
    warning says so — never filled through the keep-out. ``drc_delta`` grades
    the saved, refilled board.

    ``verify`` and ``drc`` are separate flags, unlike the fence's single one,
    because the two cost different things: re-running the graded rules is pure
    Python on the two files and is **the gate**, while the DRC delta shells out
    to ``kicad-cli``. Turning the DRC off does not weaken the verdict.

    The rectangle, in order of precedence:

    1. an explicit ``rect_mm`` ``(x0, y0, x1, y1)``;
    2. with ``mpn`` (a catalog chip antenna, ``find_antennas``): the vendor's
       clearance rectangle placed on the chip, slid and stretched to the board
       edge it sits at, or the area already drawn when that is at least as
       large. ``chip_clearance_before`` / ``_after`` grade both boards against
       the catalog, and only areas wholly inside the new one are replaced. A
       pads-only footprint whose Value or MPN is in the catalog needs no
       ``mpn``; one that is not, with nothing drawn over it, is refused — the
       pad box is not a clearance;
    3. the union of the footprint's ``Dwgs.User`` recommendation and the
       radiator's own bbox — the default, and what makes both rules pass;
    4. the radiator bbox (or the area already drawn over it, if larger) when
       the footprint ships no recommendation, with a warning. That is a gap in
       the footprint, not a clean bill: C2 reports ``skipped``, not a pass.

    ``margin_mm`` expands it. Leave it at zero unless you mean it — for an
    inverted-F the ground plane is the **counterpoise**, not background, so
    clearing further than the vendor drew retunes the antenna just as surely
    as clearing too little, and C2 fails past ``overreach_tol_mm``.

    ``write_dru`` also emits the matching ``A.insideArea`` rule into the
    output's ``.kicad_dru``. The zone's own ``(keepout …)`` flags are
    autorouter and zone-fill hints; the DRU rule is what ``kicad-cli pcb drc``
    enforces, so without it the keep-out is advisory. The antenna's own signal
    nets are excused from it — the feed has to enter the region, that is the
    point — while its reference net is not.

    ``tracks`` left at ``None``: ``not_allowed``, unless a track of an excused
    net reaches into the area (and ``write_dru`` is on). KiCad 10.0.4 on holds
    the zone's own ``tracks not_allowed`` against every net, feed included, so
    then the zone allows tracks and the DRU rule alone bars the others (#100);
    a warning says so. A router that reads only the zone loses that hint. Pass
    ``tracks="not_allowed"`` to keep it regardless.
    """
    pcb_path = Path(pcb_path).resolve()
    flags = {"tracks": tracks or "not_allowed", "vias": vias, "pads": pads,
             "copperpour": copperpour, "footprints": footprints}
    refusal = _refuse(pcb_path, flags, margin_mm, rect_mm)
    if refusal:
        return {"ok": False, "reason": refusal, "error": refusal}

    warnings: list[str] = []
    pcb = _parse_pcb(pcb_path)
    copper = list(pcb["copper_layers"])
    geo = _antenna_boxes(pcb_path, pcb, antenna_ref)

    use_layers = list(layers) if layers else copper
    unknown = [ly for ly in use_layers if ly not in copper]
    if unknown:
        reason = f"layers {unknown} are not copper layers on this board ({copper})"
        return {"ok": False, "reason": reason, "error": reason}
    if set(use_layers) != set(copper):
        warnings.append(
            f"keep-out drawn on {use_layers} only — antenna_keepout_declared "
            f"requires every copper layer ({copper}), so it will still fail. "
            f"A pour on an uncovered layer sits directly under the radiator")

    chip, chip_warnings, reason = _chip_part(pcb_path, antenna_ref, mpn, geo, rect_mm)
    if reason:
        return {"ok": False, "reason": reason, "error": reason}
    warnings.extend(chip_warnings)
    rect, source, rect_warnings, reason = _resolve_rect(
        geo, antenna_ref, rect_mm, margin_mm, overreach_tol_mm,
        chip=chip, drawn=_drawn_over(pcb, geo["radiator"]))
    if reason:
        return {"ok": False, "reason": reason, "error": reason}
    warnings.extend(rect_warnings)

    allow = ([str(n) for n in allow_nets] if allow_nets is not None
             else _signal_nets(pcb, antenna_ref, reference_nets))
    text, removed = _clear_old_areas(
        pcb_path.read_text(), pcb, rect, replace=replace_existing, warnings=warnings,
        removable=_replaceable(rect, use_layers, copper) if chip else lambda _area: True)

    zone, zone_flags = _keepout_zone(
        name, rect, use_layers, flags, open_tracks_for=(
            _entering_feeds(pcb, rect, use_layers, allow)
            if tracks is None and write_dru else []),
        warnings=warnings)

    text, dropped = (_drop_stale_fills(text, rect, use_layers)
                     if copperpour == "not_allowed" else (text, []))

    out = (Path(out_pcb).resolve() if out_pcb
           else pcb_path.with_name(f"{pcb_path.stem}.keepout.kicad_pcb"))
    out.write_text(_insert_before_final_paren(text, [zone]))

    result: dict[str, Any] = {
        "ok": True,
        "pcb_in": str(pcb_path),
        "pcb_out": str(out),
        "antenna_ref": antenna_ref,
        "rect_mm": [round(v, 3) for v in rect],
        "rect_source": source,
        "keepout_name": name,
        "layers": use_layers,
        "flags": zone_flags,
        "allow_nets": allow,
        "removed_areas": removed,
        "stale_fills_dropped": dropped,
        "geometry": {
            "radiator_bbox": ([round(v, 3) for v in geo["radiator"]]
                              if geo["radiator"] else None),
            "recommended_keepout_bbox": ([round(v, 3) for v in geo["hint"]]
                                         if geo["hint"] else None),
        },
        "warnings": warnings,
    }
    if chip:
        result["mpn"] = chip["entry"].mpn
    if write_dru:
        dru, dru_warnings = _write_dru(
            pcb_path, out, name, removed,
            {"name": name, "allow_nets": allow, **flags})
        result["dru_path"] = str(dru)
        warnings.extend(dru_warnings)
    # After the DRU, so the output keeps its own rules: the project travels
    # from the input, or the next tool on ``out`` is refused (SR-3263), and the
    # refill runs under the output's own sidecars.
    warnings.extend(_carry_project_then_refill(
        result, pcb_path, out, dropped, refill=refill))

    if verify:
        report_kw = {"antenna_ref": antenna_ref,
                     "reference_nets": reference_nets,
                     "overreach_tol_mm": overreach_tol_mm}
        result["rules_before"] = antenna_keepout_report(pcb_path, **report_kw)
        result["rules_after"] = antenna_keepout_report(out, **report_kw)
        if chip:
            warnings.extend(_grade_chip(result, chip, pcb_path, out, antenna_ref))
    if drc:
        result.update(_drc_delta(
            pcb_path, out, refilled=result["zone_refill"]["refilled"]))

    return result


def _signal_nets(pcb: dict, antenna_ref: str, reference_nets: tuple) -> list[str]:
    """The antenna's own signal nets: the ones excused from the DRU rule."""
    found = {pcb["net_names"].get(pad.net_id)
             for (ref, _n), pad in pcb["pads"].items()
             if ref == antenna_ref and pad.net_id is not None}
    return sorted(found - set(reference_nets) - {None})


def _clear_old_areas(text: str, pcb: dict, rect: tuple, *, replace: bool,
                     removable, warnings: list[str]) -> tuple[str, list[dict]]:
    """Take out the copper-barring areas over the same ground, or say they stay."""
    kept = [k for k in pcb.get("keepouts", [])
            if k.blocks_copperpour and _bbox(k.outline)
            and _overlaps(_bbox(k.outline), rect)]
    if replace:
        text, removed = _strip_keepout_zones(text, rect, removable)
        if len(kept) > len(removed):
            warnings.append(
                f"{len(kept) - len(removed)} rule area(s) that overlap the new one and "
                f"reach past it (or cover other layers) stay: remove them by hand if they "
                f"were this antenna's")
        if removed:
            warnings.append(
                f"replaced {len(removed)} overlapping copperpour rule "
                f"area(s): {[r['name'] or '<unnamed>' for r in removed]}. "
                f"antenna_keepout_matches_footprint merges the bbox of every "
                f"such area on the board, so leaving one in place would keep "
                f"the rule failing however right the new area is")
        return text, removed
    if kept:
        warnings.append(
            f"{len(kept)} existing copperpour rule area(s) overlap the new "
            f"one and replace_existing is off — their bboxes still merge "
            f"into what antenna_keepout_matches_footprint grades")
    return text, []


def _keepout_zone(name: str, rect: tuple, layers: list[str], flags: dict, *,
                  open_tracks_for: list[str], warnings: list[str]) -> tuple[str, dict]:
    """The zone's text and the flags it carries. With ``open_tracks_for`` (the
    excused nets whose tracks enter), the zone allows tracks and the DRU rule
    alone bars the other nets': KiCad 10.0.4 on holds a zone's own
    ``tracks not_allowed`` against the antenna feed too (#100)."""
    zone_flags = dict(flags)
    if open_tracks_for:
        zone_flags["tracks"] = "allowed"
        warnings.append(
            f"tracks of {open_tracks_for} enter the area, so the zone allows tracks "
            f"and the .kicad_dru rule bars every other net's: KiCad 10.0.4 on holds "
            f"a keep-out zone's own 'tracks not_allowed' against the antenna feed "
            f"too. A router that reads only the zone (Freerouting) no longer "
            f"sees it as a track keep-out; DRC still does")
    zone = _emit_keepout_zone(
        name,
        [(rect[0], rect[1]), (rect[2], rect[1]),
         (rect[2], rect[3]), (rect[0], rect[3])],
        tuple(layers),
        **zone_flags)
    return zone, zone_flags


def _entering_feeds(pcb: dict, rect: tuple, layers: list[str], allow: list[str]) -> list[str]:
    """The excused nets (the antenna's own signals) with a track on a covered
    layer that reaches into ``rect`` — its copper, not only its centreline."""
    x0, y0, x1, y1 = rect
    names = pcb["net_names"]
    out = set()
    for t in pcb["tracks"]:
        net = names.get(t.net_id)
        if net not in allow or t.layer not in layers:
            continue
        h = t.width_mm / 2.0
        for (ax, ay), (bx, by) in pairwise(t.path()):      # an arc by its chords (#265)
            if (min(ax, bx) - h < x1 and max(ax, bx) + h > x0
                    and min(ay, by) - h < y1 and max(ay, by) + h > y0):
                out.add(net)
                break
    return sorted(out)


def _bad_number(v) -> bool:
    return isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)


def _refuse(pcb_path: Path, flags: dict, margin_mm: float, rect_mm=None) -> str | None:
    """The reason this call cannot proceed, or None. Argument shape only —
    anything about the board's own geometry is the rectangle's problem."""
    if not pcb_path.exists():
        return f"{pcb_path} does not exist"
    for key, val in flags.items():
        if val not in ("allowed", "not_allowed"):
            return (f"keepout flag {key}={val!r} must be 'allowed' or "
                    "'not_allowed'")
    if _bad_number(margin_mm) or margin_mm < 0:
        return f"margin_mm must be a number of mm >= 0, got {margin_mm!r}"
    if rect_mm is not None and (not isinstance(rect_mm, (list, tuple)) or len(rect_mm) != 4
                                or any(_bad_number(v) for v in rect_mm)):
        return f"rect_mm must be four finite numbers [x0, y0, x1, y1] in mm, got {rect_mm!r}"
    return None


def _chip_part(pcb_path: Path, antenna_ref: str, mpn: str | None, geo: dict,
               rect_mm) -> tuple[dict | None, list[str], str | None]:
    """``(chip, warnings, reason)``: the catalog part ``antenna_ref`` is.

    ``mpn`` names it. Without one, only a footprint that is nothing but pads
    with no recommended outline is looked up, by its own Value / MPN fields:
    that is a chip antenna, and its clearance is in no file on this board."""
    from silkrein.em.openems.chip_antenna import resolve_entry
    from silkrein.em.openems.chip_antenna_static import (
        _footprint_node,
        _property,
        chip_board_facts,
        chip_land_mismatch,
    )

    if geo["radiator"] is None or (mpn is None and (
            geo["drawn"] or geo["hint"] is not None or rect_mm is not None)):
        return None, [], None
    warnings: list[str] = []
    entry = None
    if mpn is not None:
        try:
            entry = resolve_entry(mpn)
        except ValueError as exc:
            return None, [], str(exc)
        if entry.antenna_type != "chip":
            return None, [], (f"{entry.mpn} is a cabled {entry.antenna_type} antenna: it is not "
                              f"mounted on the board and has no keep-out there")
    else:
        fp = _footprint_node(sexpr.load(pcb_path), antenna_ref)
        for key in ("MPN", "Value", "Manufacturer Part Number"):
            val = (_property(fp, key) or "").strip()
            try:
                entry = resolve_entry(val) if val else None
            except ValueError:
                continue
            if entry is not None:
                warnings.append(f"{antenna_ref}'s {key} names catalog part {entry.mpn}: its "
                                f"clearance is used (pass mpn to choose another)")
                break
    if entry is None:
        return None, [], None
    facts = chip_board_facts(pcb_path, antenna_ref, entry)
    if facts["chip"] is None and rect_mm is None:
        why = "; ".join(facts["warnings"]) or "its pads give no body axis"
        return None, [], f"{antenna_ref}: cannot place {entry.mpn}'s clearance ({why})"
    if (note := chip_land_mismatch(facts["pads_bbox"], entry, antenna_ref)):
        warnings.append(note)
    return {"entry": entry, "facts": facts}, warnings, None


def _drawn_over(pcb: dict, radiator: tuple | None) -> tuple | None:
    """The merged box of the pour-barring areas that cover the antenna's centre."""
    if radiator is None:
        return None
    cx, cy = (radiator[0] + radiator[2]) / 2.0, (radiator[1] + radiator[3]) / 2.0
    out = None
    for k in pcb.get("keepouts", []):
        box = _bbox(k.outline) if k.blocks_copperpour else None
        if box and box[0] <= cx <= box[2] and box[1] <= cy <= box[3]:
            out = _merge(out, box)
    return out


def _contains(outer: tuple, inner: tuple, tol: float = 1e-3) -> bool:
    return (outer[0] <= inner[0] + tol and outer[1] <= inner[1] + tol
            and outer[2] >= inner[2] - tol and outer[3] >= inner[3] - tol)


def _replaceable(rect: tuple, layers: list[str], copper: list[str]) -> Callable[[dict], bool]:
    """Which old areas the new one makes redundant: those it covers, on every
    layer they had. Dropping any other would un-clear board nobody asked about."""
    def covered(area: dict) -> bool:
        had = set(copper) if "*.Cu" in area["layers"] else set(area["layers"]) & set(copper)
        return had <= set(layers) and _contains(rect, area["bbox"])
    return covered


def _chip_rect(chip: dict, geo: dict, drawn: tuple | None) -> tuple[tuple, str, list[str]]:
    """``(rect, source, warnings)`` for a catalog chip; ``ValueError`` when the
    catalog rectangle is unknown or does not fit the board."""
    from silkrein.em.openems.chip_antenna_static import (
        _rule_clearance,
        chip_antenna_keepout_rect,
    )

    facts, entry = chip["facts"], chip["entry"]
    if drawn is not None and entry.ground_clearance is None:
        return (_merge(drawn, geo["radiator"]), "existing_area",
                [(f"the catalog records no clearance rectangle for {entry.mpn}: the area "
                  f"already drawn is kept, unchecked")])
    if drawn is not None and _rule_clearance(
            {**facts, "clearance": list(drawn),
             "clearance_layers": facts["copper_layers"]}, entry)["status"] == "pass":
        return (_merge(drawn, geo["radiator"]), "existing_area_meets_catalog",
                [(f"the area already drawn is at least {entry.mpn}'s catalog clearance: "
                  f"kept at its own size, as one rectangle")])
    pose = facts["chip"]
    want = tuple(chip_antenna_keepout_rect(
        entry, tuple(pose["centre"]), 0.0 if pose["axis"] == "x" else 90.0,
        facts["board_bbox"]))
    notes = ([] if facts["board_bbox"] else
             [("no Edge.Cuts outline: the clearance is centred on the chip, not fitted "
               "to a board edge")])
    return _merge(_merge(want, geo["radiator"]), drawn), "catalog_clearance", notes


def _grade_chip(result: dict, chip: dict, pcb_in: Path, out: Path,
                antenna_ref: str) -> list[str]:
    """Grade both boards' clearance against the catalog; warn if the output fails."""
    from silkrein.em.openems.chip_antenna_static import _rule_clearance, chip_board_facts

    entry = chip["entry"]
    for key, path in (("chip_clearance_before", pcb_in), ("chip_clearance_after", out)):
        facts = (chip["facts"] if path == pcb_in
                 else chip_board_facts(path, antenna_ref, entry))
        result[key] = _rule_clearance(facts, entry)
    after = result["chip_clearance_after"]
    if after["status"] != "fail":
        return []
    return [f"the new area FAILS {entry.mpn}'s catalog clearance: {after['note']}"]


def _resolve_rect(geo: dict, antenna_ref: str, rect_mm, margin_mm: float,
                  overreach_tol_mm: float, *, chip: dict | None = None,
                  drawn: tuple | None = None):
    """``(rect, source, warnings, reason)`` for the area to draw.

    The precedence — explicit, then hint ∪ radiator, then radiator alone — is
    the whole design decision of this module and is documented on the public
    function. Everything here is geometry; argument validation happened above.
    """
    warnings: list[str] = []
    if rect_mm is not None:
        x0, y0, x1, y1 = (float(v) for v in rect_mm)
        rect = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        source = "explicit"
    elif geo["radiator"] is None:
        return None, None, warnings, (
            f"no copper graphics or pads found for footprint "
            f"{antenna_ref!r} — check the reference designator, or pass "
            f"rect_mm explicitly. A library antenna's radiator is an fp_poly "
            f"carrying no net, so it cannot be found by net name")
    elif chip is not None:
        try:
            rect, source, notes = _chip_rect(chip, geo, drawn)
        except ValueError as exc:
            return None, None, warnings, str(exc)
        warnings.extend(notes)
    elif geo["hint"] is not None:
        rect = _merge(geo["hint"], geo["radiator"])
        source = "footprint_hint_union_radiator"
    elif drawn is not None and not _contains(geo["radiator"], drawn):
        rect = _merge(drawn, geo["radiator"])
        source = "existing_area"
        warnings.append(
            f"footprint of {antenna_ref} ships no Dwgs.User outline, so nothing here "
            f"says the area already drawn is wrong: it is kept at its size, grown to "
            f"cover the radiator. For a chip antenna pass mpn to size it from the catalog")
    elif not geo["drawn"]:
        return None, None, warnings, (
            f"{antenna_ref} is pads only, with no Dwgs.User outline: a chip antenna. Its "
            f"pad box is not a clearance. Pass mpn (find_antennas lists the catalog), "
            f"or rect_mm read off the vendor's drawing")
    else:
        rect = geo["radiator"]
        source = "radiator_bbox"
        warnings.append(
            f"footprint of {antenna_ref} ships no Dwgs.User outline — the "
            f"area is sized from the radiator's own bbox, and there is no "
            f"vendor recommendation to check it against. "
            f"antenna_keepout_matches_footprint reports 'skipped', which is a "
            f"gap in the footprint, not a pass")

    if margin_mm:
        rect = (rect[0] - margin_mm, rect[1] - margin_mm,
                rect[2] + margin_mm, rect[3] + margin_mm)
    if rect[2] - rect[0] <= 0 or rect[3] - rect[1] <= 0:
        return None, None, warnings, f"degenerate rectangle {rect}"

    if geo["hint"] is not None and chip is None:
        hx0, hy0, hx1, hy1 = geo["hint"]
        over = max(hx0 - rect[0], hy0 - rect[1],
                   rect[2] - hx1, rect[3] - hy1, 0.0)
        if round(over, 3) > overreach_tol_mm:
            warnings.append(
                f"the area over-clears the footprint's own recommendation by "
                f"{over:.3f} mm (tolerance {overreach_tol_mm:g} mm) — for an "
                f"inverted-F the plane edge is part of the resonant "
                f"structure, so antenna_keepout_matches_footprint fails on "
                f"over-clearing as well as under-clearing")
    return rect, source, warnings, None


def _stage(pcb_in: Path, out: Path, work: Path) -> Path:
    """Copy ``out`` into ``work`` with its design-rule sidecars; return the copy.

    The output's own sidecar wins (it carries the new keep-out rule); the
    input's fills the gap — the project file in particular, because the
    default output name ``<stem>.keepout.kicad_pcb`` has no ``.kicad_pro`` of
    its own and DRC / refill on a detached board invent violations (SR-2410).
    """
    import shutil

    staged = work / out.name
    shutil.copy(out, staged)
    for ext in (".kicad_pro", ".kicad_dru"):
        src = out.with_suffix(ext)
        if not src.exists():
            src = pcb_in.with_suffix(ext)
        if src.exists():
            shutil.copy(src, staged.with_suffix(ext))
    return staged


def _refill_output(pcb_in: Path, out: Path) -> dict:
    """Refill the SAVED board's pours in place, under its own rules (SR-3224).

    The same refill :func:`_drc_delta` used to run on a throwaway copy — which
    is why the reported DRC was clean while the file on disk still carried the
    pre-keep-out fill. Staged so the rules in force are the output's, then
    copied back over ``out`` only when kicad-cli succeeded. Never raises: no
    kicad-cli, a detached board or a failed refill all come back as
    ``{"refilled": False, "reason": …}`` and the caller warns.
    """
    import shutil
    import tempfile

    from silkrein.route.autorouter._verify import _has_copper_pour

    if not _has_copper_pour(out):
        return {"refilled": False, "reason": "no copper pour on the board"}
    try:
        from silkrein.core.cli import KiCadCli

        cli = KiCadCli()
        with tempfile.TemporaryDirectory(prefix="kicad_mcp_antko_fill_") as td:
            staged = _stage(pcb_in, out, Path(td))
            res = cli.refill_zones(staged, rules_from=staged)
            if not res.ok:
                return {"refilled": False, "reason": (
                    f"kicad-cli refill exited {res.returncode}: "
                    f"{(res.stderr or '').strip()}")[:300]}
            shutil.copy(staged, out)
    except Exception as exc:  # no kicad-cli, detached board, …
        return unrun(exc, expected=DRC_COULD_NOT_RUN, key="refilled",
                     what="antenna keep-out refill")
    ids = getattr(res, "zone_ids", None)
    return {"refilled": True, "zone_fills": getattr(res, "zone_fills", None),
            **({"zone_ids": ids} if ids else {})}


def _carry_project_then_refill(result: dict, pcb_in: Path, out: Path,
                               dropped: list[dict], *, refill: bool) -> list[str]:
    """The two steps that follow the output's own sidecars, in that order:
    carry the input's project (SR-3263), then refill the saved board (SR-3224).
    Records both on ``result``; returns their warnings, project first."""
    return [*_carry_project(result, pcb_in, out),
            *_apply_refill(result, pcb_in, out, dropped, refill=refill)]


def _carry_project(result: dict, pcb_in: Path, out: Path) -> list[str]:
    """Put the input's project beside ``out`` (SR-3263); record it; return warnings.

    ``ensure_project_file(out, rules_from=pcb_in)``: the output's own
    ``.kicad_dru`` (the new keep-out rule) is never overwritten.
    """
    carried = ensure_project_file(out, rules_from=pcb_in)
    result["pro_out"] = carried.get("project")
    if carried.get("ok"):
        return []
    return [(f"{out.name} has no .kicad_pro: {carried.get('reason')} — DRC "
             f"refuses it (detached_board) until one is made with "
             f"ensure_project_file")]


def _apply_refill(result: dict, pcb_in: Path, out: Path, dropped: list[dict],
                  *, refill: bool) -> list[str]:
    """Refill the saved board unless told not to; record it; return warnings."""
    result["zone_refill"] = (_refill_output(pcb_in, out) if refill else
                             {"refilled": False, "reason": "refill=False"})
    ids = result["zone_refill"].get("zone_ids")
    return [*_fill_warnings(dropped, result["zone_refill"]),
            *([changed_warning(out.name, ids["renumbered"])] if ids else []),
            *check_error_warnings(result["zone_refill"], "zone refill of the saved board")]


def _fill_warnings(dropped: list[dict], refill: dict) -> list[str]:
    """What the caller must know about the saved board's fills."""
    if not dropped or refill.get("refilled"):
        return []
    nets = sorted({f"{d['net'] or '<no net>'}@{d['layer']}" for d in dropped})
    return [(
        f"dropped {len(dropped)} stale fill island(s) inside the keep-out "
        f"({nets}) and the board was NOT refilled ({refill.get('reason')}) — "
        f"those pours are unfilled on that layer in the saved board. Refill "
        f"before trusting DRC or plots (export_fab_package refills at plot "
        f"time)")]


def _drc_delta(pcb_in: Path, out: Path, *, refilled: bool = False) -> dict:
    """``{drc_delta, drc_before, drc_after}`` for the pair.

    Deliberately not :func:`~..autorouter._verify.drc_before_after`: that one
    seeds the staged board's sidecars from the **input**, which would put the
    replaced keep-out's ``.kicad_dru`` rules back and grade a board this call
    did not write. The output's own sidecar wins here; the project file still
    travels with it, because DRC on a detached board invents violations.

    ``refilled`` says :func:`_refill_output` already refilled ``out`` itself,
    so the grade is of the board on disk; otherwise the staged copy is refilled
    first, as before, and the grade is of what a refill WOULD give.
    """
    import tempfile

    from silkrein.core.cli import KiCadCli

    # Late imports: authoring/ keeps no hard dependency on the autorouter or
    # the KiCad CLI at import time (same reason as rf_fence).
    from silkrein.route.autorouter._verify import _has_copper_pour, _simple_drc_delta
    from silkrein.route.autorouter.route_verdict import unrun_keys

    cli = KiCadCli()
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_antko_") as td:
        work = Path(td)
        staged = _stage(pcb_in, out, work)
        # SR-1294 (SR-1202's gate): say WHERE the rules come from. The staging
        # copies the board's `.kicad_pro` / `.kicad_dru` next to each board
        # precisely so the before/after DRC grade against the design's own
        # rules — this makes that intent explicit instead of leaving it to
        # kicad-cli's built-in defaults, which is the silently-wrong grade
        # SR-1202 exists to stop.
        before = cli.drc(pcb_in, report_path=work / "before.drc.json",
                         schematic_parity=False, rules_from=pcb_in)
        graded = "saved_board"
        if not refilled and _has_copper_pour(staged):
            cli.refill_zones(staged, rules_from=staged)
            graded = "refilled_copy_not_saved"
        after = cli.drc(staged, report_path=work / "after.drc.json",
                        schematic_parity=False, rules_from=staged)
    return {
        "drc_delta": _simple_drc_delta(read_report(before), read_report(after)),
        "drc_before": read_report(before),
        "drc_after": read_report(after),
        # Which board ``drc_after`` graded: the file on disk, or a refilled
        # copy of it that was thrown away (only when the refill was skipped).
        "drc_after_graded": graded if read_report(after) else None,
        **unrun_keys(after),
    }


_ZONE_HEAD_RE = re.compile(r"\(zone\s")
_FILL_HEAD_RE = re.compile(r"\(filled_polygon\s")
_ZONE_NET_RE = re.compile(r'\((?:net_name|net) "((?:[^"\\]|\\.)*)"\)')


def _drop_stale_fills(text: str, rect: tuple,
                      layers: list[str]) -> tuple[str, list[dict]]:
    """Remove every zone ``filled_polygon`` on ``layers`` that enters ``rect``.

    The stored fill was computed before the keep-out existed, so it runs
    straight through it (SR-3224). Clipping it here would mean re-deriving
    KiCad's filler (clearances, thermal reliefs, fractured holes); dropping the
    island and letting :func:`_refill_output` recompute it is exact, and when no
    refill is possible an unfilled pour is the honest failure — copper inside
    the antenna clearance is the silent one. Islands that do not enter the
    rectangle, and every other layer, are left byte-for-byte alone.

    Returns the new text and one ``{net, layer, bbox}`` row per dropped island.
    """
    dropped: list[dict] = []
    out = text
    at = 0
    while (m := _ZONE_HEAD_RE.search(out, at)) is not None:
        try:
            end = _block_span(out, m.start())
        except ValueError:
            break
        block, rows = _drop_fills_in_zone(out[m.start():end], rect, set(layers))
        if rows:
            out = out[:m.start()] + block + out[end:]
            dropped.extend(rows)
        at = m.start() + len(block)
    return out, dropped


def _drop_fills_in_zone(block: str, rect: tuple,
                        layers: set[str]) -> tuple[str, list[dict]]:
    """``_drop_stale_fills`` for one ``(zone …)`` block."""
    net = _ZONE_NET_RE.search(block)
    rows: list[dict] = []
    at = 0
    while (m := _FILL_HEAD_RE.search(block, at)) is not None:
        end = _block_span(block, m.start())
        try:
            node = sexpr.loads(block[m.start():end])
        except Exception:
            at = end
            continue
        layer = sexpr.first(node, "layer")
        layer = str(layer[1]).strip('"') if layer is not None and len(layer) > 1 else ""
        pts = sexpr.first(node, "pts")
        outline = [(float(q[1]), float(q[2])) for q in (pts[1:] if pts else [])
                   if isinstance(q, list) and sexpr.tag_of(q) == "xy" and len(q) >= 3]
        if layer not in layers or len(outline) < 3 or not _poly_hits_rect(outline, rect):
            at = end
            continue
        head = block.rfind("\n", 0, m.start())
        cut = head if head != -1 and not block[head + 1:m.start()].strip() else m.start()
        block = block[:cut] + block[end:]
        rows.append({"net": net.group(1) if net else "", "layer": layer,
                     "bbox": [round(v, 3) for v in _bbox(outline)]})
        at = cut
    return block, rows


def _poly_hits_rect(outline: list, rect: tuple) -> bool:
    """Does the polygon ``outline`` share interior with the axis-aligned ``rect``?

    Exact, not sampled: either a vertex lies inside the rectangle, an edge
    crosses its interior, or — neither — the rectangle is wholly inside or
    wholly outside the polygon, which its centre decides. Touching the
    boundary is not entering it.
    """
    x0, y0, x1, y1 = rect
    if any(x0 < x < x1 and y0 < y < y1 for x, y in outline):
        return True
    n = len(outline)
    if any(_seg_enters_rect(outline[i], outline[(i + 1) % n], rect)
           for i in range(n)):
        return True
    return _point_in_poly((x0 + x1) / 2, (y0 + y1) / 2, outline)


def _seg_enters_rect(a, b, rect) -> bool:
    """Liang–Barsky: does segment ``a``→``b`` pass through ``rect``'s interior?"""
    x0, y0, x1, y1 = rect
    (ax, ay), (bx, by) = a, b
    dx, dy = bx - ax, by - ay
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, ax - x0), (dx, x1 - ax), (-dy, ay - y0), (dy, y1 - ay)):
        if p == 0:
            if q <= 0:
                return False
            continue
        t = q / p
        if p < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
    if t0 >= t1:
        return False
    tm = (t0 + t1) / 2
    mx, my = ax + dx * tm, ay + dy * tm
    return x0 < mx < x1 and y0 < my < y1


def _point_in_poly(x: float, y: float, outline: list) -> bool:
    """Even-odd ray cast — right for KiCad's fractured (hole-bridged) fills."""
    inside = False
    n = len(outline)
    for i in range(n):
        (xa, ya), (xb, yb) = outline[i], outline[(i + 1) % n]
        if (ya > y) != (yb > y) and x < xa + (y - ya) * (xb - xa) / (yb - ya):
            inside = not inside
    return inside


def _write_dru(pcb_in: Path, out: Path, name: str, stale: list,
               area: dict) -> tuple[Path, list[str]]:
    """Write the output board's ``.kicad_dru``, carrying the new keep-out rule.

    Seeded from the input board's sidecar so existing crosstalk / impedance /
    safety rules survive, minus the ``ko_*`` rules belonging to the areas this
    call removed — a rule whose ``insideArea`` names a zone that no longer
    exists matches nothing, and leaving it behind is a rule that silently
    stopped enforcing. A rule under any *other* name that also references this
    area is left alone and warned about: it may well be someone's deliberate,
    stricter rule, and deleting a design rule on a name guess is worse than
    reporting a duplicate.
    """
    from silkrein.analysis.analysis.layout_rules import board_keepout_dru_rules, render_kicad_dru

    src = pcb_in.with_suffix(".kicad_dru")
    text = src.read_text() if src.exists() else render_kicad_dru([])
    for s in [*stale, {"name": name}]:
        if s["name"]:
            text = _drop_dru_rule(
                text, re.sub(r"[^A-Za-z0-9]+", "_", f"ko_{s['name']}"))
    warnings: list[str] = []
    if f"insideArea('{name}')" in text:
        warnings.append(
            f"the input's .kicad_dru already carries a rule referencing "
            f"'{name}' under another name — it is kept, so the output has two "
            f"rules over the same area. Harmless if they agree; check it if "
            f"they do not")
    blocks = board_keepout_dru_rules([area])
    if blocks:
        text = text.rstrip("\n") + "\n" + "\n".join(blocks) + "\n"
    dst = out.with_suffix(".kicad_dru")
    dst.write_text(text)
    return dst, warnings

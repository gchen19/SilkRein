"""Waypoint-testpad routing steerability (Phase 19, kickoff Track A2).

Freerouting ignores guidance *copper* but **routes to pads** (freerouting
SKILL.md). A small pad placed on a net at a waypoint forces FR to route the net
**through** that point; remove the pad post-route and the steered copper survives
(the two track segments meet at the pad's routing vertex). Measured 2026-06-14
(``scratch/exp_testpad_steer_20260614.py``): a 0402 pad 7 mm off a 24 mm straight
span bent the route through the waypoint (nearest 0.03 mm), 0 unconnected / 0 DRC
after removal. This module productizes that loop into a steering primitive.

It surfaces the measured caveats honestly:
- **Through vs spur is a length race.** FR routes *through* a waypoint only when
  that beats straight + a spur to the pad. A far-off waypoint becomes a dead spur.
  Each waypoint's ``steered`` flag (the net copper's nearest approach to the
  waypoint) reports whether the steer actually took.
- **Removal correctness is verified, never assumed.** After deleting the testpads
  we ``refill_zones`` and count top-level ``unconnected_items`` + DRC errors.
- **Only the waypoint nets are routed (SR-3259).** Every other net's copper is
  locked for the route and anything the router still laid for another net is
  taken out, so the output differs from the input on the named nets alone
  (``other_nets_touched`` is the census). ``route_other_nets=True`` lets the
  router also finish other open nets; existing copper stays locked either way.
- **A stub to the waypoint is not a steer (SR-3259).** With the testpad gone a
  track that merely ENDS at the waypoint connects nothing; it is reported
  ``spur: true, steered: false`` and removed.
- **The result carries the DRC delta against the input (SR-3259)**: ``drc_delta``,
  ``drc_clean`` / ``not_clean_reasons``, and ``regressed`` with a warning when a
  net came out more unconnected or copper was left dangling.
- The testpad is a **complete, pcbnew-valid footprint** (Reference + Value props +
  embedded_fonts) — a partial footprint silently fails the DSN export.
"""
from __future__ import annotations

import math
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from silkrein.core import sexpr
from silkrein.core.analysis.pdn_parse import _loads_board_text, _net_ref_tokens, _quote_net

_TP_PREFIX = "TP_WP_"          # reference prefix marking our removable testpads
_STEER_TOL_MM = 0.5            # net copper within this of the waypoint ⇒ steered
_SIDECARS = (".kicad_pro", ".kicad_dru", ".kicad_sch")
_AT = re.compile(r"\(at (-?[\d.]+) (-?[\d.]+)(?: (-?[\d.]+))?\)")


@dataclass
class Waypoint:
    """A point a net's copper should be forced through."""
    net: str
    x: float
    y: float
    layer: str = "F.Cu"
    size_mm: float = 0.3


# --- board text surgery ------------------------------------------------------

def _pad_net_refs(text: str) -> dict[str, str]:
    """``net name → pad (net …) payload`` in the board's own dialect (SR-1905):
    ``3 "NAME"`` where the board declares the id, ``"NAME"`` on a table-less
    KiCad 10 save — where the old table-only regex found no net at all, so
    every waypoint was skipped as "net not in board net table"."""
    return {name: (tok if tok.startswith('"') else f"{tok} {_quote_net(name)}")
            for name, tok in _net_ref_tokens(_loads_board_text(text)).items()}


def _testpad_block(ref: str, wp: Waypoint, net_ref: int | str) -> str:
    """A complete, pcbnew-valid single-pad footprint on ``wp.net`` at the
    waypoint. Mirrors ``pcb_writer._emit_footprint`` (Reference/Value props +
    embedded_fonts) so the bundled-pcbnew DSN export accepts it. ``net_ref`` is
    the pad's ``(net …)`` payload (:func:`_pad_net_refs`), or a bare net id."""
    if isinstance(net_ref, int):
        net_ref = f'{net_ref} "{wp.net}"'
    uid = re.sub(r"[^0-9a-f]", "0", ref.lower().encode().hex()[:12]).ljust(12, "0")
    u_fp = f"a0000000-0000-4000-8000-{uid}"
    u_rf = f"a1000000-0000-4000-8000-{uid}"
    u_vl = f"a2000000-0000-4000-8000-{uid}"
    u_pd = f"a3000000-0000-4000-8000-{uid}"
    back = wp.layer.startswith("B.")
    fp_layer = "B.Cu" if back else "F.Cu"
    silk = "B.SilkS" if back else "F.SilkS"
    fab = "B.Fab" if back else "F.Fab"
    pad_layers = '"B.Cu" "B.Paste" "B.Mask"' if back else '"F.Cu" "F.Paste" "F.Mask"'
    s = wp.size_mm
    return f"""\
	(footprint "kicad_mcp:TP_WAYPOINT"
		(layer "{fp_layer}")
		(uuid "{u_fp}")
		(at {wp.x:.4f} {wp.y:.4f})
		(attr smd exclude_from_pos_files exclude_from_bom)
		(property "Reference" "{sexpr.escape(ref)}"
			(at 0 -1.5 0)
			(layer "{silk}")
			(uuid "{u_rf}")
			(effects (font (size 1 1) (thickness 0.15)))
		)
		(property "Value" "waypoint"
			(at 0 1.5 0)
			(layer "{fab}")
			(uuid "{u_vl}")
			(effects (font (size 1 1) (thickness 0.15)))
		)
		(pad "1" smd roundrect
			(at 0 0)
			(size {s:.4f} {s:.4f})
			(layers {pad_layers})
			(roundrect_rratio 0.25)
			(net {net_ref})
			(pintype "passive")
			(uuid "{u_pd}")
		)
		(embedded_fonts no)
	)"""


def add_waypoint_testpads(text: str, waypoints: list[Waypoint]):
    """Inject one removable testpad per waypoint. Returns ``(new_text, added,
    skipped)`` — ``added`` are the ``TP_WP_*`` refs created, ``skipped`` are
    ``(net, reason)`` for waypoints whose net isn't on the board."""
    blocks, added, skipped = [], [], []
    refs = _pad_net_refs(text) if waypoints else {}
    for i, wp in enumerate(waypoints):
        net_ref = refs.get(wp.net)
        if net_ref is None:
            skipped.append((wp.net, "net not in board net table"))
            continue
        ref = f"{_TP_PREFIX}{i}"
        blocks.append(_testpad_block(ref, wp, net_ref))
        added.append(ref)
    if not blocks:
        return text, added, skipped
    cut = text.rstrip().rfind(")")        # before the closing (kicad_pcb …)
    new = text[:cut] + "\n".join(blocks) + "\n" + text[cut:]
    return new, added, skipped


def remove_waypoint_testpads(text: str) -> str:
    """Delete every ``TP_WP_*`` testpad footprint (balanced-paren removal)."""
    while True:
        anchor = None
        for m in re.finditer(r'\(footprint "', text):
            nxt = text.find('(footprint "', m.start() + 12)
            end = nxt if nxt != -1 else len(text)
            if f'(property "Reference" "{_TP_PREFIX}' in text[m.start():end]:
                anchor = m.start()
                break
        if anchor is None:
            return text
        depth, k = 0, anchor
        while k < len(text):
            if text[k] == "(":
                depth += 1
            elif text[k] == ")":
                depth -= 1
                if depth == 0:
                    k += 1
                    break
            k += 1
        start = text.rfind("\n", 0, anchor) + 1
        text = text[:start] + text[k:].lstrip("\n")


def _net_segments(text: str, net: str):
    """Routed track segments on ``net``, in any of the three net dialects a
    board carries (SR-3259: the name-only reader saw none on an id-form board)."""
    from .waypoint_scope import _net_tracks
    return [(s[0], s[1], e[0], e[1]) for _a, _b, s, e in _net_tracks(text, net)[0]]


def _point_seg_dist(px, py, x0, y0, x1, y1) -> float:
    """Distance from (px,py) to the segment (x0,y0)-(x1,y1) — point-to-SEGMENT,
    so a track passing *through* a waypoint mid-span reads ~0 (not just its ends)."""
    dx, dy = x1 - x0, y1 - y0
    L2 = dx * dx + dy * dy
    if L2 == 0.0:
        return math.hypot(px - x0, py - y0)
    t = max(0.0, min(1.0, ((px - x0) * dx + (py - y0) * dy) / L2))
    return math.hypot(px - (x0 + t * dx), py - (y0 + t * dy))


def nearest_approach(text: str, net: str, x: float, y: float) -> float:
    """Closest any of ``net``'s routed copper comes to ``(x, y)`` (mm); inf if the
    net has no segments. Measures point-to-segment, so copper passing through the
    waypoint mid-track counts."""
    segs = _net_segments(text, net)
    return min((_point_seg_dist(x, y, *s) for s in segs), default=math.inf)


# --- the orchestrated steering loop -----------------------------------------

def _copy_sidecars(src_pcb: Path, dst_pcb: Path) -> None:
    for ext in _SIDECARS:
        s, d = src_pcb.with_suffix(ext), dst_pcb.with_suffix(ext)
        # SR-3259: out_pcb == pcb_path is a legal in-place route; shutil.copy
        # raises SameFileError on it (usb_hs_si run, 2026-12-04).
        if s.exists() and s.resolve() != d.resolve():
            shutil.copy(s, d)


def _settle_waypoints(text: str, wps: list[Waypoint], steer_tol_mm: float) -> tuple[str, list]:
    """Per waypoint: did the net's copper go THROUGH it? A dead-end stub to the
    point (SR-3259) is pruned and reported ``spur`` / not steered. Returns the
    board text and the ``waypoints`` list of the result."""
    from . import waypoint_scope as ws
    pads = None
    out = []
    for wp in wps:
        deg = ws.waypoint_degree(text, wp.net, wp.x, wp.y)
        pruned = 0
        if deg["spur"] and not ws.has_zone_on(text, wp.net):
            pads = ws.board_pads(text) if pads is None else pads
            text, pruned = ws.prune_spur(text, wp.net, wp.x, wp.y, pads)
        near = nearest_approach(text, wp.net, wp.x, wp.y)
        rec = {"net": wp.net, "x": wp.x, "y": wp.y,
               "nearest_mm": None if math.isinf(near) else round(near, 3),
               "steered": near <= steer_tol_mm and not deg["spur"],
               "spur": deg["spur"]}
        if deg["spur"]:
            rec["spur_segments_removed"] = pruned
        out.append(rec)
    return text, out


def _grade(cli, out_pcb: Path, baseline: Path, before, work: Path, result: dict) -> None:
    """Refill ``out_pcb``, DRC it, and put the delta against ``before`` (the
    input's own DRC) on ``result`` in ``autoroute``'s keys, plus SR-3259's
    per-net regressions."""
    from silkrein.core.run_report import read_report
    from silkrein.core.zone_fill_transplant import refill_and_drc

    from . import waypoint_scope as ws
    from .orchestrator import _has_copper_pour
    from .route_verdict import graded_result

    b_rep = read_report(before)
    after, extra = refill_and_drc(
        cli, out_pcb, baseline=baseline, rules_from=baseline,
        report_path=work / "after.drc.json", before_report=b_rep,
        refill=_has_copper_pour(out_pcb))
    a_rep = read_report(after)
    result.update(extra)
    keys, verdict = graded_result(before, after)
    result.update({k: v for k, v in keys.items() if k not in ("drc_before", "drc_after")})
    result["unconnected"] = result["unconnected_after"]            # pre-SR-3259 keys
    if b_rep is None or a_rep is None:       # #683: nothing to compare, so no "regressed"
        result["drc_errors"] = None if a_rep is None else sum(
            result["drc_errors_by_type"].values())
        result["regressed"] = None
        result.setdefault("warnings", []).append(verdict["warning"])
        return
    result["drc_errors"] = sum(result["drc_errors_by_type"].values())
    reg = ws.route_regressions(b_rep, a_rep)
    warnings = reg.pop("warnings")
    result.update(reg)
    if verdict["warning"]:
        warnings.append(verdict["warning"])
        result["regressed"] = True
    result.setdefault("warnings", []).extend(warnings)


def _scope_warnings(result: dict, nets: set[str], route_other_nets: bool) -> None:
    """Warnings about the nets the route was NOT given (SR-3259)."""
    w = result.setdefault("warnings", [])
    touched = result["other_nets_touched"]
    bad = {n: d for n, d in touched.items() if d["removed"] or not route_other_nets}
    if bad:
        result["regressed"] = True
        w.append(f"REGRESSION: copper of net(s) outside the waypoint nets changed — {bad}. "
                 "The route is meant to leave them exactly as the input had them")
    if result.get("other_nets_copper_dropped"):
        w.append("the router also laid copper for net(s) it was not asked to route — "
                 f"{result['other_nets_copper_dropped']} block(s) per net, removed from the "
                 "output. Pass route_other_nets=True to keep such routes")
    still = sorted(n for n in result.get("unconnected_after_by_net", {})
                   if n not in nets and n not in result.get("unconnected_added_by_net", {}))
    if still and not route_other_nets:
        w.append(f"net(s) {still} were already unconnected and were left alone — only the "
                 "waypoint nets are routed (route_other_nets=True routes the rest too)")
    for rec in result["waypoints"]:
        if rec["spur"]:
            w.append(f"waypoint on {rec['net']} at ({rec['x']}, {rec['y']}) was NOT steered: "
                     "the router ran a dead-end stub to it instead of routing through it "
                     f"({rec.get('spur_segments_removed', 0)} stub segment(s) removed). "
                     "Move the waypoint onto the net's natural corridor")


def route_through_waypoints(
    pcb: "str | Path", backend, waypoints: list[Waypoint], *,
    out_pcb: "str | Path | None" = None, passes: int = 25,
    timeout_s: float = 600.0, steer_tol_mm: float = _STEER_TOL_MM,
    route_other_nets: bool = False,
    isolation_rules=None, board_keepouts=None, si_impedance_widths=None,
) -> dict:
    """Steer an autoroute through ``waypoints`` with removable testpads.

    ``isolation_rules`` / ``board_keepouts`` / ``si_impedance_widths`` go to
    :func:`orchestrator.autoroute` as on a whole-board route (#335); route cannot
    read the last two itself, so the caller passes what the board declares.

    lock the other nets → add testpads → autoroute → remove testpads and any
    copper laid for a net that was not named → refill + DRC against the input.

    Returns ``{ok, pcb_out, routed_with_pads, waypoints:[{net, x, y, steered,
    spur, nearest_mm}], skipped, routed_nets, other_nets_touched, drc_delta,
    drc_clean, not_clean_reasons, unconnected_before/after(+_by_net),
    unconnected_added_by_net, dangling_added, regressed, warnings}``.

    ``ok`` is "the router ran and wrote a board", as on ``autoroute``;
    ``drc_clean`` is the verdict and ``regressed`` says the route made the board
    worse than its input (a net more unconnected, new dangling copper, another
    net's copper changed). ``steered`` per waypoint reports whether the net's
    copper actually went through it (False ⇒ FR spurred/ignored it — move the
    waypoint onto the natural corridor). ``out_pcb`` may be ``pcb`` itself."""
    from silkrein.core.cli import KiCadCli

    from . import waypoint_scope as ws
    from .engines import fr_fit_for_locked_copper
    from .orchestrator import autoroute
    from .residual_route import lock_for_router, locked_copper_uuids, unlock_copper

    pcb = Path(pcb).resolve()
    out_pcb = (Path(out_pcb).resolve() if out_pcb
               else pcb.with_name(pcb.stem + "_steered.kicad_pcb"))
    wps = [w if isinstance(w, Waypoint) else Waypoint(**w) for w in waypoints]

    # SR-867 audit — DELIBERATELY outlives this call: ``routed_with_pads`` below
    # is *returned* as a path, and it is the artifact you look at when a
    # waypoint reads ``steered: False`` (did FR ignore the testpad, or did the
    # pad-removal pass eat the copper?). One directory per steered route, not
    # per solve. Pass ``out_pcb`` and the final board lands in your directory
    # instead; only this intermediate stays here.
    work = Path(tempfile.mkdtemp(prefix="kicad_mcp_waypoint_"))
    with_pads = work / "with_pads.kicad_pcb"
    src_text = pcb.read_text()
    new_text, added, skipped = add_waypoint_testpads(src_text, wps)
    if not added:
        return {"ok": False, "reason": "no waypoint net resolved on the board",
                "skipped": skipped}
    nets = {w.net for w in wps} - {s[0] for s in skipped}

    # The input, kept: the "before" of the DRC delta and the refill's baseline
    # even when the route is written back over ``pcb``. DRC it first — a board
    # with no project (SR-2410) is refused before a minute of routing, not after.
    cli = KiCadCli()
    baseline = work / f"{pcb.stem}.kicad_pcb"
    shutil.copy(pcb, baseline)
    _copy_sidecars(pcb, baseline)
    before = cli.drc(pcb, report_path=work / "before.drc.json",
                     schematic_parity=False, rules_from=pcb)

    with_pads.write_text(new_text)
    _copy_sidecars(pcb, with_pads)
    # SR-3259: every net but the waypoint nets is locked, so the router routes
    # around it instead of re-laying it (it merged RF_FEED's segments).
    locks = lock_for_router(with_pads, exclude_nets=nets)
    if locked_copper_uuids(with_pads.read_text()):
        fit, why = fr_fit_for_locked_copper(getattr(backend, "version", None))
        if not fit:
            return {"ok": False, "stage": "fr_unfit_for_locked_copper", "reason": why,
                    "skipped": skipped}

    routed_with_pads = work / "routed_with_pads.kicad_pcb"
    rr = autoroute(with_pads, backend, options={"threads": 1, "passes": passes},
                   out_pcb=routed_with_pads, timeout_s=timeout_s, verify=False,
                   isolation_rules=isolation_rules, board_keepouts=board_keepouts,
                   si_impedance_widths=si_impedance_widths)
    if not rr.get("ok") or not routed_with_pads.exists():
        return {"ok": False, "stage": rr.get("stage", "route"),
                "reason": rr.get("reason"), "detail": rr.get("detail"),
                "skipped": skipped,
                **({"isolation": rr["isolation"]} if rr.get("isolation") else {})}

    clean = remove_waypoint_testpads(routed_with_pads.read_text())
    dropped: dict[str, int] = {}
    if not route_other_nets:
        clean, dropped = ws.drop_new_foreign_copper(clean, src_text, nets)
    clean, wp_out = _settle_waypoints(clean, wps, steer_tol_mm)
    out_pcb.parent.mkdir(parents=True, exist_ok=True)
    out_pcb.write_text(clean)
    unlock_copper(out_pcb, locks)          # the lock was the router's, not the board's
    _copy_sidecars(pcb, out_pcb)

    result = {"ok": True, "pcb_in": str(pcb), "pcb_out": str(out_pcb),
              "routed_with_pads": str(routed_with_pads),
              "routed_nets": sorted(nets), "route_other_nets": route_other_nets,
              "waypoints": wp_out, "skipped": skipped,
              "other_nets_touched": ws.other_nets_delta(src_text, out_pcb.read_text(), nets),
              "other_nets_copper_dropped": dropped,
              "regressed": False,
              "partial": bool(rr.get("partial")), "timed_out": bool(rr.get("timed_out")),
              "warnings": list(rr.get("warnings") or [])}
    if rr.get("isolation"):                # #335: the SR-751 verdict travels
        result["isolation"] = rr["isolation"]
    _grade(cli, out_pcb, baseline, before, work, result)
    _scope_warnings(result, nets, route_other_nets)
    return result

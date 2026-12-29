"""#704 — which width an ``impedance_ohms`` route is laid at, and what it reads.

``route_diff_pairs`` / ``route_length_matched`` handed the ohm figure to KRT, which
solves a width with its own model: IPC-2141-style closed forms with no solder-mask
term, at the gap it is given. A build has already solved the same target with the
model ``analyze_impedance`` reads (:mod:`silkrein.core.analysis.tline`) and written
the width and gap into the project, where KiCad's DRC checks them. On a
``jlcpcb_4layer`` board with a 90 ohm USB pair the build says 0.138 mm at 0.15 mm;
KRT laid 0.2095 mm at 0.26 mm.

* :func:`build_geometry` — when every net the call routes has that target recorded
  in the ``.kicad_dru`` beside the board, the recorded width (and gap) is what the
  router is given, as a plain track width, and KRT's model is not asked.
* Otherwise KRT keeps the target, and :func:`impedance_record` puts its model and
  its width per layer on the result beside what this repo reads for that width.

Either way ``result["impedance_model"]`` says which happened, and a layer that
carries copper outside :data:`TOLERANCE_PCT` is a warning.
"""
from __future__ import annotations

import fnmatch
import math
import re
from pathlib import Path

from .pair_notice import _GAP_HEADROOM_MM

#: The band a build calls a target met in (``board_spec_impedance``).
TOLERANCE_PCT = 10.0
KRT_MODEL = ("KiCadRoutingTools impedance.py: closed-form microstrip / stripline, "
             "bare copper (no solder mask)")
BUILD_MODEL = "silkrein.core.analysis.tline, under the solder mask the stackup declares"

#: One row of KRT's printed "Impedance-Controlled Routing Plan".
_PLAN_ROW = re.compile(
    r"^(?P<layer>[\w.]+\.Cu)\s+(?P<kind>Microstrip|Stripline|CPW-on-GND)\s+"
    r"(?P<width>\d+\.\d+)\s+\d+\.\d+\s+(?P<z>-?\d+(?:\.\d+)?)\s*\S+(?P<note>.*)$", re.MULTILINE)


def krt_plan(stdout: str) -> list[dict]:
    """``[{layer, width_mm, krt_ohm, clamped}]`` from KRT's log; ``[]`` when it
    solved nothing (no stackup) or prints another format. ``krt_ohm`` is ``None``
    on a clamped layer: KRT prints the figure of the width it did not use."""
    rows = {}
    for m in _PLAN_ROW.finditer(stdout or ""):
        clamped = "clamped" in m["note"]
        rows[m["layer"]] = {"layer": m["layer"], "width_mm": float(m["width"]),
                            "krt_ohm": None if clamped else float(m["z"]), "clamped": clamped}
    return list(rows.values())


def _selected(names: list[str], patterns: list[str] | None) -> list[str]:
    """The nets KRT's ``--nets`` takes: fnmatch patterns, ``!`` excludes."""
    if not patterns:
        return list(names)
    take = [p for p in patterns if not p.startswith("!")] or ["*"]
    drop = [p[1:] for p in patterns if p.startswith("!")]
    return [n for n in names if any(fnmatch.fnmatchcase(n, p) for p in take)
            and not any(fnmatch.fnmatchcase(n, p) for p in drop)]


def _pair_geometry(pcb: Path, ohms: float, nets: list[str]) -> tuple[dict | None, str]:
    from silkrein.core.authoring.diff_pair_coupling import (
        nets_by_pair_class,
        recorded_diff_classes,
    )
    from silkrein.core.authoring.diff_pair_impedance import diff_layers_from_dru
    recorded = recorded_diff_classes(pcb)
    classes = nets_by_pair_class(pcb, nets)
    mine = {cls: got for cls, got in classes.items() if cls in recorded}
    if not mine or {n for got in mine.values() for n in got["nets"]} != set(nets):
        return None, "the project records no differential target for every net routed here"
    if len(mine) > 1:
        return None, f"the nets are in {len(mine)} differential classes, and one call has one width"
    [(cls, got)] = mine.items()
    target = recorded[cls]["target_ohm"]
    if not math.isclose(target, ohms, abs_tol=1e-6):
        return None, f"the build solved net class {cls} for {target:g} ohm, not {ohms:g}"
    width = got["class"].get("diff_pair_width") or got["class"].get("track_width")
    gap = recorded[cls]["gap_mm"] or got["class"].get("diff_pair_gap")
    if not width or not gap:
        return None, f"net class {cls} has no width or no gap"
    layer = diff_layers_from_dru(pcb.with_suffix(".kicad_dru")).get(cls, "F.Cu")
    if layer not in ("F.Cu", "B.Cu"):
        return None, f"the build solved net class {cls} for {layer}, where no pair is routed here"
    return {"width_mm": float(width), "gap_mm": float(gap), "layer": layer,
            "recorded_in": f"net class {cls}"}, ""


def _single_geometry(pcb: Path, ohms: float, nets: list[str]) -> tuple[dict | None, str]:
    from silkrein.core.authoring.impedance_width import DEFAULT_RULE_LAYER
    from silkrein.core.board_route_rules import impedance_rules_for_target
    rules = impedance_rules_for_target(pcb.with_suffix(".kicad_dru"), ohms)
    if any(n not in rules for n in nets):
        return None, f"the project records no {ohms:g} ohm width for every net routed here"
    mine = [rules[n] for n in nets]
    if len({r.width_mm for r in mine}) > 1:
        return None, "the build solved these nets to different widths, and one call has one"
    if any(r.layer != DEFAULT_RULE_LAYER for r in mine):
        # its rule holds on that layer only, and the route may use any layer
        return None, f"the build solved the width for {mine[0].layer} only"
    return {"width_mm": mine[0].width_mm, "gap_mm": None, "layer": mine[0].layer,
            "recorded_in": "the z<ohm> rules of the .kicad_dru"}, ""


def build_geometry(pcb: Path | str, ohms: float | None, patterns: list[str] | None, *,
                   differential: bool, width_mm: float | None = None,
                   gap_mm: float | None = None) -> tuple[dict | None, str]:
    """``({width_mm, gap_mm, layer, recorded_in}, "")`` the build solved for
    ``ohms`` on the nets this call routes, or ``(None, why not)``. A width or gap
    the caller gave is the caller's: the recorded pair of figures then does not
    apply, since a width is only that impedance at its own gap."""
    from silkrein.core.analysis.pdn_parse import _parse_pcb
    if ohms is None:
        return None, ""
    if width_mm is not None or gap_mm is not None:
        return None, "the call gives its own track width or gap"
    if not patterns and not differential:
        return None, "the call names no nets"
    pcb = Path(pcb)
    try:
        names = [n for n in _parse_pcb(pcb)["net_names"].values() if n]
    except (OSError, ValueError):
        return None, "the board's nets could not be read"
    nets = _selected(names, patterns)
    if not patterns:            # every pair of the board
        from silkrein.core.authoring.diff_pair_coupling import class_pairs
        nets = [n for pair in class_pairs(names, differential=False)[0] for n in pair]
    if not nets:
        return None, "no net of the board matches the call"
    return (_pair_geometry if differential else _single_geometry)(pcb, float(ohms), nets)


def apply_build_geometry(options: dict, geometry: dict | None) -> None:
    """Route at ``geometry`` instead of asking KRT for the impedance, in place. The
    gap gets the headroom KRT's coupled run needs to stay above the class gap."""
    if geometry is None:
        return
    options["impedance"] = None
    options["track_width"] = geometry["width_mm"]
    if geometry["gap_mm"] is not None:
        options["gap"] = round(geometry["gap_mm"] + _GAP_HEADROOM_MM, 4)


def _copper_by_net(pcb: Path, patterns: list[str] | None) -> dict[str, dict]:
    """``{net: {(layer, width): mm of track}}`` of the selected nets on the routed board."""
    from silkrein.core.analysis.pdn_parse import _parse_pcb
    got = _parse_pcb(pcb)
    mine = set(_selected([n for n in got["net_names"].values() if n], patterns))
    out: dict[str, dict] = {}
    for t in got["tracks"]:
        net = got["net_names"].get(t.net_id)
        if net in mine:
            key = (t.layer, round(t.width_mm, 3))
            mm = out.setdefault(net, {})
            mm[key] = mm.get(key, 0.0) + math.dist(t.start, t.end)
    return out


def _copper(by_net: dict[str, dict]) -> dict[tuple[str, float], float]:
    """``{(layer, width): mm of track}`` over all the nets of :func:`_copper_by_net`."""
    out: dict[tuple[str, float], float] = {}
    for widths in by_net.values():
        for key, mm in widths.items():
            out[key] = out.get(key, 0.0) + mm
    return out


#: A run of another width is laid, not a neck at a pad, from this length on, when it is
#: also most of what its own net has on the layer.
_LAID_MIN_MM = 1.0


def _as_laid(plan: list[dict], by_net: dict[str, dict]) -> list[dict]:
    """KRT's plan, plus each width that a net is mostly laid at and that is in no row of
    the plan. Since 0.25.2 a ``track_width`` rule of the board outranks the width KRT
    solved, also for one short net of a call whose others are at the solved width; copper
    that was on the board before the route reads the same. Such a row has the planned width
    in ``solved_mm`` and no ``krt_ohm``. A net's shorter runs at another width are necks at
    its pads and get no row, unless nothing on the layer is at the planned width."""
    rows = list(plan)
    copper = _copper(by_net)
    for layer in dict.fromkeys(r["layer"] for r in plan):
        planned = [r["width_mm"] for r in plan if r["layer"] == layer]

        def other(w: float, planned: list = planned) -> bool:
            return not any(abs(w - p) <= 0.002 for p in planned)
        kept: dict[float, float] = {}
        for widths in by_net.values():
            here = {w: mm for (lay, w), mm in widths.items() if lay == layer}
            if not here:
                continue
            w = max(here, key=here.get)                    # what this net is mostly laid at
            if other(w) and here[w] >= _LAID_MIN_MM:
                kept[w] = kept.get(w, 0.0) + here[w]
        laid = {w: mm for (lay, w), mm in copper.items() if lay == layer}
        if not kept and laid and all(map(other, laid)):   # nothing at the planned width
            kept = {max(laid, key=laid.get): 0.0}
        rows += [{"layer": layer, "width_mm": w, "krt_ohm": None, "clamped": False,
                  "solved_mm": planned[0]} for w in sorted(kept, key=lambda w: -laid[w])]
    return rows


def _reading(stack: list, layer: str, width: float, gap: float | None) -> dict:
    """What ``analyze_impedance`` reads for this trace, or why it reads nothing."""
    from silkrein.core.analysis.tline import (
        OutsideModelRange,
        layer_geometry,
        line_z0_for,
        line_zdiff_for,
    )
    geo = layer_geometry(stack, layer)
    if geo is None:
        return {"reads_ohm": None, "reason": "no reference plane in the stackup"}
    try:
        z = line_z0_for(geo, width) if gap is None else line_zdiff_for(geo, width, gap)
    except OutsideModelRange as exc:
        return {"reads_ohm": None, "reason": "; ".join(exc.reasons)}
    return {"reads_ohm": round(z, 2)}


def impedance_record(routed: Path | str, ohms: float, patterns: list[str] | None, *,
                     geometry: dict | None, why_not: str, plan: list[dict],
                     gap_mm: float | None) -> dict:
    """``result["impedance_model"]``: ``source`` (``"build"`` | ``"krt"`` |
    ``"none"`` when KRT solved no width), the ``model`` the width comes from, and
    ``layers`` — each layer the nets run on or KRT planned, with ``width_mm``,
    ``krt_ohm``, ``reads_ohm`` (``read_with``), ``error_pct`` against the target and
    ``routed_mm`` (track of these nets at that width on that layer)."""
    from silkrein.core.analysis.tline import parse_stackup
    routed = Path(routed)
    by_net = _copper_by_net(routed, patterns)
    stack, copper = parse_stackup(routed), _copper(by_net)
    if geometry is not None:
        width = geometry["width_mm"]
        laid = {lay for lay, w in copper if abs(w - width) <= 0.002}
        plan = [{"layer": lay, "width_mm": width, "krt_ohm": None, "clamped": False}
                for lay in sorted(laid | {geometry["layer"]})]
    else:
        plan = _as_laid(plan, by_net)
    rows = []
    for row in plan:
        read = _reading(stack, row["layer"], row["width_mm"], gap_mm)
        z = read["reads_ohm"]
        rows.append({
            **row, **read,
            "error_pct": None if z is None else round(100.0 * (z / ohms - 1.0), 1),
            "routed_mm": round(sum(mm for (lay, w), mm in copper.items()
                                   if lay == row["layer"] and abs(w - row["width_mm"]) <= 0.002),
                               3)})
    out = {"target_ohm": ohms, "gap_mm": gap_mm,
           "source": "build" if geometry else "krt" if plan else "none",
           "model": BUILD_MODEL if geometry else KRT_MODEL,
           "read_with": BUILD_MODEL, "tolerance_pct": TOLERANCE_PCT, "layers": rows}
    if geometry:
        out["recorded_in"] = geometry["recorded_in"]
    else:
        out["build_geometry"] = {"used": False, "reason": why_not}
    return out


def record_warnings(record: dict) -> list[str]:
    """One warning when copper was laid outside the tolerance, or when KRT solved
    no width at all."""
    ohms = record["target_ohm"]
    if record["source"] == "none":
        return [(f"impedance: the router solved no trace width for {ohms:g} ohm (its log has "
                 f"no width plan), so the nets are at a plain track width")]
    off = [r for r in record["layers"] if r["routed_mm"] > 0 and (
        r["error_pct"] is None or abs(r["error_pct"]) > record["tolerance_pct"])]
    if not off:
        return []
    said = "; ".join(
        f"{r['width_mm']:g} mm on {r['layer']} reads "
        + (f"{r['reads_ohm']:g} ohm" if r["reads_ohm"] is not None
           else f"nothing ({r['reason']})")
        + (" (held at the track-width floor)" if r["clamped"] else "")
        + (f" (KRT solved {r['solved_mm']:g} mm; a track_width rule of the board may hold this "
           f"width, or the copper was there before the route)" if "solved_mm" in r else "")
        for r in off)
    ruled = all("solved_mm" in r for r in off)
    source = "the board, not from KRT's model" if ruled else record["model"]
    at = f" at a {record['gap_mm']:g} mm gap" if record["gap_mm"] is not None else ""
    why = record.get("build_geometry", {}).get("reason")
    return [(f"impedance: the {ohms:g} ohm target is not met{at} as analyze_impedance reads "
             f"it: {said}. The width is from {source}"
             + (f"; the build's own was not used: {why}" if why else ""))]


def stamp_impedance(result: dict, routed: Path | str, ohms: float | None,
                    patterns: list[str] | None, *, geometry: dict | None, why_not: str,
                    stats: dict, differential: bool) -> None:
    """Put :func:`impedance_record` and its warnings on ``result``, in place. No
    ``impedance_ohms`` ⇒ nothing. A board that cannot be read back is said so."""
    if ohms is None:
        return
    gap = (stats.get("probe_geometry") or {}).get("gap") if differential else None
    try:
        record = impedance_record(routed, float(ohms), patterns, geometry=geometry,
                                  why_not=why_not, plan=stats.get("impedance_plan") or [],
                                  gap_mm=gap)
        warnings = record_warnings(record)
    except (OSError, ValueError) as exc:
        record = {"target_ohm": ohms, "source": "build" if geometry else "krt",
                  "checked": False, "reason": f"{type(exc).__name__}: {exc}"}
        warnings = [f"impedance: the routed widths were not checked ({record['reason']})"]
    result["impedance_model"] = record
    if warnings:
        result["warnings"] = [*(result.get("warnings") or []), *warnings]

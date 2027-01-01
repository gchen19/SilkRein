"""Length / delay matching measured off a routed board (SR-3299, epic SR-3084).

Moved down from :mod:`silkrein.analysis.analysis.impedance`, which still
re-exports every name, so the router (:mod:`silkrein.route.autorouter.length_match`)
can grade its own matching without importing the analysis package. Everything
here reads the board through core: the parser (:mod:`.pdn_parse`), the stackup
(:mod:`.board_stackup`) and the line models (:mod:`.tline`).

``analyze_impedance`` shares the routed-geometry helpers below with
:func:`analyze_length_match`; they live here so both use one copy.
"""
from __future__ import annotations

import math
from pathlib import Path

from ..diff_pair_names import find_diff_pairs, half_pairs, no_pair_reason, unsure_reason
from ..inputs import COPPER_UM, InputError, number
from .board_stackup import resolve_board_stackup
from .mask_material import mask_warning_keys, mask_warning_messages
from .mask_openings import BASIS_MIXED, mask_coverage, open_length_mm, section_keys
from .net_lookup import by_board_net, net_not_found, resolve_net, roll_up
from .net_route_path import net_route_path
from .pad_ties import tie_keys, tie_notes, tie_rule
from .pdn_parse import _parse_pcb
from .tline import (
    BASIS_BARE,
    BASIS_MASKED,
    OutsideModelRange,
    _z0_for,
    delay_reading,
    layer_geometry,
    microstrip_eps_eff,
    propagation_delay_ps_per_mm,
)


def _net_geometry(tracks, net_id: int) -> dict | None:
    """Dominant routed layer + width + total length for a net's tracks."""
    by_layer: dict[str, float] = {}
    by_lw: dict[tuple[str, float], float] = {}
    total = 0.0
    for tr in tracks:
        if tr.net_id != net_id or tr.width_mm <= 0:
            continue
        length = math.hypot(tr.end[0] - tr.start[0], tr.end[1] - tr.start[1])
        by_layer[tr.layer] = by_layer.get(tr.layer, 0.0) + length
        key = (tr.layer, round(tr.width_mm, 4))
        by_lw[key] = by_lw.get(key, 0.0) + length
        total += length
    if not by_layer:
        return None
    dom_layer = max(by_layer, key=by_layer.get)
    widths = {w: L for (ly, w), L in by_lw.items() if ly == dom_layer}
    return {
        "dominant_layer": dom_layer,
        "dominant_width_mm": max(widths, key=widths.get),
        "total_length_mm": total,
        "layer_count": len(by_layer),
    }


def _analysis_stackup(pcb_path, height_mm, eps_r, thickness_mm=None,
                      ) -> tuple[list, dict, list[str]]:
    """``(stackup, provenance, warnings)`` the impedance solves run on (SR-2554).

    A board stackup wins. A board without one used to be unresolvable unless
    the caller passed a height + εr; it now reads the emitter's default stack
    through :func:`~kicad_mcp.analysis.board_stackup.resolve_board_stackup`,
    marked ``stackup_source: "assumed_default"`` with a warning. An explicit
    ``height_mm`` + ``eps_r`` still overrides that assumption
    (``stackup_source: "argument"``) — never a declared stackup: one that differs from
    it is refused, not dropped (:func:`_refuse_overruled`).
    """
    check_geometry(height_mm, eps_r, thickness_mm)
    stack = resolve_board_stackup(pcb_path)
    _refuse_overruled(stack, height_mm, eps_r, thickness_mm)
    if not stack.assumed:
        # SR-3151: a mask material that lost its second thickness is said here,
        # for every reader that solves on this stack
        return list(stack.layers), stack.provenance(), mask_warning_messages(stack.layers)
    if height_mm is not None and eps_r is not None:
        return [], {"stackup_source": "argument"}, []
    return list(stack.layers), stack.provenance(), [stack.note]


def check_net_figures(what: str, given: dict | None, unit: str) -> None:
    """``{net: figure}`` with every figure above 0."""
    for net, value in (given or {}).items():
        number(value, f"{what}[{net!r}]", above=0, unit=unit)


def check_geometry(height_mm, eps_r, thickness_mm) -> None:
    """The caller's substrate, before the board is read (#845)."""
    for what, value, lo, hi, unit in (
            ("dielectric_height_mm", height_mm, 0.005, 10, "mm"),
            ("dielectric_eps_r", eps_r, 1, 100, ""),
            ("copper_thickness_mm", thickness_mm, COPPER_UM[0] / 1e3, COPPER_UM[1] / 1e3, "mm")):
        if value is not None:
            number(value, what, lo, hi, unit=unit)


def _check_limits(tolerance_mm, tolerance_ps, coplanar_gaps) -> None:
    for what, tolerance in (("tolerance_mm", tolerance_mm), ("tolerance_ps", tolerance_ps)):
        if tolerance is not None:
            number(tolerance, what, 0, unit=what[-2:])
    check_net_figures("coplanar_gaps", coplanar_gaps, "mm")


def _refuse_overruled(stack, height_mm, eps_r, thickness_mm) -> None:
    """A substrate argument the solve would ignore is refused with what the board says
    (#845): a declared stackup wins, so "what if the core were 1.5 mm" got the old answer.
    One that repeats the board's own figure is fine."""
    given = {"dielectric_height_mm": height_mm, "dielectric_eps_r": eps_r,
             "copper_thickness_mm": thickness_mm}
    given = {k: v for k, v in given.items() if v is not None}
    if stack.assumed:
        if given and (height_mm is None or eps_r is None):
            msg = (f"{', '.join(given)} alone was not used: the board declares no stackup, so "
                   "give both dielectric_height_mm and dielectric_eps_r")
            raise InputError(msg)
        return
    layers = {n: g for n in stack.copper_layers if (g := layer_geometry(stack.layers, n))}
    if len(layers) < len(stack.copper_layers) and None not in (height_mm, eps_r):
        return                      # a layer the stackup leaves out is solved on these
    for what, value in given.items():
        key = what.removeprefix("dielectric_")
        own = {n: g[key] for n, g in layers.items() if g.get(key) is not None}
        if not any(abs(v - value) <= 0.01 * v for v in own.values()):
            unit = " mm" if what.endswith("_mm") else ""
            says = ", ".join(f"{v:g}{unit} on {n}" for n, v in own.items()) or "none"
            msg = (f"{what} = {value:g} was not used: the board's own stackup gives {says}. "
                   "Edit the stackup, or leave the argument out")
            raise InputError(msg)


def _resolve_geometry(stackup, dom_layer, *, height_mm, eps_r, thickness_mm):
    """Stackup geometry for ``dom_layer``, or microstrip from explicit
    overrides when the stackup can't resolve it (e.g. a board with no
    ``(stackup)`` block). Returns geometry dict or ``None``."""
    geo = layer_geometry(stackup, dom_layer) if stackup else None
    if geo is not None:
        return geo
    if height_mm is not None and eps_r is not None:
        return {"kind": "microstrip", "height_mm": height_mm, "eps_r": eps_r,
                "copper_thickness_mm": thickness_mm or 0.035}
    return None


def _delay_summary(stackup: list) -> dict:
    """``solder_mask`` and ``delay_basis`` with the sentence that says which
    delay is the line's (SR-3147), for a report that carries no impedance."""
    masks = {ly.name: ly.mask.to_dict() for ly in stackup
             if ly.kind == "copper" and ly.mask is not None}
    if not masks:
        return {"solder_mask": None, "delay_basis": BASIS_BARE,
                "delay_basis_note": (
                    "the stackup declares no solder mask (a thickness AND an "
                    "epsilon_r on F.Mask / B.Mask): every delay is bare copper, "
                    "which reads 1-12 % short of a masked outer-layer line")}
    return {"solder_mask": masks, **mask_warning_keys(stackup),
            "delay_basis": BASIS_MASKED,
            "delay_basis_note": (
                f"the stackup declares a solder mask on {' and '.join(masks)}: "
                f"on those layers delay_masked_ps is the line's delay, the "
                f"figure skew_ps / matched are taken on (skew_bare_ps is the "
                f"same spread on delay_ps, the bare-copper figure). A leg "
                f"under a solder-mask opening carries mask_open_length_mm and "
                f"delay_line_ps — that length at the bare delay, the rest at "
                f"the masked one — and the skew is taken on it. Inner layers "
                f"are not affected")}


def _delay_keys(geo: dict, width_mm: float, eps_eff: float, length_mm: float,
                coplanar_gap_mm: float | None = None, open_mm: float = 0.0) -> dict:
    """The delay keys of one trace beside its bare ``delay_ps`` (SR-3147):
    ``delay_basis`` on an outer layer and, under a declared mask,
    ``eps_eff_masked``, ``delay_masked_ps_per_mm`` and ``delay_masked_ps``.
    ``{}`` on an inner layer.

    ``open_mm`` of the length under a solder-mask opening (SR-3150) adds
    ``delay_line_ps`` — that length at the bare-copper delay plus the rest at
    the masked one, a sum over the two sections — and moves ``delay_basis`` to
    ``"bare_copper"`` (all of it open) or ``"mixed"``. ``delay_masked_ps``
    stays the whole length under the mask."""
    reading = delay_reading(geo, width_mm, eps_eff, coplanar_gap_mm)
    out = {k: reading[k] for k in ("delay_basis",) if k in reading}
    if "eps_eff_masked" in reading:
        per_mm = propagation_delay_ps_per_mm(reading["eps_eff_masked"])
        out.update(eps_eff_masked=round(reading["eps_eff_masked"], 3),
                   delay_masked_ps_per_mm=round(per_mm, 4),
                   delay_masked_ps=round(length_mm * per_mm, 2))
        if open_mm > 0:
            rest = max(length_mm - open_mm, 0.0)
            out["delay_basis"] = BASIS_MIXED if rest > 1e-3 else BASIS_BARE
            out["delay_line_ps"] = round(
                open_mm * propagation_delay_ps_per_mm(eps_eff) + rest * per_mm, 2)
    return out


def _leg_delay_keys(geo: dict, geom: dict, eps_eff: float, coverage, net_id: int,
                    coplanar_gap_mm: float | None = None) -> tuple[dict, dict]:
    """``(the delay keys, the mask-opening keys)`` of one leg: its
    :func:`_delay_keys`, re-read with the length under a solder-mask opening
    at the bare delay when the board has one over it (SR-3150)."""
    width, length = geom["dominant_width_mm"], geom["total_length_mm"]
    keys = _delay_keys(geo, width, eps_eff, length, coplanar_gap_mm)
    if coverage is None or "delay_masked_ps" not in keys:
        return keys, {}
    cov = coverage.net(net_id)
    return (_delay_keys(geo, width, eps_eff, length, coplanar_gap_mm, open_length_mm(cov)),
            section_keys(cov))


def _line_delay_ps(row: dict) -> float:
    """The LINE's delay of a report row: the masked figure where there is one,
    and the sum over its sections where it runs under a mask opening (SR-3150)."""
    return row.get("delay_line_ps", row.get("delay_masked_ps", row["delay_ps"]))


def _pin_delay_setup(pin_delay_ps, name_to_id, not_checked: list,
                     warnings: list) -> dict:
    """Resolve and validate a net -> package pin delay map (Allegro Pin Delay)."""
    pins, unknown = by_board_net("pin_delay_ps", pin_delay_ps, name_to_id)
    not_checked += unknown
    warnings += [n["why"] for n in unknown]
    for n, v in list(pins.items()):
        if (isinstance(v, bool) or not isinstance(v, (int, float))
                or not math.isfinite(float(v)) or float(v) < 0):
            pins[n] = 0.0
            why = f"pin_delay_ps of {n!r} must be a non-negative finite number"
            not_checked.append({"group": None, "net": n, "why": why})
            warnings.append(why)
    return pins


def _with_pin_delay(leg: dict, pin: float) -> None:
    """Add a leg's package pin delay to every delay basis before skew."""
    for k in ("delay_masked_ps", "delay_line_ps"):
        if k in leg:
            leg[k] = round(leg[k] + pin, 2)
    leg["delay_ps"] = round(leg["delay_ps"] + pin, 2)
    if pin:
        leg["pin_delay_ps"] = round(pin, 2)


def _measure_leg(net: str, board_net: str, geom: dict, *, name_to_id: dict,
                 stackup: dict, coverage, gaps: dict, pins: dict,
                 dielectric_height_mm, dielectric_eps_r,
                 copper_thickness_mm) -> tuple[dict, bool, list[str]]:
    """One group leg's length, per-layer delay and pin delay."""
    notes = _path_notes(net, geom["path"])
    nid = name_to_id[board_net]
    geo = _resolve_geometry(
        stackup, geom["dominant_layer"], height_mm=dielectric_height_mm,
        eps_r=dielectric_eps_r, thickness_mm=copper_thickness_mm,
    )
    gap_used = False
    masked: dict = {}
    sect: dict = {}
    if geo is not None:
        gap = gaps.get(board_net) if geo["kind"] == "microstrip" else None
        if gap:
            gap_used = True
        eps_eff = _leg_eps_eff(geo, geom["dominant_width_mm"], gap)
        masked, sect = _leg_delay_keys(geo, geom, eps_eff, coverage, nid, gap)
    else:
        eps_eff = dielectric_eps_r or 4.5  # fall back to FR4-ish
    delay = geom["total_length_mm"] * propagation_delay_ps_per_mm(eps_eff)
    leg = {
        "net": net,
        "length_mm": round(geom["total_length_mm"], 3),
        **_via_keys(geom["path"]),
        **tie_keys(geom["path"].ties, propagation_delay_ps_per_mm(eps_eff)),
        "delay_ps": round(delay, 2),
        **{k: v for k, v in masked.items()
           if k in ("delay_basis", "delay_masked_ps", "delay_line_ps")},
        **sect,
    }
    _with_pin_delay(leg, float(pins.get(board_net, 0.0)))
    return leg, gap_used, notes


def _skew_keys(rows: list[dict]) -> dict:
    """``skew_ps`` across report rows, on each line's own delay (SR-3147); where
    any of them is under a declared mask, ``delay_basis`` and ``skew_bare_ps``
    (the spread of the bare-copper ``delay_ps``) ride beside it."""
    line = [_line_delay_ps(r) for r in rows]
    out = {"skew_ps": round(max(line) - min(line), 2)}
    if any("delay_basis" in r for r in rows):
        masked = any(r.get("delay_basis") in (BASIS_MASKED, BASIS_MIXED) for r in rows)
        out["delay_basis"] = BASIS_MASKED if masked else BASIS_BARE
        if masked:
            bare = [r["delay_ps"] for r in rows]
            out["skew_bare_ps"] = round(max(bare) - min(bare), 2)
    return out


def _fallback_eps_eff(geo: dict, width_mm: float) -> float:
    """εeff for the DELAY of a trace whose impedance was refused: the delay
    form has no such range, and a length match must still be reportable."""
    if geo["kind"] == "microstrip":
        return microstrip_eps_eff(width_mm, geo["height_mm"], geo["eps_r"],
                                  geo["copper_thickness_mm"])
    return geo["eps_r"]


def _leg_eps_eff(geo: dict, width_mm: float, gap_mm: float | None) -> float:
    """εeff of a leg: its impedance model's, or the fallback outside its range."""
    try:
        return _z0_for(geo, width_mm, gap_mm)[1]
    except OutsideModelRange:
        return _fallback_eps_eff(geo, width_mm)


def _group_verdict(spread_mm: float, skew_ps: float, tolerance_mm: float | None,
                   tolerance_ps: float | None, *, complete: bool) -> bool | None:
    """A group's ``matched``: ``None`` with no tolerance to judge it by, or
    when the legs measured match but the group is not ``complete`` (#636)."""
    held = [value <= tol for value, tol in ((spread_mm, tolerance_mm),
                                            (skew_ps, tolerance_ps)) if tol is not None]
    return roll_up(held, complete=complete)


def _path_geometry(pcb: dict, net_id: int, stackup) -> tuple[dict | None, str]:
    """``(geometry, "")`` of one leg over its pad-to-pad route (#688): the keys of
    :func:`_net_geometry` with ``total_length_mm`` the route's, via barrels
    included; or ``(None, why it has no single route)``."""
    path = net_route_path(pcb, net_id, stackup)
    if isinstance(path, str):
        return None, path
    geom = _net_geometry(path.tracks, net_id)
    return {**geom, "total_length_mm": path.length_mm, "path": path}, ""


def _path_notes(net: str, path) -> list[str]:
    """What a reader of the leg's length has to know about how it was taken."""
    notes = []
    if not path.pads:
        notes.append(f"net {net!r} has no pad on the board: its length is taken between "
                     f"the two ends of its track")
    if path.pads_between:
        notes.append(f"net {net!r} is measured from {path.pads[0]} to {path.pads[1]}, through "
                     f"{', '.join(path.pads_between)}")
    notes += tie_notes(net, path.ties)
    if path.loose_mm > 1e-3:
        notes.append(f"net {net!r}: {path.loose_mm:.3f} mm of its tracks is joined to "
                     f"neither pad and is not in its length")
    return notes


def _no_tolerance(groups_report: list[dict], *tolerances: float | None) -> list[dict]:
    """The ``not_checked`` entry of a report whose spreads nothing was held to."""
    if not groups_report or any(t is not None for t in tolerances):
        return []
    return [{"group": None, "why": (
        "no tolerance_mm or tolerance_ps given: the spread is reported, not judged")}]


def _not_paired(net_names) -> tuple[list[dict], list[str]]:
    """``(not_checked rows, warnings)`` of a board on which other pairs were found (#982).

    A lone half (``CANH``) names a pair that nobody compared: a row each, which keeps
    ``all_matched`` from being ``True``. ``SPK+`` / ``SPK-`` is as often no signal pair at
    all: a warning, and the verdict stands."""
    alone = [{"group": None, "net": net, "why": (
        f"net {net!r} looks like one half of a differential pair, and no single net has the name "
        "of its other half: that pair was not checked. Name both nets in groups")}
        for net in half_pairs(net_names)]
    unsure = unsure_reason(net_names)
    return alone, [*(row["why"] for row in alone),
                   *([f"{unsure}. Name them in groups to compare them"] if unsure else [])]


def _asked_groups(groups, net_names) -> tuple[dict, list[dict], list[str]]:
    """``(groups by name, not_checked rows, warnings)``: the caller's groups, else the pairs
    the net names give. With no pair at all, ``no_pair_reason`` says what was seen."""
    if groups is None:
        groups = {f"{p}/{n}": [p, n] for p, n in find_diff_pairs(net_names)}
        return (groups, *(_not_paired(net_names) if groups else ([], [])))
    if isinstance(groups, list):
        groups = {f"group{i}": g for i, g in enumerate(groups)}
    return groups, [], []


def _via_keys(path) -> dict:
    """The via keys of a leg that uses one; ``length_mm`` includes the barrels."""
    return {"via_count": path.via_count,
            "via_length_mm": round(path.via_length_mm, 3)} if path.via_count else {}


def _group_members(group_name: str, members: list[str], pcb: dict, stackup
                   ) -> tuple[list[tuple[str, str, dict]], list[dict]]:
    """``([(name as asked, board net, routed geometry)], [{group, net, why} of each
    other member])`` of one group. A net named twice is measured once: it always
    matches itself (#636)."""
    name_to_id = {name: nid for nid, name in pcb["net_names"].items()}
    found: list[tuple[str, str, dict]] = []
    missing: list[dict] = []
    asked: dict[str, str] = {}
    for net in members:
        board_net = resolve_net(net, name_to_id)
        if board_net is None:
            why = net_not_found(net, name_to_id)
        elif board_net in asked:
            why = f"{asked[board_net]!r} and {net!r} are one net"
        else:
            asked[board_net] = net
            geom, reason = _path_geometry(pcb, name_to_id[board_net], stackup)
            if geom is not None:
                found.append((net, board_net, geom))
                continue
            why = (f"net {net!r} unrouted" if reason == "unrouted"
                   else f"net {net!r} has no measured length: {reason}")
        missing.append({"group": group_name, "net": net, "why": f"group {group_name!r}: {why}"})
    return found, missing


def analyze_length_match(
    pcb_path: Path | str,
    groups: dict | None = None,
    *,
    tolerance_mm: float | None = None,
    tolerance_ps: float | None = None,
    dielectric_height_mm: float | None = None,
    dielectric_eps_r: float | None = None,
    copper_thickness_mm: float | None = None,
    coplanar_gaps: dict[str, float] | None = None,
    pin_delay_ps: dict | None = None,
) -> dict:
    """Length / propagation-delay matching across net groups.

    ``groups`` maps a group name → list of net names (a diff pair, a parallel
    bus). When omitted, diff pairs are auto-derived from polarity-token names, and what
    those names leave open is said (#982): a net that names itself one half of a pair
    (``CANH``, ``USB_DP``) while no net is the other half is in ``not_checked``, so
    ``all_matched`` is not ``True``; ``SPK+`` / ``SPK-``, which may be no signal pair, is a
    warning only. With ``groups`` given, those are all that is asked.
    A leg's ``length_mm`` is its route from pad to pad (:mod:`.net_route_path`,
    #688), not the sum of the net's copper. Via barrels are in it, at the delay
    of the leg's dominant layer; a leg that uses one also carries ``via_count``
    and ``via_length_mm``. Pads of one part tied by a few mm of copper at an end of
    the route (USB-C A6/B6) are one end (:mod:`.pad_ties`, #833): the leg lists them
    in ``merged_pads`` and the report states the limit in ``pad_tie_rule``. The
    length is converted to delay via its own layer's εeff, so
    the reported skew is electrical, not just geometric. A group passes when its
    length spread ≤ ``tolerance_mm`` (if given) and its time skew ≤
    ``tolerance_ps`` (if given); with neither, the spread is reported without a
    verdict and ``not_checked`` says so.

    ``coplanar_gaps`` (SR-3304) maps a net name to its coplanar slot in mm, as
    in ``analyze_impedance``: that leg's delay is the grounded-coplanar
    line's (under the mask, where the stackup declares one) instead of a
    microstrip's of the same width.

    ``pin_delay_ps`` maps a net name to the package/pin delay in ps (driver and
    receiver pin delays summed, as in Allegro's Pin Delay / Relative
    Propagation Delay). It is added to every delay basis of that leg before the
    group's skew is computed, so a net whose package is slower can be
    compensated by a shorter board trace. A key that is not a measured net is
    reported in ``warnings``, never applied silently.

    A net name finds its net with or without the leading ``/``. A member not on
    the board, unrouted, named twice, open, branched or poured, and a group with
    fewer than two measured nets, are listed in ``not_checked`` (``{group, why}``,
    plus the ``net`` when it is one member, #636): such a group is never
    ``matched: True``, and ``all_matched`` is ``None`` unless a group fails.

    Returns ``{ok, groups: [...], all_matched, not_checked, worst, warnings}``.
    """
    _check_limits(tolerance_mm, tolerance_ps, coplanar_gaps)
    pcb = _parse_pcb(pcb_path)
    tracks, net_names = pcb["tracks"], pcb["net_names"]
    name_to_id = {name: nid for nid, name in net_names.items()}
    stackup, stack_prov, warnings = _analysis_stackup(
        pcb_path, dielectric_height_mm, dielectric_eps_r, copper_thickness_mm)

    groups, alone, said = _asked_groups(groups, name_to_id)
    warnings += said
    groups_report: list[dict] = []
    not_checked: list[dict] = alone if groups else [
        {"group": None, "why": no_pair_reason(
            name_to_id, "no group given and no differential pair recognised")}]
    gaps, unknown = by_board_net("coplanar_gaps", coplanar_gaps, name_to_id)
    not_checked += unknown
    warnings += [n["why"] for n in unknown]
    gaps_used: set[str] = set()
    pins = _pin_delay_setup(pin_delay_ps, name_to_id, not_checked, warnings)
    pins_used: set[str] = set()
    coverage = mask_coverage(pcb_path, tracks, stackup, net_names)

    for group_name, members in groups.items():
        legs: list[dict] = []
        measured, missing = _group_members(group_name, members, pcb, stackup)
        for net, board_net, geom in measured:
            leg, gap_used, notes = _measure_leg(
                net, board_net, geom, name_to_id=name_to_id, stackup=stackup,
                coverage=coverage, gaps=gaps, pins=pins,
                dielectric_height_mm=dielectric_height_mm,
                dielectric_eps_r=dielectric_eps_r,
                copper_thickness_mm=copper_thickness_mm)
            warnings += notes
            if gap_used:
                gaps_used.add(board_net)
            if board_net in pins:
                pins_used.add(board_net)
            legs.append(leg)
        if len(legs) < 2 and not missing:
            missing.append({"group": group_name,
                            "why": f"group {group_name!r}: fewer than two nets to compare"})
        not_checked += missing
        warnings += [m["why"] for m in missing]
        if len(legs) < 2:
            continue
        lengths = [l["length_mm"] for l in legs]
        spread_mm = round(max(lengths) - min(lengths), 3)
        skew = _skew_keys(legs)       # on each line's own delay (SR-3147)
        skew_ps = skew.pop("skew_ps")
        groups_report.append({
            "group": group_name,
            "legs": legs,
            "length_spread_mm": spread_mm,
            "skew_ps": skew_ps,
            **skew,
            "matched": _group_verdict(spread_mm, skew_ps, tolerance_mm,
                                      tolerance_ps, complete=not missing),
        })

    warnings += [f"coplanar_gaps: the gap of net {n!r} was not used: no group measured "
                 f"it as an outer-layer line" for n in gaps if n not in gaps_used]
    warnings += [f"pin_delay_ps: the delay of net {n!r} was not used: no group "
                 f"measured it" for n in pins if n not in pins_used]
    unjudged = _no_tolerance(groups_report, tolerance_mm, tolerance_ps)
    not_checked += unjudged
    warnings += [n["why"] for n in unjudged]
    worst = max(groups_report, key=lambda g: g["skew_ps"], default=None)
    return {
        "ok": True,
        "pcb": str(pcb_path),
        **_delay_summary(stackup),
        **({} if coverage is None else {"mask_openings": coverage.summary(list(dict.fromkeys(
            leg["net"] for g in groups_report for leg in g["legs"]
            if "mask_coverage" in leg)))}),
        **stack_prov,
        **tie_rule(groups_report),
        "groups": groups_report,
        "all_matched": roll_up((g["matched"] for g in groups_report),
                               complete=not not_checked),
        "not_checked": not_checked,
        "worst": {
            "group": worst["group"], "length_spread_mm": worst["length_spread_mm"],
            "skew_ps": worst["skew_ps"],
        } if worst else None,
        "warnings": warnings,
    }

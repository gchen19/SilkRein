"""SR-3112 — ``recommend_stackup``: rank a fab's published stackups for a spec.

Nothing decided the stackup: ``board.layers`` defaulted to 2 and the laminate
to the profile's default. This reads a circuit spec and holds every stackup
the fab publishes (``fab_stackup_catalog``, across the fab's layer counts)
against what the spec asks of a board. It is read-only and returns a ranked
list with the reason for every rank, never one answer.

Every check is somebody else's arithmetic, run once per candidate:

* ``escape`` — the signal layers an area array needs, from
  ``report_bga_escape``'s spec-side estimate (``describe_placement_context``)
  on a board of the candidate's layer count and plane assignment;
* ``impedance`` — each single-ended ``board.impedance_targets`` entry through
  the SR-3048 width solve on the candidate held as published, and each
  differential entry through the SR-2555 width / gap solve
  (:mod:`.diff_pair_held`, whose ``rule`` says how the two unknowns are
  chosen). A refusal (``below_width_floor``, ``below_gap_floor``,
  ``outside_model_range``, ``no_geometry`` …) is the candidate's reason, not
  an error. The solve has a width floor and no ceiling, so a solved
  single-ended width is also held against :func:`_width_ceiling` here and
  refused as ``above_practical_width`` when it is wider than anything the
  net could use (#164: 50 ohm on the 1.6 mm 2-layer stackup is 2.8 mm);
* ``impedance_control`` — whether the candidate's fab profile tests impedance;
* ``planes`` — ``assign_planes`` for the layer count (reported, not judged);
* ``copper`` — the trace width the highest declared ``current_a`` needs on the
  candidate's copper (``pdn_ampacity.trace_min_width_mm``);
* ``antenna_substrate`` — a footprint's declared reference substrate (SR-745)
  against the candidate's board thickness, dielectric and permittivity;
* ``cost_delta`` — ``estimate_process_cost_delta``'s model, against the spec's
  own board.

An input the spec does not carry is listed under ``not_derived`` with what
would supply it; nothing is assumed in its place. ``not_evaluated`` is kept
for callers that read it and has been empty since differential targets are
solved (SR-2555). A differential target costs each candidate at most one pair
width solve (about 2 s on a loaded box, SR-3148); candidates that share an outer
layer share the result.
"""
from __future__ import annotations

from typing import Any

#: Checks that decide whether the board can be built as specified.
HARD_CHECKS = ("escape", "impedance")
#: Checks that order candidates which pass the hard ones equally.
SOFT_CHECKS = ("impedance_control", "antenna_substrate")
RANKING_RULE = (
    "candidates are sorted by: (1) fewest hard checks not met (escape, "
    "impedance); (2) fewest soft checks not met (impedance_control, "
    "antenna_substrate); (3) fewest copper layers; (4) the stackup the fab "
    "builds for an order that names none before one that must be selected at "
    "order time; (5) the fab profile's own listing order. Planes, copper and "
    "cost are reported and do not change the order: the plane assignment "
    "follows the layer count, and every published entry of a layer count has "
    "the same copper weights and the same modelled price")
_STACK_KEYS = ("stackup", "fab_stackup", "target_thickness_mm", "copper_weight_oz",
               "inner_copper_weight_oz", "impedance_solve", "stackup_source")
_OZ_M = 35e-6
#: #164 — the widest a solved single-ended trace may be when the spec does not
#: say what the net lands on: this fraction of the board's short side …
WIDTH_CEILING_BOARD_FRACTION = 0.05
#: … and this, when the spec fixes no outline either.
WIDTH_CEILING_DEFAULT_MM = 1.5


def _check(status: str, detail: str, **extra) -> dict:
    return {"status": status, "detail": detail, **extra}


def _pool(profile_key: str) -> tuple[list[tuple[str, Any]], list[str]]:
    """``[(profile key, catalog entry)]`` for every stackup the fab of
    ``profile_key`` publishes, in profile then listing order, and the fab ids."""
    from silkrein.core.authoring.board_spec_fabs import FAB_PROFILES
    from silkrein.core.authoring.fab_stackup_catalog import load_catalog
    catalog = load_catalog()
    own = FAB_PROFILES[profile_key]
    fabs = sorted({catalog[n].fab for g in own.offered_stackups.values() for n in g})
    out, seen = [], set()
    for key, prof in FAB_PROFILES.items():
        for count in sorted(prof.offered_stackups):
            for name in prof.offered_stackups[count]:
                if catalog[name].fab in fabs and name not in seen:
                    seen.add(name)
                    out.append((key, catalog[name]))
    return out, fabs


def _board_raw(spec: dict, profile_key: str, layers: int, **extra) -> dict:
    raw = {k: v for k, v in (spec.get("board") or {}).items() if k not in _STACK_KEYS}
    return {**raw, "layers": layers, "fab_profile": profile_key, **extra}


# --- what the spec asks for ---------------------------------------------------

def _targets(spec: dict) -> tuple[list[dict], list[dict]]:
    """``(single-ended, differential)`` impedance targets, as the spec wrote them."""
    from silkrein.core.authoring.diff_pair_impedance import is_differential_target
    from silkrein.core.authoring.net_constraints import board_with_net_targets
    raw = board_with_net_targets(                 # #702: the nets' own impedance_ohm too
        {**(spec.get("board") or {}), "controlled_impedance": True},
        [n for n in spec.get("nets") or () if isinstance(n, dict)]).get("impedance_targets") or []
    single = [dict(t) for t in raw if isinstance(t, dict) and not is_differential_target(t)]
    diff = [dict(t) for t in raw if is_differential_target(t)]
    return single, diff


def _highest_current(spec: dict) -> dict | None:
    rows = []
    for net in spec.get("nets") or []:
        try:
            amps = float(net.get("current_a"))
        except (TypeError, ValueError, AttributeError):
            continue
        if amps > 0:
            rows.append((amps, str(net.get("name"))))
    if not rows:
        return None
    amps, name = max(rows, key=lambda r: (r[0], r[1]))
    return {"net": name, "current_a": amps, "declared_nets": len(rows),
            "source": "nets[].current_a"}


def _antennas(spec: dict) -> list[dict]:
    """Parts whose footprint has a reference substrate in the SR-745 seed table."""
    from silkrein.analysis.analysis.antenna_substrate import lookup_seed
    out, seen = [], set()
    for part in spec.get("parts") or []:
        ref, fp = str(part.get("ref")), str(part.get("footprint") or "")
        if ref in seen or not fp:
            continue
        sub = lookup_seed(fp)
        if sub is not None:
            seen.add(ref)
            out.append({"ref": ref, "footprint": fp, "declared": sub})
    return out


# --- one check per candidate --------------------------------------------------

class _Contexts:
    """``describe_placement_context`` per (profile, layers, power plane) — every
    published entry of a layer count shares one."""

    def __init__(self, spec: dict):
        self.spec, self._got = spec, {}

    def get(self, profile_key: str, layers: int, want_power: bool) -> dict:
        key = (profile_key, layers, want_power)
        if key not in self._got:
            from silkrein.layout.authoring.pcb.placement_context import describe_placement_context
            trial = {**self.spec, "board": _board_raw(self.spec, profile_key, layers)}
            try:
                self._got[key] = describe_placement_context(
                    trial, pour_power_planes=want_power)
            except Exception as exc:      # a candidate that cannot be read is a reason
                self._got[key] = {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}
        return self._got[key]


def _escape_check(ctx: dict) -> dict:
    if not ctx.get("ok"):
        return _check("not_derived", f"the spec could not be read on this candidate: "
                                     f"{ctx.get('reason')}")
    parts = (ctx.get("bga_escape") or {}).get("parts") or []
    if not parts:
        return _check("not_applicable", "the spec has no area-array part")
    rows, bad = [], []
    for p in parts:
        lay = p["layers"]
        need = lay["signal_layers_needed"]
        row = {"ref": p["ref"], "footprint": p["footprint"], "pitch_mm": p["pitch_mm"],
               "verdict": p["verdict"], "signal_layers_needed": need,
               "signal_layers_available": lay["signal_layers_available"],
               "fits": lay["fits"], "estimate": lay["estimate"]}
        if lay.get("reason"):
            row["reason"] = lay["reason"]
        rows.append(row)
        if p["verdict"] == "blocked":
            bad.append(f"{p['ref']} ({p['pitch_mm']:g} mm pitch): {len(p['blocked'])} "
                       f"ball(s) have no via that fits at this profile's rules")
        elif lay["fits"] is not True:
            why = lay.get("reason") or (
                f"needs {need} signal layer(s), the candidate has "
                f"{lay['signal_layers_available']}")
            bad.append(f"{p['ref']} ({p['pitch_mm']:g} mm pitch): {why}")
    if bad:
        return _check("not_met", "; ".join(bad), parts=rows)
    text = "; ".join(
        f"{r['ref']} ({r['pitch_mm']:g} mm pitch) needs {r['signal_layers_needed']} signal "
        f"layer(s) of {r['signal_layers_available']}"
        + (" with via-in-pad (an extra process: see report_bga_escape)"
           if r["verdict"] == "needs_via_in_pad" else "")
        for r in rows)
    return _check("met", text, parts=rows)


# ``solved_for`` … (SR-3120): which figure ``achieved_z0_ohm`` is on an outer
# layer — under the mask the candidate's fab publishes, or bare copper.
_TARGET_KEYS = ("net", "z0_ohm", "layer", "kind", "status", "feasible", "width_mm",
                "achieved_z0_ohm", "solved_for", "achieved_bare_ohm",
                "achieved_masked_ohm", "mask", "error_pct", "required_width_mm",
                "width_floor_mm", "z0_at_floor_ohm", "reason")


def _net_lands(ctx: dict, net: str) -> list[tuple[float, str]]:
    """``[(narrow side mm, "REF.pad")]`` for every pad of ``net`` the spec's
    footprints resolve, from ``describe_placement_context``'s pad tables."""
    out = []
    by_ref = {ref: fp for fp in (ctx.get("footprints") or {}).values()
              for ref in fp.get("refs") or ()}
    for ref, pads in (ctx.get("parts") or {}).items():
        fp = by_ref.get(ref)
        for pad in [n for n, name in pads.items() if name == net] if fp else ():
            sizes = [v[2:4] for k, v in (fp.get("pads") or {}).items()
                     if k.split("#")[0] == str(pad)]
            for row in fp.get("pad_rows") or ():
                lo, _, hi = row["pads"].partition("-")
                if str(pad).isdigit() and int(lo) <= int(pad) <= int(hi):
                    sizes.append(row["size"])
            out.extend((float(min(size)), f"{ref}.{pad}") for size in sizes)
    return out


def _width_ceiling(ctx: dict, net: str) -> tuple[float, str, str]:
    """``(ceiling mm, basis, sentence)`` — the widest usable trace on ``net``.

    Three bases, the first the spec supports:

    * ``widest_pad`` — the spec's parts resolve: the widest land the net
      reaches, each land measured across its narrow side. A trace wider than
      that overhangs every pad it has to connect. The NARROWEST land is not
      the bound: a 0.35 mm line necking into a 0.3 mm QFN land is ordinary
      routing, and holding it to that would refuse every fine-pitch part;
    * ``board_fraction`` — no pad of the net resolves but the board has a
      size: :data:`WIDTH_CEILING_BOARD_FRACTION` of its short side;
    * ``default`` — neither: :data:`WIDTH_CEILING_DEFAULT_MM`.
    """
    lands = _net_lands(ctx, net) if ctx.get("ok") else []
    if lands:
        mm, where = max(lands)
        return mm, "widest_pad", (
            f"the widest pad of {net} ({where}, {mm:g} mm across; narrowest "
            f"{min(lands)[0]:g} mm, {len(lands)} pads)")
    size = (ctx.get("board") or {}).get("size_mm") if ctx.get("ok") else None
    if size:
        mm = round(WIDTH_CEILING_BOARD_FRACTION * min(size), 3)
        return mm, "board_fraction", (
            f"{100 * WIDTH_CEILING_BOARD_FRACTION:g} % of the board's {min(size):g} mm "
            f"short side (no pad of {net} resolves from the spec's parts)")
    return WIDTH_CEILING_DEFAULT_MM, "default", (
        f"the {WIDTH_CEILING_DEFAULT_MM:g} mm default (the spec gives neither the "
        f"pads of {net} nor a board size)")


def _hold_to_ceiling(row: dict, ctx: dict) -> dict:
    """``row`` (a solved single-ended target) refused when wider than its ceiling.

    The refusal has ``below_width_floor``'s shape: ``feasible: False``,
    ``width_mm: None`` and the width the target needs as ``required_width_mm``.
    """
    if not row.get("feasible") or row.get("width_mm") is None:
        return row
    ceiling, basis, text = _width_ceiling(ctx, str(row["net"]))
    row = {**row, "width_ceiling_mm": ceiling, "width_ceiling_source": basis}
    width = row["width_mm"]
    if width <= ceiling + 1e-9:
        return row
    return {**row, "feasible": False, "status": "above_practical_width",
            "width_mm": None, "required_width_mm": width,
            "reason": (f"{row['z0_ohm']:g} ohm on {row['layer']} needs a {width:g} mm "
                       f"trace, wider than {text}")}


#: What a differential row keeps of :func:`.diff_pair_held.solve_pair` (SR-2555).
_PAIR_KEYS = ("status", "feasible", "solved", "width_mm", "gap_mm", "width_source",
              "gap_source", "gap_widened_from_mm", "achieved_ohm", "basis", "error_pct",
              "width_floor_mm", "gap_floor_mm", "required_width_mm", "requested_gap_mm",
              "requested_width_mm", "zdiff_at_floor_ohm", "fits_at_gap_mm", "closest",
              "reason", "model", "width_solves", "evaluations")


def _pair_rows(board, diff: list[dict]) -> list[dict]:
    """One row per differential target, solved on ``board``'s held stackup."""
    from silkrein.core.analysis.tline import layer_geometry
    from silkrein.core.authoring.board_spec_mask import analysis_stack
    from silkrein.core.authoring.diff_pair_held import pair_floors, solve_pair
    from silkrein.core.authoring.diff_pair_impedance import target_zdiff
    stack, floors, rows = analysis_stack(board), pair_floors(board), []
    for t in diff:
        layer = str(t.get("layer") or "F.Cu")
        name = t.get("netclass") or "/".join(str(n) for n in t.get("pair") or ()) or "?"
        got = solve_pair(layer_geometry(stack, layer), target_zdiff(t), floors,
                         gap_mm=t.get("gap_mm"), width_mm=t.get("width_mm"),
                         solve=t.get("solve"), layer=layer)
        rows.append({"target": str(name), "kind": "differential",
                     "zdiff_ohm": got["target_ohm"], "layer": layer,
                     **{k: got[k] for k in _PAIR_KEYS if k in got}})
    return rows


def _pair_text(t: dict) -> str:
    if not t["feasible"]:
        return f"{t['target']}: {t['status']} - {t['reason']}"
    return (f"{t['target']}: {t['zdiff_ohm']:g} ohm differential on {t['layer']} at "
            f"{t['width_mm']:g} mm / {t['gap_mm']:g} mm gap ({t['solved']} solved"
            + (", gap widened to fit the track floor"
               if t.get("gap_source") == "widened" else "")
            + (", under the solder mask)" if t["basis"] == "masked" else ")"))


def _impedance_check(spec: dict, profile_key: str, entry, single: list[dict],
                     diff: list[dict] = (), ctx: dict | None = None) -> dict:
    if not single and not diff:
        return _check("not_applicable", "the spec declares no single-ended impedance target")
    from silkrein.core.authoring.board_spec_parse import parse_board_spec
    from silkrein.core.authoring.impedance_width import solve_impedance_widths
    raw = _board_raw(spec, profile_key, entry.layers, fab_stackup=entry.name,
                     controlled_impedance=True, impedance_solve="width",
                     impedance_targets=single)
    try:
        board = parse_board_spec(raw, validate_fab=False)
        report = solve_impedance_widths(board)
        pairs = _pair_rows(board, list(diff))
    except (ValueError, TypeError, KeyError) as exc:
        return _check("not_derived", f"the width solve could not run on {entry.name}: "
                                     f"{type(exc).__name__}: {exc}")
    targets = []
    for t in report["targets"]:
        row = {k: t[k] for k in _TARGET_KEYS if k in t}
        row["model"] = (t.get("model") or {}).get("name")
        targets.append(_hold_to_ceiling(row, ctx or {}))
    refused = [t for t in targets if not t["feasible"]]
    refused_pairs = [t for t in pairs if not t["feasible"]]
    if refused or refused_pairs:
        detail = "; ".join(
            [f"{t['net']}: {t['status']} - {t['reason']}" for t in refused]
            + [_pair_text(t) for t in refused_pairs])
        status = "not_met"
    else:
        detail = "; ".join(
            [f"{t['net']}: {t['z0_ohm']:g} ohm on {t['layer']} at {t['width_mm']:g} mm"
             + (" under the solder mask" if t.get("solved_for") == "masked" else "")
             for t in targets] + [_pair_text(t) for t in pairs])
        status = "met"
    if not diff:
        return _check(status, detail, targets=targets)
    return _check(status, detail, targets=targets, differential_targets=pairs)


def _control_check(profile_key: str, single: list[dict]) -> dict:
    if not single:
        return _check("not_applicable", "the spec declares no single-ended impedance target")
    from silkrein.core.authoring.board_spec_fabs import get_fab_profile
    if get_fab_profile(profile_key).controlled_impedance:
        return _check("met", f"{profile_key} offers impedance control")
    return _check("not_met", (
        f"{profile_key} does not offer impedance control: a width is computed on the "
        f"published layers and the fab does not test it"))


def _planes_check(layers: int, power_nets: list[str], pours: list[dict]) -> dict:
    from silkrein.core.authoring.board_spec_stackup import assign_planes
    plan = assign_planes(layers, want_power=bool(power_nets) and layers >= 4)
    roles = plan.to_dict()
    inner_gnd = [ly for ly in plan.gnd_layers if ly not in ("F.Cu", "B.Cu")]
    on_plane = sorted({p["net"] for p in pours if set(p["layers"]) & set(plan.power_layers)})
    extra = {"layer_roles": roles, "power_rails": list(power_nets),
             "rails_on_a_plane": on_plane,
             "rails_routed_as_tracks": [n for n in power_nets if n not in on_plane]}
    if not inner_gnd:
        return _check("reported", (
            f"no inner plane: GND is a pour on {', '.join(plan.gnd_layers)}, which is "
            f"also a routing layer, and {len(power_nets)} power rail(s) are tracks"), **extra)
    text = f"GND plane on {', '.join(inner_gnd)}"
    if plan.power_layers:
        text += (f"; power plane on {', '.join(plan.power_layers)}"
                 + (f" ({', '.join(on_plane)})" if on_plane else ""))
    if extra["rails_routed_as_tracks"]:
        text += f"; routed as tracks: {', '.join(extra['rails_routed_as_tracks'])}"
    return _check("reported", text, **extra)


def _copper_check(entry, current: dict | None, rise_c: float) -> dict:
    from silkrein.analysis.analysis.pdn_ampacity import trace_min_width_mm
    weights = {"outer_copper_oz": entry.outer_copper_oz,
               "inner_copper_oz": entry.inner_copper_oz}
    if current is None:
        return _check("not_derived", "no net declares current_a", **weights)
    amps = current["current_a"]
    outer = trace_min_width_mm(amps, copper_thickness_m=entry.outer_copper_oz * _OZ_M,
                               external=True, allowed_temp_rise_c=rise_c)
    widths = {"outer_mm": round(outer, 3), "inner_mm": None}
    text = (f"{current['net']} at {amps:g} A needs a {outer:.3f} mm trace on "
            f"{entry.outer_copper_oz:g} oz outer copper")
    if entry.inner_copper_oz:
        inner = trace_min_width_mm(amps, copper_thickness_m=entry.inner_copper_oz * _OZ_M,
                                   external=False, allowed_temp_rise_c=rise_c)
        widths["inner_mm"] = round(inner, 3)
        text += f", {inner:.3f} mm on {entry.inner_copper_oz:g} oz inner copper"
    text += f" (IPC-2221, {rise_c:g} C rise)"
    return _check("reported", text, **weights, min_trace_width=widths,
                  allowed_temp_rise_c=rise_c, net=current["net"], current_a=amps)


def _substrate_of(entry) -> dict:
    layers = entry.to_layers()
    diel = [ly for ly in layers if ly.kind == "dielectric"]
    copper = sum(ly.thickness_mm for ly in layers if ly.kind == "copper")
    d_total = sum(ly.thickness_mm for ly in diel)
    weighted = [(ly.thickness_mm, ly.epsilon_r) for ly in diel if ly.epsilon_r]
    w_sum = sum(t for t, _ in weighted)
    return {"board_mm": round(d_total + copper, 6), "dielectric_mm": round(d_total, 6),
            "eps_r": round(sum(t * e for t, e in weighted) / w_sum, 4) if w_sum else None}


def _antenna_check(entry, antennas: list[dict]) -> dict:
    if not antennas:
        return _check("not_applicable", "no footprint in the spec declares a reference substrate")
    from silkrein.analysis.analysis.antenna_rules import DEFAULT_SUBSTRATE_TOL_PCT, _axis
    board = _substrate_of(entry)
    rows, failed, compared = [], [], 0
    for a in antennas:
        sub = a["declared"]
        axes = [_axis("board_thickness_mm", sub.board_mm, board["board_mm"],
                      DEFAULT_SUBSTRATE_TOL_PCT, "mm"),
                _axis("dielectric_thickness_mm", sub.dielectric_mm, board["dielectric_mm"],
                      DEFAULT_SUBSTRATE_TOL_PCT, "mm"),
                _axis("eps_r", sub.eps_r, board["eps_r"], DEFAULT_SUBSTRATE_TOL_PCT, "")]
        rows.append({"ref": a["ref"], "footprint": a["footprint"], "source": sub.source,
                     "axes": axes})
        compared += sum(x["status"] != "unverified" for x in axes)
        failed += [f"{a['ref']} {x['axis']}: reference {x['reference']:g}, candidate "
                   f"{x['board']:g} ({x['delta_pct']:+g} %, resonance moves {x['direction']})"
                   for x in axes if x["status"] == "fail"]
    extra = {"antennas": rows, "candidate_substrate": board,
             "tolerance_pct": DEFAULT_SUBSTRATE_TOL_PCT}
    if failed:
        return _check("not_met", "; ".join(failed), **extra)
    if not compared:
        return _check("not_derived", "the declared reference substrates carry no comparable "
                                     "value (all 'unknown')", **extra)
    return _check("met", f"within {DEFAULT_SUBSTRATE_TOL_PCT:g} % of the reference substrate "
                         f"of {', '.join(a['ref'] for a in antennas)}", **extra)


def _cost(spec: dict, counts: list[int], quantity: int,
          board_size_mm) -> tuple[dict[int, dict], str | None]:
    """``{layers: cost block}`` from the cost-delta model, or the reason it has no price."""
    from silkrein.fab.quoting import resolve_quote_spec
    from silkrein.fab.quoting.delta import ProcessChange, estimate_cost_delta
    overrides = None
    if board_size_mm is not None:
        overrides = {"board_width_mm": float(board_size_mm[0]),
                     "board_height_mm": float(board_size_mm[1])}
    try:
        base = resolve_quote_spec(spec, None, quantity=quantity, overrides=overrides)
        res = estimate_cost_delta(
            base, [ProcessChange(name=str(n), overrides={"layers": n}) for n in counts],
            quantities=[quantity])
    except (ValueError, TypeError, OSError) as exc:
        return {}, str(exc)
    out = {}
    for n, change in zip(counts, res["changes"], strict=True):
        delta = (change.get("delta_unit_price") or {}).get(quantity)
        block = {"priced": delta is not None, "against_layers": base.layers,
                 "quantity": quantity, "delta_unit_price": delta,
                 "unit_price": (change.get("unit_prices") or {}).get(quantity),
                 "backend": res["backend"], "estimated": res["estimated"]}
        if delta is None:
            block["reason"] = "; ".join(
                [v["message"] for v in change.get("violations") or []]
                + [str(u) for u in change.get("unpriced") or []]) or "no price returned"
        out[n] = block
    return out, None


# --- the tool -----------------------------------------------------------------

def _statements(checks: dict) -> tuple[list[str], list[str]]:
    met = [f"{name}: {c['detail']}" for name, c in checks.items()
           if c["status"] in ("met", "reported")]
    unmet = [f"{name}: {c['detail']}" for name, c in checks.items()
             if c["status"] == "not_met"]
    return met, unmet


def _not_derived(single, diff, current, antennas, cost_reason, arrays) -> list[dict]:
    out = []
    if not single and not diff:
        out.append({"input": "controlled-impedance nets",
                    "reason": "board.impedance_targets is empty or absent",
                    "supply": "board.impedance_targets: [{net, z0, layer}]"})
    if current is None:
        out.append({"input": "highest rail current",
                    "reason": "no net declares current_a",
                    "supply": "nets[].current_a"})
    if not antennas:
        out.append({"input": "antenna reference substrate",
                    "reason": ("no part's footprint is in the reference-substrate table "
                               "(analysis/data/antenna_reference_substrates.json)"),
                    "supply": "an antenna footprint with a declared reference substrate"})
    if cost_reason is not None:
        out.append({"input": "cost delta", "reason": cost_reason,
                    "supply": "board.size_mm, or board_size_mm=[w, h]"})
    if arrays is None:
        out.append({"input": "area-array escape",
                    "reason": "the spec could not be read on any candidate",
                    "supply": "a spec build_project accepts"})
    return out


def recommend_stackup(spec: dict, fab_profile: str | None = None, *, quantity: int = 10,
                      board_size_mm=None, allowed_temp_rise_c: float = 10.0) -> dict:
    """Rank the stackups ``fab_profile``'s fab publishes for ``spec`` (module docstring).

    ``fab_profile`` defaults to ``spec["board"]["fab_profile"]``. Returns
    ``{ok, fab_profile, fabs, derived, not_derived, not_evaluated (empty since
    SR-2555), ranking_rule, candidates}``; each candidate has ``rank``, ``name``, ``fab_profile``,
    ``layers``, ``fab_default``, ``layer_roles``, ``checks`` (per check:
    ``status`` ``met | not_met | reported | not_applicable | not_derived`` and a
    ``detail`` sentence), ``satisfies`` / ``does_not_satisfy`` (the same, as
    lists), ``cost_delta`` and the ``spec_patch`` that selects it. ``ok: False``
    with a ``reason`` for an unknown profile or one whose fab publishes nothing.
    """
    from silkrein.core.authoring.board_spec_fabs import FAB_PROFILES
    if not isinstance(spec, dict):
        return {"ok": False, "reason": "spec must be a circuit spec dict"}
    key = fab_profile or (spec.get("board") or {}).get("fab_profile")
    with_stackups = sorted(k for k, p in FAB_PROFILES.items() if p.offered_stackups)
    if not key:
        return {"ok": False, "reason": ("no fab_profile given and the spec's board names "
                                        "none"), "profiles_with_published_stackups": with_stackups}
    try:     # #499: a fab's name resolves for the spec's layer count
        from silkrein.core.authoring.fab_profile_name import resolved_key
        key = resolved_key(key, layers=int((spec.get("board") or {}).get("layers") or 2))
    except (TypeError, ValueError) as exc:
        return {"ok": False, "reason": str(exc),
                "profiles_with_published_stackups": with_stackups}
    pool, fabs = _pool(key)
    if not pool:
        return {"ok": False, "fab_profile": key, "reason": (
            f"{key} has no published stackup in the catalog, so there is nothing to rank"),
            "profiles_with_published_stackups": with_stackups}

    single, diff = _targets(spec)
    current = _highest_current(spec)
    antennas = _antennas(spec)
    counts = sorted({e.layers for _, e in pool})
    costs, cost_reason = _cost(spec, counts, quantity, board_size_mm)
    contexts = _Contexts(spec)
    rows, arrays = [], None
    for order, (prof, entry) in enumerate(pool):
        want_power = entry.layers >= 4
        ctx = contexts.get(prof, entry.layers, want_power)
        board = ctx.get("board") or {}
        if ctx.get("ok") and arrays is None:
            arrays = [{k: p[k] for k in ("ref", "footprint", "pitch_mm", "pad_mm",
                                         "balls_to_escape")}
                      for p in (ctx.get("bga_escape") or {}).get("parts") or []]
        planes = _planes_check(entry.layers, board.get("power_nets") or [],
                               board.get("pours") or [])
        checks = {
            "escape": _escape_check(ctx),
            "impedance": _impedance_check(spec, prof, entry, single, diff, ctx),
            "impedance_control": _control_check(prof, single + diff),
            "planes": planes,
            "copper": _copper_check(entry, current, allowed_temp_rise_c),
            "antenna_substrate": _antenna_check(entry, antennas),
        }
        met, unmet = _statements(checks)
        cost = costs.get(entry.layers) or {"priced": False, "reason": cost_reason}
        rows.append({
            "name": entry.name, "fab": entry.fab, "fab_profile": prof,
            "layers": entry.layers, "fab_default": entry.fab_default,
            "finished_thickness_mm": entry.finished_thickness_mm,
            "layer_roles": planes["layer_roles"],
            "satisfies": met, "does_not_satisfy": unmet, "checks": checks,
            "cost_delta": cost,
            "spec_patch": {"board": {"layers": entry.layers, "fab_profile": prof,
                                     "fab_stackup": entry.name,
                                     "stackup_source": "recommended"}},
            "_key": (sum(checks[c]["status"] == "not_met" for c in HARD_CHECKS),
                     sum(checks[c]["status"] == "not_met" for c in SOFT_CHECKS),
                     entry.layers, 0 if entry.fab_default else 1, order),
        })
    rows.sort(key=lambda r: r["_key"])
    for rank, row in enumerate(rows, 1):
        hard, soft = row.pop("_key")[:2]
        row["hard_checks_not_met"], row["soft_checks_not_met"] = hard, soft
        rows[rank - 1] = {"rank": rank, **row}
    finest = min(arrays or [], key=lambda p: (p["pitch_mm"], p["ref"]), default=None)
    return {
        "ok": True, "fab_profile": key, "fabs": fabs,
        "derived": {
            "area_arrays": arrays or [], "finest_pitch_area_array": finest,
            "impedance_targets": single, "differential_targets": diff,
            "highest_current": current,
            "antenna_reference_substrates": [
                {"ref": a["ref"], "footprint": a["footprint"],
                 "source": a["declared"].source} for a in antennas],
        },
        "not_derived": _not_derived(single, diff, current, antennas, cost_reason, arrays),
        "not_evaluated": [],
        "ranking_rule": RANKING_RULE,
        "candidates": rows,
    }

"""Design orchestrator (issue SR-98, sessions 3-4): requirement → verified design.

The executor-orchestration layer above :mod:`.design_architect`. The architect
decides the architecture and derives the sub-requirements as pure data; this
module actually **runs the pipeline**:

    decide_architecture (SR-98)                 the decision + typed handoff
      → synthesize_filter (SR-96)               topology + component values
      → triage_parts (SR-89)                    (part_selection="triage") real
                                              MPNs for the op-amp profile,
                                              each held to opamp_check (#584)
      → size_digital_filter_path (SR-99)        (digital verdicts) fs/bits/AA
      → synthesize_power_tree (SR-100)          (single-supply active) bias rail
      → build_project (Phase 4)               .kicad_pro/.kicad_sch/.kicad_pcb
      → kicad-cli sch erc                     zero-error bar
      → simulation.simulate AC (Phase 7a)     ngspice sweep of the BUILT sheet
      → filter_synthesis.check_bode_mask      per-band pass/fail + margin
      → (mask fail) re-synthesize at order+1  bounded attempts, each recorded

Every step lands in the result's ``pipeline`` audit trail — which executor
ran, what it produced, whether it succeeded — and every realization attempt
(order, ERC verdict, AC sweep, mask check) lands in ``attempts``. Failures
are explicit and attributed (``status`` + ``why``): an infeasible mask, an
executor that raises, an ERC error, a mask that stays failed at the order
ceiling — the orchestrator reports why and never silently degrades.

GUARDRAIL (issue SR-98): the architect owns intake, the decision, and
orchestration — *nothing else*. All filter math lives in
:mod:`.filter_synthesis`, converter sizing in :mod:`.digital_path`, rail/bias
derivation in :mod:`.power_synthesis`. The only arithmetic performed here is
composition glue (mapping available supply rails onto the emitted VCC/VEE
nets; splitting the requested total gain across the executor's per-stage
``gain`` knob).

Branch coverage is honest about executor availability:

* **active / passive** — the full loop, end to end (the SR-98 acceptance
  path).
* **digital** — the sizing executor (SR-99) runs and the anti-alias +
  reconstruction filters are synthesized (SR-96), but the merged mixed-signal
  spec is NOT emitted: ADC/DAC/DSP part selection is SR-89's open scope, so
  the result carries the part requirements and says so (``buildable:
  False`` + ``residual``).
* **rf** — no executor exists (SR-95's remaining scope); the decision +
  handoff are returned with ``ok: False``.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

from silkrein.authoring.authoring.design_architect import THRESHOLDS, decide_architecture
from silkrein.authoring.authoring.digital_path import size_digital_filter_path
from silkrein.authoring.authoring.filter_synth_opamp_select import (
    opamp_rails,
    select_opamp,
    triage_across_currencies,
)
from silkrein.authoring.authoring.filter_synthesis import check_bode_mask, synthesize_filter
from silkrein.authoring.authoring.simulated_model import (
    VERIFIED,
    VERIFIED_GENERIC,
    identity,
    passed_status,
)
from silkrein.parts.authoring.distributor_pn import quoted_number, stamp

__all__ = ["synthesize_design"]

# Statuses that mean the orchestration reached its requested depth.
_OK_STATUSES = (VERIFIED, VERIFIED_GENERIC, "spec_emitted", "digital_chain_sized")

# KiCad's bundled generic op-amp (Simulation_SPICE.sp, ``kicad_builtin_opamp``):
# a single-pole model with POLE=20 Hz and GAIN=20k → GBW = 400 kHz. The AC
# verification instantiates exactly this model, so active designs are handed
# to the executor WITH these parameters — its ``opamp_check`` then gates
# ``meets_spec`` against the same part the simulation will use, and a design
# the sim model cannot realize is flagged before anything is built.
_SIM_OPAMP = {"gbw_hz": 400e3, "aol": 2e4}


def _step(pipeline: list, step: str, tool: str, ok: bool,
          produced: str, **extra) -> dict:
    """Append one audit-trail record: which executor ran and what it made."""
    rec = {"step": step, "tool": tool, "ok": bool(ok),
           "produced": produced, **extra}
    pipeline.append(rec)
    return rec


# --- power branch (composition glue + the SR-100 executor) ------------------------


def _plan_rails(reqs: dict, pipeline: list, warnings: list) -> Optional[dict]:
    """Map the available supply rails onto the active spec's VCC/VEE nets.

    ``constraints.supplies_v`` are rails *already available* (the intake
    contract), so a split pair maps directly. A single positive rail maps to
    VCC with VEE at ground — and invokes the SR-100 power executor for the
    mid-supply bias rail the single-supply stages need (the divider math is
    the executor's; declaring the need is orchestration). Returns ``None``
    when no usable positive rail exists (recorded as the failure reason).
    """
    supplies = reqs["constraints"].get("supplies_v")
    power: dict = {}
    if not supplies:
        vcc, vee = 15.0, -15.0
        power["assumed"] = True
        warnings.append(
            "constraints.supplies_v unstated — the build assumes ±15 V rails "
            "(the spice-deck convention); declare supplies_v to rail the "
            "design honestly")
        _step(pipeline, "rail_plan", "design_orchestrator", True,
              "assumed ±15 V rails (supplies_v unstated)")
    else:
        vcc, vee, _ = opamp_rails(supplies)
        if vcc and vee:
            _step(pipeline, "rail_plan", "design_orchestrator", True,
                  f"split supply available: VCC={vcc:g} V, VEE={vee:g} V — "
                  "no rail synthesis needed")
        elif vcc:
            power.update(_single_supply_bias(vcc, pipeline, warnings))
            warnings.append(
                f"single positive supply ({vcc:g} V): the emitted filter "
                "stages bias at GND; a mid-supply bias network was "
                "synthesized (result['power']['bias_subcircuit']) but "
                "wiring the filter's bias nodes to it needs bias-net "
                "support — named residual, not silently merged")
        else:
            _step(pipeline, "rail_plan", "design_orchestrator", False,
                  "no positive supply rail — active stages cannot be railed")
            return None
    power["rail_map"] = {"VCC": vcc, "VEE": vee, "GND": 0.0}
    return power


def _single_supply_bias(vcc: float, pipeline: list, warnings: list) -> dict:
    """Invoke the SR-100 executor for the mid-supply bias rail."""
    from silkrein.authoring.authoring.power_synthesis import (
        bias_subcircuit_spec,
        synthesize_power_tree,
    )

    def _rail(name, v, role, i_active):
        return {"name": name, "v_nom": v, "v_min": v * 0.95, "v_max": v * 1.05,
                "i_quiescent_a": 0.0, "i_active_a": i_active, "role": role,
                "analog_clean": True}

    part = {"ref": "U1", "value": "OPAMP", "supply_spec": {
        "archetype": "opamp",
        "rails": [_rail("V+", vcc, "analog", 5e-3),
                  _rail("VBIAS", vcc / 2.0, "bias", 1e-6)],
    }}
    tree = synthesize_power_tree(
        [part], {"v_nom": vcc, "regulated": True, "name": f"+{vcc:g}V"})
    bias_rail = next((r for r in tree["rails"] if r.get("bias_network")), None)
    out = {"design": {"rails": tree["rails"],
                      "requirements": tree.get("requirements"),
                      "warnings": tree.get("warnings")}}
    if bias_rail is not None:
        out["bias_subcircuit"] = bias_subcircuit_spec(bias_rail)
        produced = (f"mid-supply bias rail {bias_rail['name']} "
                    f"({bias_rail['bias_network']['v_target']:.3g} V divider "
                    "descriptor + spec fragment)")
    else:
        produced = "power tree derived, but no bias rail materialized"
        warnings.append(
            "power executor returned no bias_network for the mid-supply "
            "rail — bias sub-circuit unavailable")
    _step(pipeline, "rail_synthesis", "synthesize_power_tree",
          bias_rail is not None, produced)
    return out


# --- part selection (SR-89 triage wired in — PR SR-224's named residual) --------------

_PART_SELECTION_MODES = ("generic", "triage")


def _no_pick_reason(tri: dict) -> str:
    """Why ``triage_parts`` left nothing to pick."""
    if not tri.get("ok"):
        return str(tri.get("error") or "triage failed")
    return tri.get("rationale") or "no candidate meets or comes close to the spec"


def _fall_back(sel: dict, why: str, pipeline: list, warnings: list) -> dict:
    """Record that the generic part stays, and why."""
    sel["why"] = f"fell back to generic — {why}"
    _step(pipeline, f"part_selection[{sel['part_class']}]", "triage_parts",
          False, sel["why"])
    if sel["scope"] == "spec":
        warnings.append(f"part_selection ({sel['part_class']}): {sel['why']}")
    return sel


def _selection(part_class: str, scope: str, tri: dict, warnings: list) -> dict:
    """Start the record of one triage. Its warnings are kept in the record; for a
    part of the emitted spec they are the pipeline's too."""
    sel: dict = {"part_class": part_class, "scope": scope, "selected": False}
    sel.update({k: tri[k] for k in ("source", "counts", "warnings") if tri.get(k)})
    if scope == "spec":
        warnings.extend(f"part_selection ({part_class}): {w}"
                        for w in tri.get("warnings") or [])
    return sel


def _record_pick(sel: dict, best: dict, status: str, rationale: str | None,
                 pipeline: list) -> dict:
    """Fill ``sel`` from the chosen listing and log the verdict."""
    from silkrein.parts.footprints.triage import extract_fields

    counts = sel["counts"]
    fields = extract_fields(sel["part_class"], best)
    sel.update(
        selected=True,
        mpn=best.get("mpn"),
        manufacturer=best.get("manufacturer"),
        package=fields.get("package"),
        package_raw=fields.get("package_raw"),
        unit_price=best.get("unit_price"),
        currency=best.get("currency"),
        stock=best.get("quantity_available"),
        lifecycle=best.get("product_status"),
        datasheet_url=best.get("datasheet_url"),
        distributor_number=quoted_number(best, best.get("mpn")),
        **({"display_only": True} if best.get("display_only") else {}),
        verdict=status,
        rationale=rationale,
    )
    _step(pipeline, f"part_selection[{sel['part_class']}]", "triage_parts", True,
          f"{sel['mpn']} ({sel['verdict']}; {counts['meets']} meet / "
          f"{counts['marginal']} marginal / {counts['fails']} fail of "
          f"{counts['candidates']} candidate(s)) — {sel['rationale']}")
    return sel


def _triage_requirement(requirement: dict, candidates: list | None,
                        pipeline: list, warnings: list) -> dict:
    """Run one power-tree part requirement through ``triage_parts``.

    The verdict is ``"informational"``: the SR-100 regulator stages are not
    emitted spec parts, so it is recorded for review only. Every failure mode —
    invalid interchange shape, distributor offline, zero survivors — degrades
    to a recorded fallback, never an exception.
    """
    from silkrein.authoring.authoring.part_thermal import BOARD_SOLVER
    from silkrein.parts.footprints.triage import triage_parts

    part_class = str(requirement.get("part_class", "?"))
    try:
        tri = triage_across_currencies(
            requirement, lambda req: triage_parts(req, candidates, board_solver=BOARD_SOLVER))
    except Exception as exc:  # honest surface — triage never kills the build
        tri = {"ok": False,
               "error": f"triage_parts raised {type(exc).__name__}: {exc}"}
    sel = _selection(part_class, "informational", tri, warnings)
    best = tri.get("best") if tri.get("ok") else None
    if best is None:
        return _fall_back(sel, _no_pick_reason(tri), pipeline, warnings)
    return _record_pick(sel, best, tri["ranked"][0]["evaluation"]["status"],
                        tri.get("rationale"), pipeline)


def _opamp_request(request: dict, filt: dict, decision: dict,
                   rail_map: dict | None, warnings: list) -> dict | None:
    """``request`` with the rails, signal and design targets its op-amp must
    meet, so ``opamp_profile`` is the one requirement (#584). None when the
    filter has no op-amp stage.

    An unstated ``signal.v_peak`` is ``synthesize_filter``'s own 1 V default, or
    less where that would bring the output within 0.1 V of a rail.
    """
    if "opamp_profile" not in filt or not rail_map:
        return None
    reqs = decision["requirements"]
    vcc, vee = rail_map["VCC"], rail_map["VEE"]
    bias = opamp_rails([vcc, vee])[2]
    signal = {"bias_v": bias, **{k: v for k, v in reqs["signal"].items()
                                 if k in ("v_peak", "f_max_hz")}}
    if "v_peak" not in signal:
        need = filt["opamp_requirements"]
        gain = need["output_swing_v_peak"] / need["assumes_signal"]["v_peak"]
        full = max(min(vcc - bias, bias - vee) - 0.1, 0.01) / gain
        signal["v_peak"] = min(1.0, full)
        warnings.append(
            "signal.v_peak unstated — the op-amp requirement assumes a "
            f"{signal['v_peak']:.3g} V peak input; state it to size the part")
    design = {"snr_db": decision["features"]["snr_db"],
              "power_budget_w": reqs["constraints"].get("power_budget_w"),
              "load_ohm": reqs.get("load_impedance_ohm")}
    return {**{k: v for k, v in request.items() if k != "opamp"},
            "supply": {"vcc": vcc, "vee": vee}, "signal": signal,
            "design": {k: v for k, v in design.items() if v is not None}}


def _select_opamp(request: dict, candidates: list | None,
                  pipeline: list, warnings: list) -> tuple[dict, list | None]:
    """Pick the filter's op-amp and hold it to ``opamp_check`` (#584).

    Returns the selection record and the candidates judged, so that a retry at
    the next order re-ranks the same list instead of searching again.
    """
    try:
        out = select_opamp(request, candidates)
    except Exception as exc:  # honest surface — selection never kills the build
        out = {"triage": {"ok": False,
                          "error": f"op-amp selection raised {type(exc).__name__}: {exc}"},
               "pick": None, "refused": [], "profile": {"unmet": []}}
    tri, pick, refused = out["triage"], out["pick"], out["refused"]
    sel = _selection("opamp", "spec", tri, warnings)
    pool = ([e["candidate"] for part in ("meets", "marginal", "fails") for e in tri[part]]
            if tri.get("ok") else candidates)
    if refused:
        sel["refused"] = refused
    names = "; ".join(f"{r['mpn']}: {r['why']}" for r in refused)
    if pick is None:
        why = "; ".join(out["profile"]["unmet"]) or (
            f"no candidate that meets the requirement can be used ({names})"
            if refused else _no_pick_reason(tri))
        return _fall_back(sel, why, pipeline, warnings), pool
    row = pick["row"]
    ranked = tri["ranked"][row["triage_rank"] - 1]
    rationale = (tri.get("rationale") if row["triage_rank"] == 1
                 else f"{row['mpn']}: {row['triage_status']}; {ranked['why_over_next']}")
    if refused:
        rationale = f"{rationale}; ranked higher but refused: {names}"
    _record_pick(sel, pick["candidate"], row["triage_status"], rationale, pipeline)
    sel["opamp_check"] = {k: v for k, v in pick["check"].items() if k != "response"}
    sel["advisory"] = row["advisory"]
    if pick["unverified"]:
        sel["unverified"] = pick["unverified"]
        warnings.extend(f"{sel['mpn']}: not verified — {u}" for u in pick["unverified"])
    return sel, pool


def _select_parts(opamp_request: dict | None, power: dict | None,
                  part_candidates: dict | None,
                  pipeline: list, warnings: list) -> tuple[dict, list | None]:
    """Triage every derived SR-89 requirement on the analog branch.

    ``opamp_request`` is the filter whose op-amp is needed (scope ``spec``;
    None when it has no op-amp stage). Where the single-supply power executor
    ran, the SR-100 tree's regulator requirements follow (scope
    ``informational`` — those stages are not emitted
    spec parts). They go through triage as they are (#594); without a board in
    them no part's junction temperature is known, so none meets one in full.
    Candidates come per part_class from
    ``part_candidates``; a class with no supplied list goes through
    ``triage_parts``'s own guarded live pull. Returns the record and the op-amp
    candidates judged (:func:`_select_opamp`).
    """
    cand_map = part_candidates or {}
    info_reqs = list(((power or {}).get("design") or {})
                     .get("requirements") or [])
    if opamp_request is None and not info_reqs:
        _step(pipeline, "part_selection", "triage_parts", True,
              "no derived part requirements — the network's parts stay "
              "generic passives (their R/L/C values ARE the design; stocked-"
              "part selection for passives is a named residual)")
    selections: list = []
    pool = None
    if opamp_request is not None:
        sel, pool = _select_opamp(opamp_request, cand_map.get("opamp"),
                                  pipeline, warnings)
        selections.append(sel)
    selections += [
        _triage_requirement(req, cand_map.get(str(req.get("part_class", ""))),
                            pipeline, warnings)
        for req in info_reqs]
    return {"mode": "triage", "selections": selections}, pool


def _keep_search(sel: dict, before: list, warnings: list) -> None:
    """A retry judges what the first attempt's search read, so it says what that was."""
    from silkrein.parts.footprints.triage_search import coverage_warnings

    source = next((s["source"] for s in before
                   if s["part_class"] == "opamp" and "source" in s), None)
    if source is None:
        return
    sel["source"] = source
    if missed := coverage_warnings(source):
        sel["warnings"] = [*missed, *sel.get("warnings", [])]
        warnings.extend(f"part_selection (opamp): {w}" for w in missed)


def _select_for_attempt(result: dict, opamp_request: dict | None, pool: list | None,
                        part_candidates: dict | None, pipeline: list,
                        warnings: list) -> tuple[dict | None, list | None]:
    """The op-amp selection for this attempt's stages, or None without one.

    The first attempt triages everything; a retry at a higher order has other
    stages, so it judges the same op-amp candidates against them again. After an
    order-1 attempt (no op-amp) there is no pool and no op-amp record yet.
    """
    if "part_selection" not in result:
        result["part_selection"], pool = _select_parts(
            opamp_request, result.get("power"), part_candidates, pipeline, warnings)
        sels = result["part_selection"]["selections"]
        return (sels[0] if opamp_request is not None else None), pool
    if opamp_request is None:
        return None, pool
    if pool is None:
        pool = (part_candidates or {}).get("opamp")
    sel, pool = _select_opamp(opamp_request, pool, pipeline, warnings)
    record = result["part_selection"]
    _keep_search(sel, record["selections"], warnings)
    record["selections"] = [sel, *(s for s in record["selections"]
                                   if s["part_class"] != "opamp")]
    return sel, pool


def _apply_selection_to_spec(spec: dict, sel: dict, pipeline: list,
                             warnings: list) -> None:
    """Write the triage winner into the emitted op-amp part(s) of one spec.

    The MPN lands in the part ``value`` plus ``MPN``/``Manufacturer``/
    ``Package`` custom properties (surfaced by ``kicad-cli sch export bom``),
    mirroring ``mpn_resolver``'s part-annotation convention. The footprint
    follows the winner's package through the existing
    ``map_ic_footprint`` plumbing, but ONLY when the mapped catalog footprint
    still carries every pin the spec's nets reference — the emitted op-amp
    uses the generic 8-pin pin map (3=in+ 2=in- 8=vcc 4=vee 1=out), and a
    SOT-23-5 winner cannot host pin 8. A kept-generic footprint is recorded
    loudly, never silently shipped as if it matched.
    """
    from silkrein.authoring.authoring.circuit_to_spec import map_ic_footprint
    from silkrein.layout.authoring.pcb_writer import (
        DEFAULT_SYMBOL_FOR_FOOTPRINT,
        FOOTPRINT_CATALOG,
    )

    targets = [p for p in spec["parts"] if p.get("spice")]
    if not targets:
        return
    pins_used: dict = {}
    for net in spec.get("nets", []):
        for ref, pin in net.get("nodes", []):
            pins_used.setdefault(ref, set()).add(str(pin))

    fp_key = sym = None
    for pkg in (sel.get("package"), sel.get("package_raw")):
        if not pkg:
            continue
        key, s, matched = map_ic_footprint(str(pkg))
        if matched:
            fp_key, sym = key, s
            break
    pads = ({str(p[0]) for p in FOOTPRINT_CATALOG[fp_key]["pads"]}
            if fp_key in FOOTPRINT_CATALOG else set())

    generic_fp = targets[0]["footprint"]
    swapped = kept = 0
    for part in targets:
        part["value"] = sel["mpn"]
        part["mpn"] = sel["mpn"]
        if sel.get("manufacturer"):
            part["manufacturer"] = sel["manufacturer"]
        props = dict(part.get("properties") or {})
        props["MPN"] = sel["mpn"]
        if sel.get("manufacturer"):
            props["Manufacturer"] = sel["manufacturer"]
        if sel.get("package"):
            props["Package"] = sel["package"]
        part["properties"] = props
        stamp(part, None)       # the old pick's; the new one's is in part_selection only
        if fp_key and pins_used.get(part["ref"], set()) <= pads:
            part["footprint"] = fp_key
            if sym:
                part["symbol"] = sym
            swapped += 1
        else:
            kept += 1
    if kept:
        warnings.append(
            f"{sel['mpn']} comes in "
            f"{sel.get('package') or sel.get('package_raw') or 'an unmapped package'}"
            " — that package cannot host the generic 8-pin op-amp pin map "
            f"(3=in+ 2=in- 8=vcc 4=vee 1=out), so {kept} op-amp part(s) keep "
            f"the generic {generic_fp} footprint; per-package pin remapping "
            "is a named residual")
    warnings.append(
        f"the AC verification still instantiates the generic "
        f"kicad_builtin_opamp model — {sel['mpn']} is recorded on the "
        "part(s); its vendor SPICE model is not simulated")
    _step(pipeline, "spec_merge[opamp]", "design_orchestrator", True,
          f"{len(targets)} op-amp part(s) -> {sel['mpn']}"
          + (f" (footprint {fp_key})" if swapped and fp_key
             else f" (footprint kept generic {generic_fp} — pin-map limit)"))


# --- gain composition glue -------------------------------------------------------


def _gain_stage_count(request: dict) -> int:
    """How many gain-bearing MFB stages the executor will emit for ``request``.

    Lowpass MFB: one biquad per complex pole pair (the odd real pole becomes
    a passive RC with no gain) → ``order // 2``. Only lowpass is distributed;
    bandpass stagger-tuned center gains do not simply multiply, so the
    per-stage semantics are left to the executor there.
    """
    if request.get("topology") != "mfb" or request.get("kind") != "lowpass":
        return -1  # not a distribution case
    order = request.get("order")
    if order is None:
        # Same derivation the executor will run — via the executor's own
        # required_order (already the architect's imported pattern).
        from silkrein.authoring.authoring.filter_synthesis import required_order
        order = required_order(
            request.get("family", "butterworth"), request["cutoff_hz"],
            float(request["stopband_hz"]), float(request["stopband_atten_db"]),
            float(request.get("ripple_db", 0.5)))
    return int(order) // 2


def _distribute_gain(request: dict, total_gain: float, pipeline: list,
                     warnings: list) -> None:
    """``synthesize_filter``'s ``gain`` is PER MFB STAGE; the architect's
    handoff carries the requested TOTAL. Split it so the cascade realizes
    the total (composition glue, mutates ``request``)."""
    n = _gain_stage_count(request)
    if n < 0 or total_gain == 1.0:
        return
    if n == 0:
        warnings.append(
            "order-1 mfb realizes its real pole as a passive RC stage — the "
            f"requested gain ({total_gain:g}x) needs a dedicated amplifier "
            "stage (a named residual)")
        return
    if n == 1:
        request["gain"] = total_gain
        return
    request["gain"] = total_gain ** (1.0 / n)
    _step(pipeline, "gain_distribution", "design_orchestrator", True,
          f"total gain {total_gain:g}x split across {n} MFB stages -> "
          f"{request['gain']:.4g}x per stage (synthesize_filter's 'gain' is "
          "per-stage)")


# --- realization: build → ERC → AC sweep → mask check ---------------------------


def _sweep_bounds(mask: dict) -> tuple:
    """AC sweep range covering every mask band, ±3 decades around the corner."""
    if mask["kind"] in ("lowpass", "highpass"):
        fc = float(mask["cutoff_hz"])
        lo, hi = fc / 1e3, fc * 1e3
        if mask.get("stopband_hz") is not None:
            fs_ = float(mask["stopband_hz"])
            if mask["kind"] == "lowpass":
                hi = max(hi, fs_ * 10.0)
            else:
                lo = min(lo, fs_ / 10.0)
        return lo, hi
    f0 = float(mask["center_hz"])
    return f0 / 300.0, f0 * 300.0


def _erc_summary(erc_result) -> dict:
    """Compact severity/type counts from a kicad-cli ERC report."""
    from silkrein.core.run_report import no_report_reason, read_report
    counts: dict = {}
    errors = warnings_n = 0
    report = read_report(erc_result)
    if report is None:
        return {"ok": False, "error_count": None, "warning_count": None, "violations": {},
                "reason": no_report_reason(erc_result, "ERC"), "report_path": None}
    for sheet in report.get("sheets", []):
        for v in sheet.get("violations", []):
            sev = v.get("severity", "?")
            key = f"{sev}:{v.get('type', '?')}"
            counts[key] = counts.get(key, 0) + 1
            if sev == "error":
                errors += 1
            elif sev == "warning":
                warnings_n += 1
    return {"ok": bool(erc_result.ok and errors == 0),
            "error_count": errors, "warning_count": warnings_n,
            "violations": counts,
            "report_path": (str(erc_result.artifacts[0])
                            if erc_result.artifacts else None)}


def _realize_attempt(spec: dict, mask: dict, out_dir, name: str,
                     rail_map: Optional[dict], pipeline: list, *,
                     points_per_decade: int = 20,
                     build_kwargs: Optional[dict] = None) -> dict:
    """One realization: build_project → ERC → ngspice AC → mask check.

    Returns ``{"verdict", "build", "erc", "spice_ac", "mask_check"}`` with
    verdict one of ``mask_pass | mask_fail | erc_failed | sim_failed |
    build_failed``.
    """
    from silkrein.analysis.simulation import simulate
    from silkrein.authoring.authoring import build_project
    from silkrein.core.cli import KiCadCli

    out: dict = {}
    try:
        built = build_project(spec, out_dir, project_name=name,
                              **(build_kwargs or {}))
    except Exception as exc:  # honest surface — the spec did not build
        _step(pipeline, "build_project", "build_project", False,
              f"build failed: {exc}")
        return {"verdict": "build_failed", "why": str(exc)}
    sch = built["files"]["sch"]
    if sch is None:     # SR-3447: a board refused before any sheet was drawn
        _step(pipeline, "build_project", "build_project", False,
              f"build refused, no schematic: {built.get('reason')}")
        return {"verdict": "build_failed", "why": built.get("reason") or "no schematic"}
    out["build"] = {"project": name, "files": built["files"]}
    _step(pipeline, "build_project", "build_project", True,
          f"{Path(sch).name} (+ .kicad_pro/.kicad_pcb/lock)")

    erc = _erc_summary(KiCadCli().erc(sch))
    out["erc"] = erc
    _step(pipeline, "erc", "kicad-cli sch erc", erc["ok"],
          erc.get("reason")
          or f"{erc['error_count']} error(s), {erc['warning_count']} warning(s)")
    if not erc["ok"]:
        out["verdict"] = "erc_failed"
        return out

    has_opamp = any(p.get("spice") for p in spec["parts"])
    net_names = {n["name"] for n in spec["nets"]}
    in_net = "SRC" if "SRC" in net_names else "IN"
    sources = [{"ref": "VIN", "net_pos": in_net, "net_neg": "0",
                "dc_v": 0.0, "ac_mag_v": 1.0}]
    models: list = []
    if has_opamp:
        models = ["opamp"]
        rails = rail_map or {"VCC": 15.0, "VEE": -15.0}
        if "VCC" in net_names:
            sources.append({"ref": "VPS", "net_pos": "VCC", "net_neg": "0",
                            "dc_v": float(rails["VCC"])})
        if "VEE" in net_names:
            sources.append({"ref": "VNS", "net_pos": "VEE", "net_neg": "0",
                            "dc_v": float(rails["VEE"])})
    lo, hi = _sweep_bounds(mask)
    sim = simulate(sch, {"kind": "ac", "start_hz": lo, "stop_hz": hi,
                         "points_per_decade": points_per_decade},
                   sources=sources, probes=["OUT"], models=models)
    out["spice_ac"] = {"ok": bool(sim.get("ok")), "sweep_hz": [lo, hi],
                       "points_per_decade": points_per_decade,
                       "stimulus_net": in_net,
                       "errors": sim.get("errors"),
                       "stand_ins": (sim.get("model_fidelity") or {}).get("stand_ins", [])}
    _step(pipeline, "spice_ac", "spice_simulate", bool(sim.get("ok")),
          f"AC {lo:g}..{hi:g} Hz on the built schematic (VIN at {in_net}, "
          f"probe OUT{', kicad_builtin_opamp' if has_opamp else ''})")
    if not sim.get("ok"):
        out["verdict"] = "sim_failed"
        out["why"] = "; ".join(str(e) for e in (sim.get("errors") or [])) \
            or "ngspice AC analysis failed"
        return out

    mc = check_bode_mask(sim["freq_hz"], sim["data"]["OUT"]["magnitude_db"],
                         mask)
    out["mask_check"] = mc
    band_bits = ", ".join(
        f"{b['band']} margin {b['margin_db']:+g} dB"
        for b in mc["bands"] if b.get("requirement"))
    _step(pipeline, "mask_check", "check_bode_mask", mc["ok"],
          f"{'PASS' if mc['ok'] else 'FAIL'} ({band_bits})")
    out["verdict"] = "mask_pass" if mc["ok"] else "mask_fail"
    return out


# --- branch handlers -------------------------------------------------------------


def _digital_branch(result: dict, handoff: dict, pipeline: list,
                    warnings: list) -> dict:
    """Orchestrate the digital verdict: SR-99 sizing + SR-96 AA/recon values."""
    try:
        sizing = size_digital_filter_path(handoff["requirements"])
    except ValueError as exc:
        _step(pipeline, "size_digital_filter_path",
              "size_digital_filter_path", False, str(exc))
        result.update(ok=False, status="executor_infeasible", why=str(exc))
        return result
    rec = sizing["recommended"]
    res = sizing["resolution"]
    _step(pipeline, "size_digital_filter_path", "size_digital_filter_path",
          True,
          f"fs={rec['fs_hz']:g} Hz, {res['bits']} bits, ADC/DAC/processor "
          "requirements + AA/reconstruction filter specs")

    digital: dict = {"sizing": sizing}
    for label, key in (("anti_alias", "anti_alias_filter_spec"),
                       ("reconstruction", "reconstruction_filter_spec")):
        try:
            filt = synthesize_filter(dict(sizing[key]))
        except ValueError as exc:
            _step(pipeline, f"synthesize_filter[{label}]",
                  "synthesize_filter", False, str(exc))
            result.update(ok=False, status="executor_infeasible",
                          why=f"{label} filter: {exc}")
            return result
        digital[label] = {
            "request": filt["request"], "meets_spec": filt["meets_spec"],
            "verification": filt["verification"],
            "circuit_spec": filt["circuit_spec"],
        }
        _step(pipeline, f"synthesize_filter[{label}]", "synthesize_filter",
              True,
              f"order-{filt['request']['order']} {filt['request']['family']} "
              f"{filt['request']['topology']} "
              f"(meets_spec={filt['meets_spec']})")
    digital["part_requirements"] = [
        sizing["adc_requirement"], sizing["dac_requirement"],
        sizing["processor_requirement"]]
    result["digital"] = digital
    result.update(
        ok=True, status="digital_chain_sized", buildable=False,
        residual=[
            "ADC/DAC/DSP part selection is open scope — the part "
            "requirements are emitted, real parts are not picked",
            "the merged mixed-signal buildable spec (converters + processor "
            "wiring) is not emitted; only the analog anti-alias and "
            "reconstruction filters carry circuit_specs"])
    return result


def _analog_branch(result: dict, decision: dict, out_dir, pipeline: list,
                   warnings: list, *, project_name: str, max_attempts: int,
                   points_per_decade: int,
                   build_kwargs: Optional[dict],
                   part_selection: str = "generic",
                   part_candidates: Optional[dict] = None,
                   require_real_parts: bool = False) -> dict:
    """Passive/active verdicts: synthesize → (optionally) build/ERC/AC loop."""
    verdict = decision["decision"]["architecture"]
    handoff = decision["handoff"]
    reqs = decision["requirements"]
    mask = dict(reqs["bode_mask"])
    request = dict(handoff["request"])
    building = out_dir is not None

    result["part_requirements"] = handoff.get("part_requirements", [])
    if handoff.get("notes"):
        result["handoff_notes"] = list(handoff["notes"])

    if request.get("topology") == "passive_lc":
        # The built artifact must include the terminations the design is
        # verified against — they are real parts of the realized filter.
        request.setdefault("include_terminations", True)
        if reqs["gain_db"] > 0:
            warnings.append(
                f"{reqs['gain_db']:g} dB of requested gain is not realized "
                "by the passive network (see the decision rationale — gain "
                "belongs to a separate amplifier stage)")

    power = None
    if verdict == "active":
        power = _plan_rails(reqs, pipeline, warnings)
        if power is None:
            result.update(
                ok=False, status="rail_plan_failed",
                why=("constraints.supplies_v has no positive rail — the "
                     "active stages cannot be powered; declare a positive "
                     "supply or drop the gain (a passive verdict needs no "
                     "rails)"))
            return result
        result["power"] = power

    kept = len(warnings)        # what follows describes one attempt's design
    total_gain = float(request.get("gain", 1.0))
    _distribute_gain(request, total_gain, pipeline, warnings)

    rail_map = power["rail_map"] if power else None
    if building and verdict == "active" \
            and request.get("topology") in ("sallen_key", "mfb"):
        # Verify the design against the same op-amp the ngspice AC run will
        # instantiate (composition glue — the realized-response math is the
        # executor's own opamp_check).
        sim_opamp = dict(_SIM_OPAMP)
        if rail_map:
            sim_opamp["supply"] = {"vcc": rail_map["VCC"],
                                   "vee": rail_map["VEE"]}
        request.setdefault("opamp", sim_opamp)
        sig = {k: v for k, v in reqs["signal"].items()
               if k in ("v_peak", "f_max_hz")}
        if sig:
            request.setdefault("signal", sig)
        _step(pipeline, "sim_model", "design_orchestrator", True,
              "active design gated on kicad_builtin_opamp parameters "
              f"(single-pole, GBW {_SIM_OPAMP['gbw_hz']:g} Hz, Aol "
              f"{_SIM_OPAMP['aol']:g}) — the same model the AC verification "
              "instantiates")

    attempts: list = []
    opamp_pool: list | None = None
    order_ceiling = int(THRESHOLDS["analog_order_ceiling"])
    status = None
    for n in range(1, max_attempts + 1):
        try:
            filt = synthesize_filter(dict(request))
        except ValueError as exc:
            _step(pipeline, "synthesize_filter", "synthesize_filter",
                  False, str(exc))
            result.update(ok=False, status="executor_infeasible",
                          why=str(exc), attempts=attempts)
            return result
        if attempts:            # a retry's design replaces the last one's
            del warnings[kept:]
        order = int(filt["request"]["order"])
        stage_gains = [st.get("gain") for st in filt.get("stages", [])
                       if st.get("gain") is not None]
        synthesis = {
            "order": order, "family": filt["request"]["family"],
            "topology": filt["request"]["topology"],
            "meets_spec": filt["meets_spec"],
            "opamp_model": filt.get("opamp_model"),
            "opamp_check_ok": (filt["opamp_check"]["ok"]
                               if filt.get("opamp_check") is not None
                               else None),
            "stage_gains": stage_gains,
            "warnings": filt.get("warnings", []),
        }
        if synthesis["opamp_check_ok"] is False:
            warnings.append(
                "the generic simulation op-amp (kicad_builtin_opamp, GBW "
                f"{_SIM_OPAMP['gbw_hz']:g} Hz) fails the executor's "
                f"realized-response check at order {order} — the AC "
                "verification uses that same model; a real part meeting "
                "filter.opamp_requirements must be sourced")
        _step(pipeline, "synthesize_filter", "synthesize_filter", True,
              f"order-{order} {synthesis['family']} {synthesis['topology']} "
              f"circuit_spec ({len(filt['circuit_spec']['parts'])} parts, "
              f"analytic meets_spec={filt['meets_spec']})")
        attempt = {"attempt": n, "order": order, "synthesis": synthesis}
        opamp_request = _opamp_request(request, filt, decision, rail_map, warnings)
        if opamp_request is not None:
            profile = synthesize_filter(opamp_request)["opamp_profile"]
            result["part_requirements"] = [profile["requirement"]]
            if part_selection != "triage":      # triage says why it picked nothing
                warnings.extend(profile["unmet"])
        opamp_sel = None
        if part_selection == "triage":
            opamp_sel, opamp_pool = _select_for_attempt(
                result, opamp_request, opamp_pool, part_candidates, pipeline, warnings)
            if require_real_parts and opamp_sel and not opamp_sel["selected"]:
                result.update(
                    ok=False, status="part_selection_failed", attempts=attempts,
                    why=("require_real_parts=True and no real part could be "
                         f"selected for: opamp — {opamp_sel['why']}"))
                return result
        if opamp_sel is not None and opamp_sel["selected"]:
            # Merge the triage winner into THIS attempt's spec before it is
            # built — the emitted schematic/BOM carries the real MPN.
            _apply_selection_to_spec(filt["circuit_spec"], opamp_sel,
                                     pipeline, warnings)
        result["circuit_spec"] = filt["circuit_spec"]
        result["filter"] = {k: filt[k] for k in
                            ("request", "verification", "meets_spec")}
        for key in ("stages", "ladder", "load_ohm", "opamp_requirements",
                    "opamp_check", "spice_deck"):
            if filt.get(key) is not None:
                result["filter"][key] = filt[key]

        if not building:
            attempt["verdict"] = "spec_emitted"
            attempts.append(attempt)
            status = "spec_emitted"
            break

        name = project_name if n == 1 else f"{project_name}_r{n}"
        realized = _realize_attempt(
            filt["circuit_spec"], mask, out_dir, name, rail_map, pipeline,
            points_per_decade=points_per_decade, build_kwargs=build_kwargs)
        attempt.update(realized)
        if realized.get("mask_check") is not None and "gain" in request:
            # The AC stimulus is 1 V, so the passband reference IS the
            # realized in-band gain in dB. Informational (the mask gates
            # shape); a big miss is surfaced as a warning.
            measured_db = realized["mask_check"]["reference_db"]
            attempt["gain"] = {"requested_db": reqs["gain_db"],
                               "measured_passband_db": measured_db}
            if abs(measured_db - reqs["gain_db"]) > 3.0:
                warnings.append(
                    f"realized passband gain {measured_db:+.2f} dB vs "
                    f"requested {reqs['gain_db']:+g} dB (>3 dB apart) — "
                    "check the gain handoff / stage distribution")
        attempts.append(attempt)
        v = realized["verdict"]
        if realized.get("mask_check") is not None:
            result["simulation_model"] = identity(
                filt["circuit_spec"], realized.get("spice_ac"))
        if v == "mask_pass":
            status = passed_status(result["simulation_model"])
            result["files"] = realized["build"]["files"]
            result["erc"] = realized["erc"]
            result["mask_check"] = realized["mask_check"]
            break
        if v in ("build_failed", "erc_failed", "sim_failed"):
            # Bumping the order cannot fix a build/ERC/sim failure.
            status = {"build_failed": "build_failed",
                      "erc_failed": "erc_failed",
                      "sim_failed": "sim_failed"}[v]
            result.update(why=realized.get(
                "why", f"{v} on attempt {n} (order {order})"))
            if realized.get("build"):
                result["files"] = realized["build"]["files"]
            if realized.get("erc"):
                result["erc"] = realized["erc"]
            break
        # mask_fail → iterate at the next order, bounded — but only when a
        # higher order can actually help (a stopband/notch shortfall). A
        # failing PASSBAND is a shape/realization problem (snapped-part
        # corner shift, sim-op-amp GBW droop) that more order makes worse.
        status = "mask_failed"
        result["files"] = realized["build"]["files"]
        result["erc"] = realized["erc"]
        result["mask_check"] = realized["mask_check"]
        failing = [b["band"] for b in realized["mask_check"]["bands"]
                   if b.get("requirement") and not b["ok"]]
        order_fixable = bool(failing) and all(
            f == "stopband" or f == "notch" for f in failing)
        if not order_fixable:
            why = (f"AC response fails the mask in: "
                   f"{', '.join(failing) or '?'} — a higher order cannot fix "
                   "a passband/shape failure, so iteration stops here")
            if synthesis["opamp_check_ok"] is False:
                why += ("; the executor's op-amp check already failed "
                        "against the generic sim model — source a faster "
                        "part per filter.opamp_requirements")
            result["why"] = why
            break
        next_order = order + 1
        if next_order > order_ceiling:
            warnings.append(
                f"mask still failing at order {order} and the next order "
                f"exceeds the analog buildability ceiling "
                f"({order_ceiling}) — stopping (the mask likely wants the "
                "digital path; see decide_architecture's thresholds)")
            break
        if n == max_attempts:
            warnings.append(
                f"mask still failing after {max_attempts} attempt(s) — "
                "bounded retry budget exhausted")
            break
        request["order"] = next_order
        _distribute_gain(request, total_gain, pipeline, warnings)
        _step(pipeline, "iterate", "design_orchestrator", True,
              f"mask failed at order {order} — re-synthesizing at order "
              f"{next_order}")

    result["attempts"] = attempts
    result["status"] = status
    result["ok"] = status in _OK_STATUSES
    if status == "mask_failed" and "why" not in result:
        failing = [b["band"] for b in
                   result.get("mask_check", {}).get("bands", [])
                   if b.get("requirement") and not b["ok"]]
        result["why"] = (
            f"AC response fails the mask in: {', '.join(failing) or '?'} "
            f"after {len(attempts)} attempt(s); per-band margins are in "
            "mask_check.bands")
    return result


# --- top level --------------------------------------------------------------------


def synthesize_design(
    requirements: dict,
    out_dir: Optional[Path | str] = None,
    *,
    project_name: str = "design",
    max_attempts: int = 3,
    points_per_decade: int = 20,
    build_kwargs: Optional[dict] = None,
    part_selection: str = "generic",
    part_candidates: Optional[dict] = None,
    require_real_parts: bool = False,
) -> dict:
    """Requirement → architecture decision → executors → verified design.

    With ``out_dir=None`` the orchestration stops at the merged buildable
    ``circuit_spec`` (plus the executors' analytic verification) — pure and
    fast. With ``out_dir`` given, each attempt is **realized**: the spec is
    built (``build_project``), gated on ``kicad-cli sch erc`` zero errors,
    swept with an ngspice AC analysis *of the built schematic*, and the
    measured response is checked against the original Bode mask
    (:func:`..filter_synthesis.check_bode_mask` — per-band pass/fail +
    margin). A failed mask re-synthesizes at the next order, bounded by
    ``max_attempts`` and the analog order ceiling, with every attempt's
    verdict recorded.

    ``part_selection`` (SR-89 wired in — the residual named in PR SR-224):

    * ``"generic"`` (default) — no triage; parts stay generic (op-amp
      ``value="OPAMP"`` on the built-in sim model). ``part_requirements`` is
      the filter's ``opamp_profile`` requirement in both modes (#584).
    * ``"triage"`` — every derived SR-89 part requirement (the synthesized
      filter's ``opamp_profile``; the SR-100 power tree's regulator requirements
      where the single-supply branch ran) goes through
      :func:`..footprints.triage.triage_parts`. An op-amp is selected only if
      its own numbers pass the filter's ``opamp_check``: a better-ranked part
      that does not is named under ``refused`` with what it failed, and a
      requirement the listing gives no figure for (supply limit, slew, input
      range) under ``unverified`` (#584). An unstated ``signal.v_peak`` is
      taken as 1 V, less where the rails do not allow it, with a warning.
      Candidates come per
      part_class from ``part_candidates`` (``{"opamp": [<PartListing
      dicts>], ...}`` — fully offline; priced in several currencies, they are
      ranked without price, with a warning); a class with no supplied list uses
      triage's own guarded live distributor pull (missing creds degrade to
      a recorded fallback, never an exception). The op-amp winner's MPN
      lands in the emitted spec parts (``value`` + ``MPN``/``Manufacturer``/
      ``Package`` properties). DigiKey's own number for it is reported as
      ``distributor_number`` and not written to the spec, for the reason in
      ``parts.authoring.distributor_pn``. The footprint follows the package through
      ``map_ic_footprint`` only when the mapped footprint still hosts the
      generic 8-pin op-amp pin map (recorded loudly when kept generic).
      Every verdict — winner, why-this-one rationale, meets/marginal/fails
      counts, or the fallback reason — lands in ``result["part_selection"]``
      and the ``pipeline`` audit. No candidates / offline / all-fail falls
      back to the generic part (``part_selection[...]: fell back to generic
      — <why>``) unless ``require_real_parts=True``, which fails loudly
      instead (``status="part_selection_failed"``). Passive R/L/C values
      and the digital chain's placeholder ADC/DAC/DSP requirements are NOT
      triaged (named residuals — recorded in the audit, not silently
      skipped).

    Returns (top level; branch keys as applicable)::

        {
          "ok": bool, "status": "verified"|"verified_generic_model"|"spec_emitted"|
              "digital_chain_sized"|"mask_failed"|"erc_failed"|"sim_failed"|
              "build_failed"|"infeasible"|"executor_infeasible"|
              "rf_handoff_only"|"rail_plan_failed"|"part_selection_failed",
          "why": <present whenever ok is False — the attributed reason>,
          "architecture", "decision", "requirements", "features",
          "rules_consulted",             # the architect's full audit
          "pipeline": [ {step, tool, ok, produced}, ... ],
          "attempts": [ {attempt, order, synthesis, build, erc, spice_ac,
                         mask_check, verdict}, ... ],
          "circuit_spec", "filter", "part_requirements", "power",
          "part_selection",              # triage verdicts (part_selection=
                                         # "triage": mode + per-part
                                         # selections with mpn/rationale/
                                         # counts or the fallback why)
          "files", "erc", "mask_check", "digital", "warnings", "residual",
          "simulation_model",            # with a mask_check: what the op-amps
                                         # were simulated as, and for which parts
        }

    ``"verified"`` is a circuit of R / L / C only. A design with op-amps that
    meets the mask is ``"verified_generic_model"``, picked MPN or not: the
    simulation runs KiCad's generic op-amp, never the part's own model.

    Raises ``ValueError`` on contradictory intake (same contract as
    ``decide_architecture``) and on a contradictory knob combination
    (unknown ``part_selection`` mode; ``part_candidates`` or
    ``require_real_parts`` without ``part_selection="triage"``).
    """
    if part_selection not in _PART_SELECTION_MODES:
        raise ValueError(
            f"part_selection must be one of {_PART_SELECTION_MODES}, "
            f"got {part_selection!r}")
    if part_selection != "triage":
        if require_real_parts:
            raise ValueError(
                "require_real_parts=True needs part_selection='triage' — "
                "generic mode never selects real parts")
        if part_candidates is not None:
            raise ValueError(
                "part_candidates needs part_selection='triage' — generic "
                "mode never consumes candidates")
    if part_candidates is not None and not isinstance(part_candidates, dict):
        raise ValueError(
            "part_candidates must be a dict {part_class: [candidate "
            f"listings]}}, got {type(part_candidates).__name__}")

    pipeline: list = []
    warnings: list = []

    decision = decide_architecture(requirements)
    verdict = decision["decision"]["architecture"]
    _step(pipeline, "decide_architecture", "decide_architecture", True,
          f"architecture={verdict} (rule {decision['decision']['rule']})")

    result: dict = {
        "architecture": verdict,
        "decision": decision["decision"],
        "requirements": decision["requirements"],
        "features": decision["features"],
        "rules_consulted": decision["rules_consulted"],
        "handoff": decision["handoff"],
        "pipeline": pipeline,
        "warnings": warnings,
    }

    if verdict == "infeasible":
        result.update(ok=False, status="infeasible",
                      why=decision["decision"]["rationale"])
        return result
    if verdict == "rf":
        result.update(
            ok=False, status="rf_handoff_only",
            why=("no RF executor to orchestrate — the distributed filter is "
                 "not built yet; the decision and its handoff are "
                 "returned (lumped matching is available separately via "
                 "synthesize_matching_network)"))
        _step(pipeline, "rf_handoff", "design_orchestrator", False,
              "handoff returned unexecuted (no RF executor)")
        return result
    if verdict == "digital":
        digital = _digital_branch(result, decision["handoff"], pipeline,
                                  warnings)
        if part_selection == "triage":
            # The chain's ADC/DAC/DSP requirements are placeholders with no
            # derived constraints — "selecting" a real part from them would
            # be a pretend pick. Recorded, not silently skipped.
            _step(pipeline, "part_selection", "triage_parts", False,
                  "skipped — the digital chain's ADC/DAC/DSP part "
                  "requirements are placeholders (no derived constraints), "
                  "so no real part is picked; the merged mixed-signal spec "
                  "is a named residual")
            warnings.append(
                "part_selection='triage' has no effect on the digital "
                "branch — ADC/DAC/DSP requirements are placeholders (see "
                "residual)")
        if out_dir is not None and digital.get("status") == "digital_chain_sized":
            warnings.append(
                "out_dir was given but the digital chain has no merged "
                "buildable spec (see residual) — nothing was built")
        return digital

    return _analog_branch(
        result, decision, out_dir, pipeline, warnings,
        project_name=project_name, max_attempts=max_attempts,
        points_per_decade=points_per_decade, build_kwargs=build_kwargs,
        part_selection=part_selection, part_candidates=part_candidates,
        require_real_parts=require_real_parts)

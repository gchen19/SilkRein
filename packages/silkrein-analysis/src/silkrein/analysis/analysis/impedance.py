"""Phase 7b-impedance — quasi-static controlled-impedance + length-match checks.

A "dry run" signal-integrity companion to the PDN analyzer: no full-wave
solver, no openEMS — the 2-D line models of :mod:`.line_models` evaluated
against the board's own stackup geometry. Answers the two questions a
controlled-impedance design asks before fab:

  * **Is each high-speed trace near its target impedance?** Single-ended Z0
    (default 50 Ω) and edge-coupled differential Z0 (90 Ω USB / 100 Ω LVDS)
    from trace width + the dielectric height/εr read out of the ``(stackup)``.
  * **Are the legs of a diff pair / the bits of a bus length-matched?** Routed
    length per net → propagation delay (via the effective permittivity) → skew
    across the group, in mm and ps.

**Scope**

* Hammerstad-Jensen microstrip on the outer layers and a 2-D boundary-element
  stripline at the trace's real offset on the inner ones (SR-3037) — the models
  ``board.impedance_solve: "width"`` solves with, within 1.5 % of a 2-D
  finite-difference solver over their stated range (2.5 % for a surface pair).
  Outside that range a net is REFUSED (``z0_ohm: None``, ``status:
  "outside_model_range"``), not estimated. Bare copper: solder mask, etch
  shape and plane gaps are not modelled, so this is still not a tape-out spec.
* The reference plane is taken to be the **adjacent copper layer** in the
  stackup (the standard assumption), and the pour under the trace is looked for
  (#861, :mod:`.line_sections`): a net without it is not graded. Copper drawn as
  tracks, pads or graphics is not counted as a plane.
* A pair's gap and coupled length are measured from the copper (#687,
  :mod:`.impedance_pairs`) where the project records a differential target or
  the caller passes ``diff_spacing_mm``. The Zdiff is the coupled part's; the
  fan-outs are measured (``uncoupled_length_mm``), not modelled.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from silkrein.core.analysis import coplanar_mask
from silkrein.core.analysis.board_stackup import STACKUP_SOURCE_BOARD

# The length-match measurement and the routed-geometry helpers it shares
# with analyze_impedance live in core since SR-3299, so the router can verify
# its own matching without importing a sibling package.
from silkrein.core.analysis.length_match import (  # noqa: F401
    _analysis_stackup,
    _delay_keys,
    _delay_summary,
    _fallback_eps_eff,
    _line_delay_ps,
    _net_geometry,
    _resolve_geometry,
    _skew_keys,
    analyze_length_match,
    check_net_figures,
    find_diff_pairs,
)
from silkrein.core.analysis.mask_material import mask_warning_keys
from silkrein.core.analysis.mask_openings import (
    mask_coverage,
    open_length_mm,
    section_keys,
)
from silkrein.core.analysis.net_lookup import by_board_net, roll_up

# The closed-form models and the stackup reader live in :mod:`.tline` (SR-3087);
# every name is re-exported so ``from .impedance import X`` keeps working.
from silkrein.core.analysis.tline import (  # noqa: F401
    _C_MM_PER_PS,
    _EPS0_F_PER_M,
    _MS_COUPLING_A,
    _MS_COUPLING_B,
    _MS_XTALK_A,
    _MS_XTALK_B,
    _MS_XTALK_W_A,
    _MS_XTALK_W_B,
    _MS_XTALK_W_PA,
    _MS_XTALK_W_QB,
    _OVER_LAMINATE_RE,
    _PAD_LAUNCH_EXCESS,
    _SL_COUPLING_A,
    _SL_COUPLING_B,
    _SL_XTALK_W_A,
    _SL_XTALK_W_B,
    _SL_XTALK_W_PA,
    BASIS_BARE,
    BASIS_MASKED,
    COUPLING_MODEL_ACCURACY,
    COUPLING_MODELS,
    OutsideModelRange,
    SolderMask,
    StackLayer,
    _agm,
    _coplanar_bare,
    _coplanar_mask_args,
    _coplanar_masked_eps_eff,
    _ellipk,
    _line_z0,
    _mask_ratio,
    _pair_zdiff,
    _resolve_coupling_model,
    _sides,
    _z0_for,
    coplanar_eps_eff,
    coplanar_mask_out_of_range,
    coplanar_reading,
    coplanar_z0,
    coupled_microstrip_coupling,
    coupled_microstrip_coupling_width_aware,
    coupled_stripline_coupling,
    coupled_stripline_coupling_width_aware,
    crosstalk_min_spacing,
    crosstalk_spacing_for_layer,
    declared_mask,
    delay_reading,
    dielectric_layer_sexpr,
    differential_z0_for,
    differential_z0_microstrip,
    differential_z0_stripline,
    embedded_side,
    geometry_mask,
    geometry_model,
    geometry_out_of_range,
    impedance_basis,
    layer_geometry,
    line_reading,
    line_z0_for,
    line_zdiff_for,
    mask_material,
    mask_out_of_range,
    masked_eps_eff_for,
    masked_z0_for,
    masked_zdiff_for,
    microstrip_eps_eff,
    microstrip_z0,
    over_laminate_in,
    pad_launch_delay_ps,
    pad_shunt_capacitance_f,
    parse_stackup,
    propagation_delay_ps_per_mm,
    reading_fields,
    solve_coplanar_for_z0,
    solve_coplanar_gap_for_z0,
    solve_coplanar_width_for_z0,
    solve_height_for_z0,
    solve_width_for_geometry,
    solve_width_for_z0,
    solved_for_fields,
    stack_layers,
    stackup_from_doc,
    stripline_z0,
)
from silkrein.core.inputs import number

from .impedance_pairs import (
    PairTarget,
    RecordedPairs,
    coupling_entry,
    grade_pair,
    hold_pair,
    pair_findings,
    recorded_pairs,
    ungrade_legs,
)
from .line_sections import (
    GRADING_FLOOR,
    MISSING_PLANE,
    LineGrade,
    Reference,
    furthest_off,
    grade_line,
    reference_of,
)
from .pdn import _parse_pcb
from .plane_cover import PourCopper

DEFAULT_TARGET_Z0_OHM = 50.0
DEFAULT_TOLERANCE_PCT = 10.0

# Power / ground nets aren't controlled-impedance; skip them by default unless
# the caller names an explicit target for one.
_POWER_NET_RE = re.compile(
    r"^(GND|GNDA|AGND|DGND|PGND|VCC|VDD|VSS|VBUS|VBAT|VBATT|VIN|VOUT|VREF|"
    r"[+\-]?\d+V\d*|[+\-]\d*V\d*)", re.IGNORECASE,
)


def crosstalk_spacing_report(
    stackup: list[StackLayer], layer_name: str, k_target: float,
    *, model: str = "ipc", width_mm: float | None = None,
) -> dict | None:
    """:func:`crosstalk_spacing_for_layer` plus *why* — the model actually used,
    the geometry it resolved, and whether that geometry was ever measured (SR-702).

    The bare spacing hides two things a board should record: which of the three
    coupling models sized it, and whether the (s/h, w/h) it implies sits inside
    the grid the model was fitted on. Extrapolating is allowed — the envelope
    spans FR4 coupons, not every real stackup — but doing it silently is not.

    Returns ``{spacing_mm, model, model_requested, kind, height_mm,
    accuracy_held_out, envelope, warnings}`` or ``None`` when the stackup can't
    resolve the layer.
    """
    geo = layer_geometry(stackup, layer_name)
    if geo is None:
        return None
    requested = _resolve_coupling_model(model, False)
    used = requested
    warnings: list[str] = []
    if used == "calibrated" and geo["kind"] != "microstrip":
        used = "ipc"
        warnings.append(
            f"model='calibrated' has no {geo['kind']} form (never fitted) — "
            f"fell back to 'ipc', which over-predicts {geo['kind']} coupling "
            f"by up to 163%; 'width_aware' is the accurate option here")

    spacing = crosstalk_min_spacing(geo["height_mm"], k_target,
                                    kind=geo["kind"], model=used,
                                    width_mm=width_mm)

    envelope = None
    if width_mm and spacing > 0:
        from .xtalk_envelope import envelope_check

        envelope = envelope_check(width_mm, spacing, geo["height_mm"],
                                  kind=geo["kind"])
        if not envelope["within"]:
            joined = "; ".join(envelope["violations"])
            warnings.append(
                f"the resulting geometry is outside the measured "
                f"envelope — {joined}")
    return {
        "spacing_mm": spacing,
        "model": used,
        "model_requested": requested,
        "kind": geo["kind"],
        "height_mm": geo["height_mm"],
        "accuracy_held_out":
            COUPLING_MODEL_ACCURACY.get(geo["kind"], {}).get(used),
        "envelope": envelope,
        "warnings": warnings,
    }


# --- routed-geometry helpers -----------------------------------------------


def _mask_summary(stackup: list) -> dict:
    """``solder_mask`` (per outer layer, or ``None``) and ``impedance_basis``
    with the sentence that says which figure is the line's impedance (SR-3120)."""
    masks = {ly.name: ly.mask.to_dict() for ly in stackup
             if ly.kind == "copper" and ly.mask is not None}
    if not masks:
        return {"solder_mask": None, "impedance_basis": BASIS_BARE,
                "impedance_basis_note": (
                    "the stackup declares no solder mask (a thickness AND an "
                    "epsilon_r on F.Mask / B.Mask): every figure is bare copper, "
                    "which reads 2-10 % above a masked outer-layer line")}
    return {"solder_mask": masks, **mask_warning_keys(stackup),
            "impedance_basis": BASIS_MASKED,
            "impedance_basis_note": (
                f"the stackup declares a solder mask on {' and '.join(masks)}: "
                f"on those layers z0_masked_ohm is the line's impedance, the "
                f"figure deviation_pct / within_tolerance / suggested_width_mm "
                f"are taken on; z0_ohm stays the bare-copper figure. Inner "
                f"layers are not corrected. A grounded-coplanar net "
                f"(coplanar_gaps) reads z0_ohm and eps_eff from a 2-D solve "
                f"of the bare cross-section, and z0_masked_ohm / "
                f"eps_eff_masked from the same solve with the coat in and "
                f"over the slots (each its own solve, neither a ratio on the "
                f"other). The "
                f"delay follows the same rule "
                f"(delay_basis): eps_eff_masked / delay_masked_ps are the "
                f"line's and skew_ps is taken on them; eps_eff / delay_ps stay "
                f"bare copper. A net under a solder-mask opening (mask_openings) "
                f"is two sections and no figure is blended: mask_open_length_mm "
                f"reads z0_ohm, mask_covered_length_mm reads z0_masked_ohm, "
                f"impedance_basis names the LONGER section — the one the "
                f"verdict is taken on — other_section carries the shorter "
                f"one's verdict, and delay_line_ps is the sum of the two "
                f"sections' delays")}


def _net_reading(geo: dict, width_mm: float, gap: float | None
                 ) -> tuple[float, float, float, dict]:
    """``(bare Z0, the line's Z0, eps_eff, the basis keys)`` of one net. The
    line's impedance is the masked figure where the stackup declares a mask
    (SR-3120) — for a grounded-coplanar trace too (SR-3304, its own solve)."""
    z0, eps_eff = _z0_for(geo, width_mm, gap)
    if gap and geo["kind"] == "microstrip":
        reading = coplanar_reading(geo, width_mm, gap)
        return z0, reading["line_ohm"], eps_eff, reading_fields(reading)
    reading = line_reading(geo, width_mm)
    return z0, reading["line_ohm"], eps_eff, reading_fields(reading)


def _open_section(row_basis: dict, cov: dict | None, total_mm: float, z0: float,
                  line: float, target: float, tolerance_pct: float
                  ) -> tuple[float, float, dict]:
    """``(the line's Z0, the open length, the section keys)`` of a net whose
    stackup declares a mask, read against the board's mask openings (SR-3150).

    The open length is bare copper and the rest is under the mask: two
    sections, two figures. The headline — ``impedance_basis`` and with it
    ``deviation_pct`` / ``within_tolerance`` / ``suggested_width_mm`` — is the
    figure of the LONGER section (the masked one on a tie); a ``"mixed"`` net
    carries the shorter one as ``other_section`` with its own verdict. Mutates
    ``row_basis['impedance_basis']`` when the open section is the longer."""
    if row_basis.get("impedance_basis") != BASIS_MASKED or line is None:
        return line, 0.0, {}
    keys = section_keys(cov)
    open_mm = open_length_mm(cov)
    if open_mm <= 0:
        return line, 0.0, keys
    rest_mm = max(total_mm - open_mm, 0.0)
    open_leads = open_mm > rest_mm
    if keys["mask_coverage"] == "mixed":
        other_z0, other_len = (line, rest_mm) if open_leads else (z0, open_mm)
        keys["other_section"] = {
            "basis": BASIS_MASKED if open_leads else BASIS_BARE,
            "length_mm": round(other_len, 3),
            "z0_ohm": round(other_z0, 2),
            "deviation_pct": round((other_z0 - target) / target * 100.0, 1),
            "within_tolerance":
                abs(other_z0 - target) / target * 100.0 <= tolerance_pct,
        }
    if open_leads:
        row_basis["impedance_basis"] = BASIS_BARE
        line = z0
    return line, open_mm, keys


def _suggested_width(geo: dict, target: float, gap: float | None) -> float | None:
    """The width that would hit ``target`` — ``None`` when that width is itself
    outside the model's range (no figure rather than an unvalidated one). On an
    outer layer with a declared mask it is the width whose MASKED impedance is
    ``target`` (SR-3120); so is a grounded-coplanar trace's, at its slot (SR-3304:
    the caller strips the mask from ``geo`` when the row's basis is bare)."""
    if gap and geo["kind"] == "microstrip":
        if geometry_mask(geo) is None:
            width = coplanar_mask.solve_bare_width(
                target, gap, geo["height_mm"], geo["copper_thickness_mm"], geo["eps_r"])
            return None if width is None else round(width, 3)
        width = coplanar_mask.solve_masked_width(target, *_coplanar_mask_args(geo, gap))
        if width is None or coplanar_mask_out_of_range(geo, round(width, 3), gap):
            return None
        return round(width, 3)
    width = round(solve_width_for_geometry(geo, target), 3)
    if geometry_out_of_range(geo, width):
        return None
    try:
        hit = abs(line_z0_for(geo, width) / target - 1.0) < 0.02
    except OutsideModelRange:
        return None
    return width if hit else None     # the bracket ended short of the target


def _pair_reading(geo: dict, width_mm: float, spacing_mm: float) -> dict:
    """The Zdiff keys of a ``diff_pairs`` entry — a refusal (``z0_diff_ohm:
    None`` + ``status`` + ``reason``) outside the pair model's range."""
    out = {"spacing_mm": spacing_mm, "model": geometry_model(geo, differential=True)}
    try:
        reading = line_reading(geo, width_mm, spacing_mm)
        out["z0_diff_ohm"] = round(reading["z0_diff_ohm"], 2)
        out.update(reading_fields(reading))
    except OutsideModelRange as exc:
        out.update(z0_diff_ohm=None, status=exc.status, reason="; ".join(exc.reasons))
    return out


def _pair_opening(entry: dict, rp: dict, rn: dict) -> dict:
    """What a pair entry adds when a leg runs under a mask opening (SR-3150):
    each such leg's open length, and the bare-copper Zdiff as the basis when
    the open section is the longer one of BOTH legs."""
    opened = {r["net"]: r["mask_open_length_mm"] for r in (rp, rn)
              if r.get("mask_open_length_mm")}
    if not opened or entry.get("impedance_basis") != BASIS_MASKED:
        return {}
    out: dict = {"mask_open_length_mm": opened}
    if all(r.get("impedance_basis") == BASIS_BARE for r in (rp, rn)):
        out["impedance_basis"] = BASIS_BARE
    return out


def _report_pairs(names: list[str], recorded: RecordedPairs
                  ) -> list[tuple[tuple[str, str], PairTarget | None]]:
    """The pairs to report: the recorded ones, then each polarity-named pair
    that shares no net with them."""
    legs = recorded.legs
    return [(t.pair, t) for t in recorded.pairs] + [
        (p, None) for p in find_diff_pairs(names) if not legs.keys() & set(p)]


def _diff_pairs_report(nets_report: list[dict], name_to_id: dict[str, int], stackup: list,
                       diff_spacing_mm: float | None, *, pcb: tuple, targets: dict,
                       tolerance_pct: float, warnings: list[str], **overrides
                       ) -> tuple[list[dict], list[bool], list[dict]]:
    """``(the diff_pairs entries, the recorded pairs' verdicts, their
    not_checked rows)``. An entry is a pair's legs, its skew on the lines' own
    delays and, with a recorded target or ``diff_spacing_mm``, its measured
    coupling and Zdiff; a recorded target adds the verdict (#687) and takes the
    single-ended one off the legs ``targets`` does not name. ``pcb`` is the
    board's ``(path, tracks)``; ``warnings`` is added to."""
    path, tracks = pcb
    recorded = recorded_pairs(path, list(name_to_id))
    report_by_net = {r["net"]: r for r in nets_report}
    diff_report: list[dict] = []
    for (pos, neg), target in _report_pairs(list(name_to_id), recorded):
        rp, rn = report_by_net.get(pos), report_by_net.get(neg)
        if rp is None or rn is None:
            continue
        entry: dict = {
            "pair": [pos, neg],
            "legs": [
                {"net": pos, "z0_ohm": rp["z0_ohm"], "length_mm": rp["length_mm"]},
                {"net": neg, "z0_ohm": rn["z0_ohm"], "length_mm": rn["length_mm"]},
            ],
            "length_skew_mm": round(abs(rp["length_mm"] - rn["length_mm"]), 3),
            **_skew_keys([rp, rn]),
        }
        geo = _resolve_geometry(stackup, rp["layer"], **overrides)
        if geo is not None:
            keys, notes = coupling_entry(
                tracks, (name_to_id[pos], name_to_id[neg]), target, diff_spacing_mm,
                lambda gap, geo=geo, width=rp["width_mm"]: _pair_reading(geo, width, gap))
            entry.update(keys)
            entry.update(_pair_opening(entry, rp, rn))
            warnings += [f"pair {pos} / {neg}: {n}" for n in notes]
            if target is not None and keys:
                grade_pair(entry, target, tolerance_pct)
                hold_pair(entry, target, tolerance_pct, (rp, rn), lambda layer, width, gap: (
                    None if (g := _resolve_geometry(stackup, layer, **overrides)) is None
                    else _pair_reading(g, width, gap)))
        diff_report.append(entry)
    verdicts, not_checked, said = pair_findings(diff_report, recorded)
    warnings += said
    ungrade_legs([r for r in nets_report if r["net"] not in targets], recorded)
    return diff_report, verdicts, not_checked


def _section_reading(geo: dict | None, width: float, gap: float | None, bare: bool,
                     target: float, tolerance_pct: float) -> dict | None:
    """The figure and verdict of one (layer, width) of a net (#861); ``None`` where
    the stackup has no geometry for the layer. ``bare``: the net's figure is the
    bare-copper one, for a solder-mask opening over it."""
    if geo is None:
        return None
    if bare:
        geo = {**geo, "mask": None}
    try:
        z0, line, _eps, basis = _net_reading(geo, width, gap)
    except OutsideModelRange as exc:
        return {"z0_ohm": None, "deviation_pct": None, "within_tolerance": False,
                "status": exc.status, "reason": "; ".join(exc.reasons)}
    dev = (line - target) / target * 100.0
    within = abs(dev) <= tolerance_pct
    return {"z0_ohm": round(z0, 2), **basis, "deviation_pct": round(dev, 1),
            "within_tolerance": within,
            **({} if within else {"suggested_width_mm": _suggested_width(geo, target, gap)})}


def _grade_keys(grade: LineGrade, ref: Reference, *, refused: bool) -> dict:
    """What the whole-net grade adds to a net's row, its verdict included. A net
    with no figure at all (``refused``) stays failed, for its own reason."""
    out = ref.keys()
    if grade.sections:
        out["sections"] = grade.sections
    if refused:
        return out
    out["within_tolerance"] = grade.within
    if grade.reason:
        out["reason"] = grade.reason
    if grade.within is None and not ref.holds:
        out["status"] = MISSING_PLANE
    elif note := ref.notes():
        out["reference_note"] = note
    return out


def _whole_net(pcb: dict, pours: PourCopper, stackup: list, net_id: int,
               headline: tuple[str, float], within: bool | None, read) -> dict:
    """The row keys of a net graded on all of its copper (:mod:`.line_sections`);
    ``within`` is the ``headline`` section's verdict, ``None`` for a refused one."""
    mine = [t for t in pcb["tracks"] if t.net_id == net_id]
    ref = reference_of(pcb, pours, stackup, mine, net_id)
    return _grade_keys(grade_line(mine, headline, bool(within), read, ref), ref,
                       refused=within is None)


def _grade_messages(rows: list[dict], not_checked: list[dict]) -> list[str]:
    """The warnings of the graded nets; one that got no verdict is added to
    ``not_checked`` too. Past three nets, those that only miss some reference
    copper share one line."""
    said, part = [], []
    for r in rows:
        name = r["net"]
        if r["within_tolerance"] is None:
            not_checked.append({"net": name, "why": f"net {name!r} not graded: {r['reason']}"})
            said.append(not_checked[-1]["why"])
            continue
        if "sections" in r and r.get("reason"):
            said.append(f"net {name!r} ({r['length_mm']:g} mm, headline {r['width_mm']:g} mm "
                        f"on {r['layer']}): {r['reason']}")
        if "reference_note" in r:
            part.append(f"net {name!r}: {r['reference_note']}")
    if len(part) > 3:
        said.append(
            f"{len(part)} nets have reference copper missing or changing under part of "
            f"their length (reference_coverage / reference_note on each), e.g. {part[0]}")
        return said
    return said + part


def _worst(rows: list[dict]) -> dict | None:
    """The graded net furthest off its target, on the section that is."""
    worst = max((r for r in rows if r["within_tolerance"] is not None
                 and r["z0_ohm"] is not None),
                key=lambda r: abs(furthest_off(r)["deviation_pct"]), default=None)
    if worst is None:
        return None
    at = furthest_off(worst)
    return {
        "net": worst["net"], "z0_ohm": at["z0_ohm"],
        **{k: at[k] for k in ("z0_masked_ohm", "impedance_basis", "mask_coverage")
           if k in at},
        **({} if at is worst else {k: at[k] for k in ("layer", "width_mm", "length_mm")}),
        "target_ohm": worst["target_ohm"],
        "deviation_pct": at["deviation_pct"],
        "within_tolerance": worst["within_tolerance"]}


# --- public analyses -------------------------------------------------------


def _ungraded(asked: list[str], nets_report: list[dict], routed: set[str]) -> list[dict]:
    """``not_checked`` rows for the board nets ``asked`` about by name that the
    report holds no row for."""
    got = {r["net"] for r in nets_report}
    return [{"net": n, "why": f"net {n!r} " + (
                "is routed but was not graded: a power net with no target, or no "
                "stackup geometry for its layer" if n in routed else "is unrouted")}
            for n in dict.fromkeys(asked) if n not in got]


def _check_inputs(targets, default_target_ohm, tolerance_pct, diff_spacing_mm,
                  coplanar_gaps) -> None:
    """The caller's targets and gaps. A target of -50 was graded by its magnitude (#845)."""
    check_net_figures("targets", targets, "ohm")
    check_net_figures("coplanar_gaps", coplanar_gaps, "mm")
    number(default_target_ohm, "default_target_ohm", above=0, unit="ohm")
    number(tolerance_pct, "tolerance_pct", 0, unit="%")
    if diff_spacing_mm is not None:
        number(diff_spacing_mm, "diff_spacing_mm", above=0, unit="mm")


def analyze_impedance(
    pcb_path: Path | str,
    *,
    targets: Optional[dict[str, float]] = None,
    default_target_ohm: float = DEFAULT_TARGET_Z0_OHM,
    tolerance_pct: float = DEFAULT_TOLERANCE_PCT,
    diff_spacing_mm: Optional[float] = None,
    dielectric_height_mm: Optional[float] = None,
    dielectric_eps_r: Optional[float] = None,
    copper_thickness_mm: Optional[float] = None,
    coplanar_gaps: Optional[dict[str, float]] = None,
    include_power: bool = False,
) -> dict:
    """Per-net controlled-impedance check on a routed board.

    For every routed signal net, picks the dominant routed layer + width,
    classifies it microstrip / stripline from the ``(stackup)``, and computes Z0 +
    εeff + propagation delay; the row's own keys are that section's. ``targets``
    overrides the per-net target impedance; otherwise ``default_target_ohm``
    applies. Power / ground nets are skipped unless ``include_power`` or an
    explicit target is given.

    The verdict is on the whole net (#861, :mod:`.line_sections`). Drawn with more
    than one (layer, width), it carries ``sections`` — each one's length, longest
    run and its two ends, Z0 and verdict — and one out of tolerance over a run of
    more than 2 mm fails the net (``reason``). A shorter run is a
    pad escape: listed with ``graded: False``. ``grading_floor`` states the rule.
    ``reference_coverage`` is the share of the net with pour copper on the layer(s)
    the model takes as its plane; where that is missing for more than the floor the
    figure does not hold: ``within_tolerance: None``, ``status:
    "reference_plane_missing"`` and a ``not_checked`` row. A smaller hole is a
    ``reference_note`` and a warning.

    Differential pairs (detected by polarity-token naming) are reported as a group
    with each leg's Z0 + the routed-length skew between them. A pair whose class
    records a target (the ``.kicad_dru`` / ``.kicad_pro`` beside the board, #687)
    is graded on it: its gap and coupled length are measured from the copper
    (``measured_gap_mm``, ``coupled_fraction``, ``uncoupled_length_mm``), its
    Zdiff is read at that gap, and a pair that is not coupled has ``status:
    "not_coupled"``, no Zdiff and ``within_tolerance: False``; one with no plane
    under a leg, or a leg partly at a width that reads out of tolerance, is
    ``None`` with a ``reason``. Its legs then carry ``graded_as_pair`` and no
    single-ended verdict, unless ``targets`` names them. ``diff_spacing_mm`` is
    the gap to look for on a pair with no recorded target: the same measurement
    and the same refusal, without a verdict. A board with no stackup is solved on
    the emitter's default stack (``stackup_source: "assumed_default"`` + a
    warning, SR-2554) unless the caller passes ``dielectric_height_mm`` +
    ``dielectric_eps_r`` (+ optional ``copper_thickness_mm``) to model every net
    as microstrip over that layer (``stackup_source: "argument"``).

    ``coplanar_gaps`` (SR-497) maps net name → coplanar gap in mm, switching that
    net to the grounded-coplanar-waveguide model (``kind: "coplanar"``, and
    ``suggested_width_mm`` solved on the same model). It must be supplied
    rather than inferred: nothing in the stackup says a trace is flanked by
    same-layer ground, and recovering that from the routed polygons is a
    separate problem. Use it for the 2-layer 50 Ω case where microstrip would
    demand an unroutable 2.8 mm of width. Its ``z0_ohm`` / ``eps_eff`` are a
    2-D boundary-element solve of the bare cross-section (SR-3331; the report's
    ``coplanar_model`` names it, its accuracy and its range), and under a
    declared solder mask ``z0_masked_ohm`` / ``eps_eff_masked`` are the same
    solve of the coated cross-section (SR-3304, ``mask_model``; not a ratio on
    ``z0_ohm``). A slot or a trace outside the solve's range is refused
    like any other net below; so is copper of no thickness.

    A net whose cross-section is outside its model's validated range is listed
    with ``z0_ohm: None``, ``status: "outside_model_range"`` and a ``reason``
    (SR-3037); it counts as NOT within tolerance and is named in
    ``outside_model_range``.

    ``targets`` / ``coplanar_gaps`` keys find a net with or without its leading
    ``/``. A key that finds none, a second key for one net with another value, a
    gap that was not used (the line is not on an outer layer), a named net with
    no graded row, and a signal net whose stackup geometry cannot be resolved
    are listed in ``not_checked``
    (``{net, why}``, #636); ``all_within_tolerance`` is then ``None`` unless a
    graded net fails, and ``None`` when no net was graded.

    Returns ``{ok, nets: [...], diff_pairs: [...], all_within_tolerance,
    not_checked, worst, outside_model_range, warnings}``.
    """
    _check_inputs(targets, default_target_ohm, tolerance_pct, diff_spacing_mm, coplanar_gaps)
    pcb = _parse_pcb(pcb_path)
    tracks, net_names = pcb["tracks"], pcb["net_names"]
    name_to_id = {name: nid for nid, name in net_names.items()}
    stackup, stack_prov, warnings = _analysis_stackup(
        pcb_path, dielectric_height_mm, dielectric_eps_r, copper_thickness_mm)
    targets, not_checked = by_board_net("targets", targets, name_to_id)
    gaps, unknown = by_board_net("coplanar_gaps", coplanar_gaps, name_to_id)
    not_checked += unknown

    routed_ids = {t.net_id for t in tracks if t.width_mm > 0}
    pours = PourCopper(pcb, lambda z: z.net_id)     # one on no net carries no return
    nets_report: list[dict] = []
    no_geometry: list[str] = []
    coverage = mask_coverage(pcb_path, tracks, stackup, net_names)

    for net_id in sorted(routed_ids):
        name = net_names.get(net_id, f"net{net_id}")
        if not name:
            continue
        has_target = name in targets
        if not has_target and not include_power and _POWER_NET_RE.match(name):
            continue
        geom = _net_geometry(tracks, net_id)
        if geom is None:
            continue
        geo = _resolve_geometry(
            stackup, geom["dominant_layer"],
            height_mm=dielectric_height_mm, eps_r=dielectric_eps_r,
            thickness_mm=copper_thickness_mm,
        )
        if geo is None:
            warnings.append(
                f"net {name!r}: cannot resolve stackup geometry for layer "
                f"{geom['dominant_layer']!r} — pass dielectric_height_mm + "
                f"dielectric_eps_r to model it as microstrip"
            )
            if has_target or not _POWER_NET_RE.match(name):
                no_geometry.append(name)
            continue
        width = geom["dominant_width_mm"]
        gap = gaps.get(name)
        is_coplanar = bool(gap) and geo["kind"] == "microstrip"
        target = targets.get(name, default_target_ohm)
        refusal: OutsideModelRange | None = None
        basis: dict = {}
        try:
            z0, line, eps_eff, basis = _net_reading(geo, width, gap)
        except OutsideModelRange as exc:
            refusal, z0, line, eps_eff = exc, None, None, _fallback_eps_eff(geo, width)
            warnings.append(
                f"net {name!r}: no impedance figure for a {width:g} mm "
                f"{'coplanar' if is_coplanar else geo['kind']} on "
                f"{geom['dominant_layer']} — {exc}")
        # SR-3150: under a mask opening the line is bare copper.
        line, open_mm, sect = _open_section(
            basis, coverage.net(net_id) if coverage is not None else None,
            geom["total_length_mm"], z0, line, target, tolerance_pct)
        bare_leads = open_mm > 0 and basis["impedance_basis"] == BASIS_BARE
        # SR-3120: the verdict is on the LINE's impedance — the masked figure
        # where the stackup declares a mask (``impedance_basis``).
        within = (line is not None
                  and abs(line - target) / target * 100.0 <= tolerance_pct)
        delay_ps_per_mm = propagation_delay_ps_per_mm(eps_eff)
        nets_report.append({
            "net": name,
            "kind": "coplanar" if is_coplanar else geo["kind"],
            "layer": geom["dominant_layer"],
            "width_mm": width,
            "height_mm": round(geo["height_mm"], 4),
            "eps_r": round(geo["eps_r"], 3),
            "z0_ohm": None if z0 is None else round(z0, 2),
            **basis,
            "status": "ok" if refusal is None else refusal.status,
            **({} if refusal is None else {"reason": "; ".join(refusal.reasons)}),
            "target_ohm": target,
            "deviation_pct": (None if line is None
                              else round((line - target) / target * 100.0, 1)),
            "within_tolerance": within,
            "eps_eff": round(eps_eff, 3),
            "delay_ps_per_mm": round(delay_ps_per_mm, 4),
            "length_mm": round(geom["total_length_mm"], 3),
            "delay_ps": round(geom["total_length_mm"] * delay_ps_per_mm, 2),
            **_delay_keys(geo, width, eps_eff, geom["total_length_mm"], gap, open_mm),
            **sect,
            "suggested_width_mm": (
                None if within else _suggested_width(
                    {**geo, "mask": None} if bare_leads or (
                        is_coplanar and basis.get("impedance_basis") == BASIS_BARE)
                    else geo, target, gap)),
            "multi_layer": geom["layer_count"] > 1,
            **_whole_net(
                pcb, pours, stackup, net_id, (geom["dominant_layer"], width),
                None if refusal is not None else within,
                lambda layer, w, gap=gap, bare=bare_leads, target=target: _section_reading(
                    _resolve_geometry(stackup, layer, height_mm=dielectric_height_mm,
                                      eps_r=dielectric_eps_r,
                                      thickness_mm=copper_thickness_mm),
                    w, gap, bare, target, tolerance_pct)),
        })

    diff_report, pair_verdicts, pairs_not_checked = _diff_pairs_report(
        nets_report, name_to_id, stackup, diff_spacing_mm, pcb=(pcb_path, tracks),
        targets=targets, tolerance_pct=tolerance_pct, warnings=warnings,
        height_mm=dielectric_height_mm, eps_r=dielectric_eps_r,
        thickness_mm=copper_thickness_mm)

    checked = [r for r in nets_report if r["net"] in targets
               or not ("graded_as_pair" in r or _POWER_NET_RE.match(r["net"]))]
    not_checked += [
        {"net": r["net"], "why": f"coplanar_gaps: the gap of net {r['net']!r} was not "
         f"used: its line on {r['layer']} was graded as a {r['kind']}"}
        for r in nets_report if gaps.get(r["net"]) is not None and r["kind"] != "coplanar"
    ] + _ungraded([*targets, *gaps, *no_geometry], nets_report,
                  {net_names.get(i) for i in routed_ids}) + pairs_not_checked
    warnings += [n["why"] for n in not_checked if n["net"] not in no_geometry]
    warnings += _grade_messages(checked, not_checked)
    return {
        "ok": True,
        "pcb": str(pcb_path),
        "model": "hammerstad_jensen_microstrip / offset_stripline_bem",
        **({"coplanar_model": coplanar_mask.bare_model_block()}
           if any(r["kind"] == "coplanar" for r in nets_report) else {}),
        **_mask_summary(stackup),
        **({} if coverage is None else {"mask_openings": coverage.summary(
            [r["net"] for r in nets_report if "mask_coverage" in r])}),
        "outside_model_range": [r["net"] for r in checked if r["z0_ohm"] is None],
        "has_stackup": stack_prov["stackup_source"] == STACKUP_SOURCE_BOARD,
        **stack_prov,
        "default_target_ohm": default_target_ohm,
        "tolerance_pct": tolerance_pct,
        "grading_floor": GRADING_FLOOR,
        "nets": nets_report,
        # the rows the verdict is made of: a power net is measured and not graded
        "graded_nets": [r["net"] for r in checked if r["within_tolerance"] is not None],
        "diff_pairs": diff_report,
        "all_within_tolerance": roll_up([*(r["within_tolerance"] for r in checked),
                                         *pair_verdicts],
                                        complete=not not_checked),
        "not_checked": not_checked,
        "worst": _worst(checked),
        "warnings": warnings,
    }



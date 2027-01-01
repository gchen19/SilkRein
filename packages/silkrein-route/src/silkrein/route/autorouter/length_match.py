"""Length/time-matched + impedance-controlled + power-neckdown routing
(SR-310 lane 2).

Wraps :meth:`KiCadRoutingToolsBackend.route_pcb` with KRT's SI options —
length/time match groups (trombone meanders), target-Z0 impedance widths, and
wide power routing with pad-entry neck-down — in the repo's standard mutation
contract: DRC before → route → DRC after → structured delta.

KRT applies the matching but its ``JSON_SUMMARY`` reports **routing** stats
only, not achieved skew — so the wrapper closes the loop with the MCP's own
independent measurement (:func:`silkrein.core.analysis.length_match.analyze_length_match`):
each requested group's routed lengths are re-measured off the output board,
converted to electrical delay via per-layer εeff, and graded against the same
tolerance the router was asked for. ``match_report.all_matched`` is the
verification signal; never trust the router's silence.

The ``[["auto"]]`` DDR4 auto-grouping is routed but cannot be independently
verified (KRT doesn't report which groups it formed) — the report says so
instead of guessing.
"""
from __future__ import annotations

import fnmatch
import tempfile
from pathlib import Path
from typing import Any, Optional

from silkrein.core.analysis.length_match import analyze_length_match
from silkrein.core.analysis.net_lookup import resolve_net
from silkrein.core.analysis.pdn_parse import _parse_pcb
from silkrein.core.cli import KiCadCli
from silkrein.core.drc import stage_design_rules

from . import krt_impedance
from ._verify import drc_before_after, ship_routed
from .pin_delay import (
    board_net_names,
    pad_net_names,
    restore_pin_delay,
    stage_pin_delay,
    validate_pin_delay,
)
from .routability import KiCadRoutingToolsBackend

# KRT trombone geometry (length_matching.py): chamfer 0.1 mm, riser =
# amplitude − 2·chamfer — so the smallest length ONE bump can add is
# ≈ 2·(amplitude − 0.2), and the riser needs amplitude > 0.2 to exist.
_KRT_MEANDER_CHAMFER_MM = 0.1
_MIN_MEANDER_AMPLITUDE_MM = 0.25


def _expand_groups(groups: list[list[str]], board_nets: list[str],
                   warnings: list[str]) -> list[list[str]]:
    """Expand fnmatch patterns in match groups against the board's net table
    — KRT expands them when routing, so the independent verifier must grade
    the same nets (an unexpanded glob resolves to nothing in
    ``analyze_length_match`` and silently yields no verdict)."""
    out: list[list[str]] = []
    for g in groups:
        members: list[str] = []
        for pat in g:
            hits = [n for n in board_nets if fnmatch.fnmatch(n, pat)]
            for h in (hits or [pat]):     # literal miss → keep; analyzer warns
                if h not in members:
                    members.append(h)
        if len(members) < 2:
            warnings.append(
                f"match group {g} resolves to {len(members)} board net(s) — "
                "no skew verdict possible for it")
        out.append(members)
    return out


def _retry_amplitude(first_amp: float, worst: Optional[dict]) -> float:
    """The sub-bump rung of the fallback ladder: amplitude sized so ONE bump
    adds ≈ the measured spread (amplitude ≈ spread/2 + 2·chamfer).

    Measured (2026-07-18, emitter fixture): achieved spread is NOT monotone
    in amplitude (0.42 → 0.326, 0.45 → 0.506, 0.5 → 0.123 on the same
    board — bump count changes discretely), so no closed form reliably picks
    the amplitude. Hence the ladder: halving first (the measured winner for
    bump-quantization overshoots), THIS rung only when it is strictly
    tighter — the sub-bump-deficit case where halving provably still
    overshoots. Floored at the smallest workable riser."""
    spread = float((worst or {}).get("length_spread_mm") or 0.0)
    derived = spread / 2.0 + 2 * _KRT_MEANDER_CHAMFER_MM
    return round(max(_MIN_MEANDER_AMPLITUDE_MM,
                     min(first_amp / 2.0, derived)), 4)


def _retry_holds(retry: dict, first: dict) -> bool:
    """Whether a retry's report shows a better board than the first miss: every
    group matched, or nothing measured failed and nothing was left unmeasured
    that the first board had (a member neither run routed keeps ``all_matched``
    at ``None``, #636)."""
    if retry.get("all_matched") is not None:
        return bool(retry["all_matched"])
    # by net where there is one: why it was not measured names a place on the board
    missed, missed_first = ({(n.get("group"), n.get("net") or n["why"])
                             for n in rep.get("not_checked") or ()}
                            for rep in (retry, first))
    return bool(retry.get("groups")) and missed <= missed_first


def route_length_matched(
    pcb: Path | str,
    *,
    out_pcb: Optional[Path | str] = None,
    nets: Optional[list[str]] = None,
    length_match_groups: Optional[list[list[str]]] = None,
    length_match_tolerance_mm: float = 0.1,
    meander_amplitude_mm: float = 1.0,
    time_matching: bool = False,
    time_match_tolerance_ps: float = 1.0,
    pin_delay_ps: Optional[dict] = None,
    impedance_ohms: Optional[float] = None,
    power_nets: Optional[list[str]] = None,
    power_net_widths: Optional[list[float]] = None,
    neckdown_length_mm: Optional[float] = None,
    neckdown_taper_length_mm: Optional[float] = None,
    power_tap_neckdown: bool = True,
    track_width_mm: Optional[float] = None,
    clearance_mm: Optional[float] = None,
    add_teardrops: bool = False,
    board_edge_clearance_mm: Optional[float] = None,
    grid_step_mm: float = 0.05,
    max_ripup: int = 8,
    amplitude_fallback: bool = True,
    verify: bool = True,
    timeout_s: float = 600.0,
    backend=None,
    cli: Optional[KiCadCli] = None,
) -> dict:
    """Route ``nets`` with KRT under SI constraints and return a DRC delta
    plus an independently measured ``match_report``.

    Adaptive meander amplitude (``amplitude_fallback``, default on)
    ---------------------------------------------------------------
    KRT meanders in whole trombone bumps, so one bump at a large amplitude
    can OVERSHOOT a small deficit and KRT still reports success (measured
    2026-07-18: deficit 1.33 mm, one 1.0 mm bump → 9.56 vs target 9.12 mm,
    0.44 mm silent miss; at amplitude 0.5 the same group lands at 0.123 mm —
    while 0.42 and 0.45 land WORSE, so spread-vs-amplitude is non-monotone
    and no closed form picks the amplitude). When the independent
    measurement says a group missed, the wrapper walks a short retry ladder
    — half the amplitude, then the miss-derived sub-bump amplitude when
    strictly tighter — adopting only a retry in which nothing measured fails
    (strict best-of, mirroring ``orchestrator.autoroute``'s
    ``margin_fallback``). ``meander_amplitude_used`` /
    ``amplitude_fallback_used`` record what happened.

    ``impedance_ohms`` routes nets the build solved for that target at the build's
    width; ``impedance_model`` on the result says so, or gives KRT's own width per
    layer beside what this repo reads for it (:mod:`krt_impedance`, #704).

    Returns ``{ok, backend_result, pcb_out, match_report?, drc_delta?, ...}``.
    The input board is never modified; the routed board lands at ``out_pcb``
    (default: sibling ``<stem>.matched.kicad_pcb``).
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
                 else pcb.with_name(f"{pcb.stem}.matched.kicad_pcb"))
    groups = [list(g) for g in (length_match_groups or [])]

    options: dict[str, Any] = {
        "grid_step": grid_step_mm,
        "max_ripup": max_ripup,
        "clearance": clearance_mm,
        "track_width": track_width_mm,
        "impedance": impedance_ohms,
        "length_match_groups": groups,
        "length_match_tolerance": length_match_tolerance_mm,
        "meander_amplitude": meander_amplitude_mm,
        "time_matching": time_matching,
        "time_match_tolerance": time_match_tolerance_ps,
        "power_nets": list(power_nets or []),
        "power_net_widths": list(power_net_widths or []),
        "neckdown_length": neckdown_length_mm,
        "neckdown_taper_length": neckdown_taper_length_mm,
        "power_tap_neckdown": power_tap_neckdown,
        "add_teardrops": add_teardrops,
        "board_edge_clearance": board_edge_clearance_mm,
    }
    geometry, why_not = krt_impedance.build_geometry(     # #704
        pcb, impedance_ohms, nets, differential=False, width_mm=track_width_mm)
    krt_impedance.apply_build_geometry(options, geometry)

    explicit = [g for g in groups if [p.lower() for p in g] != ["auto"]]
    # Expand patterns against the board's net table BEFORE verification so
    # the verifier grades exactly the nets KRT matched (a raw glob would
    # resolve to nothing → all_matched=None → no verdict AND no fallback).
    pattern_warnings: list[str] = []
    verify_groups: list[list[str]] = []
    if explicit:
        board_nets = list(_parse_pcb(pcb)["net_names"].values())
        verify_groups = _expand_groups(explicit, board_nets, pattern_warnings)

    clean_pin, pin_warnings = validate_pin_delay(pin_delay_ps)
    if clean_pin:
        names = board_net_names(pcb)
        unknown_pin = [n for n in clean_pin if resolve_net(n, names) is None]
        for n in unknown_pin:
            pin_warnings.append(f"pin_delay_ps: net {n!r} not on the board — ignored")
        clean_pin = {n: ps for n, ps in clean_pin.items() if n not in unknown_pin}
        pad_names = pad_net_names(pcb)
        no_pads = [n for n in clean_pin if resolve_net(n, pad_names) is None]
        for n in no_pads:
            pin_warnings.append(f"pin_delay_ps: net {n!r} has no pad on the board — ignored")
        clean_pin = {n: ps for n, ps in clean_pin.items() if n not in no_pads}
    if clean_pin and not time_matching:
        pin_warnings.append("pin_delay_ps applies to time_matching=True; "
                            "length-only matching ignores package delay")
        clean_pin = {}

    with tempfile.TemporaryDirectory(prefix="kicad_mcp_lenmatch_") as td:
        workdir = Path(td)
        stage_in = pcb
        if clean_pin:
            staged = workdir / f"{pcb.stem}.pindelay.kicad_pcb"
            changed, staged_warnings = stage_pin_delay(pcb, clean_pin, staged)
            pin_warnings.extend(staged_warnings)
            if changed:
                # KRT reads net classes and custom rules from the files beside
                # its input, under the same stem; without them it falls back to
                # its own default track/clearance.
                stage_design_rules(staged, rules_from=pcb)
                stage_in = staged

        def _attempt(amplitude: float, tag: str):
            """Route + independently measure at one meander amplitude."""
            routed_i = workdir / f"{pcb.stem}.matched.{tag}.kicad_pcb"
            br_i = backend.route_pcb(
                stage_in, routed_i, nets=nets,
                options={**options, "meander_amplitude": amplitude},
                timeout_s=timeout_s)
            report_i = None
            if br_i.ok and verify_groups:
                report_i = analyze_length_match(
                    routed_i, verify_groups,
                    tolerance_mm=(None if time_matching
                                  else length_match_tolerance_mm),
                    tolerance_ps=(time_match_tolerance_ps if time_matching
                                  else None),
                    pin_delay_ps=clean_pin or None)
                if pattern_warnings:
                    report_i.setdefault("warnings", []).extend(pattern_warnings)
            return br_i, routed_i, report_i

        br, routed, report = _attempt(meander_amplitude_mm, "a1")
        result: dict[str, Any] = {
            "ok": bool(br.ok),
            "backend": backend.name,
            "backend_result": br.to_dict(),
            "pcb_in": str(pcb),
            "meander_amplitude_used": meander_amplitude_mm,
            "amplitude_fallback_used": False,
            "pin_delay_ps": clean_pin,
            "pin_delay_warnings": pin_warnings,
            "warnings": [*pin_warnings],
        }
        if not br.ok:
            result["reason"] = br.reason
            return result

        # Verified miss → retry ladder: half amplitude first (measured
        # winner for bump-quantization overshoots), then the miss-derived
        # sub-bump amplitude when it is strictly tighter (the case halving
        # provably cannot close — see _retry_amplitude). Adopt only a retry
        # that holds (_retry_holds); stop at the first hit.
        if (amplitude_fallback and report is not None
                and report.get("all_matched") is False):
            first_worst = report.get("worst") or {}
            ladder = [round(meander_amplitude_mm / 2.0, 4)]
            derived = _retry_amplitude(meander_amplitude_mm, first_worst)
            if derived < ladder[0]:
                ladder.append(derived)
            for i, amp in enumerate(ladder, start=2):
                br_i, routed_i, report_i = _attempt(amp, f"a{i}")
                if (br_i.ok and report_i is not None
                        and _retry_holds(report_i, report)):
                    br, routed, report = br_i, routed_i, report_i
                    result["backend_result"] = br_i.to_dict()
                    result["meander_amplitude_used"] = amp
                    result["amplitude_fallback_used"] = True
                    result["amplitude_fallback_first_worst"] = first_worst
                    break

        if clean_pin:
            restore_pin_delay(pcb, routed, clean_pin)
        krt_impedance.stamp_impedance(result, routed, impedance_ohms, nets, geometry=geometry,
                                      why_not=why_not, stats=br.stats, differential=False)
        if report is not None:
            result["match_report"] = report
        if len(explicit) != len(groups):
            result.setdefault("match_report", {}).setdefault(
                "warnings", []).append(
                "'auto' groups routed but not independently verified — KRT "
                "does not report its auto-grouping; name the groups to verify")

        if verify:
            result.update(drc_before_after(pcb, routed, cli, workdir))

        # Ship board + BOTH rule sidecars so a caller-run DRC reproduces
        # drc_after (shared epilogue with route_diff_pairs).
        result.update(ship_routed(pcb, routed, out_final))

    return result

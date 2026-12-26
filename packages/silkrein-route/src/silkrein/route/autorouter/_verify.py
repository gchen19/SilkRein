"""Shared DRC verification for the router wrappers (SR-310 lanes).

One honest before/after: sidecar ``.kicad_pro`` / ``.kicad_dru`` are staged
beside the routed copy so DRC reads the board's REAL design rules (the
RWL0009A lesson — KiCad-default rules phantom-flag sub-default clearances),
and poured boards are refilled first (kicad-cli DRC is zone-blind on an
unfilled pour).
"""
from __future__ import annotations

import shutil
from pathlib import Path

from silkrein.core.cli import KiCadCli
from silkrein.core.drc import stage_design_rules
from silkrein.core.run_report import no_report_reason, read_report
from silkrein.core.zone_fill_transplant import refill_and_drc

from .orchestrator import _has_copper_pour
from .route_verdict import simple_drc_delta as _simple_drc_delta


def ship_routed(pcb_in: Path, routed: Path, out_final: Path) -> dict:
    """Copy the routed board to its final location with BOTH design-rule
    sidecars (``.kicad_pro`` + ``.kicad_dru``) taken from the input board's
    siblings — the same pair :func:`drc_before_after` stages, so a DRC the
    CALLER runs on the shipped bundle reproduces the reported ``drc_after``
    (shipping only the .kicad_pro loses netclass-tuned / keep-out rules).
    Returns the result keys: ``pcb_out`` + ``pro_out``/``dru_out`` when
    present."""
    out_final.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(routed, out_final)
    keys = {"pcb_out": str(out_final)}
    for ext, key in ((".kicad_pro", "pro_out"), (".kicad_dru", "dru_out")):
        s = pcb_in.with_suffix(ext)
        if s.exists():
            shutil.copy(s, out_final.with_suffix(ext))
            keys[key] = str(out_final.with_suffix(ext))
    return keys


def ship_dru(pcb_in: Path, pcb_out: Path, result: dict) -> None:
    """Ship the input's ``.kicad_dru`` beside the routed board (``dru_out``), so
    a caller's DRC reads the rules ``drc_after`` was graded against (SR-2721)."""
    src, dst = pcb_in.with_suffix(".kicad_dru"), pcb_out.with_suffix(".kicad_dru")
    if src.is_file():
        if dst.resolve() != src.resolve():
            shutil.copy(src, dst)
        result["dru_out"] = str(dst)


def drc_before_after(pcb_in: Path, routed: Path, cli: KiCadCli,
                     workdir: Path) -> dict:
    """DRC ``pcb_in`` (original, in place — its sidecars are already there)
    and ``routed`` (staged + refilled copy); returns
    ``{drc_delta, drc_before, drc_after}``, plus ``drc_unrun`` (why) when the
    after-DRC gave no report."""
    # SR-1202: the rules travel with the routed copy, via the shared primitive.
    stage_design_rules(routed, rules_from=pcb_in)
    before = cli.drc(pcb_in, report_path=workdir / "before.drc.json",
                     schematic_parity=False, rules_from=pcb_in)
    # SR-2718: the untouched pours keep pcb_in's fill; SR-1753 renetted vias ride along.
    after, extra = refill_and_drc(cli, routed, baseline=pcb_in, rules_from=pcb_in,
                                  report_path=workdir / "after.drc.json",
                                  before_report=before.report,
                                  refill=_has_copper_pour(routed))
    return {
        "drc_delta": _simple_drc_delta(read_report(before), read_report(after)),
        "drc_before": read_report(before),
        "drc_after": read_report(after),
        **({"drc_unrun": f"not graded: {why}"} if (why := no_report_reason(after)) else {}),
        **extra,
    }

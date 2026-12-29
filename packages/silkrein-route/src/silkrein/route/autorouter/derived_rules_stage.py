"""``autoroute(derived_rules=True)``: route a staged copy that carries the #446
derived rules, then hand back the caller's board with only new copper on it.

The shape is :func:`~.fanout_stage.route_fanned`'s: stage, hand the copy to the
caller's whole route (any engine), undo what the stage wrote, and grade the
result against the caller's board under the caller's rules.
"""
from __future__ import annotations

import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path

from . import derived_rules as dr
from .route_verdict import came_with_board

_SIDECARS = (".kicad_pro", ".kicad_dru", ".kicad_prl")
#: engines (and ``best`` arms) whose router is held to a pad's ``(clearance …)``:
#: KRT and Trouting read it off the board; Freerouting gets it as a pin
#: clearance class in its DSN (#489, :mod:`pad_clearance_dsn`).
PAD_RULE_READERS = ("krt", "krt_guarded", "trouting", "freerouting", "fr")
_NOT_HELD = ("this router is not known to read a pad's clearance override; "
             "only the via ring reaches it")


def _reads_pad_rule(arm: str) -> bool:
    """Whether EVERY router in ``arm`` reads the pad override. A two-stage arm
    (``trouting_then_fr``) is as blind as its blind stage."""
    return all(part in PAD_RULE_READERS for part in arm.split("_then_"))


def not_held_by(engine: str, best_arms) -> list[dict]:
    if engine == "best" and not best_arms:
        from .engines import DEFAULT_BEST_ARMS
        best_arms = DEFAULT_BEST_ARMS
    arms = list(best_arms) if engine == "best" else [engine]
    return [{"arm": a, "rule": "pad_clearance", "reason": _NOT_HELD}
            for a in arms if not _reads_pad_rule(a)]


def route_with_derived_rules(route: Callable[[str, str], dict], pcb_path: str, out_pcb: str, *,
                             verify: bool = True, engine: str = "freerouting",
                             best_arms=None, cli=None,
                             allow_builtin_rules: bool = False) -> dict | None:
    """Route ``pcb_path`` through ``route(staged_pcb, out_pcb)`` with the derived
    rules staged. Returns ``None`` when the board derives nothing (the caller
    then routes it exactly as before), else the route's result with
    ``derived_rules`` and, under ``verify``, the verdict re-taken on the
    restored board against ``pcb_path``. A ``.kicad_pro`` that cannot be read is refused,
    or with ``allow_builtin_rules`` taken for none, as KiCad takes it."""
    pcb, target = Path(pcb_path).resolve(), Path(out_pcb).resolve()
    stage_dir = target.parent / (target.stem + ".derived_rules_input")
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True)
    staged = stage_dir / pcb.name
    for suffix in _SIDECARS:
        if pcb.with_suffix(suffix).exists():
            shutil.copy2(pcb.with_suffix(suffix), staged.with_suffix(suffix))
    rules = dr.stage(pcb, staged, allow_builtin_rules=allow_builtin_rules)
    if not rules.pad_rules and not rules.via_classes:
        shutil.rmtree(stage_dir)
        return None
    was = target.read_bytes() if target.is_file() else None
    result = route(str(staged), str(target))
    if not isinstance(result, dict):
        result = {"ok": False, "stage": "route", "result": result}
    report = {**rules.summary(), "staged_pcb": str(staged),
              "not_held": not_held_by(engine, best_arms)}
    result["derived_rules"] = report
    result["pcb_in"] = str(pcb)
    out = Path(result.get("pcb_out") or result.get("out_pcb") or target)
    came = came_with_board(result)
    # an earlier route's board that is still there is neither rewritten nor graded
    if out.is_file() and (came or out != target or out.read_bytes() != was):
        text, report["pads_restored"] = dr.restore_pad_clearances(
            out.read_text(errors="replace"), rules)
        out.write_text(text)
        # the routed board ships beside the caller's project, never the staged one
        for suffix in (".kicad_pro", ".kicad_dru"):
            if pcb.with_suffix(suffix).exists():
                shutil.copy2(pcb.with_suffix(suffix), out.with_suffix(suffix))
        if verify and came:
            from silkrein.core.cli import KiCadCli

            from .engines import grade_routed
            with tempfile.TemporaryDirectory(prefix="derived_rules_grade_") as td:
                result.update(grade_routed(pcb, out, cli or KiCadCli(), workdir=Path(td)))
    return result

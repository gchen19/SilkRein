"""SR-2802's confirming trace as a post-route step for every engine (SR-2888).

SR-2802 added the thin confirming trace (:mod:`.pour_confirm`) to the KRT arm
only (``route_krt(krt_options={"confirm_pour_traces": ...})``). This module is
the same step for a board some other engine produced — the Freerouting path
(:func:`.orchestrator.autoroute`), the ``krt_then_fr`` finish and so every
``best`` arm: lay the trace on the routed board in place, then re-grade, so the
verdict (``drc_delta``, ``unconnected_after``, ``drc_clean``, the ``best``
selection key) covers the copper that ships.

Off unless asked. The option is ``True`` (the board's ``min_track_width``) or
a width in mm; ``None`` / ``False`` is off.
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any


def confirm_option(opt: Any) -> bool | float | None:
    """Normalise a confirm option: ``None`` / ``False`` → ``None`` (off),
    ``True`` → ``True``, a positive number → that width in mm. Anything else
    is refused before a router runs."""
    if opt is None or opt is False:
        return None
    if opt is True:
        return True
    if isinstance(opt, (int, float)) and opt > 0:
        return float(opt)
    msg = f"confirm_pour_traces must be True, a width in mm (> 0) or off, got {opt!r}"
    raise ValueError(msg)


def confirm_width(opt: Any) -> float | None:
    """The width an option names, or ``None`` for the board's own minimum."""
    return float(opt) if isinstance(opt, (int, float)) and not isinstance(opt, bool) else None


def confirm_routed(result: dict, pcb_in: Path | str, opt: Any, *, cli=None,
                   backend=None, regrade: bool = True) -> dict:
    """Lay the confirming trace on ``result["pcb_out"]`` in place (graded under
    ``pcb_in``'s rules) and report it under ``result["pour_confirm"]``.

    With ``regrade`` and a graded result (``drc_after`` present), a run that
    kept any confirming copper re-grades the board against ``pcb_in`` with
    :func:`.engines.grade_routed`. A result that is not ``ok`` is returned
    untouched. Mutates and returns ``result``."""
    opt = confirm_option(opt)
    if not opt or not isinstance(result, dict) or not result.get("ok"):
        return result
    out = result.get("pcb_out")
    if not out or not Path(out).is_file():
        result["pour_confirm"] = {"checked": False, "reason": "the route wrote no board"}
        return result
    from .pour_confirm import confirm_pour_nets
    if cli is None:
        from silkroute.core.cli import KiCadCli
        cli = KiCadCli()
    pcb_in = Path(pcb_in)
    block = confirm_pour_nets(out, None, out_pcb=out, rules_from=pcb_in,
                              width_mm=confirm_width(opt), backend=backend, cli=cli)
    result["pour_confirm"] = block
    if block.get("unconfirmed"):
        result.setdefault("warnings", []).append(
            f"pour confirm: no thin trace joins {block['unconfirmed']} at the "
            "board's rules — those nets rely on the zone fill alone; see pour_confirm")
    if regrade and block.get("confirmed") and result.get("drc_after") is not None:
        from .engines import grade_routed
        with tempfile.TemporaryDirectory(prefix="kicad_mcp_pour_regrade_") as td:
            result.update(grade_routed(pcb_in, Path(out), cli, workdir=Path(td)))
    return result


__all__ = ["confirm_option", "confirm_routed", "confirm_width"]

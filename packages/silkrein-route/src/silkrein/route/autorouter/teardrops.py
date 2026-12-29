"""Teardrops on a board that is already routed, whoever routed it — issue #706.

The pair, length and plane tools take ``add_teardrops``, which writes KiCad's teardrop
settings onto the pads of the board KiCadRoutingTools routed. ``autoroute`` never went that
way, so its boards had none. :func:`add_teardrops` is the same step on its own: it needs no
router.

A pad or via only carries the *settings*. KiCad draws the copper from them, as small zones
marked ``(attr (teardrop …))``, whenever it refills the zones of a board it saves; a second
refill draws them again rather than twice. So the step is: write the settings on a copy,
have KiCad refill and save it, count what it drew, and run DRC on it.
"""
from __future__ import annotations

import re
import shutil
import tempfile
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from silkrein.core import sexpr
from silkrein.core.cli import KiCadCli
from silkrein.core.drc import stage_design_rules
from silkrein.core.pad_copper import _balanced_end
from silkrein.core.run_report import no_report_reason, read_report

from ._verify import ship_routed
from .route_verdict import simple_drc_delta

#: KiCad 10's own defaults, as it writes them for a pad switched on in the editor.
SETTINGS = ("(teardrops (best_length_ratio 0.5) (max_length 1) (best_width_ratio 1) "
            "(max_width 2) (curved_edges no) (filter_ratio 0.9) (enabled yes) "
            "(allow_two_segments yes) (prefer_zone_connections yes))")

_ITEM = re.compile(r'\((?:pad|via)\s')
_OLD = re.compile(r"\s*\(teardrops\b")
_DRAWN = re.compile(r"\(attr\s*\(teardrop\b")


def drawn_teardrops(text: str) -> int:
    """The teardrops KiCad has drawn in a board's text."""
    return len(_DRAWN.findall(text))


def _net_of(node: list, names: dict[int, str]) -> str:
    net = sexpr.first(node, "net")
    if net is None or len(net) < 2:
        return ""
    if len(net) > 2:
        return str(net[2])
    return names.get(net[1], "") if isinstance(net[1], int) else str(net[1])


def enable_teardrops(text: str, *, vias: bool = True,
                     skip_nets: list[str] | None = None) -> tuple[str, dict]:
    """``text`` with :data:`SETTINGS` on every pad (and via) that is on a net, except the
    nets matching a ``skip_nets`` pattern; settings already there are replaced, and on a
    skipped item left alone. Returns ``(text, {pads, vias, skipped})``."""
    names = {int(n[1]): str(n[2]) for n in sexpr.find_all(sexpr.loads(text), "net")
             if len(n) > 2 and isinstance(n[1], int)}
    counts = {"pads": 0, "vias": 0, "skipped": 0}
    out, at = [], 0
    for m in _ITEM.finditer(text):
        start = m.start()
        if start < at:
            continue
        kind = "pads" if text.startswith("(pad", start) else "vias"
        if kind == "vias" and not vias:
            continue
        end = _balanced_end(text, start)
        block = text[start:end]
        node = sexpr.loads(block)
        if node and isinstance(node[0], list):
            node = node[0]
        if sexpr.first(node, "at") is None or sexpr.first(node, "size") is None:
            continue                       # the words inside a text, not an item
        net = _net_of(node, names)
        if not net:
            continue
        if any(fnmatchcase(net, p) for p in skip_nets or ()):
            counts["skipped"] += 1
            continue
        old = _OLD.search(block)
        if old:
            block = block[:old.start()] + block[_balanced_end(block, block.index(
                "(", old.start())):]
        out += [text[at:start], block[:-1].rstrip(), " ", SETTINGS, ")"]
        counts[kind] += 1
        at = end
    return "".join([*out, text[at:]]), counts


def _refilled_drc(cli, board: Path, pcb: Path, report: Path):
    """KiCad's refill of ``board`` in place, then its DRC, both under ``pcb``'s rules."""
    stage_design_rules(board, rules_from=pcb)
    fill = cli.refill_zones(board, rules_from=pcb)
    if not fill.ok:
        return fill, None
    return fill, cli.drc(board, report_path=report, schematic_parity=False, rules_from=pcb)


def add_teardrops(
    pcb: Path | str,
    *,
    out_pcb: Path | str | None = None,
    vias: bool = True,
    skip_nets: list[str] | None = None,
    cli: KiCadCli | None = None,
) -> dict:
    """Give a routed board teardrops and return a DRC delta.

    The input is not touched: the board lands at ``out_pcb`` (default sibling
    ``<stem>.teardrops.kicad_pcb``) with its rule sidecars. ``drc_before`` is of the input
    refilled the same way, so the delta is the teardrops' alone.

    Returns ``{ok, pcb_out, teardrops: {drawn, drawn_before, pads, vias, skipped},
    drc_delta, drc_before, drc_after}``. ``ok`` is ``False`` with a ``reason`` when KiCad
    drew none, a DRC gave no report, or the board got worse; except in the first case the
    board is still written, to look at."""
    pcb = Path(pcb).resolve()
    if not pcb.exists():
        return {"ok": False, "reason": f"{pcb} does not exist"}
    cli = cli or KiCadCli()
    final = (Path(out_pcb).resolve() if out_pcb
             else pcb.with_name(f"{pcb.stem}.teardrops.kicad_pcb"))
    if final == pcb:
        return {"ok": False, "reason": "out_pcb is the input board; name another file"}
    source = pcb.read_text(encoding="utf-8")
    text, counts = enable_teardrops(source, vias=vias, skip_nets=skip_nets)

    with tempfile.TemporaryDirectory(prefix="silkrein_teardrops_") as td:
        plain, done = Path(td) / "before.kicad_pcb", Path(td) / "after.kicad_pcb"
        shutil.copy(pcb, plain)
        done.write_text(text, encoding="utf-8")
        _, before = _refilled_drc(cli, plain, pcb, Path(td) / "before.drc.json")
        fill, after = _refilled_drc(cli, done, pcb, Path(td) / "after.drc.json")
        if not fill.ok:
            return {"ok": False, "pcb_in": str(pcb),
                    "reason": f"KiCad could not refill the board: {fill.stderr[-300:]}"}
        drawn = drawn_teardrops(done.read_text(encoding="utf-8"))
        result: dict[str, Any] = {
            "ok": True, "pcb_in": str(pcb),
            "teardrops": {"drawn": drawn, "drawn_before": drawn_teardrops(source), **counts},
        }
        if not drawn:
            return {**result, "ok": False,
                    "reason": "KiCad drew no teardrop: no track ends on a pad or via that "
                              "may have one, or none has room. No board was written"}
        reports = [read_report(r) if r is not None else None for r in (before, after)]
        result |= {"drc_delta": simple_drc_delta(*reports), "drc_before": reports[0],
                   "drc_after": reports[1]}
        reason = _worse(before, after, reports, fill)
        if reason:
            result |= {"ok": False, "reason": reason}
        result |= ship_routed(pcb, done, final)
    return result


def _errors(report: dict) -> tuple[int, int]:
    return (len(report.get("unconnected_items", [])),
            sum(v.get("severity") == "error" for v in report.get("violations", [])))


def _worse(before, after, reports: list, fill) -> str | None:
    """Why the teardropped board may not be used, or ``None``."""
    for name, res in (("before", before), ("after", after)):
        why = "the refill failed" if res is None else no_report_reason(res)
        if why:
            return f"not graded, no DRC of the board {name}: {why}"
    if getattr(fill, "renetted_vias", None):
        return f"the refill moved {len(fill.renetted_vias)} via(s) to another net"
    was, now = _errors(reports[0]), _errors(reports[1])
    if now[0] > was[0] or now[1] > was[1]:
        return (f"DRC is worse with the teardrops: {was[0]} unconnected and {was[1]} errors "
                f"before, {now[0]} and {now[1]} after")
    return None


__all__ = ["SETTINGS", "add_teardrops", "drawn_teardrops", "enable_teardrops"]

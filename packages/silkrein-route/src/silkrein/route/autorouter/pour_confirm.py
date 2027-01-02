"""Confirm a pour-served net with a thin trace before relying on the plane (SR-2802).

SR-2723 decided that a pour net the router left open and KRT's in-run plane
finalize closed counts as **routed**. The owner added: route a thin confirming
trace through the net first, so the pads are one net in copper independent of
the pour fill. If the zone is later re-filled, re-poured or narrowed, the net
still has a physical path.

A net is **pour-served** when it owns a zone and KiCad's DRC, run with every
zone fill stripped (kicad-cli does not refill), still reports unconnected items
on it: its pads are joined only through the fill. For each such net,
:func:`confirm_pour_nets`:

1. removes that net's own zones from a work copy (so the router cannot lean on
   the outline) and strips every other zone's fill;
2. has KRT route only those nets, at a thin width (the board's
   ``min_track_width`` unless the caller names one), with every other net's
   copper locked and KRT's sub-rule rescue off — the board's rules, unbent;
3. re-runs the fill-stripped DRC. A net with no unconnected item left is
   ``confirmed``; its new segments and vias are the confirming trace. A
   confirming trace that would add a DRC error is not kept.

With ``out_pcb`` the confirming copper of every confirmed net is written onto
a copy of the input board — the trace stays, as the physical path. A net that
needed no trace (already joined in track copper) is ``track_complete``; one
whose trace cannot be routed at the board's rules is ``unconfirmed``, with the
reason; ``tracks_barred_by`` names a keep-out of the board's own that no track
may cross to one of its pads (#40: a switch node joined by pour alone). What the
census does with an unconfirmed net is the caller's policy
(``diagnose_routability(confirm_pour=...)``).
"""
from __future__ import annotations

import json
import re
import shutil
import tempfile
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from silkrein.core.analysis.pdn_parse import _loads_board_text, _net_ref_tokens, _net_tables
from silkrein.core.run_report import read_report

from .plane_layers import _zone_net
from .pour_keepout import barred_reason, tracks_barred
from .route_verdict import is_routing_error
from .tools import _block_net_name, _top_level_strippable_tag

#: The env KRT runs the confirming route under: no per-net rescue, so a trace
#: that only fits below the board's rules is a failure, not a confirmation. KRT
#: 0.25.1+ asks its boxed-in rescue from the plan of all nets, before the main pass and
#: whatever the first switch says, so the plan is off too (as in the routability probe).
CONFIRM_ENV = {"KICAD_NET_RESCUE": "0", "KICAD_PLAN_TOGETHER": "0"}
#: The narrowest track any fab profile here makes (mm). A board minimum under it is a mistake.
LEAST_REAL_TRACK_MM = 0.075
_NET_IN_DESC = re.compile(r"\[([^\]]*)\]")
_SIDECARS = (".kicad_pro", ".kicad_dru")


# --- board text surgery ------------------------------------------------------


def _top_blocks(text: str, tags: Iterable[str]) -> list[tuple[int, int, str]]:
    """``(start, end, tag)`` line spans of the top-level blocks named ``tags``."""
    lines = text.splitlines()
    want = set(tags)
    out: list[tuple[int, int, str]] = []
    i = 0
    while i < len(lines):
        s = lines[i].lstrip()
        tag = s[1:].split(None, 1)[0].rstrip(")") if s.startswith("(") else ""
        if len(lines[i]) - len(s) > 1 or tag not in want:
            i += 1
            continue
        start, depth = i, 0
        while i < len(lines):
            depth += lines[i].count("(") - lines[i].count(")")
            i += 1
            if depth <= 0:
                break
        out.append((start, i, tag))
    return out


def zone_nets(text: str) -> set[str]:
    """Names of the nets that own at least one zone (keep-outs excluded)."""
    lines = text.splitlines()
    return {n for a, b, _ in _top_blocks(text, ("zone",))
            if (n := _zone_net("\n".join(lines[a:b])))}


def strip_fills(text: str, *, drop_zone_nets: Iterable[str] = ()) -> str:
    """``text`` with every zone's ``(filled_polygon …)`` removed and the zones
    of ``drop_zone_nets`` removed whole."""
    drop = set(drop_zone_nets)
    lines = text.splitlines()
    kill: set[int] = set()
    for a, b, _ in _top_blocks(text, ("zone",)):
        if _zone_net("\n".join(lines[a:b])) in drop:
            kill.update(range(a, b))
    out: list[str] = []
    i = 0
    while i < len(lines):
        s = lines[i].lstrip()
        if i in kill:
            i += 1
            continue
        if s.startswith("(filled_polygon") and len(lines[i]) - len(s) > 1:
            depth = 0
            while i < len(lines):
                depth += lines[i].count("(") - lines[i].count(")")
                i += 1
                if depth <= 0:
                    break
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out) + "\n"


def _copper_blocks(text: str) -> list[tuple[str, str]]:
    """``(tag, block text)`` for every top-level segment / arc / via."""
    lines = text.splitlines()
    return [(tag, "\n".join(lines[a:b]))
            for a, b, tag in _top_blocks(text, ("segment", "arc", "via"))
            if _top_level_strippable_tag(lines[a])]


_UUID_RE = re.compile(r'\((?:uuid|tstamp) "?([^")\s]+)"?\)')
_GEOM_RE = re.compile(r"\((?:start|end|mid|at) (-?[\d.]+) (-?[\d.]+)\)")


def _copper_key(tag: str, block: str, names: dict[int, str]) -> tuple:
    """Identity of a copper item independent of uuid and net dialect."""
    pts = tuple((round(float(x), 4), round(float(y), 4)) for x, y in _GEOM_RE.findall(block))
    layer = re.search(r'\(layers? ((?:"[^"]+"\s*)+)\)', block)
    return (tag, _block_net_name(block, names), pts, layer.group(1) if layer else "")


def new_copper(before: str, after: str, nets: Iterable[str]) -> list[tuple[str, str]]:
    """The segments / arcs / vias on ``nets`` that ``after`` has and ``before``
    does not, matched on geometry + layer + net (KRT may reissue uuids)."""
    want = set(nets)
    nb = _net_tables(_loads_board_text(before))[0]
    na = _net_tables(_loads_board_text(after))[0]
    seen = Counter(_copper_key(t, b, nb) for t, b in _copper_blocks(before))
    out: list[tuple[str, str]] = []
    for tag, block in _copper_blocks(after):
        key = _copper_key(tag, block, na)
        if key[1] not in want:
            continue
        if seen[key]:
            seen[key] -= 1
            continue
        out.append((tag, block))
    return out


def stamp_copper(text: str, blocks: list[tuple[str, str]], src_text: str) -> str:
    """``text`` with ``blocks`` (copied out of ``src_text``) appended, each net
    reference rewritten into ``text``'s own net dialect."""
    if not blocks:
        return text
    src_names = _net_tables(_loads_board_text(src_text))[0]
    tokens = _net_ref_tokens(_loads_board_text(text))
    chunks = []
    for _tag, block in blocks:
        name = _block_net_name(block, src_names)
        tok = tokens.get(name or "")
        if tok is None:
            continue
        chunks.append(re.sub(r'\(net\s+(?:\d+\s*)?(?:"(?:[^"\\]|\\.)*")?\)',
                             f"(net {tok})", block, count=1))
    last = text.rstrip().rfind(")")
    return text[:last] + "\n".join(chunks) + "\n" + text[last:]


def _trace_stats(blocks: list[tuple[str, str]]) -> dict:
    segs = [b for t, b in blocks if t in ("segment", "arc")]
    length = 0.0
    widths: set[float] = set()
    for b in segs:
        pts = [(float(x), float(y)) for x, y in _GEOM_RE.findall(b)]
        if len(pts) >= 2:
            length += ((pts[-1][0] - pts[0][0]) ** 2 + (pts[-1][1] - pts[0][1]) ** 2) ** 0.5
        if (w := re.search(r"\(width ([\d.]+)\)", b)):
            widths.add(float(w.group(1)))
    return {"segments": len(segs), "vias": sum(t == "via" for t, _ in blocks),
            "length_mm": round(length, 3), "widths_mm": sorted(widths)}


# --- DRC with the fills stripped ----------------------------------------------


def _stage_rules(rules_from: Path, board: Path) -> None:
    for suf in _SIDECARS:
        src = rules_from.with_suffix(suf)
        if src.is_file():
            shutil.copy(src, board.with_suffix(suf))


def stripped_drc(board: Path, cli) -> dict:
    """``{"open": {net: n}, "errors": {type: n}}`` from kicad-cli DRC of
    ``board`` as it stands (no refill — call it on a fill-stripped board)."""
    rep = board.with_suffix(".drc.json")
    report = read_report(cli.drc(board, report_path=rep, schematic_parity=False,
                                 rules_from=board))
    if report is None:
        return {"open": {}, "errors": [], "ran": False}
    open_: Counter = Counter()
    for item in report.get("unconnected_items") or []:
        descs = [it.get("description", "") for it in item.get("items") or []]
        m = next((m for d in descs if (m := _NET_IN_DESC.search(d))), None)
        if m:
            open_[m.group(1)] += 1
    errors = [(v.get("type"), tuple(sorted(it.get("description", "")
                                           for it in v.get("items") or [])))
              for v in report.get("violations") or [] if is_routing_error(v)]
    return {"open": dict(open_), "errors": errors, "ran": True}


def added_errors(before: list, after: list) -> list[tuple[str, tuple]]:
    """The DRC errors ``after`` has beyond ``before`` (multiset difference on
    type + item descriptions)."""
    left = Counter(before)
    out = []
    for e in after:
        if left[e]:
            left[e] -= 1
        else:
            out.append(e)
    return out


def _blamed(net: str, added: list[tuple[str, tuple]]) -> dict[str, int]:
    """``{type: n}`` of the added errors whose items name ``net``."""
    return dict(Counter(t for t, descs in added
                        if any(f"[{net}]" in d for d in descs)))


def board_min_track_width(pcb: Path) -> float | None:
    """The board's own ``rules.min_track_width`` (mm) from its ``.kicad_pro``."""
    try:
        pro = json.loads(pcb.with_suffix(".kicad_pro").read_text(encoding="utf-8-sig"))
        w = pro["board"]["design_settings"]["rules"]["min_track_width"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return float(w) if isinstance(w, (int, float)) and w > 0 else None


def confirm_trace_width(pcb: Path) -> float | None:
    """The default width of a confirming trace (mm): the board's own minimum, unless no fab
    makes a track that narrow. A minimum of 0.0079 mm (0.2 mm turned into inches) made KRT
    lay 530 mm of 0.076 mm track on a board whose classes say 0.25 and 0.5 mm, and KiCad
    had nothing to say (#143). The narrowest net class width stands in for it."""
    least = board_min_track_width(pcb)
    if least is None or least >= LEAST_REAL_TRACK_MM:
        return least
    try:
        pro = json.loads(pcb.with_suffix(".kicad_pro").read_text(encoding="utf-8-sig"))
        widths = [float(c.get("track_width") or 0) for c in pro["net_settings"]["classes"]]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        widths = []
    return min((w for w in widths if w >= LEAST_REAL_TRACK_MM), default=None)


# --- the confirmation ---------------------------------------------------------


def confirm_pour_nets(
    pcb: Path | str,
    nets: Iterable[str] | None = None,
    *,
    out_pcb: Path | str | None = None,
    rules_from: Path | str | None = None,
    width_mm: float | None = None,
    backend=None,
    cli=None,
    timeout_s: float = 120.0,
) -> dict:
    """Route a thin confirming trace through each pour-served net of ``pcb``.

    ``nets`` — the candidates (default: every net that owns a zone); only those
    that are open with the fills stripped get a trace. ``rules_from`` — the
    board whose ``.kicad_pro`` / ``.kicad_dru`` grade the run (default ``pcb``).
    ``width_mm`` — the trace width (default: :func:`confirm_trace_width`).
    ``out_pcb`` — when given, a copy of ``pcb`` carrying the confirming copper
    of every confirmed net (``pcb`` itself is never edited; ``out_pcb`` may be
    ``pcb``'s own path to keep the trace in place).

    Returns ``{"checked", "nets": {net: record}, "confirmed", "unconfirmed",
    "track_complete", "width_mm", "out_pcb"}``; a record carries ``status``,
    ``open_stripped`` (links open with fills stripped, before the trace),
    ``open_after`` and the trace's ``segments`` / ``vias`` / ``length_mm`` /
    ``widths_mm``, or a ``reason`` (and ``tracks_barred_by``). ``checked`` is
    False (with ``reason``) when KRT or kicad-cli could not run — then nothing is confirmed.
    """
    pcb = Path(pcb)
    rules = Path(rules_from) if rules_from else pcb
    text = pcb.read_text()
    cand = sorted(set(nets) & zone_nets(text) if nets is not None else zone_nets(text))
    width = width_mm or confirm_trace_width(rules)
    res: dict[str, Any] = {"checked": False, "nets": {}, "confirmed": [], "unconfirmed": [],
                           "track_complete": [], "width_mm": width, "out_pcb": None}
    if not cand:
        res.update(checked=True, reason="no candidate pour net")
        return res
    if cli is None:
        from silkrein.core.cli import KiCadCli
        cli = KiCadCli()
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_pour_confirm_") as td:
        return _confirm_in(Path(td), pcb, rules, text, cand, width, res,
                           backend=backend, cli=cli, timeout_s=timeout_s,
                           out_pcb=out_pcb)


def _confirm_in(td: Path, pcb: Path, rules: Path, text: str, cand: list[str],
                width: float | None, res: dict, *, backend, cli, timeout_s,
                out_pcb) -> dict:
    stripped = td / "stripped.kicad_pcb"
    stripped.write_text(strip_fills(text))
    _stage_rules(rules, stripped)
    before = stripped_drc(stripped, cli)
    if not before["ran"]:
        res["reason"] = "kicad-cli DRC produced no report on the fill-stripped board"
        return res
    need = [n for n in cand if before["open"].get(n)]
    for n in cand:
        res["nets"][n] = {"status": "track_complete", "open_stripped": before["open"].get(n, 0)}
    res["track_complete"] = [n for n in cand if n not in need]
    if not need:
        res["checked"] = True
        return _write_out(res, pcb, text, [], "", out_pcb)
    routed = _route_confirm(td, rules, text, need, width, backend, timeout_s)
    if routed.get("error"):
        res["reason"] = routed["error"]
        for n in need:
            res["nets"][n].update(status="unconfirmed", reason=routed["error"])
        res["unconfirmed"] = need
        return res
    after_text = routed["board"].read_text()
    after = stripped_drc(routed["board"], cli)
    if not after["ran"]:
        res["reason"] = "kicad-cli DRC produced no report on the board with the traces"
        for n in need:
            res["nets"][n].update(status="unconfirmed", reason=res["reason"])
        res["unconfirmed"] = need
        return res
    added = added_errors(before["errors"], after["errors"])
    keep: list[tuple[str, str]] = []
    for n in need:
        rec = res["nets"][n]
        blocks = new_copper(text, after_text, [n])
        rec.update(open_after=after["open"].get(n, 0), **_trace_stats(blocks))
        if rec["open_after"]:
            rec.update(status="unconfirmed", reason=_why_open(n, rec, width, routed))
        elif (blame := _blamed(n, added)):
            rec.update(status="unconfirmed", drc_errors_added=blame, reason=(
                f"the confirming trace adds DRC error(s) {blame}; not kept"))
        else:
            rec["status"] = "confirmed"
            keep += blocks
    _say_barred(stripped, res["nets"], [n for n in need if res["nets"][n]["open_after"]])
    res["confirmed"] = [n for n in need if res["nets"][n]["status"] == "confirmed"]
    res["unconfirmed"] = [n for n in need if res["nets"][n]["status"] == "unconfirmed"]
    res["checked"] = True
    return _write_out(res, pcb, text, keep, after_text, out_pcb)


def _route_confirm(td: Path, rules: Path, text: str, need: list[str],
                   width: float | None, backend, timeout_s: float) -> dict:
    """KRT routes ``need`` on a fill-stripped copy without their zones, every
    other net locked. ``{"board": Path, "summary": dict}`` or ``{"error"}``."""
    from .routability_backend import KiCadRoutingToolsBackend
    krt = backend or KiCadRoutingToolsBackend()
    ok, why = krt.available()
    if not ok:
        return {"error": f"KRT unavailable: {why}"}
    work = td / "confirm_in.kicad_pcb"
    work.write_text(strip_fills(text, drop_zone_nets=need))
    _stage_rules(rules, work)
    out = td / "confirm_out.kicad_pcb"
    # SR-1455: KRT does not model copper-to-hole for via drills; the guard's
    # per-net standoff keeps the trace off KiCad's hole_clearance rule.
    opts: dict[str, Any] = {"krt_env": dict(CONFIRM_ENV), "max_ripup": 0,
                            "hole_clearance_guard": True}
    if width:
        opts["track_width"] = width
    br = krt.route_pcb(work, out, nets=list(need), locked_nets=list(need),
                       options=opts, timeout_s=timeout_s)
    if not br.ok or not out.is_file():
        return {"error": f"KRT confirming route did not produce a board: {br.reason}"}
    _stage_rules(rules, out)
    return {"board": out, "summary": (br.stats or {}).get("summary") or {}}


def _why_open(net: str, rec: dict, width: float | None, routed: dict) -> str:
    boxed = [b.get("verdict") for b in (routed.get("summary") or {}).get("boxed_in") or []
             if b.get("net") == net]
    tail = f" (KRT: {boxed[0]})" if boxed else ""
    return (f"no {width or 'board-default'} mm trace joins its pads at the board's rules: "
            f"{rec['open_after']} link(s) still open with the zone fills stripped{tail}")


def _say_barred(board: Path, records: dict[str, dict], still_open: list[str]) -> None:
    """Name the keep-out in the record of each open net that it bars from a pad (#40)."""
    barred = tracks_barred(board, still_open) if still_open else {}
    for net, areas in barred.items():
        rec = records[net]
        rec.update(tracks_barred_by=areas, reason=f"{barred_reason(areas)}; {rec['reason']}")


def _write_out(res: dict, pcb: Path, text: str, keep: list[tuple[str, str]],
               src_text: str, out_pcb) -> dict:
    if out_pcb is None:
        return res
    out = Path(out_pcb)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(stamp_copper(text, keep, src_text))
    if out.resolve() != pcb.resolve():
        for suf in _SIDECARS:
            src = pcb.with_suffix(suf)
            if src.is_file() and not out.with_suffix(suf).exists():
                shutil.copy(src, out.with_suffix(suf))
    res["out_pcb"] = str(out)
    return res


__all__ = ["CONFIRM_ENV", "board_min_track_width", "confirm_pour_nets",
           "confirm_trace_width", "new_copper", "stamp_copper",
           "strip_fills", "stripped_drc", "zone_nets"]

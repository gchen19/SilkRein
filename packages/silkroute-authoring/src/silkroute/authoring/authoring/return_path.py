"""Phase 16 Thread C, slice 5 — return-path stitch via (targeted flavour).

The C5 grader (:func:`analysis.pdn.analyze_reference_plane_continuity`) flags a
high-speed signal trace whose return current has no continuous reference plane —
most acutely at a layer-transition via, where the return current has to *hop*
between reference planes with no nearby low-impedance path. The documented
routing fix is a **return-path stitch via**: at each high-speed signal via, drop a
GND stitch via right next to it so the return current can transition reference
planes through copper instead of detouring (an impedance discontinuity + EMI
antenna otherwise).

This is the *targeted* sibling of Phase 16 B′.3's
:func:`authoring.pcb_writer._generate_stitch_vias`, which lays down a regular GND
*grid* at build time. That grid is plane-to-plane PDN bonding; this one pairs a
GND via to each *signal* via and only runs **post-route** — it needs a routed
board to know where the signal vias actually landed.

Default-off: this is a standalone post-route callable. It is never wired into
``build_pcb`` (which emits an *unrouted* board), so every existing emit path is
byte-identical.
"""
from __future__ import annotations

from pathlib import Path

from silkroute.authoring.authoring.return_path_sites import (
    SiteChecker,
    candidate_sites,
    tally,
)
from silkroute.core import sexpr
from silkroute.core.analysis.pdn_parse import (
    _declared_nets,
    _net_ref_tokens,
    _net_tables,
)
from silkroute.core.sexpr import insert_before_final_paren as _insert_before_final_paren
from silkroute.core.via_net_check import attach, check_via_nets
from silkroute.layout.authoring.pcb_writer import (
    _STITCH_VIA_DRILL_MM,
    _STITCH_VIA_SIZE_MM,
    _emit_via,
)


def _num(v) -> float:
    if isinstance(v, (int, float)):
        return float(v)
    return float(str(v))


def _parse_net_table(doc: list) -> dict[int, str]:
    """``{net_id: name}`` for a board in either net dialect (SR-1905).

    Our emitter's ``(net N "name")`` table is read as written. A KiCad 10 save
    has no table — its nets are interned to synthetic ids by
    :func:`pdn_parse._net_tables`, so the vias can still be matched to their
    nets. Those ids exist only in memory: see :func:`_net_ref_tokens` for what
    gets WRITTEN.
    """
    return _net_tables(doc)[0]


def _parse_vias(doc: list, name_to_id: dict[str, int]) -> list[dict]:
    """Every ``(via …)`` on the board → ``[{at, net_id, layers}]``.

    Net ids are read from the inline ``(net N)`` ref; a Freerouting-style quoted
    name ``(net "GND")`` is resolved through ``name_to_id``. Vias without a
    resolvable net are dropped (they can't be matched to a signal net anyway)."""
    vias: list[dict] = []
    for via in sexpr.find_all(doc, "via"):
        at = sexpr.first(via, "at")
        if at is None or len(at) < 3:
            continue
        nref = sexpr.first(via, "net")
        net_id: int | None = None
        if nref is not None and len(nref) >= 2:
            val = nref[1]
            if isinstance(val, (int, float)):
                net_id = int(val)
            else:
                net_id = name_to_id.get(str(val))
        if net_id is None:
            continue
        layers_node = sexpr.first(via, "layers")
        layers = [str(x).strip('"') for x in layers_node[1:]] if layers_node else []
        vias.append({
            "at": (_num(at[1]), _num(at[2])),
            "net_id": net_id,
            "layers": layers,
        })
    return vias


def _resolve_reference(doc: list, name_to_id: dict[str, int],
                       reference_net: str, ref_net_id: int | None):
    """``(match id, (net …) payload to write, declared id or None)`` for the
    reference net. The payload is the id where the board declares it (or the
    caller forced one), else the quoted name — the board's own dialect."""
    gid = ref_net_id if ref_net_id is not None else name_to_id.get(reference_net)
    if gid is None:
        return None, None, None
    if ref_net_id is not None or gid in _declared_nets(doc):
        return gid, gid, gid
    return gid, _net_ref_tokens(doc).get(reference_net), None


def _no_reference_result(pcb_in: Path, pcb_out: Path, text: str, doc: list,
                         reference_net: str, *, readable: bool) -> dict:
    """The result when the reference net is not on the board. The board is
    copied through unchanged so the caller still gets a valid output file. A
    board whose nets were read and that simply lacks the net is a warned
    no-op; one with pads and NO readable net is an error (SR-1905)."""
    pcb_out.parent.mkdir(parents=True, exist_ok=True)
    pcb_out.write_text(text)
    result = {
        "ok": True, "added": 0, "signal_vias": 0, "skipped_existing": 0,
        "reference_net": reference_net, "reference_net_id": None,
        "added_vias": [], "warnings": [], "path": str(pcb_out),
    }
    pads = sexpr.find_all(doc, "pad")
    if pads and not readable:
        result["ok"] = False
        result["error"] = (
            f"{pcb_in}: {len(pads)} pads but no named net could be read from "
            "the board — nothing was stitched")
    else:
        result["warnings"].append(
            f"reference net {reference_net!r} not present in board net table; "
            f"no return-path vias added")
    return result


def add_return_path_vias(
    pcb_in: Path | str,
    pcb_out: Path | str,
    signal_nets,
    *,
    reference_net: str = "GND",
    radius_mm: float = 0.5,
    existing_ok_mm: float = 0.6,
    via_size_mm: float = _STITCH_VIA_SIZE_MM,
    via_drill_mm: float = _STITCH_VIA_DRILL_MM,
    ref_net_id: int | None = None,
    verify_nets: bool = True,
    cli=None,
) -> dict:
    """Pair a ``reference_net`` (GND) stitch via to each high-speed signal via.

    Post-route transform (needs a routed board). For every via on a net named in
    ``signal_nets``, ensure a ``reference_net`` via sits near it — the
    return-current hop path at that layer transition. If one is already within
    ``max(existing_ok_mm, 2·radius_mm)`` (router or B′.3 grid put it, or an
    earlier run), it's left alone; otherwise a new GND via goes at the first
    LEGAL site of :func:`return_path_sites.candidate_sites` — the 4 cardinals at
    ``radius_mm``, the 4 diagonals, then rings out to ``2·radius_mm`` (#243).
    Legal means clear of foreign copper, holes, the board edge and via-barring
    rule areas under the board's own rules, and inside a reference pour on at
    least two layers of the via's span (:class:`return_path_sites.SiteChecker`).
    A signal via with no legal site is NOT stitched: it is listed in
    ``skipped`` as ``{via, net, reason, candidates_tried, blocked_by}``. The
    default ``radius_mm`` is below the legal pitch of two 0.6 mm vias, so the
    cardinals there are always refused and the ring finds the nearest legal one.

    The board text is re-serialized to ``pcb_out`` by splicing the new ``(via …)``
    S-exprs in before the final closing paren — the same text-append approach the
    pour / grid-stitch emitters use — so the rest of the routed board is untouched
    byte-for-byte.

    Resolves the GND net from the board's ``(net N "GND")`` table, or — on a
    board KiCad 10 saved, which has no table — from the names its copper
    carries; pass ``ref_net_id`` to override (or to name a GND net that isn't
    literally "GND"). The new vias are written in the board's own dialect:
    ``(net N)`` where the board declares the id, ``(net "GND")`` where it does
    not (SR-1905 — a bare id on a table-less board loads on no net, or the wrong one).
    ``reference_net_id`` / ``added_vias[*].net_id`` are the board's declared id,
    or ``None`` on a name-only board (``net`` carries the name either way).
    If no reference net is found the board is copied through with a warning;
    if it has pads and no readable net at all, ``ok`` is ``False``.

    The written board is read back through kicad-cli (``via_net_check``, #264): a
    companion KiCad loads on another net, or one that meets another net's copper,
    makes ``ok`` ``False`` with ``error: "via_net_changed"``, because KiCad's own
    DRC reports neither. ``verify_nets=False`` leaves that out.

    Returns ``{ok, added, signal_vias, skipped_existing, skipped, reference_net,
    reference_net_id, added_vias, rules, via_net_check, warnings}``; each ``added_vias`` entry
    names the ``site`` it took (``kind``, ``radius_mm``, ``angle_deg``,
    ``rank``). Deterministic: same input →
    byte-identical output (no randomness, vias emitted in board order with stable
    UUIDs from :func:`pcb_writer._emit_via`).
    """
    pcb_in = Path(pcb_in)
    pcb_out = Path(pcb_out)
    text = pcb_in.read_text()
    doc = sexpr.load(pcb_in)

    net_table = _parse_net_table(doc)
    name_to_id = {name: nid for nid, name in net_table.items()}

    warnings: list[str] = []

    # Resolve the reference (GND) net: its id for matching, its token for writing.
    gid, ref_token, written_id = _resolve_reference(
        doc, name_to_id, reference_net, ref_net_id)
    if gid is None:
        return _no_reference_result(pcb_in, pcb_out, text, doc, reference_net,
                                    readable=any(net_table.values()))

    signal_ids = {name_to_id[s] for s in signal_nets if s in name_to_id}
    for s in signal_nets:
        if s not in name_to_id:
            warnings.append(f"signal net {s!r} not found in board net table")

    vias = _parse_vias(doc, name_to_id)
    sig_vias = [v for v in vias if v["net_id"] in signal_ids]
    ref_vias = [v for v in vias if v["net_id"] == gid]

    # #243: the search may legally land a companion as far as 2·radius_mm out,
    # so a reference via that near already IS the companion a search would
    # place — counting only ``existing_ok_mm`` made a second run add another.
    existing_mm = max(existing_ok_mm, 2.0 * radius_mm)
    existing2 = existing_mm * existing_mm

    def _has_nearby_ref(px: float, py: float, extra: list[tuple[float, float]]) -> bool:
        return any((rx - px) ** 2 + (ry - py) ** 2 <= existing2
                   for rx, ry in [rv["at"] for rv in ref_vias] + extra)

    checker = SiteChecker(pcb_in, reference_net, via_size_mm=via_size_mm,
                          via_drill_mm=via_drill_mm)
    if not checker.outline:
        warnings.append("no closed Edge.Cuts outline — companion sites were not "
                        "checked against the board edge")
    sites = candidate_sites(radius_mm)

    added_blocks: list[str] = []
    added_vias: list[dict] = []
    added_positions: list[tuple[float, float]] = []
    skipped: list[dict] = []
    skipped_existing = 0

    # Deterministic order: board order (sig_vias preserves parse order). When a
    # signal via spans a non-default layer pair, mirror it on the GND via so the
    # stitch ties the same planes the signal transitions between.
    for sv in sig_vias:
        sx, sy = sv["at"]
        if _has_nearby_ref(sx, sy, added_positions):
            skipped_existing += 1
            continue
        sig_layers = sv.get("layers") or []
        layer_pair = (
            (sig_layers[0], sig_layers[-1])
            if len(sig_layers) >= 2 else ("F.Cu", "B.Cu")
        )
        found = _first_legal_site(checker, sites, sx, sy,
                                  checker.span(*layer_pair), added_positions)
        if "skip" in found:
            skipped.append({"via": [round(sx, 4), round(sy, 4)],
                            "net": net_table.get(sv["net_id"]), **found["skip"]})
            continue
        gx, gy, site = found["at"][0], found["at"][1], found["site"]
        added_blocks.append(
            _emit_via(ref_token, gx, gy, size_mm=via_size_mm,
                      drill_mm=via_drill_mm, layer_pair=layer_pair))
        added_vias.append({
            "at": [gx, gy], "net_id": written_id, "net": reference_net,
            "for_signal_via": [round(sx, 4), round(sy, 4)],
            "layers": list(layer_pair), "site": site,
        })
        added_positions.append((gx, gy))
    if skipped:
        warnings.append(f"{len(skipped)} signal via(s) got no companion: no legal "
                        "site within 2·radius_mm (see skipped)")

    if added_blocks:
        out_text = _insert_before_final_paren(text, added_blocks)
    else:
        out_text = text

    pcb_out.parent.mkdir(parents=True, exist_ok=True)
    pcb_out.write_text(out_text)

    return attach({
        "ok": True,
        "added": len(added_blocks),
        "signal_vias": len(sig_vias),
        "skipped_existing": skipped_existing,
        "skipped": skipped,
        "reference_net": reference_net,
        "reference_net_id": written_id,
        "added_vias": added_vias,
        "rules": checker.rules.as_dict(),
        "warnings": warnings,
        "path": str(pcb_out),
    }, check_via_nets(pcb_out, baseline=pcb_in, cli=cli) if verify_nets
        else {"checked": False, "skipped": True, "reason": "verify_nets=False"})


def _first_legal_site(checker: SiteChecker, sites: list[dict], sx: float, sy: float,
                      span: list[str], placed: list[tuple[float, float]]) -> dict:
    """``{"at": (x, y), "site": …}`` for the first legal candidate around the
    signal via at ``(sx, sy)``, else ``{"skip": {reason, candidates_tried,
    blocked_by}}`` — never an illegal site (#243)."""
    if not checker.has_pour_in_span(span):
        return {"skip": {"reason": "no_reference_pour",
                         "detail": "the reference net pours on fewer than two "
                                   f"layers of the via span {span[0]}..{span[-1]}",
                         "candidates_tried": 0, "blocked_by": {}}}
    reasons = []
    for site in sites:
        gx, gy = round(sx + site["dx"], 4), round(sy + site["dy"], 4)
        why = checker.check(gx, gy, span, placed)
        if why is None:
            return {"at": (gx, gy), "site": {
                "kind": site["kind"], "radius_mm": site["radius_mm"],
                "angle_deg": site["angle_deg"], "rank": len(reasons)}}
        reasons.append(why)
    return {"skip": {"reason": "no_legal_site", "candidates_tried": len(reasons),
                     "blocked_by": tally(reasons)}}

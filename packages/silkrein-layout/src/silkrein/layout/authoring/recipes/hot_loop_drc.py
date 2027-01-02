"""The DRC oracle the generators share: probe a candidate against KiCad's DRC, classify blocking
kinds, filter vias that short a pad or already exist.

Split out of :mod:`hot_loop` (SR-1685); re-exported there.
"""
from __future__ import annotations

import logging
from pathlib import Path

from silkrein.core import sexpr
from silkrein.core.drc import stage_design_rules
from silkrein.core.kicad_files import read_project
from silkrein.core.pad_copper import iter_file_pad_copper
from silkrein.core.run_report import NO_REPORT, no_report_reason, read_report

logger = logging.getLogger(__name__)

#: SR-1509 — two drills within this distance are the SAME hole.
#:
#: A TOLERANCE, not a rounding bucket: `round(x, 3)` quantises, so two points
#: 0.1 nm apart can land in different buckets when one sits on a .0005 boundary
#: (measured: 152.1625 -> 152.162 but 152.1626 -> 152.163). KiCad writes via
#: positions at 1 um, so anything inside a micrometre is one drill — and SR-1300
#: showed 53.6 um apart is already a defect, so nothing legitimate is this close.
_VIA_SAME_HOLE_MM = 0.001


def _drop_vias_already_on_board(vias, pcb_path) -> list:
    """Return ``vias`` minus any whose position is already occupied on the board.

    SR-1509: `generate_return_vias` is called by BOTH `recipes/placement_suite.py`
    (inside the recipe flow) and `scripts/router_bench.py`, so a board built
    through the flow and then handed to the bench got every return via TWICE —
    14 of bq25622's 16 vias were 7 exact-duplicate pairs, same position, size,
    drill and net. That shows up only as `holes_co_located` DRC *warnings*, so
    `drc_errors` stayed clean and nothing flagged it.

    Filtering here rather than at the call site makes the generator idempotent
    for every caller. Position-only, deliberately: two vias at one point are a
    duplicate drill whatever their net, and a return via landing on an existing
    hole has nothing to add.

    Fails OPEN — any parse failure returns the input untouched, so this can never
    drop a via the caller needs.
    """
    from silkrein.core import sexpr as _sexpr
    try:
        existing = [(float(at[1]), float(at[2]))
                    for via in _sexpr.find_all(_sexpr.load(pcb_path), "via")
                    for at in _sexpr.find_all(via, "at")]
    except Exception:
        return vias
    if not existing:
        return vias
    tol = _VIA_SAME_HOLE_MM
    return [v for v in vias
            if not any(abs(v.at_mm[0] - ex) <= tol and abs(v.at_mm[1] - ey) <= tol
                       for ex, ey in existing)]


def _probe_drc_report(probe, cli) -> dict | None:
    """Fill-aware probe DRC (session-13 L0, measured). kicad-cli ``drc`` does
    NOT fill zones: an as-emitted (unfilled) probe is zone-BLIND, and a probe
    carrying a stale fill fires phantom clearance errors at every candidate
    stamped into the old polygons (the session-12 "field starved to 0").
    Refilling WITH the candidates already stamped reproduces the final-board
    order (stamp → route → refill → DRC); ``refill_zones`` is itself a DRC
    run, so the probe stays one kicad-cli pass. Error-severity only — every
    probe filter judges ``severity == "error"`` anyway. ``None`` when the run gave
    no report: a candidate nobody graded is not kept, so a caller drops them all."""
    # rules_from=probe: the caller staged the board's rules beside it, so this
    # names them in place (SR-1202) rather than re-deriving the origin.
    res = cli.refill_zones(probe, rules_from=probe)
    if (why := no_report_reason(res)):
        logger.warning("probe DRC of generated copper: %s; the candidates are dropped", why)
    return read_report(res)


#: DRC violation types that disqualify a generated via / leg / stub (SR-1300).
#:
#: Every strategic-copper generator DRC-probes its candidates and keeps the
#: survivors — KiCad as the obstacle oracle. The set of violations it treats as
#: disqualifying was maintained in FOUR separate literals, and **all four
#: omitted ``hole_to_hole``**. So the oracle reported the violation and the
#: filter threw the report away: the adp5052 genuine build kept vias whose
#: drills sit 0.0536 mm apart against a 0.5 mm fab floor, two 0.3 mm barrels
#: nearly breaking into each other.
#:
#: It stayed invisible because ``hole_to_hole`` was only a WARNING until
#: SR-1255/SR-1256 started stamping the fab floors into every ``.kicad_pro`` as real
#: rules at ``error`` severity — and these filters match on
#: ``severity == "error"``. The rule that made it visible is also the rule that
#: makes it filterable.
#:
#: One constant, not four literals, so the next generator cannot inherit a
#: partial list.
_DRC_BLOCKING_KINDS = frozenset({
    "clearance",
    "shorting_items",
    "solder_mask_bridge",
    "hole_clearance",
    "via_hole_clearance",
    "hole_to_hole",
    "items_not_allowed",
})


#: SR-1324 — the DRC oracle's blind spot. ``kicad-cli pcb drc --severity-all``
#: does NOT report a via drilled through an SMD pad of a DIFFERENT net. Measured
#: on KiCad 10.0.0 with a two-via control on a clean board: a GND via placed at
#: exactly a VIN pad's centre and a GND via on bare laminate 8 mm away produce
#: the SAME output — one ``via_dangling`` warning each, zero errors, no
#: ``shorting_items`` and no ``clearance``. So no member of
#: :data:`_DRC_BLOCKING_KINDS` can ever fire for that geometry, and a filter
#: that trusts DRC for everything (which is what :func:`_drc_filter_return_vias`
#: was) keeps the short. Measured reach before the fix: ``lmr33630`` — a shipped
#: library recipe on a real EP package — stamped 24 thermal vias of which 8 were
#: drilled through U1's VIN / SW / FB / BOOT / VCC pads, on a board DRC called
#: error-free. The guard below is therefore GEOMETRIC, not another DRC pass.


def _board_min_clearance_mm(pcb_path: Path, default: float = 0.2) -> float:
    """The board's ``min_clearance`` from the sibling ``.kicad_pro``, else
    KiCad's built-in floor. Read here rather than taken as an argument so every
    existing call site inherits the guard."""
    pro = Path(pcb_path).with_suffix(".kicad_pro")
    if not pro.exists():
        return default
    try:
        rules = (read_project(pro)
                 .get("board", {}).get("design_settings", {}).get("rules", {}))
    except Exception:
        return default
    v = rules.get("min_clearance")
    return float(v) if isinstance(v, (int, float)) and v > 0 else default


def _pad_net_name(pad_node) -> str | None:
    """A pad's net NAME, from either board dialect.

    Our emitter writes the classic ``(net N "GND")``; **KiCad's own writer emits
    ``(net "GND")`` — name only, no numeric id** (measured after
    ``kicad-cli pcb zone refill``, and the same shape ``import_ses`` leaves, per
    the note on :func:`...fixed_wiring._net_token`). Reading the name off the pad
    itself keeps this guard independent of the numeric net table, which does not
    survive a KiCad rewrite: a lookup through that table returned ``{}`` on a
    refilled board, every pad then read as "no net", and the guard dropped an
    entire return-via field.
    """
    for child in pad_node:
        if not (isinstance(child, list) and sexpr.tag_of(child) == "net"):
            continue
        for tok in child[1:]:
            text = str(tok).strip('"')
            if text and not text.lstrip("-").isdigit():
                return text
        return None
    return None


def _net_key(name) -> str | None:
    """Normalise a net name for comparison: a ``FixedVia`` carries the circuit's
    possibly sheet-qualified name (``/GND``) while the board holds the bare one.
    ``None`` = genuinely unnetted, and never equal to anything."""
    if not name:
        return None
    return str(name).rsplit("/", 1)[-1].upper()


def _fp_ref(fp) -> str:
    """A footprint's reference designator, ``"?"`` when it carries none."""
    for prop in fp:
        if (isinstance(prop, list) and sexpr.tag_of(prop) == "property"
                and len(prop) > 2 and str(prop[1]).strip('"') == "Reference"):
            return str(prop[2]).strip('"')
    return "?"


def _declined_record(v, reason: str, via_size_mm: float, **extra) -> dict:
    """One via a generator refused to place (SR-3419): what it was, where, and why.
    ``reason`` is ``"pad_clearance"`` (the geometric guard), ``"hole_room"`` or ``"drc"``."""
    return {"net": getattr(v, "net", None),
            "at_mm": [round(float(v.at_mm[0]), 4), round(float(v.at_mm[1]), 4)],
            "via_size_mm": via_size_mm, "reason": reason, **extra}


def _has_copper(pad) -> bool:
    """Does the pad node put copper on any layer (``*.Cu`` or a named ``.Cu``)?"""
    lay = sexpr.first(pad, "layers")
    return any(str(x).strip('"').endswith(".Cu") for x in (lay or [])[1:])


def _pad_short_filter(pcb_path, vias, *, via_size_mm, clearance_mm, declined=None,
                      copper_only=False):
    """Drop candidate vias whose copper would land on a pad of a DIFFERENT net.

    ``copper_only`` (SR-3608) skips pads with no copper layer — the unnumbered
    ``F.Paste``-only windowpane apertures a DPAK / TO-252 footprint lays over
    its tab, which cannot short anything but read here as a pad on no net and
    took every via on the tab. Off by default, so every existing caller's
    result is unchanged; the own-net thermal field passes it.

    ``declined`` (SR-3419): a list that receives one :func:`_declined_record` per
    dropped via, naming each foreign pad it would touch or crowd and the copper
    gap to it (``gap_mm`` — ring edge to pad edge, 0 or below = contact).

    The geometric half of the via guard (SR-1324) — see the note above
    :func:`_board_min_clearance_mm` for why DRC cannot do this one. A candidate
    is rejected when the via's annulus, grown by the board clearance, overlaps
    the pad rectangle of a pad on another net; a pad on the via's OWN net is
    fine (that is how a thermal via ties an exposed pad to the plane, and how a
    return via lands on its cap's ground pad).

    Conservative about GEOMETRY — a pad is its ``(size w h)`` rectangle at the
    angle the file stores on the pad (:mod:`silkrein.core.pad_rect`, SR-3442:
    that angle is absolute, the footprint's rotation is already in it), whatever
    its shape, and a via is refused when its centre is within ring radius +
    clearance of that rectangle — the true distance, to an edge or to a corner,
    at any pad angle. A rounded pad lies inside its rectangle, so a via is
    dropped slightly early off a rounded corner rather than a short slipping
    through. A ``custom`` pad is NOT inside that rectangle — it is only the
    anchor, and the ``(primitives …)`` reach past it (0.25 mm on a UDFN-4 corner
    pad) — so it is read as its real copper, anchor ∪ primitives
    (:mod:`silkrein.core.pad_copper`, SR-3462; within 0.001 mm of KiCad's DRC),
    not as a bounding box: a refusal off a custom pad is still a real
    violation. Two more forms are read where their copper is rather than at
    the pad's ``(at …)`` (SR-3503, DRC-measured): a pad whose drill carries an
    ``(offset …)`` has its shape moved by it, and a ``trapezoid`` with a
    ``rect_delta`` is its four corners. A pad with no net at all (an unconnected lead) counts as
    foreign: tying a floating pin to the ground plane is not something to do by
    accident.

    The one thing it will NOT do is judge on a board it cannot read. If NOT ONE
    pad yields a net name the file is in a dialect this cannot parse, and every
    pad would read as "no net" and take the whole field with it — which is
    exactly what happened through the numeric net table (see
    :func:`_pad_net_name`). In that case the guard declines and returns the
    candidates untouched, leaving the DRC pass as the only filter, rather than
    silently emitting nothing.
    """
    pcb_path = Path(pcb_path)
    doc = sexpr.load(pcb_path)
    reach = via_size_mm / 2.0 + max(clearance_mm, 0.0)

    # SR-3442: the file's pad angle is ABSOLUTE — ``pad_rect`` is the one reading
    # of it (adding the footprint's rotation again exchanged the width and
    # height of every pad on a quarter-turned footprint). SR-3462: ``pad_copper``
    # is that rectangle for every shape but ``custom``, where it adds the
    # primitives the anchor rectangle does not cover.
    boxes = [(rect, _net_key(_pad_net_name(pad)),
              f"{_fp_ref(fp)}.{str(pad[1]).strip(chr(34))}")
             for fp, pad, rect in iter_file_pad_copper(doc)
             if not copper_only or _has_copper(pad)]

    if not boxes:
        return list(vias)
    if not any(pnet is not None for _rect, pnet, _name in boxes):
        return list(vias)             # unreadable dialect — decline, do not gut
    keep = []
    for v in vias:
        vnet = _net_key(getattr(v, "net", None))
        vx, vy = v.at_mm
        hits = [(rect, pnet, name) for rect, pnet, name in boxes
                if pnet != vnet and rect.within_reach(vx, vy, reach)]
        if not hits:
            keep.append(v)
            continue
        if declined is not None:
            conflicts = {}
            for rect, pnet, name in hits:
                gap = round(rect.distance(vx, vy) - via_size_mm / 2.0, 4) + 0.0
                if name not in conflicts or gap < conflicts[name]["gap_mm"]:
                    conflicts[name] = {"pad": name, "net": pnet, "gap_mm": gap}
            declined.append(_declined_record(
                v, "pad_clearance", via_size_mm, clearance_mm=clearance_mm,
                conflicts=sorted(conflicts.values(), key=lambda c: (c["gap_mm"], c["pad"]))))
    return keep


def _guard_candidate_vias(pcb_path, vias, cli, *, via_size_mm, via_drill_mm,
                          declined=None):
    """The via guard for a generator that may run WITHOUT a kicad-cli (SR-3419).

    With ``cli`` this is :func:`_drc_filter_return_vias`. Without it the DRC
    half is unavailable, but the geometric half needs only the board file — and
    skipping both is how a 0.6 mm via landed on a 0.2 mm-wide, 0.4 mm-pitch pad
    of its own net with its ring on both neighbours. So the no-oracle path still
    refuses a via whose ring would touch or crowd another net's pad, or that is
    too near a pad's hole (#904, :mod:`.hot_loop_no_oracle`).
    """
    if cli:
        return _drc_filter_return_vias(pcb_path, vias, cli, via_size_mm=via_size_mm,
                                       via_drill_mm=via_drill_mm, declined=declined)
    from .hot_loop_no_oracle import guard_without_oracle  # lazy: it builds on this module
    return guard_without_oracle(pcb_path, vias, via_size_mm=via_size_mm,
                                via_drill_mm=via_drill_mm, declined=declined)


def _drc_filter_return_vias(pcb_path, vias, cli, *, via_size_mm, via_drill_mm,
                            declined=None, copper_only=False):
    """Stamp the candidate vias, DRC, and drop any whose location carries a
    clearance/short error (KiCad as the obstacle oracle — same idea as the
    hot-loop escape). One DRC pass; offenders matched by via ``(at)`` position.

    SR-1324: a GEOMETRIC pad guard runs FIRST, because the DRC oracle is blind to
    a via drilled through a pad of another net — see :func:`_pad_short_filter`.
    Running it before the DRC pass also means the probe board never carries the
    shorting candidates, so their (unreported) presence cannot perturb what DRC
    says about the ones that remain.

    ``declined`` (SR-3419) receives a record for every via either half drops.
    ``copper_only`` is :func:`_pad_short_filter`'s (SR-3608)."""
    import shutil
    import tempfile

    from silkrein.route.autorouter.fixed_wiring import stamp_fixed_wiring_file

    pcb_path = Path(pcb_path)
    vias = _pad_short_filter(
        pcb_path, vias, via_size_mm=via_size_mm,
        clearance_mm=_board_min_clearance_mm(pcb_path), declined=declined,
        copper_only=copper_only)
    if not vias:
        return []
    # ``items_not_allowed`` = a keep-out-rule violation (a via landing inside a
    # recipe switcher keep-out), so the via filter respects keep-outs too — the
    # strategic-copper generators are uniformly keep-out-aware.
    bad_kinds = _DRC_BLOCKING_KINDS
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_rv_") as td:
        probe = Path(td) / "probe.kicad_pcb"
        shutil.copy(pcb_path, probe)
        # SR-1202: .kicad_pro + .kicad_dru travel with the probe.
        stage_design_rules(probe, rules_from=pcb_path)
        stamp_fixed_wiring_file(probe, [], vias,
                                via_size_mm=via_size_mm, via_drill_mm=via_drill_mm)
        rep = _probe_drc_report(probe, cli)
        if rep is None:
            if declined is not None:
                declined.extend(_declined_record(vv, "drc", via_size_mm,
                                                 drc_types=[NO_REPORT]) for vv in vias)
            return []
        keep = list(vias)
        blamed: dict = {}
        for v in rep.get("violations", []):
            if v.get("severity") != "error" or v.get("type") not in bad_kinds:
                continue
            for itm in v.get("items", []):
                pos = itm.get("pos") or {}
                for vv in vias:
                    if (abs(pos.get("x", 9e9) - vv.at_mm[0]) < 1e-2
                            and abs(pos.get("y", 9e9) - vv.at_mm[1]) < 1e-2):
                        blamed.setdefault(id(vv), set()).add(v.get("type"))
        keep = [vv for vv in keep if id(vv) not in blamed]
        if declined is not None:
            declined.extend(
                _declined_record(vv, "drc", via_size_mm,
                                 drc_types=sorted(blamed[id(vv)]))
                for vv in vias if id(vv) in blamed)
    return keep

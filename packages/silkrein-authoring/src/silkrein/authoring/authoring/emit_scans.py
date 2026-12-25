"""Emit-block lethal scans: wire-on-pin, visual shorts, net merges and
wire-on-body. Each scores the EMITTED sheets and either reports the hits or,
under its ``strict_*`` flag, refuses the build.

Split out of ``authoring/__init__.py`` in SR-604 — moved verbatim.

SR-707 adds :func:`resolve_strict_defaults` — the per-ENGINE default table for
those four flags. See its docstring for the measured basis.

A sheet a scan could not read is noted (:mod:`.unread_sheets`), never counted as clean:
the build result lists it under ``scans_unchecked``, and a ``strict_*`` gate that is on
refuses the build when the sheet is one the build wrote.
"""
from pathlib import Path
from typing import TYPE_CHECKING

from silkrein.authoring.authoring.unread_sheets import UnreadSheets

# Phase 16 Thread C, slice 5 — opt-in post-route return-path stitch via. Not a
# build_pcb path (build_pcb emits unrouted boards); a standalone callable.

if TYPE_CHECKING:
    # SR-601: both are named in build_project's string annotations below.
    # TYPE_CHECKING-only to keep the runtime import graph unchanged.
    pass


# Default "wide" width when a wide_net gives no explicit ``width_mm`` — a modest
# multiple of the fab default track. Kept conservative (2×) so the fallback stays
# routable on dense fine-pitch escapes; a curated recipe should set ``width_mm``.



class EmitBlockRefusal(ValueError):
    """A strict emit-block gate refused the build, with the refusal as data (SR-2570).

    Still a ``ValueError`` with the message it always had, so a library caller that
    catches the refusal (or a test's ``pytest.raises(ValueError)``) is unchanged. What
    it adds is the report an agent needs to act on it without parsing the message:
    ``gate`` (the ``strict_*`` flag that fired), ``stage`` (the result field the scan
    fills), ``items`` (every violation, each with its sheet, description and
    ``location`` in sheet mm) and ``files`` (what the build left on disk, filled in by
    ``build_project`` once it knows the paths). :meth:`as_result` is the
    ``{"ok": False, ...}`` shape the MCP tool returns in place of the exception.
    """

    def __init__(self, message: str, *, gate: str, stage: str, items: list) -> None:
        super().__init__(message)
        self.gate = gate
        self.stage = stage
        self.items = list(items)
        self.files: dict = {}
        self.work_bound: dict | None = None       # SR-3114: filled in by ``build_project``
        #: #768: of a budgeted build (``build_budget.naming_files_left`` sets it)
        self.build_budget: dict | None = None

    def as_result(self) -> dict:
        budget = getattr(self, "build_budget", None)     # a subclass may skip ``__init__``
        return {"ok": False, "refused": True, "gate": self.gate, "stage": self.stage,
                "error": str(self), "violation_count": len(self.items),
                self.stage: self.items, "files": dict(self.files),
                **({"work_bound": self.work_bound} if self.work_bound else {}),
                **({"build_budget": budget} if budget else {})}


def _scan_lethal_wire_on_pin(out: Path, strict_wire_on_pin: bool) -> list:
    """Emit-block scan: score every emitted sheet in ``out`` with the opt-in
    WIRE x PIN_STUB LETHAL kind and collect any wire-on-pin rakes (a wire raking a
    multi-pin IC's pin stub — the "wires on pins" defect that must never occur).
    Raises :class:`EmitBlockRefusal` (a ``ValueError``) when ``strict_wire_on_pin``
    and any are found; otherwise returns the list (for the result's
    ``lethal_wire_on_pin`` field).

    SR-707: this now REFUSES BY DEFAULT on the ``sch_gd`` engine (0 violations over
    all 103 corpus fixtures on the ship frame) and stays report-only on
    ``legacy``, whose placer still leaves rakes on dense designs like
    solar_charger. See :func:`resolve_strict_defaults`."""
    from silkrein.schematic.authoring.sch.boundary_score import ViolationKind as _VK
    from silkrein.schematic.authoring.sch.boundary_score import score_schematic as _score_eb
    wop: list = []
    unread = UnreadSheets("lethal_wire_on_pin")
    for shf in unread.sheets(out):
        try:
            sc = _score_eb(shf, detect_wire_over_pin_stub=True)
        except Exception as exc:
            unread.note(shf, exc)
            continue
        for v in sc.lethal:
            if v.kind == _VK.WIRE_OVER_PIN_STUB:
                wop.append({"sheet": shf.name, "description": v.description,
                            "location": v.location})
    if wop and strict_wire_on_pin:
        raise EmitBlockRefusal(
            f"build_project: {len(wop)} LETHAL wire-on-pin (pin-stub rake) "
            f"violation(s) in the emitted schematic — refusing "
            f"(strict_wire_on_pin=True). First: {wop[0]['description']}",
            gate="strict_wire_on_pin", stage="lethal_wire_on_pin", items=wop)
    unread.refuse(strict_wire_on_pin, "strict_wire_on_pin")
    return wop


def _scan_visual_shorts(out: Path, strict_visual_short: bool, floor: int = 0) -> dict:
    """Emit-block scan for the VISUAL-SHORT family — geometry a human reads as a
    connection KiCad never makes (no junction ⇒ ERC is blind): an overlay-short (a
    power glyph / stub / wire over foreign-net geometry) or a DIFFERENT-net wire
    crossing (incl. wire × power-symbol stub, since stubs serialize as wires).

    Scores every emitted sheet FAITHFULLY (the file, stubs included) with
    ``detect_overlay_short=True`` and aggregates :func:`visual_short_counts`. Returns
    ``{overlay, crossing, total, items}`` for the result's ``lethal_visual_short``
    field — REPORT-ONLY by default (Strategy B: the ratchet surfaces the count at the
    boundary without blocking). When ``strict_visual_short`` (Strategy A, bar=``floor``,
    default 0) and ``total > floor``, raises ``ValueError`` — refuse to ship.

    Opt-in on BOTH engines, including sch_gd (SR-707): re-measured 2026-08-15 on the
    ship frame at 45 violations across 23 of 103 corpus fixtures, so it is the one
    family the sch_gd default cannot arm yet. (The 5/8-fixture figure below is the
    stale 2026-06 scoping count — kept for provenance, not as current state.) Flip
    ``strict`` per design as each reaches 0. See
    design/sch_gd_visual_short_lethal_hardening_scope_2026-06-06.md and
    :func:`resolve_strict_defaults`."""
    from silkrein.schematic.authoring.sch.boundary_score import OVERLAY_SHORT_KINDS as _OVK
    from silkrein.schematic.authoring.sch.boundary_score import score_schematic as _score_eb
    from silkrein.schematic.authoring.sch.boundary_score import (
        visual_short_counts,
        visual_short_violations,
    )
    overlay = crossing = 0
    items: list = []
    unread = UnreadSheets("lethal_visual_short")
    for shf in unread.sheets(out):
        try:
            sc = _score_eb(shf, detect_net_merge=True, detect_overlay_short=True)
        except Exception as exc:
            unread.note(shf, exc)
            continue
        o, c = visual_short_counts(sc)
        overlay += o
        crossing += c
        for v in visual_short_violations(sc):
            items.append({
                "sheet": shf.name,
                "kind": "overlay" if v.kind in _OVK else "crossing",
                "violation": v.kind.value,
                "description": v.description, "location": v.location})
    total = overlay + crossing
    if strict_visual_short and total > floor:
        raise ValueError(
            f"build_project: {total} LETHAL visual-short(s) in the emitted schematic "
            f"(overlay={overlay}, crossing={crossing}, floor={floor}) — refusing "
            f"(strict_visual_short=True). First: {items[0]['description']}")
    unread.refuse(strict_visual_short, "strict_visual_short")
    return {"overlay": overlay, "crossing": crossing, "total": total, "items": items}


def _scan_lethal_other(out: Path) -> dict:
    """Emit-block scan (SR-2054): every LETHAL the scorer finds in the visual-short
    frame (``detect_net_merge`` + ``detect_overlay_short``) whose kind none of the
    other four ``lethal_*`` fields reports.

    Those fields each keep a fixed list of kinds, so a LETHAL kind outside all of
    them reached the caller as four empty fields over a sheet that carried it. On
    the 101 committed SR-1814 arm-E sheets that was 29 ``power_glyph_on_label`` and
    3 ``label_over_label``; the hand-authored references add
    ``wire_through_foreign_pin`` and ``label_anchor_on_foreign_wire``. This is the
    catch-all, so a new LETHAL kind is reported the day the scorer tiers it,
    whatever list it is missing from.

    Report-only, never refuses, and feeds no selector gate: widening
    ``VISUAL_SHORT_KINDS`` instead would change the selector's emit-time gates.
    Returns ``{"total": n, "by_kind": {kind: n}, "items": [...]}``."""
    from silkrein.schematic.authoring.sch.boundary_score import VISUAL_SHORT_KINDS
    from silkrein.schematic.authoring.sch.boundary_score import ViolationKind as _VK
    from silkrein.schematic.authoring.sch.boundary_score import score_schematic as _score_eb
    reported = {*VISUAL_SHORT_KINDS, _VK.NET_MERGE, _VK.WIRE_THROUGH_BODY,
                _VK.WIRE_OVER_PIN_STUB}
    items: list = []
    unread = UnreadSheets("lethal_other")
    for shf in unread.sheets(out):
        try:
            sc = _score_eb(shf, detect_net_merge=True, detect_overlay_short=True)
        except Exception as exc:
            unread.note(shf, exc)
            continue
        items.extend({"sheet": shf.name, "violation": v.kind.value,
                      "description": v.description, "location": v.location}
                     for v in sc.lethal if v.kind not in reported)
    by_kind: dict = {}
    for it in items:
        by_kind[it["violation"]] = by_kind.get(it["violation"], 0) + 1
    return {"total": len(items), "by_kind": by_kind, "items": items}


def _scan_wires_across_flags(out: Path) -> dict:
    """Emit-block scan (SR-2434): every ``global_label`` / ``hierarchical_label`` flag on
    any emitted sheet that is drawn across a FOREIGN wire — the eyeball lens's SOFT
    ``wire_across_label_flag`` (``sch/wire_across_flag.py``), which no production
    gate reads, so a hierarchical build shipped it unseen (4 of the 9 cross_sheet
    sub-sheets before SR-2434). Report-only, never refuses, and feeds no selector gate.

    ``different_net`` counts the crossings whose wire a label names as ANOTHER net —
    the ones that read as a connection; a wire nothing names is reported with
    ``over == ""``. Returns ``{"total": n, "different_net": n, "items": [{sheet, net,
    over, different_net}]}``; ``items`` is one row per (sheet, flag net, crossed net)."""
    from silkrein.schematic.authoring.sch.obstacle_pool_parser import build_pool_from_sch
    from silkrein.schematic.authoring.sch.wire_across_flag import crossed_nets
    items: list = []
    unread = UnreadSheets("wire_across_flags")
    for shf in unread.sheets(out):
        try:
            crossed = crossed_nets(build_pool_from_sch(shf))
        except Exception as exc:
            unread.note(shf, exc)
            continue
        items.extend({"sheet": shf.name, "net": net, "over": over,
                      "different_net": bool(over) and over != net}
                     for net in sorted(crossed) for over in crossed[net])
    return {"total": len(items),
            "different_net": sum(1 for it in items if it["different_net"]),
            "items": items}


def _scan_net_merge(out: Path, strict_net_merge: bool) -> dict:
    """Emit-block scan for the NET-MERGE family (SR-543) — two DECLARED nets
    bonded onto one wire component.

    This is the one emit defect that is strictly worse than everything else
    the boundary already reports. ``wire_on_body`` and ``visual_short`` are
    geometry a human misreads; a net merge is the netlist itself being wrong:
    KiCad's ``multiple_net_names`` says "Both XL1 and XL2 are attached to the
    same items; XL1 will be used in the netlist" — one of the two nets the
    spec declared is silently discarded.

    It reported as a WARNING, not an error, so a shorted schematic passed a
    "zero ERC errors" gate and shipped through DRC, rendering and review
    (SR-542, found on the BLE asset tag's 32.768 kHz crystal). ``score_schematic``
    caught it at the right severity the whole time — it just wasn't on the
    path anyone gated on. This puts it there.

    SR-707 — DEFAULT IS NOW PER-ENGINE. This REFUSES BY DEFAULT on ``sch_gd`` and
    stays report-only on ``legacy``; see :func:`resolve_strict_defaults`.

    The historical reason it was report-only on both: the 3-part divider in
    ``test_lock_new_part_is_placed_near_existing_layout`` emitted ``{GND, VOUT}``
    bonded, unrelated to SR-542's collinear-pin case, so refusing would have
    failed builds over a defect the caller didn't cause. That was FIXED in SR-581
    (``test_lock_incremental_power_drop_does_not_bond_nets`` now asserts 0), and
    SR-707 measured the sch_gd ship frame at 0 merges over all 103 corpus
    fixtures — the first corpus-wide measurement of this gate. The legacy corpus
    was not re-measured, so legacy keeps the report-only default.

    Returns ``{"total": n, "items": [...]}``.
    """
    from silkrein.schematic.authoring.sch.boundary_score import ViolationKind as _VK
    from silkrein.schematic.authoring.sch.boundary_score import score_schematic as _score_eb
    from silkrein.schematic.authoring.sch.obstacle_pool_parser import (
        build_pool_from_sch as _build_pool,
    )
    from silkrein.schematic.authoring.sch.offwire_merge import _detect_offwire_label_merge
    items: list = []
    unread = UnreadSheets("lethal_net_merge")
    for shf in unread.sheets(out):
        try:
            sc = _score_eb(shf, detect_net_merge=True)
        except Exception as exc:
            unread.note(shf, exc)
            continue
        for v in sc.lethal:
            if v.kind == _VK.NET_MERGE:
                items.append({"sheet": shf.name, "violation": v.kind.value,
                              "description": v.description,
                              "location": v.location})
        # SR-1821: labels stacked on a point no wire ends at (two coincident
        # foreign pin tips) — invisible to the wire-component detector above.
        try:
            offwire = _detect_offwire_label_merge(_build_pool(shf))
        except Exception as exc:
            unread.note(shf, exc)
            continue
        items.extend({"sheet": shf.name, "violation": v.kind.value,
                      "description": v.description, "location": v.location}
                     for v in offwire)
    if items and strict_net_merge:
        from silkrein.authoring.authoring.sch_refusals import geometric_merge_error
        raise geometric_merge_error(
            f"build_project: {len(items)} NET-MERGE short(s) in the emitted "
            f"schematic — two declared nets bonded onto one wire component, so "
            f"the netlist silently drops one of them. Refusing "
            f"(strict_net_merge=True). First: {items[0]['description']}", items)
    unread.refuse(strict_net_merge, "strict_net_merge")
    return {"total": len(items), "items": items}


def _scan_netlist_partition(root_sch: Path | str, circuit, strict_net_merge: bool,
                            precomputed: dict | None = None) -> dict:
    """Emit-block scan (SR-1868): the kicad-cli netlist of the EMITTED root
    schematic against the spec's net partition — see
    :mod:`.netlist_partition`.

    This is the backstop behind :func:`_scan_net_merge`. That scan is our own
    geometry and finds the shorts it has a detector for; this one asks KiCad
    what the file connects, so it also finds the ones nobody has modelled yet.
    SR-1868's was a ``place`` that landed one part's pin tip on a foreign-net pin
    tip: ERC-clean, 0 ``lethal_net_merge``, +3V3_PI shipped on +5V.

    A ``merged`` finding is a net merge and answers to the same gate:
    ``strict_net_merge`` REFUSES (default ON for sch_gd — measured 0 merged /
    0 split over a fresh ship-frame emit of all 101 corpus goldens, SR-1868; the
    one refusal in the test suite is a real short nothing else saw, SR-1877).
    Since SR-3656 a ``split`` (an open) refuses under the same flag — see
    :func:`_refuse_partition_split`. ``renamed`` and ``auto_names_followed``
    are name findings, folded in later, and never refuse. An unavailable
    kicad-cli is reported as ``checked: False`` — never a pass, never a
    refusal.

    ``precomputed`` is ``build_sch``'s own report for the same file (the
    single-sheet path), so the netlist is exported once."""
    from silkrein.core.authoring.netlist_partition import check_netlist_partition
    report = precomputed or check_netlist_partition(
        root_sch, [(n.name, n.nodes) for n in circuit.nets])
    if strict_net_merge and report.get("checked") and report["merged"]:
        first = report["merged"][0]
        pins = "; ".join(f"{n}: {', '.join(p)}" for n, p in first["pins"].items())
        msg = (f"build_project: the emitted schematic's netlist (kicad-cli) merges "
               f"{len(report['merged'])} group(s) of spec nets — a short KiCad's ERC "
               f"does not error on. Refusing (strict_net_merge=True). First: spec "
               f"nets {', '.join(first['spec_nets'])} are one net "
               f"({first['emitted_net']}) [{pins}]")
        from silkrein.authoring.authoring.sch_refusals import net_merged_error
        raise net_merged_error(msg, report, circuit)
    if strict_net_merge:
        _refuse_partition_split(report, circuit)
    return report


def _refuse_partition_split(report: dict, circuit=None) -> None:
    """SR-3656: refuse a checked partition ``report`` that SPLITS a spec net.

    A split is one spec net drawn as two or more nets — an open. Lever selection
    has vetoed a splitting candidate since SR-3446 (``registry_frames._splits_more``,
    ``ship_lethal_guard``), but the lock passes run after it: the re-pose repair
    (``gd_bridge._gd_repair_reposed_wires``, SR-1877/SR-3391), ``lock_wire_square`` and
    ``lock_rake_reroute`` (SR-3635/SR-3642). An open they leave was only a warning and a
    ``split`` entry an agent had to read. It is the same class of defect as a merge
    — the schematic's netlist is not the spec's — so it answers to the same flag,
    and ``strict_net_merge=False`` ships both as report-only.

    ERC does not cover it: it errors on a pin left alone, not on a net cut into two
    islands of two or more pins each. The rule is ``compare_partition``'s, over the
    pins the netlist names, so a pin kicad-cli never mentions (``unverified_pins``)
    is not an open. A schematic reused from disk is the caller's file and is never
    refused (the caller passes ``strict_net_merge=False`` for it)."""
    if not (report.get("checked") and report.get("split")):
        return
    first = report["split"][0]
    groups = " | ".join(", ".join(g) for g in first["groups"])
    msg = (f"build_project: the emitted schematic's netlist (kicad-cli) splits "
           f"{len(report['split'])} spec net(s) — an open the lever selection did not "
           f"see (a stage after it, e.g. a lock re-pose, cut the net). Refusing "
           f"(strict_net_merge=True; pass False to ship it as a report). First: spec "
           f"net {first['spec_net']} is {len(first['groups'])} nets [{groups}]")
    from silkrein.authoring.authoring.sch_refusals import net_split_error
    raise net_split_error(msg, report, circuit)   # #403: a ValueError, structured


def _scan_lethal_wire_on_body(
    out: Path, strict_wire_on_body: bool, floor: int = 0) -> dict:
    """Emit-block scan for the LETHAL "wire rides a component body" family
    (Scope A, 2026-06-08) — geometry a human reads as a connection KiCad never
    makes (no junction ⇒ ERC is blind):

      - ``wire_through_body``  : a wire drawn THROUGH a FOREIGN component body's
        interior. Scored by the production scorer (``WIRE_THROUGH_BODY``), which
        already EXEMPTS a wire passing through its OWN connected body (demoted to a
        COSMETIC structural stub by ``pair_classify._wire_x_body`` via
        ``_wire_is_body_stub``) — so this count is net-exact and own-body-exempt.
      - ``wire_on_body``       : a wire RIDING a body edge for >1mm (a bus down an
        IC's outline). The scorer's 0.3mm-inset interior test misses the edge-ride,
        so this is measured off the exemption-free ``detect_wire_hygiene`` detector
        (gold = 0 on all 8, so its net-blindness never false-flags the corpus).
      - ``cross``              : a DIFFERENT-net wire×wire / wire×power-stub interior
        crossing (``INTER_NET_WIRE_CROSSING``; same-net crossings are excluded —
        net-exact). Stubs serialize as ``(wire)`` so the FILE scan is faithful.

    Scores every emitted sheet FAITHFULLY (the file, stubs included). Returns
    ``{wire_through_body, wire_on_body, cross, total, items}`` for the build result's
    ``lethal_wire_on_body`` field — REPORT-ONLY by default (Strategy B: the ratchet
    surfaces the count at the boundary). When ``strict_wire_on_body`` (Strategy A,
    bar=``floor``, default 0) and ``total > floor``, raises ``ValueError`` — refuse to
    ship. Mirrors ``_scan_lethal_wire_on_pin`` / ``_scan_visual_shorts``.

    Opt-in (default report-only) on BOTH engines, including sch_gd (SR-707).

    ⚠ The 2026-06 claim this docstring used to make — "wire_through_body /
    wire_on_body are already 0 corpus-wide (gold = 0), so for those ``strict`` is
    an absolute bar today" — is FALSE as measured. The SR-707 ship-frame sweep
    (2026-08-15, all 103 corpus fixtures) found 26 violations across 7 fixtures,
    including a ``wire_on_body`` on instrumentation_amp and 11 on
    solar_mcu_display; the named crossings moved too (lmr33630, not
    crystal_rotated / mcu_quad_decoupling). This corroborates the SR-963 table in
    design/legacy_vs_sch_gd_lex_2026-08-14.md. Flip ``strict`` per design as each
    reaches 0. See design/sch_gd_scope_A_lethal_wire_hardening_2026-06-08.md and
    :func:`resolve_strict_defaults`."""
    # Single-sourced with the scorecard ratchet (kickoff #2, 2026-06-08): one faithful
    # counter so the build-time emit-block and the corpus gate can never disagree on
    # what's a lethal wire-body defect.
    from silkrein.schematic.authoring.sch_gd.layer1_geometry.wire_hygiene import (
        faithful_lethal_wire_counts,
    )
    wtb = won = cross = 0
    items: list = []
    unread = UnreadSheets("lethal_wire_on_body")
    for shf in unread.sheets(out):
        r = faithful_lethal_wire_counts(shf)
        for exc in r.get("unread", ()):
            unread.note(shf, exc)
        wtb += r["wire_through_body"]
        won += r["wire_on_body"]
        cross += r["cross"]
        for it in r["items"]:
            items.append({"sheet": shf.name, **it})
    total = wtb + won + cross
    if strict_wire_on_body and total > floor:
        first = items[0]["description"] if items else "(none)"
        raise ValueError(
            f"build_project: {total} LETHAL wire-on-body/crossing violation(s) in "
            f"the emitted schematic (wire_through_body={wtb}, wire_on_body={won}, "
            f"cross={cross}, floor={floor}) — refusing (strict_wire_on_body=True). "
            f"First: {first}")
    unread.refuse(strict_wire_on_body, "strict_wire_on_body")
    return {"wire_through_body": wtb, "wire_on_body": won, "cross": cross,
            "total": total, "items": items}


# ─── SR-707: per-engine strictness defaults ────────────────────────────────────
# The four gates above were report-only on BOTH engines, because the flags were
# engine-blind and the LEGACY corpus is measurably not at zero. Since SR-710/SR-987
# sch_gd is the default engine — a different emitter with a different measured
# floor — so the two can carry different defaults. Where sch_gd measures clean,
# the gate REFUSES by default, which buys the MCP agent workflow a guarantee
# legacy cannot make: *an emit that returned ok has no wire-on-pin rake, no
# wire-on-body/crossing, and no net merge.*
#
# MEASURED 2026-08-15, SHIP FRAME, on ALL 103 hand-authored corpus fixtures
# (tests/datasets/hand_authored_references/*/spec.json) — the full corpus, the
# three large fixtures (47 / 68 / 115 parts) included, no shard, no skips, zero
# errors. "Ship frame" means the artifact a caller actually receives —
# ``build_sch(engine='sch_gd')``, i.e. ``run_on_spec`` (the production
# auto-select frame, NOT the cheaper ``cached_run_once`` default frame) followed
# by the final-emit-only serialize flags (``pierce_clear=True``,
# ``horizontal_fields=True``, ``hide_placeholder_pin_numbers=True``). Those flags
# change the FILE and these scans read the FILE, so no other frame is a valid
# basis for this table. The sweep was cross-checked against the real
# ``build_project`` seam on 4 fixtures (2 clean, 2 violating) — identical counts.
#
#   wire_on_pin    0 violations,  0/103 fixtures  -> ON
#   net_merge      0 violations,  0/103 fixtures  -> ON. The gate SR-543 was most
#                  cautious about, and this is the FIRST corpus-wide measurement
#                  of it. The blocker on record — a 3-resistor divider emitting
#                  VOUT/GND bonded — was fixed in SR-581, and
#                  test_lock_incremental_power_drop_does_not_bond_nets now
#                  asserts 0. A merge is the netlist itself being WRONG (one of
#                  two declared nets silently dropped, at ERC WARNING severity),
#                  so this is the most valuable of the four to arm.
#   visual_short  45 violations, 23/103 fixtures  -> OFF. Overlay-kind hits
#                  across the opamp_* family, led_bank4 (4), solar_charger_full
#                  (9), led_single_source, ferrite_bead_pi, crystal_damping_r...
#   wire_on_body  26 violations,  7/103 fixtures  -> OFF. lmr33630 (cross=1),
#                  instrumentation_amp (1), tps546c25 (1), adp5052 (3),
#                  solar_mcu_display (11), solar_charger_pd (2),
#                  solar_charger_full (7). Corroborates the SR-963 ship-frame table
#                  (design/legacy_vs_sch_gd_lex_2026-08-14.md), which the June
#                  docstrings above predate — those still claim wire_through_body
#                  / wire_on_body are "already 0 corpus-wide". They are not.
#
# A gate measured non-zero stays OFF: a refusal gate with false positives fails
# a legitimate build over a defect the caller did not cause (SR-188's lane). The
# two OFF gates stay REPORTED on every build — flipping either is a follow-up
# that must re-run the sweep, not a one-character edit here.
_STRICT_GATES = ("strict_wire_on_pin", "strict_visual_short",
                 "strict_wire_on_body", "strict_net_merge")

_SCH_GD_STRICT_DEFAULTS = {
    "strict_wire_on_pin": True,
    "strict_visual_short": False,
    "strict_wire_on_body": False,
    "strict_net_merge": True,
}


def resolve_strict_defaults(engine: str, **requested: bool | None) -> dict:
    """Resolve the four ``strict_*`` gates for an ALREADY-RESOLVED ``engine``.

    ``None`` means the caller did not choose, and takes the engine's default
    from the measured table above. An explicit ``True``/``False`` always wins,
    in BOTH directions — passing ``strict_wire_on_pin=False`` restores
    report-only on sch_gd, and ``strict_visual_short=True`` opts a caller into
    the gate that is not yet corpus-clean.

    Call this AFTER engine resolution, never before. ``engine="auto"`` no
    longer falls back at all (a CircuitSpec input REFUSES since SR-1729, the
    multi-unit fallback was retired in SR-1730), but an explicit legacy build;
    such a build emits through the LEGACY writer and must therefore get LEGACY
    defaults. Keying off the REQUESTED engine would arm sch_gd's gates over a
    legacy emit whose corpus is not at zero.

    Returns ``{gate: bool}`` for all four gates — the build result reports it as
    ``strict_defaults`` so a caller can see what was applied.
    """
    # One engine since SR-1732. Anything else takes the report-only table, so a gate is
    # never armed by accident over an emitter nobody measured.
    table = (_SCH_GD_STRICT_DEFAULTS if engine == "sch_gd"
             else dict.fromkeys(_STRICT_GATES, False))
    resolved = {}
    for gate in _STRICT_GATES:
        asked = requested.get(gate)
        resolved[gate] = table[gate] if asked is None else bool(asked)
    return resolved




def stacked_symbols_in_sheet(sch_path) -> list:
    """SR-2563: groups of DIFFERENT-ref placed symbols that share one ``(at x y)``.

    A symbol drawn exactly on top of another is never intended, and nothing else
    sees it when the parts are electrically parallel: eight +3V3/GND caps stacked
    pin-on-pin are ERC-clean and netlist-identical to the spec, and the reader
    sees one capacitor with a smeared reference. Power glyphs and flags (``#``
    refs) are left out — a stacked glyph is a separate defect with its own lens —
    and so are units of one multi-unit part. Positions are compared to 0.01 mm.
    Returns ``[{"at": [x, y], "refs": [...]}]`` sorted by position."""
    from silkrein.core import sexpr
    root = sexpr.load(sch_path)
    at_refs: dict = {}
    for node in root[1:] if isinstance(root, list) else ():
        if sexpr.tag_of(node) != "symbol":
            continue
        at = sexpr.first(node, "at")
        ref = next((p[2] for p in sexpr.find_all(node, "property")
                    if len(p) > 2 and p[1] == "Reference"), None)
        if at is None or len(at) < 3 or not ref or str(ref).startswith("#"):
            continue
        key = (round(float(at[1]), 2), round(float(at[2]), 2))
        at_refs.setdefault(key, set()).add(str(ref))
    return [{"at": [x, y], "refs": sorted(refs)}
            for (x, y), refs in sorted(at_refs.items()) if len(refs) > 1]


def _scan_stacked_symbols(out: Path) -> dict:
    """Emit-block scan (SR-2563): :func:`stacked_symbols_in_sheet` over every emitted
    sheet. Report-only (a warning plus the result's ``stacked_symbols`` field),
    never refuses. Returns ``{"total": groups, "items": [{sheet, at, refs}]}``."""
    items: list = []
    unread = UnreadSheets("stacked_symbols")
    for shf in unread.sheets(out):
        try:
            groups = stacked_symbols_in_sheet(shf)
        except Exception as exc:
            unread.note(shf, exc)
            continue
        items.extend({"sheet": shf.name, **g} for g in groups)
    return {"total": len(items), "items": items}


def stacked_symbol_warnings(report: dict) -> list:
    """SR-2563: one warning per stacked group, naming the sheet, point and refs."""
    return [f"stacked symbols: {', '.join(it['refs'])} are drawn on one point "
            f"({it['at'][0]}, {it['at'][1]}) on {it['sheet']} — a reader sees "
            f"one part" for it in (report or {}).get("items", [])]

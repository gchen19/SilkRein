"""The ``engine='sch_gd'`` bridge out of the legacy writer.

Moved verbatim out of ``authoring/sch_writer.py`` by SR-604 (lines 1849-2155 of the
pre-split file). Behavior-preserving: no renames, no signature changes, no
logic edits. ``kicad_mcp.authoring.sch_writer`` re-exports every name here.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

from silkroute.core.authoring.netlist_partition import check_netlist_partition
from silkroute.core.authoring.sch.pose import schematic_view
from silkroute.parts.authoring.pcb.spec_parse import parse_spec

from ..lockfile import (
    Lock,
    LockEntry,
    extract_part_mirrors,
    extract_part_positions,
    load_lock,
    lock_path_for,
    position_hash,
    save_lock,
    spec_pose_keys,
)
from . import sch_pins, sheet_reuse
from .lock_foreign_vertex import reroute_off_moved_pins
from .lock_pin_stitch import stacked_pins, stitch_stacked_pins
from .lock_rake_reroute import reroute_stub_rakes
from .lock_stack_nudge import nudge_off_foreign_stacks
from .lock_wire_square import (
    labels_on_copper,
    reattach_labels,
    square_dragged_wires,
    unseat_from_foreign_wires,
    wire_ends,
)
from .sheets_block import sheet_metadata, sheet_paper


def _gd_lock_pins(
    out: Path, lock_p: Path, circuit, *, preserve_edits: bool,
) -> dict[str, tuple[tuple[float, float], float]]:
    """``{ref: ((x, y), rot)}`` the sch_gd emit must preserve (SR-705).

    Mirrors the legacy engine's decision exactly (see ``build_sch``), so the two
    engines honour ONE contract rather than two lookalikes:

    * a ref with no lock entry is brand-new ⇒ let the placer choose;
    * a ref whose position in the EXISTING ``.kicad_sch`` no longer matches the
      lock's ``last_emitted_hash`` was moved by a human ⇒ pin to where they put
      it;
    * otherwise pin to the LOCKED position, so a placer retune does not drift a
      settled layout;
    * a ref that left the spec simply is not pinned (it is gone from the emit).

    ``preserve_edits=False`` reads nothing and returns ``{}`` — a clean run,
    same as legacy. An absent or corrupt lock also yields ``{}`` (``load_lock``
    degrades), which is what keeps a first build byte-identical.
    """
    if not preserve_edits:
        return {}
    prior = load_lock(lock_p)
    if not prior.parts:
        return {}
    current = extract_part_positions(out)

    # ⚠ TWO FRAMES. The lock records ``res.parts`` — the PLACER frame — while the
    # emitted file is written through ``center_on_page``, a rigid translate of the
    # whole layout. Comparing a file position against a lock position directly
    # therefore reports EVERY part as hand-moved, pins them at their centred
    # coordinates, and centres again: the corpus drifted +6.35 mm per rebuild
    # until this was found. Recover the translation and compare in ONE frame.
    #
    # The delta is the MODE over refs present in both: centring is rigid, so every
    # part the human did not touch shares one delta and the genuinely-moved ones
    # scatter. (Degenerate only if a human moved MORE parts than they left alone,
    # in which case the mode is their edit and the untouched parts read as moved —
    # both still land where the file says, so nothing is lost.)
    dx, dy = _lock_frame(current, prior) or (0.0, 0.0)

    pins: dict[str, tuple[tuple[float, float], float]] = {}
    for part in circuit.parts:
        entry = prior.parts.get(part.ref)
        if entry is None:
            continue                          # brand-new ref — let the placer choose
        here = current.get(part.ref)
        if here is not None:
            # Back into the placer frame before comparing / pinning.
            placer = ((here[0][0] - dx, here[0][1] - dy), here[1])
            if position_hash(placer[0], placer[1]) != entry.last_emitted_hash:
                pins[part.ref] = placer       # human moved it — honour the edit
                continue
        pins[part.ref] = (entry.at_mm, entry.rotation_deg)
    return pins


def _lock_frame(current, prior) -> tuple[float, float] | None:
    """The translation the file was emitted with: the MODE of (file - lock) over
    the refs both know (see :func:`_gd_lock_pins`). ``None`` with nothing shared."""
    from collections import Counter
    votes: Counter = Counter()
    for ref, (at, _rot) in current.items():
        entry = prior.parts.get(ref)
        if entry is not None:
            votes[(round(at[0] - entry.at_mm[0], 3),
                   round(at[1] - entry.at_mm[1], 3))] += 1
    return votes.most_common(1)[0][0] if votes else None


def _gd_lock_frame(out: Path, lock_p: Path, *, preserve_edits: bool):
    """SR-2352: the page frame a lock-preserving rebuild re-emits in, or ``None``.

    The pins are in the PLACER frame and the file is centred afterwards, so a hand
    edit that changes the content's extent re-centred the whole sheet and moved the
    hand-moved part one grid step off the user's position. Holding the previous
    build's frame (``serialize``'s ``center_on_page=(dx, dy)``) keeps every
    preserved part exactly where the file had it."""
    if not preserve_edits:
        return None
    prior = load_lock(lock_p)
    if not prior.parts:
        return None
    return _lock_frame(extract_part_positions(out), prior)


def _gd_lock_mirrors(
    out: Path, lock_p: Path, circuit, *, preserve_edits: bool,
) -> dict[str, str | None]:
    """``{ref: mirror}`` the emit must preserve alongside :func:`_gd_lock_pins`
    (SR-1537). The position hash cannot see a reflection, so the file's own
    ``(mirror …)`` is honoured for every locked ref still in the file — a hand
    mirror, or ``mirror_symbol``'s, survives the rebuild. A ref the lock knows but
    the file lost falls back to the lock's recorded mirror. ``{}`` (and so a
    byte-identical rebuild) without a lock or with ``preserve_edits=False``."""
    if not preserve_edits:
        return {}
    prior = load_lock(lock_p)
    if not prior.parts:
        return {}
    current = extract_part_mirrors(out)
    return {part.ref: current.get(part.ref, prior.parts[part.ref].mirror)
            for part in circuit.parts if part.ref in prior.parts}


def _gd_apply_lock_pins(res, circuit, pins, mirrors=None) -> list[str]:
    """Re-pose each pinned ref onto its preserved placement. Returns the refs moved.

    ⚠ This is the CHOKE-POINT half of SR-705 (see SR-720 for the other half). The
    pipeline plans the layout as if these parts were free and they are moved back
    afterwards, so nothing planned AROUND them: a pin far from where the placer
    wanted the part can leave it overlapping a body, or leave its wires meeting
    neighbours at odd angles. Legibility is therefore not guaranteed here —
    CONNECTIVITY is, which is the property the lock contract is actually about.

    Connectivity survives because ``_remap_part_rigid`` drags every wire endpoint,
    net label, power symbol and no-connect anchored on each OLD pad tip onto the
    matching NEW pad tip, per-pad so a rotation change stays consistent. It is
    passed ``own_nets`` so it cannot kidnap a FOREIGN net's glyph off a
    transiently-stacked pin — the SR-103 guard class, and the same failure SR-658 hit
    in the cap-nudge path.
    """
    if not pins:
        return []
    from ..sch_gd.glue import _remap_part_rigid

    nets_of: dict[str, set[str]] = {}
    # SR-738: also the PER-PAD spec net, which is what makes the drag guard correct.
    # ``own_nets`` alone is a name test against SPEC names, and a Layer-2 template
    # names its wires after the template (``XTAL:U1``), so the preserved part's own
    # wires failed the test, stayed behind, and the part detached from its nets —
    # 4 spec nets emitting as 6 on ``crystal_load_caps``, kicad-cli-only.
    pad_nets_of: dict[str, dict[str, str]] = {}
    spec_net_names: set[str] = set()
    for net in circuit.nets:
        spec_net_names.add(net.name)
        for ref, _pad in net.nodes:
            nets_of.setdefault(str(ref), set()).add(net.name)
            pad_nets_of.setdefault(str(ref), {})[str(_pad)] = net.name

    moved: list[str] = []
    for ref in sorted(pins):
        part = res.parts.get(ref)
        if part is None or part.at_mm is None:
            continue
        (px, py), prot = pins[ref]
        # SR-1537: a mirror to restore is passed only when it differs, so a
        # rebuild with no mirror edit makes exactly the pre-SR-1537 calls.
        mir_kw = ({"new_mirror": mirrors[ref]}
                  if mirrors and ref in mirrors
                  and mirrors[ref] != getattr(part, "mirror", None) else {})
        if (position_hash(part.at_mm, part.rotation_deg)
                == position_hash((px, py), prot)) and not mir_kw:
            continue                          # already where it should be
        try:
            _remap_part_rigid(res.geometry, res.parts, ref, (px, py), prot,
                              res.catalog, own_nets=nets_of.get(ref),
                              pad_nets=pad_nets_of.get(ref),
                              spec_net_names=spec_net_names, **mir_kw)
        except Exception:
            continue                          # never fail a build on a stale pin
        moved.append(ref)
    return moved


def _gd_repair_reposed_wires(res, circuit, moved: list[str]) -> int:
    """SR-1877: re-route the wire runs a lock re-pose left on a body or a foreign pin.

    :func:`_gd_apply_lock_pins` moves each preserved part back by dragging its
    wire ENDPOINTS pad-to-pad. That keeps every wire attached, and it is all the
    drag can promise: the run between the endpoints was routed for where the
    part used to be. On the incremental 3-resistor divider the dragged VOUT run
    came to rest on R1.1's pin tip and down through R1's body — VIN and VOUT one
    net, ERC-clean, 0 ``lethal_net_merge``, ``ok: true``.

    ``reroute_dirty_hops`` is the pass that fixes exactly that shape (a run
    through a body or across a foreign pin, endpoints fixed), so run it once
    here, on the re-posed geometry. Only when a pin actually moved a part — a
    build with no lock, or a lock nothing departed from, never reaches it — only
    on the spec nets that touch a moved part, and only the runs it finds dirty
    change. A wire a Layer-2 template named after itself (``XTAL:U1``, SR-738) is
    left alone: its pins cannot be told from foreign ones by name, and rerouting
    it on that basis is how to break the netlist rather than mend it. Returns
    the number rerouted."""
    if not moved:
        return 0
    from ..sch_gd._util import _lib_id
    from ..sch_gd.layer1_geometry.wire_cleanup import dedup_collinear, reroute_dirty_hops
    from .geometry import body_world_bbox, pin_outward_unit, pin_world_position

    catalog = res.catalog
    ref_bboxes, pin_tips, pin_outward = {}, {}, {}

    def _measure(ref, part) -> None:
        try:
            bbox = body_world_bbox(part, _lib_id(part), catalog)
            tips = {str(pad): pin_world_position(part, str(pad), catalog)
                    for pad in catalog.pin_numbers(_lib_id(part))}
            out = {pad: pin_outward_unit(part, pad, catalog) for pad in tips}
        except Exception:
            return                            # an unresolvable symbol is not an obstacle
        ref_bboxes[ref] = bbox
        for pad, xy in tips.items():
            pin_tips[(ref, pad)] = (xy[0], xy[1])
            pin_outward[(round(xy[0], 3), round(xy[1], 3))] = out[pad]

    for ref, part in res.parts.items():
        _measure(ref, part)
    net_pins = {n.name: {(str(r), str(p)) for r, p in n.nodes} for n in circuit.nets}
    net_members = {name: {r for r, _p in pins} for name, pins in net_pins.items()}
    touched = frozenset(name for name, refs in net_members.items() if refs & set(moved))
    n = reroute_dirty_hops(
        res.geometry, ref_bboxes=ref_bboxes, net_members=net_members, pin_tips=pin_tips,
        net_pins=net_pins, pin_outward=pin_outward, only_nets=touched,
        keep_own_pins=True)   # SR-3391: a run through R1.2 lost R1.2 when redrawn end to end
    if n:
        dedup_collinear(res.geometry)
    return n


def _square_and_repair(res, circuit, moved, ends, on_wire, stacked=()) -> None:
    """SR-3635: after a lock re-pose, square the runs it slanted, wire back each pin it
    left behind on a stacked tip (SR-3659), repair the dirty hops (SR-1877) and the runs
    left raking a pin stub (SR-3642), then put back on its net's wires every label the
    passes left off them — a label off its wire renames the net
    (``Net-(U1-Pin_1)`` for ``OUT``)."""
    if not moved:
        return
    net_pins = {n.name: {(str(r), str(p)) for r, p in n.nodes} for n in circuit.nets}
    square_dragged_wires(res, ends, moved, net_pins)
    stitch_stacked_pins(res, stacked, moved, net_pins)
    reroute_off_moved_pins(res, moved, net_pins)                  # SR-3663
    _gd_repair_reposed_wires(res, circuit, moved)
    reroute_stub_rakes(res, moved, net_pins)
    reattach_labels(res, on_wire, moved, net_pins)
    unseat_from_foreign_wires(res, moved, net_pins)               # SR-3642


def _nudge_square_and_repair(res, circuit, moved, ends, on_wire, stacked) -> list[str]:
    """SR-3663: step each part the user did not move off a re-posed part's pin of
    another net (``lock_stack_nudge``), then :func:`_square_and_repair` the re-posed
    and the stepped parts together. Returns the refs stepped."""
    nudged, restacked = nudge_off_foreign_stacks(res, circuit, moved)
    _square_and_repair(res, circuit, [*moved, *nudged], ends, on_wire,
                       [*stacked, *restacked])
    return nudged


def _sub_sheet_single_pin_flag_nets(circuit, one_global_nets, *, sub_sheet: bool) -> frozenset:
    """SR-2495: the promoted sheet-local nets of a hierarchy's sub-sheet that are
    certain to ship as a FLAG — one pin here, so one label, and that label is the one
    ``promote_one_label_per_net`` turns into a ``global_label`` after the solve.

    SR-2434 reserved a single-pin flag's outline (``flag_keepout``) and SR-1293 sized it
    hex-wide, but both read ``hex_label_nets``, which held only the cross-sheet nets.
    A promoted net's flag appears after the solve, so the solve placed and routed
    around a plain label: on ``cross_sheet/rp2040_flash_gpio`` the QSPI_SS hop ran
    through the U2 QSPI flag stack and the gpio header's labels were re-posed across
    each other's stubs, 15 ``wire_across_flags``. Telling the solve these nets are
    flags clears all 15.

    Sub-sheets only: on a single sheet the same re-sizing was measured and rejected
    for the promoted nets (SR-2135: LETHAL unchanged, +4 HARD), so a single-sheet build
    gets the empty set and stays byte-identical. A net with two or more pins here is
    left out — the pass picks WHICH of its labels to promote, so none is known to be
    a flag during the solve."""
    if not (sub_sheet and one_global_nets):
        return frozenset()
    return frozenset(n.name for n in circuit.nets
                     if n.name in one_global_nets and len(n.nodes) == 1)


def _solve_flag_nets(circuit, global_nets, hierarchical_nets, one_global_nets, *,
                     sub_sheet: bool) -> frozenset:
    """Every net the solve must size and keep out as a FLAG (``hex_label_nets``): the
    cross-sheet nets (SR-1293) plus a sub-sheet's single-pin promoted nets (SR-2495).
    Empty on a single-sheet build, so that path stays byte-identical."""
    return (frozenset(global_nets or ()) | frozenset(hierarchical_nets or ())
            | _sub_sheet_single_pin_flag_nets(circuit, one_global_nets, sub_sheet=sub_sheet))


def _gd_backfill_cross_sheet_labels(res, circuit, hierarchical_nets, global_nets) -> list[str]:
    """Give every cross-sheet net on this sub-sheet at least one label (SR-706).

    Marking a net "global" only changes the KIND of label the serializer emits for
    labels that ALREADY EXIST. The sch_gd router does not have to emit any: a net
    whose pins all sit on this sheet and are reachable by wire is legitimately
    drawn as bare copper, with no label anywhere. That is correct on a single
    sheet and WRONG the moment the net continues on another sheet — the two halves
    then have nothing to bind by name, so the project netlist splits.

    Measured on the ``TWO_STAGE_DIVIDER`` fixture: MID is wired R1.2–R2.1 on
    stage_a and labelled only on stage_b, so KiCad reported ``Net-(R1-Pad2)``
    (2 pins) alongside a 1-pin ``MID`` instead of one 3-pin MID — ERC-clean and
    silently wrong, exactly the class the netlist-equivalence gate exists for.

    Anchors on the net's first pin tip by sorted ``(ref, pad)`` so the choice is
    placement-independent. Returns the nets it backfilled (diagnostic).
    """
    from ..sch_gd.ir import LabelGlyph
    from .geometry import pin_outward_unit, pin_world_position

    wanted = set(hierarchical_nets) | set(global_nets)
    if not wanted:
        return []
    labelled = {lab.net for lab in res.geometry.labels}
    labelled |= {ps.net for ps in res.geometry.power_symbols}
    added: list[str] = []
    for net in circuit.nets:
        if net.name not in wanted or net.name in labelled:
            continue
        for ref, pad in sorted((str(r), str(p)) for r, p in net.nodes):
            part = res.parts.get(ref)
            if part is None:
                continue
            try:
                at = pin_world_position(part, pad, res.catalog)
                ox, _oy = pin_outward_unit(part, pad, res.catalog)
            except Exception:
                continue
            # Text grows away from the body, matching the port-label convention.
            res.geometry.labels.append(LabelGlyph(
                at=at, net=net.name, rotation=0.0,
                justify="right" if ox < 0 else "left", is_port=True))
            added.append(net.name)
            break
    return added


def known_lever_names() -> frozenset[str]:
    """The keyword names a caller may put in ``sch_gd_levers`` (SR-1438) — every
    public parameter of ``glue._run_once`` except the spec itself and the
    CONTEXT / plumbing kwargs this bridge owns (``diag``, ``pinned_refs``,
    ``hex_label_nets``, ``do_score``, the ``_``-private ones). Single-sourced
    from the signature so a new lever is reachable from the MCP tool the day it
    is added, and a removed one stops validating the same day. Lives on the
    seam, not in ``glue``, so the emitter is untouched by the check."""
    import inspect

    from ..sch_gd.glue import _run_once
    own = {"spec", "diag", "pinned_refs", "hex_label_nets", "do_score"}
    return frozenset(
        name for name in inspect.signature(_run_once).parameters
        if name not in own and not name.startswith("_"))


def _lock_pins_minus_draw(
    spec: dict, r, pinned: dict, pinned_mirrors: dict,
) -> tuple[list[str], dict, dict]:
    """Split the lock pins into the refs a ``draw`` entry outranks and the rest.

    SR-2151: a ``draw`` entry in THIS spec outranks the lock for the parts it
    holds (placed, adopted, and the part it is measured from). The lock pins
    a part whose file position still matches ``last_emitted_hash`` to the
    LOCKED position — right for a placer retune, wrong for an author who
    changed a ``place`` or chain between two builds into one directory: the
    pipeline posed the part where the new spec said and the re-pose moved it
    back to where the previous spec put it, reported as ``drift`` with no
    mention of the lock (round-5 arms lost most of their builds to it).
    Parts no entry holds keep the hand-edit contract unchanged.

    Returns ``(lock_yielded, pins, mirrors)``: the sorted refs the lock yielded
    on, and the pin / mirror maps with those refs removed.
    """
    from ..sch_gd.draw_report import draw_held_refs

    held = draw_held_refs(spec, getattr(r, "diag", None)) if pinned else set()
    lock_yielded = sorted(k for k in pinned if k in held)
    pins = {k: v for k, v in pinned.items() if k not in held}
    mirrors = {k: v for k, v in pinned_mirrors.items() if k not in held}
    return lock_yielded, pins, mirrors


def _lock_pins_minus_respec(
    lock_p: Path, circuit, pinned: dict, mirrors: dict | None = None,
) -> tuple[dict, dict | None]:
    """Drop the lock pins a changed SPEC pose outranks. Returns ``(pins, report)``.

    SR-3278: a part's ``at_mm`` / ``rotation_deg`` seed the solve, so a spec that
    changes one lays the WHOLE sheet out differently. The lock then moved every
    part back to the previous build's pose by dragging wire endpoints across a
    sheet routed for the new one: on a 5-part 555, ``rotation_deg: 90`` on U1
    bonded GND to OUT and DIS to VCC, and ``build_project`` refused the rebuild.

    So when any part's spec pose differs from the one its lock entry recorded,
    the previous build's poses are not a settled layout to hold — they are the
    answer to a question the author has stopped asking. Only a HAND EDIT (file
    position off the lock's ``last_emitted_hash``, or a file ``(mirror …)`` off
    the lock's, SR-1537) of a part whose own spec pose is unchanged stays pinned.
    Releasing just the changed parts is not enough:
    measured on the same fixture with U1 and R1 re-seeded, pinning the other
    three split DIS in two.

    ``report`` is ``None`` when no spec pose changed (the pins come back as they
    went in), and for a lock written before SR-3278, which recorded no spec pose.
    """
    if not pinned:
        return pinned, None
    prior = load_lock(lock_p).parts
    now = spec_pose_keys(circuit.parts)
    changed = sorted(r for r in pinned
                     if prior[r].spec_pose is not None and prior[r].spec_pose != now.get(r))
    if not changed:
        return pinned, None
    # #443: a pin AT the lock's own pose is not an edit either — a part the ship's
    # strip repair moved is locked where the build solved it, hashed where it shipped
    hand = {r for r, (at, rot) in pinned.items()
            if (position_hash(at, rot) != prior[r].last_emitted_hash
                and position_hash(at, rot) != position_hash(prior[r].at_mm,
                                                            prior[r].rotation_deg))
            or (mirrors or {}).get(r, prior[r].mirror) != prior[r].mirror}
    kept = {r: v for r, v in pinned.items() if r in hand and r not in changed}
    report = {"changed": changed,
              "released": sorted(r for r in pinned if r not in kept and r not in changed),
              "hand_edits_kept": sorted(kept)}
    if hand & set(changed):
        report["hand_edits_overridden"] = sorted(hand & set(changed))
    return kept, report


def _lock_of(placed, circuit, solved_at=None) -> Lock:
    """The lock of an emitted placement: each part's pose, and the spec pose it
    was solved from (SR-3278). #443: a part the ship's strip repair moved
    (``solved_at``: ``{ref: where the build solved it}``) is locked where the build
    put it — that is the pose a rebuild re-poses and reproduces — while its hash is
    the sheet's, so the next rebuild does not read the repair as a hand edit."""
    spec_poses = spec_pose_keys(circuit.parts)
    solved_at = solved_at or {}
    return Lock(parts={
        ref: LockEntry(
            at_mm=solved_at.get(ref, placed[ref].at_mm),
            rotation_deg=placed[ref].rotation_deg,
            last_emitted_hash=position_hash(
                placed[ref].at_mm, placed[ref].rotation_deg),
            mirror=getattr(placed[ref], "mirror", None),
            spec_pose=spec_poses.get(ref),
        )
        for ref in sorted(placed) if placed[ref].at_mm is not None
    })


def _refresh_lock(lock_p: Path, placed, circuit, *, preserve_edits: bool,
                  solved_at=None) -> bool:
    """Write the lock of the emitted placement; ``True`` when it was written.

    SR-3357: ``preserve_edits=False`` creates no lock, but it must not leave an
    earlier build's entries describing a sheet it just replaced — the next default
    build reads every part off its ``last_emitted_hash`` as a hand edit and pins it
    there (buck toy, U1 turned then turned back: refused on 5 pin rakes). So a lock
    already on disk is rewritten to this sheet, as SR-3272 / SR-3311 re-stamp its
    top-level fingerprint."""
    if not (preserve_edits or lock_p.is_file()):
        return False
    save_lock(lock_p, _lock_of(placed, circuit, solved_at))
    return True


def _charged(res, fn, *args, **kw):
    """``fn(*args, **kw)``, its bounded work (SR-3114) on ``res``'s own ledger."""
    from ..sch_gd import work_bound
    with work_bound.on(res):
        return fn(*args, **kw)


def _work_bound_report(res) -> dict:
    from ..sch_gd import work_bound
    return work_bound.report(res)


def _promote_one_global(res, out, one_global_nets, circuit):
    """SR-1797's promotion on the written file, charged to the build (SR-3114);
    ``None`` when the build asked for none."""
    if not one_global_nets:
        return None
    from .one_global_label import promote_one_label_per_net
    return _charged(res, promote_one_label_per_net, out, one_global_nets, circuit=circuit,
                    parts=res.parts, catalog=res.catalog)


def _label_kind_passes(res, out, one_global_nets, hierarchical_nets, circuit) -> dict:
    """The passes that rewrite labels on the written sheet, in order, as
    the result keys they report under (each absent when its pass had nothing to do):
    ``one_global_label`` — SR-1797's promotion (:func:`_promote_one_global`) — then
    ``one_hier_port`` — #154, one ``hierarchical_label`` per net of
    ``hierarchical_nets`` and the net's other labels plain (``one_hier_port``) — and
    last ``flag_body_clear`` (#26), which moves a flag out of a part body."""
    reports = {"one_global_label": _promote_one_global(res, out, one_global_nets, circuit)}
    if hierarchical_nets:
        from .one_hier_port import one_port_per_net
        reports["one_hier_port"] = one_port_per_net(out, hierarchical_nets)
    from .flag_body_clear import clear_flags_off_bodies
    reports["flag_body_clear"] = _charged(res, clear_flags_off_bodies, out, circuit=circuit,
                                          parts=res.parts, catalog=res.catalog)
    return {k: v for k, v in reports.items() if v is not None}


@contextmanager
def _ship_writer(ser_to, one_global_nets, circuit):
    """SR-3292: hand ``sch_gd.trunk_destrike`` the file exactly as this module writes
    it (the serializer, then the one-global-label promotion) for the duration of a
    build, so its keep rule scores the sheet that ships — before ``flag_body_clear``
    (#26), a polish of that sheet which must not steer the keep rule."""
    from ..sch_gd.trunk_destrike import SHIP_WRITER

    def ship_file(geometry, parts, catalog, path, net_intent, driven):
        ser_to(geometry, parts, catalog, path, net_intent, driven)
        if one_global_nets:
            from .one_global_label import promote_one_label_per_net
            promote_one_label_per_net(path, one_global_nets, circuit=circuit,
                                      parts=parts, catalog=catalog)
    token = SHIP_WRITER.set(ship_file)
    try:
        yield
    finally:
        SHIP_WRITER.reset(token)


def _strip_hold(spec, pins_now, lock_p=None) -> set:
    """#443: the parts the ship frame's strip repair may not move on this build: every
    part re-posed somewhere other than where the last build solved it — a hand edit,
    an ``sch_at_mm`` pin — and every part the author's ``draw`` grammar names (a
    ``place`` entry, a chain's anchor or member). A part the lock holds at its own
    solved pose is not held: the repair is a function of the sheet, so on an
    unchanged neighbourhood it ships the part where it shipped before."""
    refs = {str(p.get("ref")) for p in (spec or {}).get("parts", ()) if isinstance(p, dict)}
    prior = load_lock(lock_p).parts if (pins_now and lock_p is not None) else {}
    held = {r for r, (at, rot) in (pins_now or {}).items()
            if r not in prior or position_hash(at, rot) != position_hash(
                prior[r].at_mm, prior[r].rotation_deg)}

    def walk(x) -> None:
        if isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, (list, tuple)):
            for v in x:
                walk(v)
        elif isinstance(x, str):
            held.update(t for t in re.split(r"[^A-Za-z0-9_+-]+", x) if t in refs)
    walk((spec or {}).get("draw") or ())
    return held


def _carry_strip_moves(res, moves, solved_at: dict) -> None:
    """#443: the strip repair moved parts on the serializer's centred copy; move them
    on the build too, so the passes that read the written file with ``res.parts``
    find each part where the sheet has it, and record in ``solved_at`` where the
    build had solved each one (the pose the lock keeps, see :func:`_lock_of`)."""
    from dataclasses import replace as _replace
    for ref, (dx, dy) in (moves or {}).items():
        part = res.parts.get(ref)
        if part is not None:
            solved_at.setdefault(ref, part.at_mm)
            res.parts[ref] = _replace(part, at_mm=(part.at_mm[0] + dx, part.at_mm[1] + dy))


class _StripShip:
    """#443: the public writer's side of the ship frame's part repair — the parts a
    build holds (:func:`_strip_hold`), each serialization's moves, and carrying the
    shipped sheet's moves onto the build (:func:`_carry_strip_moves`)."""

    def __init__(self, spec, lock_p):
        self.spec, self.lock_p = spec, lock_p
        self.hold: set = set()
        self.frames: dict = {}
        self.solved: dict = {}

    def holding(self, triple):
        """``_pins.with_lock``'s ``(yielded, pins, mirrors)``, passed through; the
        build's holds are read off its pins."""
        self.hold = _strip_hold(self.spec, triple[1], self.lock_p)
        return triple

    def frame(self, res) -> dict:
        """A fresh ``frame_out`` for one serialization of ``res`` (the last one wins)."""
        self.frames[id(res)] = {}
        return self.frames[id(res)]

    def carried(self, res):
        """``res`` with its last serialization's moves carried onto its parts."""
        _carry_strip_moves(res, self.frames.get(id(res), {}).get("strip_moves"), self.solved)
        return res


def _build_sch_via_sch_gd(
    spec, out: Path, sheet_uuid: str, *,
    extra_lib_symbols: Optional[dict] = None,
    stock_library_root: Optional[Path | str] = None,
    preserve_edits: bool = True,
    instance_project: str = "",
    hierarchical_nets: dict | None = None,
    global_nets: dict | None = None,
    one_global_nets: dict | None = None,
    instance_path: str | None = None,
    emit_sheet_instances_block: bool = True,
    skip_pwr_flag_for=(),
    lever_budget_seconds: float | None = None,
    sch_gd_levers: dict | None = None,
) -> dict:
    """``engine='sch_gd'`` emit path (kickoff #1). Emit a single-sheet ``.kicad_sch``
    through the sch_gd judgment pipeline (``run_on_spec`` -> ``serialize_to_file``)
    instead of the legacy spring placer, returning the same ``build_sch`` contract.

    Constraints of this first slice (documented on ``build_sch(engine=...)``):
      - dict spec only — ``run_on_spec`` resolves ``_lib_symbols`` from the spec; a
        ``CircuitSpec`` carries no ``_lib_symbols`` to forward, so it is rejected.
      - no ``stock_library_root`` — the sch_gd catalog is preloaded-only.

    Edit-preservation IS honoured (SR-705), on the legacy engine's lock contract:
    :func:`_gd_lock_pins` decides what to preserve and :func:`_gd_apply_lock_pins`
    re-poses those refs after the pipeline. The pipeline itself does not yet plan
    around a pin — see SR-720 and the warning on the latter.
    """
    from ..sch_gd.draw_report import build_draw_report
    from ..sch_gd.serialize import serialize_to_file

    if not isinstance(spec, dict):
        raise ValueError(
            "build_sch(engine='sch_gd') requires a dict spec (run_on_spec reads "
            "_lib_symbols from it); pass the JSON spec, not a CircuitSpec")
    if stock_library_root is not None:
        raise ValueError(
            "build_sch(engine='sch_gd') does not support stock_library_root yet; "
            "supply symbols via the spec's _lib_symbols or extra_lib_symbols")

    # Merge an explicit extra_lib_symbols into the spec's _lib_symbols (run_on_spec
    # only reads spec['_lib_symbols']).
    # #404: the schematic reads ``sch_at_mm`` / ``sch_rotation_deg`` over the legacy keys.
    spec_for_gd = dict(schematic_view(spec))
    if extra_lib_symbols:
        merged = dict(spec.get("_lib_symbols") or {})
        merged.update(extra_lib_symbols)
        spec_for_gd["_lib_symbols"] = merged

    _pins = sch_pins.Session(circuit := parse_spec(spec_for_gd, strict=False))  # #405
    lock_p = lock_path_for(out)
    pinned = _gd_lock_pins(out, lock_p, circuit, preserve_edits=preserve_edits)
    pinned_mirrors = _gd_lock_mirrors(out, lock_p, circuit, preserve_edits=preserve_edits)
    # SR-3278: a changed spec pose outranks the previous build's poses.
    pinned, lock_yielded_to_spec = _lock_pins_minus_respec(
        lock_p, circuit, pinned, pinned_mirrors)
    held_frame = (_gd_lock_frame(out, lock_p, preserve_edits=preserve_edits)
                  if pinned else None)
    # SR-708: ``lever_budget_seconds`` is the ONLY production seam into budgeted
    # lever selection. ``None`` (the default) keeps the call literally BARE —
    # ``run_on_spec(spec_for_gd)`` — which is what makes the default emit path
    # byte-identical: a bare call is the only shape that takes the unbudgeted
    # combo memo, and the size gate above 30 parts still short-circuits to one
    # unselected pass. Pass a budget to open that gate (glue.run_on_spec treats
    # the budget as CONTEXT, not a lever override, so selection still runs).
    _budget_kw = ({} if lever_budget_seconds is None
                  else {"lever_budget_seconds": lever_budget_seconds})
    # SR-1155: the second seam. A budget opens the SEARCH; this pins a specific
    # lever, which is the only way to reach one the search cannot afford.
    # Measured on pic_programmer (60 parts): `interior_pin_labels` is rung 10
    # of 12 in the legibility-rescue ladder and the rescue is metered from the
    # candidate search's leftover (SR-817), so with est_pass_seconds = 275.9 a
    # 300 s budget buys ONE unit, the plain build spends it, and the rescue
    # gets zero. Reaching that rung needs ~1656 s per demo against 159 s for a
    # pinned build — so a budget is not a usable substitute here.
    #
    # ⚠ An explicit lever sets `overriding` in run_on_spec and BYPASSES
    # selection. That is harmless above the 30-part gate (nothing was being
    # selected anyway) but NOT below it: a caller who pins a lever on a small
    # design trades its whole combo sweep for that one flag. Pass this per
    # design, never blanket. `None`/`{}` ⇒ the call shape is unchanged and the
    # emit is byte-identical.
    _lever_kw = dict(sch_gd_levers or {})
    # SR-1293: tell the solver which nets it will emit as global/hierarchical
    # labels. KiCad draws those with a hex chevron (+3.353 mm, measured off
    # kicad-cli's own SVG), but every "scorer-faithful" bbox helper sized every
    # label as plain — so a promoted label was PLACED as if narrow and its real
    # ink landed on the neighbour. This is the only point that knows both, since
    # the solve completes before ``global_nets`` reaches ``serialize`` below.
    # CONTEXT, not a lever: it does not bypass lever selection (see
    # run_on_spec._CONTEXT_KWARGS). Empty on a single-sheet build ⇒
    # byte-identical.
    _hex_nets = _solve_flag_nets(circuit, global_nets, hierarchical_nets, one_global_nets,
                                 sub_sheet=hierarchical_nets is not None
                                 or instance_path is not None)
    if _hex_nets:
        _lever_kw["hex_label_nets"] = _hex_nets
    # #443: ``strip`` is the ship's part repair (its holds, moves and the lock's poses)
    preserved_refs, lock_yielded, lock_nudged, strip = [], [], [], _StripShip(spec_for_gd, lock_p)
    # SR-3275: keep the sheet, or rebuild its recorded combo, when nothing it is a
    # function of has changed (sheet_reuse). Policy ``off`` — every direct caller —
    # reads and writes no record and takes the path below unchanged.
    _reuse = sheet_reuse.Session(
        out, spec_for_gd, _budget_kw, _lever_kw,
        lock_expected=lock_p if preserve_edits else None, bridge={
            "out": str(out.resolve()), "sheet_uuid": sheet_uuid,
            "instance_project": instance_project, "instance_path": instance_path,
            "hierarchical_nets": hierarchical_nets, "global_nets": global_nets,
            "one_global_nets": one_global_nets, "sch_gd_levers": sch_gd_levers,
            "emit_sheet_instances_block": emit_sheet_instances_block,
            "skip_pwr_flag_for": sorted(skip_pwr_flag_for or ()),
            "preserve_edits": preserve_edits, "pinned": pinned,
            "pinned_mirrors": pinned_mirrors, "held_frame": repr(held_frame)})
    if _reuse.kept_result is not None:
        return _reuse.kept_result


    def _build(lever_kw):
        nonlocal preserved_refs, lock_yielded, lock_nudged
        r = _reuse.run(spec_for_gd, _budget_kw, lever_kw)
        lock_yielded, pins_now, mirrors_now = strip.holding(_pins.with_lock(  # #405, #443
            r, held_frame, *_lock_pins_minus_draw(spec_for_gd, r, pinned, pinned_mirrors)))
        # Order matters: re-pose the preserved parts BEFORE backfilling cross-sheet
        # labels, so the backfill anchors on each net's FINAL pin tip. The reverse
        # order also works (the re-pose drags a label sitting on a pad tip along with
        # it), but only by relying on that drag — this way the backfill is computed
        # from the placement that will actually be emitted.
        ends, on_wire, stacked = (wire_ends(r), labels_on_copper(r),
                                  stacked_pins(r, circuit, pins_now or ()))
        preserved_refs = _pins.split_moved(
            r, moved := _gd_apply_lock_pins(r, circuit, pins_now, mirrors_now))
        lock_nudged = _nudge_square_and_repair(r, circuit, moved, ends, on_wire, stacked)
        _gd_backfill_cross_sheet_labels(
            r, circuit, hierarchical_nets or {}, global_nets or {})
        return r

    # horizontal_fields=True: the public artifact renders Reference/Value text
    # horizontal regardless of body rotation (see serialize() — fixes the corpus-wide
    # value-over-body defect where 90°/270° parts piled vertical value text across the
    # body/wires). Final-emit-only: the scoring serializations leave it OFF so
    # selection / the lethal floor stay byte-identical (no placement reflow).
    def _ser_to(geometry, parts, catalog, path, net_intent, driven, frame_out=None):
        serialize_to_file(
            geometry, parts, catalog, path,
            # paper="auto" (SR-279): smallest A-series page holding the content.
            # Resolves to "A4" (byte-identical) for anything that fits A4; only
            # overflowing boards escalate instead of spilling past the frame.
            paper=sheet_paper(circuit), sheet_uuid=sheet_uuid,           # #364
            instance_project=instance_project,
            horizontal_fields=True,
            # SR-2352: a lock-preserving rebuild holds the frame its file was emitted
            # in, so re-centring cannot move a preserved part off the user's spot.
            # #405: the frame authored pins fix outranks both.
            center_on_page=_pins.frame_of(
                geometry, held_frame if held_frame is not None else True),
            # SR-1025: the de-stack's outward-ring escape is ship-frame-only (see
            # serialize()'s ``destack_escape_rings`` note) — the public artifact,
            # the golden harness and the floor/scaffold gates ask for it explicitly.
            destack_escape_rings=True,
            # SR-2003: the public artifact draws no title on a cluster box whose name
            # the grouping invented; ship-frame-only (see serialize()'s note).
            omit_invented_titles=True,
            # SR-2077: the public artifact carries no wire written with two identical
            # endpoints (nor the junction dot one seeds); ship-frame-only.
            collapse_point_wires=True,
            # SR-2167: a PWR_FLAG stacked on its rail glyph is turned off the
            # glyph's ink instead of overprinting it; ship-frame-only.
            turn_stacked_flags=True,
            # SR-2314: a stubless glyph drawn back along its own pin (op-amp V+/V-
            # PWR_FLAGs) is turned to point away from the part; ship-frame-only.
            turn_flags_off_own_pin=True,
            # #443: a caption in an IC's pin-name strip is moved to another side
            # of its part; ship-frame-only.
            strip_caption_repair=True,
            # #443: and a two-pin part standing in one is moved out of it whole —
            # never one a lock, an ``sch_at_mm`` pin or the author's ``draw`` holds.
            strip_body_repair=True, strip_hold=frozenset(strip.hold), frame_out=frame_out,
            # SR-1102/SR-1411: R25 driver/consumers/purpose as hidden symbol properties
            # (computed per sheet from the narrowed spec, so a sub-sheet carries
            # only the endpoints that live on it; the extractor re-unions them).
            net_intent=net_intent,
            # Multi-sheet contract (SR-706). All five are single-sheet no-ops by
            # default, so the single-sheet emit stays byte-identical; on a sub-sheet
            # they carry the cross-sheet label kinds, this sheet's instance path, the
            # root-only sheet_instances suppression, and the elected PWR_FLAG owner.
            hierarchical_nets=hierarchical_nets,
            global_nets=global_nets,
            instance_path=instance_path,
            emit_sheet_instances_block=emit_sheet_instances_block,
            skip_pwr_flag_for=skip_pwr_flag_for,
            # Suppress the connector-as-IC placeholder's sequential pin NUMBERS on the
            # shipped artifact — they're unreadable noise crammed under the net labels
            # (map_ic_footprint fallback, SR-181). Final-emit-only, like horizontal_fields;
            # the netlist pin→pad data is unchanged. See serialize().
            hide_placeholder_pin_numbers=True,
            # SR-126 enrollment: run the pierce-CLEAR actor on the artifact the user
            # receives. ``_relocate_pierced_glyphs`` re-stubs a power glyph (or hands
            # off its coincident PWR_FLAG) when the FINAL post-translate frame drops
            # it onto a through-wire, under a strict gate — the safety lex may not
            # regress AND the pierce count must strictly drop, else the glyph stays
            # put — so it is byte-identical on every pierce-free build and can never
            # trade the HARD for another defect. Final-emit-only, like
            # horizontal_fields: ``_serialized_lex`` keeps the cheap legacy frame
            # (the SR-628 split) so selection and the combo/registry locks do not move.
            pierce_clear=True,
            # SR-685: forward the DOCUMENT layer the spec carries. Before this, engine=
            # 'sch_gd' silently dropped both — parse_spec built them, serialize() never
            # took them, so build_sch returned ok=True with an empty title block and no
            # callouts. Final-emit-only, like horizontal_fields: the scoring / corpus
            # serializations don't pass them, so goldens and the lethal floor are
            # byte-identical.
            metadata=sheet_metadata(circuit),                    # #364: + sheet title
            annotations=getattr(circuit, "annotations", ()) or (),
            # #406: a declared cluster's ``title`` is its box caption (text only — the
            # strip's geometry is the name's). No ``clusters`` block ⇒ ``{}``.
            subsystem_titles={c.name: c.title for c in getattr(circuit, "clusters", ())
                              if getattr(c, "title", None)},
            driven_power_nets=driven)

    def _ser(res):
        _charged(res, _ser_to, res.geometry, res.parts, res.catalog, out,  # SR-3114
                 res.net_intent, getattr(res, "driven_power_nets", frozenset()),
                 frame_out=strip.frame(res))                    # #443: carried below

    # SR-1866/SR-1944: a posed spec ships outward-justified labels, guarded per label and
    # LETHAL-vetoed against the lever-off build (see ship_outward). Others: unchanged.
    from ..sch_gd.label_justify_guard import lever_on, ship_outward
    with _ship_writer(_ser_to, one_global_nets, circuit):  # SR-3292
        if lever_on(spec_for_gd, sch_gd_levers):
            res = ship_outward(_build, _ser, out, spec_for_gd, _lever_kw)
        else:
            res = _build(_lever_kw)
            _ser(res)
    # SR-1797: bare net names for ONE global label per net, chosen on the emitted
    # file by the scorer — after the solve, so the layout is the unpromoted one.
    # #154: then one PORT per hierarchical net on the sheet; its other labels go plain.
    # #443: the shipped sheet has the strip repair's moves; carried onto the build here,
    # after its last serialization (which starts again from the solved poses).
    _label_reports = _label_kind_passes(strip.carried(res), out, one_global_nets,
                                        hierarchical_nets, circuit)
    # SR-1799: ``length_class`` as KiCad's own carrier, a ``(netclass_flag …)`` on
    # the net's copper. A post-pass over the written file, AFTER the promotion
    # above (it widens labels into hex glyphs the flag must clear); a spec without
    # a class leaves the file untouched.
    from .netclass_flags import add_netclass_flags
    _netclass_flags = add_netclass_flags(out, [
        (n.name, n.length_class, n.nodes) for n in circuit.nets
        if getattr(n, "length_class", None)])

    # Refresh the lock from the emitted placement so a subsequent regen has a
    # baseline (positions round-trip). Written AFTER the pin reassertion, so a
    # preserved part's own position becomes the new ``last_emitted_hash`` — the
    # next rebuild then sees "matches the lock" and keeps it, instead of reading
    # its own reassertion as a fresh human edit (SR-705).
    placed = res.parts
    lock_written = _refresh_lock(lock_p, placed, circuit, preserve_edits=preserve_edits,
                                 solved_at=strip.solved)

    return _reuse.finish(out, {
        "ok": True,
        "path": str(out),
        "part_count": len(circuit.parts),
        "net_count": len(circuit.nets),
        "sheet_uuid": sheet_uuid,
        "bytes": out.stat().st_size,
        "lock_path": str(lock_p) if lock_written else None,
        "preserved_refs": preserved_refs,
        # SR-2151: locked parts this build's ``draw`` entries re-posed instead —
        # present only when it happened, so every other result is unchanged.
        **({"lock_yielded_to_draw": lock_yielded} if lock_yielded else {}),
        # SR-3278: a changed spec ``at_mm`` / ``rotation_deg`` released the lock —
        # which parts changed, which were re-solved, which hand edits were kept.
        **({"lock_yielded_to_spec": lock_yielded_to_spec} if lock_yielded_to_spec else {}),
        # SR-3663: parts the user did not move, stepped off a hand-moved part's pin
        # of another net — present only when it happened.
        **({"lock_nudged": lock_nudged} if lock_nudged else {}),
        "placed_refs": sorted(placed),
        **_pins.result(out, res),           # #405: every pin read back off the file
        "engine": "sch_gd",
        **_label_reports,                 # one_global_label, one_hier_port, flag_body_clear
        # SR-3146: parallel runs drawn as a KiCad bus — present only when one was.
        **({"bus_runs": [{"label": b.label, "nets": list(b.nets)}
                         for b in res.geometry.buses]}
           if getattr(res.geometry, "buses", None) else {}),
        # SR-1799: where each length_class net's netclass flag went (absent when none).
        **({"netclass_flags": _netclass_flags} if _netclass_flags else {}),
        # SR-324: Layer-2 motif engagement report (diagnostic-only) — which motif
        # recognizers engaged (template / anchor_ref / owns_refs / owns_nets) vs.
        # which refs fell back to the generic Layer-1 router.
        "layer2": getattr(res, "layer2", {}) or {},
        # #365 Stage 1: the spec's declared motifs against that report (absent when
        # the spec declares none) — also hoisted here so a sub-sheet can carry it.
        **({"declared_motifs": _dm} if (_dm := (getattr(res, "layer2", None) or {})
                                         .get("declared_motifs")) else {}),
        # SR-708: the lever-selection verdict — DID the auto-selector run, and if
        # not, why (``size_gate`` / ``explicit_levers`` / ``malformed_spec``),
        # plus the combo it landed on and, under a budget, whether the search
        # was truncated. Slice 1 stamped this on the RunResult and it stopped
        # there: no caller of build_sch/build_project could see that a >30-part
        # design had shipped an UNSELECTED layout. Report-only — the emitted
        # bytes do not depend on it.
        "lever_selection": dict(getattr(res, "lever_selection", None) or {}),
        # SR-3114: the work bound of every bounded stage this sheet ran — count, limit,
        # and which were hit. Never absent.
        "work_bound": _work_bound_report(res),
        # SR-1854: what became of each spec ``draw`` entry — posed / declined (and
        # why), retractions with their causing entry, and drift measured on the
        # EMITTED sheet. Absent when the spec has no ``draw``. Report-only.
        **({"draw": _draw} if (_draw := build_draw_report(
            spec_for_gd, getattr(res, "diag", None), out,
            parts=getattr(res, "parts", None))) is not None else {}),
        # SR-1637: the strip-placeholder ICs this sheet drew as synthesised four-side
        # symbols (opt-in ``synth_ic_symbols``). Absent when none were — every
        # default result shape is unchanged.
        **({"synth_ic_symbols": _syn} if (_syn := sorted(
            r for r, p in (getattr(res, "parts", None) or {}).items()
            if str(getattr(p, "symbol", "")).startswith("kicad_mcp_synth:"))) else {}),

        # SR-1868: what KiCad's own netlist of the file just written says, against
        # the spec — the check ERC and the geometric scans cannot stand in for.
        # Standalone sheets only: a hierarchy's sub-sheet is not a netlist on its
        # own, and build_project checks the root.
        **({"netlist_partition": check_netlist_partition(
                out, [(n.name, n.nodes) for n in circuit.nets])}
           if hierarchical_nets is None and instance_path is None else {}),
    })

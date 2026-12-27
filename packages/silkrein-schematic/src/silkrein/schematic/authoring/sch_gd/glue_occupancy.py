"""Per-run helpers over the live occupancy model: power-out pads, title-strip boxes, pinned report,
the de-clash nudge, the terminal-fuse and dangling-label gates, pierced-host nudging, same-net
label grouping, and the light Geometry to ObstaclePool adapter.

Split out of :mod:`glue` (SR-604); re-exported there.
"""
from __future__ import annotations

import re
from typing import Optional

from ..sch.geometry import pin_world_position
from ..sch.obstacle_pool import (
    Kind,
    Mutability,
    Obstacle,
    ObstaclePool,
    make_body_obstacle,
    make_pin_tip_obstacle,
    make_wire_obstacle,
)
from . import work_bound
from ._util import _GRID_MM, _XY, _BBox, _emitted_pads, _lib_id, _snap_grid
from .ir import Geometry, LabelGlyph, WireSeg
from .occupancy import rotation_for_label_outward as _rotation_for_label_outward
from .pinned_sheet import held
from .trunk_pick import named_at

# --- helpers ----------------------------------------------------------------

def _power_out_pads(block: str) -> set[str]:
    """Pad numbers declared as ``power_out`` in a lib_symbol block. A power net
    with such a pin is already driven, so it must NOT get a PWR_FLAG (two
    power-outputs on one net is an ERC pin_to_pin conflict)."""
    pads: set[str] = set()
    for seg in block.split("(pin ")[1:]:
        if seg.lstrip().startswith("power_out"):
            m = re.search(r'\(number\s+"([^"]+)"', seg)
            if m:
                pads.add(m.group(1))
    return pads


# --- the live occupancy model ----------------------------------------------
# Defined in occupancy.py (shared by glue's power placer + the serializer's
# annotation placer). Aliased here as _Occupancy for the existing call sites/tests.


def _title_bboxes(parts: dict, catalog) -> list[_BBox]:
    """Subsystem-title text bboxes (top-left, 2mm bold) — fixed glyphs every
    power symbol must avoid (they can't move out of the way).

    NOTE: deliberately the LEGACY narrow approximation (``len(name)*2.0*0.85``).
    The power placer is tuned against it; widening it perturbs power-symbol
    placement on dense protected boards (bq25622 / four_sided gained a HARD when
    tried). The faithful, scorer-matching title geometry lives in
    :func:`_faithful_title_bboxes`, used ONLY by the cascade-free label-slide."""
    from ..sch.emit import compute_subsystem_bboxes
    out: list[_BBox] = []
    try:
        for name, (x0, y0, _x1, _y1) in compute_subsystem_bboxes(parts, catalog).items():
            out.append((x0, y0 - 2.5, x0 + len(name) * 2.0 * 0.85, y0 + 1.0))
    except Exception:
        pass
    return out


def _faithful_title_bboxes(parts: dict, catalog, geometry) -> list[_BBox]:
    """Subsystem-title text_box bboxes EXACTLY as the serializer emits and the
    scorer reads them: a ``(text_box name (at tx ty) (size tw th))`` whose scored
    bbox is ``(tx, ty, tx+tw, ty+th)`` (``obstacle_pool_parser._register_textbox``;
    geometry from :func:`emit_subsystem_box`). The legacy ``len(name)*2.0*0.85``
    width under-covers a wide strip (a 20-mm ``mcu`` box modelled as ~5 mm), so a
    net label at the box's right edge lands on the title undetected — the residual
    signal_bus ``label_over_annotation``. Derived from the SAME expanded subsystem
    boxes the serializer emits (the ``ONE geometry`` rule)."""
    from ..sch.emit import SUBSYSTEM_BOX_MARGIN, SUBSYSTEM_TITLE_HEIGHT
    from .serialize import _expanded_subsystem_boxes
    out: list[_BBox] = []
    try:
        boxes = _expanded_subsystem_boxes(parts, catalog, geometry)
        for name, (x0, y0, x1, _y1) in boxes.items():
            rx0 = x0 - SUBSYSTEM_BOX_MARGIN
            ry0 = y0 - SUBSYSTEM_BOX_MARGIN - SUBSYSTEM_TITLE_HEIGHT
            rx1 = x1 + SUBSYSTEM_BOX_MARGIN
            title_x = rx0 + 1.27
            title_y = ry0 + SUBSYSTEM_TITLE_HEIGHT / 2.0
            title_w = max(rx1 - rx0 - 2.54, 20.0)
            out.append((title_x, title_y, title_x + title_w, title_y + SUBSYSTEM_TITLE_HEIGHT))
    except Exception:
        pass
    return out


def _pinned_report(parts, pinned_poses) -> dict:
    """SR-720 — the ONE loud check that replaces "118 mutation sites must remember".

    Part positions are mutated at ~118 sites across ~45 files under
    ``authoring/sch_gd/`` (``layer1_geometry/placement.py``, ``glue.py``,
    ``legibility_refine.py``, and essentially every ``layer2_templates/*`` motif),
    each doing its own ``replace(part, at_mm=…)``. Auditing all of them for a
    "this ref is fixed" invariant is not maintainable, and a site added later would
    silently reintroduce the defect. So the invariant is asserted ONCE, at the end
    of the pipeline, against the poses we pinned going in.

    Reports rather than raises: a build must not fail because some motif moved a
    preserved part — the SR-705 choke-point re-pose still puts it back, so the emitted
    artifact is correct either way. What the report buys is that the violation is
    VISIBLE (``moved`` names the ref and the drift), so a test can gate on it and a
    regression can be attributed to a pass, instead of staying invisible until a
    user notices their edit was silently "corrected". Empty ``pinned_poses`` ⇒
    ``{}`` ⇒ nothing changes.

    ⚠**Why this is a report and not a fix, measured.** The obvious fix is to seat
    each pinned ref at its pose and set ``PlaceNode.fixed`` — the flag exists and its
    docstring even names "an edit-preserved position". That was built and measured,
    and it is NOT sufficient: the pipeline's later passes move the part anyway, and
    they do not move it uniformly. Final-minus-pinned offsets with seating ON:

        opamp_inverter    Cvn (-6.35, 2.54)  Cvp (6.35, -2.54)  Rf/Rin/U1 (6.35, 0)
        crystal_load_caps Cl1 (24.13, 2.54)  Cl2/Cvcc/Y1 (16.51, 2.54)  U1 (3.81, 2.54)

    Two things follow. The scatter shows downstream passes still relocate a pinned
    part — on ``crystal_load_caps`` the hand-moved ``U1`` ends 12.7 mm off the sheet
    mode, i.e. the pipeline put back exactly the edit the user made, which is the
    "the pipeline corrects the user's own edit" failure SR-720 is named for. And
    because the offsets scatter rather than share one delta, no rigid-translate
    correction can recover the pin either — that was tried too and merged nets on
    ``opamp_inverter`` (spec 7 → emit 6). Seating alone also regressed that
    fixture's connectivity outright.

    So the placement-level pin is necessary but not sufficient, and shipping it
    without the ~118 mutation sites honouring it is a regression, not a step. This
    report is the instrument that makes the remaining work measurable."""
    if not pinned_poses:
        return {}
    moved = []
    for ref, ((px, py), prot) in sorted(pinned_poses.items()):
        p = parts.get(ref)
        if p is None or p.at_mm is None:
            continue
        d = ((p.at_mm[0] - px) ** 2 + (p.at_mm[1] - py) ** 2) ** 0.5
        if d > 1e-6 or abs(float(p.rotation_deg) - prot) > 1e-6:
            moved.append({"ref": ref, "pinned_at": [px, py], "pinned_rot": prot,
                          "ended_at": [p.at_mm[0], p.at_mm[1]],
                          "ended_rot": float(p.rotation_deg),
                          "drift_mm": round(d, 4)})
    return {"pinned": sorted(pinned_poses), "moved": moved, "honoured": not moved}


#: Re-entry cap for the SR-1125 pin-tip declash gate (one nudge per round).
_DECLASH_MAX_ROUNDS = 6


def _coincident_foreign_pin_tips(parts, circuit, catalog) -> list[tuple]:
    """Every coordinate carrying pin tips of ≥2 DIFFERENT nets — the emit's
    most invisible net MERGE (SR-1125).

    Two pin tips at one coordinate are an electrical contact KiCad honours: a
    symbol pin is a connection point, which is exactly why dropping a GND glyph
    ON a part pin is the idiom that grounds it. When the two pins carry
    different nets the netlister fuses those nets, and NOTHING else on the sheet
    says so — there is no wire, no label and no glyph to look at, the SR-271 fuse
    model colours only anchors that touch a SEGMENT (two bare tips carry none),
    and its give-up-to-label repair could not help anyway: a label does not
    un-touch two pins. sonde_u shipped a 100 pF filter node shorted to ground
    this way with ERC at 0 and every legibility detector clean.

    An UNCONNECTED pin counts as its own net — bonding it into a neighbour's net
    is an extra member, still a partition change. Returns
    ``[(pt, [(ref,pad), ...], [net, ...]), ...]`` sorted, empty on a clean
    placement."""
    pin_net: dict[tuple[str, str], str] = {}
    for net in circuit.nets:
        for r, pad in net.nodes:
            pin_net.setdefault((str(r), str(pad)), net.name)
    by_pt: dict[_XY, list[tuple[str, str]]] = {}
    for ref, part in parts.items():
        try:
            pads = _emitted_pads(part, catalog)
        except Exception:
            continue
        for pad in pads:
            try:
                w = pin_world_position(part, str(pad), catalog)
            except Exception:
                continue
            by_pt.setdefault((round(w[0], 2), round(w[1], 2)), []).append(
                (str(ref), str(pad)))
    out: list[tuple] = []
    for pt in sorted(by_pt):
        keys = sorted(by_pt[pt])
        if len(keys) < 2 or len({k[0] for k in keys}) < 2:
            continue                      # one part's own pins — not a merge
        nets = {pin_net.get(k, f"\0unconnected:{k[0]}.{k[1]}") for k in keys}
        if len(nets) < 2:
            continue                      # same net — a legitimate touch
        out.append((pt, keys, sorted(nets)))
    return out


def _declash_nudge(clash, parts, catalog, *, frozen: frozenset) -> tuple | None:
    """``(ref, (dx, dy))`` — the one-grid-cell push that separates ``clash``.

    The mover is the smaller part (fewest pins, then ref order) that is not
    ``frozen``; it is pushed one grid cell along the axis that already
    separates the two centres, so a column stays a column and a row a row.
    ``None`` when every owner is frozen — the caller reports that rather than
    shipping the merge silently."""
    _pt, keys, _nets = clash
    refs = sorted({k[0] for k in keys})
    movable = [r for r in refs if r not in frozen and r in parts]
    if not movable:
        return None

    def _npins(ref: str) -> int:
        try:
            return len(catalog.pin_numbers(_lib_id(parts[ref])))
        except Exception:
            return 99

    mover = min(movable, key=lambda r: (_npins(r), r))
    other = next((r for r in refs if r != mover and r in parts), mover)
    mx, my = parts[mover].at_mm
    ox, oy = parts[other].at_mm
    dx, dy = mx - ox, my - oy
    if abs(dy) >= abs(dx):
        return mover, (0.0, _GRID_MM if dy >= 0 else -_GRID_MM)
    return mover, (_GRID_MM if dx >= 0 else -_GRID_MM, 0.0)


def _apply_terminal_fuse_gate(geometry, circuit, net_render, pin_xy,
                              pin_outward, pin_tips, diag,
                              max_rounds: int = 8) -> int:
    """SR-271 terminal fuse gate — the construction-level netlist guarantee.

    While the in-memory fuse model (:func:`net_fuse.predicted_fused_groups`,
    the MEASURED kicad-cli semantics) predicts any component carrying ≥2 spec
    nets, convert the fewest-pin SIGNAL net of the first group to per-pin net
    labels (a label cannot short; the partition is preserved BY NAME) and
    re-check. Wire removal is identity-aware (template wires carry qualified
    internal names — resolved via :class:`WireNetResolver`). Power-rendered
    nets are never converted (their geometry is rails/stubs with their own
    idioms); a power-only fused group is surfaced as a diag ANOMALY instead.
    Fuse-free geometry ⇒ zero groups ⇒ byte-identical by construction.
    Returns the number of nets converted."""
    from .layer1_geometry.foreign_wire import WireNetResolver
    from .layer1_geometry.net_fuse import predicted_fused_groups
    pin_net = {(r, str(pad)): n.name for n in circuit.nets for r, pad in n.nodes}
    net_nodes = {n.name: sorted((r, str(pad)) for r, pad in n.nodes)
                 for n in circuit.nets}
    spec_names = set(net_nodes)
    converted = 0
    for _round in range(max_rounds):
        groups = predicted_fused_groups(
            geometry, pin_net=pin_net, pin_tips=pin_tips, snap=_snap_grid)
        if not groups:
            break
        grp = groups[0]
        convertible = sorted(
            (n for n in grp["nets"] if net_render.get(n) in ("wire", "template")),
            key=lambda n: (len(net_nodes.get(n, ())), n))
        if not convertible:
            if diag is not None:
                diag.record(
                    component="terminal_gate",
                    subject="+".join(sorted(grp["nets"])),
                    decision="unrepaired", rule="netlist_fuse",
                    rationale=f"fused group {sorted(grp['nets'])} at "
                              f"{grp['root']} has no signal net to convert "
                              f"(power rails/stubs bond) — needs a power-side lever",
                    margins={"netlist_fuse": (0.0, 1.0)},  # → anomalies()
                )
            break
        target = convertible[0]
        resolver = WireNetResolver(geometry, pin_net=pin_net, pin_tips=pin_tips)

        def _ident(w):
            return w.net if w.net in spec_names else resolver.net_of_wire(w)

        removed = [w for w in geometry.wires if _ident(w) == target]
        geometry.wires[:] = [w for w in geometry.wires if _ident(w) != target]
        n_labels = 0
        for (r, pad) in net_nodes.get(target, ()):
            xy = pin_xy(r, pad)
            if xy is None or named_at(geometry.labels, target, xy):
                continue        # #455: one label per tip (stacked pins, a port label)
            geometry.labels.append(LabelGlyph(
                at=xy, net=target,
                rotation=float(_rotation_for_label_outward(
                    pin_outward(r, pad)))))
            n_labels += 1
        net_render[target] = "label"
        converted += 1
        if diag is not None:
            diag.record(
                component="terminal_gate", subject=target,
                decision="net_to_labels", rule="netlist_fuse",
                rationale=f"net {target} fused with "
                          f"{sorted(grp['nets'] - {target})} at {grp['root']} "
                          f"→ {len(removed)} wire seg(s) removed, "
                          f"{n_labels} pin label(s) (connect by name)")
        if not removed and n_labels == 0:
            break                        # nothing changed — avoid a futile loop
    return converted


def _apply_dangling_label_gate(geometry, circuit, catalog, parts, spec,
                               pin_tips, diag) -> int:
    """SR-277 dangling-label gate — the terminal fuse gate's DUAL.

    The fuse gate guarantees no emitted geometry BONDS two spec nets; this
    gate guarantees no emitted label binds NOTHING (kicad-cli ERC
    ``label_dangling``, an error — the held-out completeness gate is ERC-0).
    kit shipped one on the SR-276 merge tree: a SR-271 label conversion placed
    against geometry that a later mover reflowed away (the instance died with
    the SR-287 reflow; the MECHANISM needs this construction-level check).

    For each label the measured-semantics model
    (:func:`net_fuse.predicted_dangling_labels`) predicts dangling, DROP it —
    a dangling label names a component with no pins, so removal is
    partition-neutral by definition. PARTITION GUARD (model-error belt): the
    in-process netlist partition is re-checked after each drop and the drop is
    reverted if it moved — a load-bearing label can never be lost to a model
    false-positive. Zero danglers ⇒ zero work ⇒ byte-identical by
    construction. Returns the number of labels dropped."""
    from .layer1_geometry.net_fuse import predicted_dangling_labels
    idxs = predicted_dangling_labels(geometry, pin_tips=pin_tips,
                                     snap=_snap_grid)
    if not idxs:
        return 0
    from .verification.netlist import _drop_pseudo as _drop_ps
    from .verification.netlist import _partition as _part
    from .verification.netlist import emitted_netlist_inprocess as _emit_nl

    class _NLShim:
        __slots__ = ("geometry", "catalog", "parts")

    def _partition() -> frozenset:
        sh = _NLShim()
        sh.geometry = geometry; sh.catalog = catalog; sh.parts = parts
        return _part(_drop_ps(_emit_nl(sh, spec)))

    dropped = 0
    base = _partition()
    for i in sorted(idxs, reverse=True):    # reverse: indices stay valid
        lab = geometry.labels[i]
        del geometry.labels[i]
        if _partition() != base:
            geometry.labels.insert(i, lab)
            if diag is not None:
                diag.record(
                    component="dangling_label_gate", subject=lab.net,
                    decision="kept", rule="partition_guard",
                    rationale=f"label {lab.net} at {lab.at} predicted dangling "
                              f"but its drop moved the netlist partition — "
                              f"model false-positive, reverted",
                    margins={"label_dangling": (0.0, 1.0)},  # → anomalies()
                )
            continue
        dropped += 1
        if diag is not None:
            diag.record(
                component="dangling_label_gate", subject=lab.net,
                decision="dropped", rule="label_dangling",
                rationale=f"label {lab.net} at {lab.at} binds nothing "
                          f"(component reaches no pin — ERC label_dangling); "
                          f"dropped, partition unchanged")
    return dropped


@work_bound.stage("host_nudge")
def _nudge_pierced_hosts(spec, geometry, parts, catalog, circuit, driven_power_nets, diag) -> int:
    """SR-79 host-part nudge (combo-gated ``host_nudge``, default OFF).

    A ``wire_through_own_power_body`` pierce where the piercing wire is a ROUTED
    FOREIGN net (not the glyph's own stub) can be cleared by translating the small
    passive HOST part whose pin carries the pierced glyph: the host + its glyph slide
    off the fixed foreign wire (the wire's far end stays put). Own-stub pierces are
    translation-INVARIANT (glyph + stub move together) → skipped.

    Scores the FINAL frame per candidate (``copy.deepcopy`` + ``serialize_to_file`` +
    ``diagnose`` — NOT the intermediate ``_score``, per the frame lesson): accept the
    first nudge that (1) strictly drops the faithful ``wire_through_own_power_body``
    count, (2) does not raise ``legibility_floor.tier_lex``, (3) does not raise the FULL
    boundary lex ``(lethal, hard, soft, cosmetic)`` — the legibility tier only counts
    ``LEGIBILITY_KINDS`` and is BLIND to a re-stretched wire introducing a
    ``wire_over_power_glyph`` / ``wire_through_body`` LETHAL (adp5052/tps61088 traded a
    HARD pierce for a lethal short-reading; the eyeball caught what the tier gate missed),
    AND (4) preserves the netlist partition (checked explicitly — the rigid translate
    USUALLY preserves connectivity but a re-stretched wire endpoint CAN land on a foreign
    net and bond it, e.g. tps59124; the pierce+tier gate does not catch that either).
    Mutates geometry/parts in place. Default-OFF + kept out of the selection candidate
    tuples ⇒ committed goldens never run it (byte-identical). Empirically validated under
    the full-lex gate: adp5052 pierce 4→3 full_lex (0,7,8,33)→(0,6,7,33); lt3045 pierce
    2→1 (0,2,3,16)→(0,1,3,16); tps61088 nudge REJECTED (every pierce-drop introduced a
    lethal short-reading) → no-op == default (0,4,3,14)."""
    import copy
    import dataclasses
    import tempfile
    from pathlib import Path

    from ..sch.geometry import pin_world_position
    from ..sch.uuids import deterministic_uuid
    from .serialize import serialize_to_file
    from .verification import legibility_floor as _LF
    from .verification import netlist as _NL
    from .verification.corpus_render import diagnose

    _PASSIVE = ("Device:C", "Device:R", "Device:L")

    def _emit_score(geo, prts):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "s.kicad_sch"
            serialize_to_file(geo, prts, catalog, out, paper="A4",
                              driven_power_nets=driven_power_nets)
            d = diagnose(out, circuit, ink_overlaps=False)  # SR-1534-SR-1536 emit frame pinned
        c = {}
        for v in d.get("violations", []):
            if v["kind"] in _LF.LEGIBILITY_KINDS:
                c[v["kind"]] = c.get(v["kind"], 0) + 1
        # Full boundary lex (lethal, hard, soft, cosmetic) — the SHIPPED scorer's tuple.
        # The legibility tier over LEGIBILITY_KINDS is BLIND to lethal kinds a re-stretched
        # wire can introduce (wire_over_power_glyph / wire_through_body); gate on the full
        # lex too so a pierce-drop that trades HARD-for-LETHAL is rejected (SR-79 eyeball).
        return _LF.tier_lex(c), c.get("wire_through_own_power_body", 0), tuple(d.get("lex", ())), d

    def _near(a, b, t=0.6):
        return abs(a[0] - b[0]) < t and abs(a[1] - b[1]) < t

    def _diagonal_wires(geo) -> int:
        """Wires that are neither horizontal nor vertical (SR-2352)."""
        return sum(1 for w in geo.wires
                   if abs(w.a[0] - w.b[0]) > 1e-6 and abs(w.a[1] - w.b[1]) > 1e-6)

    def _pins(ref):
        p = parts[ref]
        try:
            return [pin_world_position(p, str(pad), catalog)
                    for pad in catalog.pin_numbers(_lib_id(p))]
        except Exception:
            return []

    def _translate(geo, prts, ref, dx, dy):
        p = prts[ref]
        pins = _pins(ref)
        prts[ref] = dataclasses.replace(p, at_mm=(p.at_mm[0] + dx, p.at_mm[1] + dy))
        if ref in geo.part_poses:
            op = geo.part_poses[ref]
            geo.part_poses[ref] = (prts[ref].at_mm, op[1])
        for w in geo.wires:
            if any(_near(w.a, pp) for pp in pins):
                w.a = (w.a[0] + dx, w.a[1] + dy)
            if any(_near(w.b, pp) for pp in pins):
                w.b = (w.b[0] + dx, w.b[1] + dy)
        for lab in geo.labels:
            if any(_near(lab.at, pp) for pp in pins):
                lab.at = (lab.at[0] + dx, lab.at[1] + dy)
        for ps in geo.power_symbols:
            if any(_near(ps.at, pp) for pp in pins):
                ps.at = (ps.at[0] + dx, ps.at[1] + dy)
                if ps.sym_at is not None:
                    ps.sym_at = (ps.sym_at[0] + dx, ps.sym_at[1] + dy)
                ps.stub = [(x + dx, y + dy) for (x, y) in ps.stub]
        for i, nc in enumerate(geo.no_connects):
            if any(_near(nc, pp) for pp in pins):
                geo.no_connects[i] = (nc[0] + dx, nc[1] + dy)

    # ---- baseline final-frame score + pierce attribution --------------------
    # Score a COPY: serialize_to_file's relocate_crossing_stubs mutates power syms in
    # place, and we must keep the real geometry pristine until a nudge is accepted.
    try:
        base_tier, base_pierce, base_full, base_diag = _emit_score(copy.deepcopy(geometry), dict(parts))
    except Exception:
        return 0
    if base_pierce == 0:
        return 0

    # uuid maps: glyph (pwr/{i}/{net}) → PowerSym; wire seed → kind
    glyph_uuid = {}
    for i, ps in enumerate(geometry.power_symbols):
        glyph_uuid[deterministic_uuid(f"pwr/{i}/{ps.net}")] = ps
    stub_uuid = set()
    for i, ps in enumerate(geometry.power_symbols):
        for j in range(max(len(ps.stub) - 1, 0)):
            stub_uuid.add(deterministic_uuid(f"pwrstub/{i}/{j}"))
    # part pin index (world position → ref) for host lookup
    pin_owner = []
    for ref in parts:
        for pp in _pins(ref):
            pin_owner.append((pp, ref))

    def _host_of(ps):
        best, bd = None, 1e18
        for pp, ref in pin_owner:
            d = (pp[0] - ps.at[0]) ** 2 + (pp[1] - ps.at[1]) ** 2
            if d < bd:
                bd, best = d, ref
        return best if bd < 0.6 else None

    # collect candidate hosts (foreign-wire pierce, small passive, not pinned: #965)
    pinned = held(parts)
    todo = []
    seen = set()
    for v in base_diag.get("violations", []):
        if v["kind"] != "wire_through_own_power_body":
            continue
        items = list(v.get("items", []))
        glyph = next((glyph_uuid[u] for u in items if u in glyph_uuid), None)
        wire_u = next((u.rsplit("/", 1)[0] for u in items if u not in glyph_uuid), None)
        if glyph is None or wire_u is None:
            continue
        if wire_u in stub_uuid:            # own stub → translation-invariant
            continue
        host = _host_of(glyph)
        if host is None or host in seen or host in pinned:
            continue
        try:
            lib = _lib_id(parts[host])
        except Exception:
            continue
        if not any(lib.startswith(pfx) for pfx in _PASSIVE):
            continue
        seen.add(host)
        todo.append(host)

    if not todo:
        return 0

    # Ground-truth netlist partition (the spec) — a candidate is rejected if its
    # emit's in-process partition differs. The rigid translate USUALLY preserves it,
    # but a re-stretched wire endpoint can land on a foreign-net wire and bond it
    # (tps59124), which the pierce+tier gate does NOT catch.
    class _Shim:
        __slots__ = ("geometry", "parts", "catalog")

        def __init__(self, g, p, c):
            self.geometry, self.parts, self.catalog = g, p, c
    try:
        _spec_part = _NL.spec_netlist(spec)
    except Exception:
        _spec_part = None

    _STEPS = (1.27, 2.54, 3.81, 5.08)
    n_moved = 0
    n_diag = _diagonal_wires(geometry)
    running_tier, running_pierce, running_full = base_tier, base_pierce, base_full
    for host in sorted(todo):
        chosen = None
        for dist in _STEPS:
            for dx, dy in ((0, dist), (0, -dist), (dist, 0), (-dist, 0)):
                geo2 = copy.deepcopy(geometry)
                prts2 = dict(parts)
                _translate(geo2, prts2, host, dx, dy)
                # SR-2352: the translate re-stretches only the endpoint ON the host's
                # pin, so a wire whose far end is fixed off-axis goes diagonal
                # (four_sided_chip's VCC run after C3's rail-up side-step). Nothing
                # in the scored lex prices a diagonal: refuse it here.
                if _diagonal_wires(geo2) > n_diag:
                    continue
                if not work_bound.take("host_nudge"):
                    break
                try:
                    t, pc, full, _ = _emit_score(geo2, prts2)
                except Exception:
                    continue
                # Reject unless: pierce strictly drops, legibility tier no-rise, AND the
                # full boundary lex no-rise (the last catches a HARD-pierce→LETHAL trade
                # the legibility tier is blind to — adp5052/tps61088 SR-79 eyeball).
                if pc >= running_pierce or t > running_tier or full > running_full:
                    continue
                # netlist gate: reject any nudge that changes the partition vs spec.
                if _spec_part is not None:
                    try:
                        ip = _NL.emitted_netlist_inprocess(_Shim(geo2, prts2, catalog), spec)
                        if not _NL.compare(ip, _spec_part)[0]:
                            continue
                    except Exception:
                        continue
                chosen = (dx, dy, t, pc, full)
                break
            if chosen:
                break
        if chosen:
            dx, dy, t, pc, full = chosen
            _translate(geometry, parts, host, dx, dy)
            running_tier, running_pierce, running_full = t, pc, full
            n_moved += 1
            if diag is not None:
                diag.record(component="host_nudge", subject=host, decision="moved",
                            rule="pierce_host_nudge",
                            rationale=f"{host} ({dx},{dy}) pierce->{pc} tier->{t}")
    return n_moved


def _collapse_label_run(geometry, labs, run, drop, net) -> int:
    """Wire a collinear run of same-net labels together (short segments between
    consecutive tips) and mark all but the first for removal. Netlist-preserving:
    the added wires carry the run's net, so the pins the dropped labels used to
    name stay connected to the ONE kept label. Returns #labels dropped."""
    if len(run) < 2:
        return 0
    pts = [labs[i].at for i in run]
    for a, b in zip(pts, pts[1:]):
        geometry.wires.append(WireSeg(a=a, b=b, net=net))
    for i in run[1:]:
        drop.add(id(labs[i]))
    return len(run) - 1


def _group_same_net_pin_labels(geometry, diag=None) -> int:
    """Collapse same-net COLLINEAR pin-stub labels to ONE label + a connecting wire.

    Connector-as-IC placeholders stack every pin of a multi-pin power net (VIN×3,
    VOUT×2, GND×2) on one side, each carrying its own net label that piles onto the
    pin-number/name column (``label_over_pin_text`` — 69% of the honest floor, the
    dominant kind). This collapses each collinear same-net run to a single label and
    wires the run's tips together. NETLIST-PRESERVING by construction (the wire
    carries the net; the kept label ties to the rest of the net via same-name labels
    elsewhere) and ERC-clean — validated symbol-independently on lt3045
    (design/sch_gd_detector_gaps_2026-07-05.md, prototype v2: label_over_pin_text
    7→4, ERC=0). ``GAP_MAX`` keeps runs to adjacent pins so the added wires are short
    (≤~1 pitch) and never rake across a body. Returns #labels removed.
    """
    from collections import defaultdict
    _EPS = 0.05
    GAP_MAX = 3.0  # ≈ one 2.54 mm pin pitch + slack; bounds the connecting wire span
    by_net: dict = defaultdict(list)
    for lab in geometry.labels:
        by_net[lab.net].append(lab)
    drop: set = set()
    removed = 0
    for net, labs in by_net.items():
        if len(labs) < 2:
            continue
        used = [False] * len(labs)
        for axis in (0, 1):                 # 0 = same-x (vertical run); 1 = same-y
            ort = 1 - axis
            buckets: dict = defaultdict(list)
            for i, l in enumerate(labs):
                if not used[i]:
                    buckets[round(l.at[axis], 2)].append(i)
            for idxs in buckets.values():
                if len(idxs) < 2:
                    continue
                idxs.sort(key=lambda i: labs[i].at[ort])
                run = [idxs[0]]
                for a, b in zip(idxs, idxs[1:]):
                    if abs(labs[b].at[ort] - labs[a].at[ort]) <= GAP_MAX + _EPS:
                        run.append(b)
                    else:
                        removed += _collapse_label_run(geometry, labs, run, drop, net)
                        run = [b]
                removed += _collapse_label_run(geometry, labs, run, drop, net)
                for i in idxs:
                    used[i] = True
    if drop:
        geometry.labels[:] = [l for l in geometry.labels if id(l) not in drop]
        if diag is not None:
            diag.record(component="group_same_net_pin_labels", subject="(sheet)",
                        decision="grouped", rule="same_net_collinear_labels",
                        rationale=f"{removed} duplicate pin label(s) → connecting wire(s)")
    return removed


# --- light Geometry → ObstaclePool adapter ----------------------------------

def _to_pool(
    ref_bboxes: dict[str, _BBox],
    geometry: Geometry,
    part_sub: dict[str, Optional[str]],
    pin_tips: Optional[dict[tuple[str, str], _XY]] = None,
) -> ObstaclePool:
    """Bodies (named by REF — fixes the legacy lib_id-naming limitation), pin
    tips, wires, and one SUBSYSTEM_REGION per named subsystem. Pin tips let the
    scorer apply its body-stub exemption (a wire ending at a body's own pin may
    cross that body), so legitimate pin-attachment wires aren't mis-counted as
    wire_through_body."""
    pool = ObstaclePool()
    for ref, bbox in ref_bboxes.items():
        pool.add(make_body_obstacle(uuid=ref, ref=ref, bbox=bbox))
    for (ref, pad), xy in (pin_tips or {}).items():
        pool.add(make_pin_tip_obstacle(
            uuid=f"pin_{ref}_{pad}", ref=ref, pin_number=pad, tip=xy,
        ))
    for i, w in enumerate(geometry.wires):
        pool.add(make_wire_obstacle(uuid=f"wire_{i}", net_name=w.net, start=w.a, end=w.b))
    # Subsystem regions = padded bbox enclosing each subsystem's bodies.
    by_sub: dict[str, list[_BBox]] = {}
    for ref, bbox in ref_bboxes.items():
        sub = part_sub.get(ref)
        if sub:
            by_sub.setdefault(sub, []).append(bbox)
    pad = 2.0
    for sub, boxes in by_sub.items():
        x0 = min(b[0] for b in boxes) - pad
        y0 = min(b[1] for b in boxes) - pad
        x1 = max(b[2] for b in boxes) + pad
        y1 = max(b[3] for b in boxes) + pad
        pool.add(Obstacle(
            uuid=f"region_{sub}", kind=Kind.SUBSYSTEM_REGION, name=sub,
            anchor=((x0 + x1) / 2.0, (y0 + y1) / 2.0), bbox=(x0, y0, x1, y1),
            mutability=Mutability.RIGID,
        ))
    return pool

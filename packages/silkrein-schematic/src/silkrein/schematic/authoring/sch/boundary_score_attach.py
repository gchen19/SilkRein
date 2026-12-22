"""Critical attachments and spec-derived checks: the critical-attach-far detector, GND / DC-DC loop
nets from the spec, divider floaters, and ``build_critical_attach_plan`` /
``derive_critical_attachments``.

Split out of :mod:`boundary_score` (SR-1978); re-exported there.
"""
from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from typing import Optional

from .boundary_score_model import (
    CriticalAttach,
    Tier,
    Violation,
    ViolationKind,
    _wire_endpoints,
)
from .crystal_predicate import is_crystal
from .obstacle_pool import Kind, ObstaclePool

# ----------------------------------------------------------------
# Critical-net proximity (decoupler / oscillator placement intent)
# ----------------------------------------------------------------


def _detect_critical_attach_far(
    attachments: Optional[Sequence[CriticalAttach]],
) -> Iterator[Violation]:
    """Flag each critical-proximity relationship whose part→pin gap
    exceeds its threshold. boundary_score is otherwise blind to "this
    decoupler is 36 mm from the pin it bypasses" — there's no overlap, so
    nothing fires — yet that placement loses the PCB-layout intent the
    schematic is supposed to carry. Opt-in (needs net topology): emitted
    only when a caller passes resolved attachments.
    """
    for a in attachments or ():
        d = math.hypot(a.comp_point[0] - a.anchor_point[0],
                       a.comp_point[1] - a.anchor_point[1])
        if d <= a.threshold_mm:
            continue
        mid = ((a.comp_point[0] + a.anchor_point[0]) / 2.0,
               (a.comp_point[1] + a.anchor_point[1]) / 2.0)
        yield Violation(
            tier=a.tier,
            kind=ViolationKind.CRITICAL_ATTACH_FAR,
            items=(a.comp_ref, a.anchor_ref),
            overlap_area_mm2=0.0,
            location=mid,
            description=(
                f"{a.klass} {a.comp_ref} is {d:.1f} mm from {a.anchor_ref} "
                f"(max {a.threshold_mm:.0f} mm) — place it adjacent to the "
                f"pin to minimize parasitic impedance"
            ),
        )


_GND_NET_NAMES = {"GND", "VSS", "AGND", "DGND", "GNDA", "GNDD", "PGND", "GNDPWR"}


def _is_gnd_net(net_name: str) -> bool:
    n = (net_name or "").upper()
    return n in _GND_NET_NAMES or n.startswith("GND") or n.endswith("_GND")


def _spec_get(obj, name, default=None):
    """Duck-typed accessor — spec parts/nets may be dicts (spec.json) or
    dataclasses (CircuitSpec PartSpec/NetSpec)."""
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _pin_nets_from_spec(spec) -> dict[str, str]:
    """Map ``"REF.PAD"`` → net name from the spec's nets, matching the pool's
    PIN_TIP naming (``f"{ref}.{pin}"``).

    Lets the net-aware LETHAL detectors recognise INTENDED same-net bonds the pool
    geometry alone can't prove: a wire passing through a same-net pin mid-segment
    (a bus tap — no anchor coincidence at the pin, and the tap point is not a wire
    endpoint), and a power glyph drawn on its OWN net's part body (the rail marker
    at that part's pin). A pin belongs to exactly one net; last write wins.

    Returns ``{}`` when ``spec`` is None, so the bare (spec-less) scoring path is
    byte-identical — the exemptions only refine net-intent-aware callers."""
    out: dict[str, str] = {}
    if spec is None:
        return out
    for net in _spec_get(spec, "nets", []) or []:
        name = _spec_get(net, "name")
        if not name:
            continue
        for node in _spec_get(net, "nodes", []) or []:
            try:
                ref, pad = node
            except (TypeError, ValueError):
                continue
            out[f"{ref}.{pad}"] = name
    return out


_GND_NAMES = frozenset({"GND", "GROUND", "AGND", "PGND", "DGND", "GNDA", "GNDD"})


def _dcdc_loop_nets_from_spec(spec) -> Optional[list[frozenset[str]]]:
    """Per-converter DCDC power-stage loop net sets, derived from the recipe/spec.

    A switching converter's power loop — the cap/inductor connections to the switch and output nodes —
    intentionally routes tight, so crossings WITHIN it are acceptable (not lethal visual shorts). This
    returns one frozenset per inductor-based converter: the inductor's own nets (switch node + output)
    PLUS the decoupled rails of the IC it drives (the input/output supply nets that carry a bypass cap
    to GND — e.g. VIN, VOUT). GND is excluded. Returns ``None`` when there is no switching inductor, so
    the exemption never fires on non-converter sheets (byte-identical there)."""
    if spec is None:
        return None
    parts = _spec_get(spec, "parts", []) or []
    nets = _spec_get(spec, "nets", []) or []
    sym = {}
    for p in parts:
        ref = _spec_get(p, "ref")
        if ref:
            sym[ref] = _spec_get(p, "symbol") or ""
    net_nodes: dict[str, set] = {}
    ref_pads: dict[str, set] = {}
    pinnet: dict[tuple, str] = {}
    for net in nets:
        name = _spec_get(net, "name")
        if not name:
            continue
        for node in _spec_get(net, "nodes", []) or []:
            try:
                ref, pad = node
            except (TypeError, ValueError):
                continue
            net_nodes.setdefault(name, set()).add((ref, str(pad)))
            ref_pads.setdefault(ref, set()).add(str(pad))
            pinnet[(ref, str(pad))] = name

    def _is(ref, suffix):
        return sym.get(ref, "").endswith(suffix)

    inductors = [r for r in ref_pads if _is(r, ":L")]
    if not inductors:
        return None
    is_gnd = lambda n: n.upper() in _GND_NAMES
    decoupled = set()                                    # rails carrying a 2-pin cap to GND
    for cref in [r for r in ref_pads if _is(r, ":C") and len(ref_pads[r]) >= 2]:
        cnets = {pinnet.get((cref, pad)) for pad in ref_pads[cref]} - {None}
        if any(is_gnd(n) for n in cnets):
            decoupled |= {n for n in cnets if not is_gnd(n)}
    loops = []
    for ind in inductors:
        loop = {pinnet.get((ind, pad)) for pad in ref_pads[ind]} - {None}
        ic_refs = {r for pad in ref_pads[ind]
                   for (r, _p) in net_nodes.get(pinnet.get((ind, pad)), ())
                   if r != ind and len(ref_pads.get(r, ())) >= 3}
        for ic in ic_refs:
            loop |= ({pinnet.get((ic, pad)) for pad in ref_pads[ic]} & decoupled)
        loop = frozenset(n for n in loop if n and not is_gnd(n))
        if loop:
            loops.append(loop)
    return loops or None


_DIVIDER_MAX_NET_NODES = 3    # a divider TAP net = 2 R legs (+ optional feedback/tap pin); a rail has many
_DIVIDER_MIN_TAP_LABELS = 2   # tap realized by >=2 net labels (one per separated leg) = floaters, not a wired stack


def _detect_divider_floaters(pool: ObstaclePool, spec) -> list[Violation]:
    """A resistor DIVIDER whose two legs share a tap net but are drawn as separated FLOATERS —
    connected only by the shared net LABEL (connect-by-name) rather than a visible R-over-R stack.
    ERC-clean but the reader can't SEE it's a divider (``DIVIDER_AS_FLOATERS``, SR-182).

    Scoped tightly to avoid false positives on rails and properly-drawn dividers:
      * tap net has <= ``_DIVIDER_MAX_NET_NODES`` total nodes (excludes power rails / GND, which
        carry many nodes),
      * exactly two DISTINCT 2-pin resistors each contribute ONE pin to the tap net,
      * each resistor's OTHER pin lands on a DIFFERENT net (a SERIES divider, not two parallel
        resistors bonded across the same rails),
      * the tap net is realized by >= ``_DIVIDER_MIN_TAP_LABELS`` net labels (a wired stack needs
        0-1 tap labels; each separated leg carrying its own label is the floater signature — the
        3 committed golden dividers regulator/mosfet_gate_drive/opamp_inverter score 0 labels here).

    Byte-safe: returns ``[]`` when ``spec`` is None (the spec-less path is unchanged), and the caller
    gates it behind ``detect_divider_floaters`` (OFF on the emission path)."""
    if spec is None:
        return []
    nets = _spec_get(spec, "nets", []) or []
    parts = _spec_get(spec, "parts", []) or []
    if not nets:
        return []
    sym = {}
    for p in parts:
        ref = _spec_get(p, "ref")
        if ref:
            sym[ref] = _spec_get(p, "symbol") or ""

    def _is_resistor(ref: str) -> bool:
        s = sym.get(ref, "")
        return s.endswith(":R") if s else ref.startswith("R")

    net_nodes: dict[str, list[tuple[str, str]]] = {}
    pins_of_ref: dict[str, set[str]] = {}
    net_of_pin: dict[tuple[str, str], str] = {}
    for net in nets:
        name = _spec_get(net, "name")
        if not name:
            continue
        nodes: list[tuple[str, str]] = []
        for node in _spec_get(net, "nodes", []) or []:
            try:
                ref, pad = node
            except (TypeError, ValueError):
                continue
            ref, pad = str(ref), str(pad)
            nodes.append((ref, pad))
            pins_of_ref.setdefault(ref, set()).add(pad)
            net_of_pin[(ref, pad)] = name
        net_nodes[name] = nodes

    label_anchor: dict[str, tuple[float, float]] = {}
    label_counts: dict[str, int] = {}
    for lk in (Kind.LABEL, Kind.GLOBAL_LABEL, Kind.HIER_LABEL):
        for ob in pool.iter_kind(lk):
            label_counts[ob.name] = label_counts.get(ob.name, 0) + 1
            label_anchor.setdefault(ob.name, ob.anchor)

    out: list[Violation] = []
    for name, nodes in sorted(net_nodes.items()):
        if len(nodes) > _DIVIDER_MAX_NET_NODES:
            continue
        rpins = [(r, p) for (r, p) in nodes
                 if _is_resistor(r) and len(pins_of_ref.get(r, ())) == 2]
        if len(rpins) != 2:
            continue
        (ra, pa), (rb, pb) = sorted(rpins)
        if ra == rb:
            continue
        oa = next((net_of_pin.get((ra, q)) for q in sorted(pins_of_ref[ra]) if q != pa), None)
        ob_ = next((net_of_pin.get((rb, q)) for q in sorted(pins_of_ref[rb]) if q != pb), None)
        if not oa or not ob_ or oa == ob_ or oa == name or ob_ == name:
            continue
        if label_counts.get(name, 0) < _DIVIDER_MIN_TAP_LABELS:
            continue
        loc = label_anchor.get(name, (0.0, 0.0))
        out.append(Violation(
            tier=Tier.SOFT,
            kind=ViolationKind.DIVIDER_AS_FLOATERS,
            items=(ra, rb),
            overlap_area_mm2=0.0,
            location=loc,
            description=(
                f"divider {ra}/{rb} on tap net '{name}' drawn as separated floaters "
                f"({label_counts.get(name, 0)} net labels, no R-over-R stack)"
            ),
        ))
    return out


def _resolve_dcdc_loop_wires(
    pool: ObstaclePool, pin_nets: Optional[dict[str, str]],
    wire_nets_by_uuid: dict[str, frozenset[str]],
    dcdc_loop_nets: Optional[list[frozenset[str]]],
) -> Optional[list[frozenset[str]]]:
    """Resolve each converter's loop net set to the WIRE UUIDs in that loop.

    A wire SEEDS the loop if its inferred net is a loop net OR an endpoint coincides with a pin on a
    loop net. Membership then PROPAGATES through shared endpoints: a multi-segment power-stage leg
    (SW pin → outward stub → up → across to the inductor) is one connected node, but ``_infer_wire_nets``
    leaves its interior segments net-less, so a coincidence-only test misses them — and it's exactly an
    interior segment that crosses a neighbouring rail feed. Propagation stays inside electrically-
    continuous copper (shared endpoints are same-net junctions/pins), so it never reaches a foreign
    control net. Returns one frozenset of wire UUIDs per converter, or ``None`` when nothing to exempt."""
    if not dcdc_loop_nets:
        return None
    pin_nets = pin_nets or {}
    pin_xy = pin_xy_from_pool(pool)
    wires = [(w, _wire_endpoints(w)) for w in pool.iter_kind(Kind.WIRE_SEGMENT)]
    wires = [(w, ep) for (w, ep) in wires if ep is not None]
    _bk = lambda p: (round(p[0] / 0.15), round(p[1] / 0.15))   # 0.15mm coincidence bucket
    by_pt: dict[tuple, list[str]] = {}                         # endpoint → wire uuids sharing it
    for w, ep in wires:
        for p in ep:
            by_pt.setdefault(_bk(p), []).append(w.uuid)
    adj: dict[str, set] = {}
    for uuids in by_pt.values():
        for u in uuids:
            adj.setdefault(u, set()).update(uuids)
    out = []
    for loop in dcdc_loop_nets:
        loop_keys = {_bk(xy) for name, xy in pin_xy.items() if pin_nets.get(name) in loop}
        seed = {w.uuid for w, ep in wires
                if (wire_nets_by_uuid.get(w.uuid, frozenset()) & loop)
                or any(_bk(p) in loop_keys for p in ep)}
        comp, stack = set(seed), list(seed)               # propagate through shared endpoints
        while stack:
            for v in adj.get(stack.pop(), ()):
                if v not in comp:
                    comp.add(v); stack.append(v)
        out.append(frozenset(comp))
    return out or None


def _build_body_net_index(
    pool: ObstaclePool,
    pin_nets: dict[str, str],
    pin_owning_body: dict[str, str],
) -> dict[str, frozenset[str]]:
    """``body_uuid → frozenset(spec nets present on that body's pins)``.

    Joins the geometric pin↔body assignment (:func:`_build_pin_owning_body`) with
    the spec pin→net map so the BODY×POWER classifier can tell a rail glyph sitting
    on its OWN net's part (intended marker) from one on a foreign part (visual
    short). Empty without a spec."""
    acc: dict[str, set[str]] = {}
    for pin in pool.iter_kind(Kind.PIN_TIP):
        body_uuid = pin_owning_body.get(pin.uuid)
        net = pin_nets.get(pin.name)
        if body_uuid is not None and net:
            acc.setdefault(body_uuid, set()).add(net)
    return {u: frozenset(s) for u, s in acc.items()}


def pin_xy_from_pool(pool: ObstaclePool) -> dict[str, tuple[float, float]]:
    """Map pool PIN_TIP names (``ref.pinnum``) → world anchor.

    PIN_TIP obstacles are named ``f"{ref}.{pin_number}"`` where
    ``pin_number`` is the ACTUAL electrical pad number from the
    ``(number "...")`` field in the lib_symbols block (e.g. ``"Y1.1"``,
    ``"Y1.2"``).  Power-symbol pins (``#PWR_*``) share a name and are
    skipped.
    """
    out: dict[str, tuple[float, float]] = {}
    for ob in pool.iter_kind(Kind.PIN_TIP):
        if ob.name.startswith("#PWR"):
            continue
        out.setdefault(ob.name, ob.anchor)
    return out


def _resolve_pin(
    pin_xy: dict[str, tuple[float, float]], ref: str, spec_pin,
) -> Optional[tuple[float, float]]:
    """Resolve (ref, spec pin number) → world coord.

    PIN_TIP obstacles are now keyed by the ACTUAL pin number from the
    lib_symbols ``(number "...")`` field, so the lookup is a direct
    ``ref.spec_pin`` match.  A zero-based fallback (``ref.(N-1)``) is
    still tried first for backward compatibility with any pool built by
    an old parser that lacked the number field, but it is only used when
    the literal lookup misses — preventing it from shadowing a real pin
    when both keys are present.
    """
    sp = str(spec_pin)
    # Prefer the direct (accurate) lookup first.
    direct = pin_xy.get(f"{ref}.{sp}")
    if direct is not None:
        return direct
    # Legacy fallback: old parser emitted 0-based index names.
    try:
        cand = f"{ref}.{int(sp) - 1}"
        if cand in pin_xy:
            return pin_xy[cand]
    except ValueError:
        pass
    return None


def _looks_bulk(value: Optional[str]) -> bool:
    """Bulk reservoir caps (≥1 µF) sit legitimately further from the pin
    than HF bypass caps — they're not the high-frequency return path."""
    v = (value or "").lower().replace("µ", "u")
    return "uf" in v or "mf" in v  # 10uF / 1uF bulk vs 100nF / 22pF bypass


def build_critical_attach_plan(parts, nets, *, consumer_min_pins: int = 3):
    """The SPEC-ONLY half of :func:`derive_critical_attachments` (S5.3, SR-197).

    Everything here is a pure function of ``parts``/``nets`` — which never
    change during a build — yet the old code recomputed it on EVERY call
    (once per refine `_score` / pierce `_counts`), with `_pin_count`'s
    O(nets×nodes) scan inside a per-node loop dominating (kit py-spy:
    `derive_critical_attachments` ~24 % of the wall, `_spec_get` 14 % self).
    Callers in a descent loop build this ONCE and pass it via ``plan=``.

    Byte-identity: the plan records the exact spec-side decisions in the
    exact iteration order the inline code used (parts order; nets order;
    nodes order for candidate lists — `min()` tie-breaking depends on it).
    Geometry-dependent steps (`_resolve_pin`, hypot-min, None-skips) stay in
    :func:`derive_critical_attachments`.

    Returns ``(consumer_min_pins, decoupler_rows, oscillator_rows)`` where
    ``decoupler_rows`` = [(cap_ref, cap_pin, is_bulk, ((r, pin), …)), …] and
    ``oscillator_rows`` = [(yref, ypin, ((r, pin), …), ((cap_r, cap_pin), …)), …].
    """
    from collections import Counter

    pin_counts: Counter = Counter()
    for n in nets:
        for (r, _p) in _spec_get(n, "nodes", []):
            pin_counts[r] += 1

    def _is_cap(ref: str) -> bool:
        return bool(ref) and ref[0] in ("C", "c")

    part_by_ref = {_spec_get(p, "ref"): p for p in parts}

    def _is_crystal(ref: str) -> bool:
        p = part_by_ref.get(ref)
        if p is None:
            return False
        return is_crystal(ref, _spec_get(p, "symbol", ""),
                          _spec_get(p, "value", ""))

    osc_net_names = {
        _spec_get(n, "name")
        for n in nets
        if any(_is_crystal(r) for (r, _p) in _spec_get(n, "nodes", []))
    }

    def _consumer_nodes(net, exclude_ref):
        return tuple((r, pin) for (r, pin) in _spec_get(net, "nodes", [])
                     if r != exclude_ref and pin_counts[r] >= consumer_min_pins)

    decoupler_rows = []
    for p in parts:
        ref = _spec_get(p, "ref")
        if not _is_cap(ref):
            continue
        on = [(n, pin) for n in nets
              for (r, pin) in _spec_get(n, "nodes", []) if r == ref]
        gnd = [(n, pin) for (n, pin) in on if _is_gnd_net(_spec_get(n, "name"))]
        pwr = [(n, pin) for (n, pin) in on if not _is_gnd_net(_spec_get(n, "name"))]
        if not gnd or len(pwr) != 1:
            continue
        pnet, cap_pin = pwr[0]
        if _spec_get(pnet, "name") in osc_net_names:
            continue
        decoupler_rows.append((ref, cap_pin, _looks_bulk(_spec_get(p, "value")),
                               _consumer_nodes(pnet, ref)))

    oscillator_rows = []
    for p in parts:
        yref = _spec_get(p, "ref")
        if not _is_crystal(yref):
            continue
        for n in nets:
            nodes = _spec_get(n, "nodes", [])
            ypins = [pin for (r, pin) in nodes if r == yref]
            if not ypins or _is_gnd_net(_spec_get(n, "name")):
                continue
            load_caps = tuple((r, pin) for (r, pin) in nodes
                              if r != yref and _is_cap(r))
            oscillator_rows.append((yref, ypins[0], _consumer_nodes(n, yref),
                                    load_caps))

    return (consumer_min_pins, decoupler_rows, oscillator_rows)


def derive_critical_attachments(
    parts,
    nets,
    pin_xy: dict[str, tuple[float, float]],
    *,
    decoupler_threshold_mm: float = 20.0,
    oscillator_threshold_mm: float = 12.0,
    bulk_threshold_mm: float = 40.0,
    decoupler_tier: Tier = Tier.SOFT,
    oscillator_tier: Tier = Tier.HARD,
    consumer_min_pins: int = 3,
    plan=None,
) -> list[CriticalAttach]:
    """Build :class:`CriticalAttach` records from a circuit spec + pin map.

    Two relationship classes (one rule, ranked by electrical severity):

    * **decoupler ↔ power pin** — a 2-pin cap with one pin on GND and one
      on a power net whose other end is a multi-pin IC. Flags the cap when
      it's far from the NEAREST consumer power pin (its "own" pin if placed
      right). Bulk caps (≥1 µF) get the relaxed ``bulk_threshold_mm``.
    * **crystal / oscillator (+ load caps) ↔ OSC pins** — a crystal's pins
      should abut the IC's OSC pins; its load caps should abut the crystal.

    ``parts`` / ``nets`` accept either dicts (spec.json) or CircuitSpec
    dataclasses. ``pin_xy`` comes from :func:`pin_xy_from_pool`.

    ``plan`` (PERF, optional — S5.3, SR-197): a
    :func:`build_critical_attach_plan` result for the SAME ``parts``/``nets``.
    When given, the spec-walking half is skipped — byte-identical (the plan
    records the same decisions in the same order the inline code made; only
    geometry resolution runs here). Rebuilt defensively if its
    ``consumer_min_pins`` doesn't match.
    """
    if plan is None or plan[0] != consumer_min_pins:
        plan = build_critical_attach_plan(
            parts, nets, consumer_min_pins=consumer_min_pins)
    _, decoupler_rows, oscillator_rows = plan

    out: list[CriticalAttach] = []

    # ---- decoupler arm (geometry resolution over the spec plan) ----
    for (ref, cap_pin, is_bulk, consumers) in decoupler_rows:
        cap_xy = _resolve_pin(pin_xy, ref, cap_pin)
        if cap_xy is None:
            continue
        cands = [(r, xy) for (r, pin) in consumers
                 if (xy := _resolve_pin(pin_xy, r, pin)) is not None]
        if not cands:
            continue
        cr, cxy = min(cands, key=lambda t: math.hypot(
            t[1][0] - cap_xy[0], t[1][1] - cap_xy[1]))
        thr = bulk_threshold_mm if is_bulk else decoupler_threshold_mm
        out.append(CriticalAttach(
            comp_ref=ref, anchor_ref=cr, comp_point=cap_xy, anchor_point=cxy,
            threshold_mm=thr, tier=decoupler_tier, klass="decoupler"))

    # ---- oscillator arm ----
    for (yref, ypin, consumers, load_caps) in oscillator_rows:
        yxy = _resolve_pin(pin_xy, yref, ypin)
        if yxy is None:
            continue
        ics = [(r, xy) for (r, pin) in consumers
               if (xy := _resolve_pin(pin_xy, r, pin)) is not None]
        if ics:
            cr, cxy = min(ics, key=lambda t: math.hypot(
                t[1][0] - yxy[0], t[1][1] - yxy[1]))
            out.append(CriticalAttach(
                comp_ref=yref, anchor_ref=cr, comp_point=yxy, anchor_point=cxy,
                threshold_mm=oscillator_threshold_mm, tier=oscillator_tier,
                klass="oscillator"))
        for (r, pin) in load_caps:
            lxy = _resolve_pin(pin_xy, r, pin)
            if lxy is not None:
                out.append(CriticalAttach(
                    comp_ref=r, anchor_ref=yref, comp_point=lxy,
                    anchor_point=yxy, threshold_mm=oscillator_threshold_mm,
                    tier=oscillator_tier, klass="load_cap"))
    return out

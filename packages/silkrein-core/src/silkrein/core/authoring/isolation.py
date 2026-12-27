"""Electrical-safety isolation domains + the netlist topology checker.

Scaffold for the SR-747 safety-spacing epic:

* **SR-748 (Layer 1)** — the spec primitives: per-part / per-net
  ``isolation_domain`` tags, the spec-level ``isolation`` block declaring the
  **domain-pair insulation table** (working voltage, MOOP/MOPP level,
  pollution degree, material group, altitude), and ``isolation_rating`` on
  barrier parts (optocouplers, transformers, Y-caps, digital isolators).
  ``parse_spec`` calls the ``parse_*`` helpers here; everything defaults to
  ``None`` so a spec without isolation intent is byte-identical to today.

* **SR-749 (Layer 2)** — :func:`check_isolation_topology`: pure graph work over
  the parsed spec. No galvanic path may connect two domains except through a
  declared barrier part, and each crossing barrier's rating must cover the
  pair's declared requirement. This runs before any geometry exists — an
  accidental domain bridge is the one error in this family that no spacing
  rule can fix.

Layer 3 (SR-750) will map the pair table through the IEC 60601-1 spacing tables
into ``.kicad_dru`` ``clearance``/``creepage`` constraints; the dataclasses
here deliberately carry every input that derivation needs (pollution degree,
material group, altitude) so the table engine bolts on without a spec change.

This module must not import ``pcb_writer`` (it is imported *by* it); the
checker duck-types the ``CircuitSpec`` it receives.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

# Insulation levels per IEC 60601-1 means-of-protection vocabulary.
# ``functional`` = no safety credit (ordinary netclass clearance);
# MOOP = Means Of Operator Protection, MOPP = Means Of Patient Protection.
# A MOPP satisfies the same-count MOOP requirement (patient-protection
# spacing/test levels are the stricter of the two — 60601-1 §8.5.1), never
# the reverse. See :func:`insulation_covers`.
INSULATION_ENUM: frozenset[str] = frozenset({
    "functional", "1xMOOP", "2xMOOP", "1xMOPP", "2xMOPP",
})

# CTI material groups per IEC 60664-1 (creepage table axis). FR4 solder mask
# / laminate is typically group IIIa or IIIb; IIIb is the conservative
# default when the laminate's CTI is unknown.
MATERIAL_GROUP_ENUM: frozenset[str] = frozenset({"I", "II", "IIIa", "IIIb"})

POLLUTION_DEGREE_ENUM: frozenset[int] = frozenset({1, 2, 3})

# How a stated working voltage is measured. This is NOT decoration: the
# 60601-1 pair tables are indexed on **r.m.s.** working voltage, while a real
# isolator datasheet states V_IORM as a **peak** figure. Reading one as the
# other misses by √2 ≈ 1.41× — which on a multi-band table silently picks the
# wrong creepage row. Every voltage that feeds a spacing lookup therefore
# carries (or is explicitly flagged as missing) its basis; see
# ``isolation_rules.required_spacing``.
WORKING_VOLTAGE_BASIS_ENUM: frozenset[str] = frozenset({"rms", "peak", "dc"})

# What kind of component provides the barrier. Advisory taxonomy (Layer 3+
# reporting groups by it); the checker treats every type identically.
BARRIER_TYPE_ENUM: frozenset[str] = frozenset({
    "optocoupler", "transformer", "digital_isolator", "capacitor",
    "relay", "spark_gap", "other",
})

# insulation level → (family, count). ``functional`` is the zero element.
_INSULATION_FAMILY: dict[str, tuple[str | None, int]] = {
    "functional": (None, 0),
    "1xMOOP": ("MOOP", 1),
    "2xMOOP": ("MOOP", 2),
    "1xMOPP": ("MOPP", 1),
    "2xMOPP": ("MOPP", 2),
}


def insulation_covers(rating: str, required: str) -> bool:
    """True when a barrier rated ``rating`` satisfies a ``required`` level.

    * anything covers ``functional``;
    * ``functional`` covers nothing else;
    * a MOOP requirement is covered by ≥count MOOP **or** ≥count MOPP
      (patient protection substitutes for operator protection);
    * a MOPP requirement is covered only by ≥count MOPP.

    Note MOOP/MOPP levels are NOT totally ordered by a scalar — e.g. the
    60601-1 creepage for 2xMOOP at 250 Vrms (5 mm) exceeds 1xMOPP (4 mm) —
    which is why this is family-aware instead of a rank comparison.
    """
    r_family, r_count = _INSULATION_FAMILY[rating]
    q_family, q_count = _INSULATION_FAMILY[required]
    if q_family is None:
        return True
    if r_family is None:
        return False
    if q_family == "MOPP":
        return r_family == "MOPP" and r_count >= q_count
    return r_count >= q_count


@dataclass
class IsolationPair:
    """One row of the domain-pair insulation table (SR-748).

    Everything Layer 3 (SR-750) needs to derive required creepage/clearance
    from the 60601-1 tables rides on this row; Layer 2 uses only
    ``insulation`` + ``working_voltage_v`` (does the declared barrier cover
    the requirement).
    """
    domain_a: str
    domain_b: str
    working_voltage_v: float
    insulation: str
    pollution_degree: int = 2
    material_group: str = "IIIb"
    altitude_m: float = 2000.0
    # How ``working_voltage_v`` is measured. ``None`` = undeclared, which
    # Layer 3 reads against the table's own basis AND flags: the 60601-1
    # tables are r.m.s.-indexed and a datasheet-sourced figure is usually
    # peak, so an undeclared basis is a 1.41× ambiguity sitting in the middle
    # of a safety calculation. Declaring it is one word and removes the flag.
    working_voltage_basis: str | None = None

    def key(self) -> frozenset[str]:
        return frozenset((self.domain_a, self.domain_b))


@dataclass
class IsolationSpec:
    """The spec-level ``isolation`` block: the domain-pair table.

    Pairs not listed default to ``functional`` — ordinary netclass clearance,
    no safety credit required. :func:`check_isolation_topology` still reports
    undeclared crossings so they are visible, it just doesn't fail them.
    """
    pairs: list[IsolationPair] = field(default_factory=list)

    def requirement_for(self, domain_a: str, domain_b: str) -> IsolationPair | None:
        want = frozenset((domain_a, domain_b))
        for pair in self.pairs:
            if pair.key() == want:
                return pair
        return None


@dataclass
class BarrierRating:
    """A part's declared isolation rating (SR-748) — the ONLY legal way for a
    galvanic path to cross domains (SR-749).

    ``sides`` partitions the part's pads into galvanically-bonded groups
    (an optocoupler: ``[["1", "2"], ["3", "4"]]`` — LED side, detector
    side). The checker unions nets *within* a side and treats distinct
    sides as isolated from each other. It is mandatory: without it the
    part's internal connectivity is unknown and the conservative reading
    of any part is "all pins bonded", which would make the barrier a
    bridge.

    ``creepage_mm`` / ``clearance_mm`` are the package's *certified*
    external distances when the datasheet states them (SR-753 teaches the
    datasheet pipeline to extract these); ``isolation_rules.check_isolation``
    holds them to the distances derived for the pair (#864).

    The remaining fields are the SR-753 datasheet vocabulary, given a home here
    because the datasheet extractor has the numbers and nowhere to put them:

    * ``working_voltage_basis`` — how ``working_voltage_v`` is measured.
      A datasheet's V_IORM is a **peak** figure; the 60601-1 pair table is
      **r.m.s.**-indexed. ``None`` (undeclared) is the historical default and
      is reported, not assumed away.
    * ``impulse_voltage_v`` (V_IMP) — the rated impulse withstand. Under
      60664-1 the CLEARANCE requirement derives from impulse/transient
      withstand (overvoltage category), not from working voltage alone; the
      mains-band 60601-1 rows Layer 3 ships already embed the OVC-II mains
      transient, so nothing consumes this yet — it is here so a table that
      needs the axis has a declared input rather than a schema change.
    * ``transient_voltage_v`` (V_IOTM) — rated transient overvoltage.
    * ``withstand_voltage_v`` (V_ISO) — the datasheet's isolation withstand
      (1 min type test), the number vendors advertise.
    * ``dti_mm`` — distance through insulation (internal clearance).

    ⚠ No datasheet states a MOOP/MOPP count: that is a *system-level*
    determination made by the equipment manufacturer's risk file, not a
    component parameter. ``insulation`` here is therefore an author
    declaration and can never be validated against an extracted part rating.
    Do not build a checker that assumes it can.
    """
    type: str
    working_voltage_v: float
    insulation: str
    sides: list[list[str]] = field(default_factory=list)
    creepage_mm: float | None = None
    clearance_mm: float | None = None
    working_voltage_basis: str | None = None
    impulse_voltage_v: float | None = None
    transient_voltage_v: float | None = None
    withstand_voltage_v: float | None = None
    dti_mm: float | None = None


def _positive_number(raw: object, *, where: str, unit: str) -> float:
    try:
        value = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        msg = f"{where} must be a number ({unit}), got {raw!r}"
        raise ValueError(msg) from None
    if value <= 0:
        msg = f"{where} must be > 0, got {value}"
        raise ValueError(msg)
    return value


def _parse_voltage_basis(raw: object, *, where: str) -> str | None:
    """``None`` in ⇒ ``None`` out (undeclared, and reported as such by the
    Layer-3 lookup). Anything else must name a real basis — a typo like
    ``"RMS "`` or ``"vpk"`` silently deciding a √2 factor is not acceptable."""
    if raw is None:
        return None
    if raw not in WORKING_VOLTAGE_BASIS_ENUM:
        msg = (f"{where}.working_voltage_basis {raw!r} not in "
               f"WORKING_VOLTAGE_BASIS_ENUM "
               f"(accepted: {sorted(WORKING_VOLTAGE_BASIS_ENUM)}) — the "
               f"basis decides which spacing-table row is read, and a peak "
               f"figure read as r.m.s. is off by a factor of sqrt(2)")
        raise ValueError(msg)
    return str(raw)


def _parse_sides(sides_raw: object, *, where: str) -> list[list[str]]:
    if not isinstance(sides_raw, list):
        msg = (f"{where}.sides must be a list of >= 2 pad groups (the part's "
               f"galvanically-bonded pin sides, e.g. "
               f"[[\"1\",\"2\"],[\"3\",\"4\"]]), got {sides_raw!r}")
        raise TypeError(msg)
    if len(sides_raw) < 2:
        msg = (f"{where}.sides must declare >= 2 pad groups — one side is "
               f"not a barrier, got {sides_raw!r}")
        raise ValueError(msg)
    sides: list[list[str]] = []
    seen_pads: set[str] = set()
    for si, group in enumerate(sides_raw):
        if not isinstance(group, list):
            msg = (f"{where}.sides[{si}] must be a list of pad numbers, "
                   f"got {group!r}")
            raise TypeError(msg)
        if not group:
            msg = f"{where}.sides[{si}] must not be empty"
            raise ValueError(msg)
        pads = [str(p) for p in group]
        overlap = seen_pads.intersection(pads)
        if overlap:
            msg = (f"{where}.sides[{si}] repeats pad(s) {sorted(overlap)} "
                   f"from an earlier side — sides must be disjoint (a pad on "
                   f"two sides would make the barrier a bridge)")
            raise ValueError(msg)
        seen_pads.update(pads)
        sides.append(pads)
    return sides


def parse_barrier_rating(raw: object, *, ref: str,
                         part_index: int) -> BarrierRating | None:
    """Validate + lift a part's ``isolation_rating`` dict. ``None`` in ⇒
    ``None`` out (the byte-identical default: not a barrier part).

    Raises ``TypeError``/``ValueError`` on: a non-dict; a missing/unknown
    ``type`` or ``insulation``; a non-positive ``working_voltage_v``;
    ``sides`` that is not a list of ≥2 non-empty, disjoint pad-number-string
    lists; or a non-positive ``creepage_mm``/``clearance_mm``.
    """
    if raw is None:
        return None
    where = f"parts[{part_index}] ({ref!r}) isolation_rating"
    if not isinstance(raw, dict):
        msg = f"{where} must be a dict, got {type(raw).__name__}"
        raise TypeError(msg)

    type_val = raw.get("type", "other")
    if type_val not in BARRIER_TYPE_ENUM:
        msg = (f"{where}.type {type_val!r} not in BARRIER_TYPE_ENUM "
               f"(accepted: {sorted(BARRIER_TYPE_ENUM)})")
        raise ValueError(msg)

    insulation_val = raw.get("insulation")
    if insulation_val not in INSULATION_ENUM:
        msg = (f"{where}.insulation {insulation_val!r} not in INSULATION_ENUM "
               f"(accepted: {sorted(INSULATION_ENUM)})")
        raise ValueError(msg)

    dims: dict[str, float | None] = {}
    for dim in ("creepage_mm", "clearance_mm", "dti_mm"):
        dv_raw = raw.get(dim)
        dims[dim] = (None if dv_raw is None else _positive_number(
            dv_raw, where=f"{where}.{dim}", unit="mm"))
    volts: dict[str, float | None] = {}
    for v in ("impulse_voltage_v", "transient_voltage_v",
              "withstand_voltage_v"):
        vv_raw = raw.get(v)
        volts[v] = (None if vv_raw is None else _positive_number(
            vv_raw, where=f"{where}.{v}", unit="volts"))

    return BarrierRating(
        type=str(type_val),
        working_voltage_v=_positive_number(
            raw.get("working_voltage_v"),
            where=f"{where}.working_voltage_v", unit="volts"),
        insulation=str(insulation_val),
        sides=_parse_sides(raw.get("sides"), where=where),
        creepage_mm=dims["creepage_mm"],
        clearance_mm=dims["clearance_mm"],
        working_voltage_basis=_parse_voltage_basis(
            raw.get("working_voltage_basis"), where=where),
        impulse_voltage_v=volts["impulse_voltage_v"],
        transient_voltage_v=volts["transient_voltage_v"],
        withstand_voltage_v=volts["withstand_voltage_v"],
        dti_mm=dims["dti_mm"],
    )


def _parse_pair(p: object, *, index: int,
                known_domains: set[str]) -> IsolationPair:
    where = f"isolation.pairs[{index}]"
    if not isinstance(p, dict):
        msg = f"{where} must be a dict, got {type(p).__name__}"
        raise TypeError(msg)
    for k in ("domain_a", "domain_b", "insulation"):
        if k not in p:
            msg = (f"{where} missing required field {k!r} (a pair with no "
                   f"insulation level asserts nothing — declare one, "
                   f"accepted: {sorted(INSULATION_ENUM)})")
            raise ValueError(msg)
    da, db = str(p["domain_a"]), str(p["domain_b"])
    if da == db:
        msg = (f"{where} domain_a == domain_b ({da!r}) — a domain needs no "
               f"insulation from itself")
        raise ValueError(msg)
    for d in (da, db):
        if d not in known_domains:
            msg = (f"{where} names domain {d!r} but no part or net is tagged "
                   f"with it (known domains: {sorted(known_domains) or '[]'}) "
                   f"— a pair nobody belongs to asserts nothing")
            raise ValueError(msg)

    insulation_val = p["insulation"]
    if insulation_val not in INSULATION_ENUM:
        msg = (f"{where}.insulation {insulation_val!r} not in INSULATION_ENUM "
               f"(accepted: {sorted(INSULATION_ENUM)})")
        raise ValueError(msg)

    pd_raw = p.get("pollution_degree", 2)
    if pd_raw not in POLLUTION_DEGREE_ENUM:
        msg = (f"{where}.pollution_degree {pd_raw!r} not in "
               f"{sorted(POLLUTION_DEGREE_ENUM)}")
        raise ValueError(msg)

    mg = p.get("material_group", "IIIb")
    if mg not in MATERIAL_GROUP_ENUM:
        msg = (f"{where}.material_group {mg!r} not in MATERIAL_GROUP_ENUM "
               f"(accepted: {sorted(MATERIAL_GROUP_ENUM)})")
        raise ValueError(msg)

    return IsolationPair(
        domain_a=da, domain_b=db,
        working_voltage_v=_positive_number(
            p.get("working_voltage_v"),
            where=f"{where}.working_voltage_v", unit="volts"),
        insulation=str(insulation_val), pollution_degree=int(pd_raw),
        material_group=str(mg),
        altitude_m=_positive_number(
            p.get("altitude_m", 2000.0),
            where=f"{where}.altitude_m", unit="metres"),
        working_voltage_basis=_parse_voltage_basis(
            p.get("working_voltage_basis"), where=where),
    )


def parse_isolation(raw: object, known_domains: set[str]) -> IsolationSpec | None:
    """Validate + lift the spec-level ``isolation`` block. ``None``/absent ⇒
    ``None`` (byte-identical: no safety-spacing intent).

    ``known_domains`` is the set of domain tags actually used on parts/nets;
    a pair row naming a domain nobody is tagged with is a typo that would
    silently assert nothing — refused loudly instead (SR-748).
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        msg = f"'isolation' must be a dict, got {type(raw).__name__}"
        raise TypeError(msg)

    pairs_raw = raw.get("pairs", [])
    if not isinstance(pairs_raw, list):
        msg = f"'isolation.pairs' must be a list, got {type(pairs_raw).__name__}"
        raise TypeError(msg)

    pairs: list[IsolationPair] = []
    seen_keys: set[frozenset[str]] = set()
    for i, p in enumerate(pairs_raw):
        pair = _parse_pair(p, index=i, known_domains=known_domains)
        if pair.key() in seen_keys:
            msg = f"isolation.pairs[{i}] duplicates pair {sorted(pair.key())}"
            raise ValueError(msg)
        seen_keys.add(pair.key())
        pairs.append(pair)

    return IsolationSpec(pairs=pairs)


# --- Layer 2: the netlist topology checker (SR-749) ---------------------------


class _UnionFind:
    def __init__(self) -> None:
        self._parent: dict[str, str] = {}

    def find(self, x: str) -> str:
        parent = self._parent.setdefault(x, x)
        if parent == x:
            return x
        root = self.find(parent)
        self._parent[x] = root
        return root

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self._parent[ra] = rb


def _assign_net_domains(nets, part_nets, part_domain, barrier_parts,
                        violations: list[dict]) -> dict[str, str]:
    """Explicit net tags + inheritance from domain-tagged non-barrier parts.
    Every assignment records its source so a conflict names both claimants."""
    net_domain: dict[str, str] = {}
    domain_sources: dict[str, list[dict]] = {}

    def _assign(net: str, domain: str, source: str) -> None:
        domain_sources.setdefault(net, []).append(
            {"domain": domain, "source": source})
        prev = net_domain.get(net)
        if prev is None:
            net_domain[net] = domain
        elif prev != domain:
            violations.append({
                "type": "net_domain_conflict", "severity": "error",
                "net": net, "domains": sorted({prev, domain}),
                "sources": domain_sources[net],
                "detail": f"net {net!r} is claimed by domain {prev!r} and "
                          f"{domain!r} — one net cannot span an isolation "
                          f"barrier",
            })

    for n in nets:
        if getattr(n, "isolation_domain", None):
            _assign(n.name, n.isolation_domain, "net tag")
    for ref, dom in part_domain.items():
        if ref in barrier_parts:
            continue  # refused at parse time; guard anyway
        for net in sorted(set(part_nets.get(ref, {}).values())):
            _assign(net, dom, f"part {ref}")
    return net_domain


def _union_galvanic(parts, nets, part_nets, barrier_parts,
                    violations: list[dict]) -> _UnionFind:
    """Non-barrier parts bond all their nets; barrier parts bond nets only
    within each declared side. A netted barrier pad on no side is an error —
    its galvanic relation to the barrier is unknown."""
    uf = _UnionFind()
    for n in nets:
        uf.find(n.name)
    for p in parts:
        pads_to_nets = part_nets.get(p.ref, {})
        touched = sorted(set(pads_to_nets.values()))
        rating = barrier_parts.get(p.ref)
        if rating is None:
            for other in touched[1:]:
                uf.union(touched[0], other)
            continue
        side_of_pad = {pad: si for si, group in enumerate(rating.sides)
                       for pad in group}
        unmapped = sorted(pad for pad in pads_to_nets
                          if pad not in side_of_pad)
        if unmapped:
            violations.append({
                "type": "barrier_side_unmapped", "severity": "error",
                "part": p.ref, "pads": unmapped,
                "detail": f"barrier part {p.ref!r} has netted pad(s) "
                          f"{unmapped} on no declared side — their galvanic "
                          f"relation to the barrier is unknown",
            })
        for si in range(len(rating.sides)):
            side_nets = sorted({net for pad, net in pads_to_nets.items()
                                if side_of_pad.get(pad) == si})
            for other in side_nets[1:]:
                uf.union(side_nets[0], other)
    return uf


def _find_bridges(parts, nets, part_nets, barrier_parts, net_domain,
                  uf: _UnionFind, violations: list[dict]) -> dict[str, dict[str, list[str]]]:
    """Direct bridges (one part touching >= 2 domains) and component-level
    merges (a chain bonding two domains no single part touches). Returns the
    per-component domain map for the crossing evaluation."""
    for p in parts:
        if p.ref in barrier_parts:
            continue
        by_domain: dict[str, list[str]] = {}
        for net in sorted(set(part_nets.get(p.ref, {}).values())):
            dom = net_domain.get(net)
            if dom is not None:
                by_domain.setdefault(dom, []).append(net)
        if len(by_domain) >= 2:
            violations.append({
                "type": "part_bridges_domains", "severity": "error",
                "part": p.ref,
                "domains": dict(sorted(by_domain.items())),
                "detail": f"part {p.ref!r} galvanically bridges domains "
                          f"{sorted(by_domain)} — only a part with a declared "
                          f"isolation_rating may cross domains",
            })

    components: dict[str, list[str]] = {}
    for n in nets:
        components.setdefault(uf.find(n.name), []).append(n.name)
    comp_domains: dict[str, dict[str, list[str]]] = {}
    for root, members in components.items():
        by_domain = {}
        for net in sorted(members):
            dom = net_domain.get(net)
            if dom is not None:
                by_domain.setdefault(dom, []).append(net)
        comp_domains[root] = by_domain
        if len(by_domain) >= 2:
            bridge_parts = sorted(
                p.ref for p in parts
                if p.ref not in barrier_parts
                and len(set(part_nets.get(p.ref, {}).values())) > 1
                and any(uf.find(net) == root
                        for net in part_nets.get(p.ref, {}).values()))
            violations.append({
                "type": "domains_galvanically_connected", "severity": "error",
                "domains": dict(sorted(by_domain.items())),
                "bridge_parts": bridge_parts,
                "detail": f"domains {sorted(by_domain)} share one galvanic "
                          f"component; candidate bridging parts: "
                          f"{bridge_parts}",
            })
    return comp_domains


def _crossing_pairs(rating: BarrierRating, pads_to_nets: dict[str, str],
                    comp_domains, uf: _UnionFind) -> set[frozenset[str]]:
    side_of_pad = {pad: si for si, group in enumerate(rating.sides)
                   for pad in group}
    side_domains: dict[int, set[str]] = {}
    for pad, net in pads_to_nets.items():
        si = side_of_pad.get(pad)
        if si is None:
            continue
        dom = comp_domains.get(uf.find(net), {})
        side_domains.setdefault(si, set()).update(dom.keys())
    pair_set: set[frozenset[str]] = set()
    sides = sorted(side_domains)
    for ai in range(len(sides)):
        for bi in range(ai + 1, len(sides)):
            for da in side_domains[sides[ai]]:
                for db in side_domains[sides[bi]]:
                    if da != db:
                        pair_set.add(frozenset((da, db)))
    return pair_set


def _rms_and_peak(volts: float, basis: str) -> tuple[float, float]:
    """A stated working voltage as ``(r.m.s., peak)``, for a sine or for d.c."""
    if basis == "rms":
        return volts, volts * math.sqrt(2)
    if basis == "peak":
        return volts / math.sqrt(2), volts
    return volts, volts                      # d.c.: its peak and its r.m.s. are one figure


def working_voltage_covers(rating_v: float, rating_basis: str | None,
                           required_v: float, required_basis: str | None) -> bool:
    """True when the rated working voltage is at least the required one, both on one basis.

    Covering means in r.m.s. AND in peak: the two agree between two sines, and with
    d.c. on one side the stricter of them decides (an isolator rated 250 V r.m.s. is
    not thereby rated for 300 V d.c., nor one rated 250 V d.c. for 250 V r.m.s.).
    An undeclared basis is read as the other figure's.
    """
    rating_basis = rating_basis or required_basis or "rms"
    required_basis = required_basis or rating_basis
    if rating_basis == required_basis:
        return rating_v >= required_v
    return all(have >= need * (1 - 1e-9) for have, need in zip(
        _rms_and_peak(rating_v, rating_basis),
        _rms_and_peak(required_v, required_basis), strict=True))


def _said_volts(volts: float, basis: str | None) -> str:
    return f"{volts:g} V{f' {basis}' if basis else ''}"


def _voltage_basis_note(ref: str, rating: BarrierRating, required: IsolationPair,
                        *, covers: bool) -> dict | None:
    """What the voltage comparison had to take for granted, when it matters."""
    r_basis, q_basis = rating.working_voltage_basis, required.working_voltage_basis
    da, db = sorted(required.key())
    head = {"severity": "warning", "part": ref, "domains": [da, db],
            "bases": {"rating": r_basis, "required": q_basis}}
    if r_basis and q_basis:
        if r_basis == q_basis:
            return None
        return {"type": "barrier_voltage_basis_mismatch", **head,
                "detail": f"barrier {ref!r} states its working voltage as {r_basis} "
                          f"while the {da!r}/{db!r} requirement states {q_basis} — "
                          f"compared with peak = sqrt(2) x r.m.s., which holds for a "
                          f"sine only; restate one of them for any other waveform"}
    could_fail = covers and not all(
        working_voltage_covers(rating.working_voltage_v, r, required.working_voltage_v, q)
        for r in ([r_basis] if r_basis else ["rms", "peak"])
        for q in ([q_basis] if q_basis else ["rms", "peak"]))
    if not could_fail:
        return None
    unsaid = [name for name, basis in (("the barrier's rating", r_basis),
                                       ("the pair", q_basis)) if not basis]
    return {"type": "barrier_voltage_basis_undeclared", **head,
            "detail": f"barrier {ref!r} ({_said_volts(rating.working_voltage_v, r_basis)}) "
                      f"covers {da!r}/{db!r} "
                      f"({_said_volts(required.working_voltage_v, q_basis)}) only if both "
                      f"are measured the same way: declare working_voltage_basis on "
                      f"{' and '.join(unsaid)} (a datasheet's V_IORM is a peak figure)"}


def _spacing_needed(required: IsolationPair, spacing_for) -> tuple[object | None, str | None]:
    """``(requirement, why there is none)`` for one pair; ``(None, None)`` when the
    pair claims no safety credit and so needs no distance."""
    if required.insulation == "functional":
        return None, None
    if spacing_for is None:
        return None, "no spacing table was given to this check"
    try:
        return spacing_for(required), None
    except ValueError as exc:                # SpacingTableError: no sourced row
        return None, str(exc)


def _judge_barrier(ref: str, rating: BarrierRating, required: IsolationPair,
                   spacing_for, violations: list[dict]) -> dict:
    """Hold one barrier part to one pair: insulation level, working voltage and the
    package's own distances. Returns the crossing row; files what is wrong."""
    da, db = sorted(required.key())
    need, no_need = _spacing_needed(required, spacing_for)
    entry = {
        "part": ref, "type": rating.type, "domains": [da, db],
        "rating": _rating_row(rating),
        "required": {
            "insulation": required.insulation,
            "working_voltage_v": required.working_voltage_v,
            "working_voltage_basis": required.working_voltage_basis,
            "creepage_mm": getattr(need, "creepage_mm", None),
            "clearance_mm": getattr(need, "clearance_mm", None),
            "standard": getattr(need, "standard", None),
        },
    }
    needs = _said_volts(required.working_voltage_v, required.working_voltage_basis)
    short: dict[str, str] = {}
    if not insulation_covers(rating.insulation, required.insulation):
        short["insulation"] = (f"is rated {rating.insulation}; {da!r}/{db!r} needs "
                               f"{required.insulation}")
    volts_ok = working_voltage_covers(
        rating.working_voltage_v, rating.working_voltage_basis,
        required.working_voltage_v, required.working_voltage_basis)
    if not volts_ok:
        have = _said_volts(rating.working_voltage_v, rating.working_voltage_basis)
        short["working_voltage_v"] = f"is rated {have}; {da!r}/{db!r} needs {needs}"
    unstated = []
    for name in ("creepage", "clearance"):
        stated, least = getattr(rating, f"{name}_mm"), getattr(need, f"{name}_mm", None)
        if least is None:
            continue
        if stated is None:
            unstated.append(f"{name}_mm")
        elif stated < least:
            short[f"{name}_mm"] = (
                f"states {name} {stated:g} mm; {da!r}/{db!r} needs {least:g} mm "
                f"({required.insulation}, {needs}, {need.standard})")
    entry["ok"] = not short

    where = {"part": ref, "domains": [da, db]}
    if note := _voltage_basis_note(ref, rating, required, covers=volts_ok):
        violations.append(note)
    if short:
        violations.append({
            "type": "barrier_under_rated", "severity": "error", **where,
            "short_of": list(short),
            "rating": entry["rating"], "required": entry["required"],
            "detail": f"barrier {ref!r} " + "; it ".join(short.values())})
    if unstated:
        violations.append({
            "type": "barrier_spacing_not_stated", "severity": "warning", **where,
            "fields": unstated,
            "detail": f"barrier {ref!r} does not state {' or '.join(unstated)}, so its "
                      f"package was not compared with the {need.creepage_mm:g} mm creepage "
                      f"/ {need.clearance_mm:g} mm clearance {da!r}/{db!r} needs"})
    if no_need:
        violations.append({
            "type": "barrier_spacing_not_compared", "severity": "warning", **where,
            "detail": f"barrier {ref!r}: its creepage and clearance were not compared "
                      f"with what {da!r}/{db!r} needs — {no_need}"})
    return entry


def _rating_row(rating: BarrierRating) -> dict:
    return {"insulation": rating.insulation,
            "working_voltage_v": rating.working_voltage_v,
            "working_voltage_basis": rating.working_voltage_basis,
            "creepage_mm": rating.creepage_mm,
            "clearance_mm": rating.clearance_mm}


def _evaluate_crossings(barrier_parts, part_nets, comp_domains, uf, isolation,
                        violations: list[dict], spacing_for=None) -> list[dict]:
    """Which domain pairs does each barrier straddle, and does its rating
    cover the declared requirement for that pair?"""
    crossings: list[dict] = []
    for ref, rating in sorted(barrier_parts.items()):
        pads_to_nets = part_nets.get(ref, {})
        pair_set = _crossing_pairs(rating, pads_to_nets, comp_domains, uf)
        if not pair_set:
            violations.append({
                "type": "barrier_not_crossing", "severity": "warning",
                "part": ref,
                "detail": f"part {ref!r} declares an isolation_rating but "
                          f"all its sides land in one (or no) domain — a "
                          f"barrier that crosses nothing is probably a "
                          f"wiring or tagging mistake",
            })
            continue
        for key in sorted(pair_set, key=sorted):
            da, db = sorted(key)
            required = isolation.requirement_for(da, db) if isolation else None
            if required is not None:
                crossings.append(
                    _judge_barrier(ref, rating, required, spacing_for, violations))
                continue
            crossings.append({
                "part": ref, "type": rating.type, "domains": [da, db],
                "rating": _rating_row(rating), "required": None, "ok": True})
            violations.append({
                "type": "undeclared_crossing", "severity": "warning",
                "part": ref, "domains": [da, db],
                "detail": f"barrier {ref!r} crosses {da!r}/{db!r} but the "
                          f"isolation table declares no requirement for "
                          f"that pair (treated as functional)",
            })
    return crossings


def check_isolation_topology(spec, *, spacing_for=None) -> dict:
    """SR-749 — verify no galvanic path connects two isolation domains except
    through a declared, sufficiently-rated barrier part.

    Pure graph work over the parsed spec — runs at schematic stage, before
    any geometry exists. Model: every net a NON-barrier part touches is
    galvanically bonded (the conservative safety reading of any component —
    an ordinary IC provides functional insulation only); a barrier part
    bonds nets only *within* each declared ``isolation_rating.sides`` group.

    Returns counts AND full lists (early-phase verbosity):

    ``{"checked", "ok", "domains", "net_domains", "unassigned_nets",
    "barrier_parts", "crossings", "violations", "counts"}``

    ``ok`` is True when no violation of severity ``"error"`` exists.
    Violation types: ``net_domain_conflict``, ``part_bridges_domains``,
    ``domains_galvanically_connected``, ``barrier_under_rated``,
    ``barrier_side_unmapped`` (errors); ``barrier_not_crossing``,
    ``undeclared_crossing``, ``barrier_voltage_basis_mismatch``,
    ``barrier_voltage_basis_undeclared``, ``barrier_spacing_not_stated``,
    ``barrier_spacing_not_compared`` (warnings).

    ``spacing_for`` maps an :class:`IsolationPair` to the creepage and clearance
    it needs (an object with ``creepage_mm``, ``clearance_mm`` and ``standard``),
    raising ``ValueError`` where no table covers it. The tables live in a package
    this one may not import, so a caller that wants the barrier parts held to
    them uses ``isolation_rules.check_isolation``; without it every barrier says
    its distances were not compared (#864).

    A spec with no domain tags and no ``isolation`` block returns
    ``{"checked": False, "ok": True}`` — the checker asserts nothing on
    ordinary designs.

    ``spec`` is a ``CircuitSpec``; annotated loosely to keep this module
    import-cycle-free with ``pcb_writer``.
    """
    parts = list(spec.parts)
    nets = list(spec.nets)

    part_domain = {p.ref: p.isolation_domain for p in parts
                   if getattr(p, "isolation_domain", None)}
    barrier_parts = {p.ref: p.isolation_rating for p in parts
                     if getattr(p, "isolation_rating", None)}
    explicit_net_domain = {n.name: n.isolation_domain for n in nets
                           if getattr(n, "isolation_domain", None)}
    isolation = getattr(spec, "isolation", None)

    if not part_domain and not barrier_parts and not explicit_net_domain \
            and isolation is None:
        return {"checked": False, "ok": True,
                "reason": "no isolation domains declared in the spec"}

    part_nets: dict[str, dict[str, str]] = {p.ref: {} for p in parts}
    for n in nets:
        for (ref, pad) in n.nodes:
            if ref in part_nets:
                part_nets[ref][str(pad)] = n.name

    violations: list[dict] = []
    net_domain = _assign_net_domains(
        nets, part_nets, part_domain, barrier_parts, violations)
    uf = _union_galvanic(parts, nets, part_nets, barrier_parts, violations)
    comp_domains = _find_bridges(
        parts, nets, part_nets, barrier_parts, net_domain, uf, violations)
    crossings = _evaluate_crossings(
        barrier_parts, part_nets, comp_domains, uf, isolation, violations,
        spacing_for)

    all_domains = sorted(set(part_domain.values())
                         | set(explicit_net_domain.values())
                         | {d for pair in (isolation.pairs if isolation else [])
                            for d in (pair.domain_a, pair.domain_b)})
    errors = [v for v in violations if v["severity"] == "error"]
    warnings = [v for v in violations if v["severity"] == "warning"]
    return {
        "checked": True,
        "ok": not errors,
        "domains": all_domains,
        "net_domains": dict(sorted(net_domain.items())),
        "unassigned_nets": sorted(n.name for n in nets
                                  if n.name not in net_domain),
        "barrier_parts": sorted(barrier_parts),
        "crossings": crossings,
        "violations": violations,
        "counts": {"errors": len(errors), "warnings": len(warnings),
                   "crossings": len(crossings),
                   "domains": len(all_domains)},
    }

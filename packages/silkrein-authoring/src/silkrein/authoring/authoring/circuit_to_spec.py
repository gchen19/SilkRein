"""Phase 11b — extracted circuit (pin NAMES) -> Phase 4a CircuitSpec (pin NUMBERS).

This is the central glue of Phase 11. The 11a extractor emits nets with IC
pins labeled by NAME (``["U1", "SW"]``), because that's how a Typical-
Application figure is drawn. But :class:`~kicad_mcp.authoring.pcb_writer.NetSpec`
references pins by NUMBER (``["U1", "2"]``). Bridging that requires the part's
pin-name->number map — exactly what Phase 10b's pinout extractor / a generated
symbol provides.

Three jobs, in order:

1. **resolve_circuit_pins** — map every primary-IC node's pin name to its
   number(s) via a pinmap. Handles multi-pin signals (``"10,11"`` -> two
   nodes), the exposed thermal pad (``"pad"`` -> max-pin+1, matching the QFN
   catalog's ``Conn_01x(N+1)`` convention), and diode/LED ``A``/``K`` ->
   ``1``/``2``. Unresolved names are reported, never silently dropped.

2. **generic-footprint mapping** — value-class -> a buildable 2-pad footprint
   for passives (V1: generic, not a real MPN — that's deferred to 11c), and
   package family -> a footprint-catalog key + generic-connector symbol for
   the IC.

3. **draft stamping** — every output carries an "agent draft, review before
   fab" notice; each part gets a ``purpose`` from its role.

The result is a dict accepted by :func:`pcb_writer.parse_spec` (strict=False)
and :func:`authoring.build_project`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

_PASSIVE_CLASSES = {
    "capacitor", "resistor", "inductor", "diode", "led",
    "thermistor", "ferrite", "crystal", "fuse",
}


def _part_class(type_str: Optional[str]) -> str:
    """'ic' for a part number, else the passive/discrete class name."""
    t = (type_str or "").strip().lower()
    return t if t in _PASSIVE_CLASSES else "ic"


# --- pin-name -> number resolution -----------------------------------------


# Diode / LED polarity pin labels -> 2-pin device pin numbers (KiCad Device:D
# / Device:LED: pin 1 = anode side in our generic mapping).
_POLARITY_PINS = {"A": "1", "K": "2", "+": "1", "-": "2", "C": "2"}


@dataclass
class ResolutionReport:
    """What the resolver did, for the agent loop + scoring."""
    resolved_nodes: int = 0
    unresolved: list[dict] = field(default_factory=list)  # {ref, pin, reason}
    expanded_multi_pin: list[dict] = field(default_factory=list)  # {ref, pin, numbers}
    thermal_pad_pins: dict = field(default_factory=dict)  # {ref: pad_number}

    @property
    def ok(self) -> bool:
        return not self.unresolved

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "resolved_nodes": self.resolved_nodes,
            "unresolved": self.unresolved,
            "expanded_multi_pin": self.expanded_multi_pin,
            "thermal_pad_pins": self.thermal_pad_pins,
        }


def _numeric_pins(pinmap: dict) -> list[int]:
    out: list[int] = []
    for v in pinmap.values():
        for tok in str(v).split(","):
            tok = tok.strip()
            if tok.isdigit():
                out.append(int(tok))
    return out


def _thermal_pad_number(pinmap: dict) -> Optional[str]:
    """Pad number for a ``"pad"`` pin = (max numbered pin) + 1.

    Matches the FOOTPRINT_CATALOG / DEFAULT_SYMBOL_FOR_FOOTPRINT convention
    where a QFN-N hosts the exposed pad as pad N+1 via ``Conn_01x(N+1)``.
    """
    nums = _numeric_pins(pinmap)
    return str(max(nums) + 1) if nums else None


def resolve_circuit_pins(
    spec: dict,
    pinmaps: dict[str, dict],
) -> tuple[dict, ResolutionReport]:
    """Resolve IC pin NAMES to NUMBERS across every net.

    ``spec`` is the 11a ``to_spec_dict()`` / ground-truth shape. ``pinmaps``
    maps an IC ref -> ``{pin_name: number_or_csv_or_'pad'}`` (e.g. the
    ground-truth ``primary_part_pinmap``, or a map derived from a generated
    symbol / pinout extraction).

    A node ``[ref, label]`` resolves to one OR MORE numeric nodes:
      - ref not in pinmaps (a passive): ``A``/``K``/``+``/``-`` map to
        ``1``/``2``; everything else passes through unchanged.
      - ref in pinmaps: look up ``label``; a CSV value expands to several
        nodes (a signal on multiple physical pins); ``"pad"`` -> the
        thermal-pad number. An unknown label is reported and kept as-is.

    Returns ``(resolved_spec, report)``. ``resolved_spec`` is a deep-ish copy
    with numeric net nodes; all other keys are carried through.
    """
    report = ResolutionReport()
    out_nets = []
    for net in spec.get("nets", []):
        new_nodes: list[list[str]] = []
        for node in net.get("nodes", []):
            ref, label = node[0], str(node[1])
            pinmap = pinmaps.get(ref)
            if pinmap is None:
                # Passive / discrete — polarity labels -> numbers, else as-is.
                num = _POLARITY_PINS.get(label.upper(), label)
                new_nodes.append([ref, num])
                report.resolved_nodes += 1
                continue
            # Primary IC.
            raw = pinmap.get(label)
            if raw is None:
                report.unresolved.append(
                    {"ref": ref, "pin": label, "reason": "name not in pinmap"})
                new_nodes.append([ref, label])  # keep, surfaces downstream
                continue
            raw = str(raw).strip()
            if raw.lower() == "pad":
                pad = _thermal_pad_number(pinmap)
                if pad is None:
                    report.unresolved.append(
                        {"ref": ref, "pin": label, "reason": "no numeric pins for pad"})
                    new_nodes.append([ref, label])
                    continue
                report.thermal_pad_pins[ref] = pad
                new_nodes.append([ref, pad])
                report.resolved_nodes += 1
                continue
            numbers = [t.strip() for t in raw.split(",") if t.strip()]
            if len(numbers) > 1:
                report.expanded_multi_pin.append(
                    {"ref": ref, "pin": label, "numbers": numbers})
            for n in numbers:
                new_nodes.append([ref, n])
                report.resolved_nodes += 1
        out_nets.append({**net, "nodes": new_nodes})

    resolved = {**spec, "nets": out_nets}
    return resolved, report


# --- control-pin tie-off (post-extraction repair pass) ---------------------
#
# The live bench showed the extractor reliably leaves enable/mode pins
# floating — EN/MODE/STOP land on their own one-node net instead of being
# tied to the rail the datasheet directs. A prompt change did NOT fix this
# (measured: every dangler still floated). This deterministic pass repairs it.
#
# Rules are derived from the Phase 11 ground-truth ties, not guessed:
#   - EN / ENABLE / EN1..EN4  -> the IC's input-supply net  (enable = "on")
#       (mt3608, tlv70033, lmr33630, tps61235p, tps63020, tps61088,
#        tps62840, tps65263, bq24074.EN2 all tie EN-family to VIN)
#   - MODE / STOP / SYNC / PS / PS-SYNC / STBY -> the IC's ground net
#       (tps63020.PS-SYNC, tps61088.MODE, tps62840.MODE+STOP all tie to GND;
#        none tie to a rail)
# Pins NOT covered (reported, never force-tied) — they are genuinely
# part-specific or already wired: CE (active-low on bq24074), current-program
# EN1, and any control pin the extractor already connected to a passive
# (tps54331.EN -> divider, SS -> cap, FSW/RT -> resistor).

_EN_FAMILY = ("EN", "ENABLE", "EN1", "EN2", "EN3", "EN4")
_GND_TIE = ("MODE", "STOP", "/STOP", "SYNC", "PS", "PS/SYNC", "PSYNC",
            "STBY", "NSTBY", "PWM/SYNC")

# IC pin names that identify the supply / ground nets, most-specific first.
_SUPPLY_PIN_NAMES = ("VIN", "PVIN", "PVIN1", "VINA", "VCC", "VDD", "VBUS", "IN")
_GROUND_PIN_NAMES = ("GND", "AGND", "PGND", "PGND1", "VSS", "GND1")


def _canon_pin(name: str) -> str:
    return str(name).strip().upper()


def _classify_control_pin(name: str) -> Optional[str]:
    """Return 'supply', 'ground', or None for a control-pin tie target."""
    n = _canon_pin(name)
    if n in _EN_FAMILY:
        return "supply"
    if n in _GND_TIE:
        return "ground"
    return None


def tie_off_control_pins(
    circuit: dict,
    *,
    ic_refs: Optional[set] = None,
) -> tuple[dict, dict]:
    """Repair dangling enable/mode pins by tying them to the IC's rail/ground.

    Operates on the 11a ``to_spec_dict()`` / ground-truth shape (nets carry
    pin NAMES, before :func:`resolve_circuit_pins`). For every IC, locate its
    supply net (the net carrying that IC's VIN/PVIN/VCC pin) and its ground
    net (carrying GND/AGND/PGND/VSS). A control pin that is **dangling** — the
    sole node on its own net — is merged into the matching net:
    EN-family -> supply, MODE/STOP/SYNC -> ground. Pins that are already on a
    multi-node net are left untouched (the extractor wired them on purpose).

    Returns ``(repaired_circuit, report)``. ``report`` lists every tie made
    and every dangling control pin left alone (no rail found, or an
    unclassified name like CE) so the agent can review.
    """
    ics = ic_refs
    if ics is None:
        ics = {p["ref"] for p in circuit.get("parts", [])
               if _part_class(p.get("type", "")) == "ic"}

    nets = [dict(n, nodes=[list(x) for x in n.get("nodes", [])])
            for n in circuit.get("nets", [])]

    # Index, per IC, the net carrying its supply pin and its ground pin.
    def _find_ic_net(ref: str, pin_names: tuple) -> Optional[int]:
        for want in pin_names:  # most-specific-first preference
            for i, n in enumerate(nets):
                for r, p in n["nodes"]:
                    if r == ref and _canon_pin(p) == want:
                        return i
        return None

    supply_net = {r: _find_ic_net(r, _SUPPLY_PIN_NAMES) for r in ics}
    ground_net = {r: _find_ic_net(r, _GROUND_PIN_NAMES) for r in ics}

    ties: list[dict] = []
    skipped: list[dict] = []
    drop_idx: set = set()

    for i, n in enumerate(nets):
        if len(n["nodes"]) != 1:
            continue  # only repair genuinely-dangling single-node nets
        ref, pin = n["nodes"][0]
        if ref not in ics:
            continue
        kind = _classify_control_pin(pin)
        if kind is None:
            # A 1-node IC net that isn't a recognized control pin: could be a
            # real user IO port (FB, VOUT sense) — leave it.
            continue
        target_i = (supply_net if kind == "supply" else ground_net).get(ref)
        if target_i is None or target_i == i:
            skipped.append({"ref": ref, "pin": pin, "kind": kind,
                            "reason": f"no {kind} net found for {ref}"})
            continue
        nets[target_i]["nodes"].append([ref, pin])
        ties.append({"ref": ref, "pin": pin,
                     "into_net": nets[target_i].get("name", ""), "kind": kind})
        drop_idx.add(i)

    # Also report dangling control pins we deliberately did NOT tie
    # (unclassified names like CE — part-specific, needs human review).
    for i, n in enumerate(nets):
        if i in drop_idx or len(n["nodes"]) != 1:
            continue
        ref, pin = n["nodes"][0]
        if ref in ics and _canon_pin(pin) not in _EN_FAMILY + _GND_TIE:
            pu = _canon_pin(pin)
            if pu.startswith(("EN", "CE", "CTRL", "MODE", "STOP")) or "SYNC" in pu:
                skipped.append({"ref": ref, "pin": pin, "kind": "unclassified",
                                "reason": "control-like name, no safe default"})

    repaired_nets = [n for i, n in enumerate(nets) if i not in drop_idx]
    repaired = {**circuit, "nets": repaired_nets}
    report = {"ties": ties, "skipped": skipped, "tied": len(ties)}
    return repaired, report


# --- generic footprint / symbol mapping (V1: generic, MPN search = 11c) -----


# Passive class -> KiCad symbol lib_id. All classes map to a 2-pad footprint
# so the template always builds; real MPN+package selection is deferred to 11c.
_PASSIVE_SYMBOLS: dict[str, str] = {
    "capacitor": "Device:C",
    "resistor": "Device:R",
    "inductor": "Device:L",
    "diode": "Device:D",
    "led": "Device:LED",
    "thermistor": "Device:R",   # modeled as a 2-pin resistor
    "ferrite": "Device:L",
    "crystal": "Device:Crystal",
}

# Passive class -> footprint catalog key when NO board density is set — the
# historical hardcoded defaults, kept verbatim so every existing spec emits
# byte-identically. With a ``density`` level ("A"/"B"/"C", issue SR-352) the
# chip-passive classes are re-sized by
# :data:`kicad_mcp.authoring.board_spec.PASSIVE_DENSITY_POLICY` instead;
# classes the policy doesn't cover (diode/led/crystal) always use this table.
_DEFAULT_PASSIVE_SIZES: dict[str, str] = {
    "capacitor": "0805",
    "resistor": "0402",
    "inductor": "1206",
    "diode": "0805",
    "led": "0805",
    "thermistor": "0805",
    "ferrite": "0805",
    "crystal": "0805",
}


# Package family substrings -> footprint-catalog key, for the primary IC.
# ORDER MATTERS — first match wins, so EP / more-specific variants come
# before their base (e.g. HSOIC-8 -> SOIC-8-EP must precede SOIC-8, since
# "HSOIC-8" contains the substring "SOIC-8"). Families not listed fall
# through to a pin-count-based QFN pick or a generic connector (see
# map_ic_footprint).
_IC_PACKAGE_MAP: list[tuple[str, str]] = [
    # SOIC with exposed thermal pad (pad N+1) -> SOIC-8-EP (Conn_01x09).
    ("HSOIC-8", "SOIC-8-EP"), ("SOIC-8-EP", "SOIC-8-EP"),
    ("SOIC-8", "SOIC-8"), ("SOIC-14", "SOIC-14"), ("SOIC-16", "SOIC-16"),
    ("SO-8", "SOIC-8"),
    ("TSSOP-20", "TSSOP-20"), ("TSSOP-28", "TSSOP-28"),
    # Small / power packages (Phase 11 corpus).
    ("SOT-23-5", "SOT-23-5"), ("SOT-23-6", "SOT-23-6"),
    ("SOT-223", "SOT-223"), ("TO-220", "TO-220"),
    ("VSON-14", "DFN-14"), ("DFN-14", "DFN-14"), ("SON-8", "SON-8"),
]

_QFN_CATALOG_SIZES = (16, 20, 32, 48)


def passive_footprint(
    part_type: str,
    value: Optional[str] = None,
    *,
    density: Optional[str] = None,
) -> Optional[tuple[str, str]]:
    """(footprint, symbol) for a passive class, or None if not a passive.

    ``density`` (SR-352) — an IPC-2222 producibility level (``"A"``/``"B"``/
    ``"C"``) selecting the chip-passive size policy; ``None`` keeps the
    historical defaults exactly. Unknown levels raise (via
    :func:`board_spec.normalize_density`), they never silently fall back.
    """
    from silkrein.core.authoring.board_spec import density_passive_sizes  # lazy: keep import cheap

    cls = (part_type or "").strip().lower()
    symbol = _PASSIVE_SYMBOLS.get(cls)
    sizes = density_passive_sizes(density)  # validates the level even on a miss
    if symbol is None:
        return None
    footprint = (sizes or {}).get(cls, _DEFAULT_PASSIVE_SIZES[cls])
    return footprint, symbol


def map_ic_footprint(
    package: Optional[str], pin_count: Optional[int] = None,
) -> tuple[str, Optional[str], bool]:
    """(footprint, symbol, matched) for the primary IC.

    ``matched`` is True when ``package`` mapped to a real catalog footprint.
    QFN/VQFN/WQFN packages pick the smallest catalog QFN whose pad count
    (size+1 for the thermal pad) covers ``pin_count``. Unmapped packages
    return the raw package string + a pin-count-matched generic connector
    symbol, with ``matched=False`` — emit the spec with ``strict=False``.
    """
    from silkrein.layout.authoring.pcb_writer import (
        DEFAULT_SYMBOL_FOR_FOOTPRINT,
        FOOTPRINT_CATALOG,
    )

    pkg = (package or "").strip().upper()

    for needle, key in _IC_PACKAGE_MAP:
        if needle.upper() in pkg:
            return key, DEFAULT_SYMBOL_FOR_FOOTPRINT.get(key), True

    if any(q in pkg for q in ("QFN", "VQFN", "WQFN", "QFN-EP")) and pin_count:
        for size in _QFN_CATALOG_SIZES:
            if size >= pin_count:
                key = f"QFN-{size}"
                if key in FOOTPRINT_CATALOG:
                    return key, DEFAULT_SYMBOL_FOR_FOOTPRINT.get(key), True

    # Unmapped (SOT-23-x, SOT-223, TO-220, SON-8, SOT-563, DIP, VQFN-9, ...):
    # carry the raw package + a generic connector sized to the pin count.
    sym = (f"Connector_Generic:Conn_01x{pin_count:02d}"
           if pin_count else None)
    return (package or "UNKNOWN"), sym, False


# --- draft stamping ---------------------------------------------------------


DRAFT_NOTICE = "agent draft, review before fab"


# --- top-level assembly -----------------------------------------------------

#: Part keys the sourcing steps write that the build puts on the symbol.
_SOURCED_KEYS = ("mpn", "manufacturer", "datasheet_url", "distributor_pns", "properties")


def circuit_to_spec(
    circuit: dict,
    pinmaps: dict[str, dict],
    *,
    packages: Optional[dict[str, str]] = None,
    pin_counts: Optional[dict[str, int]] = None,
    tie_off_control: bool = True,
    use_real_footprints: bool = False,
    footprint_pretty_dir: Optional[str] = None,
    footprint_fetch_fn=None,
    footprint_backend: str | None = None,
    validate_footprints: bool = True,
    use_real_symbols: bool = False,
    symbol_match_fn=None,
    density: Optional[str] = None,
) -> tuple[dict, ResolutionReport]:
    """Assemble a Phase-4a CircuitSpec dict from an 11a circuit + pinmaps.

    ``circuit`` is the 11a ``to_spec_dict()`` / ground-truth shape.
    ``pinmaps`` maps each IC ref -> its pin-name->number map. ``packages`` /
    ``pin_counts`` map an IC ref -> its package string / pin count for
    footprint selection (the primary IC at minimum).

    Phase 11d: with ``use_real_footprints=True`` (default off, mirrors 11c's
    ``resolve_mpn=False`` — network/CAD-dependent, never on by default) each
    part carrying an ``mpn`` (from 11c) gets its REAL land pattern fetched and
    registered into ``FOOTPRINT_CATALOG``; its ``footprint`` is rewritten to
    that owned key. Parts without a resolvable footprint fall back to the
    generic catalog and are reported (no silent substitution). The fetched
    library lands under ``footprint_pretty_dir`` (required when on).
    ``footprint_fetch_fn`` is injectable for offline tests.

    Phase 11e: with ``use_real_symbols=True`` (default off, same rationale)
    each part is resolved to a REAL stock KiCad symbol — ``OPA2196`` becomes
    ``Amplifier_Operational:OPA2196xD`` instead of the anonymous
    ``Connector_Generic:Conn_01x08`` black box. This matters beyond looks: the
    Layer-2 motif recognizers classify pins by name/electrical type, and a
    generic connector has neither, so every op-amp recognizer silently misses.
    Unlike 11d this is fully OFFLINE — stock libraries only, no fetch, no key.
    ``symbol_match_fn`` is injectable for hermetic tests. Parts that can't be
    matched keep the generic placeholder and are reported (no silent guess).
    With it off, V1 behavior is unchanged: the GENERIC symbol is kept and only
    the footprint is swapped.

    ``density`` (SR-352) — IPC-2222 producibility level (``"A"``/``"B"``/
    ``"C"``) steering the default chip-passive package sizes via
    :data:`board_spec.PASSIVE_DENSITY_POLICY`. ``None`` (the default) keeps
    the historical per-class sizes byte-for-byte. A part that resolved a REAL
    footprint upstream (11d) is never re-sized by the policy.

    Returns ``(spec, report)`` where ``spec`` has numeric net nodes, a
    ``footprint`` + ``symbol`` per part, and an ``agent draft`` flag. Feed
    ``spec`` straight to ``parse_spec(strict=False)`` / ``build_project``.
    """
    from silkrein.core.authoring.board_spec import normalize_density
    density = normalize_density(density)  # fail loudly before any work

    packages = packages or {}
    pin_counts = pin_counts or {}

    tie_report: dict = {"ties": [], "skipped": [], "tied": 0}
    if tie_off_control:
        circuit, tie_report = tie_off_control_pins(circuit)

    fp_report = None
    if use_real_footprints:
        if not footprint_pretty_dir:
            raise ValueError(
                "use_real_footprints=True requires footprint_pretty_dir "
                "(the .pretty library to land fetched footprints in)")
        from silkrein.parts.authoring.footprint_resolver import resolve_circuit_footprints
        circuit, fp_report = resolve_circuit_footprints(
            circuit, footprint_pretty_dir,
            fetch_fn=footprint_fetch_fn, backend=footprint_backend,
            validate=validate_footprints, pin_counts=pin_counts,
        )

    sym_report = None
    if use_real_symbols:
        from silkrein.parts.authoring.symbol_resolver import resolve_circuit_symbols
        circuit, sym_report = resolve_circuit_symbols(
            circuit, match_fn=symbol_match_fn)

    resolved, report = resolve_circuit_pins(circuit, pinmaps)

    primary = circuit.get("primary_part")
    circuit_parts = circuit.get("parts", [])
    # PCB grid placement. PartSpec.at_mm defaults to a single shared
    # coordinate, so without distinct positions every footprint stacks at one
    # point and DRC reports pad-overlap shorts. Spread parts on a square-ish
    # grid with enough pitch to clear a QFN body + 0805 land. The schematic
    # auto-placer ignores at_mm (honor_spec_positions defaults False), so this
    # only affects PCB placement.
    import math
    pitch = 15.0  # mm — clears the largest catalog footprint with margin
    cols = max(1, math.ceil(math.sqrt(len(circuit_parts))))
    origin = (50.0, 50.0)

    parts_out = []
    for idx, p in enumerate(circuit_parts):
        ref = p["ref"]
        ptype = p.get("type", "")
        value = p.get("value")
        role = p.get("role")
        purpose = f"[{DRAFT_NOTICE}] {role}" if role else f"[{DRAFT_NOTICE}]"

        passive = passive_footprint(ptype, value, density=density)
        if passive is not None:
            footprint, symbol = passive
        else:
            # An IC (primary or secondary).
            footprint, symbol, _matched = map_ic_footprint(
                packages.get(ref), pin_counts.get(ref))
        # Phase 11d: a real footprint resolved + registered upstream wins over
        # the generic catalog pick; the GENERIC symbol is intentionally kept
        # (V1 swaps only the land pattern, not the electrically-identical
        # Device:C/R/L / connector symbol).
        real_fp = p.get("footprint")
        if real_fp:
            footprint = real_fp
        # Phase 11e: symmetrically, a real stock symbol resolved upstream wins
        # over the generic Conn_01xN / Device:R pick.
        real_sym = p.get("symbol")
        if real_sym:
            symbol = real_sym

        row, col = divmod(idx, cols)
        at_mm = [origin[0] + col * pitch, origin[1] + row * pitch]

        part_entry = {
            "ref": ref,
            # A non-empty value is required by parse_spec; fall back to type.
            "value": value or ptype,
            "footprint": footprint,
            "at_mm": at_mm,
            "purpose": purpose,
        }
        if symbol:
            part_entry["symbol"] = symbol
        # what a resolver sourced (#470); a circuit without it is unchanged
        part_entry.update({k: p[k] for k in _SOURCED_KEYS if p.get(k)})
        parts_out.append(part_entry)

    spec = {
        "parts": parts_out,
        "nets": [{"name": n["name"], "nodes": n["nodes"]} for n in resolved["nets"]],
        # Provenance carried through for the agent loop / review gate.
        "_phase11": {
            "draft": True,
            "draft_notice": DRAFT_NOTICE,
            "part_number": circuit.get("part_number"),
            "topology": circuit.get("topology"),
            "primary_part": primary,
            "io_ports": circuit.get("io_ports", []),
            "recommended_values": circuit.get("recommended_values", {}),
            "design_dependent_values": circuit.get("design_dependent_values", []),
            "resolution": report.to_dict(),
            "control_pin_tie_off": tie_report,
            "footprint_resolution": fp_report.to_dict() if fp_report else None,
            "symbol_resolution": sym_report.to_dict() if sym_report else None,
        },
    }
    # SR-352: record the density level only when one was requested — the
    # density=None output dict stays key-identical to the historical shape.
    if density is not None:
        spec["_phase11"]["density"] = density
    return spec, report


__all__ = [
    "ResolutionReport",
    "resolve_circuit_pins",
    "tie_off_control_pins",
    "passive_footprint",
    "map_ic_footprint",
    "circuit_to_spec",
    "DRAFT_NOTICE",
]

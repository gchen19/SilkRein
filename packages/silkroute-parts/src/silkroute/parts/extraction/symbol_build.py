"""Phase 10b symbol-side orchestrator: FootprintExtraction → .kicad_sym.

Mirrors :mod:`kicad_mcp.extraction.generate` on the schematic-symbol side.
Composes the pin layout + S-expression emitter into a single
``build_symbol_from_extraction(extraction, out_path) → SymbolBuildResult``
entry point.

Pin numbers from the extraction's ``pads[]`` must match the extraction's
``pins[]`` numbers — that's how KiCad ties a schematic net to a PCB pad.
The orchestrator cross-checks this and refuses to emit a symbol whose pin
numbers don't fully cover the footprint's pad numbers.

The reference-designator prefix (``U`` for ICs, ``Q`` for transistors,
``D`` for diodes, etc.) is inferred from the package family when not
specified — see :func:`infer_ref_prefix`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from silkroute.parts.extraction.generate import _footprint_name, _normalize_family
from silkroute.parts.extraction.models import FootprintExtraction
from silkroute.parts.symbols import (
    BANKED_LAYOUT_MIN_PINS,
    BANKED_MULTI_UNIT_MIN_PINS,
    PinSpec,
    Symbol,
    default_properties,
    infer_unit_partition,
    lay_out,
    lay_out_banked,
    lay_out_banked_units,
    lay_out_units,
    plan_banked_units,
    write_symbol_library,
)

# Reference-designator prefix per canonicalized package family / family prefix.
# Convention follows IPC + JEDEC + common KiCad-library practice. Ties go to
# the more conservative answer (``U`` for any black-box IC).
_REF_PREFIX_BY_FAMILY: dict[str, str] = {
    # Two-pad passives are detected by part-number prefix instead — see
    # infer_ref_prefix(). Family-only mapping is for ICs / transistors /
    # diodes where the package itself implies the device class.
    "TO-92": "Q",
    "TO-92-3": "Q",
    "SOT-23": "Q",
    "SOT-23-3": "Q",
    "TO-236": "Q",
    "TO-220": "U",      # could be Q/U/D — bias toward IC (regulators are most common)
    "TO-220-3": "U",
    "TO-220-5": "U",
    "TO-220-7": "U",
    "TO-247": "U",
    "TO-247-3": "U",
    "TO-247-5": "U",
    "TO-252": "Q",      # DPAK MOSFETs dominate
    "TO-252-3": "Q",
    "TO-252-5": "U",
    "TO-263": "Q",
    "TO-263-3": "Q",
    "TO-263-5": "U",
    "TO-263-7": "U",
}
_REF_PREFIX_BY_PREFIX: dict[str, str] = {
    "DIP": "U", "PDIP": "U", "CDIP": "U", "SDIP": "U",
    "SOIC": "U", "SOP": "U", "TSSOP": "U", "SSOP": "U", "MSOP": "U",
    "QFN": "U", "DFN": "U", "VQFN": "U", "TQFN": "U", "WQFN": "U",
    "HVQFN": "U", "UQFN": "U", "MLF": "U", "MLP": "U", "LGA": "U",
    "LQFP": "U", "TQFP": "U", "PQFP": "U",
    "BGA": "U", "FBGA": "U", "LFBGA": "U", "TFBGA": "U", "VFBGA": "U",
    "WLCSP": "U", "CSP": "U", "BGN": "U", "SCSP": "U",
}


def infer_ref_prefix(extraction: FootprintExtraction) -> str:
    """Pick a reference-designator prefix for an extracted part.

    Order of inference:
      1. Two-pad passives by part-number leading letter (R/C/L → that letter)
      2. Diodes by part-number prefix (D / 1N / BAT / SS → ``D``)
      3. Package family / family-prefix mapping (most ICs → ``U``,
         transistor packages → ``Q``, DPAK → ``Q``)
      4. Default: ``U`` (least-wrong fallback for unknown chips)
    """
    fam_canon = _normalize_family(extraction.package_family)
    pn = (extraction.part_number or "").upper()

    # Two-pad passives are easy: 0402 / 0603 / 0805 / 1206 / etc.
    if fam_canon in {"0201", "0402", "0603", "0805", "1206", "1210"}:
        if pn.startswith(("R", "RES")):
            return "R"
        if pn.startswith(("C", "CAP")):
            return "C"
        if pn.startswith(("L", "IND")):
            return "L"
        # Bare two-pad passive without a hint — default to R (most common).
        return "R"

    # Diodes by part-number prefix. Common diode lines: 1N, BAT, BAS, BAV,
    # SS, MBR (Schottky), STPS, BZX (Zener). Most live in SOD-123 / SMA /
    # SMB packages or as 1N4148-style THT.
    if pn.startswith(("1N", "BAT", "BAS", "BAV", "SS", "MBR", "STPS", "BZX")):
        return "D"

    # Family-mapped — IC vs transistor packages.
    if fam_canon in _REF_PREFIX_BY_FAMILY:
        return _REF_PREFIX_BY_FAMILY[fam_canon]
    import re
    prefix_match = re.match(r"^([A-Z]+)", fam_canon)
    if prefix_match and prefix_match.group(1) in _REF_PREFIX_BY_PREFIX:
        return _REF_PREFIX_BY_PREFIX[prefix_match.group(1)]

    return "U"


@dataclass
class SymbolBuildResult:
    """Outcome of :func:`build_symbol_from_extraction`.

    ``ok`` is True iff a ``.kicad_sym`` was successfully written. ``warnings``
    collects non-fatal issues: pin/pad mismatches, missing pin names, etc.
    On hard failure (no pins in extraction, structural issues), ``error``
    carries a short diagnostic and ``path`` stays ``None``.
    """
    ok: bool
    path: Optional[Path] = None
    symbol_name: Optional[str] = None
    ref_prefix: Optional[str] = None
    pin_count: int = 0
    kicad_sym_bytes: Optional[bytes] = None
    error: Optional[str] = None
    warnings: list[str] = field(default_factory=list)
    # Role-banking report (SR-87 session 1). None when the legacy alternate-L/R
    # layout ran (small parts / explicit-partition multi-unit path /
    # banking="off"); otherwise the BankingReport.to_dict() payload —
    # including ``other_pins``, the pins no bank rule matched (they land in a
    # visible "other" bank, never silently mixed into another bank). The
    # banked MULTI-UNIT path (SR-87 session 2) also fills it; its
    # ``banks["units"]`` lists the bank→unit plan.
    banks: Optional[dict] = None
    # Number of KiCad units in the emitted symbol (1 = single-unit; >1 for
    # explicit / auto-inferred / banked multi-unit emission).
    unit_count: int = 1

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "path": str(self.path) if self.path else None,
            "symbol_name": self.symbol_name,
            "ref_prefix": self.ref_prefix,
            "pin_count": self.pin_count,
            "warnings": list(self.warnings),
            "error": self.error,
            "banks": self.banks,
            "unit_count": self.unit_count,
        }


def build_symbol_from_extraction(
    extraction: FootprintExtraction,
    out_path: Path | str,
    *,
    ref_prefix: Optional[str] = None,
    footprint_lib_name: Optional[str] = None,
    datasheet_url: Optional[str] = None,
    description: Optional[str] = None,
    append_to_existing: bool = False,
    units: Optional[list[list[str]]] = None,
    auto_units: bool = True,
    banking: str = "auto",
    multi_unit: str = "auto",
) -> SymbolBuildResult:
    """Emit a ``.kicad_sym`` library containing one symbol for ``extraction``.

    ``out_path`` is the destination ``.kicad_sym`` file. If
    ``append_to_existing=True`` and the file already exists with at least
    one symbol, the new symbol is appended (V1: not yet implemented — a
    file with the same name is overwritten).

    ``ref_prefix`` overrides the auto-inferred designator letter (``U`` /
    ``Q`` / ``R`` / ``C`` / ``L`` / ``D``).

    ``footprint_lib_name`` ties the symbol to a specific footprint in
    KiCad's "library:footprint" form (e.g. ``"kicad_mcp_extracted:LM358_SOIC-8"``).
    When omitted, the Footprint property is left empty — the schematic will
    work but ERC will flag missing footprint assignments.

    ``units`` opt-in partitions ``extraction.pins`` into N separately-
    placeable schematic units (the canonical LM358 op-amp pattern: one
    unit per op-amp + one unit for the shared power pins). Each inner
    list contains the pin numbers belonging to that unit. Every pin from
    the extraction must appear in exactly one unit; pin numbers not
    covered get a warning + are dropped.

    When ``units`` is omitted AND ``auto_units=True`` (the default),
    :func:`kicad_mcp.symbols.infer_unit_partition` runs against
    ``extraction.pins`` and auto-detects multi-unit chips (op-amps /
    comparators). Explicit ``units`` always wins. Pass ``auto_units=False``
    to force single-unit emission even when the chip would auto-partition
    cleanly.

    ``banking`` (SR-87 session 1) selects the single-unit pin layout:

    - ``"auto"`` (default): role-banked layout
      (:func:`kicad_mcp.symbols.lay_out_banked` — power top, ground bottom,
      control/analog left, ports in contiguous runs, visible gaps between
      banks) when the part has ≥ ``BANKED_LAYOUT_MIN_PINS`` pins; the legacy
      alternate-L/R layout below that (byte-identical to pre-SR-87 output for
      small parts).
    - ``"on"`` / ``"off"``: force banked / legacy regardless of pin count.

    Explicit / auto-inferred multi-unit emission ignores ``banking`` — the
    unit partition already groups pins by role. When the banked layout runs,
    the result's ``banks`` field carries the classification report; pins no
    rule matched are listed in ``banks["other_pins"]`` and warned about,
    never silently mixed in.

    ``multi_unit`` (SR-87 session 2) selects the banked MULTI-UNIT emission
    for large parts — banks split across separately-placeable KiCad units
    (control/analog unit, IO port units, dedicated power unit last):

    - ``"auto"`` (default): banked multi-unit when the part has ≥
      ``BANKED_MULTI_UNIT_MIN_PINS`` pins AND banking isn't ``"off"`` AND
      the bank plan yields ≥2 meaningful units. Smaller parts keep the
      session-1 behavior byte-identically.
    - ``"on"``: force the bank→unit split regardless of pin count (falls
      back to single-unit with a warning when the plan degenerates).
    - ``"off"``: never split by bank (explicit ``units`` and the op-amp/74xx
      auto-partition are unaffected — they're a different mechanism).

    Precedence: explicit ``units`` > ``auto_units`` topology inference >
    banked multi-unit > single-unit (banked or legacy) layout.

    Returns :class:`SymbolBuildResult` with structured outcome — never raises
    on extraction-shape problems; only on filesystem / programming errors.
    """
    if banking not in ("auto", "on", "off"):
        return SymbolBuildResult(
            ok=False,
            error=f"banking must be 'auto' | 'on' | 'off', got {banking!r}",
        )
    if multi_unit not in ("auto", "on", "off"):
        return SymbolBuildResult(
            ok=False,
            error=(
                f"multi_unit must be 'auto' | 'on' | 'off', got {multi_unit!r}"
            ),
        )
    if not extraction.pins:
        return SymbolBuildResult(
            ok=False, error=(
                "extraction has no pins[] — cannot lay out a schematic symbol. "
                "The footprint side can still emit (pad numbers come from "
                "pads[]), but the symbol side needs Pin entries with name + "
                "function classifications."
            ),
        )

    out_path = Path(out_path)
    warnings: list[str] = []

    # Build the layout input from extraction.pins[]. Skip pins with empty
    # numbers but warn — they probably indicate an extractor glitch.
    pin_specs: list[PinSpec] = []
    for p in extraction.pins:
        if not p.number:
            warnings.append(
                f"pin {p.name!r} has empty number — skipped (would cause "
                f"layout ambiguity; check extractor output)"
            )
            continue
        pin_specs.append(PinSpec(
            number=str(p.number),
            name=p.name or str(p.number),
            function=p.function or "unclassified",
        ))
    if not pin_specs:
        return SymbolBuildResult(
            ok=False, error="no usable pin entries after filtering (all empty?)",
            warnings=warnings,
        )

    # Cross-check pin numbers against pad numbers — pin numbers MUST be a
    # subset of pad numbers, otherwise KiCad's footprint-to-symbol binding
    # breaks. The extractor sometimes returns more pads than pins (BGAs
    # with depopulated balls listed in pads), so we check direction
    # "pins ⊆ pads", not equality.
    pad_numbers = {str(p.number) for p in extraction.pads}
    if pad_numbers:  # pads may be empty for BGAs that ship ball_grid only
        pin_numbers = {ps.number for ps in pin_specs}
        orphans = pin_numbers - pad_numbers
        if orphans:
            warnings.append(
                f"{len(orphans)} symbol pin(s) have no matching footprint "
                f"pad: {sorted(orphans)[:5]}{'…' if len(orphans) > 5 else ''}. "
                f"KiCad will flag these as ERC errors when the schematic is "
                f"netted to the board."
            )

    # Multi-unit partition: explicit `units` kwarg wins; otherwise try
    # auto-inference when `auto_units` is enabled. Falls through to
    # single-unit emission when neither produces a partition.
    effective_units: Optional[list[list[str]]] = units
    if effective_units is None and auto_units:
        inferred = infer_unit_partition(extraction.pins)
        if inferred is not None:
            effective_units = inferred
            warnings.append(
                f"auto-detected multi-unit topology: {len(inferred)} units "
                f"(use auto_units=False to opt out)"
            )

    unit_layouts: Optional[list] = None
    banks_report: Optional[dict] = None
    if effective_units is not None:
        try:
            partitioned, drop_warnings = _partition_pins_by_unit(pin_specs, effective_units)
            warnings.extend(drop_warnings)
            unit_layouts = lay_out_units(partitioned)
            layout = unit_layouts[0]    # for property-y-coord sizing
        except ValueError as exc:
            return SymbolBuildResult(
                ok=False, error=f"multi-unit layout failed: {exc}",
                warnings=warnings,
            )
    elif _wants_banked_multi_unit(pin_specs, banking, multi_unit, warnings):
        try:
            unit_layouts, report = lay_out_banked_units(pin_specs)
            layout = unit_layouts[0]    # for property-y-coord sizing
            banks_report = report.to_dict()
            warnings.append(
                f"banked multi-unit layout: {len(unit_layouts)} units "
                f"({', '.join(u['role'] for u in banks_report['units'])}); "
                f"use multi_unit='off' to force a single body"
            )
            if report.other_pins:
                warnings.append(
                    f"{len(report.other_pins)} pin(s) matched no bank rule "
                    f"and landed in the visible 'other' bank: "
                    f"{report.other_pins[:8]}"
                    f"{'…' if len(report.other_pins) > 8 else ''}"
                )
        except ValueError as exc:
            return SymbolBuildResult(
                ok=False, error=f"banked multi-unit layout failed: {exc}",
                warnings=warnings,
            )
    else:
        use_banked = banking == "on" or (
            banking == "auto" and len(pin_specs) >= BANKED_LAYOUT_MIN_PINS
        )
        try:
            if use_banked:
                layout, report = lay_out_banked(pin_specs)
                banks_report = report.to_dict()
                if report.other_pins:
                    warnings.append(
                        f"{len(report.other_pins)} pin(s) matched no bank rule "
                        f"and landed in the visible 'other' bank: "
                        f"{report.other_pins[:8]}"
                        f"{'…' if len(report.other_pins) > 8 else ''}"
                    )
            else:
                layout = lay_out(pin_specs)
        except ValueError as exc:
            return SymbolBuildResult(
                ok=False, error=f"layout failed: {exc}", warnings=warnings,
            )

    fam_canon = _normalize_family(extraction.package_family)
    sym_name = _footprint_name(extraction, fam_canon)
    chosen_ref = ref_prefix or infer_ref_prefix(extraction)

    # For property text placement, use the LARGEST unit's body height so
    # Reference/Value land above whichever unit is biggest.
    body_half_h_for_props = (
        max(u.body_half_height for u in unit_layouts) if unit_layouts
        else layout.body_half_height
    )
    props = default_properties(
        name=extraction.part_number or sym_name,
        ref_prefix=chosen_ref,
        body_half_height=body_half_h_for_props,
        footprint_lib_name=footprint_lib_name,
        datasheet_url=datasheet_url,
        description=description or f"Extracted {extraction.part_number} ({fam_canon})",
    )
    sym = Symbol(
        name=sym_name,
        layout=layout,
        properties=props,
        units=unit_layouts,
    )

    written = write_symbol_library([sym], out_path)
    return SymbolBuildResult(
        ok=True, path=written,
        symbol_name=sym_name,
        ref_prefix=chosen_ref,
        pin_count=len(pin_specs),
        kicad_sym_bytes=written.read_bytes(),
        warnings=warnings,
        banks=banks_report,
        unit_count=len(unit_layouts) if unit_layouts else 1,
    )


def _wants_banked_multi_unit(
    pin_specs: list[PinSpec],
    banking: str,
    multi_unit: str,
    warnings: list[str],
) -> bool:
    """Gate for the banked multi-unit path (SR-87 session 2).

    ``"on"`` forces the split whenever the plan is non-degenerate (with a
    warning when it isn't); ``"auto"`` additionally requires banking enabled
    and ≥ ``BANKED_MULTI_UNIT_MIN_PINS`` pins. Structural pin problems
    (duplicates) return False so the single-unit path reports them the same
    way it always has.
    """
    if multi_unit == "off":
        return False
    if multi_unit == "auto" and (
        banking == "off" or len(pin_specs) < BANKED_MULTI_UNIT_MIN_PINS
    ):
        return False
    try:
        plan = plan_banked_units(pin_specs)
    except ValueError:
        return False
    if plan is None:
        if multi_unit == "on":
            warnings.append(
                "multi_unit='on' but the pin set does not split into "
                "multiple banked units — emitting a single-unit symbol"
            )
        return False
    return True


def _partition_pins_by_unit(
    pin_specs: list[PinSpec],
    units: list[list[str]],
) -> tuple[list[list[PinSpec]], list[str]]:
    """Split ``pin_specs`` into per-unit lists using the ``units`` partition.

    ``units`` is a list of pin-number lists — one inner list per unit. Each
    pin number must appear in exactly one unit. Pins from ``pin_specs``
    that don't appear in any unit get dropped with a warning.

    Returns ``(partitioned, warnings)`` where ``partitioned[i]`` is the
    list of :class:`PinSpec` for unit i+1.

    Raises ``ValueError`` on structural problems (empty unit list, empty
    unit, duplicate pin number across units, unknown pin number).
    """
    if not units:
        raise ValueError("units must be a non-empty list of pin-number lists")
    if any(not u for u in units):
        raise ValueError("each unit must contain ≥1 pin number")

    # Cross-unit dedup: each number appears at most once across all units.
    seen: set[str] = set()
    for u_idx, unit in enumerate(units):
        for num in unit:
            num_s = str(num)
            if num_s in seen:
                raise ValueError(
                    f"pin number {num_s!r} appears in multiple units "
                    f"(re-seen in unit {u_idx + 1})"
                )
            seen.add(num_s)

    by_number = {p.number: p for p in pin_specs}
    unknown = [n for unit in units for n in unit if str(n) not in by_number]
    if unknown:
        raise ValueError(
            f"units reference pin number(s) not in extraction.pins[]: "
            f"{sorted(set(unknown))[:5]}{'…' if len(set(unknown)) > 5 else ''}"
        )

    partitioned = [[by_number[str(n)] for n in unit] for unit in units]
    warnings: list[str] = []
    uncovered = sorted(set(by_number) - seen)
    if uncovered:
        warnings.append(
            f"{len(uncovered)} pin(s) not assigned to any unit and dropped: "
            f"{uncovered[:5]}{'…' if len(uncovered) > 5 else ''}"
        )
    return partitioned, warnings


__all__ = [
    "SymbolBuildResult",
    "build_symbol_from_extraction",
    "infer_ref_prefix",
]

"""Phase 10b symbol-side orchestrator: FootprintExtraction → .kicad_sym.

Mirrors :mod:`kicad_mcp.extraction.generate` on the schematic-symbol side.
Composes the pin layout + S-expression emitter into a single
``build_symbol_from_extraction(extraction, out_path) → SymbolBuildResult``
entry point.

A pin and a pad belong together only by number. :mod:`.symbol_pads` settles the
pin list against the pads first: the exposed pad gets a pin, a pad nobody named
gets a placeholder, and a pin with no pad refuses the build when the caller
passed the numbers on the footprint it goes with.

The reference-designator prefix (``U`` for ICs, ``Q`` for transistors,
``D`` for diodes, etc.) is inferred from the package family when not
specified — see :func:`infer_ref_prefix`.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Optional

from silkrein.core.authoring.sch.support_pins import FIELD, roles_to_record, write_roles
from silkrein.parts.extraction.generate import _footprint_name, _normalize_family
from silkrein.parts.extraction.models import FootprintExtraction
from silkrein.parts.extraction.symbol_pads import settle_pins_against_pads
from silkrein.parts.footprints.owned import write_generated
from silkrein.parts.symbols import (
    BANKED_LAYOUT_MIN_PINS,
    BANKED_MULTI_UNIT_MIN_PINS,
    PinSpec,
    Symbol,
    SymbolProperty,
    default_properties,
    is_converter,
    lay_out,
    lay_out_banked,
    lay_out_banked_units,
    lay_out_by_role,
    lay_out_units,
    natural_pin_key,
    plan_banked_units,
    plan_units,
    render_library,
)
from silkrein.parts.symbols.banking import BankingReport
from silkrein.parts.symbols.device_layout import lay_out_device
from silkrein.parts.symbols.layout import SymbolLayout, with_types
from silkrein.parts.symbols.multi_unit import UnitPlan
from silkrein.parts.symbols.pin_functions import (
    is_open_collector_family,
    is_reserved_name,
    normalize_function,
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
    # What each pin was taken for (SR-87): BankingReport.to_dict() of the banked
    # layouts, or of the converter layout, whose banks are roles ("vin", "fb").
    # ``other_pins`` are the pins no rule matched; ``units`` the bank→unit plan
    # of the banked multi-unit path. None when neither layout ran (other small
    # parts, a unit partition, banking="off").
    banks: Optional[dict] = None
    # Number of KiCad units in the emitted symbol (1 = single-unit; >1 for
    # explicit / auto-inferred / banked multi-unit emission).
    unit_count: int = 1
    # Pads the extraction names no pin for. Each has a placeholder pin and a
    # warning, except on a BGA, whose pad list may count depopulated balls (#574).
    uncovered_pads: list[str] = field(default_factory=list)
    # number -> datasheet name, for pins drawn under another name: an op-amp's
    # IN1- is drawn as "-". Look a pin up by number, or through this.
    pin_renames: dict[str, str] = field(default_factory=dict)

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
            "uncovered_pads": list(self.uncovered_pads),
            "pin_renames": dict(self.pin_renames),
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
    footprint_pad_numbers: Sequence[str] | None = None,
    part: str | None = None,
) -> SymbolBuildResult:
    """Emit a ``.kicad_sym`` library containing one symbol for ``extraction``.

    ``out_path`` is the destination ``.kicad_sym`` file. If
    ``append_to_existing=True`` and the file already exists with at least
    one symbol, the new symbol is appended (V1: not yet implemented). A file of
    that name is overwritten when it is an unchanged earlier symbol of ``part``
    (default: the extraction's part number); any other is kept, and the symbol goes
    beside it (``result.path`` and a warning say so, #59).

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
    covered get a warning + are dropped, and are listed in ``uncovered_pads``.
    A pin this builder added itself (the exposed pad) goes to the last unit.

    When ``units`` is omitted AND ``auto_units=True`` (the default),
    :func:`silkrein.parts.symbols.plan_units` recognises op-amps, comparators,
    gates, optocouplers and channel arrays. An op-amp is drawn as KiCad's
    triangle with pins named ``+`` and ``-``; ``pin_renames`` keeps the
    datasheet's names. Explicit ``units`` always wins. Pass ``auto_units=False``
    to force single-unit emission even when the chip would auto-partition
    cleanly.

    ``banking`` (SR-87 session 1) selects the single-unit pin layout:

    - ``"auto"`` (default): a part with a ground, a supply input and a switch
      node, output rail or feedback pin is drawn by role
      (:func:`~silkrein.parts.symbols.lay_out_by_role`: VIN and EN left, SW,
      VOUT and FB right, GND at the bottom). Any other part with ≥
      ``BANKED_LAYOUT_MIN_PINS`` pins gets the banked layout; a smaller one
      gets supplies on top, grounds at the bottom, inputs left, outputs right.
    - ``"on"``: the banked layout whatever the part.
    - ``"off"``: supplies top, grounds bottom, signals alternating left and
      right by pin number.

    The result's ``banks`` field carries the role or bank report; pins no rule
    matched are listed in ``banks["other_pins"]`` and warned about, never
    silently mixed in.

    ``footprint_pad_numbers`` are the pad numbers on the emitted footprint. With
    them the symbol must match: a pin that has no pad gives ``ok=False``. Without
    them the extraction's own ``pads[]`` are used and such a pin only warns.

    ``multi_unit`` (SR-87 session 2) selects the banked MULTI-UNIT emission
    for large parts — banks split across separately-placeable KiCad units
    (control/analog unit, IO port units, dedicated power unit last):

    - ``"auto"`` (default): banked multi-unit when the part has ≥
      ``BANKED_MULTI_UNIT_MIN_PINS`` pins AND banking isn't ``"off"`` AND
      the bank plan yields ≥2 meaningful units and the part is not drawn by
      role.
    - ``"on"``: force the bank→unit split regardless of pin count (falls
      back to single-unit with a warning when the plan degenerates).
    - ``"off"``: never split by bank (explicit ``units`` and the op-amp/74xx
      auto-partition are unaffected — they're a different mechanism).

    Precedence: explicit ``units`` > ``auto_units`` topology inference >
    converter by role > banked multi-unit > single-unit layout.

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

    settled = settle_pins_against_pads(extraction, pin_specs, footprint_pad_numbers)
    warnings.extend(settled.warnings)
    if settled.error:
        return SymbolBuildResult(
            ok=False, error=settled.error, warnings=warnings,
            uncovered_pads=settled.uncovered_pads)
    if not settled.pins:
        return SymbolBuildResult(
            ok=False, error="no pin entry has a pad on this footprint", warnings=warnings)

    try:
        drawn = _draw(
            settled.pins, extraction.part_number, units=units, auto_units=auto_units,
            banking=banking, multi_unit=multi_unit, added=settled.added)
    except ValueError as exc:
        return SymbolBuildResult(
            ok=False, error=f"layout failed: {exc}", warnings=warnings,
            uncovered_pads=settled.uncovered_pads)
    warnings.extend(drawn.warnings)
    warnings.extend(_reserved_warning(settled.pins))
    if drawn.renamed:
        named = ", ".join(f"{n} ({name})" for n, name in drawn.renamed.items())
        warnings.append(
            f"op-amp pins are drawn as KiCad draws them (+, -, V+, V-, unnamed output), not "
            f"under the datasheet's names. Wire them by number: {named}")
    layouts = drawn.layouts

    fam_canon = _normalize_family(extraction.package_family)
    sym_name = _footprint_name(extraction, fam_canon)
    chosen_ref = ref_prefix or infer_ref_prefix(extraction)

    # Reference / Value go above and below whichever unit is tallest.
    tallest = max(layouts, key=lambda u: u.body_half_height)
    props = default_properties(
        name=extraction.part_number or sym_name,
        ref_prefix=chosen_ref,
        body_half_height=tallest.body_half_height,
        layout=tallest,
        footprint_lib_name=footprint_lib_name,
        datasheet_url=datasheet_url,
        description=description or f"Extracted {extraction.part_number} ({fam_canon})",
    )
    props += _role_field(settled.pins, layouts)
    sym = Symbol(
        name=sym_name,
        layout=layouts[0],
        properties=props,
        units=layouts if len(layouts) > 1 else None,
    )

    written = write_generated(
        out_path, render_library([sym]).encode("utf-8"),
        part=part or extraction.part_number, notes=warnings)
    return SymbolBuildResult(
        ok=True, path=written,
        symbol_name=sym_name,
        ref_prefix=chosen_ref,
        pin_count=sum(len(u.pins) for u in layouts),
        kicad_sym_bytes=written.read_bytes(),
        warnings=warnings,
        banks=drawn.report.to_dict() if drawn.report else None,
        unit_count=len(layouts),
        uncovered_pads=settled.uncovered_pads + drawn.dropped,
        pin_renames=drawn.renamed,
    )


def _role_field(pins: list[PinSpec], layouts: list[SymbolLayout]) -> list[SymbolProperty]:
    """Why each ``passive`` pin is passive (#743), hidden; nothing when that is plain."""
    kinds = {p.number: p.electrical_type for unit in layouts for p in unit.pins}
    roles = roles_to_record((p.number, p.name, normalize_function(p.function),
                             kinds.get(p.number, "")) for p in pins)
    return [SymbolProperty(FIELD, write_roles(roles), hide=True)] if roles else []


@dataclass
class _Drawn:
    layouts: list[SymbolLayout]
    report: BankingReport | None = None
    warnings: list[str] = field(default_factory=list)
    renamed: dict[str, str] = field(default_factory=dict)
    dropped: list[str] = field(default_factory=list)


def _draw(
    pins: list[PinSpec], part_number: str, *,
    units: list[list[str]] | None, auto_units: bool, banking: str, multi_unit: str,
    added: set[str],
) -> _Drawn:
    """Type the pins over the whole part, then pick the layout and run it.

    Raises ``ValueError`` when the pins or ``units`` cannot be laid out.
    """
    plan = plan_units(pins) if units is None and auto_units else None
    pins = _typed(pins, part_number, plan)

    if units is not None:
        partitioned, warnings, dropped = _partition_pins_by_unit(pins, units, added)
        return _Drawn(lay_out_units(partitioned, directed=True), warnings=warnings, dropped=dropped)

    converter = banking == "auto" and is_converter(pins)
    if plan is not None:
        device = lay_out_device(pins, plan, by_role=converter)
        note = (f"auto-detected multi-unit topology: {len(plan.units)} units "
                f"(use auto_units=False to opt out)")
        return _Drawn(device.units, renamed=device.renamed,
                      warnings=[note] if len(plan.units) > 1 else [])

    if converter and multi_unit != "on":
        layout, report = lay_out_by_role(pins)
        return _Drawn([layout], report, _other_pins_warning(report, "role"))

    warnings = []
    if _wants_banked_multi_unit(pins, banking, multi_unit, warnings):
        unit_layouts, report = lay_out_banked_units(pins)
        warnings.append(
            f"banked multi-unit layout: {len(unit_layouts)} units "
            f"({', '.join(u['role'] for u in report.units)}); "
            f"use multi_unit='off' to force a single body")
        return _Drawn(unit_layouts, report, warnings + _other_pins_warning(report, "bank"))
    if banking == "on" or (banking == "auto" and len(pins) >= BANKED_LAYOUT_MIN_PINS):
        layout, report = lay_out_banked(pins)
        return _Drawn([layout], report, warnings + _other_pins_warning(report, "bank"))
    return _Drawn([lay_out(pins, directed=banking == "auto")], warnings=warnings)


def _typed(pins: list[PinSpec], part_number: str, plan: UnitPlan | None) -> list[PinSpec]:
    """Every pin with its KiCad type; see :func:`~silkrein.parts.symbols.layout.with_types`.

    The outputs of a dual op-amp or of two gates may share a name and are still two
    signals. A family that only pulls down is ``open_collector`` whatever the
    pin table's word for "output" was: tying two LM393 outputs is correct.
    """
    outputs = {n for n, role in plan.roles.items() if role == "out"} if plan else set()
    if plan and plan.kind == "logic":
        outputs = {unit[0] for unit in plan.units[:-1]}     # a gate's output comes first
    typed = with_types(pins, separate=outputs)
    if plan and plan.kind == "opamp":
        as_type = {"out": "output", "+": "input", "-": "input", "v+": "power_in", "v-": "power_in"}
        typed = [
            replace(p, electrical_type=as_type[plan.roles[p.number]])
            if p.number in plan.roles and p.electrical_type in ("passive", "bidirectional")
            else p for p in typed]
    if is_open_collector_family(part_number):
        typed = [replace(p, electrical_type="open_collector")
                 if p.electrical_type == "output" else p for p in typed]
    return typed


def _reserved_warning(pins: list[PinSpec]) -> list[str]:
    reserved = [f"{p.number}:{p.name}" for p in pins
                if is_reserved_name(p.name) or normalize_function(p.function) == "reserved"]
    if not reserved:
        return []
    more = "…" if len(reserved) > 8 else ""
    note = (f"{len(reserved)} reserved pin(s) {reserved[:8]}{more}: ERC cannot tell whether one "
            f"is tied wrongly. Connect each as the datasheet says")
    return [note]


def _other_pins_warning(report: BankingReport, kind: str) -> list[str]:
    if not report.other_pins:
        return []
    more = "…" if len(report.other_pins) > 8 else ""
    note = (f"{len(report.other_pins)} pin(s) matched no {kind} rule and landed in the "
            f"visible 'other' bank: {report.other_pins[:8]}{more}")
    return [note]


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
    added: set[str],
) -> tuple[list[list[PinSpec]], list[str], list[str]]:
    """Split ``pin_specs`` into per-unit lists using the ``units`` partition.

    ``units`` is a list of pin-number lists — one inner list per unit. Each
    pin number must appear in exactly one unit. Pins from ``pin_specs``
    that don't appear in any unit get dropped with a warning, except the
    ``added`` ones the caller cannot have known about: those join the last unit.

    Returns ``(partitioned, warnings, dropped)`` where ``partitioned[i]`` is the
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
    partitioned[-1].extend(by_number[n] for n in by_number if n in added - seen)
    uncovered = sorted(set(by_number) - seen - added, key=natural_pin_key)
    if uncovered:
        warnings.append(
            f"{len(uncovered)} pin(s) not assigned to any unit and dropped: "
            f"{uncovered[:5]}{'…' if len(uncovered) > 5 else ''}"
        )
    return partitioned, warnings, uncovered


__all__ = [
    "SymbolBuildResult",
    "build_symbol_from_extraction",
    "infer_ref_prefix",
]

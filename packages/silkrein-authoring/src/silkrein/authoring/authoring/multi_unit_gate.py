"""Pre-emit refusal gate for multi-unit library symbols (SR-968).

A KiCad multi-unit symbol (dual op-amp, quad buffer, dual triode) splits its
pins across ``(unit N)`` sub-symbols, and a placed instance renders only its
declared unit's pins (plus the unit-0 commons). Both schematic engines have a
class of spec they cannot emit correctly, and until SR-968 they emitted a wrong
netlist *silently* (``ok: True``, distinct spec nets bonded in the output):

* **legacy, single spec entry** — the writer places unit 1 only; pins the nets
  reference in OTHER units evaluate at phantom world positions on/around the
  unit-1 body (all units share the lib-local origin), so foreign nets land on
  the rendered body and fuse. The supported form is SR-229's: one spec entry per
  placed unit, every entry declaring an explicit distinct ``"unit"``.

* **sch_gd, gate-shaped extra units** — the pipeline auto-populates
  ``PartSpec.extra_units`` and emits the extra units COINCIDENT with the
  primary (``sch/emit.py``). That is sound for a supply bank (LM358 unit 3:
  pins 4/8 sit at lib coords no gate pin occupies) and is exactly how the
  op-amp/comparator motifs use it. It is UNSOUND when the extra unit's pins
  occupy the same lib coords as an emitted sibling's — every stock multi-gate
  symbol draws its gates as congruent bodies (LM358 gate B's 5/6/7 sit exactly
  on gate A's 1/2/3; ECC83's two triodes coincide the same way) — so the
  coincident instances stack pin tips and KiCad's netlister fuses the nets.
  ``window_comparator``'s docstring records this limitation; this gate turns
  it from tribal knowledge into a structured refusal.

* **sch_gd, SR-229 multi-entry form** — SUPPORTED since SR-1038: ``glue.py``
  expands sibling entries into per-unit placement aliases (``U1#u2``) at
  entry — before parts are keyed by ref — places each used unit as its own
  independent body, and the serializer restores the shared Reference with
  ``(unit N)`` stamped (``real_ref_of``).

The gate runs in ``build_project`` right after spec parse, before any file is
written, and raises :class:`MultiUnitEmissionError` naming every offending
part in one shot (the :class:`~.pcb_writer.UnregisteredFootprintError` shape).
Parts whose symbol cannot be resolved are skipped — an unresolvable symbol
fails later with its own targeted error, and non-strict flows legitimately
carry symbols this box cannot load.
"""
from __future__ import annotations

from silkrein.layout.authoring.pcb.decap_supply import name_supply_pins
from silkrein.layout.authoring.pcb_writer import default_symbol_for
from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog

# Two pin tips within this distance (mm, lib-local) are "the same point" for
# the coincidence test. Stock libs place congruent gate units at IDENTICAL
# coords, so anything well under the 1.27 mm grid works.
_COINCIDE_TOL_MM = 0.05


#: In the detail of a part that is only refused because a ``decouples`` names no pin of it.
_PIN_FIX = "and the build places each unit by itself"


class MultiUnitEmissionError(ValueError):
    """A spec wires units of a multi-unit symbol the chosen engine cannot emit
    without bonding distinct nets. One raise reports every offending part.

    ``parts`` holds ``(ref, lib_id, detail)`` triples; ``refs`` is the sorted
    distinct ref set.
    """

    def __init__(self, parts, *, engine: str) -> None:
        self.parts: list[tuple[str, str, str]] = [
            (str(r), str(lib), str(d)) for r, lib, d in parts]
        self.refs: list[str] = sorted({r for r, _lib, _d in self.parts})
        self.engine = engine
        listed = "; ".join(f"{r} ({lib}): {d}" for r, lib, d in self.parts)
        by_unit = (
            " To fix: place each used unit explicitly — one spec entry per "
            "unit, all sharing the ref, each declaring a distinct 'unit' "
            "(the per-unit form, which both engines place as independent "
            "bodies) — or use single-unit symbols.")
        super().__init__(
            f"multi-unit symbol emission (engine={engine!r}): {listed}. "
            "Emitting these would silently bond distinct nets."
            # that form is refused too while a capacitor names the part alone (#1176)
            + ("" if all(_PIN_FIX in d for _r, _lib, d in self.parts) else by_unit)
        )


def _lib_id_of(part) -> str:
    return part.symbol or default_symbol_for(part.ref, part.footprint)


def _unit_pin_tips(catalog: SymbolCatalog, lib_id: str, unit: int) -> list[tuple]:
    """Lib-local (x, y) connection points of the pins declared IN unit (strict —
    unit-0 commons excluded: they are one shared physical pin, coincident by
    construction across instances and harmless)."""
    tips = []
    for pad in catalog.pin_numbers(lib_id):
        if catalog.pin_unit(lib_id, pad) != unit:
            continue
        pin = catalog._pins[lib_id].get(pad) or {}
        at = pin.get("at")
        if at:
            tips.append((float(at[0]), float(at[1])))
    return tips


def _units_coincide(catalog: SymbolCatalog, lib_id: str, u: int, v: int) -> bool:
    """True when any pin tip of unit ``u`` sits on a pin tip of unit ``v``
    (lib-local coords — coincident placement shares one world transform)."""
    a, b = _unit_pin_tips(catalog, lib_id, u), _unit_pin_tips(catalog, lib_id, v)
    for ax, ay in a:
        for bx, by in b:
            if abs(ax - bx) <= _COINCIDE_TOL_MM and abs(ay - by) <= _COINCIDE_TOL_MM:
                return True
    return False


def _single_entry_offenders(circuit, catalog: SymbolCatalog):
    """Yield ``(ref, lib_id, ref_units, placed, collide)`` for every part listed
    ONCE whose nets wire units sch_gd would emit coincident with congruent pin
    positions. Shared by the refusal gate and the SR-1862 auto-expansion, so the
    two cannot disagree about which entries are unsound.
    """
    by_ref: dict[str, list] = {}
    for p in circuit.parts:
        by_ref.setdefault(p.ref, []).append(p)

    referenced: dict[str, set[str]] = {}
    for net in circuit.nets:
        for node in net.nodes:
            try:
                ref, pad = node[0], str(node[1])
            except (TypeError, IndexError):
                continue
            referenced.setdefault(ref, set()).add(pad)

    for ref, entries in by_ref.items():
        lib_id = _lib_id_of(entries[0])
        try:
            catalog.ensure(lib_id)
            if not catalog.is_multi_unit(lib_id):
                continue
        except Exception:
            continue  # unresolvable here — later stages raise their own error

        placed = {int(getattr(e, "unit", 1) or 1) for e in entries}
        ref_units = set()
        for pad in referenced.get(ref, ()):
            try:
                u = catalog.pin_unit(lib_id, pad)
            except Exception:
                continue
            if u:
                ref_units.add(int(u))

        if len(entries) > 1:
            # SR-229 multi-entry form: BOTH engines now expand sibling entries
            # into per-unit placement aliases (legacy since SR-229; sch_gd since
            # SR-1038 — the expansion runs at glue entry, before parts are keyed
            # by ref), and ``_expand_multi_unit_instances`` validates the unit
            # coverage downstream with its own targeted raise.
            continue

        missing = ref_units - placed
        if not missing:
            continue  # everything wired sits in the placed unit (+ commons)

        # sch_gd: the pipeline auto-emits `missing` COINCIDENT with the
        # primary. Refuse only the geometry that measurably bonds nets:
        # an extra unit whose pins land on an emitted sibling's pins.
        emitted = sorted(placed | missing)
        collide = [
            (u, v)
            for i, u in enumerate(emitted) for v in emitted[i + 1:]
            if _units_coincide(catalog, lib_id, u, v)
        ]
        if collide:
            yield ref, lib_id, ref_units, placed, collide


def bare_decouple_targets(circuit) -> dict[str, dict[str, str]]:
    """``{chip: {cap: "U1.8"}}`` of the ``decouples`` that name a chip and no pin, with the
    supply pin the placer would take (#1011), or ``"U1.<pin>"`` where it finds none.

    #1176: a target with a pin says which unit it means, so a multi-unit part it names is
    placed per unit like any other. A bare one does not, and ``parse_spec`` refuses it on
    that form."""
    named = None
    out: dict[str, dict[str, str]] = {}
    for p in circuit.parts:
        chip, _, pin = str(getattr(p, "decouples", None) or "").partition(".")
        if chip and not pin:
            if named is None:
                named = name_supply_pins(circuit.parts, circuit.nets)
            out.setdefault(chip, {})[p.ref] = named.get(p.ref, f"{chip}.<pin>")
    return out


def _bare_target_detail(ref: str, ref_units, caps: dict[str, str]) -> str:
    said = ", ".join(f"{cap} (write '{to}')" for cap, to in sorted(caps.items()))
    return (f"nets wire units {sorted(ref_units)}, and a part of several units cannot be the "
            f"target of a 'decouples' that names no pin of it, as '{ref}' of {said}. "
            f"Name the supply pin, {_PIN_FIX}")


def bare_target_refusals(circuit, extra_lib_symbols) -> list[tuple[str, str]]:
    """``[(ref, why)]`` of the parts listed once that a schematic build refuses for a bare
    ``decouples`` alone: ``check_spec``'s forecast of it (#1176)."""
    bare = bare_decouple_targets(circuit)
    if not bare:
        return []
    catalog = SymbolCatalog(preloaded=extra_lib_symbols or {})
    return [(ref, _bare_target_detail(ref, ref_units, bare[ref]))
            for ref, _lib, ref_units, _placed, _collide
            in _single_entry_offenders(circuit, catalog) if ref in bare]


def check_multi_unit_emission(circuit, extra_lib_symbols, engine: str) -> None:
    """Raise :class:`MultiUnitEmissionError` for every part the chosen engine
    would emit with a silently-wrong netlist; no-op for every sound spec.

    Sound (unchanged) cases: single-unit symbols; legacy SR-229 multi-entry
    specs (validated downstream by ``_expand_multi_unit_instances``); sch_gd
    specs whose beyond-primary units are supply-bank-shaped (no pin-tip
    coincidence with another emitted unit); unresolvable symbols.
    """
    catalog = SymbolCatalog(preloaded=extra_lib_symbols or {})
    offenders: list[tuple[str, str, str]] = []
    bare = bare_decouple_targets(circuit)
    for ref, lib_id, ref_units, _placed, collide in _single_entry_offenders(circuit, catalog):
        if ref in bare:
            offenders.append((ref, lib_id, _bare_target_detail(ref, ref_units, bare[ref])))
            continue
        offenders.append((ref, lib_id, (
            f"nets wire units {sorted(ref_units)}; sch_gd emits the extra "
            "units coincident with the primary, and units "
            f"{sorted({u for uv in collide for u in uv})} have congruent "
            "pin positions — the stacked pin tips would fuse their nets. "
            "Use one ref per gate (the window_comparator convention), or one "
            "spec entry per used unit (same ref, distinct 'unit' — the "
            "per-unit form, placed as independent bodies)")))

    if offenders:
        raise MultiUnitEmissionError(offenders, engine=engine)


def expand_single_entry_multi_unit(spec, extra_lib_symbols=None):
    """SR-1862 — rewrite a multi-unit part listed ONCE into the SR-229 per-unit form.

    A spec derived from a netlist names a quad op-amp once and wires pins of
    all its units; :func:`check_multi_unit_emission` refuses that entry and its
    message says what to do instead (one entry per unit). This does it: each
    entry the gate WOULD refuse becomes one entry per unit its nets wire (plus
    the unit it declared, when it declared one), all sharing the ref. Net nodes
    are untouched — ``_expand_multi_unit_instances`` already routes each pin to
    the unit that owns it.

    Returns ``(spec, warnings)``. Only refusable entries are rewritten, so a
    spec the gate passes — every sound single-entry form included — comes back
    as the SAME object with no warnings (byte-identical builds). Left alone, to
    hit the gate's own message: a non-dict spec, a spec that does not parse
    (the real parse raises its targeted error), and a part that a ``decouples``
    names without a pin (:func:`bare_decouple_targets`).
    """
    if not isinstance(spec, dict):
        return spec, []
    from silkrein.layout.authoring import pcb_writer
    if extra_lib_symbols is None:
        extra_lib_symbols = spec.get("_lib_symbols")
    try:
        circuit = pcb_writer.parse_spec(spec, strict=False)
    except Exception:
        return spec, []
    catalog = SymbolCatalog(preloaded=extra_lib_symbols or {})
    bare = bare_decouple_targets(circuit)
    units_for: dict[str, list[int]] = {}
    lib_for: dict[str, str] = {}
    for ref, lib_id, ref_units, _placed, _collide in _single_entry_offenders(circuit, catalog):
        if ref in bare:
            continue
        units_for[ref] = sorted(ref_units)
        lib_for[ref] = lib_id
    if not units_for:
        return spec, []

    parts: list = []
    pinned: set[str] = set()
    for entry in spec.get("parts", []):
        ref = str(entry.get("ref")) if isinstance(entry, dict) else None
        if ref not in units_for:
            parts.append(entry)
            continue
        units = list(units_for[ref])
        if entry.get("unit") is not None and int(entry["unit"]) not in units:
            units = sorted([*units, int(entry["unit"])])
        for k, u in enumerate(units):
            clone = {**entry, "unit": u}
            if k:
                # a position names ONE body; the board reads the lowest unit's
                clone.pop("at_mm", None)
                clone.pop("sch_at_mm", None)
            elif entry.get("sch_at_mm") is not None:
                pinned.add(ref)
            parts.append(clone)
        units_for[ref] = units
    warnings = [
        f"multi-unit: {ref} ({lib_for[ref]}) was listed once but its nets wire units "
        f"{units} — expanded to one entry per unit. In 'draw', "
        f"'{ref}.<pin>' means the unit that owns the pin; a unit's body is "
        + ", ".join(f"'{ref}#u{u}'" for u in units) + "."
        + (f" Its sch_at_mm pins unit {units[0]} only; to pin the others, list {ref} once "
           "per unit, each entry with its 'unit' and its own sch_at_mm."
           if ref in pinned else "")
        for ref, units in units_for.items()
    ]
    return {**spec, "parts": parts}, warnings

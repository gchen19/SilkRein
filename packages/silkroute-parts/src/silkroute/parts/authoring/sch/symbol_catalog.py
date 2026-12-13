"""KiCad symbol-library catalog used during schematic emission.

Caches lib_symbol blocks + per-symbol pin position data so we don't
re-parse the same library entries for every part instance. Built once
per ``build_sch`` call and threaded down through the placer + emitters.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from silkroute.parts.authoring.symbol_lib import (
    extends_parent,
    extract_symbol_block,
    flatten_extends,
    parse_body_bbox,
    parse_pin_units,
    parse_pins_from_symbol_block,
    select_body_style,
)


class SymbolCatalog:
    """Caches lib_symbol blocks + per-symbol pin position data.

    Built per-``build_sch`` call. Avoids re-parsing the same library entries
    for multiple part instances.

    ``preloaded`` maps ``lib_id → block_text`` for symbols that should be used
    verbatim instead of looked up from a stock library file. The round-trip
    extractor pulls the inlined ``(lib_symbols …)`` section out of the source
    sheet and passes it here, so project-local libraries (SnapEDA /
    UltraLibrarian generated symbols) resolve without requiring a lookup
    path.
    """
    def __init__(
        self,
        stock_library_root: Optional[Path | str] = None,
        preloaded: Optional[dict[str, str]] = None,
    ):
        self._stock_root = stock_library_root
        self._blocks: dict[str, str] = {}
        self._pins: dict[str, dict[str, dict]] = {}  # lib_id → {pad_num: {...}}
        self._pin_units: dict[str, dict[str, int]] = {}  # lib_id → {pad_num: unit}
        self._bboxes: dict[str, tuple[float, float, float, float]] = {}
        self._preloaded = preloaded or {}

    def ensure(self, lib_id: str) -> None:
        if lib_id in self._blocks:
            return
        if lib_id in self._preloaded:
            block = self._preloaded[lib_id]
        else:
            block = extract_symbol_block(lib_id, stock_library_root=self._stock_root)
        # Derived symbols (KiCad ``(extends "Parent")`` — LM358 extends LM2904) carry
        # no body/pins of their own; they inherit the parent's. KiCad does NOT
        # reliably resolve an ``(extends …)`` carried in a sheet's embedded
        # ``(lib_symbols)`` (a placed instance renders with no pins → nothing
        # connects), so we FLATTEN: materialise the parent's drawing/pins under the
        # child's name into a standalone block. The flattened block is what gets
        # embedded; the parent itself is never separately added to ``(lib_symbols)``.
        parent = extends_parent(block)
        if parent and not parse_pins_from_symbol_block(block):
            parent_lib = (f"{lib_id.split(':', 1)[0]}:{parent}"
                          if ":" in lib_id else parent)
            parent_block = (self._preloaded.get(parent_lib)
                            or extract_symbol_block(parent_lib,
                                                    stock_library_root=self._stock_root))
            block = flatten_extends(block, parent_block, lib_id, parent)
        self._blocks[lib_id] = block
        # SR-1785: geometry comes from the body style an instance renders. We never
        # emit a ``(body_style …)``, so every instance is style 1; a De Morgan
        # symbol's style-2 sub-symbols repeat the pin numbers at other positions
        # and would overwrite style 1's. The embedded block stays whole.
        drawn = select_body_style(block)
        pin_list = parse_pins_from_symbol_block(drawn)
        self._pins[lib_id] = {p["number"]: p for p in pin_list}
        self._pin_units[lib_id] = parse_pin_units(drawn)
        self._bboxes[lib_id] = parse_body_bbox(drawn)

    def pin_local(self, lib_id: str, pad_num: str) -> tuple[float, float]:
        """Local (x, y) coord of the pin's connection point (tip)."""
        self.ensure(lib_id)
        pin = self._pins[lib_id].get(pad_num)
        if pin is None:
            raise ValueError(
                f"pin {pad_num!r} not found on {lib_id!r} "
                f"(available: {sorted(self._pins[lib_id])})"
            )
        x, y, _rot = pin["at"]
        return (x, y)

    def pin_lib_rot(self, lib_id: str, pad_num: str) -> float:
        """Pin's KiCad library rotation in degrees.

        KiCad's pin ``(at x y rot)`` convention: ``rot`` is the angle
        the pin POINTS — i.e., the direction of the pin LINE from tip
        toward the body interior. So ``rot=0`` means the pin line
        extends in lib +X from the tip (the body is to the +X of the
        tip), making this an OUT-OF-LEFT-EDGE pin.

        Returned exactly as declared in the lib_symbol; callers
        compose with the part's rotation to get the world-coord
        inward direction. Returns ``0.0`` for unknown pads so callers
        don't crash on a catalog miss.
        """
        self.ensure(lib_id)
        pin = self._pins[lib_id].get(pad_num)
        if pin is None:
            return 0.0
        _x, _y, rot = pin["at"]
        return float(rot)

    def pin_numbers(self, lib_id: str, unit: Optional[int] = None) -> list[str]:
        """Pad numbers declared on ``lib_id`` in declaration order.

        ``unit=None`` (default) returns ALL pads — the back-compatible whole-symbol
        view every existing caller relies on. ``unit=N`` returns only the pads KiCad
        renders for a placed ``(unit N)`` instance: the pads in unit ``N`` plus the
        unit-0 (common-to-all-units) pads. For a single-unit symbol every pad is in
        unit 1 (or 0), so ``unit=1`` is identical to ``None`` — multi-unit parts
        (op-amps, etc.) are the only case where the filter changes the result."""
        self.ensure(lib_id)
        # SR-1637: a HIDDEN no_connect pin is not drawn and cannot be wired, so it
        # is not a pad the emitter should mark, keep out of, or count. Scoped to
        # the synthesised library for now: stock symbols carry the same shape
        # (Reference_Voltage:ADR420ARMZ hides NC pins 1/3/7/8) and dropping
        # theirs moves series_vref's golden — a phantom-marker fix worth its own
        # adjudicated regen, not a side effect of an opt-in lever.
        if lib_id.startswith("kicad_mcp_synth:"):
            all_pads = [p for p, d in self._pins[lib_id].items()
                        if not (d.get("hide") and d.get("type") == "no_connect")]
        else:
            all_pads = list(self._pins[lib_id].keys())
        if unit is None:
            return all_pads
        units = self._pin_units[lib_id]
        return [p for p in all_pads if units.get(p, 1) in (0, unit)]

    def is_multi_unit(self, lib_id: str) -> bool:
        """True when the symbol splits pins across KiCad units (SR-229).

        Any pin declared in unit ≥ 2 makes the symbol multi-unit; a
        single-unit symbol keeps every pin in unit 0/1, so this stays
        ``False`` for every stock passive / connector / one-body IC.
        """
        self.ensure(lib_id)
        return any(u > 1 for u in self._pin_units[lib_id].values())

    def pin_unit(self, lib_id: str, pad_num: str) -> int:
        """KiCad unit number the pad belongs to (1 for single-unit symbols)."""
        self.ensure(lib_id)
        return self._pin_units[lib_id].get(pad_num, 1)

    def pin_name(self, lib_id: str, pad_num: str) -> str:
        """Rendered pin-name string for ``pad_num`` on ``lib_id``.

        Returns the string KiCad draws inside the body just inward
        of the pin tip ("VBAT", "PB6", "SPI_CS", etc.), or an empty
        string if the symbol leaves the name blank. Used to size
        per-pin text bboxes accurately so the resolver knows how
        much space the rendered pin name actually occupies.
        """
        self.ensure(lib_id)
        pin = self._pins[lib_id].get(pad_num)
        if pin is None:
            return ""
        return pin.get("name", "") or ""

    def pin_type(self, lib_id: str, pad_num: str) -> str:
        """KiCad electrical type for ``pad_num`` on ``lib_id``.

        One of ``input``/``output``/``bidirectional``/``passive``/
        ``power_in``/``power_out``/``tri_state``/``unspecified``/
        ``open_collector``/``open_emitter``/``no_connect``/``free`` (the token
        after ``(pin`` in the lib_symbol). Returns ``"passive"`` for an unknown
        pad so callers default to the most conservative (no-direction) intent —
        a generic connector symbol declares every pin ``passive``, so port
        direction must fall back to geometry there (see ``port_label``)."""
        self.ensure(lib_id)
        pin = self._pins[lib_id].get(pad_num)
        if pin is None:
            return "passive"
        return pin.get("type", "passive") or "passive"

    def body_bbox(self, lib_id: str) -> tuple[float, float, float, float]:
        """Library-local body bbox ``(min_x, min_y, max_x, max_y)`` (Y-up)."""
        self.ensure(lib_id)
        return self._bboxes[lib_id]

    def block(self, lib_id: str) -> str:
        self.ensure(lib_id)
        return self._blocks[lib_id]

    def all_blocks(self) -> list[str]:
        # Sorted by lib_id for deterministic output
        return [self._blocks[k] for k in sorted(self._blocks)]

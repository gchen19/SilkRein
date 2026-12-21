"""Extract a sch_gd JSON spec from a routed/placed ``.kicad_pcb`` (epic SR-188 / SR-190).

Eval tooling — NOT a product emitter. It reverses the usual ``spec -> bundle``
flow so that any real board (with a placement + a netlist) becomes a held-out
schematic spec the motif-solver has never seen. The point is generalization
testing: the current sch_gd corpus is entirely hand-authored fixtures of <=30
parts; this lets us feed the solver 90- and 160-part boards it did not grow up
on.

What it produces is the same dict ``parse_spec`` / ``run_on_spec`` /
``build_project`` already consume:

    {"_comment", "_lib_symbols", "board", "parts", "nets"}

Design decisions (see ``design/`` notes / MEMORY for context):

* **Pad numbers are remapped to sequential 1..N per part.** A real board pad
  can be ``"A7"`` (PGA/BGA), ``"P"``, or ``""`` (a mechanical/thermal land).
  The stock ``Connector_Generic:Conn_01xNN`` placeholder only has numeric pins
  ``1..N``, so every distinct pad-number STRING on a footprint is mapped to a
  stable integer and *both* the part's pin count and every net node are
  rewritten through that map. Connectivity (the net partition) is preserved
  exactly; only the pin labels change. Pads that share a number (a split
  thermal EP) collapse to one pin.

* **Part type is inferred from the ref prefix + pad count.** A 2-pad ``R*`` ->
  ``Device:R``, ``C*`` -> ``Device:C``, etc. (mirrors
  ``pcb_writer.default_symbol_for``). Everything else — ICs, connectors,
  multi-pad networks — is a "black box".

* **Unknown ICs become the accepted placeholder.** With no ``(pinfunction ...)``
  metadata a black box maps to ``Connector_Generic:Conn_01xNN`` — exactly the
  ``circuit_to_spec.map_ic_footprint`` fallback ("accept placeholder rendering").

* **Pin NAMES are captured when the board carries them.** KiCad-7+ pads may
  carry ``(pinfunction "VIN")``. When a black box has any, we synthesize a
  custom ``_lib_symbols`` entry (a 2-column IC body, real pin names + sequential
  numbers — the ``four_sided_chip`` fixture pattern) so pin-name legibility is
  actually exercised. Without pinfunction the part is placement-only fidelity.

The board reader is KRT's ``kicad_parser`` (already parses footprints/pads/nets
including ``pinfunction``); we do not re-implement PCB parsing.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from silkroute.core import sexpr

# --- part-type inference ----------------------------------------------------

# ref prefix -> stock 2-pin Device symbol. Applied ONLY when the part has
# exactly two distinct electrical pads (mirrors pcb_writer.default_symbol_for's
# passive branch, extended with the common discrete prefixes seen on real
# boards). A prefix here with != 2 pads (e.g. a resistor NETWORK ``RN`` or a
# 4-pad crystal) falls through to the black-box branch.
_PASSIVE_2PIN: dict[str, str] = {
    "R": "Device:R",
    "C": "Device:C",
    "L": "Device:L",
    "D": "Device:D",
    "LED": "Device:LED",
    "FB": "Device:L",     # ferrite bead — modeled as a 2-pin inductor
    "Y": "Device:Crystal",
    "X": "Device:Crystal",
}


# Largest ``Connector_Generic:Conn_01xNN`` in KiCad 10's stock library. A part
# with MORE distinct pads than this has no stock placeholder, so it is
# synthesized (like the pinfunction path, but with pad numbers as pin names).
_STOCK_CONN_MAX = 60


def _ref_prefix(ref: str) -> str:
    """Leading alphabetic run of a reference (``R12`` -> ``R``, ``JP3`` -> ``JP``,
    ``BUS1`` -> ``BUS``)."""
    m = re.match(r"^([A-Za-z_]+)", ref or "")
    return m.group(1) if m else ""


def _sanitize(token: str) -> str:
    """A lib_id-safe token (no spaces/quotes/parens/colons)."""
    return re.sub(r"[^A-Za-z0-9_.+-]", "_", token or "") or "X"


# --- pad remapping ----------------------------------------------------------


def _distinct_pads(fp) -> list[str]:
    """Distinct pad-number strings on a footprint, in first-appearance order.

    Pads sharing a number (a split thermal EP, a bridged pin) collapse to one
    entry — they are one electrical pin. Empty ``""`` pads (mechanical /
    mounting lands) collapse to a single entry too.
    """
    seen: dict[str, None] = {}
    for pad in fp.pads:
        seen.setdefault(pad.pad_number, None)
    return list(seen.keys())


def _pinfunctions(fp) -> dict[str, str]:
    """pad-number -> pin name from ``(pinfunction ...)``, first non-empty wins."""
    out: dict[str, str] = {}
    for pad in fp.pads:
        if pad.pinfunction and pad.pad_number not in out:
            out[pad.pad_number] = pad.pinfunction
    return out


# --- custom-symbol synthesis (full fidelity: real pin names) ----------------


def _synth_ic_symbol(lib_id: str, ref_prefix: str,
                     pins: list[tuple[int, str]]) -> str:
    """A minimal but valid KiCad symbol s-expr for a black-box IC with real pin
    names. Two-column layout (a plain IC rectangle): the first half of the pins
    run down the left edge (pointing in), the rest down the right edge. Pin
    electrical type is ``passive`` so ERC never complains about pin direction —
    the same trick the generic connector placeholder uses. Mirrors the
    ``four_sided_chip`` fixture's ``_lib_symbols`` shape so the emitter splices
    it byte-for-byte the way it does a hand-authored one.
    """
    n = len(pins)
    rows = (n + 1) // 2
    pitch = 2.54
    half_h = max(7.62, rows * pitch / 2 + pitch)
    body_x = 7.62
    reach = 2.54  # pin length
    conn = body_x + reach  # connection point x, just outside the body

    def _pin(px: float, py: float, angle: int, name: str, number: int) -> str:
        name = name or f"Pin_{number}"
        return (
            f'\t\t\t(pin passive line\n'
            f'\t\t\t\t(at {px} {py:.2f} {angle})\n'
            f'\t\t\t\t(length {reach})\n'
            f'\t\t\t\t(name "{sexpr.escape(name)}"\n'
            f'\t\t\t\t\t(effects (font (size 1.27 1.27)))\n'
            f'\t\t\t\t)\n'
            f'\t\t\t\t(number "{sexpr.escape(number)}"\n'
            f'\t\t\t\t\t(effects (font (size 1.27 1.27)))\n'
            f'\t\t\t\t)\n'
            f'\t\t\t)\n'
        )

    left = pins[:rows]
    right = pins[rows:]
    y_top = (rows - 1) * pitch / 2
    pin_blocks: list[str] = []
    for i, (num, name) in enumerate(left):
        y = y_top - i * pitch
        pin_blocks.append(_pin(-conn, y, 0, name, num))     # points right (into body)
    for i, (num, name) in enumerate(right):
        y = y_top - i * pitch
        pin_blocks.append(_pin(conn, y, 180, name, num))    # points left (into body)

    body = lib_id.split(":", 1)[-1]
    return (
        f'\t(symbol "{lib_id}"\n'
        f'\t\t(pin_names\n'
        f'\t\t\t(offset 1.016)\n'
        f'\t\t)\n'
        f'\t\t(exclude_from_sim no)\n'
        f'\t\t(in_bom yes)\n'
        f'\t\t(on_board yes)\n'
        f'\t\t(property "Reference" "{ref_prefix or "U"}"\n'
        f'\t\t\t(at 0 {half_h + 1.27:.2f} 0)\n'
        f'\t\t\t(effects (font (size 1.27 1.27)))\n'
        f'\t\t)\n'
        f'\t\t(property "Value" "{sexpr.escape(body)}"\n'
        f'\t\t\t(at 0 {-(half_h + 1.27):.2f} 0)\n'
        f'\t\t\t(effects (font (size 1.27 1.27)))\n'
        f'\t\t)\n'
        f'\t\t(property "Footprint" ""\n'
        f'\t\t\t(at 0 0 0)\n'
        f'\t\t\t(effects (font (size 1.27 1.27)) (hide yes))\n'
        f'\t\t)\n'
        f'\t\t(property "Datasheet" ""\n'
        f'\t\t\t(at 0 0 0)\n'
        f'\t\t\t(effects (font (size 1.27 1.27)) (hide yes))\n'
        f'\t\t)\n'
        f'\t\t(symbol "{body}_0_1"\n'
        f'\t\t\t(rectangle\n'
        f'\t\t\t\t(start {-body_x} {half_h:.2f})\n'
        f'\t\t\t\t(end {body_x} {-half_h:.2f})\n'
        f'\t\t\t\t(stroke (width 0.254) (type default))\n'
        f'\t\t\t\t(fill (type background))\n'
        f'\t\t\t)\n'
        f'\t\t)\n'
        f'\t\t(symbol "{body}_1_1"\n'
        + "".join(pin_blocks)
        + '\t\t)\n'
        '\t)'
    )


def _load_kicad_parser():
    """Return KRT's ``parse_kicad_pcb``, whichever layout the checkout has.

    SR-1549: KRT 0.22 (SR-1450) moved ``kicad_parser.py`` from the checkout root
    into ``py_router/``; hard-coding the root put nothing importable on
    ``sys.path`` and every ``kit`` extraction died with ModuleNotFoundError,
    on main and on the CI runner alike. Resolve the checkout the way the
    routing backend does (``KICAD_ROUTING_TOOLS_DIR`` override, else the
    pinned submodule) and the module the way it resolves scripts (flat or
    ``py_router`` / ``py_tools`` / ``py_placer``), and fail with a message
    that names what is missing instead of a bare import error.
    """
    import sys

    from silkroute.route.autorouter.routability import (
        _find_krt_dir,
        _resolve_script,
    )

    krt_dir = _find_krt_dir()
    module = _resolve_script(krt_dir, "kicad_parser.py")
    if module is None:
        msg = (
            "pcb_to_spec needs KRT's kicad_parser.py and could not find it "
            f"(KRT checkout: {krt_dir!s}). Run `git submodule update --init "
            "references/KiCadRoutingTools` or point KICAD_ROUTING_TOOLS_DIR at "
            "a KRT checkout."
        )
        raise RuntimeError(msg)
    module_dir = str(module.parent)
    if module_dir not in sys.path:
        sys.path.insert(0, module_dir)
    from kicad_parser import parse_kicad_pcb

    return parse_kicad_pcb


# --- top-level extraction ---------------------------------------------------


def extract_spec(pcb_path: str | Path, *, comment: Optional[str] = None) -> dict:
    """Parse a ``.kicad_pcb`` and return a sch_gd spec dict.

    Deterministic: parts in the board's footprint order, nets sorted by name,
    pin numbers remapped 1..N per part. Feed the result straight to
    ``parse_spec(..., strict=False)`` / ``run_on_spec`` / ``build_project``.
    """
    pcb = _load_kicad_parser()(str(pcb_path))

    parts: list[dict] = []
    lib_symbols: dict[str, str] = {}
    # per-ref pad-number(str) -> pin-number(int) remap, for net rewriting.
    pin_map: dict[str, dict[str, int]] = {}
    has_pinfunc_total = 0

    for ref, fp in pcb.footprints.items():
        pads = _distinct_pads(fp)
        pin_map[ref] = {pn: i + 1 for i, pn in enumerate(pads)}
        n = len(pads)
        prefix = _ref_prefix(ref)
        value = fp.value or ref
        footprint = fp.footprint_name.split(":", 1)[-1] or fp.footprint_name

        pinfuncs = _pinfunctions(fp)
        has_pinfunc_total += len(pinfuncs)

        passive_sym = _PASSIVE_2PIN.get(prefix)
        size = max(n, 1)
        if passive_sym is not None and n == 2:
            symbol = passive_sym
        elif pinfuncs or size > _STOCK_CONN_MAX:
            # Full fidelity (real pin names), OR a pin count with no stock
            # generic connector (> Conn_01x60): synthesize a symbol. Pin names
            # are the board's pinfunction where present, else the original pad
            # number (informative), else a generic Pin_N.
            lib_id = f"{_sanitize(ref)}_SYM:{_sanitize(value)}_{ref}"
            named = [(pin_map[ref][pn],
                      pinfuncs.get(pn) or (pn if pn else f"Pin_{pin_map[ref][pn]}"))
                     for pn in pads]
            lib_symbols[lib_id] = _synth_ic_symbol(lib_id, prefix, named)
            symbol = lib_id
        else:
            # Accepted placeholder: pin-count-matched generic connector. Clamp
            # to >=1 — a graphic-only footprint (fiducial / logo / mounting) has
            # zero pads, and Conn_01x00 is not a real stock symbol.
            symbol = f"Connector_Generic:Conn_01x{size:02d}"

        parts.append({
            "ref": ref,
            "value": value,
            "symbol": symbol,
            "footprint": footprint,
        })

    # Nets: one per named net, nodes remapped to sequential pin numbers. Skip
    # the reserved no-net "" (KiCad's unconnected id) — hand specs list only
    # named nets. Dedupe nodes (split EP sub-pads collapse to one pin).
    nets: list[dict] = []
    for net in sorted((nt for nt in pcb.nets.values() if nt.name),
                      key=lambda nt: nt.name):
        seen: set[tuple[str, int]] = set()
        nodes: list[list] = []
        for pad in net.pads:
            ref = pad.component_ref
            pm = pin_map.get(ref)
            if pm is None:
                continue
            pin = pm.get(pad.pad_number)
            if pin is None:
                continue
            key = (ref, pin)
            if key in seen:
                continue
            seen.add(key)
            nodes.append([ref, str(pin)])
        if nodes:
            nets.append({"name": net.name, "nodes": nodes})

    layers = len(pcb.board_info.copper_layers) or 2
    spec: dict = {
        "_comment": comment or (
            f"Extracted from {Path(pcb_path).name} via pcb_to_spec "
            f"(held-out generalization corpus). "
            f"{len(parts)} parts, {len(nets)} named nets, "
            f"{has_pinfunc_total} pinfunction pins "
            f"({'full/partial' if has_pinfunc_total else 'placement-only'} fidelity)."),
        "_lib_symbols": lib_symbols,
        "board": {"layers": layers},
        "parts": parts,
        "nets": nets,
    }
    return spec


def extraction_stats(spec: dict) -> dict:
    """Summary counts for provenance / regression assertions."""
    pinfunc = 0
    m = re.search(r"(\d+) pinfunction pins", spec.get("_comment", ""))
    if m:
        pinfunc = int(m.group(1))
    return {
        "parts": len(spec.get("parts", [])),
        "nets": len(spec.get("nets", [])),
        "custom_symbols": len(spec.get("_lib_symbols", {}) or {}),
        "pinfunction_pins": pinfunc,
        "fidelity": "full" if pinfunc else "placement-only",
        "layers": (spec.get("board") or {}).get("layers"),
    }


__all__ = ["extract_spec", "extraction_stats"]

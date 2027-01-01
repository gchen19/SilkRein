"""Build connector footprints + matching symbols in one call.

The connector counterpart to ``kicad_mcp.extraction.generate_part`` — no
PDF / datasheet / LLM involved. The agent says "I need a 4-pin JST PH"
and gets ``.kicad_mod`` + ``.kicad_sym`` directly. Same on-disk output
shape as ``generate_part``: a ``.pretty`` folder for the footprint and
a ``.kicad_sym`` library file.

Connector symbols differ from IC symbols in two ways:
  1. ``J`` ref prefix, not ``U`` / ``Q`` / etc.
  2. All pins go on one side (right side by KiCad convention) — connectors
     have no concept of "power top / ground bottom"; they're just a bank
     of contacts in a fixed numerical order.

A symbol pin carries its pad's number, and its signal name where the family
fixes one (USB-C).
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from silkrein.core.unrun_check import TOOL_FAILURES, mark
from silkrein.parts.connectors.generators import (
    ffc_fpc,
    jst,
    pin_header,
    pin_header_smt,
    screw_terminal,
    usb_c_16p_pin_signals,
    usb_c_24p_pin_signals,
    usb_c_receptacle_usb2_16p,
    usb_c_receptacle_usb3_24p,
)
from silkrein.parts.connectors.jst_series import jst_land_warnings, xh_refusal
from silkrein.parts.footprints import check_kicad_mod, run_drc, save_current_format
from silkrein.parts.footprints.owned import write_generated
from silkrein.parts.footprints.parse import parse_kicad_mod
from silkrein.parts.symbols import (
    LaidOutPin,
    Symbol,
    SymbolLayout,
    default_properties,
    render_library,
)
from silkrein.parts.symbols.layout import PIN_LENGTH, PIN_SPACING

# Supported connector families. Each entry maps a public family name to
# (generator function, default kwargs). The orchestrator merges these
# defaults with the caller's overrides before invoking the generator.
_FAMILY_DISPATCH: dict[str, tuple[Any, dict[str, Any]]] = {
    "PIN_HEADER": (pin_header, {}),
    "PIN_HEADER_SMT": (pin_header_smt, {}),
    "JST_PH": (jst, {"series": "PH"}),
    "JST_SH": (jst, {"series": "SH"}),
    "JST_GH": (jst, {"series": "GH"}),
    "JST_ZH": (jst, {"series": "ZH"}),
    "SCREW_TERMINAL": (screw_terminal, {}),
    # FFC / FPC ribbon connectors — pincount + pitch_mm required from caller.
    "FFC": (ffc_fpc, {}),
    "FPC": (ffc_fpc, {}),     # FPC and FFC use identical PCB footprints
    # USB-C 16P USB 2.0-only receptacle (GCT USB4105 / equivalent). Pincount
    # is fixed at 16 — orchestrator validates this on the way in.
    "USB_C_16P": (usb_c_receptacle_usb2_16p, {}),
    # USB-C 24P full USB 3.x / SuperSpeed receptacle (JAE DX07S024WJ1R350 /
    # equivalent). Pincount is fixed at 24 — orchestrator validates on the way
    # in. Ask for the SuperSpeed variant with family "USB_C_24P", pincount=24.
    "USB_C_24P": (usb_c_receptacle_usb3_24p, {}),
}

# Families whose contacts have fixed signals: the pad number -> signal map that
# names the symbol's pins. Any other family's pins are named by number.
_FAMILY_SIGNALS: dict[str, Callable[[], dict[str, str]]] = {
    "USB_C_16P": usb_c_16p_pin_signals,
    "USB_C_24P": usb_c_24p_pin_signals,
}


@dataclass
class ConnectorBuildResult:
    """Outcome of :func:`generate_connector` — paths + diagnostics."""
    ok: bool
    family: str
    pincount: int = 0
    kicad_mod_path: Optional[Path] = None
    kicad_sym_path: Optional[Path] = None
    symbol_name: Optional[str] = None
    warnings: list[str] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "family": self.family,
            "pincount": self.pincount,
            "kicad_mod_path": str(self.kicad_mod_path) if self.kicad_mod_path else None,
            "kicad_sym_path": str(self.kicad_sym_path) if self.kicad_sym_path else None,
            "symbol_name": self.symbol_name,
            "warnings": list(self.warnings),
            "error": self.error,
        }


def supported_families() -> list[str]:
    """Return the connector family names :func:`generate_connector` accepts."""
    return sorted(_FAMILY_DISPATCH)


def _natural_key(number: str) -> list[tuple[bool, int, str]]:
    """Sort ``1, 2, 10`` and ``A1, A2, A10, B1, SH`` in that order."""
    return [(not tok.isdigit(), int(tok) if tok.isdigit() else 0, tok)
            for tok in re.findall(r"\d+|\D+", number)]


def _pad_numbers(mod_path: Path) -> list[str]:
    """The footprint's distinct pad numbers in natural order. Unnumbered pads
    (FFC tabs, NPTH pegs) are mechanical; pads that share a number (a
    receptacle's ``SH`` legs, a JST header's ``MP`` tabs) are one pin."""
    numbers = {p.number for p in parse_kicad_mod(mod_path).pads if p.number}
    return sorted(numbers, key=_natural_key)


def _connector_symbol_layout(
    numbers: list[str], names: dict[str, str] | None = None,
) -> SymbolLayout:
    """Lay out a connector symbol: one pin per entry of ``numbers`` on the LEFT
    side, body sized to fit. Connectors don't follow the IC "power top, ground
    bottom" convention — every pin is just a contact, in the given order.

    A pin is named by ``names``, or by its own number when that has no entry.

    Left-side pin tips at x = -body_half - PIN_LENGTH; first pin at top, last
    at bottom (descending Y). Wire connection happens to the LEFT, matching
    "external cable enters from the side" mental model.
    """
    pincount = len(numbers)
    if pincount < 1:
        raise ValueError(f"connector symbol needs ≥1 pin, got {pincount}")
    names = names or {}

    # Body: enough vertical room for all pins, narrow horizontal so the
    # pin names sit comfortably to the right of the labels.
    body_half_h = max((pincount + 1) * PIN_SPACING / 2, PIN_SPACING)
    body_half_w = max(2 * PIN_SPACING, PIN_SPACING * 2)

    pins: list[LaidOutPin] = []
    for i, number in enumerate(numbers):
        y = (pincount - 1) / 2 * PIN_SPACING - i * PIN_SPACING
        pins.append(LaidOutPin(
            number=number,
            name=names.get(number, number),
            electrical_type="passive",
            side="L",
            x=-body_half_w - PIN_LENGTH,
            y=y,
            angle=0,
        ))
    return SymbolLayout(
        pins=pins, body_half_width=body_half_w, body_half_height=body_half_h,
    )


def _land_warnings(gen_fn: Callable[..., Any], kwargs: dict[str, Any]) -> list[str]:
    if gen_fn is not jst:
        return []
    return jst_land_warnings(kwargs["series"], kwargs["pincount"], kwargs)


def _validation_warnings(mod_path: Path, *, run_kicad_drc: bool) -> list[str]:
    """The bbox pad-overlap validator and (optionally) kicad-cli DRC on a
    freshly written connector footprint, as warnings. Neither ever fails the
    build; a check that is itself broken says so (SR-3371, the twin of
    ``generate.py``'s validators from SR-3354)."""
    warnings: list[str] = []
    try:
        warnings += [f"pad overlap (bbox): {ov.short_str()}"
                     for ov in check_kicad_mod(mod_path)]
    except Exception as exc:
        warnings.append(f"bbox validator failed: {exc}")
        warnings += mark({}, exc, expected=(OSError, ValueError),
                         what="connector pad-overlap validator")
    if run_kicad_drc:
        try:
            drc = run_drc(mod_path)
            if not drc.checked:
                warnings.append(f"kicad-cli pcb drc did not check this footprint: {drc.error}")
            warnings += [f"kicad-cli pcb drc [{v.kind}]: {v.description}"
                         for v in drc.hard_violations()]
        except FileNotFoundError:
            pass  # kicad-cli unavailable; degrade silently
        except Exception as exc:
            warnings.append(f"DRC wrapper failed: {exc}")
            warnings += mark({}, exc, expected=(*TOOL_FAILURES, ValueError),
                             what="connector footprint DRC")
    return warnings


def generate_connector(
    family: str,
    pincount: int,
    *,
    out_dir: Optional[Path | str] = None,
    name: Optional[str] = None,
    run_kicad_drc: bool = True,
    footprint_lib_namespace: str = "kicad_mcp_connectors",
    **family_kwargs: Any,
) -> ConnectorBuildResult:
    """One-call connector generation: footprint + symbol.

    ``family`` selects which generator to invoke (see :func:`supported_families`).
    ``pincount`` is the signal-pin count (excludes mount tabs). ``**family_kwargs``
    are forwarded to the underlying generator — pass ``pitch_mm``, ``pad_diameter_mm``,
    etc. to override the parametric defaults.

    Returns :class:`ConnectorBuildResult` with paths to both emitted files. A file
    of that name that is not ours to replace is kept, and the result is beside it
    (:mod:`..footprints.owned`).
    Symbol uses ``J`` reference prefix and lays out all pins on the left
    side of the body — the connector convention, not the IC one.
    """
    family = family.upper()
    if family not in _FAMILY_DISPATCH:
        unknown = (f"unknown connector family {family!r}; supported: "
                   f"{', '.join(supported_families())}")
        return ConnectorBuildResult(
            ok=False, family=family,
            error=xh_refusal(pincount) if family == "JST_XH" else unknown,
        )

    gen_fn, default_kwargs = _FAMILY_DISPATCH[family]
    merged_kwargs = {**default_kwargs, **family_kwargs}

    # Derive a default footprint/symbol name from family + pincount.
    fp_name = name or f"{family}_{pincount}"
    merged_kwargs["name"] = fp_name

    # JST generator wants pincount=; pin_header / screw_terminal take cols
    # / pincount differently. Map per-family.
    if family in {"JST_PH", "JST_SH", "JST_GH", "JST_ZH"}:
        merged_kwargs.setdefault("pincount", pincount)
    elif family in {"PIN_HEADER", "PIN_HEADER_SMT"}:
        merged_kwargs.setdefault("cols", pincount)
    elif family == "SCREW_TERMINAL":
        merged_kwargs.setdefault("pincount", pincount)
    elif family in {"FFC", "FPC"}:
        merged_kwargs.setdefault("pincount", pincount)
        if "pitch_mm" not in merged_kwargs:
            return ConnectorBuildResult(
                ok=False, family=family, pincount=pincount,
                error=f"{family} requires pitch_mm — pass pitch_mm=0.5/0.8/1.0/1.25",
            )
    elif family == "USB_C_16P":
        if pincount != 16:
            return ConnectorBuildResult(
                ok=False, family=family, pincount=pincount,
                error=(
                    f"USB_C_16P has 16 SMD signal pins by spec; "
                    f"got pincount={pincount}. Pass pincount=16 explicitly. "
                    f"For the full SuperSpeed pinout use USB_C_24P."
                ),
            )
        # generator takes no pincount arg; we already validated above.
    elif family == "USB_C_24P":
        if pincount != 24:
            return ConnectorBuildResult(
                ok=False, family=family, pincount=pincount,
                error=(
                    f"USB_C_24P has 24 SMD signal pins by spec; "
                    f"got pincount={pincount}. Pass pincount=24 explicitly. "
                    f"For USB 2.0-only (16-pin) use USB_C_16P."
                ),
            )
        # generator takes no pincount arg; we already validated above.

    out_root = Path(out_dir) if out_dir else Path.cwd() / footprint_lib_namespace / fp_name
    out_root.mkdir(parents=True, exist_ok=True)

    # --- footprint --------------------------------------------------------
    try:
        fp = gen_fn(**merged_kwargs)
    except (ValueError, TypeError) as exc:
        return ConnectorBuildResult(
            ok=False, family=family, pincount=pincount,
            error=f"generator failed: {exc}",
        )

    pretty = out_root / f"{fp_name}.pretty"
    part = f"{family} {pincount}-pin"
    mod_path, warnings = save_current_format(fp, pretty, filename=fp_name, part=part)

    result = ConnectorBuildResult(
        ok=True, family=family, pincount=pincount,
        kicad_mod_path=mod_path,
        warnings=[*warnings, *_land_warnings(gen_fn, merged_kwargs)],
    )

    # --- post-build validation -------------------------------------------
    result.warnings += _validation_warnings(mod_path, run_kicad_drc=run_kicad_drc)

    # --- matching symbol -------------------------------------------------
    # Numbered from the footprint just written, so every pin has its pad: a
    # 2-row header's 2N contacts, a receptacle's A1..B12 + SH (SR-3052).
    signals = _FAMILY_SIGNALS.get(family)
    layout = _connector_symbol_layout(
        _pad_numbers(mod_path), signals() if signals else None)
    props = default_properties(
        name=fp_name, ref_prefix="J",
        body_half_height=layout.body_half_height,
        footprint_lib_name=f"{footprint_lib_namespace}:{mod_path.stem}",
        description=f"{family} {pincount}-pin connector",
    )
    sym = Symbol(name=fp_name, layout=layout, properties=props)
    result.kicad_sym_path = write_generated(
        out_root / f"{fp_name}.kicad_sym", render_library([sym]).encode("utf-8"),
        part=part, notes=result.warnings)
    result.symbol_name = fp_name

    return result


__all__ = [
    "ConnectorBuildResult",
    "generate_connector",
    "supported_families",
]

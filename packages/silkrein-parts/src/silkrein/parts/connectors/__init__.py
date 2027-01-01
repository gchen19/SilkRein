"""Connector authoring — parametric SMT + THT connector generators.

Two surfaces:
  - :mod:`.generators` — parametric per-family generators (``pin_header``,
    ``pin_header_smt``, ``jst``, ``screw_terminal``). Dimension-in,
    ``writer.Footprint``-out; no LLM, no fetching.
  - :mod:`.build` — :func:`generate_connector` orchestrator that emits BOTH
    ``.kicad_mod`` and ``.kicad_sym`` in one call, with connector-style
    symbol layout (``J`` ref prefix, pins on left side).

Coverage:
  - Pin headers — THT 1×N / 2×N at 2.54 mm, plus SMT variant
  - JST PH / SH / GH / ZH — top-entry SMT, the catalogued parts' lands (XH has
    no such part and is refused)
  - Screw terminals — THT 5.08 mm pitch
  - FFC / FPC ribbon connectors — 0.5 / 0.8 / 1.0 / 1.25 mm pitch with
    auto-tuned mount-tab clearance
  - USB Type-C 16P USB 2.0-only receptacle — GCT USB4105 / equivalent
    layout (top-mount horizontal)
  - USB Type-C 24P full USB 3.x / SuperSpeed receptacle — JAE DX07S024WJ1R350
    / equivalent land (SSTX/SSRX diff pairs, CC/SBU, dual-orientation)

Still out of scope (LCSC / DigiKey backend covers): USB Micro-B (legacy),
RJ45 magjacks, board-to-board mezzanine. These remain vendor-specific
enough that parametric defaults would miss the long tail.
"""
from silkrein.parts.connectors.build import (
    ConnectorBuildResult,
    generate_connector,
    supported_families,
)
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

__all__ = [
    "ConnectorBuildResult",
    "ffc_fpc",
    "generate_connector",
    "jst",
    "pin_header",
    "pin_header_smt",
    "screw_terminal",
    "supported_families",
    "usb_c_16p_pin_signals",
    "usb_c_24p_pin_signals",
    "usb_c_receptacle_usb2_16p",
    "usb_c_receptacle_usb3_24p",
]

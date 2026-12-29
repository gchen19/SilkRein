"""A TPS54331 buck as a spec, right or with one support pin wired wrongly (#743)."""
from __future__ import annotations

import re

from silkrein.parts.extraction.symbol_build import build_symbol_from_extraction

from tests._live_parts import truth_extraction

LIB_ID = "test:TPS54331"
_PASSIVE = ("BOOT", "SS", "COMP")


def symbol_block(tmp_path, unplaced: str | None = None) -> str:
    """The generated symbol, its three support pins read as ``passive``; the pin named
    ``unplaced`` gets a name and a function that say nothing."""
    e = truth_extraction("TPS54331DDAR")
    pins = [p.model_copy(update={"name": "QZX", "function": "unclassified"}
                         if p.name == unplaced else
                         {"function": "passive"} if p.name in _PASSIVE else {}) for p in e.pins]
    built = build_symbol_from_extraction(e.model_copy(update={"pins": pins}),
                                         tmp_path / "tps54331.kicad_sym")
    assert built.ok, built.error
    text = built.path.read_text()
    start = text.index(f'\t(symbol "{built.symbol_name}"')
    block = text[start:text.rindex("\n)")].strip("\n")
    return re.sub(rf'\(symbol "{re.escape(built.symbol_name)}"', f'(symbol "{LIB_ID}"', block,
                  count=1).replace(f'"{built.symbol_name}_', '"TPS54331_')


def buck(*, right: bool) -> dict:
    """The part and its support capacitors: small, so that a build takes seconds. Wrong is
    BOOT with no capacitor and SS left out."""
    cap = "Capacitor_SMD:C_0603_1608Metric"
    parts = [("U1", LIB_ID, "TPS54331", "Package_SO:SOIC-8-1EP_3.9x4.9mm_P1.27mm_EP2.41x3.3mm"),
             ("C2", "Device:C", "100nF", cap), ("C4", "Device:C", "1nF", cap)]
    nets = {"VIN": [["U1", "2"]], "BOOT": [["U1", "1"]], "SW": [["U1", "8"]],
            "COMP": [["U1", "6"], ["C4", "1"]], "VSENSE": [["U1", "5"]],
            "GND": [["U1", "7"], ["U1", "9"], ["C4", "2"]]}
    if right:
        parts.append(("C3", "Device:C", "10nF", cap))
        nets["BOOT"].append(["C2", "1"])
        nets["SW"].append(["C2", "2"])
        nets["SS"] = [["U1", "4"], ["C3", "1"]]
        nets["GND"].append(["C3", "2"])
    else:
        nets["VIN"].append(["C2", "1"])
        nets["GND"].append(["C2", "2"])
    return {"name": "buck", "parts": [
        {"ref": ref, "symbol": sym, "value": value, "footprint": fp}
        for ref, sym, value, fp in parts],
        "nets": [{"name": n, "nodes": nodes} for n, nodes in nets.items()]}

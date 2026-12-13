"""Shared manufacturer-name aliases for the wireless / radio silicon vendors.

The distributor backends (``lcsc.py`` / ``digikey.py`` / ``mouser.py``) each
keep their own ``_MFG_ALIASES`` table tuned to that source's spelling
conventions — those pre-date this module and are left intact. This module is
the *single source* for the connectivity-vendor additions (BLE / Wi-Fi /
cellular / LoRa / GNSS) so a new radio vendor is added in one place; each
backend merges it in with ``_MFG_ALIASES.update(WIRELESS_MFG_ALIASES)``.

Each value is a list of lower-case needles used to rank a distributor's search
hits by manufacturer. Keys are the canonical manufacturer strings
:func:`kicad_mcp.extraction.generate_part.infer_manufacturer` emits, so a
prefix-inferred manufacturer and a ranking lookup agree.
"""
from __future__ import annotations

WIRELESS_MFG_ALIASES: dict[str, list[str]] = {
    "nordic semiconductor": ["nordic semiconductor", "nordic", "nrf"],
    "silicon labs": ["silicon labs", "silicon laboratories", "silabs"],
    "espressif": ["espressif", "espressif systems"],
    "u-blox": ["u-blox", "ublox", "u blox"],
    "ambiq": ["ambiq", "ambiq micro"],
    "qualcomm": ["qualcomm", "csr"],
    "semtech": ["semtech"],
}

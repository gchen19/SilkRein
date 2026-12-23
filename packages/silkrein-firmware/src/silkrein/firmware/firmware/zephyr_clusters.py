"""#465 — the CPU clusters of an nRF or STM32, which are part of what
``west build -b`` takes: ``brd/nrf5340/cpuapp``, never ``brd``.

Zephyr builds one image per cluster, and which one a board file is for is
firmware's choice. So a part with more than one gets no ``build_target``, and a
TODO that names them all. (RP2040 and ESP32: :mod:`zephyr_flat`.)

The clusters are read from the workspace's ``soc.yml``. Without a workspace the
short list below stands in; it is that file at Zephyr
25a3404639c4f7c2ac669cfb57a84a9edcf64143 (Apache-2.0), read 2026-12-23.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

__all__ = ["build_target", "clusters"]

_FILES = {"nrf": "soc/nordic/soc.yml", "stm32": "soc/st/stm32/soc.yml"}
_KNOWN = ((re.compile(r"NRF5340"), "nrf5340", ("cpuapp", "cpunet")),
          (re.compile(r"NRF54L(?:M20[AB]|V10A|05|10|15)"), None, ("cpuapp", "cpuflpr")),
          (re.compile(r"NRF54H20"), "nrf54h20", ("cpuapp", "cpurad", "cpuppr", "cpuflpr")),
          (re.compile(r"NRF7120E?"), None, ("cpuapp", "cpuflpr")),
          (re.compile(r"NRF9280"), "nrf9280", ("cpuapp", "cpurad", "cpuppr")),
          (re.compile(r"STM32H7[45][57]"), "{}xx", ("m7", "m4")))


def _socs(node) -> dict[str, list[str]]:
    """``{soc: [cluster, ...]}`` of every ``socs:`` list in a soc.yml."""
    out: dict[str, list[str]] = {}
    if isinstance(node, dict):
        for soc in node.get("socs") or ():
            out[str(soc.get("name"))] = [str(c.get("name")) for c in soc.get("cpuclusters") or ()]
        node = list(node.values())
    for child in node if isinstance(node, list) else ():
        out.update(_socs(child))
    return out


def clusters(mcu: dict, soc_name: str | None, base: Path | None) -> tuple[str | None, list[str]]:
    """``(soc, [cluster, ...])`` of one nRF / STM32."""
    path = base / _FILES[mcu["family"]] if base is not None else None
    if path is not None and path.is_file() and soc_name:
        text = path.read_text(encoding="utf-8", errors="replace")
        return soc_name, _socs(yaml.safe_load(text)).get(soc_name, [])
    part = f"{mcu.get('value') or ''} {mcu.get('lib_id') or ''}".upper()
    for rx, soc, names in _KNOWN:
        m = rx.search(part)
        if m:
            return soc_name or (soc or "{}").format(m.group(0).lower()), list(names)
    return soc_name, []


def build_target(board: str, mcu: dict, soc_name: str | None,
                 base: Path | None) -> tuple[str | None, str | None]:
    """``(target, None)``, or ``(None, why)`` where a CPU has to be picked."""
    soc, names = clusters(mcu, soc_name, base)
    if not names:
        return board, None
    if len(names) == 1:
        return f"{board}/{soc}/{names[0]}", None
    return None, (f"{soc} has {len(names)} CPU clusters and Zephyr builds one image for each; "
                  f"which one these files are for is firmware's choice. west build -b takes "
                  f"{' or '.join(f'{board}/{soc}/{n}' for n in names)}, and the SoC .dtsi, the "
                  f"Kconfig symbol and the names of the .dts and defconfig say it too")

"""External footprint source protocol.

Backends turn a part identifier (manufacturer + part number, or MPN alone)
into a Footprint. Concrete backends live alongside this module and are wired
through ``registry.py``: CERN's KiCad libraries (``cern.py``), LCSC/EasyEDA
(``lcsc.py``), DigiKey + Ultra Librarian
(``digikey.py`` / ``ultralibrarian.py``), and KiCad's built-in libraries
(``kicad_builtin.py``) are full CAD sources; ``mouser.py`` is metadata/price/
stock only (no CAD); ``snapeda.py`` is retired (unverified stub, not
registered — see SR-251). Each may require an API key and abides by the
vendor's terms.

The point of this file is to pin the abstraction so deterministic generation
(``generators.py``) and external lookup share a surface.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Protocol, runtime_checkable


@dataclass
class FootprintQuery:
    part_number: str
    manufacturer: Optional[str] = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class FootprintArtifact:
    ok: bool
    source: str
    kicad_mod_path: Optional[Path] = None
    symbol_path: Optional[Path] = None
    step_path: Optional[Path] = None
    raw_metadata: dict[str, Any] = field(default_factory=dict)
    reason: Optional[str] = None


@runtime_checkable
class FootprintBackend(Protocol):
    name: str

    def available(self) -> tuple[bool, str]:
        """Is the backend usable right now (keys set, service reachable)?"""
        ...

    def fetch(self, query: FootprintQuery, out_dir: Path) -> FootprintArtifact:
        """Download/materialize the footprint for ``query`` into ``out_dir``."""
        ...

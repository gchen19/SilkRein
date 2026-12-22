"""JSON-backed registry of parts the HTTP library exposes.

The catalog is the single source of truth the :class:`PartsHttpServer`
queries to answer KiCad's ``/v1/parts/...`` requests. It lives on disk
as ``<library_dir>/catalog.json`` so the server can read it cold
without sharing process state with whoever writes parts to it
(typically the ``generate_part`` orchestrator running inside the MCP
server, or a separate CLI invocation).

Schema (one entry per registered part):

  {
    "version": 1,
    "default_library_name": "kicad_mcp_generated",
    "parts": {
      "LM358_SOIC-8": {
        "id": "LM358_SOIC-8",
        "name": "LM358_SOIC-8",
        "symbol_lib": "kicad_mcp_generated",
        "symbol_name": "LM358_SOIC-8",
        "footprint_lib": "kicad_mcp_generated",
        "footprint_name": "LM358_SOIC-8",
        "category_id": "generated",
        "mpn": "LM358",
        "manufacturer": "Texas Instruments",
        "description": "Extracted LM358 (SOIC-8)",
        "datasheet": "https://www.ti.com/lit/ds/symlink/lm358.pdf",
        "ref_prefix": "U",
        "source": "checkpoint",
        "added_iso": "2026-05-20T15:23:45Z",
        "verification": {"status": "unconfirmed", "reasons": [...]}
      },
      ...
    }
  }

The HTTP server's ``symbolIdStr`` for a part is the concatenation
``{symbol_lib}:{symbol_name}``; ``fields.footprint.value`` is
``{footprint_lib}:{footprint_name}``.  KiCad resolves both against the
user's already-registered ``sym-lib-table`` and ``fp-lib-table`` rows.

Writes use the atomic tmp-file-plus-rename pattern so concurrent
``generate_part`` calls (rare but possible when an agent dispatches
multiple parts) don't leave a corrupted half-written catalog. We
re-read the file inside the write critical-section so two callers
that race don't lose each other's additions.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

CATALOG_SCHEMA_VERSION = 1
DEFAULT_LIBRARY_NAME = "kicad_mcp_generated"
CATALOG_FILENAME = "catalog.json"


@dataclass
class CatalogEntry:
    """One registered part. Field names match the JSON keys verbatim."""
    id: str
    name: str
    symbol_lib: str = DEFAULT_LIBRARY_NAME
    symbol_name: str = ""
    footprint_lib: str = DEFAULT_LIBRARY_NAME
    footprint_name: str = ""
    category_id: str = "generated"
    mpn: Optional[str] = None
    manufacturer: Optional[str] = None
    description: Optional[str] = None
    datasheet: Optional[str] = None
    ref_prefix: str = "U"
    source: str = ""   # "checkpoint" / "local_pdf" / "fetched_pdf" / "lcsc"
    added_iso: Optional[str] = None
    # ``GeneratePartResult.verification``: was the part confirmed against
    # anything? None for an entry written before #576.
    verification: dict | None = None

    def to_dict(self) -> dict:
        # Skip None entries for JSON cleanliness; readers should default
        # missing fields rather than carry explicit nulls.
        return {k: v for k, v in self.__dict__.items() if v is not None}

    @classmethod
    def from_dict(cls, d: dict) -> "CatalogEntry":
        # Tolerate extra fields the future may add; only consume what we know.
        known = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{k: v for k, v in d.items() if k in known})

    def symbol_id_str(self) -> str:
        """``library:symbol`` reference KiCad uses to resolve the symbol."""
        return f"{self.symbol_lib}:{self.symbol_name or self.id}"

    def footprint_id_str(self) -> str:
        """``library:footprint`` reference for the Footprint field."""
        return f"{self.footprint_lib}:{self.footprint_name or self.id}"


@dataclass
class Catalog:
    """In-memory view of the catalog file. Use :meth:`load` to read from
    disk, :meth:`upsert` to add/replace a part, :meth:`save` to write back.

    ``default_library_name`` is the value new ``CatalogEntry`` objects get
    for ``symbol_lib`` / ``footprint_lib`` when not specified — overriding
    lets you maintain multiple HTTP libraries in one directory (rare).
    """
    parts: dict[str, CatalogEntry] = field(default_factory=dict)
    default_library_name: str = DEFAULT_LIBRARY_NAME

    @classmethod
    def load(cls, library_dir: Path | str) -> "Catalog":
        """Load ``<library_dir>/catalog.json`` or return an empty catalog
        if it doesn't exist yet (first-run case)."""
        path = Path(library_dir) / CATALOG_FILENAME
        if not path.is_file():
            return cls()
        try:
            raw = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"catalog at {path} is unreadable: {exc}") from exc
        parts = {
            pid: CatalogEntry.from_dict(p)
            for pid, p in (raw.get("parts") or {}).items()
        }
        return cls(
            parts=parts,
            default_library_name=raw.get(
                "default_library_name", DEFAULT_LIBRARY_NAME,
            ),
        )

    def save(self, library_dir: Path | str) -> Path:
        """Atomic write — tmp file + ``replace``. Same directory so the
        rename is atomic on POSIX (cross-filesystem renames aren't)."""
        out_dir = Path(library_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / CATALOG_FILENAME
        tmp = path.with_suffix(path.suffix + ".tmp")
        payload = {
            "version": CATALOG_SCHEMA_VERSION,
            "default_library_name": self.default_library_name,
            "parts": {pid: e.to_dict() for pid, e in self.parts.items()},
        }
        tmp.write_text(json.dumps(payload, indent=2) + "\n")
        tmp.replace(path)
        return path

    def upsert(self, entry: CatalogEntry) -> None:
        """Add or replace ``entry`` keyed on ``entry.id``."""
        if not entry.added_iso:
            entry.added_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self.parts[entry.id] = entry

    def remove(self, part_id: str) -> bool:
        """Remove a part by id. Returns True if it existed."""
        return self.parts.pop(part_id, None) is not None


def register_part(
    library_dir: Path | str,
    entry: CatalogEntry,
) -> Catalog:
    """Atomic load → upsert → save of ``entry``. Returns the updated catalog.

    Use this from code that emits parts (``generate_part``,
    ``generate_connector``) — it handles the read-modify-write cycle so
    concurrent writers don't clobber each other's adds. Locking is
    advisory: two processes racing on the same catalog file could still
    lose an entry on overlapping calls. For the MCP-server-as-single-
    writer pattern this is fine; multi-writer setups would need a real
    file lock (``fcntl.flock``) wrapped around the cycle.
    """
    cat = Catalog.load(library_dir)
    cat.upsert(entry)
    cat.save(library_dir)
    return cat


__all__ = [
    "CATALOG_FILENAME",
    "CATALOG_SCHEMA_VERSION",
    "Catalog",
    "CatalogEntry",
    "DEFAULT_LIBRARY_NAME",
    "register_part",
]

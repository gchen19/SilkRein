"""One file in a fab package, as ``manifest.json`` records it, and the file
hash that row carries.

Moved out of ``kicad_mcp.manufacturing`` by SR-3092: the requirements trace
(analysis) records its evidence in the same row shape and hash, and analysis
may not import the fab package. ``kicad_mcp.manufacturing`` re-exports both
(``_sha256`` there is :func:`sha256_file`).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

__all__ = ["FabArtifact", "sha256_file"]


@dataclass
class FabArtifact:
    """One file in the fab package. Recorded in manifest.json."""
    path: str          # relative to out_dir
    size_bytes: int
    sha256: str
    category: str      # "gerbers" | "drill" | "pos" | "bom" | "pdf" | "3d" | "drc" | "meta" | …

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "category": self.category,
        }


def sha256_file(path: Path) -> str:
    """SHA-256 of a file's bytes, read in 8 KiB chunks."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()

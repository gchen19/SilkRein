"""Index the 3D model files we know about.

Walks the configured roots (KiCad's bundled ``3dmodels/`` tree plus any
``ul_*/`` directories from prior Phase 10b DigiKey fetches) and returns
a ``{stem: [ModelEntry, ...]}`` map. A stem is the filename without
extension — case-sensitive, matching KiCad's footprint-naming
convention. Multiple entries per stem when the same name lives in more
than one library; :mod:`kicad_mcp.threed.resolve` picks one via source
priority.

The index is cached at ``~/.cache/kicad_mcp/threed_index.json`` keyed
by a signature of the indexed roots + their mtimes. A typical first run
on the full bundled tree (~7,000 STEPs) takes 2-3 seconds; subsequent
loads are sub-50 ms. The cache invalidates automatically when any root
disappears or its mtime moves — including the AppImage's ephemeral
``/tmp/.mount_kicad*/`` path, which changes every time KiCad restarts.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Optional, Sequence

# Where KiCad keeps its 3D models is install knowledge, shared with the
# kicad-cli wrapper; it lives in core (SR-3087) and is re-exported here.
from silkroute.core.kicad_install import (  # noqa: F401
    _CONVENTIONAL_KICAD_3D_DIRS,
    detect_kicad_3dmodel_dir,
)

STEP_SUFFIXES = (".step", ".stp", ".STEP", ".STP")


@dataclass(frozen=True)
class ModelEntry:
    """One 3D model file on disk."""

    path: Path
    stem: str                       # filename without extension, case-preserved
    library: str                    # ".3dshapes" dir name without suffix, or "" for loose files
    source: str                     # "kicad_bundled" | "ul_on_disk" | "user"

    def to_json(self) -> dict:
        return {
            "path": str(self.path),
            "stem": self.stem,
            "library": self.library,
            "source": self.source,
        }

    @classmethod
    def from_json(cls, data: dict) -> "ModelEntry":
        return cls(
            path=Path(data["path"]),
            stem=data["stem"],
            library=data["library"],
            source=data["source"],
        )


# --- root discovery ---------------------------------------------------------


def discover_ul_roots(*search_roots: Path | str) -> list[Path]:
    """Walk caller-supplied roots for ``ul_*/`` directories left behind by
    Phase 10b DigiKey fetches. These hold per-part ``.step`` files that
    are more specific than any bundled-library match (the MPN-exact model
    from Ultra Librarian beats a generic family-fallback).

    Returns a deduplicated list of directories to feed :func:`build_index`.
    """
    found: list[Path] = []
    seen: set[Path] = set()
    for raw in search_roots:
        root = Path(raw).expanduser()
        if not root.is_dir():
            continue
        for ul_dir in root.rglob("ul_*"):
            if ul_dir.is_dir() and ul_dir not in seen:
                found.append(ul_dir)
                seen.add(ul_dir)
    return found


# --- core walker ------------------------------------------------------------


def _classify_source(root: Path) -> str:
    """Map a root path to its source label. The cache uses this to break
    ties when the same stem exists in multiple roots — see resolve.py."""
    name = root.name.lower()
    if name.startswith("ul_") or "/ul_" in str(root).lower():
        return "ul_on_disk"
    # KiCad bundled trees have a ``*.3dshapes/`` subdir layout; that's our
    # signal. Anything else marked by the caller as ``extra`` becomes "user".
    if any(root.glob("*.3dshapes")):
        return "kicad_bundled"
    return "user"


def _scan_root(root: Path, source: Optional[str] = None) -> Iterable[ModelEntry]:
    """Yield every STEP file under ``root``. Library name is derived from
    the parent dir's ``.3dshapes`` suffix when present; loose files keep
    ``library=""``."""
    src = source or _classify_source(root)
    for suffix in STEP_SUFFIXES:
        for path in root.rglob(f"*{suffix}"):
            if not path.is_file():
                continue
            parent_name = path.parent.name
            library = (
                parent_name[: -len(".3dshapes")]
                if parent_name.endswith(".3dshapes")
                else ""
            )
            # Stem without the suffix; preserve case.
            stem = path.name[: -len(suffix)]
            yield ModelEntry(path=path, stem=stem, library=library, source=src)


def build_index(
    *,
    kicad_3dmodel_dir: Optional[Path | str] = None,
    ul_roots: Sequence[Path | str] = (),
    extra_roots: Sequence[Path | str] = (),
    use_cache: bool = True,
    cache_path: Optional[Path] = None,
) -> dict[str, list[ModelEntry]]:
    """Build (or load from cache) a ``{stem: [ModelEntry]}`` index.

    ``kicad_3dmodel_dir`` falls through to :func:`detect_kicad_3dmodel_dir`
    when None. Pass an explicit empty path / ``Path("/nowhere")`` to skip
    the bundled tree entirely; that's useful in tests.

    ``ul_roots`` and ``extra_roots`` are extra directories to walk in
    addition to the bundled tree. ``ul_roots`` get the ``ul_on_disk``
    source label; ``extra_roots`` get ``user`` so they override bundled
    but lose to UL.

    Returns ``{}`` when no roots resolve to existing directories — that's
    a legitimate "3D lookup disabled" state, not an error. Callers should
    check for emptiness and surface a one-time warning.
    """
    roots = _resolve_roots(
        kicad_3dmodel_dir=kicad_3dmodel_dir,
        ul_roots=ul_roots,
        extra_roots=extra_roots,
    )
    if not roots:
        return {}

    cache_file = cache_path or _default_cache_path()
    signature = _roots_signature(roots)

    if use_cache:
        cached = _load_cache(cache_file, signature)
        if cached is not None:
            return cached

    index: dict[str, list[ModelEntry]] = {}
    for root, source in roots:
        for entry in _scan_root(root, source=source):
            index.setdefault(entry.stem, []).append(entry)

    if use_cache:
        _save_cache(cache_file, signature, index)
    return index


# --- root resolution + signature -------------------------------------------


def _resolve_roots(
    *,
    kicad_3dmodel_dir: Optional[Path | str],
    ul_roots: Sequence[Path | str],
    extra_roots: Sequence[Path | str],
) -> list[tuple[Path, str]]:
    """Turn the caller's args into a deduplicated [(root, source)] list."""
    pairs: list[tuple[Path, str]] = []
    seen: set[Path] = set()

    def add(root: Optional[Path | str], source: str) -> None:
        if root is None:
            return
        p = Path(root).expanduser().resolve()
        if not p.is_dir() or p in seen:
            return
        pairs.append((p, source))
        seen.add(p)

    if kicad_3dmodel_dir is None:
        add(detect_kicad_3dmodel_dir(), "kicad_bundled")
    elif str(kicad_3dmodel_dir):
        add(kicad_3dmodel_dir, "kicad_bundled")

    for r in ul_roots:
        add(r, "ul_on_disk")
    for r in extra_roots:
        add(r, "user")

    return pairs


def _roots_signature(roots: list[tuple[Path, str]]) -> str:
    """Hash of (path, mtime, source) tuples. Any root being touched, moved,
    or replaced (including an AppImage remount) bumps the signature."""
    h = hashlib.sha256()
    for path, source in roots:
        try:
            mtime = path.stat().st_mtime_ns
        except OSError:
            mtime = 0
        h.update(f"{path}\0{mtime}\0{source}\n".encode())
    return h.hexdigest()


# --- cache I/O --------------------------------------------------------------


_CACHE_VERSION = 1


def _default_cache_path() -> Path:
    base = Path(
        os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    ).expanduser()
    return base / "kicad_mcp" / "threed_index.json"


def _load_cache(path: Path, signature: str) -> Optional[dict[str, list[ModelEntry]]]:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    if (
        data.get("version") != _CACHE_VERSION
        or data.get("signature") != signature
    ):
        return None
    raw = data.get("entries", {})
    if not isinstance(raw, dict):
        return None
    index: dict[str, list[ModelEntry]] = {}
    for stem, entries in raw.items():
        try:
            index[stem] = [ModelEntry.from_json(e) for e in entries]
        except (KeyError, TypeError):
            return None    # corrupt — rebuild
    return index


def _save_cache(
    path: Path, signature: str, index: dict[str, list[ModelEntry]],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": _CACHE_VERSION,
        "signature": signature,
        "entries": {
            stem: [e.to_json() for e in entries]
            for stem, entries in index.items()
        },
    }
    # Atomic write: temp file + rename so a partial write can't corrupt
    # the cache that the next process tries to read.
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True))
    tmp.replace(path)


__all__ = [
    "ModelEntry",
    "STEP_SUFFIXES",
    "build_index",
    "detect_kicad_3dmodel_dir",
    "discover_ul_roots",
]

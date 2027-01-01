"""Backend registry + owned-output writer for external footprint sources.

Phase 10d glue. Three responsibilities:

  1. A name → :class:`FootprintBackend` registry so a caller (MCP tool, CLI,
     ``generate_part``) can dispatch by string instead of hard-wiring a class.
  2. ``fetch_footprint`` — the one-call entry point: pick a backend (or try a
     priority list), run its ``fetch``, and land the result as an *owned
     output* in a user-named ``.pretty`` directory with a provenance sidecar.
  3. ``write_provenance`` / ``adopt_artifact`` — turn a backend's
     :class:`FootprintArtifact` (which may write to a scratch dir in whatever
     layout the source uses) into a clean, self-describing ``.pretty`` library
     the user owns: ``<lib>.pretty/<part>.kicad_mod`` plus a
     ``<part>.provenance.json`` sidecar recording source + part + timestamp.

Determinism note: provenance timestamps are NEVER read from a live clock here.
``write_provenance`` takes ``timestamp`` as a parameter; when unset it falls
back to the timestamp embedded in the artifact's ``raw_metadata`` (if any) and
otherwise records ``null``. Callers that want a wall-clock stamp pass it in
explicitly. This keeps the ``.pretty`` write reproducible under test.
"""
from __future__ import annotations

import contextlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Optional

from silkrein.parts.footprints.adopted import (
    bundle_inodes,
    is_original,
    settle_adopted,
    settle_adopted_symbol,
)
from silkrein.parts.footprints.backends import FootprintArtifact, FootprintBackend, FootprintQuery
from silkrein.parts.footprints.owned import (
    SCHEMA,
    holds,
    place_copy,
    provenance_place,
    record,
    why_kept,
)

# --- registry --------------------------------------------------------------
#
# Backends are registered by *factory* (a zero-arg callable returning a fresh
# instance) rather than by instance, so constructing the registry never reads
# env vars or imports heavy optional deps. The instance is built lazily on
# first ``get_backend`` call.

_FACTORIES: dict[str, Callable[[], FootprintBackend]] = {}


def register_backend(name: str, factory: Callable[[], FootprintBackend]) -> None:
    """Register ``factory`` (a zero-arg callable) under ``name`` (lower-cased).

    Re-registering an existing name overwrites it — lets tests inject a fake
    backend over a real one without monkeypatching the module dict directly.
    """
    _FACTORIES[name.lower().strip()] = factory


def registered_backends() -> list[str]:
    """Sorted list of registered backend names."""
    return sorted(_FACTORIES)


def get_backend(name: str) -> FootprintBackend:
    """Instantiate and return the backend registered under ``name``.

    Raises :class:`KeyError` with the list of known names when ``name`` isn't
    registered — a clear diagnostic beats a bare KeyError.
    """
    key = name.lower().strip()
    try:
        factory = _FACTORIES[key]
    except KeyError:
        known = ", ".join(registered_backends()) or "(none registered)"
        raise KeyError(
            f"unknown footprint backend {name!r}; registered: {known}"
        ) from None
    return factory()


def _register_default_backends() -> None:
    """Register the built-in backends. Lazy imports keep optional deps
    (easyeda2kicad) out of the import path until a backend is constructed."""
    def _lcsc() -> FootprintBackend:
        from silkrein.parts.footprints.lcsc import LCSCBackend
        return LCSCBackend()

    def _digikey() -> FootprintBackend:
        from silkrein.parts.footprints.digikey import DigiKeyBackend
        return DigiKeyBackend()

    def _ultralibrarian() -> FootprintBackend:
        from silkrein.parts.footprints.ultralibrarian import UltraLibrarianBackend
        return UltraLibrarianBackend()

    def _kicad_builtin() -> FootprintBackend:
        from silkrein.parts.footprints.kicad_builtin import KicadBuiltinBackend
        return KicadBuiltinBackend()

    def _cern() -> FootprintBackend:
        from silkrein.parts.footprints.cern import CernBackend
        return CernBackend()

    def _mouser() -> FootprintBackend:
        from silkrein.parts.footprints.mouser import MouserBackend
        return MouserBackend()

    register_backend("cern", _cern)
    register_backend("lcsc", _lcsc)
    register_backend("digikey", _digikey)
    register_backend("ultralibrarian", _ultralibrarian)
    # SnapEDA / SnapMagic is deliberately NOT registered (issue SR-251): it is a
    # RETIRED, unverified stub — we have no approved SnapMagic API key, its
    # request/response shapes were never confirmed live, and registering it
    # would falsely imply coverage. The code survives in footprints/snapeda.py
    # (marked ENABLED = False) for future verification; re-register it here once
    # a real key lands and the endpoint shapes are confirmed.
    register_backend("kicad_builtin", _kicad_builtin)
    # Mouser is registered for selection/metadata use (search_parts) but is
    # deliberately NOT in DEFAULT_BACKEND_ORDER: its Search API serves no CAD,
    # so its fetch() is a no-op stub. See footprints/mouser.py.
    register_backend("mouser", _mouser)


_register_default_backends()


# Default order tried by ``fetch_footprint`` when no explicit backend is
# named: KiCad's own library first (local, checked, #576), then the real,
# no-approval-gate sources (CERN and LCSC need no key, and CERN's CAD is a design
# office's where LCSC's is drawn by users, #827; DigiKey + UL need a key but are
# ToS-clean). SnapEDA is intentionally absent — it is
# a retired, unverified stub (issue SR-251) and is not registered at all.
DEFAULT_BACKEND_ORDER: tuple[str, ...] = (
    "kicad_builtin", "cern", "lcsc", "digikey", "ultralibrarian")


# --- owned-output write ----------------------------------------------------


@dataclass
class FetchResult:
    """Outcome of :func:`fetch_footprint`.

    ``ok`` is the headline. ``artifact`` is the raw backend result.
    ``pretty_dir`` / ``kicad_mod_path`` / ``provenance_path`` point at the
    adopted owned outputs (populated only on success). ``attempts`` records
    each backend tried and why it failed (for multi-backend dispatch).
    ``warnings`` is what is wrong with a fetch that did succeed (SR-3070).
    """
    ok: bool
    backend: Optional[str] = None
    artifact: Optional[FootprintArtifact] = None
    pretty_dir: Optional[Path] = None
    kicad_mod_path: Optional[Path] = None
    symbol_path: Optional[Path] = None
    step_path: Optional[Path] = None
    provenance_path: Optional[Path] = None
    attempts: list[dict[str, Any]] = field(default_factory=list)
    reason: Optional[str] = None
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly dict for MCP-tool / CLI return."""
        return {
            "ok": self.ok,
            "backend": self.backend,
            "pretty_dir": str(self.pretty_dir) if self.pretty_dir else None,
            "kicad_mod_path": str(self.kicad_mod_path) if self.kicad_mod_path else None,
            "symbol_path": str(self.symbol_path) if self.symbol_path else None,
            "step_path": str(self.step_path) if self.step_path else None,
            "provenance_path": str(self.provenance_path) if self.provenance_path else None,
            "attempts": self.attempts,
            "reason": self.reason,
            "warnings": list(self.warnings),
            "raw_metadata": dict(self.artifact.raw_metadata) if self.artifact else {},
        }


def _provenance_timestamp(
    artifact: FootprintArtifact, timestamp: Optional[str],
) -> Optional[str]:
    """Resolve the provenance timestamp without reading a live clock.

    Precedence: explicit ``timestamp`` arg > a ``timestamp`` / ``fetched_at``
    key already present in the artifact's ``raw_metadata`` (some sources echo
    one back in their payload) > ``None``. Never calls ``time.time`` /
    ``datetime.now`` — determinism for tests + reproducible libraries.
    """
    if timestamp is not None:
        return timestamp
    meta = artifact.raw_metadata or {}
    for key in ("timestamp", "fetched_at", "modified_at"):
        val = meta.get(key)
        if isinstance(val, str) and val:
            return val
    return None


def write_provenance(
    pretty_dir: Path,
    *,
    part_number: str,
    backend: str,
    artifact: FootprintArtifact,
    manufacturer: Optional[str] = None,
    timestamp: Optional[str] = None,
    kept: Sequence[str] = (),
    out: Path | None = None,
) -> Path:
    """Write a ``<part>.provenance.json`` sidecar into ``pretty_dir`` (or to ``out``).

    Records source backend, the queried part (+ manufacturer), the resolved
    vendor identifiers from ``raw_metadata`` (LCSC ID, DigiKey PN, CAD-bundle
    URL — whatever the backend filled in), and the timestamp (see
    :func:`_provenance_timestamp` for the no-live-clock contract).

    ``kept`` names the files that were there already and are not ours. ``written``, what
    a later call may replace (:mod:`.owned`), is carried over from an earlier sidecar.
    """
    pretty_dir = Path(pretty_dir)
    pretty_dir.mkdir(parents=True, exist_ok=True)
    stem = _safe_stem(part_number)
    payload = {
        "schema": SCHEMA,
        "part_number": part_number,
        "manufacturer": manufacturer,
        "source_backend": backend,
        "source": artifact.source,
        "timestamp": _provenance_timestamp(artifact, timestamp),
        "vendor_metadata": dict(artifact.raw_metadata or {}),
        "files": {
            "kicad_mod": _name_or_none(artifact.kicad_mod_path),
            "symbol": _name_or_none(artifact.symbol_path),
            "step": _name_or_none(artifact.step_path),
        },
        **({"kept": sorted(kept)} if kept else {}),
    }
    out = out or pretty_dir / f"{stem}.provenance.json"
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
        payload["written"] = json.loads(out.read_text())["written"]
    out.write_text(json.dumps(payload, indent=2, sort_keys=True))
    return out


def adopt_artifact(
    artifact: FootprintArtifact,
    pretty_dir: Path,
    *,
    part_number: str,
    backend: str,
    manufacturer: Optional[str] = None,
    timestamp: Optional[str] = None,
) -> FetchResult:
    """Copy a successful artifact's files into a user-owned ``.pretty`` dir.

    The backend may have written its ``.kicad_mod`` anywhere (scratch dir,
    a ``<id>.pretty`` subfolder, ...). This normalizes the layout the user
    actually keeps: ``pretty_dir/<part>.kicad_mod`` + an adjacent symbol /
    STEP (kept beside the ``.pretty`` since KiCad libraries are footprint-only)
    + the provenance sidecar.

    Idempotent w.r.t. filenames: re-adopting the same part overwrites in place
    — except a file of the local bundle the part came from, and any file that is not
    ours as we left it (SR-3077, :mod:`.owned`). Those are kept; the result names a
    kept file when it is what would have been written (or the bundle's, SR-3071), else
    the file that was written beside it (#59).

    The adopted footprint is then repaired like ``generate_part``'s
    (:func:`~.adopted.settle_adopted`), and a vendor's symbol gets pin types and
    a link to the footprint beside it (:func:`~.adopted.settle_adopted_symbol`).
    """
    pretty_dir = Path(pretty_dir)
    pretty_dir.mkdir(parents=True, exist_ok=True)
    stem = _safe_stem(part_number)
    originals = bundle_inodes((artifact.raw_metadata or {}).get("ul_bundle"))
    warnings: list[str] = []

    whose = {"part": part_number, "manufacturer": manufacturer}
    kept: list[str] = []

    def place(src: Any, suffix: str) -> Path | None:
        if not src or not Path(src).is_file():
            return None
        return _place(Path(src), pretty_dir / f"{stem}{suffix}",
                      originals, kept, warnings, whose)

    kicad_mod_dst = place(artifact.kicad_mod_path, ".kicad_mod")
    symbol_dst = place(artifact.symbol_path, ".kicad_sym")
    step_dst = place(artifact.step_path, ".step")

    mod_kept = kicad_mod_dst is not None and kicad_mod_dst.name in kept
    if kicad_mod_dst is None:
        warnings.append(f"no footprint: {artifact.reason or 'the backend gave no file'}")
    warnings += settle_adopted(
        replace(artifact, kicad_mod_path=kicad_mod_dst), mod_path=kicad_mod_dst,
        in_place=mod_kept, owner="bundle" if kicad_mod_dst and is_original(
            kicad_mod_dst, originals) else "library")

    # KiCad's own symbols keep their types and their link; a kept file is not ours.
    if symbol_dst and backend != "kicad_builtin" and symbol_dst.name not in kept:
        warnings += settle_adopted_symbol(
            symbol_dst, f"{pretty_dir.stem}:{kicad_mod_dst.stem}" if kicad_mod_dst else None)

    # Re-point a copy of the artifact at the adopted paths so the provenance
    # sidecar's ``files`` block names the owned files, not the scratch ones.
    adopted = FootprintArtifact(
        ok=artifact.ok,
        source=artifact.source,
        kicad_mod_path=kicad_mod_dst,
        symbol_path=symbol_dst,
        step_path=step_dst,
        raw_metadata=artifact.raw_metadata,
        reason=artifact.reason,
    )
    prov = write_provenance(
        pretty_dir, part_number=part_number, backend=backend,
        artifact=adopted, manufacturer=manufacturer, timestamp=timestamp,
        kept=kept, out=provenance_place(
            pretty_dir / f"{stem}.kicad_mod", kicad_mod_dst, warnings),
    )
    for path in (kicad_mod_dst, symbol_dst, step_dst):
        if path and path.name not in kept:
            record(path, **whose)
    return FetchResult(
        ok=True,
        backend=backend,
        artifact=artifact,
        pretty_dir=pretty_dir,
        kicad_mod_path=kicad_mod_dst,
        symbol_path=symbol_dst,
        step_path=step_dst,
        provenance_path=prov,
        warnings=warnings,
    )


def fetch_footprint(
    part_number: str,
    pretty_dir: Path | str,
    *,
    backend: Optional[str] = None,
    manufacturer: Optional[str] = None,
    extra: Optional[dict[str, Any]] = None,
    scratch_dir: Optional[Path] = None,
    timestamp: Optional[str] = None,
) -> FetchResult:
    """Fetch a footprint by part number and land it as an owned ``.pretty`` lib.

    ``backend`` selects a single registered backend by name; when omitted we
    try :data:`DEFAULT_BACKEND_ORDER` in turn and adopt the first that has a
    footprint; one with only a symbol is recorded in ``attempts`` (#576).
    ``extra={"ul_bundle": <dir-or-zip>}`` asks Ultra Librarian's offline path for
    that bundle first, and ``extra={"cern_part": <entry>}`` asks CERN for that
    entry of its index (#827).

    The backend fetches into ``scratch_dir`` (a temp working area, defaults to
    ``<pretty_dir>/.fetch_scratch``); on success the files are *adopted* into
    ``pretty_dir`` with a provenance sidecar. ``pretty_dir`` should end in
    ``.pretty`` by convention but isn't required to.

    Always returns a :class:`FetchResult` (never raises on normal-failure
    paths). ``attempts`` lists every backend tried with its availability /
    failure reason so the caller can see exactly why a multi-backend run
    didn't land anything.
    """
    pretty_dir = Path(pretty_dir)
    # Keep scratch OUTSIDE pretty_dir — a stray dir inside a .pretty library
    # is something KiCad would try to load. Sibling-hidden by default.
    scratch = (
        Path(scratch_dir) if scratch_dir
        else pretty_dir.parent / f".{pretty_dir.name}.fetch_scratch"
    )

    bundle = (extra or {}).get("ul_bundle")
    names = [backend] if backend else list(DEFAULT_BACKEND_ORDER)
    chosen = "ultralibrarian" if bundle else "cern" if (extra or {}).get("cern_part") else None
    if chosen and not backend:
        names = [chosen, *(n for n in names if n != chosen)]
    attempts: list[dict[str, Any]] = []

    for name in names:
        try:
            be = get_backend(name)
        except KeyError as exc:
            attempts.append({"backend": name, "stage": "lookup", "reason": str(exc)})
            continue

        # ``available()`` cannot see the per-call bundle, which needs neither
        # network nor key; a named backend decides itself what ``extra`` is worth.
        avail, why = be.available()
        offline = extra if backend else bundle and name == "ultralibrarian"
        if not avail and not offline:
            attempts.append({"backend": name, "stage": "available", "reason": why})
            continue

        query = FootprintQuery(
            part_number=part_number,
            manufacturer=manufacturer,
            extra=dict(extra or {}),
        )
        art = be.fetch(query, scratch / name)
        if not art.ok:
            attempts.append({
                "backend": name, "stage": "fetch", "reason": art.reason,
                "raw_metadata": dict(art.raw_metadata or {}),
            })
            continue

        if art.kicad_mod_path is None and not backend:
            attempts.append({
                "backend": name, "stage": "fetch",
                "reason": f"symbol only: {art.reason or 'no footprint'}",
                "raw_metadata": dict(art.raw_metadata or {}),
            })
            continue

        result = adopt_artifact(
            art, pretty_dir,
            part_number=part_number, backend=name,
            manufacturer=manufacturer, timestamp=timestamp,
        )
        result.attempts = attempts + [{"backend": name, "stage": "ok"}]
        return result

    return FetchResult(
        ok=False,
        attempts=attempts,
        reason=(
            f"no backend produced a footprint for {part_number!r}"
            + (f" (mfg {manufacturer!r})" if manufacturer else "")
            + "; tried " + "; ".join(f"{a['backend']}: {a['reason']}" for a in attempts)
        ),
    )


# --- helpers ---------------------------------------------------------------


def _safe_stem(part_number: str) -> str:
    """Sanitize a part number into a filename stem (mirrors digikey's helper).

    Part numbers can carry ``/`` (``MCP2221A-I/SL``) which would create
    subdirectories. Replace anything outside ``[A-Za-z0-9_-]`` with ``_``.
    """
    import re
    return re.sub(r"[^A-Za-z0-9_-]+", "_", part_number).strip("_") or "part"


def _place(
    src: Path, dst: Path, originals: set[tuple[int, int]],
    kept: list[str], warnings: list[str], whose: dict[str, Any],
) -> Path:
    """Copy ``src`` to ``dst``, or beside it when a file that is not ours to replace is
    there; ``kept`` gets that file's name. The path the result names, which is the kept
    file when it holds the same, or is a file of the bundle (SR-3071)."""
    of_bundle = is_original(dst, originals)
    if not of_bundle:
        if dst.exists() and dst.samefile(src):
            return dst  # the backend put it here itself
        if why_kept(dst, **whose) is None:
            return place_copy(src, dst, notes=warnings, **whose)
    kept.append(dst.name)
    if holds(dst, src.read_bytes()):
        return dst
    if of_bundle:
        warnings.append(
            f"{dst} is a file of the bundle and was not overwritten; it is what "
            f"this result names — choose a pretty_dir outside the bundle")
        return dst
    return place_copy(src, dst, notes=warnings, **whose)


def _name_or_none(p: Optional[Path]) -> Optional[str]:
    """File *name* (not full path) for the provenance sidecar, or None."""
    return Path(p).name if p else None


__all__ = [
    "DEFAULT_BACKEND_ORDER",
    "FetchResult",
    "adopt_artifact",
    "fetch_footprint",
    "get_backend",
    "register_backend",
    "registered_backends",
    "write_provenance",
]

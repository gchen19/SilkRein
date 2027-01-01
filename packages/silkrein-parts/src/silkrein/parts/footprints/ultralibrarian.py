"""Ultra Librarian footprint backend.

Concrete implementation of :class:`FootprintBackend`. Ultra Librarian (UL)
hosts ~16M verified symbol/footprint/3D bundles, but — as of 2026 — has **no
documented public download API**: its own portal download is interactive
(human session + per-download confirmation), so a headless scraper of
``ultralibrarian.com`` would be both brittle and against the spirit of their
ToS. There are two genuinely viable non-interactive paths to a UL bundle, and
this backend implements both:

  1. **Online, via DigiKey's distributor integration** (default). DigiKey
     mirrors UL CAD bundles on every part's ``/media`` endpoint and serves
     them under an authenticated, ToS-clean API. This backend delegates to
     :class:`~kicad_mcp.footprints.digikey.DigiKeyBackend`, which already does
     the OAuth + media-listing + ZIP-walk. So "fetch the UL footprint for
     BQ25622RYKR" works as long as ``DIGIKEY_CLIENT_ID/SECRET`` are set.

  2. **Offline, adopt a pre-downloaded UL bundle** (``extra={"ul_bundle":
     <dir-or-zip>}``). When the user has already pulled a bundle from UL's
     site by hand — exactly like solar_charger's committed
     ``ul_BQ25622RYKR/`` directory — this walks the bundle for its
     ``.kicad_mod`` / ``.kicad_sym`` / ``.step`` and materializes them into
     ``out_dir`` so the registry's owned-output adopter can take over. No
     network, no key. This is the path that reproduces the Phase 10d exit
     criterion ("get the same files solar_charger's ``ul_BQ25622RYKR/``
     contains") for a known-good bundle.

Honesty note for the agent: there is **no** real-time scrape of
ultralibrarian.com here, by design. If the DigiKey path is unavailable (no
key) and no ``ul_bundle`` is supplied, ``fetch`` fails with a structured
reason that names both routes.
"""
from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any, Optional

from silkrein.parts.footprints.adopted import bundle_files, bundle_inodes, is_original
from silkrein.parts.footprints.backends import FootprintArtifact, FootprintBackend, FootprintQuery
from silkrein.parts.footprints.owned import choose, record
from silkrein.parts.footprints.ul_variant import pick_footprint_member

_BUNDLE_SUFFIXES = (".kicad_mod", ".kicad_sym", ".step", ".stp")


class UltraLibrarianBackend:
    """``FootprintBackend`` backed by Ultra Librarian bundles.

    Conforms to the runtime-checkable :class:`FootprintBackend` Protocol.

    Two modes, chosen per-call:
      * if ``query.extra["ul_bundle"]`` is set → adopt that local bundle
        (offline, no key needed);
      * otherwise → delegate to DigiKey's UL-bundle media path.
    """

    name: str = "ultralibrarian"

    def __init__(self, *, digikey_backend: Optional[FootprintBackend] = None):
        # Lazily constructed DigiKey delegate (so importing this module is
        # free and doesn't read DIGIKEY_* env vars). Injectable for tests.
        self._digikey = digikey_backend

    def _delegate(self) -> FootprintBackend:
        if self._digikey is None:
            from silkrein.parts.footprints.digikey import DigiKeyBackend
            self._digikey = DigiKeyBackend()
        return self._digikey

    def available(self) -> tuple[bool, str]:
        """Usable when the DigiKey delegate has credentials.

        The offline ``ul_bundle`` adoption path doesn't need credentials and
        is always usable — but ``available()`` can't see the per-call
        ``extra`` dict, so it reports on the online (default) path. Callers
        passing a local bundle can ignore an ``available()==False`` here; the
        bundle path is checked directly in ``fetch``.
        """
        avail, why = self._delegate().available()
        if avail:
            return (True, "Ultra Librarian via DigiKey distributor integration")
        return (
            False,
            "Ultra Librarian online path needs DigiKey credentials "
            f"({why}); or pass extra={{'ul_bundle': <dir-or-zip>}} to adopt "
            "a pre-downloaded UL bundle offline (no key required)",
        )

    def fetch(self, query: FootprintQuery, out_dir: Path) -> FootprintArtifact:
        """Materialize a UL bundle for ``query`` into ``out_dir``.

        Never raises on normal-failure paths — returns ``ok=False`` with a
        structured ``reason`` naming both the online and offline routes.
        """
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        bundle = (query.extra or {}).get("ul_bundle")
        if bundle:
            return self._adopt_local_bundle(query, Path(bundle), out_dir)

        # Online path: delegate to DigiKey's UL-bundle extraction, then
        # re-stamp the source so provenance attributes it to Ultra Librarian
        # (the actual data origin) reached *through* DigiKey.
        delegate = self._delegate()
        avail, why = delegate.available()
        if not avail:
            return FootprintArtifact(
                ok=False, source=self.name,
                reason=(
                    "no UL bundle path available: online route needs DigiKey "
                    f"credentials ({why}); offline route needs "
                    "extra={'ul_bundle': <dir-or-zip>}"
                ),
            )
        art = delegate.fetch(query, out_dir)
        # Keep the DigiKey diagnostics but mark the conceptual source.
        meta = dict(art.raw_metadata or {})
        meta["via"] = "digikey"
        meta["ul_origin"] = "ultralibrarian"
        return FootprintArtifact(
            ok=art.ok,
            source=self.name,
            kicad_mod_path=art.kicad_mod_path,
            symbol_path=art.symbol_path,
            step_path=art.step_path,
            raw_metadata=meta,
            reason=art.reason,
        )

    # -- offline bundle adoption --------------------------------------------

    def _adopt_local_bundle(
        self, query: FootprintQuery, bundle: Path, out_dir: Path,
    ) -> FootprintArtifact:
        """Walk a local UL bundle (dir or .zip) and copy its KiCad files out.

        UL bundle layout varies (``KiCADv6/footprints.pretty/X.kicad_mod``,
        ``KiCad/X.kicad_mod``, a flat dir, ...). We don't hard-code a path:
        walk for the first file of each suffix we care about; of several
        footprints the nominal one (:mod:`.ul_variant`, #576). A file of the
        bundle that sits at an output path is kept, never written (SR-3071).
        """
        if not bundle.exists():
            return FootprintArtifact(
                ok=False, source=self.name,
                raw_metadata={"ul_bundle": str(bundle)},
                reason=f"ul_bundle path does not exist: {bundle}",
            )

        if bundle.is_file() and bundle.suffix.lower() == ".zip":
            found = self._scan_zip(bundle)
        elif bundle.is_dir():
            found = self._scan_dir(bundle)
        else:
            return FootprintArtifact(
                ok=False, source=self.name,
                raw_metadata={"ul_bundle": str(bundle)},
                reason=(
                    f"ul_bundle must be a directory or .zip, got {bundle} "
                    f"(suffix {bundle.suffix!r})"
                ),
            )

        if not found.get(".kicad_mod"):
            return FootprintArtifact(
                ok=False, source=self.name,
                raw_metadata={"ul_bundle": str(bundle),
                              "found_types": sorted(found)},
                reason=(
                    f"UL bundle {bundle} has no .kicad_mod "
                    f"(found: {sorted(found) or 'nothing'})"
                ),
            )

        stem = _safe_stem(query.part_number)
        originals = bundle_inodes(bundle)
        warnings: list[str] = list(found.pop("notes", []))
        kicad_mod_dst = out_dir / f"{stem}.pretty" / f"{stem}.kicad_mod"
        in_place = is_original(kicad_mod_dst, originals)
        kicad_mod_dst = self._place_member(
            found, ".kicad_mod", kicad_mod_dst, originals, warnings, query)
        symbol_dst = step_dst = None
        if found.get(".kicad_sym"):
            symbol_dst = out_dir / f"{stem}.kicad_sym"
            symbol_dst = self._place_member(
                found, ".kicad_sym", symbol_dst, originals, warnings, query)
        # UL ships either .step or .stp — prefer .step.
        step_suffix = ".step" if found.get(".step") else ".stp"
        if found.get(step_suffix) is not None:
            step_dst = out_dir / f"{stem}.step"
            step_dst = self._place_member(
                found, step_suffix, step_dst, originals, warnings, query)

        return FootprintArtifact(
            ok=True, source=self.name,
            kicad_mod_path=kicad_mod_dst,
            symbol_path=symbol_dst,
            step_path=step_dst,
            raw_metadata={
                "ul_bundle": str(bundle),
                "mode": "local_bundle",
                "member_kicad_mod": _member_name(found[".kicad_mod"]),
                # True when out_dir makes the output path a file of the bundle.
                "adopted_in_place": in_place,
                "bundle_files_used": [
                    str(p) for p in found.values() if not isinstance(p, tuple)],
                "warnings": warnings,
            },
        )

    @staticmethod
    def _scan_dir(root: Path) -> dict[str, Any]:
        """One filesystem path per suffix under ``root`` (recursive)."""
        files = bundle_files(root)
        found: dict[str, Any] = {}
        for p in files:
            suf = p.suffix.lower()
            if suf in _BUNDLE_SUFFIXES and suf not in found:
                found[suf] = p
        sym = found.get(".kicad_sym")
        text = sym.read_text(encoding="utf-8", errors="replace") if sym else None
        pick, notes = pick_footprint_member([str(p) for p in files], text)
        if pick is not None:
            found[".kicad_mod"] = Path(pick)
            found["notes"] = notes
        return found

    @staticmethod
    def _scan_zip(zip_path: Path) -> dict[str, Any]:
        """One ZIP member per suffix in ``zip_path`` (returns (zip, member))."""
        found: dict[str, Any] = {}
        with zipfile.ZipFile(zip_path) as zf:
            members = sorted(zf.namelist())
            for member in members:
                suf = Path(member).suffix.lower()
                if suf in _BUNDLE_SUFFIXES and suf not in found:
                    found[suf] = (zip_path, member)
            sym = found.get(".kicad_sym")
            text = zf.read(sym[1]).decode("utf-8", "replace") if sym else None
        pick, notes = pick_footprint_member(members, text)
        if pick is not None:
            found[".kicad_mod"] = (zip_path, pick)
            found["notes"] = notes
        return found

    @classmethod
    def _place_member(
        cls, found: dict[str, Any], suffix: str, dst: Path,
        originals: set[tuple[int, int]], warnings: list[str], query: FootprintQuery,
    ) -> Path:
        """Write the found member to ``dst``, or take what is there when that is
        the member itself or another file of the bundle. The caller's own file
        is not rewritten even with equal bytes: its mtime is theirs too. Nor is any
        other file that is not ours; the member then goes beside it (#59).
        The file to name."""
        if not is_original(dst, originals):
            whose = {"part": query.part_number, "manufacturer": query.manufacturer}
            dst = cls._write_member(found[suffix], choose(dst, **whose, notes=warnings))
            record(dst, **whose)
            return dst
        if dst.read_bytes() != Path(found[suffix]).read_bytes():
            warnings.append(
                f"{dst} is another file of the bundle: it was not overwritten "
                f"with member {_member_name(found[suffix])!r} and is the one "
                f"adopted — choose an out_dir outside the bundle to get the member")
            found[suffix] = dst
        return dst

    @staticmethod
    def _write_member(src: Any, dst: Path) -> Path:
        """Copy a found member (filesystem Path or (zip, member)) to ``dst``."""
        dst.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(src, tuple):
            zip_path, member = src
            with zipfile.ZipFile(zip_path) as zf:
                dst.write_bytes(zf.read(member))
        else:
            dst.write_bytes(Path(src).read_bytes())
        return dst


def _member_name(src: Any) -> str:
    """Display name of a found member (filesystem Path or (zip, member))."""
    if isinstance(src, tuple):
        return src[1]
    return Path(src).name


def _safe_stem(part_number: str) -> str:
    import re
    return re.sub(r"[^A-Za-z0-9_-]+", "_", part_number or "").strip("_") or "part"


__all__ = [
    "UltraLibrarianBackend",
]

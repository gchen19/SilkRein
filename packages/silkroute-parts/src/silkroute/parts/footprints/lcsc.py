"""LCSC / EasyEDA footprint backend (wraps the ``easyeda2kicad`` PyPI package).

Concrete implementation of :class:`FootprintBackend` that pulls a part's
symbol + footprint + 3D model from EasyEDA's public component API and
converts them to KiCad format via the maintained ``easyeda2kicad`` library.

No API key required — EasyEDA's component endpoint is public. LCSC catalog
covers ~500k parts including Microchip / Infineon / AMD parts that our
manufacturer-direct datasheet resolver can't handle (URLs gated behind
revision suffixes or HTML portals).

Resolution order:
  1. If ``query.part_number`` looks like an LCSC ID (``C\\d+``) — use it directly.
  2. Otherwise, call EasyEDA's ``search_jlcpcb_components(keyword=mpn)`` and
     take the hit whose model number is the ordered one (packing codes aside),
     the asked ``manufacturer`` first. A hit for another order code is another
     package as often as not, so it is named as a candidate, not taken (#576).
  3. ``get_cad_data_of_component(lcsc_id)`` → convert → write files.

This module is a thin wrapper — see ``easyeda2kicad`` source for actual
conversion details. We delegate everything heavy and just glue the
``FootprintBackend`` protocol on top.

EasyEDA's symbols and footprints are community drawings: nobody at the
manufacturer checked them.
"""
from __future__ import annotations

import contextlib
import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from silkroute.parts.footprints.backends import FootprintArtifact, FootprintBackend, FootprintQuery
from silkroute.parts.footprints.library import attr_from_pads, upgrade_saved_footprint
from silkroute.parts.footprints.mpn_match import NameMatch, rank, same_order_code
from silkroute.parts.footprints.supply_cassette import cassette_available, supply_cassette
from silkroute.parts.footprints.vendor_aliases import WIRELESS_MFG_ALIASES

_SEARCH_PAGE = 10
_MAX_CANDIDATES = 6

_LCSC_ID_RE = re.compile(r"^C\d+$", re.IGNORECASE)


def _looks_like_lcsc_id(s: str) -> bool:
    """Return True if ``s`` matches the LCSC ID format (``C\\d+``).

    LCSC IDs are short — typical range C1..C1000000-ish. Anything starting
    with C followed only by digits is treated as already-resolved; no
    search needed.
    """
    return bool(_LCSC_ID_RE.match(s.strip()))


@dataclass
class _SearchHit:
    """One LCSC search match — fields we care about from the API response."""
    lcsc_id: str
    name: str             # typically "manufacturer mpn" like "TI LM358P"
    package: str
    description: str
    model: str = ""       # the manufacturer's number, "LM358DR"
    brand: str = ""

    def order_code(self, mpn: str) -> NameMatch | None:
        """How the hit's own number matches ``mpn``. A hit without a ``model``
        has it as one word of its name."""
        words = [self.model] if self.model else self.name.split()
        found = [m for w in words if (m := same_order_code(w, mpn)) is not None]
        return min(found, key=rank) if found else None

    def label(self) -> str:
        """``LM358DR (Texas Instruments, SOIC-8, C7950)``"""
        about = ", ".join(x for x in (self.brand, self.package, self.lcsc_id) if x)
        return f"{self.model or self.name or '?'} ({about})"


def _parse_search_results(raw: dict) -> list[_SearchHit]:
    """Normalize EasyEDA's ``search_jlcpcb_components`` response into hits.

    Defensive against API shape drift: only requires ``results[*].lcsc``
    to be present; other fields fall back to empty strings if missing.
    """
    if not isinstance(raw, dict):
        return []
    results = raw.get("results") or []
    hits: list[_SearchHit] = []
    for r in results:
        if not isinstance(r, dict):
            continue
        lcsc = r.get("lcsc")
        if not lcsc:
            continue
        hits.append(_SearchHit(
            lcsc_id=str(lcsc),
            name=str(r.get("name") or ""),
            package=str(r.get("package") or ""),
            description=str(r.get("description") or ""),
            model=str(r.get("model") or ""),
            brand=str(r.get("brand") or ""),
        ))
    return hits


_MFG_ALIASES: dict[str, list[str]] = {
    "texas instruments": ["texas", "ti"],
    "stmicroelectronics": ["stmicroelectronics", "stm", "st"],
    "on semi": ["on semi", "onsemi", "onsemiconductor", "on"],
    "on semiconductor": ["on semi", "onsemi", "on"],
    "nxp": ["nxp", "freescale"],
    "diodes inc": ["diodes"],
    "diodes incorporated": ["diodes"],
    "analog devices": ["analog devices", "adi", "linear tech"],
    "microchip": ["microchip", "atmel"],
    "infineon": ["infineon", "ifx"],
    "xilinx": ["xilinx", "amd", "ds181"],
    "amd": ["amd", "xilinx"],
    "maxim": ["maxim", "max"],
}
# Radio-silicon vendors live in one shared source (see vendor_aliases.py).
_MFG_ALIASES.update(WIRELESS_MFG_ALIASES)


def _manufacturer_needles(manufacturer: str) -> list[str]:
    """Expand a manufacturer string into a list of search needles.

    EasyEDA's ``name`` field encodes the manufacturer at the start using a
    mix of full names ("MICROCHIP") and abbreviations ("TI", "ST", "ON").
    To handle both, we try the canonical aliases first, then fall back to
    every word of the input string. Case-insensitive throughout.
    """
    if not manufacturer:
        return []
    canonical = manufacturer.lower().strip()
    if canonical in _MFG_ALIASES:
        return [n.lower() for n in _MFG_ALIASES[canonical]]
    # Fallback: every word of the manufacturer string is a candidate needle.
    return [w for w in canonical.split() if w]


def _rank_for_manufacturer(
    hits: list[_SearchHit], manufacturer: Optional[str],
) -> list[_SearchHit]:
    """Re-order ``hits`` so the entries matching ``manufacturer`` come first.

    Tries multiple needles per manufacturer (full name + abbreviations like
    "TI" / "ST" / "ADI") since EasyEDA uses both forms inconsistently. A
    hit is considered a match if ANY needle starts its ``brand`` or its
    ``name`` field. Stable for ties — input order preserved within matched
    / unmatched groups.
    """
    if not manufacturer or not hits:
        return hits
    matched = [h for h in hits if _made_by(h, manufacturer)]
    unmatched = [h for h in hits if not _made_by(h, manufacturer)]
    return matched + unmatched


def _made_by(hit: _SearchHit, manufacturer: str) -> bool:
    """Is ``manufacturer`` the hit's brand, or the first word(s) of its name?"""
    needles = _manufacturer_needles(manufacturer)

    def starts(text: str) -> bool:
        # Only AT THE START: "ti" is in "Diodes" and "Hitachi" too.
        low = text.lower()
        return any(low == n or low.startswith(n + " ") for n in needles)

    return starts(hit.brand) or starts(hit.name)


@contextlib.contextmanager
def _swallowed_errors() -> Iterator[list[str]]:
    """What ``easyeda2kicad`` logs as an error while it returns "nothing found":
    it catches ``URLError`` itself, so a dead network looked like an unknown part."""
    said: list[str] = []

    class _Listen(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            said.append(record.getMessage())

    listen, root = _Listen(level=logging.ERROR), logging.getLogger()
    root.addHandler(listen)
    try:
        yield said
    finally:
        root.removeHandler(listen)


class LCSCBackend:
    """``FootprintBackend`` implementation backed by LCSC / EasyEDA.

    Conforms to the runtime-checkable :class:`FootprintBackend` Protocol.
    Holds a lazy reference to ``easyeda2kicad.EasyedaApi`` so importing
    this module is free when the user doesn't actually call ``fetch``.

    ``use_cache=True`` (default) tells ``easyeda2kicad`` to cache API
    responses under ``.easyeda_cache/`` — repeated calls for the same
    LCSC ID become free after the first fetch.
    """

    name: str = "lcsc"

    def __init__(self, *, use_cache: bool = True):
        self._use_cache = use_cache
        self._api: Any = None  # lazy: real type is easyeda2kicad.EasyedaApi

    def _ensure_api(self) -> Any:
        if self._api is None:
            # Lazy import: keeps the backend module importable even when
            # easyeda2kicad isn't installed (caller gets a clean failure
            # from ``available()`` instead of a startup-time ImportError).
            from easyeda2kicad import EasyedaApi  # type: ignore[import-not-found]
            self._api = EasyedaApi(use_cache=self._use_cache)
        return self._api

    @cassette_available("lcsc")
    def available(self) -> tuple[bool, str]:
        """Is ``easyeda2kicad`` installed? Doesn't actually hit the network
        — checking real reachability requires a live API call, which we
        don't want as a side effect of "is this backend usable"."""
        try:
            import easyeda2kicad  # noqa: F401
        except ImportError:
            return (
                False,
                "easyeda2kicad not installed; run "
                "`pip install easyeda2kicad` or `pip install kicad-mcp[lcsc]`",
            )
        return (True, f"easyeda2kicad available (use_cache={self._use_cache})")

    @supply_cassette("lcsc")
    def resolve_lcsc_id(
        self, query: FootprintQuery,
    ) -> tuple[Optional[str], dict]:
        """Resolve ``query.part_number`` to an LCSC ID.

        Returns ``(lcsc_id, meta)`` — meta carries diagnostics
        (``"source"`` is ``"direct"`` for verbatim LCSC IDs or ``"search"``
        for MPN search; ``"matched_name"`` is the chosen hit's full name).
        ``lcsc_id`` is ``None`` when no match could be made: ``refused`` and
        ``candidates`` name the hits that are other order codes, ``error`` with
        ``network_error`` says the search did not run (#576).

        Several words (``"10k 0603"``) are a keyword search, not an order code:
        the first hit is returned with ``keyword`` set, and :meth:`fetch` takes
        no CAD from it.
        """
        pn = (query.part_number or "").strip()
        if not pn:
            return (None, {"error": "empty part_number"})

        if _looks_like_lcsc_id(pn):
            return (pn.upper(), {"source": "direct"})

        try:
            hits, meta = self._search(pn)
        except Exception as exc:  # noqa: BLE001 — surface network errors as meta
            return (None, {"source": "search", "error": str(exc),
                           "network_error": True})
        if not hits:
            return (None, meta)

        ranked = _rank_for_manufacturer(hits, query.manufacturer)
        proven = [(m, h) for h in ranked if (m := h.order_code(pn)) is not None]
        keyword = len(pn.split()) > 1 and not proven
        if not proven and not keyword:
            named = [h.label() for h in ranked[:_MAX_CANDIDATES]]
            return (None, {
                **meta, "candidates": named,
                "refused": f"no exact part-number match; LCSC lists {', '.join(named)}"})

        # The asked maker first, then the closer number; the API's order settles ties.
        def order(pair: tuple[NameMatch, _SearchHit]) -> tuple[bool, tuple[int, int]]:
            ours = not query.manufacturer or _made_by(pair[1], query.manufacturer)
            return (not ours, rank(pair[0]))

        how, best = min(proven, key=order) if proven else (None, ranked[0])
        return (
            best.lcsc_id,
            {
                **meta,
                "matched_name": best.name or best.model,
                "matched_package": best.package,
                **({"matched_model": best.model} if best.model else {}),
                **({"matched_brand": best.brand} if best.brand else {}),
                **({"match_quality": how.quality} if how else {"keyword": True}),
                **_match_notes(best, [h for _m, h in proven], query.manufacturer),
            },
        )

    def _search(self, pn: str) -> tuple[list[_SearchHit], dict]:
        """The hits for ``pn``, reading on past the first page only while none
        of them is the ordered number."""
        hits: list[_SearchHit] = []
        meta: dict[str, Any] = {"source": "search", "hits": 0, "total": 0}
        for page in (1, 2, 3):
            with _swallowed_errors() as said:
                raw = self._ensure_api().search_jlcpcb_components(
                    keyword=pn, page=page, page_size=_SEARCH_PAGE,
                )
            found = _parse_search_results(raw)
            if said and not found:
                if not hits:
                    meta |= {"error": "; ".join(said), "network_error": True}
                break
            known = {h.lcsc_id for h in hits}
            hits += [h for h in found if h.lcsc_id not in known]
            meta["total"] = raw.get("total", len(hits)) if isinstance(raw, dict) else 0
            if (len(found) < _SEARCH_PAGE or len(pn.split()) > 1
                    or any(h.order_code(pn) for h in hits)):
                break
        meta["hits"] = len(hits)
        return hits, meta

    def fetch(self, query: FootprintQuery, out_dir: Path) -> FootprintArtifact:
        """Fetch + convert + write KiCad files for ``query`` into ``out_dir``.

        On success, returns a :class:`FootprintArtifact` with both
        ``kicad_mod_path`` and ``symbol_path`` populated. On any failure
        (no match, API call failed, conversion error) returns
        ``ok=False`` with a structured ``reason`` — never raises on
        normal-failure paths.
        """
        avail, reason = self.available()
        if not avail:
            return FootprintArtifact(ok=False, source=self.name, reason=reason)

        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        lcsc_id, meta = self.resolve_lcsc_id(query)
        if lcsc_id is None:
            return FootprintArtifact(
                ok=False, source=self.name,
                raw_metadata=meta,
                reason=(
                    f"no LCSC match for part {query.part_number!r}"
                    + (f" (mfg {query.manufacturer!r})" if query.manufacturer else "")
                    + (": the search did not run: " if meta.get("network_error")
                       else ": " if meta.get("error") or meta.get("refused") else "")
                    + str(meta.get("error") or meta.get("refused") or "")
                ),
            )
        if meta.get("keyword"):
            return FootprintArtifact(
                ok=False, source=self.name, raw_metadata=meta,
                reason=(f"no LCSC match for part {query.part_number!r}: it is a "
                        f"keyword search, and its first hit "
                        f"{meta.get('matched_name')!r} is not proven to be the part"),
            )

        # --- pull CAD data --------------------------------------------------
        try:
            with _swallowed_errors() as said:
                cad = self._ensure_api().get_cad_data_of_component(lcsc_id)
        except Exception as exc:  # noqa: BLE001
            return FootprintArtifact(
                ok=False, source=self.name,
                raw_metadata={**meta, "lcsc_id": lcsc_id, "error": str(exc)},
                reason=f"EasyEDA API call for {lcsc_id} failed: {exc}",
            )
        if not cad and said:
            return FootprintArtifact(
                ok=False, source=self.name,
                raw_metadata={**meta, "lcsc_id": lcsc_id, "error": "; ".join(said),
                              "network_error": True},
                reason=f"EasyEDA API call for {lcsc_id} failed: {'; '.join(said)}",
            )
        if not cad:
            return FootprintArtifact(
                ok=False, source=self.name,
                raw_metadata={**meta, "lcsc_id": lcsc_id},
                reason=f"EasyEDA returned empty CAD data for {lcsc_id} "
                       f"(LCSC ID may not exist or carry CAD models)",
            )

        # --- convert + write ----------------------------------------------
        # Lazy import the conversion helpers to keep test-time import lean.
        from easyeda2kicad import (  # type: ignore[import-not-found]
            EasyedaFootprintImporter,
            EasyedaSymbolImporter,
            ExporterFootprintKicad,
            ExporterSymbolKicad,
        )

        sym_path = out_dir / f"{lcsc_id}.kicad_sym"
        fp_dir = out_dir / f"{lcsc_id}.pretty"
        fp_dir.mkdir(exist_ok=True)
        fp_path = fp_dir / f"{lcsc_id}.kicad_mod"
        model_3d_dir = out_dir / "3dmodels"

        try:
            ee_sym = EasyedaSymbolImporter(cad).get_symbol()
            ExporterSymbolKicad(ee_sym).save_to_lib(
                str(sym_path), "kicad_mcp_lcsc", overwrite=True,
            )
        except Exception as exc:  # noqa: BLE001
            return FootprintArtifact(
                ok=False, source=self.name,
                raw_metadata={**meta, "lcsc_id": lcsc_id},
                reason=f"symbol conversion failed for {lcsc_id}: {exc}",
            )

        try:
            ee_fp = EasyedaFootprintImporter(cad).get_footprint()
            ExporterFootprintKicad(ee_fp).export(
                str(fp_path), str(model_3d_dir),
            )
        except Exception as exc:  # noqa: BLE001
            # Footprint conversion failed but symbol was written — partial
            # success.  Surface that explicitly so the caller can decide
            # whether to keep the symbol.
            return FootprintArtifact(
                ok=False, source=self.name,
                symbol_path=sym_path,
                raw_metadata={**meta, "lcsc_id": lcsc_id},
                reason=(
                    f"footprint conversion failed for {lcsc_id}: {exc} "
                    f"(symbol was written to {sym_path})"
                ),
            )

        # --- normalise the generated footprint (SR-494) ----------------------
        # easyeda2kicad writes the KiCad-5 ``(module …)`` form and EasyEDA's own
        # smd/tht flag, which can contradict the part's pads. Both are wrong for
        # our consumers: the authoring emitter requires ``(footprint …)`` and
        # refuses a legacy block, and a bogus ``through_hole`` attr misclassifies
        # an SMD part in pick-and-place / assembly output. Fix both here so a
        # part that ``generate_part`` reports as ok is actually usable.
        fmt_warning = _normalize_generated_footprint(fp_path)
        _name_the_package(fp_path, ee_fp)

        # --- 3D model (best-effort) ---------------------------------------
        # ``ExporterFootprintKicad.export`` above only writes the footprint's
        # ``(model …)`` *reference* — it does NOT download the actual STEP/WRL.
        # easyeda2kicad does that through a separate importer, which we mirror
        # here so LCSC parts carry a real 3D model. Never fatal: a missing or
        # broken model must not sink a fetch whose symbol+footprint succeeded.
        step_path: Optional[Path] = None
        model_warning: Optional[str] = None
        try:
            from easyeda2kicad.easyeda.easyeda_importer import (  # type: ignore[import-not-found]
                Easyeda3dModelImporter,
            )
            from easyeda2kicad.kicad.export_kicad_3d_model import (  # type: ignore[import-not-found]
                Exporter3dModelKicad,
            )

            model_3d = Easyeda3dModelImporter(
                easyeda_cp_cad_data=cad,
                download_raw_3d_model=True,
                api=self._ensure_api(),
            ).output
            exporter = Exporter3dModelKicad(model_3d=model_3d)
            if exporter.output is not None:
                model_3d_dir.mkdir(parents=True, exist_ok=True)
                exporter.export(output_dir=str(model_3d_dir), overwrite=True)
                cand = model_3d_dir / f"{exporter.output.name}.step"
                if cand.is_file():
                    step_path = cand
                else:
                    model_warning = "3D model exported but no .step produced (WRL only?)"
            else:
                model_warning = f"no 3D model available on EasyEDA for {lcsc_id}"
        except Exception as exc:  # noqa: BLE001 — 3D is a bonus, never fatal
            model_warning = f"3D model fetch failed for {lcsc_id}: {exc}"

        return FootprintArtifact(
            ok=True, source=self.name,
            kicad_mod_path=fp_path,
            symbol_path=sym_path,
            step_path=step_path,
            raw_metadata={
                **meta,
                "lcsc_id": lcsc_id,
                "title": cad.get("title"),
                "description": cad.get("description"),
                "uuid": cad.get("uuid"),
                **({"model_3d_note": model_warning} if model_warning else {}),
                **({"footprint_format_note": fmt_warning} if fmt_warning else {}),
            },
        )


def _match_notes(
    best: _SearchHit, proven: list[_SearchHit], manufacturer: str | None,
) -> dict[str, list[str]]:
    """``{"warnings": [...]}`` for what an exact number still leaves open."""
    notes = []
    if manufacturer and not _made_by(best, manufacturer):
        notes.append(
            f"LCSC lists no {manufacturer} part under this number; taken: {best.label()}")
    packages = sorted({h.package for h in proven if h.package})
    if len(packages) > 1:
        notes.append(
            f"LCSC sells this number in several packages ({', '.join(packages)}); "
            f"taken: {best.label()} — check the package")
    return {"warnings": notes} if notes else {}


# A pad's number (quoted, or bare in the KiCad-5 form) and its type word.
_PAD_RE = re.compile(r'\(pad\s+(?:"((?:[^"\\]|\\.)*)"|([^\s()"]+))\s+(\w+)')


def _derive_attr(text: str) -> Optional[str]:
    """The ``attr`` a footprint's pads actually justify, or None to leave it be.

    :func:`~.library.mount_from_pads` over the file's pads: a USB-C receptacle's
    plated shell legs, a QFN's thermal vias or an unnumbered mechanical hole do
    not make an SMD part through-hole (SR-3047). A footprint with nothing soldered
    (no pads, NPTH only) gets no opinion.

    Nor does one whose every SMD number is drilled too, so the file's own flag
    stands (:func:`~.library.attr_from_pads`).
    """
    return attr_from_pads(
        (quoted or bare, kind) for quoted, bare, kind in _PAD_RE.findall(text))


def _rewrite_attr(text: str, want: str) -> str:
    """Set the footprint's ``(attr …)`` to ``want``, preserving other attr flags.

    KiCad's ``attr`` node is a flag list (``(attr smd exclude_from_pos_files)``);
    only the mount-type token may be replaced, never the whole node.
    """
    mount = {"smd", "through_hole", "virtual"}

    def repl(m: re.Match) -> str:
        flags = m.group(1).split()
        rest = [f for f in flags if f not in mount]
        return "(attr " + " ".join([want, *rest]) + ")"

    new, n = re.subn(r"\(attr ([^)]*)\)", repl, text, count=1)
    if n:
        return new
    # No attr node at all — add one after the (layer …) line, where KiCad puts it.
    return re.sub(r'(\(layer "[^"]*"\)\n)', rf"\1\t(attr {want})\n", text, count=1)


def _name_the_package(fp_path: Path, ee_fp: Any) -> None:
    """Write EasyEDA's name for the package (``SOIC-8_L4.9-W3.9-P1.27-LS6.0-BL``)
    into the file. The upgrade names it after the file, ``C7950``, and nobody can
    then tell which package reference it has to agree with (#576). KiCad itself
    goes by the file name."""
    package = getattr(getattr(ee_fp, "info", None), "name", None)
    if not isinstance(package, str) or not package.strip():
        return
    name = re.sub(r'["\\():/\s]+', "_", package.strip())
    try:
        text = fp_path.read_text(encoding="utf-8")
        fp_path.write_text(re.sub(
            r'\A(\s*\(footprint\s+)"[^"]*"', lambda m: f'{m[1]}"{name}"', text), encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return


def _normalize_generated_footprint(fp_path: Path) -> Optional[str]:
    """Bring an ``easyeda2kicad``-generated ``.kicad_mod`` up to spec (SR-494).

    1. Legacy ``(module …)`` → current ``(footprint …)``
       (:func:`~.library.upgrade_saved_footprint`: this file only, its
       neighbours in the ``.pretty`` may be the user's own, SR-3047).
    2. ``(attr …)`` mount type derived from the pads actually present, instead
       of EasyEDA's own flag.

    Returns a warning string when something could not be normalised (so the
    caller can surface it), else ``None``. Never raises: a formatting problem
    must not sink a fetch whose symbol + footprint were written.
    """
    note = upgrade_saved_footprint(fp_path)
    try:
        text = fp_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return f"could not read generated footprint {fp_path.name}: {exc}"

    want = _derive_attr(text)
    if want:
        current = re.search(r"\(attr ([^)]*)\)", text)
        if not current or want not in current.group(1).split():
            try:
                fp_path.write_text(_rewrite_attr(text, want), encoding="utf-8")
            except OSError as exc:  # noqa: BLE001
                note = (note or "") + f"; could not rewrite attr: {exc}"
    return note


__all__ = [
    "LCSCBackend",
]

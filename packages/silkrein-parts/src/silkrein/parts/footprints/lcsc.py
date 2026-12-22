"""LCSC / EasyEDA footprint backend (runs the ``easyeda2kicad`` PyPI package).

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

``easyeda2kicad`` does the downloading and the conversion, in a process of its own: it is
AGPL-3.0, so nothing here imports it. :mod:`.easyeda_process` is the program that does, and
JSON is all that passes between the two (#600).

EasyEDA's symbols and footprints are community drawings: nobody at the
manufacturer checked them.
"""
from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from silkrein.parts.footprints.backends import FootprintArtifact, FootprintBackend, FootprintQuery
from silkrein.parts.footprints.library import attr_from_pads, upgrade_saved_footprint
from silkrein.parts.footprints.mpn_match import NameMatch, rank, same_order_code
from silkrein.parts.footprints.supply_cassette import cassette_available, supply_cassette
from silkrein.parts.footprints.vendor_aliases import WIRELESS_MFG_ALIASES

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


#: The program that runs ``easyeda2kicad``, and how long it may take over one part.
_EASYEDA_PROGRAM = Path(__file__).with_name("easyeda_process.py")
_EASYEDA_TIMEOUT_S = 300


class LCSCBackend:
    """``FootprintBackend`` implementation backed by LCSC / EasyEDA.

    Conforms to the runtime-checkable :class:`FootprintBackend` Protocol.
    ``use_cache=True`` (default) tells ``easyeda2kicad`` to cache API
    responses under ``.easyeda_cache/`` — repeated calls for the same
    LCSC ID become free after the first fetch.
    """

    name: str = "lcsc"

    def __init__(self, *, use_cache: bool = True):
        self._use_cache = use_cache

    def _ask(self, **request: Any) -> dict:
        """One question to :mod:`.easyeda_process`; its ``error`` is raised."""
        # -P: this folder must not be on the program's path, it has a parse.py and more
        done = subprocess.run(
            [sys.executable, "-P", str(_EASYEDA_PROGRAM)], text=True, encoding="utf-8",
            input=json.dumps({**request, "use_cache": self._use_cache}),
            capture_output=True, check=False, timeout=_EASYEDA_TIMEOUT_S)
        try:
            return json.loads(done.stdout)
        except ValueError:
            last = (done.stderr.strip().splitlines() or ["it said nothing"])[-1]
            return {"error": f"easyeda2kicad stopped with code {done.returncode}: {last}"}

    @cassette_available("lcsc")
    def available(self) -> tuple[bool, str]:
        """Is ``easyeda2kicad`` installed? Doesn't actually hit the network
        — checking real reachability requires a live API call, which we
        don't want as a side effect of "is this backend usable"."""
        if importlib.util.find_spec("easyeda2kicad") is None:
            return (
                False,
                "easyeda2kicad not installed; run "
                "`pip install easyeda2kicad` or `pip install -e './kicad_mcp[lcsc]'`",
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
            got = self._ask(do="search", keyword=pn, page=page, page_size=_SEARCH_PAGE)
            if got.get("error"):
                raise RuntimeError(got["error"])
            raw, said = got["found"], got["said"]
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

        # --- download, convert, write ----------------------------------------
        sym_path = out_dir / f"{lcsc_id}.kicad_sym"
        fp_dir = out_dir / f"{lcsc_id}.pretty"
        fp_dir.mkdir(exist_ok=True)
        fp_path = fp_dir / f"{lcsc_id}.kicad_mod"
        meta = {**meta, "lcsc_id": lcsc_id}
        try:
            got = self._ask(do="fetch", lcsc_id=lcsc_id, out_dir=str(out_dir))
        except (OSError, subprocess.SubprocessError) as exc:
            got = {"error": str(exc)}
        if why := _failure(got, lcsc_id, sym_path):
            reason, more = why
            return FootprintArtifact(
                ok=False, source=self.name, reason=reason, raw_metadata={**meta, **more},
                symbol_path=sym_path if got.get("failed") == "footprint" else None)

        # --- normalise the generated footprint (SR-494) ----------------------
        # easyeda2kicad writes the KiCad-5 ``(module …)`` form and EasyEDA's own
        # smd/tht flag, which can contradict the part's pads. Both are wrong for
        # our consumers: the authoring emitter requires ``(footprint …)`` and
        # refuses a legacy block, and a bogus ``through_hole`` attr misclassifies
        # an SMD part in pick-and-place / assembly output. Fix both here so a
        # part that ``generate_part`` reports as ok is actually usable.
        fmt_warning = _normalize_generated_footprint(fp_path)
        _name_the_package(fp_path, got.get("package"))

        return FootprintArtifact(
            ok=True, source=self.name,
            kicad_mod_path=fp_path,
            symbol_path=sym_path,
            step_path=Path(got["step"]) if got.get("step") else None,
            raw_metadata={
                **meta,
                **got["cad"],
                **({"model_3d_note": got["model_note"]} if got.get("model_note") else {}),
                **({"footprint_format_note": fmt_warning} if fmt_warning else {}),
            },
        )


def _failure(got: dict, lcsc_id: str, sym_path: Path) -> tuple[str, dict] | None:
    """The reason and the metadata when :mod:`.easyeda_process` brought no footprint."""
    error, step = got.get("error"), got.get("failed")
    if step == "symbol":
        return f"symbol conversion failed for {lcsc_id}: {error}", {}
    if step == "footprint":
        return (f"footprint conversion failed for {lcsc_id}: {error} "
                f"(symbol was written to {sym_path})"), {}
    if error is not None:
        return f"EasyEDA API call for {lcsc_id} failed: {error}", {"error": error}
    if got["cad"]:
        return None
    if said := "; ".join(got["said"]):
        return (f"EasyEDA API call for {lcsc_id} failed: {said}",
                {"error": said, "network_error": True})
    return (f"EasyEDA returned empty CAD data for {lcsc_id} "
            f"(LCSC ID may not exist or carry CAD models)"), {}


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


def _name_the_package(fp_path: Path, package: str | None) -> None:
    """Write EasyEDA's name for the package (``SOIC-8_L4.9-W3.9-P1.27-LS6.0-BL``)
    into the file. The upgrade names it after the file, ``C7950``, and nobody can
    then tell which package reference it has to agree with (#576). KiCad itself
    goes by the file name."""
    if not package or not package.strip():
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

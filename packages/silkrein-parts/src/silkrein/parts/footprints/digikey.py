"""DigiKey footprint backend with Ultra Librarian CAD-bundle extraction.

Concrete implementation of :class:`FootprintBackend` that resolves an MPN
to a DigiKey part number via DigiKey's Product Search V4 API, then pulls
the Ultra Librarian CAD bundle (zipped ``.kicad_sym`` + ``.kicad_mod`` +
``.step``) from the part's ``/media`` endpoint and extracts the KiCad files.

The last source of :func:`kicad_mcp.extraction.generate_part`, and an opt-in
one (``allow_digikey_fallback``): asked when no database, checkpoint or
datasheet gave the part.

Resolution order:

  1. ``query.part_number`` is searched via ``POST /products/v4/search/keyword``.
     Manufacturer-aware ranking promotes hits matching ``query.manufacturer``.
  2. ``GET /products/v4/search/{DigiKeyPartNumber}/media`` lists media links;
     we filter for a CAD/EDA/Ultra-Librarian entry.
  3. The bundle URL is fetched as a ZIP; we walk it for any ``.kicad_mod`` /
     ``.kicad_sym`` regardless of folder layout (UL bundles vary).

Pure stdlib — uses :mod:`urllib`, :mod:`json`, :mod:`zipfile`. We deliberately
avoid third-party DigiKey wrappers (``digikey-api`` is stale, ``digikey-apiv4``
is another dep) since the HTTP surface is small.

OAuth2 client_credentials tokens expire in 10 min; tokens are cached on disk
at ``~/.kicad_mcp_digikey_token.json`` so they survive MCP-server restarts.
The cache stores absolute ``expires_at`` (unix seconds) plus a hash of the
client_id so a token cached under one app can't be reused under another.

Set ``DIGIKEY_CLIENT_ID`` + ``DIGIKEY_CLIENT_SECRET`` env vars before use,
or pass them to ``DigiKeyBackend(client_id=..., client_secret=...)`` directly.
See ``design/_archive/phase_10b_digikey_kickoff.md`` for portal-setup instructions.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from silkrein.core.credentials import credential, missing_reason
from silkrein.parts.footprints.backends import FootprintArtifact, FootprintBackend, FootprintQuery
from silkrein.parts.footprints.mpn_match import same_order_code
from silkrein.parts.footprints.supply_cassette import cassette_available, supply_cassette
from silkrein.parts.footprints.supply_dates import stamp_retrieved
from silkrein.parts.footprints.ul_variant import pick_footprint_member
from silkrein.parts.footprints.vendor_aliases import WIRELESS_MFG_ALIASES

DEFAULT_BASE_URL = "https://api.digikey.com"
DEFAULT_TOKEN_CACHE = Path.home() / ".kicad_mcp_digikey_token.json"

# When this many seconds remain on a token, treat it as expired and refresh.
# 30 s gives one round-trip's worth of margin so a long-running search call
# can't time-bomb on a token that expires mid-request.
TOKEN_REFRESH_MARGIN_S = 30.0


# --- low-level HTTP helpers ------------------------------------------------
#
# These are at module scope (not methods) so tests can mock them at the HTTP
# boundary via ``patch("kicad_mcp.footprints.digikey._http_post")`` etc. The
# backend's logic stays exercised; only the network call is stubbed.


def _http_post_form(url: str, body: dict[str, str]) -> dict:
    """POST a form-urlencoded body and parse the JSON response.

    Used only for the OAuth2 token endpoint, which is the one DigiKey route
    that takes form-encoded data instead of JSON.
    """
    data = urlencode(body).encode("ascii")
    req = Request(
        url, data=data, method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _http_post_json(url: str, body: dict, headers: dict[str, str]) -> dict:
    """POST a JSON body and parse the JSON response."""
    data = json.dumps(body).encode("utf-8")
    hdrs = {"Content-Type": "application/json", "Accept": "application/json", **headers}
    req = Request(url, data=data, method="POST", headers=hdrs)
    with urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _http_get_json(url: str, headers: dict[str, str]) -> dict:
    """GET and parse a JSON response."""
    hdrs = {"Accept": "application/json", **headers}
    req = Request(url, method="GET", headers=hdrs)
    with urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _http_get_bytes(url: str, headers: Optional[dict[str, str]] = None) -> bytes:
    """GET and return the raw response bytes (for ZIP downloads)."""
    req = Request(url, method="GET", headers=headers or {})
    with urlopen(req, timeout=120) as resp:
        return resp.read()


# --- search-response helpers ----------------------------------------------


@dataclass
class _SearchHit:
    """One DigiKey search match — fields we care about from Products[]."""
    digikey_pn: str
    mpn: str
    manufacturer: str
    description: str


def _parse_search_response(raw: dict) -> list[_SearchHit]:
    """Normalize Product Search V4 response into :class:`_SearchHit`s.

    DigiKey's keyword-search response wraps results in
    ``{"Products": [{"ManufacturerProductNumber": ..., ...}]}``. We only
    require the ManufacturerProductNumber + at least one DigiKey-PN to
    work with; everything else is best-effort and defaults to empty
    strings when missing (defensive against schema drift).

    Older clients may return ``ManufacturerPartNumber``; V4 normalized to
    ``ManufacturerProductNumber``. Accept both.
    """
    if not isinstance(raw, dict):
        return []
    products = raw.get("Products") or []
    hits: list[_SearchHit] = []
    for p in products:
        if not isinstance(p, dict):
            continue
        # DigiKey-PN can come back as ``ProductVariations[0].DigiKeyProductNumber``
        # in V4 or as a top-level ``DigiKeyPartNumber`` in older clients.
        # Accept either.
        dk_pn = p.get("DigiKeyProductNumber") or p.get("DigiKeyPartNumber")
        if not dk_pn:
            variations = p.get("ProductVariations") or []
            for v in variations:
                if isinstance(v, dict) and v.get("DigiKeyProductNumber"):
                    dk_pn = v["DigiKeyProductNumber"]
                    break
        if not dk_pn:
            continue
        mpn = (
            p.get("ManufacturerProductNumber")
            or p.get("ManufacturerPartNumber") or ""
        )
        mfg = p.get("Manufacturer") or {}
        mfg_name = mfg.get("Name") if isinstance(mfg, dict) else str(mfg)
        hits.append(_SearchHit(
            digikey_pn=str(dk_pn),
            mpn=str(mpn),
            manufacturer=str(mfg_name or ""),
            description=str(p.get("DetailedDescription") or p.get("Description") or ""),
        ))
    return hits


# --- part-selection listings ----------------------------------------------
#
# `_SearchHit` is the minimal shape `fetch()` needs to resolve a CAD bundle.
# `PartListing` is the richer, selection-oriented view: everything DigiKey's
# keyword-search already returns about a part (price, stock, datasheet,
# lifecycle, parametrics) — enough to *choose* a part without a CAD download.
# This is the "metadata path works even though the CAD download is gated"
# half of the backend (see design/phase_10b_digikey_part_selection.md).


@dataclass
class PartListing:
    """A selection-oriented view of one DigiKey search result.

    Everything here comes from a single Product Search V4 keyword call — no
    extra round-trips. Fields default to empty/None so schema drift on any one
    field never sinks the whole listing.
    """
    mpn: str
    digikey_pn: str
    manufacturer: str
    description: str
    detailed_description: str = ""
    unit_price: Optional[float] = None
    currency: str = "USD"
    price_breaks: list[tuple[int, float]] = None  # type: ignore[assignment]
    quantity_available: Optional[int] = None
    minimum_order_quantity: Optional[int] = None
    product_status: str = ""
    datasheet_url: str = ""
    photo_url: str = ""
    product_url: str = ""
    category: str = ""
    series: str = ""
    rohs_status: str = ""
    reach_status: str = ""
    parameters: dict[str, str] = None  # type: ignore[assignment]
    packaging: str = ""   # of the variation priced here ("Cut Tape (CT)")
    lead_time: str = ""   # the maker's, "20 weeks"
    #: One row per packaging of a part sold in several (cut tape, reel), smallest
    #: minimum order first and unpriced ones last: ``source_pn``, ``packaging``,
    #: ``unit_price`` (at its first break), ``price_breaks``,
    #: ``quantity_available``, ``minimum_order_quantity``. The fields above quote
    #: the first row. Empty for a part with one packaging: they are that one's.
    packagings: list[dict] = None  # type: ignore[assignment]
    category_id: str = ""    # of the last category; ``category`` names the top one
    retrieved_at: str = ""   # when a live response gave it (UTC); a replay has its own

    def __post_init__(self) -> None:
        if self.price_breaks is None:
            self.price_breaks = []
        if self.parameters is None:
            self.parameters = {}
        if self.packagings is None:
            self.packagings = []

    def to_dict(self) -> dict:
        """JSON-friendly form for MCP tool output."""
        d = {
            "mpn": self.mpn,
            "digikey_pn": self.digikey_pn,
            "manufacturer": self.manufacturer,
            "description": self.description,
            "detailed_description": self.detailed_description,
            "unit_price": self.unit_price,
            "currency": self.currency,
            "price_breaks": [
                {"qty": q, "unit_price": p} for q, p in self.price_breaks
            ],
            "quantity_available": self.quantity_available,
            "minimum_order_quantity": self.minimum_order_quantity,
            "product_status": self.product_status,
            "datasheet_url": self.datasheet_url,
            "photo_url": self.photo_url,
            "product_url": self.product_url,
            "category": self.category,
            "series": self.series,
            "rohs_status": self.rohs_status,
            "reach_status": self.reach_status,
            "parameters": self.parameters,
            "packaging": self.packaging,
            "lead_time": self.lead_time,
            **({"packagings": self.packagings} if self.packagings else {}),
            **({"retrieved_at": self.retrieved_at} if self.retrieved_at else {}),
        }
        return d


def _as_float(v) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _as_int(v) -> int | None:
    return int(v) if isinstance(v, (int, float)) else None


def _lead_time(weeks: Any) -> str:
    """``ManufacturerLeadWeeks`` (``"20"``) as text; empty when not given.

    The key has not been checked against a captured payload: if DigiKey names it
    otherwise the lead time stays empty."""
    text = str(weeks or "").strip()
    return f"{text} weeks" if text.isdigit() else text


def _parse_packagings(product: dict) -> list[dict]:
    """Every packaging of a product (cut tape, reel, tube, ...), the smallest
    minimum order first and any without a price last (#588).

    DigiKey sells one MPN under several part numbers, each with its own price
    breaks and minimum order. The first row is what the listing quotes, so a
    reel DigiKey happens to list first does not hide the cut tape. A Digi-Reel
    has the cut tape's breaks plus a fee, so the fee decides between equals, and the
    name where no fee is given. A stated minimum order goes before a guessed one.
    Stock is the packaging's own figure where the response has one, else the
    product's. Variations without a DigiKey part number are used only when no
    other has one.
    """
    variations = [v for v in product.get("ProductVariations") or []
                  if isinstance(v, dict)]
    variations = [v for v in variations
                  if v.get("DigiKeyProductNumber")] or variations
    keyed = []
    for v in variations:
        breaks = sorted(
            (int(sp["BreakQuantity"]), _as_float(sp.get("UnitPrice")))
            for sp in v.get("StandardPricing") or []
            if isinstance(sp, dict) and sp.get("BreakQuantity") is not None
            and _as_float(sp.get("UnitPrice")) is not None)
        moq = _as_int(v.get("MinimumOrderQuantity"))
        stock = _as_int(v.get("QuantityAvailableforPackageType"))
        kind = v.get("PackageType")
        smallest = moq or (breaks[0][0] if breaks else 1)
        name = str((kind.get("Name") if isinstance(kind, dict) else kind) or "")
        service = _as_float(v.get("DigiReelFee")) or 0.0, "digi-reel" in name.lower()
        keyed.append(((not breaks, smallest, moq is None, *service), {
            "source_pn": str(v.get("DigiKeyProductNumber") or ""),
            "packaging": name,
            "unit_price": breaks[0][1] if breaks else None,
            "price_breaks": [{"qty": q, "unit_price": p} for q, p in breaks],
            "quantity_available": (
                stock if stock is not None
                else _as_int(product.get("QuantityAvailable"))),
            "minimum_order_quantity": moq,
        }))
    return [row for _, row in sorted(keyed, key=lambda kr: kr[0])]


def _product_stock(product: dict, packagings: list[dict]) -> int | None:
    """What the product has in stock. DigiKey sends no total for some parts and a figure
    for each packaging (#1083): the largest is taken, since packagings of one part are
    cut from the same reels. Unknown only where a packaging states none."""
    total = _as_int(product.get("QuantityAvailable"))
    each = [row["quantity_available"] for row in packagings]
    return total if total is not None or not each or None in each else max(each)


def _parse_part_listings(raw: dict) -> list[PartListing]:
    """Normalize a Product Search V4 response into :class:`PartListing`s.

    Tolerant of missing nested objects — DigiKey occasionally omits
    Parameters / Classifications / pricing on sparse parts; each defaults
    cleanly rather than raising.
    """
    from silkrein.parts.footprints.digikey_parametric import last_category

    if not isinstance(raw, dict):
        return []
    out: list[PartListing] = []
    for p in raw.get("Products") or []:
        if not isinstance(p, dict):
            continue
        packagings = _parse_packagings(p)
        quoted = packagings[0] if packagings else {}
        # The quoted packaging's own number: a number is stored with its packaging,
        # minimum order and price (#470). A number of the product is used only when
        # no packaging has one.
        dk_pn = (
            quoted.get("source_pn")
            or p.get("DigiKeyProductNumber")
            or p.get("DigiKeyPartNumber") or ""
        )
        mpn = (
            p.get("ManufacturerProductNumber")
            or p.get("ManufacturerPartNumber") or ""
        )
        mfg = p.get("Manufacturer") or {}
        mfg_name = mfg.get("Name") if isinstance(mfg, dict) else str(mfg)

        desc = p.get("Description")
        if isinstance(desc, dict):
            short = desc.get("ProductDescription") or ""
            detailed = desc.get("DetailedDescription") or ""
        else:
            short, detailed = str(desc or ""), ""

        status = p.get("ProductStatus")
        status_str = status.get("Status") if isinstance(status, dict) else str(status or "")

        cat = p.get("Category")
        cat_name = cat.get("Name") if isinstance(cat, dict) else str(cat or "")

        cls = p.get("Classifications") or {}
        rohs = cls.get("RohsStatus", "") if isinstance(cls, dict) else ""
        reach = cls.get("ReachStatus", "") if isinstance(cls, dict) else ""

        params: dict[str, str] = {}
        for prm in (p.get("Parameters") or []):
            if isinstance(prm, dict):
                k = prm.get("ParameterText")
                v = prm.get("ValueText")
                if k and v not in (None, "", "-"):
                    params[str(k)] = str(v)

        series = p.get("Series")
        series_name = series.get("Name") if isinstance(series, dict) else str(series or "")

        out.append(PartListing(
            mpn=str(mpn),
            digikey_pn=str(dk_pn),
            manufacturer=str(mfg_name or ""),
            description=str(short),
            detailed_description=str(detailed),
            unit_price=_as_float(p.get("UnitPrice")),
            # Breaks and MOQ of the quoted packaging (cut tape and reel each
            # carry their own); the others are in ``packagings``.
            price_breaks=[(b["qty"], b["unit_price"])
                          for b in quoted.get("price_breaks") or []],
            quantity_available=_product_stock(p, packagings),
            minimum_order_quantity=quoted.get("minimum_order_quantity"),
            packagings=packagings if len(packagings) > 1 else [],
            product_status=str(status_str or ""),
            datasheet_url=str(p.get("DatasheetUrl") or ""),
            photo_url=str(p.get("PhotoUrl") or ""),
            product_url=str(p.get("ProductUrl") or ""),
            category_id=last_category(p)[0],
            category=str(cat_name or ""),
            series=str(series_name or ""),
            rohs_status=str(rohs or ""),
            reach_status=str(reach or ""),
            parameters=params,
            packaging=quoted.get("packaging") or "",
            lead_time=_lead_time(p.get("ManufacturerLeadWeeks")),
        ))
    return out


# Manufacturer-name aliases — DigiKey uses formal names ("Texas Instruments")
# while the user may pass abbreviations ("TI"). Mirrors LCSC's _MFG_ALIASES
# but tuned for DigiKey's spelling conventions.
_MFG_ALIASES: dict[str, list[str]] = {
    "texas instruments": ["texas instruments", "ti"],
    "stmicroelectronics": ["stmicroelectronics", "st"],
    "on semi": ["on semiconductor", "onsemi", "on"],
    "on semiconductor": ["on semiconductor", "on"],
    "nxp": ["nxp", "freescale"],
    "diodes inc": ["diodes incorporated", "diodes"],
    "diodes incorporated": ["diodes incorporated", "diodes"],
    "analog devices": ["analog devices", "linear technology"],
    "microchip": ["microchip technology", "microchip", "atmel"],
    "infineon": ["infineon technologies", "infineon"],
    "xilinx": ["xilinx", "amd"],
    "amd": ["amd", "xilinx"],
    "maxim": ["maxim integrated", "maxim"],
}
# Radio-silicon vendors live in one shared source (see vendor_aliases.py).
_MFG_ALIASES.update(WIRELESS_MFG_ALIASES)


def _manufacturer_needles(manufacturer: str) -> list[str]:
    """Expand a manufacturer string into search needles (canonical aliases
    first, then whitespace-split fallback). Case-insensitive."""
    if not manufacturer:
        return []
    canonical = manufacturer.lower().strip()
    if canonical in _MFG_ALIASES:
        return [n.lower() for n in _MFG_ALIASES[canonical]]
    # Reverse lookup: the input may be an abbreviation that appears only as a
    # *value* in the alias table ("ti" -> "texas instruments"). Surface the
    # whole alias group so "TI" ranks Texas-Instruments hits, not just the
    # literal "ti" substring (which never appears in "Texas Instruments").
    for aliases in _MFG_ALIASES.values():
        lowered = [a.lower() for a in aliases]
        if canonical in lowered:
            return lowered
    return [w for w in canonical.split() if w]


def _rank_for_manufacturer(
    hits: list[_SearchHit], manufacturer: Optional[str],
) -> list[_SearchHit]:
    """Re-order hits so manufacturer matches come first; stable within groups.

    Matches on the ``manufacturer`` field via substring (DigiKey's full names
    are stable so a startswith / equality check is too strict — "Microchip
    Technology" should match a "Microchip" query).
    """
    if not manufacturer or not hits:
        return hits
    needles = _manufacturer_needles(manufacturer)
    if not needles:
        return hits

    def matches(hit: _SearchHit) -> bool:
        mfg_lower = hit.manufacturer.lower()
        return any(n in mfg_lower for n in needles)

    matched = [h for h in hits if matches(h)]
    unmatched = [h for h in hits if not matches(h)]
    return matched + unmatched


# --- media-response helpers -----------------------------------------------


# Keywords (lowercase) we look for in ``media_type`` or ``title`` to identify
# a Ultra Librarian / EDA-CAD bundle entry in the /media response. Ordered:
# more-specific keywords first so we prefer "ultra librarian" matches over
# generic "cad" matches when both appear.
_CAD_KEYWORDS: tuple[str, ...] = (
    "ultra librarian",
    "ultralibrarian",
    "eda / cad",
    "eda/cad",
    "eda cad",
    "cad model",
    "symbol and footprint",
)


@dataclass
class _MediaLink:
    """One entry in the /media response we care about."""
    media_type: str
    title: str
    url: str


def _parse_media_response(raw: dict) -> list[_MediaLink]:
    """Normalize a /media response into a list of links.

    Accepts both V4 wrappers (``{"MediaLinks": [...]}``) and snake-case
    variants (``{"media_links": [...]}``). Per-entry fields likewise
    default to empty strings when missing.
    """
    if not isinstance(raw, dict):
        return []
    links_raw = raw.get("MediaLinks") or raw.get("media_links") or []
    links: list[_MediaLink] = []
    for entry in links_raw:
        if not isinstance(entry, dict):
            continue
        url = entry.get("Url") or entry.get("url") or ""
        if not url:
            continue
        links.append(_MediaLink(
            media_type=str(entry.get("MediaType") or entry.get("media_type") or ""),
            title=str(entry.get("Title") or entry.get("title") or ""),
            url=str(url),
        ))
    return links


def _looks_like_zip(data: bytes) -> bool:
    """True if ``data`` begins with a ZIP magic number.

    UL bundles are ZIPs. The DigiKey ``/media`` "EDA Models" link, however, is
    frequently a *referral* to an interactive vendor portal that returns an
    HTML page instead — so validate the magic bytes before trying to unzip.
    Covers the three PK signatures: local-file header, empty archive, and
    spanned archive.
    """
    return data[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")


def _describe_payload(data: bytes) -> str:
    """Short human label for a non-ZIP download, for diagnostics + reasons."""
    if not data:
        return "empty response"
    head = data[:512].lstrip()
    low = head.lower()
    if low.startswith(b"<!doctype html") or low.startswith(b"<html") or b"<head" in low:
        return "an HTML page"
    if head[:5] == b"%PDF-":
        return "a PDF"
    if head[:1] == b"{" or head[:1] == b"[":
        return "a JSON document"
    return f"{len(data)} bytes of non-ZIP data"


def _vendor_label(link: _MediaLink) -> str:
    """Name the EDA-model vendor behind a media link (for clearer reasons)."""
    hay = f"{link.media_type} {link.title} {link.url}".lower()
    if "ultra librarian" in hay or "ultralibrarian" in hay:
        return "an Ultra Librarian"
    if "snapmagic" in hay or "snapeda" in hay:
        return "a SnapEDA/SnapMagic"
    return "an EDA-model"


def _pick_cad_bundle_link(links: list[_MediaLink]) -> Optional[_MediaLink]:
    """Pick the best CAD-bundle URL from /media response links.

    Strategy: scan media_type+title (lower-cased, concatenated) for each
    keyword in :data:`_CAD_KEYWORDS` in priority order and return the first
    match. Returns ``None`` if nothing looks like a CAD bundle — caller
    surfaces that as a degraded result (worst-case path in the kickoff doc).
    """
    if not links:
        return None
    for keyword in _CAD_KEYWORDS:
        for link in links:
            haystack = f"{link.media_type} {link.title}".lower()
            if keyword in haystack:
                return link
    return None


# --- ZIP extraction --------------------------------------------------------
#
# UL bundles vary in folder layout — KiCad/X.kicad_mod, KiCAD V6/X.kicad_mod,
# kicad/x.kicad_mod, ... Don't hard-code a path; walk the zip for any
# .kicad_sym / .kicad_mod / .step entry and pick the first of each.


def _safe_filename_stem(s: str) -> str:
    """Sanitize a part number for use as a filename stem.

    DigiKey PNs like ``MCP2221A-I/SL-ND`` contain ``/`` which would create
    subdirectories when used as a path component. Replace anything that
    isn't alphanumeric / ``-`` / ``_`` with ``_``.
    """
    return re.sub(r"[^A-Za-z0-9_-]+", "_", s).strip("_") or "part"


def _extract_ul_bundle(
    zip_bytes: bytes, out_dir: Path, base_name: str,
) -> tuple[Optional[Path], Optional[Path], Optional[Path], list[str]]:
    """Extract .kicad_sym / .kicad_mod / .step from a UL ZIP into ``out_dir``.

    Returns ``(symbol_path, kicad_mod_path, step_path, warnings)``. Any of
    the paths can be None if that file type wasn't present in the bundle —
    the caller decides whether a partial bundle is still useful.

    ``base_name`` becomes the stem of the extracted files (``<base>.kicad_sym``,
    ``<base>.pretty/<base>.kicad_mod``) so the filenames match DigiKey's part
    number even if the bundle's internal naming uses something else. It is
    sanitized via :func:`_safe_filename_stem` so DigiKey PNs containing ``/``
    don't create subdirectories.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    base_name = _safe_filename_stem(base_name)
    warnings: list[str] = []

    sym_path: Optional[Path] = None
    mod_path: Optional[Path] = None
    step_path: Optional[Path] = None

    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            members = zf.namelist()
            sym_member = _first_member_with_suffix(members, ".kicad_sym")
            sym_text = (zf.read(sym_member).decode("utf-8", "replace")
                        if sym_member is not None else None)
            mod_member, notes = pick_footprint_member(members, sym_text)
            warnings.extend(notes)
            step_member = _first_member_with_suffix(members, ".step")

            if sym_member is None and mod_member is None:
                warnings.append(
                    f"UL bundle contains no .kicad_sym or .kicad_mod "
                    f"(members: {len(members)}); KiCad files not in this archive"
                )
                return (None, None, None, warnings)

            if sym_member is not None:
                sym_path = out_dir / f"{base_name}.kicad_sym"
                sym_path.write_bytes(zf.read(sym_member))

            if mod_member is not None:
                pretty = out_dir / f"{base_name}.pretty"
                pretty.mkdir(exist_ok=True)
                mod_path = pretty / f"{base_name}.kicad_mod"
                mod_path.write_bytes(zf.read(mod_member))

            if step_member is not None:
                step_path = out_dir / f"{base_name}.step"
                step_path.write_bytes(zf.read(step_member))
    except zipfile.BadZipFile as exc:
        warnings.append(f"downloaded file is not a valid ZIP: {exc}")
        return (None, None, None, warnings)

    return (sym_path, mod_path, step_path, warnings)


def _first_member_with_suffix(members: list[str], suffix: str) -> Optional[str]:
    """Return the first ZIP member ending in ``suffix`` (case-insensitive).

    Footprints are picked by :func:`~.ul_variant.pick_footprint_member` instead.
    """
    suffix_lower = suffix.lower()
    for m in members:
        if m.lower().endswith(suffix_lower):
            return m
    return None


# --- OAuth2 token cache ----------------------------------------------------


def _client_id_hash(client_id: str) -> str:
    """SHA-256(client_id) — embedded in the on-disk token cache so a token
    issued under one DigiKey app is never reused under a different app."""
    return "sha256:" + hashlib.sha256(client_id.encode("utf-8")).hexdigest()


def _load_token_from_disk(
    path: Path, client_id: str,
) -> Optional[tuple[str, float]]:
    """Load a still-valid token from the on-disk cache, or return None.

    A token is considered usable if:
      * the cache file exists and parses as JSON
      * the embedded client_id_hash matches the current client
      * the embedded ``expires_at`` is more than 30 s in the future
    """
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("client_id_hash") != _client_id_hash(client_id):
        return None
    expires_at = data.get("expires_at")
    if not isinstance(expires_at, (int, float)):
        return None
    if expires_at < time.time() + TOKEN_REFRESH_MARGIN_S:
        return None
    token = data.get("access_token")
    if not isinstance(token, str) or not token:
        return None
    return (token, float(expires_at))


def _save_token_to_disk(
    path: Path, *, access_token: str, expires_at: float, client_id: str,
) -> None:
    """Persist a fresh token + expiry to disk. Created with mode 0600 (the
    file holds a bearer credential — treat like a password file)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "access_token": access_token,
        "expires_at": expires_at,
        "client_id_hash": _client_id_hash(client_id),
    }
    # Write to a tmp + rename to avoid partial writes if interrupted mid-write.
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload))
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        # Non-POSIX FS — chmod may not be honored; carry on.
        pass
    os.replace(tmp, path)


# --- backend ---------------------------------------------------------------


class DigiKeyBackend:
    """``FootprintBackend`` implementation backed by DigiKey + Ultra Librarian.

    Conforms to the runtime-checkable :class:`FootprintBackend` Protocol.

    Auth is OAuth2 client_credentials — the ``client_id`` + ``client_secret``
    are taken from constructor args, then env vars (``DIGIKEY_CLIENT_ID`` /
    ``DIGIKEY_CLIENT_SECRET``). Tokens expire after ~10 min; the backend
    caches them in-process and on disk so an MCP server restart doesn't
    cost an extra OAuth roundtrip.
    """

    name: str = "digikey"

    def __init__(
        self,
        *,
        client_id: Optional[str] = None,
        client_secret: Optional[str] = None,
        token_cache_path: Optional[Path] = None,
        base_url: str = DEFAULT_BASE_URL,
        locale_site: str = "US",
        locale_language: str = "en",
        locale_currency: str = "USD",
    ):
        self._client_id = client_id or credential("DIGIKEY_CLIENT_ID")
        self._client_secret = client_secret or credential("DIGIKEY_CLIENT_SECRET")
        self._token_cache_path = Path(token_cache_path) if token_cache_path else DEFAULT_TOKEN_CACHE
        self._base_url = base_url.rstrip("/")
        self._locale_site = locale_site
        self._locale_language = locale_language
        self._locale_currency = locale_currency
        self._token: Optional[str] = None
        self._token_expires_at: float = 0.0  # unix seconds (NOT monotonic)

    # -- availability --------------------------------------------------------

    @cassette_available("digikey")
    def available(self) -> tuple[bool, str]:
        """Are credentials set? Doesn't actually hit the network — checking
        real reachability requires a live API call, which we don't want as
        a side effect of "is this backend usable"."""
        if not self._client_id or not self._client_secret:
            return (
                False,
                missing_reason("DIGIKEY_CLIENT_ID", "DIGIKEY_CLIENT_SECRET"),
            )
        return (True, f"DigiKey backend ({self._base_url})")

    # -- OAuth ---------------------------------------------------------------

    def _get_token(self) -> str:
        """Return a valid bearer token, refreshing from the cache or API.

        Three-tier check:
          1. In-memory token still valid (cheapest)
          2. Disk-cached token still valid (survives MCP restarts)
          3. Fresh OAuth roundtrip
        """
        now = time.time()
        if self._token and now < self._token_expires_at - TOKEN_REFRESH_MARGIN_S:
            return self._token

        # Try disk cache.
        if self._client_id:
            disk = _load_token_from_disk(self._token_cache_path, self._client_id)
            if disk is not None:
                self._token, self._token_expires_at = disk
                return self._token

        # Fresh fetch.
        if not self._client_id or not self._client_secret:
            raise RuntimeError(
                "DigiKey credentials unset; call available() first to check"
            )
        url = f"{self._base_url}/v1/oauth2/token"
        body = {
            "grant_type": "client_credentials",
            "client_id": self._client_id,
            "client_secret": self._client_secret,
        }
        raw = _http_post_form(url, body)
        access_token = raw.get("access_token")
        expires_in = raw.get("expires_in")
        if not access_token or not isinstance(expires_in, (int, float)):
            raise RuntimeError(
                f"DigiKey OAuth response malformed: missing access_token or "
                f"expires_in (got keys={list(raw)})"
            )
        expires_at = now + float(expires_in)
        self._token = str(access_token)
        self._token_expires_at = expires_at
        _save_token_to_disk(
            self._token_cache_path,
            access_token=self._token,
            expires_at=expires_at,
            client_id=self._client_id,
        )
        return self._token

    # -- search --------------------------------------------------------------

    def _api_headers(self) -> dict[str, str]:
        """Common headers DigiKey expects on every Product Search request."""
        assert self._client_id is not None  # guarded by available()
        return {
            "Authorization": f"Bearer {self._get_token()}",
            "X-DIGIKEY-Client-Id": self._client_id,
            "X-DIGIKEY-Locale-Site": self._locale_site,
            "X-DIGIKEY-Locale-Language": self._locale_language,
            "X-DIGIKEY-Locale-Currency": self._locale_currency,
        }

    def resolve_digikey_pn(
        self, query: FootprintQuery,
    ) -> tuple[Optional[str], dict]:
        """Resolve ``query.part_number`` (MPN or DigiKey PN) to a DigiKey PN.

        Returns ``(digikey_pn, meta)`` — meta carries diagnostics (``source``
        is ``"direct"`` for verbatim DigiKey PNs or ``"search"`` for MPN
        searches; ``matched_mpn`` / ``matched_manufacturer`` / ``hits``
        carry the chosen hit's context). ``digikey_pn`` is ``None`` when no
        match could be made.

        DigiKey PNs typically end in ``-ND`` (e.g. ``296-1395-5-ND``); when
        the input has that suffix we skip the search and use it directly.
        """
        pn = (query.part_number or "").strip()
        if not pn:
            return (None, {"error": "empty part_number"})

        if _looks_like_digikey_pn(pn):
            return (pn, {"source": "direct"})

        url = f"{self._base_url}/products/v4/search/keyword"
        body = {"Keywords": pn, "Limit": 10, "Offset": 0}

        try:
            raw = _http_post_json(url, body, self._api_headers())
        except Exception as exc:  # noqa: BLE001 — surface network errors as meta
            return (None, {"source": "search", "error": str(exc)})

        hits = _parse_search_response(raw)
        if not hits:
            return (
                None,
                {"source": "search", "hits": 0, "total": raw.get("ProductsCount", 0)},
            )

        ranked = _rank_for_manufacturer(hits, query.manufacturer)
        proven = [h for h in ranked if same_order_code(h.mpn, pn) is not None]
        best = (proven or ranked)[0]
        return (
            best.digikey_pn,
            {
                "source": "search",
                "hits": len(hits),
                "matched_mpn": best.mpn,
                "matched_manufacturer": best.manufacturer,
                "matched_description": best.description,
                # False: the first hit is a relative, not the ordered part (#576).
                "exact_part": bool(proven),
            },
        )

    @supply_cassette("digikey", listing_cls=PartListing)
    def search_parts(
        self, keywords: str, *, limit: int = 10,
        manufacturer: Optional[str] = None,
        filter_request: Optional[dict] = None,
        offset: int | None = None,
        sort: dict | None = None,
    ) -> tuple[list[PartListing], dict]:
        """Selection/identification search — the working metadata half.

        Returns ``(listings, meta)``. Each :class:`PartListing` carries price,
        stock, datasheet, lifecycle status, and parametrics from a single
        Product Search V4 keyword call (no CAD download, which is the gated
        part). When ``manufacturer`` is given, matching-manufacturer hits are
        floated to the top (same alias-aware ranking as the CAD path) but
        non-matches are kept so the agent can still see alternatives.

        ``filter_request`` (issue SR-368) is a DigiKey ``FilterOptionsRequest``
        (e.g. ``{"ParameterFilterRequest": {...}}``) posted alongside the
        keywords to push parametric constraints server-side. Omitting it leaves
        the request body byte-identical to the keyword-only path.

        ``offset`` skips that many hits, for a later page. ``sort`` is a DigiKey
        ``SortOptions`` (``{"Field": "Price", "SortOrder": "Ascending"}``).

        ``meta`` carries diagnostics: ``total`` (DigiKey's ProductsCount),
        ``returned`` (len after limit), ``exact_matches``, ``categories`` (the
        last category of the hits, commonest first), and — when the
        response carries a parametric ``FilterOptions`` block — ``filter_options``
        (the normalized parameter/value buckets a parametric push-down resolves
        its ParameterId/ValueId from). On failure an ``error`` string. Never
        raises on a network/parse error — surfaces it in ``meta``.
        """
        kw = (keywords or "").strip()
        if not kw:
            return ([], {"error": "empty keywords"})

        avail, reason = self.available()
        if not avail:
            return ([], {"error": reason})

        limit = max(1, min(int(limit), 50))  # DigiKey caps keyword Limit at 50
        url = f"{self._base_url}/products/v4/search/keyword"
        body: dict = {"Keywords": kw, "Limit": limit, "Offset": offset or 0}
        if filter_request:
            body["FilterOptionsRequest"] = filter_request
        if sort:
            body["SortOptions"] = sort
        try:
            raw = _http_post_json(url, body, self._api_headers())
        except Exception as exc:  # noqa: BLE001 — surface network errors as meta
            return ([], {"error": str(exc)})

        listings = stamp_retrieved(_parse_part_listings(raw))
        if manufacturer:
            needles = _manufacturer_needles(manufacturer)
            listings.sort(
                key=lambda l: 0 if any(
                    n in l.manufacturer.lower() for n in needles
                ) else 1
            )
        meta = {
            "total": raw.get("ProductsCount", len(listings)),
            "returned": len(listings),
            "exact_matches": len(raw.get("ExactMatches") or []),
        }
        # Surface the parametric filter buckets (SR-368) so the parametric adapter
        # can resolve ParameterId/ValueId without a second discovery contract.
        # Only when present — keeps meta unchanged for non-parametric responses.
        from silkrein.parts.footprints.digikey_parametric import (
            hit_categories,
            parse_filter_options,
        )

        fo = parse_filter_options(raw)
        if fo:
            meta["filter_options"] = fo
        if categories := hit_categories(raw):
            meta["categories"] = categories
        return (listings, meta)

    def _fetch_media_links(self, digikey_pn: str) -> list[_MediaLink]:
        """GET /products/v4/search/{pn}/media → list of media links.

        Raises on HTTP / parse errors; caller wraps in a structured failure.
        """
        # DigiKey-PNs can contain ``/`` (e.g. ``MCP2221A-I/SL-ND``) which would
        # otherwise be interpreted as path segments. URL-encode the PN.
        from urllib.parse import quote
        encoded = quote(digikey_pn, safe="")
        url = f"{self._base_url}/products/v4/search/{encoded}/media"
        raw = _http_get_json(url, self._api_headers())
        return _parse_media_response(raw)

    # -- main entry point ----------------------------------------------------

    def fetch(self, query: FootprintQuery, out_dir: Path) -> FootprintArtifact:
        """Fetch + extract a Ultra Librarian CAD bundle for ``query``.

        On success returns a :class:`FootprintArtifact` with
        ``kicad_mod_path``, ``symbol_path``, and (when present) ``step_path``
        populated. On any failure returns ``ok=False`` with a structured
        ``reason`` — never raises on normal-failure paths.

        Degraded-success mode: when the API confirms the part exists but no
        Ultra Librarian CAD bundle is linked from its /media response, we
        return ``ok=False`` with the DigiKey product-models URL surfaced in
        ``reason`` so the user can download manually. This is the "worst
        case" path from the kickoff doc and mirrors how LCSCBackend returns
        partial success rather than crashing.
        """
        avail, reason = self.available()
        if not avail:
            return FootprintArtifact(ok=False, source=self.name, reason=reason)

        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        # --- step 1: resolve MPN → DigiKey PN -----------------------------
        digikey_pn, meta = self.resolve_digikey_pn(query)
        if digikey_pn is None:
            return FootprintArtifact(
                ok=False, source=self.name,
                raw_metadata=meta,
                reason=(
                    f"no DigiKey match for part {query.part_number!r}"
                    + (f" (mfg {query.manufacturer!r})" if query.manufacturer else "")
                    + (f": {meta.get('error', '')}" if meta.get('error') else "")
                ),
            )

        if meta.get("exact_part") is False:
            return FootprintArtifact(
                ok=False, source=self.name, raw_metadata=meta,
                reason=(
                    f"no DigiKey match for part {query.part_number!r}: the nearest "
                    f"hit is {meta['matched_mpn']!r} "
                    f"({meta['matched_manufacturer'] or 'manufacturer unknown'}), "
                    f"another part or package"
                ),
            )

        # --- step 2: fetch /media listing ----------------------------------
        try:
            links = self._fetch_media_links(digikey_pn)
        except Exception as exc:  # noqa: BLE001
            return FootprintArtifact(
                ok=False, source=self.name,
                raw_metadata={**meta, "digikey_pn": digikey_pn, "error": str(exc)},
                reason=f"DigiKey /media call for {digikey_pn} failed: {exc}",
            )

        cad_link = _pick_cad_bundle_link(links)
        if cad_link is None:
            models_url = (
                f"https://www.digikey.com/en/models/{digikey_pn}"
            )
            return FootprintArtifact(
                ok=False, source=self.name,
                raw_metadata={
                    **meta,
                    "digikey_pn": digikey_pn,
                    "media_links": [vars(l) for l in links],
                    "models_url": models_url,
                },
                reason=(
                    f"no Ultra Librarian CAD bundle linked from DigiKey /media "
                    f"for {digikey_pn}; visit {models_url} to download manually"
                ),
            )

        # --- step 3: download + extract ------------------------------------
        try:
            zip_bytes = _http_get_bytes(cad_link.url)
        except Exception as exc:  # noqa: BLE001
            return FootprintArtifact(
                ok=False, source=self.name,
                raw_metadata={**meta, "digikey_pn": digikey_pn,
                              "cad_url": cad_link.url, "error": str(exc)},
                reason=f"failed to download CAD bundle for {digikey_pn}: {exc}",
            )

        # The DigiKey /media "EDA Models" link is frequently a *referral* to an
        # interactive vendor portal (Ultra Librarian / SnapEDA) rather than a
        # direct ZIP: those portals gate the actual bundle behind a login + an
        # export-queue form POST the API doesn't expose, so the GET returns an
        # HTML landing page. Detect that here and surface a clear, actionable
        # reason instead of letting it fall through as a confusing "UL bundle
        # extracted but contained no KiCad files" downstream.
        if not _looks_like_zip(zip_bytes):
            kind = _describe_payload(zip_bytes)
            models_url = f"https://www.digikey.com/en/models/{digikey_pn}"
            return FootprintArtifact(
                ok=False, source=self.name,
                raw_metadata={
                    **meta, "digikey_pn": digikey_pn,
                    "cad_url": cad_link.url,
                    "cad_title": cad_link.title,
                    "downloaded_kind": kind,
                    "models_url": models_url,
                },
                reason=(
                    f"CAD link for {digikey_pn} ({cad_link.title!r}) resolved to "
                    f"{_vendor_label(cad_link)} portal page ({kind}), not a "
                    f"downloadable bundle — the vendor gates the file behind an "
                    f"interactive login + export. Download manually at "
                    f"{cad_link.url} (or {models_url})"
                ),
            )

        sym_path, mod_path, step_path, warnings = _extract_ul_bundle(
            zip_bytes, out_dir, base_name=digikey_pn,
        )

        if sym_path is None and mod_path is None:
            return FootprintArtifact(
                ok=False, source=self.name,
                raw_metadata={
                    **meta, "digikey_pn": digikey_pn,
                    "cad_url": cad_link.url,
                    "warnings": warnings,
                },
                reason=(
                    f"UL bundle for {digikey_pn} extracted but contained "
                    f"no KiCad files: {'; '.join(warnings) or '(empty)'}"
                ),
            )

        if mod_path is None:
            # Symbol-only success — surface as ok=False with sym path populated
            # (mirrors LCSCBackend's partial-success contract so generate_part
            # can decide what to do).
            return FootprintArtifact(
                ok=False, source=self.name,
                symbol_path=sym_path,
                raw_metadata={**meta, "digikey_pn": digikey_pn,
                              "cad_url": cad_link.url},
                reason=(
                    f"UL bundle for {digikey_pn} contained .kicad_sym but no "
                    f".kicad_mod (symbol written to {sym_path})"
                ),
            )

        return FootprintArtifact(
            ok=True, source=self.name,
            kicad_mod_path=mod_path,
            symbol_path=sym_path,
            step_path=step_path,
            raw_metadata={
                **meta,
                "digikey_pn": digikey_pn,
                "cad_url": cad_link.url,
                "cad_media_type": cad_link.media_type,
                "cad_title": cad_link.title,
                "warnings": warnings,
            },
        )


_DIGIKEY_PN_RE = re.compile(r"-ND$", re.IGNORECASE)


def _looks_like_digikey_pn(s: str) -> bool:
    """Heuristic: DigiKey PNs end in ``-ND`` (with optional digits-suffix).

    Examples: ``296-1395-5-ND``, ``LM358N-ND``, ``MCP2221A-I/SL-ND``. False
    positives possible but rare — anything ending in ``-ND`` is more useful
    treated as a DigiKey PN (and looked up directly) than as an MPN (which
    would force a search round-trip).
    """
    s = s.strip()
    if len(s) < 4:
        return False
    return bool(_DIGIKEY_PN_RE.search(s))


__all__ = [
    "DEFAULT_BASE_URL",
    "DEFAULT_TOKEN_CACHE",
    "DigiKeyBackend",
]

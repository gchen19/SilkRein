"""Mouser Search API backend — selection / metadata only (NO CAD).

Concrete, ToS-compliant implementation of the part-*selection* half of the
:class:`FootprintBackend` surface, backed by Mouser's Search API v1
(``POST /api/v1/search/keyword``). It returns price / stock / lifecycle /
parametric metadata for a keyword or MPN — enough to *choose* a part — and is
the Mouser analogue of :meth:`DigiKeyBackend.search_parts`.

Why "selection only": the Mouser Search API exposes **no** CAD/footprint/
symbol/STEP data (verified against the live OpenAPI spec at
``https://api.mouser.com/api/docs/V1`` — ``MouserPart`` carries only
``DataSheetUrl`` / ``ImagePath`` / ``ProductDetailUrl``). So :meth:`fetch`
deliberately returns a structured ``ok=False`` and never participates in the
footprint-download tiers. Use :meth:`search_parts` for the metadata path; pull
the actual CAD from LCSC / Ultra Librarian / the deterministic generators.

Auth is a single static **API key passed as the ``apiKey`` query parameter**
(no OAuth, no token cache — contrast :mod:`kicad_mcp.footprints.digikey`). The
key is read from the constructor arg, then the ``MOUSER_API_KEY`` env var.

ToS-compliance contract (verbatim terms: https://www.mouser.com/apiterms/,
"Search API Terms of Service", last modified 2013-03-11; an on-record copy lives
at ``design/mouser_search_api_tos_2013-03-11.txt`` — section numbers below refer
to it). These are *caller* obligations as much as backend ones, and the §4
no-store rule is additionally enforced in code by
:class:`kicad_mcp.authoring.mpn_resolver.ToSComplianceError` (the resolver
refuses any ``display_only`` backend):

  * **§4 — no caching / recording / pre-fetching / storing of any portion of
    the content; no "bulk download"; no using it to "create your own database
    of business listing information".** This backend keeps NO on-disk response
    cache (unlike DigiKey's token cache); only request *timestamps* (floats) are
    retained, for rate limiting. :meth:`fetch` returns ``ok=False`` with EMPTY
    metadata, so the registry's ``adopt_artifact`` → ``write_provenance`` path
    can never serialize Mouser content to a sidecar. **Callers must not persist
    Mouser price/stock either** — do NOT feed ``search_parts`` to
    :func:`resolve_circuit_mpns` in a mode that bakes ``unit_price`` / ``stock``
    into a saved spec. The :attr:`MouserBackend.display_only` marker exists so a
    future caller can assert this. Treat results as display-time; re-query live.
  * **§6 — call limits ("you will not exceed the number of calls assigned to
    you").** Enforced in-process by :class:`_RateLimiter` (default 30/min,
    1000/day, overridable per the key's actual quota): the per-minute ceiling
    blocks until a slot frees; the daily ceiling raises
    :class:`MouserRateLimitError`. A naive per-part loop over a 100+ part BOM
    WILL hit these — batch / throttle accordingly. (Also §4: don't "impact the
    stability of Mouser's servers".)
  * **§1 + §5 — attribution + keep sources distinct.** Every listing's
    :meth:`MouserPartListing.to_dict` carries ``source="mouser"`` + an explicit
    :data:`ATTRIBUTION` string and passes the product/datasheet links through
    untouched (§5 forbids obscuring them). Surfacing Mouser rows "aggregated
    with third party content (without distinction)" is expressly disallowed (§1)
    — keep the per-row source label.

§2 (key secrecy): the key is read from env/arg only, never logged — surfaced
error strings are run through :meth:`MouserBackend._redact` first, since urllib
errors can embed the apiKey-bearing URL.

Pure stdlib — :mod:`urllib` + :mod:`json`.
"""
from __future__ import annotations

import json
import re
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from silkroute.core.credentials import credential, missing_reason
from silkroute.parts.footprints.backends import FootprintArtifact, FootprintQuery
from silkroute.parts.footprints.supply_cassette import cassette_available, supply_cassette
from silkroute.parts.footprints.vendor_aliases import WIRELESS_MFG_ALIASES

DEFAULT_BASE_URL = "https://api.mouser.com"
DEFAULT_API_VERSION = "1"

# Mouser API ToS default rate limits (https://www.mouser.com/apiterms/ §6).
# §6 ties the real ceiling to "the number of calls assigned to you" — these are
# the documented defaults and are overridable per-instance (see MouserBackend).
MAX_CALLS_PER_MINUTE = 30
MAX_CALLS_PER_DAY = 1000

# Mouser caps a keyword search at 50 records per call.
MAX_RECORDS_PER_CALL = 50

# ToS §5: Mouser Electronics Data must be "clearly and conspicuously" attributed
# to Mouser. Every listing carries this string, and the product/datasheet links
# are passed through untouched (§5 forbids obscuring or disabling those links).
ATTRIBUTION = "Data provided by Mouser Electronics (https://www.mouser.com)"


# --- low-level HTTP boundary ----------------------------------------------
#
# Module-scope (not a method) so tests mock the network at one seam via
# ``patch("kicad_mcp.footprints.mouser._http_post_json")`` while the backend's
# parsing / ranking / rate-limiting logic stays exercised.


def _http_post_json(url: str, body: dict) -> dict:
    """POST a JSON body and parse the JSON response.

    The Mouser API key rides in the URL query string (``?apiKey=...``), so no
    auth header is set here — the caller bakes it into ``url``.
    """
    data = json.dumps(body).encode("utf-8")
    req = Request(
        url, data=data, method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    with urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _http_get_json(url: str) -> dict:
    """GET and parse a JSON response (apiKey rides in the URL query string)."""
    req = Request(url, method="GET", headers={"Accept": "application/json"})
    with urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


# --- rate limiter ----------------------------------------------------------


class MouserRateLimitError(RuntimeError):
    """Raised when the per-day Mouser call ceiling is reached (can't be slept
    out within a request)."""


class _RateLimiter:
    """Sliding-window limiter enforcing the Mouser ToS call ceilings.

    Two windows: a 60 s window capped at ``per_minute`` and an 86400 s window
    capped at ``per_day``. :meth:`acquire` drops stale timestamps, then:

      * if the *minute* window is full, sleeps until its oldest call ages out
        (a short, bounded wait), then retries;
      * if the *day* window is full, raises :class:`MouserRateLimitError`
        (sleeping out hours inside a request is never the right behavior).

    ``time_fn`` / ``sleep_fn`` are injectable so tests can drive the clock
    deterministically without real sleeps.
    """

    _MINUTE = 60.0
    _DAY = 86400.0

    def __init__(
        self,
        *,
        per_minute: int = MAX_CALLS_PER_MINUTE,
        per_day: int = MAX_CALLS_PER_DAY,
        time_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._per_minute = per_minute
        self._per_day = per_day
        self._time = time_fn
        self._sleep = sleep_fn
        self._minute_calls: deque[float] = deque()
        self._day_calls: deque[float] = deque()

    def _prune(self, now: float) -> None:
        while self._minute_calls and now - self._minute_calls[0] >= self._MINUTE:
            self._minute_calls.popleft()
        while self._day_calls and now - self._day_calls[0] >= self._DAY:
            self._day_calls.popleft()

    def acquire(self) -> None:
        """Block until a call slot is free, or raise on the daily ceiling."""
        now = self._time()
        self._prune(now)

        if len(self._day_calls) >= self._per_day:
            wait = self._DAY - (now - self._day_calls[0])
            raise MouserRateLimitError(
                f"Mouser daily limit of {self._per_day} calls reached; "
                f"resets in ~{int(wait)} s"
            )

        # Sleep out the minute window if needed (bounded, retry-once is enough
        # since a single sleep clears the oldest call from the window).
        if len(self._minute_calls) >= self._per_minute:
            wait = self._MINUTE - (now - self._minute_calls[0])
            if wait > 0:
                self._sleep(wait)
            now = self._time()
            self._prune(now)

        self._minute_calls.append(now)
        self._day_calls.append(now)


# --- price / availability parsing -----------------------------------------


def _parse_price(s) -> Optional[float]:
    """Parse a Mouser price *string* (``"$1.23"``, ``"1,23 €"``) to a float.

    Mouser returns ``PriceBreaks[].Price`` as a localized, currency-symboled
    string — unlike DigiKey's bare floats. Strategy:
      * strip everything but digits, ``.`` and ``,``;
      * if both separators are present, treat ``,`` as a thousands separator
        (``"1,234.56"`` → ``1234.56``);
      * if only ``,`` is present, treat it as a decimal comma (``"1,23"`` →
        ``1.23``).
    Returns ``None`` when no number can be recovered.
    """
    if isinstance(s, (int, float)):
        return float(s)
    if not isinstance(s, str):
        return None
    cleaned = re.sub(r"[^0-9.,]", "", s)
    if not cleaned:
        return None
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _parse_stock(part: dict) -> Optional[int]:
    """Best-effort in-stock quantity from a ``MouserPart``.

    Prefer the numeric ``AvailabilityInStock`` (``"1234"``); fall back to the
    leading integer of the free-text ``Availability`` (``"1234 In Stock"``).
    Returns ``None`` when neither yields a number.
    """
    in_stock = part.get("AvailabilityInStock")
    if isinstance(in_stock, str) and in_stock.strip().isdigit():
        return int(in_stock.strip())
    if isinstance(in_stock, (int, float)):
        return int(in_stock)
    avail = part.get("Availability")
    if isinstance(avail, str):
        m = re.match(r"\s*([0-9][0-9,]*)", avail)
        if m:
            return int(m.group(1).replace(",", ""))
    return None


def price_at_quantity(
    price_breaks: list[tuple[int, float]], qty: int,
) -> Optional[float]:
    """Unit price at order quantity ``qty`` from ascending ``(qty, price)`` breaks.

    Mouser tiers are "this unit price applies from this quantity up": pick the
    highest break whose quantity is ``<= qty``. When ``qty`` is below the
    smallest break (the part's effective MOQ) we fall back to the smallest
    break's unit price — you'd order at least the MOQ. Returns ``None`` when
    there are no breaks or ``qty < 1``.

    MOQ is NOT enforced here — extended cost (``unit * qty``) is a flat estimate;
    callers needing strict MOQ rounding should layer it on top.
    """
    if not price_breaks or qty < 1:
        return None
    ordered = sorted(price_breaks, key=lambda t: t[0])
    applicable = [p for (q, p) in ordered if q <= qty]
    if applicable:
        return applicable[-1]
    return ordered[0][1]


# Mouser keyword ``searchOptions`` values (per the OpenAPI spec): one of
# None | Rohs | InStock | RohsAndInStock. We accept loose user spellings and
# normalize to the canonical token; an unknown value maps to "" (no filter).
_SEARCH_OPTIONS_CANON: dict[str, str] = {
    "none": "None",
    "rohs": "Rohs",
    "instock": "InStock",
    "rohsandinstock": "RohsAndInStock",
}


def _normalize_search_options(opt: Optional[str]) -> str:
    """Map a loose search-options string to Mouser's canonical token, or "".

    Strips spaces/underscores and lower-cases, so ``"in stock"`` / ``"in_stock"``
    / ``"InStock"`` all resolve to ``"InStock"``. Unknown → "" (no filter).
    """
    if not opt:
        return ""
    key = str(opt).strip().lower().replace(" ", "").replace("_", "")
    return _SEARCH_OPTIONS_CANON.get(key, "")


# --- listing ---------------------------------------------------------------
#
# Field names + accessor surface mirror digikey.PartListing so the duck-typed
# ``resolve_circuit_mpns`` (which reads mpn / manufacturer / unit_price /
# currency / quantity_available / product_status / parameters / datasheet_url)
# works against either backend unchanged.


@dataclass
class MouserPartListing:
    """Selection-oriented view of one Mouser search result.

    Built from a single ``search/keyword`` call — no extra round-trips. Fields
    default to empty/None so schema drift on any one field never sinks the
    whole listing.
    """
    mpn: str
    mouser_pn: str
    manufacturer: str
    description: str
    unit_price: Optional[float] = None
    currency: str = "USD"
    price_breaks: list[tuple[int, float]] = None  # type: ignore[assignment]
    quantity_available: Optional[int] = None
    minimum_order_quantity: Optional[int] = None
    availability: str = ""
    product_status: str = ""
    datasheet_url: str = ""
    product_url: str = ""
    photo_url: str = ""
    category: str = ""
    lead_time: str = ""
    rohs_status: str = ""
    alternate_mpns: list[str] = None  # type: ignore[assignment]
    parameters: dict[str, str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.price_breaks is None:
            self.price_breaks = []
        if self.alternate_mpns is None:
            self.alternate_mpns = []
        if self.parameters is None:
            self.parameters = {}

    def to_dict(self) -> dict:
        """JSON-friendly form for MCP tool output. Always labels the source and
        carries explicit attribution (ToS §5) so Mouser rows stay distinguishable
        from other distributors and never appear "aggregated without distinction"
        (ToS §1). The product/datasheet links are passed through verbatim — §5
        forbids obscuring or disabling them."""
        return {
            "source": "mouser",
            "attribution": ATTRIBUTION,
            "mpn": self.mpn,
            "mouser_pn": self.mouser_pn,
            "manufacturer": self.manufacturer,
            "description": self.description,
            "unit_price": self.unit_price,
            "currency": self.currency,
            "price_breaks": [
                {"qty": q, "unit_price": p} for q, p in self.price_breaks
            ],
            "quantity_available": self.quantity_available,
            "minimum_order_quantity": self.minimum_order_quantity,
            "availability": self.availability,
            "product_status": self.product_status,
            "datasheet_url": self.datasheet_url,
            "product_url": self.product_url,
            "photo_url": self.photo_url,
            "category": self.category,
            "lead_time": self.lead_time,
            "rohs_status": self.rohs_status,
            "alternate_mpns": self.alternate_mpns,
            "parameters": self.parameters,
        }


def _parse_part_listings(raw: dict) -> list[MouserPartListing]:
    """Normalize a Search API response into :class:`MouserPartListing`s.

    Walks ``raw["SearchResults"]["Parts"]``. Tolerant of missing nested
    objects — each field defaults cleanly rather than raising.
    """
    if not isinstance(raw, dict):
        return []
    results = raw.get("SearchResults") or {}
    if not isinstance(results, dict):
        return []
    out: list[MouserPartListing] = []
    for p in results.get("Parts") or []:
        if not isinstance(p, dict):
            continue

        breaks: list[tuple[int, float]] = []
        currency = "USD"
        for pb in (p.get("PriceBreaks") or []):
            if not isinstance(pb, dict):
                continue
            qty = pb.get("Quantity")
            price = _parse_price(pb.get("Price"))
            if isinstance(qty, (int, float)) and price is not None:
                breaks.append((int(qty), price))
            cur = pb.get("Currency")
            if isinstance(cur, str) and cur:
                currency = cur
        breaks.sort(key=lambda t: t[0])
        unit_price = breaks[0][1] if breaks else None

        params: dict[str, str] = {}
        for attr in (p.get("ProductAttributes") or []):
            if isinstance(attr, dict):
                k = attr.get("AttributeName")
                v = attr.get("AttributeValue")
                if k and v not in (None, "", "-"):
                    params[str(k)] = str(v)

        # Mouser's "Min" is the order minimum for the quoted packaging
        # (a string, e.g. "1" or "2,500").
        moq: Optional[int] = None
        raw_min = p.get("Min")
        if raw_min not in (None, ""):
            try:
                moq = int(str(raw_min).replace(",", "").strip())
            except ValueError:
                moq = None

        alternates: list[str] = []
        for ap in (p.get("AlternatePackagings") or []):
            if isinstance(ap, dict):
                apn = ap.get("APMfrPN")
                if apn:
                    alternates.append(str(apn))

        out.append(MouserPartListing(
            mpn=str(p.get("ManufacturerPartNumber") or ""),
            mouser_pn=str(p.get("MouserPartNumber") or ""),
            manufacturer=str(p.get("Manufacturer") or ""),
            description=str(p.get("Description") or ""),
            unit_price=unit_price,
            currency=currency,
            price_breaks=breaks,
            quantity_available=_parse_stock(p),
            minimum_order_quantity=moq,
            availability=str(p.get("Availability") or ""),
            product_status=str(p.get("LifecycleStatus") or ""),
            datasheet_url=str(p.get("DataSheetUrl") or ""),
            product_url=str(p.get("ProductDetailUrl") or ""),
            photo_url=str(p.get("ImagePath") or ""),
            category=str(p.get("Category") or ""),
            lead_time=str(p.get("LeadTime") or ""),
            rohs_status=str(p.get("ROHSStatus") or ""),
            alternate_mpns=alternates,
            parameters=params,
        ))
    return out


def _parse_manufacturer_list(raw: dict) -> dict[str, int]:
    """Normalize a ``manufacturerlist`` response to ``{name: id}``.

    Mouser returns ``{"MouserManufacturerList": {"ManufacturerList": [{
    "ManufacturerName": ..., "ManufacturerId": ...}]}}`` (the schema is untyped
    in the spec, so parse defensively and tolerate id-as-string).
    """
    if not isinstance(raw, dict):
        return {}
    wrapper = raw.get("MouserManufacturerList") or raw.get("ManufacturerList") or {}
    entries = (
        wrapper.get("ManufacturerList") if isinstance(wrapper, dict) else wrapper
    ) or []
    out: dict[str, int] = {}
    for e in entries:
        if not isinstance(e, dict):
            continue
        name = e.get("ManufacturerName") or e.get("Name")
        mid = e.get("ManufacturerId") or e.get("Id")
        if not name or mid in (None, ""):
            continue
        try:
            out[str(name)] = int(mid)
        except (TypeError, ValueError):
            continue
    return out


def _response_errors(raw: dict) -> list[str]:
    """Pull human-readable error messages from a Search API response."""
    if not isinstance(raw, dict):
        return []
    msgs: list[str] = []
    for e in (raw.get("Errors") or []):
        if isinstance(e, dict):
            m = e.get("Message") or e.get("Code")
            if m:
                msgs.append(str(m))
    return msgs


# --- manufacturer ranking (ported from digikey, Mouser spellings) ----------
#
# Mouser also offers a server-side manufacturer filter, but it keys on a
# numeric manufacturerId (resolved via /search/manufacturerlist), not a name.
# Client-side ranking is the lighter, name-based path and matches DigiKey's.


_MFG_ALIASES: dict[str, list[str]] = {
    "texas instruments": ["texas instruments", "ti"],
    "stmicroelectronics": ["stmicroelectronics", "st"],
    "on semiconductor": ["on semiconductor", "onsemi", "on"],
    "onsemi": ["onsemi", "on semiconductor", "on"],
    "nxp": ["nxp", "freescale"],
    "diodes incorporated": ["diodes incorporated", "diodes"],
    "analog devices": ["analog devices", "linear technology", "maxim integrated"],
    "microchip": ["microchip technology", "microchip", "atmel"],
    "infineon": ["infineon technologies", "infineon"],
    "xilinx": ["xilinx", "amd"],
    "amd": ["amd", "xilinx"],
    "murata": ["murata", "murata electronics"],
}
# Radio-silicon vendors live in one shared source (see vendor_aliases.py).
_MFG_ALIASES.update(WIRELESS_MFG_ALIASES)


def _manufacturer_needles(manufacturer: str) -> list[str]:
    """Expand a manufacturer string into lowercase search needles (canonical
    aliases first, else whitespace-split fallback). Case-insensitive."""
    if not manufacturer:
        return []
    canonical = manufacturer.lower().strip()
    if canonical in _MFG_ALIASES:
        return [n.lower() for n in _MFG_ALIASES[canonical]]
    for aliases in _MFG_ALIASES.values():
        lowered = [a.lower() for a in aliases]
        if canonical in lowered:
            return lowered
    return [w for w in canonical.split() if w]


def _rank_listings_for_manufacturer(
    listings: list[MouserPartListing], manufacturer: Optional[str],
) -> list[MouserPartListing]:
    """Stable-sort manufacturer matches to the front (non-matches retained)."""
    if not manufacturer or not listings:
        return listings
    needles = _manufacturer_needles(manufacturer)
    if not needles:
        return listings
    return sorted(
        listings,
        key=lambda l: 0 if any(n in l.manufacturer.lower() for n in needles) else 1,
    )


# --- backend ---------------------------------------------------------------


class MouserBackend:
    """Selection/metadata backend backed by the Mouser Search API.

    Conforms structurally to :class:`FootprintBackend` (``name`` / ``available``
    / ``fetch``) so it can live in the registry, but :meth:`fetch` is a no-CAD
    stub — the working surface is :meth:`search_parts`. See the module docstring
    for the ToS-compliance contract (no caller-side persistence of price/stock).
    """

    name: str = "mouser"

    # Machine-readable compliance markers (Mouser ToS §4/§5). A future caller —
    # e.g. resolve_circuit_mpns or a provenance writer — can check these and
    # refuse to persist this source's returned content. Mouser Data is
    # display-only: it must NOT be cached/stored, baked into a saved spec, or
    # written to a provenance sidecar.
    selection_only: bool = True
    display_only: bool = True

    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        base_url: str = DEFAULT_BASE_URL,
        api_version: str = DEFAULT_API_VERSION,
        calls_per_minute: int = MAX_CALLS_PER_MINUTE,
        calls_per_day: int = MAX_CALLS_PER_DAY,
        rate_limiter: Optional[_RateLimiter] = None,
    ) -> None:
        key = api_key if api_key is not None else credential("MOUSER_API_KEY")
        self._api_key = key.strip() if isinstance(key, str) else key
        self._base_url = base_url.rstrip("/")
        self._api_version = str(api_version)
        # §6: the real ceiling is "the number of calls assigned to you" — let a
        # caller match their key's actual quota rather than the documented default.
        self._limiter = rate_limiter or _RateLimiter(
            per_minute=calls_per_minute, per_day=calls_per_day,
        )

    # -- secret hygiene ------------------------------------------------------

    def _redact(self, text: str) -> str:
        """Strip the API key from any string before it is surfaced.

        urllib errors frequently embed the full request URL — which carries
        ``?apiKey=<key>`` — so a raw ``str(exc)`` in a returned ``meta`` dict
        would leak the credential into the caller's logs. ToS §2 makes key
        secrecy our responsibility; this is the backstop.
        """
        if self._api_key and isinstance(text, str):
            return text.replace(self._api_key, "***REDACTED***")
        return text

    # -- availability --------------------------------------------------------

    @cassette_available("mouser")
    def available(self) -> tuple[bool, str]:
        """Is a key set? Doesn't hit the network — that would cost a call
        against the daily ToS ceiling just to answer 'is this usable'."""
        if not self._api_key:
            return (
                False,
                missing_reason("MOUSER_API_KEY")
                + " — get a free Search API key at https://www.mouser.com/api-hub/",
            )
        return (True, f"Mouser backend ({self._base_url})")

    # -- search --------------------------------------------------------------

    def _search_url(self, endpoint: str) -> str:
        """Build a ``/api/v{ver}/search/{endpoint}?apiKey=...`` URL."""
        assert self._api_key is not None  # guarded by available()
        path = f"/api/v{self._api_version}/search/{endpoint}"
        return f"{self._base_url}{path}?{urlencode({'apiKey': self._api_key})}"

    def _keyword_search_url(self) -> str:
        """Back-compat alias for the keyword endpoint URL."""
        return self._search_url("keyword")

    @supply_cassette("mouser", listing_cls=MouserPartListing)
    def search_parts(
        self, keywords: str, *, limit: int = 10,
        manufacturer: Optional[str] = None,
        search_options: Optional[str] = None,
        manufacturer_id: Optional[int] = None,
    ) -> tuple[list[MouserPartListing], dict]:
        """Keyword/MPN selection search — the working metadata path.

        Returns ``(listings, meta)``. Each :class:`MouserPartListing` carries
        price / stock / lifecycle / parametrics from a single search call.

        ``search_options`` applies a server-side filter (``"InStock"`` /
        ``"Rohs"`` / ``"RohsAndInStock"``; loose spellings normalized) so the
        50-record cap isn't spent on parts you'd discard. ``manufacturer_id``
        (from :meth:`list_manufacturers`) switches to Mouser's server-side
        manufacturer filter (``search/keywordandmanufacturer``); otherwise a
        ``manufacturer`` name floats matching hits to the top client-side
        (alias-aware), keeping non-matches visible.

        Rate-limited to the Mouser ToS ceilings (may briefly block on the
        per-minute window; raises :class:`MouserRateLimitError` on the daily
        ceiling). Never raises on a network/parse error — surfaces it in
        ``meta`` (``total``, ``returned``, or ``error``).

        NOTE (ToS): the returned price/stock are display-time only. Do not
        persist them — see the module docstring.
        """
        kw = (keywords or "").strip()
        if not kw:
            return ([], {"error": "empty keywords"})

        avail, reason = self.available()
        if not avail:
            return ([], {"error": reason})

        records = max(1, min(int(limit), MAX_RECORDS_PER_CALL))
        opt = _normalize_search_options(search_options)
        if manufacturer_id is not None:
            url = self._search_url("keywordandmanufacturer")
            body = {"SearchByKeywordMfrRequest": {
                "manufacturerId": int(manufacturer_id),
                "keyword": kw, "records": records, "startingRecord": 0,
                "searchOptions": opt, "searchWithYourSignUpLanguage": "",
            }}
        else:
            url = self._search_url("keyword")
            body = {"SearchByKeywordRequest": {
                "keyword": kw, "records": records, "startingRecord": 0,
                "searchOptions": opt, "searchWithYourSignUpLanguage": "",
            }}

        try:
            self._limiter.acquire()
        except MouserRateLimitError as exc:
            return ([], {"error": str(exc), "rate_limited": True})

        try:
            raw = _http_post_json(url, body)
        except Exception as exc:  # noqa: BLE001 — surface network errors as meta
            # Redact: urllib errors can embed the apiKey-bearing URL (ToS §2).
            return ([], {"error": self._redact(str(exc))})

        errors = _response_errors(raw)
        if errors:
            return ([], {"error": self._redact("; ".join(errors))})

        listings = _parse_part_listings(raw)
        if manufacturer and manufacturer_id is None:
            listings = _rank_listings_for_manufacturer(listings, manufacturer)

        results = raw.get("SearchResults") or {}
        total = results.get("NumberOfResult") if isinstance(results, dict) else None
        return (
            listings,
            {"total": total if total is not None else len(listings),
             "returned": len(listings)},
        )

    # -- exact part-number lookup (batch) ------------------------------------

    def search_part_numbers(
        self, mpns, *, exact: bool = True, customs_paid: bool = False,
    ) -> tuple[list[MouserPartListing], dict]:
        """Exact part-number lookup via ``search/partnumber``, batched ≤10/call.

        ``mpns`` is an iterable of manufacturer (or Mouser) part numbers. Mouser
        accepts up to 10 per call (``|``-separated, each 3–40 chars), so a long
        BOM costs ``ceil(N/10)`` rate-limited calls instead of N. ``exact``
        sets ``partSearchOptions=Exact``; ``customs_paid`` requests
        duty/customs-inclusive pricing (``mouserPaysCustomsAndDuties``).

        Returns ``(listings, meta)``; ``meta`` carries ``requested``,
        ``returned``, ``calls``, ``skipped`` (out-of-range PNs), and ``errors``.
        Never raises on network/parse failure. Like everything here the result
        is display-only (ToS §4) — do not persist it.
        """
        avail, reason = self.available()
        if not avail:
            return ([], {"error": reason})

        cleaned = [str(m).strip() for m in (mpns or []) if str(m).strip()]
        # Mouser constraint: each part number must be 3–40 chars.
        valid = [m for m in cleaned if 3 <= len(m) <= 40]
        skipped = [m for m in cleaned if not (3 <= len(m) <= 40)]
        if not valid:
            return ([], {"requested": len(cleaned), "returned": 0, "calls": 0,
                         "skipped": skipped,
                         "error": "no part numbers in the 3–40 char range"})

        url = self._search_url("partnumber")
        out: list[MouserPartListing] = []
        errors: list[str] = []
        calls = 0
        for i in range(0, len(valid), 10):
            chunk = valid[i:i + 10]
            body = {"SearchByPartRequest": {
                "mouserPartNumber": "|".join(chunk),
                "partSearchOptions": "Exact" if exact else "None",
                "mouserPaysCustomsAndDuties": bool(customs_paid),
            }}
            try:
                self._limiter.acquire()
            except MouserRateLimitError as exc:
                errors.append(str(exc))
                return (out, {"requested": len(cleaned), "returned": len(out),
                              "calls": calls, "skipped": skipped,
                              "errors": errors, "rate_limited": True})
            calls += 1
            try:
                raw = _http_post_json(url, body)
            except Exception as exc:  # noqa: BLE001
                errors.append(self._redact(str(exc)))
                continue
            chunk_errors = _response_errors(raw)
            if chunk_errors:
                errors.append(self._redact("; ".join(chunk_errors)))
                continue
            out.extend(_parse_part_listings(raw))

        meta = {"requested": len(cleaned), "returned": len(out), "calls": calls,
                "skipped": skipped}
        if errors:
            meta["errors"] = errors
        return (out, meta)

    # -- manufacturer list ---------------------------------------------------

    def list_manufacturers(self) -> tuple[dict[str, int], dict]:
        """``search/manufacturerlist`` → ``{manufacturer_name: manufacturerId}``.

        Fetched LIVE every call — NOT cached to disk (ToS §4 forbids storing
        Mouser content). Use the returned id with ``search_parts(...,
        manufacturer_id=)`` for a server-side manufacturer filter. Returns
        ``(name_to_id, meta)``; never raises (errors surface in ``meta``).
        """
        avail, reason = self.available()
        if not avail:
            return ({}, {"error": reason})
        try:
            self._limiter.acquire()
        except MouserRateLimitError as exc:
            return ({}, {"error": str(exc), "rate_limited": True})
        try:
            raw = _http_get_json(self._search_url("manufacturerlist"))
        except Exception as exc:  # noqa: BLE001
            return ({}, {"error": self._redact(str(exc))})
        errors = _response_errors(raw)
        if errors:
            return ({}, {"error": self._redact("; ".join(errors))})
        name_to_id = _parse_manufacturer_list(raw)
        return (name_to_id, {"count": len(name_to_id)})

    # -- footprint protocol (no-CAD stub) ------------------------------------

    def fetch(self, query: FootprintQuery, out_dir: Path) -> FootprintArtifact:
        """Selection-only: the Mouser Search API serves no CAD/footprint data.

        Always returns ``ok=False`` with an explanatory ``reason`` and **no
        pricing in metadata** (so nothing here can be persisted to a provenance
        sidecar). Use :meth:`search_parts` for selection; fetch CAD from a
        CAD-bearing backend (LCSC / Ultra Librarian) or the generators.
        """
        return FootprintArtifact(
            ok=False,
            source=self.name,
            reason=(
                "Mouser Search API is a selection/metadata source only — it "
                "exposes no CAD/footprint/symbol data. Use search_parts() for "
                "price/stock/lifecycle; fetch CAD from lcsc / ultralibrarian "
                "or the deterministic generators."
            ),
        )


__all__ = [
    "ATTRIBUTION",
    "DEFAULT_BASE_URL",
    "MAX_CALLS_PER_DAY",
    "MAX_CALLS_PER_MINUTE",
    "MouserBackend",
    "MouserPartListing",
    "MouserRateLimitError",
    "price_at_quantity",
]

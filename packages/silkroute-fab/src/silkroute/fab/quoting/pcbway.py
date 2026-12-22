"""PCBWay quote backend (issue SR-262) — documented partner API, key-gated.

PCBWay exposes a *documented* quotation endpoint (unlike JLCPCB's web XHR):
``POST https://api-partner.pcbway.com/api/Pcb/PcbQuotation`` with an
``api-key`` header (schema: api-partner.pcbway.com/Help, captured
2026-07-16). Partner keys are granted by application
(https://www.pcbway.com/api_cooperation.html).

House conventions (mirroring ``footprints/jlc_catalog.py`` /
``footprints/digikey.py``):

* stdlib ``urllib`` only;
* module-scope :func:`_live_quote` as the test mock seam
  (``patch("kicad_mcp.quoting.pcbway._live_quote")``) plus an injectable
  ``transport=`` callable;
* TTL disk cache under ``~/.cache/kicad_mcp/fab_quotes/pcbway/``
  (``XDG_CACHE_HOME`` respected) — errors are never cached;
* one module-wide request lock + minimum interval + exponential backoff
  with injectable ``sleep``;
* API key: constructor arg first, ``PCBWAY_API_KEY`` env fallback;
  ``available()`` reports ``(False, …)`` with **no network** when unset;
  the key is redacted from every error message (Mouser precedent).

The quotation API is built for programmatic price display/ordering by
partners, so results are not persistence-restricted: ``display_only=False``.

Transport-level failures raise :class:`~kicad_mcp.quoting.FabQuoteError`
after retries; callers doing multi-vendor comparison catch per-backend.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional

from silkroute.core.credentials import credential, missing_reason
from silkroute.fab.quoting import FabQuote, FabQuoteError, QuoteSpec

__all__ = ["PcbwayQuoteBackend"]

_QUOTE_URL = "https://api-partner.pcbway.com/api/Pcb/PcbQuotation"
_USER_AGENT = "kicad_mcp/0.1.0 (+https://github.com/gchen19/SilkRoute-public)"
_ENV_KEY = "PCBWAY_API_KEY"

# Politeness: never hit the live endpoint more often than this (seconds).
_MIN_REQUEST_INTERVAL_S = 1.0
_REQUEST_LOCK = threading.Lock()
_LAST_REQUEST_TS = 0.0

# Menus from the PcbQuotation schema (values outside them are rejected by
# the API; we clamp/snap and record what we did in the quote warnings).
_LAYER_MENU = (1, 2, 4, 6, 8, 10, 12, 14)
_TRACK_TIERS_MIL = (8, 6, 5, 4, 3)          # "8/8mil" … "3/3mil"
_HOLE_MENU_MM = (1.0, 0.8, 0.3, 0.25, 0.2, 0.15)
_QTY_MENU = (5, 10, 15, 20, 25, 30, 40, 50, 75, 100, 125, 150, 200, 250,
             300, 350, 400, 450, 500, 600, 700, 800, 900, 1000, 1500,
             2000, 2500, 3000, 3500, 4000, 4500, 5000, 5500, 6000, 6500,
             7000, 7500, 8000, 9000, 10000)

_MASK_MENU = ("Green", "Red", "Yellow", "Blue", "White", "Black", "Purple")
_SILK_MENU = ("White", "Black", "Yellow")

# KiCad copper_finish vocabulary → PCBWay SurfaceFinish strings.
_FINISH_MAP = {
    "HASL": "HASL with lead",
    "HAL SnPb": "HASL with lead",
    "HAL lead-free": "HASL lead free",
    "ENIG": "Immersion gold",
    "ENEPIG": "ENEPIG",
    "OSP": "OSP",
    "Immersion silver": "Immersion Silver",
    "Immersion tin": "Immersion Tin",
    "Hard gold": "Hard Gold",
}


def _utcnow_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def _cache_root() -> Path:
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "kicad_mcp" / "fab_quotes" / "pcbway"


def _redact(text: str, key: Optional[str]) -> str:
    return text.replace(key, "***") if key else text


# --- low-level HTTP boundary (module-scope mock seam) -----------------------


def _live_quote(body: dict, api_key: str, *, timeout: float = 30.0) -> dict:
    """One ``PcbQuotation`` POST. Returns the parsed JSON envelope; raises
    ``urllib.error.URLError`` / ``json.JSONDecodeError`` on transport
    failure. Never logs/echoes the key."""
    req = urllib.request.Request(
        _QUOTE_URL,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "api-key": api_key,
            "User-Agent": _USER_AGENT,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


# --- QuoteSpec → request body ------------------------------------------------


def _snap_qty(qty: int) -> int:
    """Smallest menu quantity >= the ask (the API rejects free-form qty)."""
    for q in _QTY_MENU:
        if q >= qty:
            return q
    return _QTY_MENU[-1]


def _track_tier_mil(spec: QuoteSpec) -> int:
    """Largest (coarsest) track/space tier the board's finest feature fits."""
    mins = [v for v in (spec.min_track_mm, spec.min_space_mm) if v]
    if not mins:
        return 6                                    # PCBWay's default tier
    finest_mil = min(mins) / 0.0254
    for tier in _TRACK_TIERS_MIL:
        if tier <= finest_mil + 1e-6:
            return tier
    return _TRACK_TIERS_MIL[-1]


def _hole_menu_mm(spec: QuoteSpec) -> float:
    if spec.min_drill_mm is None:
        return 0.3
    for h in _HOLE_MENU_MM:
        if h <= spec.min_drill_mm + 1e-6:
            return h
    return _HOLE_MENU_MM[-1]


def _build_body(spec: QuoteSpec, warnings: list[str]) -> dict:
    if spec.layers not in _LAYER_MENU:
        raise ValueError(
            f"PCBWay quotation API offers layer counts {_LAYER_MENU} "
            f"(spec is {spec.layers}-layer)")

    qty = _snap_qty(spec.quantity)
    if qty != spec.quantity:
        warnings.append(
            f"PCBWay quotes fixed quantity tiers; quoting {qty} "
            f"(asked {spec.quantity})")

    finish = _FINISH_MAP.get(spec.surface_finish)
    if finish is None:
        finish = "HASL with lead"
        warnings.append(
            f"surface finish {spec.surface_finish!r} has no PCBWay "
            f"mapping; quoting baseline 'HASL with lead'")

    mask = spec.solder_mask_color.capitalize()
    if mask not in _MASK_MENU:
        warnings.append(f"solder mask {spec.solder_mask_color!r} not on "
                        f"PCBWay's menu; quoting Green")
        mask = "Green"
    silk = spec.silkscreen_color.capitalize()
    if silk not in _SILK_MENU:
        warnings.append(f"silkscreen {spec.silkscreen_color!r} not on "
                        f"PCBWay's menu; quoting White")
        silk = "White"

    outer_oz = max(1, round(spec.outer_copper_oz))
    tier = _track_tier_mil(spec)

    return {
        "BoardType": "Single PCB",
        "Length": round(spec.board_width_mm, 2),
        "Width": round(spec.board_height_mm, 2),
        "DesignInPanel": 1,
        "Layers": spec.layers,
        "Thickness": spec.thickness_mm,
        "Material": "HDI" if spec.has_microvia else "FR-4",
        "FinishedCopper": f"{outer_oz} oz Cu",
        "MinTrackSpacing": f"{tier}/{tier}mil",
        "MinHoleSize": _hole_menu_mm(spec),
        "SolderMask": mask,
        "Silkscreen": silk,
        "SurfaceFinish": finish,
        "ViaProcess": "Tenting vias",
        "Qty": qty,
        "ImpedanceControl": "Yes" if spec.controlled_impedance else "No",
        "returnPriceMatirx": False,     # sic — the API's own spelling
    }


# --- response → FabQuote ------------------------------------------------------


def _parse_response(raw: dict, spec: QuoteSpec, body: dict,
                    warnings: list[str]) -> FabQuote:
    status = str(raw.get("Status", "")).lower()
    if status and status != "ok":
        raise FabQuoteError(
            f"PCBWay quotation error: {raw.get('ErrorText') or raw}")

    price_list = raw.get("priceList") or raw.get("PriceList") or []
    rows = [r for r in price_list if isinstance(r, dict)
            and isinstance(r.get("Price"), (int, float))]
    if not rows:
        raise FabQuoteError(
            f"PCBWay response carried no price rows: {raw}")

    standard = [r for r in rows if r.get("Standard")]
    row = min(standard or rows, key=lambda r: float(r["Price"]))

    qty = int(body["Qty"])
    total = float(row["Price"])
    unit = total / qty

    lead: Optional[int] = None
    if isinstance(row.get("BuildDays"), (int, float)):
        lead = int(row["BuildDays"])

    meta: dict[str, Any] = {
        "build_text": row.get("BuildText"),
        "express_options": [
            {"build_days": r.get("BuildDays"), "build_text": r.get("BuildText"),
             "price": r.get("Price"), "express": bool(r.get("Express"))}
            for r in rows
        ],
        "request_qty": spec.quantity,
        "quoted_qty": qty,
    }
    shipping = raw.get("Shipping")
    if isinstance(shipping, dict):
        meta["shipping"] = {
            "cost": shipping.get("ShipCost"),
            "days": shipping.get("ShipDays"),
            "weight_kg": shipping.get("Weight"),
        }

    return FabQuote(
        backend="pcbway",
        unit_price=round(unit, 4),
        currency="USD",
        qty=qty,
        total_price=round(total, 2),
        lead_time_days=lead,
        price_breaks=[{"qty": qty, "unit_price": round(unit, 4)}],
        line_items={"vendor_total_amortized": round(unit, 4)},
        display_only=False,
        warnings=warnings,
        meta=meta,
    )


# SR-2954: refused, not under-quoted.
_NO_VIA_IN_PAD = ("the PCBWay request mapping has no via-in-pad (filled + "
                  "capped) option; it cannot price that process")


class PcbwayQuoteBackend:
    """Live PCBWay quotation backend (see module docstring).

    ``transport``/``sleep`` are injectable for tests; results are
    TTL-cached on disk (default 6 h — fab pricing moves slowly but does
    move); errors are never cached.
    """

    key = "pcbway"
    display_name = "PCBWay (partner quotation API)"

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        cache_dir: Optional[Path] = None,
        ttl_hours: float = 6.0,
        transport: Callable[..., dict] = _live_quote,
        retries: int = 3,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._api_key = api_key or credential(_ENV_KEY)
        self._cache_dir = Path(cache_dir) if cache_dir else _cache_root()
        self._ttl_s = ttl_hours * 3600.0
        self._transport = transport
        self._retries = max(1, retries)
        self._sleep = sleep

    def available(self) -> tuple[bool, str]:
        if not self._api_key:
            return False, (
                f"{_ENV_KEY} not set (PCBWay partner API key — apply via "
                f"pcbway.com/api_cooperation.html): {missing_reason(_ENV_KEY)}")
        return True, "api key configured"

    # -- cache ---------------------------------------------------------------

    def _cache_file(self, body: dict) -> Path:
        digest = hashlib.sha256(
            json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()[:24]
        return self._cache_dir / f"{digest}.json"

    def _cache_get(self, body: dict) -> Optional[dict]:
        f = self._cache_file(body)
        try:
            entry = json.loads(f.read_text(encoding="utf-8"))
            cached_at = _dt.datetime.fromisoformat(entry["cached_at"])
        except (OSError, ValueError, KeyError, json.JSONDecodeError):
            return None
        age = (_dt.datetime.now(_dt.timezone.utc) - cached_at).total_seconds()
        if age > self._ttl_s:
            return None
        raw = entry.get("raw")
        return raw if isinstance(raw, dict) else None

    def _cache_put(self, body: dict, raw: dict) -> None:
        try:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            self._cache_file(body).write_text(
                json.dumps({"cached_at": _utcnow_iso(), "raw": raw},
                           ensure_ascii=False, indent=1),
                encoding="utf-8",
            )
        except OSError:
            pass  # a broken cache dir must not block quoting

    # -- live -----------------------------------------------------------------

    def _fetch(self, body: dict) -> dict:
        global _LAST_REQUEST_TS
        last_exc: Optional[Exception] = None
        for attempt in range(self._retries):
            if attempt:
                self._sleep(2.0 ** attempt)  # 2s, 4s, ...
            try:
                with _REQUEST_LOCK:
                    wait = _MIN_REQUEST_INTERVAL_S - (
                        time.monotonic() - _LAST_REQUEST_TS)
                    if wait > 0:
                        self._sleep(wait)
                    raw = self._transport(body, self._api_key)
                    _LAST_REQUEST_TS = time.monotonic()
            except Exception as exc:  # noqa: BLE001 — network/JSON → retry
                last_exc = exc
                continue
            return raw
        raise FabQuoteError(_redact(
            f"PCBWay quotation endpoint unreachable after "
            f"{self._retries} attempts: {last_exc}", self._api_key))

    def quote(self, spec: QuoteSpec) -> FabQuote:
        if spec.via_in_pad:
            # SR-2954: the request body sends ViaProcess "Tenting vias"; no
            # via-in-pad value of the API is known, so the vendor price would
            # leave the process out. Refuse rather than under-quote.
            raise ValueError(_NO_VIA_IN_PAD)
        ok, why = self.available()
        if not ok:
            raise FabQuoteError(f"PCBWay backend unavailable: {why}")

        warnings = list(spec.warnings)
        body = _build_body(spec, warnings)

        raw = self._cache_get(body)
        from_cache = raw is not None
        if raw is None:
            raw = self._fetch(body)

        try:
            quote = _parse_response(raw, spec, body, warnings)
        except FabQuoteError as exc:
            raise FabQuoteError(_redact(str(exc), self._api_key)) from None
        if not from_cache:
            self._cache_put(body, raw)
        else:
            quote.meta["served_from_cache"] = True
        return quote

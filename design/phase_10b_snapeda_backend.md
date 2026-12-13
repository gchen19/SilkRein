# Phase 10b — SnapEDA / SnapMagic backend

Implemented 2026-05-30 at the user's request (they created a SnapEDA account
and asked about API access). Companion to `phase_10b_backend_coverage_strategy.md`.

## Status: implemented, key-gated, endpoint shapes UNVERIFIED

`kicad_mcp/footprints/snapeda.py` is now a real `FootprintBackend` (was an
intentional stub). It is **inert until `SNAPEDA_API_KEY` is set**, and is
**not** in `DEFAULT_BACKEND_ORDER` — opt in via
`fetch_footprint(mpn, out, backend="snapeda")`. Until the first live call with
an approved key confirms the request/response shape, every failure is
structured (`ok=False` + reason), never a crash.

This mirrors how the DigiKey backend shipped: wired + tested against mocks,
with the live-shape confirmation deferred to the first real call.

## Two separate gates (don't conflate them)

1. **API access — application-gated.** SnapMagic issues keys after a manual
   review (request at https://www.snapeda.com/get-api/; free + Premium tiers).
   No self-serve OAuth like DigiKey. A regular consumer account does **not**
   include a key. The backend reads `SNAPEDA_API_KEY` (and optional
   `SNAPEDA_API_BASE`).
2. **Licensing — PERMISSIVE for our use (correction).** Content is CC-BY-SA 4.0
   **with the Design Exception 1.0**. Per SnapMagic's license FAQ
   (https://api.snapeda.com/about/FAQ/): *"you can use CAD symbols, footprints,
   and 3D models to design and produce any printed circuit board, regardless of
   the license."* So importing a part into your own KiCad design is fine. The
   restriction is on **re-publishing the CAD files themselves** (re-hosting /
   building a public sharing service), which needs attribution. The
   "...within an EDA tool" clause is in the **website** terms (anti-scraping) —
   an authorized API key is the sanctioned path. The backend stamps CC-BY-SA
   attribution metadata (`license`, `attribution`, `source_url`) on every
   artifact so a downstream public re-share can comply.

   > This corrects the previous `snapeda.py` note, which wrongly said the
   > license forbids EDA-tool use. It does not.

## ⚠ First-live-key verification checklist

When a key arrives, set `SNAPEDA_API_KEY` and run one real `fetch`. The API
surface is isolated in small methods/functions so corrections are one-liners.
Confirm each, and update the matching test mock in `test_snapeda_backend.py`:

| What | Where (snapeda.py) | Assumed (UNVERIFIED) |
|---|---|---|
| Auth scheme | `_auth_headers()` | `Authorization: Apikey <key>` header |
| Search endpoint | `_search_url()` | `GET /v1/parts/search?q=&format=kicad&limit=10` |
| Search response | `_parse_search()` | `{"results":[{part_number, manufacturer, uniqueid, models:{kicad:{url}}, has_symbol, has_footprint, author}]}` |
| KiCad download link | `_extract_kicad_download()` | a `models`/`downloads`/`files` map keyed by a "kicad" format |
| Download payload | `fetch()` step 2 | the URL returns a **ZIP** of `.kicad_sym` + `.kicad_mod` (+ `.step`) |

Likely correction points (from prior SnapEDA experience — docs go stale):
- Auth may be a **query param** (`?api_key=`) rather than a header → fix
  `_auth_headers()` + `_search_url()`.
- The download may be a **two-step** flow (request a token/URL from a
  `/download` endpoint, then GET the file) rather than a direct URL in the
  search result → add a `_resolve_download_url(hit)` call before step 2.
- Field names (`uniqueid`, `models`, …) may differ → `_parse_search` already
  accepts several variants; extend as needed.

If the first call returns `ok=False` with "no KiCad CAD download URL" or
"not a ZIP", dump the raw search/`download` JSON and adjust the mapping — the
reason strings point at exactly which assumption broke.

## Do you even need it?

Probably not for most parts. **LCSC** (tier 4, free, no key) covers ~500k
parts with clean licensing; the user's **Ultra Librarian** account (tier 3.5,
`ul_bundle`/`ul_dir`) covers the curated long tail. SnapEDA is a
mostly-overlapping 4th source — worth having wired once a free key is approved,
but not a current coverage gap. That's why it stays opt-in, out of the default
chain.

## If you want it in `generate_part`'s tier chain

Today it's registry-only (`backend="snapeda"`). To make `generate_part` try it
automatically, add a `_try_snapeda` helper mirroring `_try_lcsc`/`_try_digikey`
and slot it where you want in the cascade (after LCSC seems right — LCSC is
free + needs no key + no attribution burden). Deferred until the key + live
verification land, so we don't wire an unverified tier into the default flow.

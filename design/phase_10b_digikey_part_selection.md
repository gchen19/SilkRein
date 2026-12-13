# Phase 10b — DigiKey part-selection surface (`find_parts`)

Scoped + shipped 2026-05-30, after live verification of the tier-5 DigiKey
backend. Companion to `phase_10b_digikey_kickoff.md` (CAD path) and
`phase_10b_backend_coverage_strategy.md` (why DigiKey).

## Why this exists: the metadata half works, the CAD half is gated

Live verification (`scripts/probe_digikey.py`) showed a clean split in what
the DigiKey V4 API gives us:

| Layer | Status |
|---|---|
| OAuth2 client_credentials | ✅ works (Bearer, ~600 s, disk-cached) |
| Product Search V4 (`/products/v4/search/keyword`) | ✅ rich, reliable |
| `/media` listing | ✅ UL/SnapEDA links discoverable |
| **CAD bundle download** | ❌ **gated** — the "EDA Models" link is an Ultra Librarian *landing page* (`app.ultralibrarian.com/details/<GUID>/...?ref=digikey`) that returns HTML behind a login + `/Export/QueueExport` form, not a ZIP |

So `generate_part`'s tier-5 CAD fetch lands in the kickoff doc's **worst
case** for most parts. But the *search* response is loaded with everything an
agent needs to **select / identify** a part — price, stock, datasheet,
lifecycle, and ~15 parametric specs — in a single call. `find_parts` exposes
exactly that working half.

## Tool: `find_parts(keywords, limit=10, manufacturer=None, in_stock_only=False)`

MCP tool in `server.py` → `DigiKeyBackend.search_parts()` in
`footprints/digikey.py`. One Product Search V4 keyword call; no CAD download,
no file writes. Returns `{ok, count, total, exact_matches, listings[]}`.

Each listing (`PartListing.to_dict()`):

- `mpn`, `digikey_pn`, `manufacturer`
- `description`, `detailed_description`
- `unit_price`, `currency`, `price_breaks` (sorted `[{qty, unit_price}]`)
- `quantity_available`, `product_status` (`Active` / `Obsolete` / …)
- `datasheet_url`, `photo_url`, `product_url`
- `category`, `series`, `rohs_status`, `reach_status`
- `parameters` (`dict[str,str]` parametric specs; `"-"` placeholders dropped)

`manufacturer` floats matching-manufacturer hits to the top (alias-aware —
`"TI"` → Texas Instruments via a reverse-alias lookup added to
`_manufacturer_needles`; this also fixes the CAD path's ranking) but keeps
non-matches visible so alternatives stay on screen.

### Live examples (2026-05-30)

- `find_parts("LM358", manufacturer="TI")` → 142 total; TI parts floated up;
  LM358DR at $0.23, 96 179 in stock, 14 params, datasheet URL.
- `find_parts("3.5A buck battery charger", manufacturer="TI", in_stock_only=True)`
  → BQ25620RYKR, $3.26, 2 618 in stock — free-text parametric discovery works.

## Design choices

- **Search-only, no product-detail round-trip.** The keyword response already
  carries pricing/stock/parametrics; a `/productdetails` call would add latency
  + quota for marginal extra fields. Revisit only if a needed field is missing.
- **Failures go in `meta`/`error`, never raise.** Mirrors the backend's
  fetch-path discipline; the MCP tool returns `{ok: False, error, reason}`.
- **Quota:** 1 call per `find_parts` against the 1k/day free tier (OAuth
  amortized). `limit` capped at 50 (DigiKey's keyword ceiling).

## Not built (deliberately out of scope)

- **Parametric *filter* search** (DigiKey's faceted `FilterOptions`) — the
  response includes `FilterOptions`/`AppliedParametricFiltersDto`; a future
  `find_parts(filters={...})` could narrow by spec server-side. Today we
  keyword-search and the agent filters client-side on `parameters`.
- **BOM pricing roll-up** (`query_bom_pricing(mpns[])`) — natural next tool;
  loops `search_parts` + sums `price_breaks` at a target quantity.
- **CAD download** — gated (see above). Use LCSC (tier 4) or the datasheet
  generator (tiers 1-3) for footprints.

## How to get actual CAD (UL / SnapEDA / LCSC) — findings

The user's question: can we get Ultra Librarian data, or SnapEDA, or LCSC?

- **Ultra Librarian** — no public download API. DigiKey only mirrors a
  *referral* URL to UL's interactive portal (login + per-download export
  form). Headless scraping would be brittle + against UL ToS. **Not viable
  for automated fetch.** But if you have a UL account, the
  **export-then-adopt** path *is* supported: `generate_part` gained
  `ul_bundle=<dir-or-zip>` (explicit, for this part) and `ul_dir=<folder>`
  (standing cache scanned for a sub-dir/.zip whose name contains the MPN) — a
  new **tier 3.5**, ahead of LCSC/DigiKey, since a hand-exported account-
  verified bundle beats a generic auto-convert. No key, no network; walks the
  bundle for `.kicad_mod`/`.kicad_sym`/`.step` via `UltraLibrarianBackend`'s
  offline adopt. `ul_bundle` wins if both given. `ul_dir` match is on the
  normalized (lower-case, alnum-only) name containing the MPN — e.g.
  `ul_BQ25622RYKR/` or `BQ25622RYKR.zip`. Workflow: log into UL → export the
  KiCad bundle → drop it in your `ul_dir`; it auto-adopts by MPN thereafter.
- **SnapEDA / SnapMagic** — has an API, but it's **gated behind manual
  partnership approval** (no self-serve key like DigiKey's OAuth), and its
  CC-BY-SA + "Design Exception" terms **forbid use of the content inside an
  EDA tool**. That's why `footprints/snapeda.py` is an intentional stub.
  **Not viable** on licensing grounds, independent of access.
- **LCSC / EasyEDA** — the one that *works*: free, no API key, already wired
  as `generate_part` **tier 4** via `easyeda2kicad`. Provides symbol +
  footprint (+ 3D) for ~500k parts. **For any part LCSC carries, we already
  get CAD without DigiKey at all.**

**Conclusion:** the realistic CAD stack is (1) LCSC for catalog parts, (2) our
own **datasheet-geometry generator** (tiers 1-3) for the long tail no free
aggregator carries — vendor-independent, needs no CAD portal. DigiKey's value
is **selection/identification metadata** (this tool), not CAD bundles.

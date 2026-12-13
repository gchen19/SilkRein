# JLCPCB instant-quote backend (SR-261) — evaluation, 2026-07-16 → deep-dive 2026-07-18

Status: **DEFERRED — not cleanly implementable as the issue scoped it.** The
rest of epic SR-266 shipped without it (SR-259, SR-260, SR-262, SR-263, SR-264, SR-265);
`_AUTO_ORDER` in `kicad_mcp/quoting/__init__.py` reserves a `jlcpcb` slot.

## Verdict (2026-07-18 deep-dive)

**JLCPCB has no unauthenticated parametric price endpoint** — the premise of
issue SR-261 ("area + layers + qty → price, the same class of endpoint the
assembly catalog fetcher drives") does not exist. The 2026-07-16 note guessed
the endpoint was auth-gated; the follow-up reverse-engineering below shows the
truth is more specific: the endpoint is reachable **without auth or signing**,
but it only prices a **cart line item derived from a server-analyzed Gerber**,
not a set of parameters.

## What was reverse-engineered

The quote SPA (`cart.jlcpcb.com/quote`) is a webpack/Nuxt app. Working from the
downloaded bundles (`shop-cart-static/8580c16.js` runtime + 32 lazy chunks):

1. **Correct endpoint + prefix.** The price call is
   `POST /api/overseas-core-platform/shoppingCart/calculationGoodsCostsNew`.
   The earlier 404s used the wrong service prefix (`/overseas-pcb-order`); the
   prefix module maps the http-wrapper's letters to gateways, and the cart
   store uses `o.n = /overseas-core-platform`. The axios instance is
   `baseURL: "/api"`, `withCredentials: true`, header `x-jlc-platform: desktop`.

2. **Reachable unauthenticated.** With only the `XSRF-TOKEN` cookie from the
   existing smtGood bootstrap (`jlc_catalog._live_search`) echoed as
   `x-xsrf-token`, the endpoint returns a real JSON envelope
   (`{success, code, message, data}`) — no login, no cart session needed to
   get a *response*. `code:400 "Parameter exception"` on `{}`; `code:500
   "System error"` on a plausible `pcbGoodsRequest`.

3. **Signing/encryption is NOT required.** There is a request interceptor that
   can RSA-fetch a public key and encrypt the body (`secretkey` header,
   `y(data,"ENCRYPT",t)`), but it is gated on a **per-request** `config.encrypt`
   flag. The quote call is a plain `r.http.post(url)(data)` with no such flag —
   confirmed empirically: the probes got readable JSON envelopes, not decrypt
   errors. So signing is a dead end to worry about, not a blocker.

4. **The real blocker — it prices an analyzed Gerber, not parameters.** The
   sent `pcbGoodsRequest` is not the flat quote form. It is
   `pcbItemDetail.customerOrderDetail` — an object JLC's server produces from an
   **uploaded + analyzed Gerber** (`fileAccessId`, `technologyDiscernRecordId`,
   `pcbMsg`, computed area/panel fields), then post-processed client-side
   (`Hr(O)`). Hand-built `pcbGoodsRequest` payloads (both a minimal 18-field and
   a maximal 35-field reconstruction from the form defaults) both return
   `code:500` — the server chokes without a real analyzed-board record behind
   the `fileAccessId`.

5. **No simpler endpoint exists.** Enumerating every price/cost/quote path
   across all bundles: every PCB-pricing route is
   `shoppingCart/calculation{,Batch,Bind}GoodsCosts{,New}` (all cart-based), and
   the quote flow's own routes (`/quote/gerberPreview`, `/quote/gerberviewThree`,
   `order/analysisGerber`, `file/uploadGerberByUrl`) confirm a Gerber upload +
   analysis step is mandatory before any price. JLC's web form itself won't show
   a price until you upload a Gerber.

## Paths to ship it (all heavier than the issue assumed)

1. **Gerber-upload flow against the web cart API** (real, but heavy + ToS-risky).
   The repo already produces a Gerber zip (`export_fab_package`), so a backend
   *could*: upload the zip (`file/uploadGerberByUrl` / `order/analysisGerber`)
   → obtain `fileAccessId` + `customerOrderDetail` → call
   `calculationGoodsCostsNew`. Consequences: (a) **post-route only** — needs an
   exported Gerber package, so it can't price a pre-route `BoardSpec` the way
   the analytical/OSHPark backends do; (b) multi-step, brittle against SPA
   changes; (c) ToS: this drives the logged-out web cart programmatically —
   confirm before shipping, gate behind explicit opt-in, set
   `FabQuote.display_only=True`. Pin a captured `calculationGoodsCostsNew`
   request/response as the parser fixture (HAR capture from a real browser
   session is the low-risk way to get one).

2. **Official partner OpenAPI** (`api.jlcpcb.com`) — cleanest ToS story,
   heaviest onboarding: `app_id` + `access_key` + `secret_key`, RSA request
   signing, approval by application. Mirror the DigiKey OAuth token-cache
   pattern (`digikey.py`); `available()` would be key-gated like PCBWay.

Neither is a "clone `pcbway.py` and swap the URL" job. Recommendation: leave
SR-261 deferred unless there is a concrete need for live JLC board prices;
option 1 only makes sense once you accept post-route-only + the ToS posture,
and it's worth a dedicated issue rather than folding into SR-266.

## Meanwhile

JLCPCB-tier pricing is approximated by the analytical model (coefficients
anchored on JLC's published price behavior); real-vendor comparison comes from
OSHPark (offline published rate sheet) and PCBWay (live, key-gated, documented
partner API).

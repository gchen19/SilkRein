# Next-session kickoff prompt — DigiKey / Ultra Librarian backend

Copy the block below verbatim into the first message of the next Claude Code
session. Keep the `▎` prefixes — they render as a callout.

---

▎ Context: kicad_mcp at `~/SilkRoute/kicad_mcp`. Phase 10b is
▎ shipped end-to-end as of HEAD ≈ `0ed3fea`. ~210 tests green across
▎ Phase 10b. Python venv at `kicad_mcp/.venv/`.
▎
▎ Task: implement DigiKey backend with Ultra Librarian CAD extraction as
▎ tier 5 in `generate_part`'s resolution chain. Picks up the long tail of
▎ parts LCSC (tier 4) doesn't have: specialty industrial, RF, aerospace,
▎ high-end FPGAs.
▎
▎ Read first, in order:
▎ 1. `design/phase_10b_backend_coverage_strategy.md` — the "why DigiKey
▎    and not Mouser/SnapEDA" reasoning + open implementation questions
▎    (this kickoff fills in the answers).
▎ 2. This document (`design/phase_10b_digikey_kickoff.md`) — concrete plan.
▎ 3. `kicad_mcp/kicad_mcp/footprints/lcsc.py` — reference implementation
▎    of `FootprintBackend` to mirror.
▎ 4. `kicad_mcp/kicad_mcp/extraction/generate_part.py` — orchestrator
▎    that the new backend hooks into as tier 5 (after `_try_lcsc`).
▎ 5. Memory `project_phase_10b_lcsc_backend_shipped.md` — what worked
▎    and what to watch out for in the LCSC integration; informs the
▎    DigiKey design.
▎
▎ Exit this session with:
▎ - `kicad_mcp/kicad_mcp/footprints/digikey.py` with `DigiKeyBackend`
▎   implementing `FootprintBackend` Protocol. OAuth2 token cache on disk
▎   (default `~/.kicad_mcp_digikey_token.json`). MPN → DigiKey-PN search
▎   via Product Search API. UL bundle download + zip extraction +
▎   `.kicad_sym` / `.kicad_mod` placement.
▎ - `_try_digikey` helper in `generate_part.py`; wired as tier 5
▎   (after `_try_lcsc`). `allow_digikey_fallback=True` default; MCP tool
▎   exposes the opt-out.
▎ - Library_dir integration mirroring LCSC: when set, fold DigiKey-fetched
▎   files into the shared library + register in catalog.
▎ - Optional dep `kicad-mcp[digikey]` in `pyproject.toml`.
▎ - 20-30 new tests in `tests/test_digikey_backend.py`. Every DigiKey API
▎   call mocked — test suite must not hit the network or require an API
▎   key, mirroring `tests/test_lcsc_backend.py` discipline.
▎ - PHASES.md + memory entry + commit.

---

## Pre-session manual checklist (do this BEFORE starting the session)

You need DigiKey API credentials before any of the implementation work
matters. The agent can't do this for you — DigiKey's developer portal
requires browser login + form submission.

1. **Register a DigiKey developer account** at
   `https://developer.digikey.com/` (free; uses your regular DigiKey
   customer account).
2. **Create a "Production" app** in the developer portal (NOT a "Sandbox"
   app — sandbox returns synthetic data that doesn't include real CAD
   models). Pick "Server-to-Server (OAuth Client Credentials)" as the
   grant type. The OAuth client_credentials flow is what we need — no
   user-redirect dance, just a `client_id` + `client_secret` exchange
   for a bearer token.
3. **Subscribe the app to** these API products (must be done explicitly
   per app in the portal):
   - Product Information V4
   - Product Search V4 (or V3 if V4 is gated)
4. **Save the `client_id` + `client_secret`** somewhere accessible.
   Recommended path: env vars `DIGIKEY_CLIENT_ID` / `DIGIKEY_CLIENT_SECRET`
   so the agent can read them without you pasting secrets into prompts.
5. **Verify with a curl smoke test** to catch any sandbox-vs-prod
   misconfiguration before the agent starts coding:

   ```bash
   curl -X POST "https://api.digikey.com/v1/oauth2/token" \
        -H "Content-Type: application/x-www-form-urlencoded" \
        -d "grant_type=client_credentials" \
        -d "client_id=$DIGIKEY_CLIENT_ID" \
        -d "client_secret=$DIGIKEY_CLIENT_SECRET"
   ```

   Expected: JSON response with `access_token`, `expires_in` (~600 s),
   `token_type: "Bearer"`. Anything else (401, 403, sandbox response
   shape) means the app isn't configured correctly — fix that in the
   portal first.

If the curl smoke test fails, the agent's session will be wasted
debugging credentials rather than building the backend. Cost: 5 min of
your time before the session, saves an hour of agent flailing.

## API surface (what we believe, what to verify)

These are reverse-engineered from DigiKey's docs + community wrappers.
**The first agent action in the session must be a live API check** to
confirm the endpoint shapes before coding against them. We learned this
the hard way with SnapEDA (whose docs were stale) and avoided that
trap with LCSC (which had a maintained PyPI package).

### Confirmed: OAuth2 client_credentials

- **Endpoint**: `POST https://api.digikey.com/v1/oauth2/token`
- **Body** (form-urlencoded): `grant_type=client_credentials`,
  `client_id=...`, `client_secret=...`
- **Response**: `{access_token, token_type: "Bearer", expires_in: 600}`
- **Token lifetime**: ~10 minutes (600 s). Refresh by re-running the
  same request; no separate refresh_token in client_credentials flow.

### Confirmed: Product Search

- **Endpoint**: `POST https://api.digikey.com/products/v4/search/keyword`
- **Headers**: `Authorization: Bearer <token>`,
  `X-DIGIKEY-Client-Id: <client_id>`, `X-DIGIKEY-Locale-Site: US`,
  `X-DIGIKEY-Locale-Language: en`, `X-DIGIKEY-Locale-Currency: USD`,
  `Content-Type: application/json`
- **Body**: `{"Keywords": "LM358", "Limit": 5, "Offset": 0}`
- **Response shape** (verify exact field names in the session):
  - `Products[]` array
  - Each product: `ManufacturerPartNumber`, `DigiKeyPartNumber`,
    `Manufacturer.Name`, `DetailedDescription`, `ProductUrl`, etc.

### **NEEDS VERIFICATION**: CAD bundle URL access

This is the load-bearing unknown. DigiKey hosts UL CAD bundles on
their product pages at URLs like
`digikey.com/en/models/<DigiKeyPartNumber>?tab=ultralibrarian`, but
**we're not sure if their API exposes direct download URLs for these
bundles, or if you have to scrape the models page.**

First agent action: spawn an agent to research this specifically.
Three possibilities:

1. **Best case**: Product detail API includes a `Models` or `MediaLinks`
   field with direct UL bundle download URLs. Implementation = ~1 hour.
2. **Likely case**: Have to fetch the `digikey.com/en/models/<pn>` HTML
   page and parse the UL download link out of it. Scraping but
   deterministic since the page structure is stable. Implementation =
   ~2-3 hours.
3. **Worst case**: UL bundle download requires a session cookie + form
   POST that the API doesn't expose. Falls back to "tell the user the
   URL and have them download manually." We'd ship a degraded backend
   that returns the URL as a `reason` string instead of files.

**Verify which case applies before writing the download code.** Agent
prompt: "WebFetch `https://developer.digikey.com/products/v4/search` API
docs + look at `https://github.com/peeter123/digikey-api` and
`https://github.com/peeter123/digikey-api-python` for how community
clients handle CAD downloads. Report endpoint shape + auth requirements."

## Implementation skeleton (mirrors LCSCBackend)

```python
# kicad_mcp/footprints/digikey.py

class DigiKeyBackend:
    """FootprintBackend wrapping DigiKey API + Ultra Librarian bundles."""

    name: str = "digikey"

    def __init__(
        self, *,
        client_id: Optional[str] = None,    # falls back to env var
        client_secret: Optional[str] = None,
        token_cache_path: Optional[Path] = None,
        base_url: str = "https://api.digikey.com",
    ):
        self._client_id = client_id or os.getenv("DIGIKEY_CLIENT_ID")
        self._client_secret = client_secret or os.getenv("DIGIKEY_CLIENT_SECRET")
        self._token_cache_path = token_cache_path or (
            Path.home() / ".kicad_mcp_digikey_token.json"
        )
        self._base_url = base_url
        self._token: Optional[str] = None
        self._token_expires_at: float = 0.0  # unix seconds

    def available(self) -> tuple[bool, str]:
        if not self._client_id or not self._client_secret:
            return (False, "set DIGIKEY_CLIENT_ID + DIGIKEY_CLIENT_SECRET")
        return (True, f"DigiKey backend ({self._base_url})")

    def _get_token(self) -> str:
        """Cache-aware token fetch. Returns valid token, refreshing if needed."""
        now = time.monotonic()
        if self._token and now < self._token_expires_at - 30:
            return self._token  # 30s safety margin
        # Try disk cache first
        if self._token_cache_path.is_file():
            cached = json.loads(self._token_cache_path.read_text())
            if cached["expires_at"] > time.time() + 30:
                self._token = cached["access_token"]
                self._token_expires_at = now + (cached["expires_at"] - time.time())
                return self._token
        # Fetch fresh
        ...

    def fetch(self, query: FootprintQuery, out_dir: Path) -> FootprintArtifact:
        # 1. Resolve MPN → DigiKey part number via search
        # 2. GET product detail or model URL
        # 3. Download UL bundle (zip)
        # 4. Extract .kicad_sym + .kicad_mod into out_dir
        # 5. Return FootprintArtifact mirroring LCSC's shape
        ...
```

## OAuth token persistence design

DigiKey tokens expire in 10 min. The MCP server may run for hours.
Two failure modes to avoid:

1. **Refresh per request** — wastes 50-100 ms per `generate_part` call on
   re-auth. Don't do this.
2. **Lose token across MCP restarts** — every MCP restart costs an OAuth
   roundtrip even though the previous token is still valid. Annoying.

Solution: persist tokens to `~/.kicad_mcp_digikey_token.json`:
```json
{
  "access_token": "...",
  "expires_at": 1747852345.0,
  "client_id_hash": "sha256:abc..."
}
```

- `expires_at` is a unix timestamp (NOT relative seconds — survives
  restarts cleanly)
- `client_id_hash` so a token cached under one client_id doesn't get
  reused under a different one (e.g. user changes DigiKey apps)
- 30-second safety margin: refresh if `expires_at < now + 30`

File permissions: `chmod 0600` on first write. Token is a bearer
credential that grants API access — treat like a password file.

## Tier ordering decision

**Default: tier 5 (after LCSC).** Reasoning:

- LCSC is free + needs no auth → cheapest possible. Run it first.
- DigiKey needs OAuth + counts against the daily quota (1k/day on free
  tier). Run it only when LCSC misses.
- For parts both have, LCSC wins — agent gets identical results faster.
- For parts only DigiKey has (specialty industrial, RF, aerospace), we
  fall through naturally.

Resulting full chain:

| Tier | Source | Cost | Auth |
|---|---|---|---|
| 1 | Checkpoint | $0 | — |
| 2 | Local PDF + extract | ~$0.50 | Anthropic key |
| 3 | Manufacturer URL + extract | ~$0.50 | none (manufacturer URLs) |
| 4 | LCSC fetch | $0 | none (public EasyEDA API) |
| 5 | DigiKey + UL fetch | $0 (within quota) | OAuth2 (DigiKey) |

`generate_part` gains `allow_digikey_fallback=True` default; MCP tool
exposes the opt-out alongside `allow_lcsc_fallback`. Per the LCSC
precedent, tier-4 failure reason cascades into tier 5 and surfaces as
a warning so the agent can debug why we fell through.

## Test mocking strategy

Mirror `tests/test_lcsc_backend.py`. Mock at the **HTTP client boundary**,
not the backend class boundary — that way we exercise the real
backend logic + don't accidentally break it during refactors.

Concrete pattern with `unittest.mock.patch`:

```python
@patch("kicad_mcp.footprints.digikey._http_post")
@patch("kicad_mcp.footprints.digikey._http_get")
def test_resolve_mpn_to_digikey_pn(mock_get, mock_post, tmp_path):
    mock_post.return_value = {"access_token": "x", "expires_in": 600}
    mock_get.return_value = {
        "Products": [{
            "ManufacturerPartNumber": "LM358N",
            "DigiKeyPartNumber": "296-1395-5-ND",
            "Manufacturer": {"Name": "Texas Instruments"},
        }]
    }
    backend = DigiKeyBackend(client_id="x", client_secret="y")
    lcsc_pn, meta = backend.resolve_digikey_pn(FootprintQuery("LM358"))
    assert lcsc_pn == "296-1395-5-ND"
```

Tests to write (~25):
- OAuth: token caching, refresh on expiry, disk cache survives restart,
  client_id_hash mismatch invalidates cache, missing env vars → clean
  refusal, token endpoint failure → clean refusal
- Search: MPN → DigiKey-PN, manufacturer-aware ranking, no matches →
  None, API error → clean refusal
- Download: UL bundle zip extraction → correct files in place, malformed
  bundle → clean refusal, partial bundle (missing .kicad_mod) → partial
  success per LCSCBackend pattern
- Integration: `generate_part` tier-5 fallback when tier 4 fails,
  `allow_digikey_fallback=False` skips tier 5, library_dir registration
  works for DigiKey parts

## Optional dependency declaration

In `pyproject.toml`:

```toml
[project.optional-dependencies]
...
# DigiKey + Ultra Librarian backend — wraps DigiKey's OAuth2 API for
# the long-tail parts LCSC doesn't carry. Requires DIGIKEY_CLIENT_ID
# and DIGIKEY_CLIENT_SECRET env vars set before runtime (see
# design/phase_10b_digikey_kickoff.md for setup).
digikey = []   # no third-party deps — use stdlib urllib + json
```

Note: pure stdlib implementation. We deliberately avoid `requests` /
`httpx` / `digikey-api-python` etc. because:
- The HTTP surface is 3 endpoints with simple JSON bodies; stdlib
  urllib is sufficient.
- Avoiding a community DigiKey wrapper means we're not exposed to its
  maintenance status (the popular `digikey-api` PyPI package hasn't
  been updated since 2023; the `digikey-api-python` fork is more
  active but adds another dep).
- One less dep to declare; backend works with `pip install kicad-mcp`
  (no `[digikey]` extra needed).

## Out of scope for this session

These are tempting but should NOT bloat the session:

- **DigiKey 3D model (`.step`) extraction.** UL bundles include `.step`
  but we don't use them yet (no 3D viewer integration). Skip.
- **DigiKey product metadata for BOM use** (price, stock, suppliers).
  Different problem; would be a separate `query_part_pricing()` tool.
- **Multi-region locale handling.** Default US/USD/en. Don't add a
  `--locale` knob until someone asks.
- **`refresh_token` flow.** Client-credentials grant has no
  refresh_token — re-do the auth dance. The 10-min token + cache is
  enough.
- **Octopart / Nexar as alternative backend in same session.** Per
  the strategy doc, Octopart's CAD downloads proxy SnapEDA — not
  useful for us.

## Exit criteria

- All 25-ish new tests pass; full Phase 10b suite stays at 210+ passing
  (no regressions in tiers 1-4).
- `generate_part("AD9361BBCZ")` (high-end ADI part not on LCSC) reaches
  tier 5 and returns valid `.kicad_mod` + `.kicad_sym` from a real
  DigiKey UL bundle.
- `generate_part("LM358")` still tier-1 hits (cache > everything).
- `generate_part("ATMEGA328P-PU")` still tier-4 hits (LCSC > DigiKey).
- MCP tool `generate_part` has the new `allow_digikey_fallback` param.
- PHASES.md + memory entry + clean commit.

## References to existing code patterns (read first)

- `kicad_mcp/footprints/lcsc.py` — closest sibling. Same Protocol,
  same shape, similar mock test strategy.
- `kicad_mcp/footprints/backends.py` — `FootprintBackend` Protocol +
  `FootprintQuery` / `FootprintArtifact` dataclasses to conform to.
- `kicad_mcp/extraction/generate_part.py::_try_lcsc` — the pattern
  `_try_digikey` should mirror. Especially the `library_dir` hook
  via `_register_lcsc_with_library`.
- `tests/test_lcsc_backend.py` — mock-at-HTTP-boundary pattern + the
  test-organization pattern (pure helpers → fetch unit tests →
  integration with `generate_part`).
- `design/phase_10b_backend_coverage_strategy.md` — strategic context
  + the "if you must add a backend, DigiKey" reasoning.

Estimated effort: **~1 focused session** if the API research finishes
in the first 30 min and confirms the "best case" or "likely case" for
CAD download. **~1.5 sessions** if it lands in the "worst case" where
UL download needs HTML scraping plus session cookies.

# Getting DigiKey API credentials for kicad_mcp tier-5

Companion to `design/phase_10b_digikey_kickoff.md`. Once you complete these
steps and set the env vars, `generate_part`'s tier-5 DigiKey + Ultra
Librarian fallback can hit the live API.

Estimated time: 5–10 min. Free tier covers our use case (1,000 calls/day).

## Prereq

A regular DigiKey customer account (free, same one used for ordering parts).
Create one at digikey.com first if you don't have it.

## 1. Sign in to the developer portal

Go to **https://developer.digikey.com/** and click **Sign In** (top right).
Use your normal DigiKey customer credentials — there's no separate developer
signup. First time signing in, it'll prompt you to accept the developer
Terms of Service.

## 2. Create an organization (one-time, if you've never made one)

Top-right user menu → **My Organizations** → **Create Organization**.

- "Organization Name" can be anything (e.g. your name, or
  `kicad-mcp-personal`).
- This is just a container for your apps; you can have multiple apps per
  org.

Skip this step if you already have an organization listed.

## 3. Create a Production app

From your organization page, click **Production Apps** (left sidebar) →
**Create App** (or the equivalent "+ New App" button).

Fill in:

- **App Name:** anything memorable, e.g. `kicad-mcp`
- **Description:** anything, e.g. `Programmatic part lookups for KiCad`
- **OAuth Callback URL** (a.k.a. Redirect URI): enter `https://localhost`
  even though we won't use it. DigiKey requires *something* in this field;
  the OAuth client_credentials flow we use ignores it entirely.
- **Customer ID:** leave blank or use your DigiKey customer number if
  shown — not required for our flow.

⚠️ **Important: pick "Production", not "Sandbox".** Sandbox apps return
synthetic data that doesn't include real CAD models. The kickoff doc
specifically calls this out.

Click **Create**.

## 4. Subscribe the app to the right API products

After the app is created, you land on its detail page. Find the **APIs**
or **Subscriptions** tab. Subscribe (one click each) to:

- **Product Information V4** — gives us `/products/v4/search/keyword` and
  `/products/v4/search/{pn}/media`
- **OAuth (Client Credentials)** — usually subscribed by default but
  verify; this is the auth product

Some products show a "Free" badge with a daily quota (1,000 calls/day on
the free tier — fine for our use case). Click **Subscribe** on each.

If you see a "Pending Approval" status, wait for the email (usually
immediate for free tier; can take a few hours).

## 5. Copy the credentials

On the app detail page you'll see two values:

- **Client ID** — looks like a long alphanumeric string, e.g.
  `a1b2c3d4-e5f6-7890-abcd-ef1234567890`
- **Client Secret** — same shape; revealed by clicking a "Show" / eye icon

⚠️ **Treat the Client Secret like a password.** Anyone with it can hit
DigiKey's API as you and burn your quota.

## 6. Export the env vars

Add these to your shell rc (`~/.bashrc`, `~/.zshrc`, or wherever):

```bash
export DIGIKEY_CLIENT_ID='your-id-here'
export DIGIKEY_CLIENT_SECRET='your-secret-here'
```

Then `source ~/.bashrc` (or open a new terminal).

⚠️ **Don't paste these into Claude prompts** — once they're in the shell
env, the agent reads them via `os.getenv()` without ever seeing the values
themselves.

## 7. Smoke-test before using the backend

The kickoff doc's exact curl check — run it to confirm everything's wired
up:

```bash
curl -X POST "https://api.digikey.com/v1/oauth2/token" \
     -H "Content-Type: application/x-www-form-urlencoded" \
     -d "grant_type=client_credentials" \
     -d "client_id=$DIGIKEY_CLIENT_ID" \
     -d "client_secret=$DIGIKEY_CLIENT_SECRET"
```

**Expected:** a JSON response with `access_token` (long opaque string),
`expires_in: 600`, `token_type: "Bearer"`.

**If you get:**

- `401 Unauthorized` → client_id/secret typo, or app not yet approved
- `403 Forbidden` → app exists but not subscribed to the right API
  products (step 4)
- A response that doesn't look like the above → you probably made a
  Sandbox app instead of Production

## 8. Verify tier-5 end-to-end

Once the curl smoke test succeeds, you can validate the full pipeline:

```python
from kicad_mcp.extraction import generate_part

# A part LCSC doesn't carry — should fall through tier 4 and land on tier 5.
result = generate_part("AD9361BBCZ", manufacturer="Analog Devices")
print(result.source)        # expected: "digikey"
print(result.kicad_mod_path)
print(result.kicad_sym_path)
print(result.warnings)      # will include tier-3 + tier-4 fall-through reasons
```

If the first live call returns `ok=False` with `"no Ultra Librarian CAD
bundle linked"`, dump the full /media response to see what `media_type`
strings DigiKey actually uses, and extend `_CAD_KEYWORDS` in
`kicad_mcp/footprints/digikey.py` accordingly. See the "Open unknown" note
in `project_phase_10b_digikey_backend_shipped.md` for context.

## Token cache

After step 7 succeeds (whether via curl or the Python smoke test), the
backend writes a cached token to `~/.kicad_mcp_digikey_token.json` (mode
0600). The cache survives MCP-server restarts; tokens auto-refresh when
they're within 30 s of expiry. To force a re-auth, delete the file.

## Quota monitoring

Free tier: 1,000 calls / day, 240 / minute. Each `generate_part` tier-5
hit costs 2–3 calls (OAuth + search + media; OAuth is amortized across
the 10-min token lifetime). Heavy iteration could exhaust the daily cap;
the dev portal shows per-app usage on the app detail page.

If you hit the cap, the backend surfaces the rate-limit error as a clean
tier-5 failure and `generate_part` returns its combined-error message.
No retry-with-backoff today — opening a follow-up if usage patterns make
that worth adding.

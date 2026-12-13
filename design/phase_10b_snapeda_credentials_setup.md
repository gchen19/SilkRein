# Getting a SnapEDA / SnapMagic API key for kicad_mcp

Companion to `design/phase_10b_snapeda_backend.md` (implementation +
verification checklist). Once you have a key and set the env var, the
`snapeda` backend can hit the live API for further evaluation.

Unlike DigiKey (instant self-serve OAuth), SnapMagic's API is
**application-gated** — you request access and they issue a key after a manual
review. So this is partly "fill a form and wait," not a 5-minute self-serve
flow.

## Prereq

A SnapMagic Search account (formerly SnapEDA; free). Create one at
https://www.snapeda.com/account/signup/ if you don't have it.

## 1. Request API access

Go to **https://www.snapeda.com/get-api/** and click **Request Access / Get an
API key** and complete the form. Notes:

- There are **free and Premium** tiers ("two APIs depending on how you intend
  to use the data"). Ask for the **free** tier for evaluation.
- The use case they expect is distributors / manufacturers embedding parts on
  their own sites, but individuals can apply. In the "use case" field, describe
  it plainly: *programmatic symbol/footprint lookup for my own KiCad PCB
  designs via a local tool* — which is squarely within the CC-BY-SA +
  Design-Exception license (see §6).
- If there's no obvious form, email them (the get-api page lists a contact) and
  ask for a free evaluation API key.

## 2. Wait for approval

This is the gate that takes real time — a human reviews the request. Could be
hours or a few days. There's nothing on our side that unblocks it; the backend
stays inert until the key exists.

## 3. Copy the key

When approved you'll receive an API key (and possibly a base URL / docs link).
**Treat the key like a password** — anyone with it can spend your quota.

Keep any docs they send: that's the authoritative endpoint reference, and it
tells you whether our UNVERIFIED assumptions (see §5) are right.

## 4. Set the env vars

Add to your shell rc (`~/.bashrc`, `~/.zshrc`, …):

```bash
export SNAPEDA_API_KEY='your-key-here'
# Optional — only if they give you a non-default base URL:
# export SNAPEDA_API_BASE='https://api.snapeda.com'
```

Then `source ~/.bashrc` (or open a new terminal).

⚠ **Gotcha (we hit this with DigiKey):** most `~/.bashrc` files early-return
for *non-interactive* shells, so a script / the MCP server may not see the var
even though your interactive terminal does. Make sure the variable is exported
in the environment the **MCP server (or your eval script) actually runs under** —
e.g. put it above the interactive-guard in `~/.bashrc`, in `~/.profile`, or in
the service/launcher env. To load just this var into a one-off non-interactive
shell: `eval "$(grep -E '^\s*export\s+SNAPEDA' ~/.bashrc)"`.

⚠ **Don't paste the key into a Claude prompt** — once it's in the shell env,
the backend reads it via `os.getenv()` without the value ever being shown.

## 5. Smoke-test through the backend (the real eval path)

DigiKey has a clean OAuth curl smoke test; SnapMagic's exact request shape is
**UNVERIFIED in our backend** (the reference is behind the approval gate, and
this repo has been bitten by stale SnapEDA docs before). So the meaningful
first check is to run our backend against a known-common part and read the
result:

```python
from pathlib import Path
from kicad_mcp.footprints import FootprintQuery, SnapedaBackend

backend = SnapedaBackend()
print(backend.available())          # -> (True, "...UNVERIFIED...") once key is set

art = backend.fetch(
    FootprintQuery("LM358", manufacturer="Texas Instruments"),
    Path("/tmp/snapeda_eval"),
)
print("ok:", art.ok)
print("reason:", art.reason)
print("files:", art.kicad_mod_path, art.symbol_path)
print("meta:", art.raw_metadata)    # license/attribution + matched_mpn on success
```

Or via the registry (records a structured attempt):

```python
from kicad_mcp.footprints.registry import fetch_footprint
res = fetch_footprint("LM358", Path("/tmp/snapeda_eval.pretty"), backend="snapeda")
print(res.ok, res.reason, res.attempts)
```

**Interpreting the first result:**

- `ok=True` with files → the assumed shape happened to be right. 🎉
- `ok=False` with **"no SnapMagic match"** → search ran but parsing found no
  results: the search response field names differ → fix `_parse_search`.
- `ok=False` with **"no KiCad CAD download URL"** → matched a part but couldn't
  find the KiCad download link → fix `_extract_kicad_download`.
- `ok=False` with **"not a ZIP"** → the download URL returned HTML/JSON (likely
  an auth redirect or a two-step download token flow) → fix `_auth_headers` /
  add a `_resolve_download_url` step.
- An HTTP 401/403 in the reason → the auth scheme is wrong (header vs
  `?api_key=` query param) → fix `_auth_headers` + `_search_url`.

Each of these maps to a one-method fix. The full table is in
`design/phase_10b_snapeda_backend.md` → "First-live-key verification checklist."
Dump the raw JSON while iterating:

```python
from kicad_mcp.footprints import snapeda
print(snapeda._http_get_json(backend._search_url(FootprintQuery("LM358")),
                             backend._auth_headers()))
```

After correcting a method, update the matching mock in
`tests/test_snapeda_backend.py` so the encoded shape stays truthful.

## 6. Licensing reminder

SnapMagic content is **CC-BY-SA 4.0 + Design Exception 1.0**. Using a fetched
part in your own KiCad design is permitted ("...regardless of the license").
If you ever **publicly re-share** the CAD files or derivatives, you must
attribute SnapMagic + the original author — the backend stamps that into
`art.raw_metadata` (`license`, `attribution`, `source_url`) so you have it.
Honor any additional terms attached to your specific API key.

## 7. Quota

Free vs Premium tier limits aren't published — they'll be in your approval
email / the docs they send. The backend does no caching or rate-limiting yet;
if you iterate hard during eval, watch for 429s and slow down. (We can add a
token/looks-like-DigiKey quota guard later if it matters.)

## 8. Do you even need it?

For most parts, no — **LCSC** (free, no key, tier 4) covers ~500k parts, and
your **Ultra Librarian** account (tier 3.5, `ul_bundle`/`ul_dir`) covers the
curated long tail. SnapEDA is a mostly-overlapping extra source. Worth wiring
once the free key is approved and verified, but it's not a current coverage
gap — which is why it's opt-in (`backend="snapeda"`), not in the default chain.

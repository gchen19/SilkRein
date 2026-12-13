# Phase 10b — backend coverage strategy

Scoped 2026-05-20 after the LCSC/EasyEDA tier-4 fallback shipped (commit `e523e06`).
Planning document for "should we add more backends?" decisions in future sessions.

## TL;DR

**We're at diminishing returns on backend coverage.** The current 4-tier
`generate_part` (checkpoint → local PDF → fetch + extract → LCSC) covers
~95% of hobby/maker/charger-class parts. Adding more backends pursues a
long tail that mostly doesn't matter for the realistic user base.

**If you're going to add one more backend anyway, pick DigiKey** — real
coverage gain (~10× more parts, including specialty/RF/aerospace/high-end
FPGAs), clean OAuth2 + REST, no ToS gotchas. Skip everything else.

**Better-leverage adjacent directions** when you do come back to this
area:
1. **KiCad HTTP library standard** — invert the model. Expose generated
   parts TO KiCad as a library server so the agent's output shows up in
   KiCad's library browser automatically (no manual library-table edits).
2. **Pinout-table extraction** for BGAs — geometry generator already
   emits `A1..PN` named pads; an LLM extractor pass over the datasheet's
   pinout table would map `"A1 = VCCIO_3"` automatically, finally
   making generated BGA parts usable in schematics without hand-mapping.

Both are higher leverage than another aggregation backend because they
unlock end-to-end flows the agent currently can't complete, vs. covering
parts that 95% of users won't touch.

## Where we are today

`generate_part` resolution order, cheapest first:

| Tier | Source | Cost | Coverage |
|---|---|---|---|
| 1 | Checkpoint hit | $0, instant | 6 corpus parts hand-labeled today; grows with use |
| 2 | Local PDF + extract | ~$0.50, ~30 s | Any part with a manually-dropped datasheet |
| 3 | Fetch + extract | ~$0.50, ~35 s | TI / ST / ON Semi / NXP / Diodes / ADI / Xilinx (URL resolver hits) |
| 4 | LCSC fallback | $0, ~3 s | ~500k parts, including **Microchip / Infineon / AMD / Maxim** (URL resolver gaps) |

Parametric generators (no LLM, no fetching) cover all standard silicon
families plus connectors via `generate_connector`. See
`PHASES.md`'s "Family coverage extension" entries for the complete list.

## What the remaining gaps actually are

Three classes of failure today, in decreasing frequency:

1. **Brand-new parts** not yet on LCSC AND no resolvable manufacturer URL.
   Typical lag is a few weeks for LCSC to index a fresh release; until
   then the agent has to fall back to manual hand-drop into the corpus
   (tier 2).
2. **Specialty industrial / RF / aerospace / mil-spec parts** outside the
   LCSC catalog entirely. These tend to live on DigiKey, Mouser, or the
   specialty vendor's own site. Cost-benefit: low — these users typically
   have their own established PDM tooling already.
3. **BGAs / WLCSPs from FPGA / large-MCU vendors.** The geometry generator
   works fine; what's missing is the (ball, signal) mapping table that
   lives in a SEPARATE section of the datasheet from the mechanical
   drawing. UL bundle currently the user's manual escape hatch.

Class (1) self-resolves over time. Class (2) is the niche DigiKey would
help with. Class (3) is the pinout-table extraction work below.

## Backend options evaluated

### DigiKey API (the only viable third backend)

- **Coverage**: ~10M parts (vs LCSC's ~500k). Includes high-end FPGAs,
  RF specialty parts, aerospace-grade ICs, mil-spec connectors. Anything
  DigiKey actually sells.
- **Auth**: OAuth2 with free developer account. Documented and stable.
- **CAD path**: DigiKey's product detail API returns a `models`
  relationship link → per-part bundle (`.kicad_mod` + `.kicad_sym` + `.step`).
- **License**: distributor of vendor-provided CAD; no SnapEDA-style ToS
  gotchas around redistribution. Read DigiKey ToS before shipping.
- **Effort estimate**: ~200 LOC for the `DigiKeyBackend`, mirroring
  `LCSCBackend` shape. Add to `generate_part` as tier 5 (after LCSC),
  since LCSC is free and DigiKey requires OAuth refresh.
- **Verdict**: best candidate if you decide to add one. Real incremental
  coverage. Clean integration.

### Octopart / Nexar GraphQL (search-only, not for CAD)

- **Strength**: amazing cross-reference search ("find me an equivalent
  to X"). Aggregates pricing + stock + datasheet links across distributors.
- **Weakness for our use case**: CAD downloads in their response payload
  mostly **proxy SnapEDA** (the backend we already discarded for ToS
  reasons). You'd get clean metadata but the actual `.kicad_mod` link
  still goes through the gate we're trying to avoid.
- **Verdict**: skip for CAD. Could be useful as a separate
  `find_equivalent_part(mpn)` MCP tool someday — that's a different
  feature, not a backend.

### GitHub vendor libraries (TI, ADI, ST)

- **Mechanism**: git clone a vendor's published KiCad library, grep for
  the part name.
- **Coverage**: curated subsets of each vendor's catalog. ADI's library
  is solid (~thousands of parts), TI's is decent, ST's is partial. Most
  of what they publish is also on LCSC.
- **Maintenance**: stale frequently — these repos lag the manufacturer's
  actual part releases.
- **Verdict**: low marginal value over LCSC.

### Mouser API

- **Strictly worse than DigiKey** — similar OAuth model, smaller CAD
  coverage. Skip.

### ComponentSearchEngine.com

- **Paid only.** Skip.

### Ultra Librarian (direct)

- **No public REST API.** Their files are reachable via DigiKey's
  product page (`digikey.com/en/models/<digikey-pn>?tab=ultralibrarian`)
  but that's the DigiKey integration above, not a separate backend.

## Higher-leverage alternative directions

When you do come back to this area, these unlock NEW flows rather than
covering more parts:

### KiCad HTTP library standard (KiCad 8+)

KiCad 8 introduced an HTTP-based library backend — KiCad's library
browser can point at a URL and load symbols/footprints from a remote
server instead of `.kicad_sym` files on disk.

**What this would do for `generate_part`:** instead of the agent
generating a `.kicad_mod` and the user manually editing their project's
library table to point at it, the agent's generated parts would
**appear in KiCad's library browser automatically** when the project
is configured to use our library server.

**Effort:** a small Flask/FastAPI server that exposes:
- `GET /libraries` — list available libraries
- `GET /libraries/<lib>/parts` — list parts in a library
- `GET /libraries/<lib>/parts/<part>` — return symbol + footprint

Plus reading the KiCad HTTP library spec to match its expected JSON
shape. ~300 LOC. Could be exposed as `kicad-mcp serve-library` and
the user adds one URL to their KiCad library table once.

**Why this matters:** closes a real friction point. Today the agent
emits `.kicad_mod` files but adding them to a KiCad project takes
manual library-table editing. With the HTTP backend, generated parts
just *appear*.

### Pinout-table extractor (BGA unlock)

The `bga()` generator is geometry-only on purpose — pads come out
named `A1..PN`. The (ball, signal) mapping lives in a separate table
in the datasheet (typically labeled "Pin Description" or "Ball Out").

**What this would do:** an LLM extractor pass that takes the same PDF
the geometry extractor uses, finds the pin-description table, and
returns `dict[str, PinInfo]` where keys are ball designators (`"A1"`)
and values are `(name, function, description)`.

Combined with the symbol builder, this would let BGAs flow through
the same `generate_part` pipeline silicon parts use today —
`generate_part("XC7A35T-1CPG236I")` → working symbol + footprint with
real signal names.

**Effort:** ~150 LOC for the table extractor (mirrors
`extract_footprint_dims` design); ~30 LOC to wire it into the symbol
builder for BGA family parts. Pairs naturally with `Pin.side` overrides
since user-meaningful side assignment matters more for BGAs (group by
power island, by interface bank, etc.) than for SOIC ICs.

**Why this matters:** the Phase 10b corpus has 2 Artix-7 BGAs (`XC7A200T`,
`XC7A35T`) sitting at `ultralibrarian_available=true` — a permanent
"escape hatch" marker that closes if we ship this.

## Decision criteria — when to revisit backends

Revisit this question only if one of:

1. **User reports a specific real-world part `generate_part` can't reach
   AND that's not on LCSC AND that needed a DigiKey lookup to find.** That's
   the concrete signal that the niche-DigiKey-coverage matters in practice.
2. **A new free aggregator emerges** with broader coverage than LCSC and
   permissive licensing. Periodically worth a 30-min market scan.
3. **`generate_part` becomes a load-bearing piece of an actual user's
   board-design flow** (vs. our solar_charger testbed). At that point
   real usage will surface which gaps actually bite.

Without one of those signals, "add more backends" is scope creep. The
implementation cost is small per backend, but each one is API surface
that needs maintenance, tests, and reasoning about per-backend failure
modes. The 4-tier setup we have now is the right complexity for the
problem.

## Open questions to resolve before implementing DigiKey (if/when)

If you do come back and decide DigiKey is the priority:

1. **OAuth refresh cycle** — DigiKey tokens expire (typically 30 min).
   The backend needs to handle refresh transparently so the MCP tool
   doesn't surface auth errors mid-flow. Probably a `_DigiKeyAuth`
   helper that caches tokens to disk and refreshes lazily.
2. **Per-call rate budgeting** — DigiKey free tier: 240 calls/min,
   1k/day. Worth gating with a soft-warning when approaching the daily
   cap; agents in a tight loop could exhaust it.
3. **DigiKey part number vs MPN** — the API takes DigiKey part numbers
   (`296-1395-5-ND`), not MPNs. Need to add a search step that maps
   MPN → DigiKey PN, similar to how LCSCBackend maps MPN → LCSC ID.
4. **Tier ordering** — does DigiKey go before or after LCSC in the
   fallback chain? Arguments for "before": broader coverage. Arguments
   for "after": LCSC is free, DigiKey OAuth is friction. Default
   to **after LCSC** (tier 5); the rare DigiKey-only parts pay the
   OAuth tax, the common parts stay free.

## Related references

- `PHASES.md` — "Family coverage extension" + "LCSC / EasyEDA backend"
  entries describe what's in HEAD today
- Memory entry `project_phase_10b_lcsc_backend_shipped.md` — implementation
  details + watch-outs for the tier-4 fallback
- Memory entry `project_phase_10b_generate_part_shipped.md` — tier 1-3
  resolution + manufacturer-prefix inference
- `kicad_mcp/footprints/backends.py` — `FootprintBackend` Protocol that
  any new backend implements
- `kicad_mcp/footprints/lcsc.py` — reference implementation (`LCSCBackend`)
  to mirror when adding DigiKey

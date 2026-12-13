# Phase 10b corpus — manual datasheet drops

The auto-fetcher (`python -m kicad_mcp.datasheets corpus`) handles parts
behind cooperative CDNs (TI lit, public ON Semi PDFs). Parts gated by
WAF fingerprinting, HTML portal auth, or whose datasheet has no
land-pattern page need manual help.

## Status

11 of 13 tier 1–3 entries now have `datasheet.pdf` on disk. The 2 Artix
entries deliberately have no PDF — see "UltraLibrarian path" below.

## Datasheet drops (current state: all dropped)

For reference, these parts were dropped manually after the fetcher's
URLs got WAF-blocked or 404'd. Listed here in case the files ever go
missing and need re-acquiring.

| Slug | Part number | Where to look in a browser |
|---|---|---|
| `27C256_DIP28` | `M27C256B` | `https://www.st.com/resource/en/datasheet/m27c256b.pdf` (ST CDN fingerprints scripted clients; browser works) |
| `LM7805_TO220` | `LM7805` | TI hosts under the LM340 family rename: `https://www.ti.com/lit/ds/symlink/lm340.pdf` — the `lm7805.pdf` slug 404s |
| `MMBT3904_SOT23` | `MMBT3904` | `https://www.onsemi.com/pdf/datasheet/mmbt3904-d.pdf` (Akamai 403s tool UAs; browser works) |
| `STM32F407VET6_LQFP100` | `STM32F407VET6` | `https://www.st.com/resource/en/datasheet/stm32f407vg.pdf` (or vet6 sibling) |
| `STM32L412_WLCSP36` | `STM32L412K8U` | `https://www.st.com/resource/en/datasheet/stm32l412k8u.pdf` |
| `iMX_RT1062_MAPBGA196` | `MIMXRT1062DVL6A` | NXP's path rotates; search `MIMXRT1062DVL6A datasheet` on nxp.com and download from the product page |

## UltraLibrarian path (the 2 remaining)

The Artix-7 entries' authoritative geometry isn't in any AMD-published
datasheet — DS181 is electrical-only, and UG475 is gated behind the
docs.amd.com HTML portal. UltraLibrarian publishes manufacturer-vetted
KiCad footprints for both packages, free via DigiKey.

The corpus has first-class UL support (`seed_pads_from_ultralibrarian`
in `kicad_mcp/corpus/seed.py`) — drop the `.kicad_mod` and the BGA pad
geometry is populated automatically. Pin-function classification still
needs a human; pad geometry is free.

| Slug | DigiKey UL link | Drop the .kicad_mod into |
|---|---|---|
| `XC7A200T_FBG484` | https://www.digikey.com/en/models/3925779?tab=ultralibrarian → "Download Free" → KiCad | `tier3_bga/XC7A200T_FBG484/ultralibrarian/` |
| `XC7A35T_FTBGA256` | search `XC7A35T-1FTG256C` on digikey.com → Models tab → UltraLibrarian → KiCad | `tier3_bga/XC7A35T_FTBGA256/ultralibrarian/` |

After drop, seed the groundtruth:

```bash
cd kicad_mcp && .venv/bin/python -c "
from kicad_mcp.corpus.seed import seed_pads_from_ultralibrarian
print(seed_pads_from_ultralibrarian('XC7A200T_FBG484'))
print(seed_pads_from_ultralibrarian('XC7A35T_FTBGA256'))
"
```

Both `meta.json` files already have `ultralibrarian_available: true`.

## Validate

```bash
cd kicad_mcp && .venv/bin/python -m kicad_mcp.datasheets corpus --dry-run
```

11 rows should show `OK` with non-zero KB. The 2 Artix rows will report
no PDF — that's expected; UL covers them instead.

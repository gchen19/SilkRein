# Manual datasheet URLs — Phase 11

Three vendors in this corpus have no mechanical URL resolver in
`kicad_mcp/datasheets/resolvers.py` (Microchip uses internal doc IDs; AMS and
Aerosemi are off-brand jellybeans). Working URLs were found by hand and pinned
into each part's `meta.json::datasheet_url_hint`, so re-running the scaffold
fetches them deterministically — no actual manual file drop is needed anymore.

Recorded here in case a URL rots:

| Part | Vendor | URL | Notes |
|------|--------|-----|-------|
| AMS1117-3.3 | Advanced Monolithic Systems | `http://www.advanced-monolithic.com/pdf/ds1117.pdf` | Vendor's own `ds1117.pdf`; 8 pp; title page is image-based (OCR-only). |
| MCP73831 | Microchip | `https://ww1.microchip.com/downloads/en/DeviceDoc/MCP73831-Family-Data-Sheet-DS20001984H.pdf` | Doc ID `DS20001984H`; covers MCP73831/2. If 404, find the current doc ID on the Microchip product page. |
| MT3608 | Aerosemi (Xi'an) | `https://www.olimex.com/Products/Breadboarding/BB-PWR-3608/resources/MT3608.pdf` | Olimex mirror of the official Aerosemi PDF (7 pp). LCSC mirror returns HTML, not PDF — don't use it. |

The other 11 parts (all TI) resolve through the TI symlink pattern. TLV70033
needed a hint to the **family** doc (`tlv700.pdf`) because `tlv70033.pdf`
doesn't exist — the per-variant page must be selected with an
`application_hint` at extraction time.

"""Live DigiKey API probe — confirms the tier-5 backend works end-to-end.

Run with creds in env:
    DIGIKEY_CLIENT_ID=... DIGIKEY_CLIENT_SECRET=... .venv/bin/python scripts/probe_digikey.py

Prints raw response shapes at each layer (token -> search -> media -> fetch)
so we can confirm the live V4 API matches what digikey.py assumes.
"""
import json
import sys
import tempfile
from pathlib import Path

from kicad_mcp.footprints.digikey import (
    DigiKeyBackend,
    _parse_search_response,
    _parse_media_response,
    _pick_cad_bundle_link,
    _http_post_json,
    _http_get_json,
)
from kicad_mcp.footprints.backends import FootprintQuery

PARTS = [
    ("LM358DR", "Texas Instruments"),
    ("BQ25622RYKR", "Texas Instruments"),
]


def main() -> int:
    be = DigiKeyBackend()
    avail, reason = be.available()
    print(f"[available] {avail}: {reason}")
    if not avail:
        return 1

    # Force a token fetch and confirm caching path
    tok = be._get_token()
    print(f"[token] got bearer (len {len(tok)}); cache file: "
          f"{be._token_cache_path} exists={be._token_cache_path.exists()}")

    for mpn, mfg in PARTS:
        print("\n" + "=" * 70)
        print(f"PART: {mpn} ({mfg})")
        print("=" * 70)

        # --- raw search ---
        url = f"{be._base_url}/products/v4/search/keyword"
        raw = _http_post_json(url, {"Keywords": mpn, "Limit": 5, "Offset": 0},
                              be._api_headers())
        print(f"[search] top-level keys: {sorted(raw.keys())}")
        print(f"[search] ProductsCount={raw.get('ProductsCount')} "
              f"ExactMatches={len(raw.get('ExactMatches') or [])} "
              f"Products={len(raw.get('Products') or [])}")
        prods = raw.get("Products") or []
        if prods:
            p0 = prods[0]
            print(f"[search] product[0] keys: {sorted(p0.keys())[:12]} ...")
            print(f"[search] product[0] MfrProductNumber="
                  f"{p0.get('ManufacturerProductNumber')!r} "
                  f"Mfr={(p0.get('Manufacturer') or {}).get('Name')!r}")
            variations = p0.get("ProductVariations") or []
            print(f"[search] product[0] ProductVariations={len(variations)}; "
                  f"first DKPN="
                  f"{(variations[0].get('DigiKeyProductNumber') if variations else None)!r}")

        hits = _parse_search_response(raw)
        print(f"[parse]  _parse_search_response -> {len(hits)} hits")
        if hits:
            h = hits[0]
            print(f"[parse]  hit[0]: dkpn={h.digikey_pn!r} mpn={h.mpn!r} "
                  f"mfg={h.manufacturer!r}")

        # --- resolve ---
        dkpn, meta = be.resolve_digikey_pn(FootprintQuery(part_number=mpn,
                                                          manufacturer=mfg))
        print(f"[resolve] dkpn={dkpn!r} meta={json.dumps(meta)[:200]}")
        if not dkpn:
            continue

        # --- raw media ---
        from urllib.parse import quote
        murl = f"{be._base_url}/products/v4/search/{quote(dkpn, safe='')}/media"
        try:
            mraw = _http_get_json(murl, be._api_headers())
            print(f"[media]  top-level keys: {sorted(mraw.keys())}")
            links = _parse_media_response(mraw)
            print(f"[media]  {len(links)} links:")
            for l in links:
                print(f"           - type={l.media_type!r} title={l.title!r}")
            cad = _pick_cad_bundle_link(links)
            print(f"[media]  picked CAD link: "
                  f"{(cad.media_type, cad.title) if cad else None}")
        except Exception as exc:
            print(f"[media]  ERROR: {exc}")

        # --- full fetch ---
        with tempfile.TemporaryDirectory() as td:
            art = be.fetch(FootprintQuery(part_number=mpn, manufacturer=mfg),
                           Path(td))
            print(f"[fetch]  ok={art.ok} source={art.source}")
            print(f"[fetch]  reason={art.reason}")
            print(f"[fetch]  kicad_mod={art.kicad_mod_path} "
                  f"symbol={art.symbol_path} step={art.step_path}")
            if art.kicad_mod_path:
                print(f"[fetch]  .kicad_mod size="
                      f"{Path(art.kicad_mod_path).stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())

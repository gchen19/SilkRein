# Writing a SilkRoute vendor-search plugin

SilkRoute's part **search** is pluggable: a distributor, silicon vendor, or you
can add a search source without forking the repo. This guide covers the
contract, the two ways to wire a backend in, and the conventions that keep a
plugin well-behaved. The runnable skeleton lives in
[`examples/vendor_plugin/`](../examples/vendor_plugin/).

## The contract — `SupplyBackend`

A search backend is any object satisfying the `SupplyBackend` protocol
(`kicad_mcp/footprints/supply_backends.py`):

```python
class MyVendorBackend:
    name = "myvendor"                       # the key used in sources=[...]

    def available(self):                    # -> (bool, str)
        # cheap, no network: creds present? file readable? Reason on False.
        return (True, "ok")

    def capabilities(self):                 # -> SupplyCapabilities
        from kicad_mcp.footprints.supply_backends import SupplyCapabilities
        return SupplyCapabilities(
            keyword_search=True,   # honors free-text queries
            parametric=False,      # can you filter server-side? (see below)
            resolve_only=False,    # True if you only resolve to one best PN (LCSC)
            display_only=False,    # True if ToS forbids persisting results (Mouser)
            provides_cad=False,    # can the same vendor also fetch a footprint?
            attribution=None,      # required attribution string, if any
        )

    def search(self, query):                # -> (list[candidate_dict], meta_dict)
        ...
```

`search` returns **`(candidates, meta)`**:

- Each **candidate** is a `triage_parts`-shaped dict — at least `mpn`, plus any
  of `manufacturer`, `description`, `unit_price`, `currency`, `price_breaks`,
  `quantity_available`, `minimum_order_quantity`, `packaging`, `lead_time`,
  `product_status`, `datasheet_url`, `product_url`, `parameters` (the
  `ParameterText → value` map), and `source` (your `name`). `find_parts_all`
  merges + ranks these alongside every other source. Leave out what you do not
  know: a value that differs from another vendor's is listed in
  `parameter_conflicts` and the least favourable of them is judged.
- **`meta`** carries per-source diagnostics — `returned`, `total`, and on
  failure an `error` string. **Never raise** on a network/parse error; surface
  it in `meta` (the fan-out also guards, but a clean `meta` reads better).

The `query` is a `SupplyQuery` with `query` / `limit` / `manufacturer` /
`in_stock_only`, plus `filters` / `part_class` when the caller asked for
parametric narrowing (read defensively with `getattr` for forward-compat).

## Parametric push-down (optional)

If your source can filter by typed constraints (flash size, frequency, …),
set `capabilities().parametric = True` and honor `query.filters` (a list of
`triage.Constraint`) against `query.part_class`. `find_parts_all` then marks
your source `filtered: "server"`. Backends that don't are filtered client-side
after the merge — either way the caller's intent is met. A part you filter out
yourself is not in the merge, so another vendor's listing of it cannot be
refused on your value; returning it lets the pass after the merge do so. The
`CatalogFileBackend` (`kicad_mcp/footprints/catalog_backend.py`) is a worked
example.

## Two ways to wire it in

**1. Ship a pip package (entry point).** Declare a `silkroute.supply_backends`
entry point whose value resolves to a factory `(backend_factory) ->
SupplyBackend`:

```toml
[project.entry-points."silkroute.supply_backends"]
myvendor = "my_vendor_pkg:make_backend"
```

`pip install` it into the SilkRoute environment and set
`SILKROUTE_LOAD_PLUGINS=1`. Discovery is **opt-in** (default off, so CI stays
hermetic) and **isolated** (a plugin that fails to import is skipped, never
sinking the built-ins — see `last_plugin_report()`).

**2. Register in-process.** Call `register_supply_backend(name, factory)`
directly (a startup hook, a test, or an env-gated block like the `catalog`
backend). The factory receives the footprint-backend resolver; a self-contained
plugin ignores it, while the built-in adapters use it to reuse
`DigiKeyBackend` / `MouserBackend` / `LCSCBackend`.

## Conventions

- **Attribution / ToS.** If the vendor's terms forbid persisting results, set
  `display_only=True` + `attribution`. `find_parts_all` then flags the whole
  merged result `display_only` so callers don't write it into a BOM.
- **Test with a mock, no network.** Follow the repo's mocked-backend style:
  a fixture catalog / recorded response, asserted against the candidate shape.
  See `tests/test_catalog_backend.py` and `tests/test_vendor_plugins.py`.
- **Trust.** Entry-point plugins run **in-process** — install only ones you
  trust. That is why discovery is opt-in.

## See also

- `list_supply_backends` (MCP tool) — shows every registered backend +
  capabilities.
- `examples/vendor_plugin/` — copy-me skeleton + README.
- Epic SR-335 / PHASES.md Phase 21 — the design context.

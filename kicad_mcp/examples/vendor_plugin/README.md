# SilkRoute vendor-search plugin (example)

A copy-me skeleton for adding a part-search vendor to SilkRoute **without
forking it** (issue SR-328). SilkRoute discovers plugins through the
`silkroute.supply_backends` entry point; each resolves to a factory that
returns a `SupplyBackend` (the search protocol from SR-327).

## Try it

```bash
pip install -e kicad_mcp/examples/vendor_plugin      # into the SilkRoute env
export SILKROUTE_LOAD_PLUGINS=1                       # discovery is opt-in
```

Then `list_supply_backends` shows `examplevendor`, and
`find_parts_all("ldo", sources=["examplevendor"])` returns its catalog rows —
no edit to SilkRoute.

## What to change for a real vendor

- **`silkroute_example_vendor/__init__.py`** — replace `_CATALOG` + `search()`
  with your source: a distributor REST call, a manufacturer catalog, or a
  parsed CSV/JSON export. Return `(candidates, meta)` where each candidate is a
  `triage_parts`-shaped dict (`mpn`, `manufacturer`, `parameters`, `source`, …).
- **`capabilities()`** — set `parametric=True` if you can honor
  `SupplyQuery.filters` server-side (SilkRoute then marks your source
  `filtered: "server"`; see SR-329). Set `display_only=True` + `attribution` if
  the vendor's terms forbid persisting results (mirrors Mouser).
- **`pyproject.toml`** — rename the package and the entry-point key.

## Safety

Entry-point plugins run **in-process** — install only ones you trust.
Discovery is gated on `SILKROUTE_LOAD_PLUGINS` so it never changes behaviour
unless you ask. A plugin that fails to import is skipped, never sinking the
built-in backends (see `last_plugin_report()`).

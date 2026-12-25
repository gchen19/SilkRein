# silkrein

The MCP server, and the bundle: its version is the SilkRein release version.

| | |
|---|---|
| Import | `silkrein.server` |
| Layer | L4 |
| May import | every other package |
| Imported by | nothing; it is the top |

## Owns

Paths are below `src/silkrein/server/`, the same as they were below
`kicad_mcp/kicad_mcp/`.

* The MCP app and server entry point (`mcp_app`, `server`).
* Every MCP tool definition (`tools/`) and the tool-surface profiles (`tool_profiles`).
* Provenance, the call log, the stdio guard, and the release manifest `server_info` reports (`server_provenance`, `call_log`, `stdio_guard`, `release_manifest`).

## Does not own

Logic behind a tool: a tool module parses arguments, calls a package, and shapes the result.

## Version

**The release version.** It pins every other package with `==` and bumps whenever any of them bumps, by at least as much; a removed or renamed tool is a minor bump on its own. `kicad-mcp` carries the same version. Full rules: [`../VERSIONING.md`](../VERSIONING.md).

## Status

Moved by SR-3092 (step 8 of SR-3084). Every module listed above lives in
`src/silkrein/server/`; its old `kicad_mcp` path is an alias of the moved module,
importable until `kicad_mcp` is retired (#638). `kicad_mcp.tools` stays a real package that re-exports the moved
one, and a name set on it (a monkeypatch) is set on the moved package too. This
package defines the `silkrein` command (`silkrein.server.command:main`, #875:
[`docs/command_line.md`](../../docs/command_line.md)). The old `kicad-mcp` command and
`python -m kicad_mcp.server` start the same server while `kicad_mcp` is there.

The package map, the layer table and the rules for adding code are in
[`../README.md`](../README.md); `PACKAGE_RULES` in `.github/layer_ratchet.py` is the
authority on which module belongs here.

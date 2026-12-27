# SilkRein

<!-- mcp-name: io.github.gchen19/silkrein -->

An [MCP](https://modelcontextprotocol.io) server that lets AI agents design, verify,
source and manufacture real PCBs through KiCad 10.

An agent can go from a requirement, a circuit description or a datasheet to a schematic, a
placed and routed board, a sourced BOM and a fabrication package. Each step returns
structured results from KiCad's own checks (ERC and DRC) to reason about.

**Status: alpha.** Tool names, arguments and results can change in any release. Some checks
still pass on a faulty design
([known limits](https://github.com/gchen19/SilkRein/blob/main/CHANGELOG.md)). Review a
board yourself before you order it.

## Install

**In the Claude desktop app, for chat and Cowork:** install
[KiCad 10](https://www.kicad.org/download/), download `silkrein-<version>.mcpb` from the
[latest release](https://github.com/gchen19/SilkRein/releases/latest) and open it. Nothing
else is needed ([guide](https://github.com/gchen19/SilkRein/blob/main/docs/desktop_extension.md)).

**In any other MCP client** you need Python 3.11 or newer and KiCad 10:

```bash
pip install silkrein
```

Then register the `silkrein` command with your MCP client. For Claude Code:

```bash
claude mcp add silkrein -- silkrein
```

For a client with a JSON configuration, using [uv](https://docs.astral.sh/uv/) so that
nothing has to be installed first:

```json
{
  "mcpServers": {
    "silkrein": { "command": "uvx", "args": ["silkrein"] }
  }
}
```

The same command runs any tool from a shell, without an MCP client: `silkrein tools` lists
them and `silkrein verify board.kicad_pro` checks a project
([how to use it](https://github.com/gchen19/SilkRein/blob/main/docs/command_line.md)).

The server offers 265 tools. A client that loads all of them into every conversation is
better served by a part: set `KICAD_MCP_TOOL_PROFILE` to `design` (one board from
description to fab files), `review`, `authoring`, `layout`, `sourcing`, `fab`, `analysis`,
`rf` or `antenna`, or to several with commas.

KiCad's command line program is found through `$KICAD_BIN`, `PATH` or its usual install
location. The `server_info` tool reports the KiCad version it found.

## Extras

`pip install "silkrein[gerber,plot]"`, for example.

| Extra | Adds |
|---|---|
| `ipc` | reading and changing the board that is open in KiCad |
| `gerber` | reading gerber and drill files back |
| `plot` | plots, gerber images, cropped renders |
| `extract` | footprints, symbols and circuits from a datasheet (needs an Anthropic API key) |
| `lcsc` | the LCSC / EasyEDA part catalog |
| `solids` | 3D models as real STEP bodies (a large download) |

Some tools drive programs you install yourself: Freerouting (with Java 25) for
autorouting, ngspice for simulation, openEMS for field solving, poppler for reading tables
in datasheets. A tool whose program is missing says so. Setup is described in the
[main README](https://github.com/gchen19/SilkRein#external-tools).

## More

- [Demos and the full tool overview](https://github.com/gchen19/SilkRein#readme)
- [Known quirks and blind spots](https://github.com/gchen19/SilkRein/blob/main/LIMITATIONS.md)
- [Supplier API keys](https://github.com/gchen19/SilkRein/blob/main/docs/supplier_keys.md)
- [Privacy: what leaves your computer, and when](https://github.com/gchen19/SilkRein/blob/main/PRIVACY.md)
- [Report a problem](https://github.com/gchen19/SilkRein/issues)

SilkRein is Apache-2.0. Third-party material is listed in `THIRD_PARTY_NOTICES.md`, which
comes with the package. SilkRein is not affiliated with the KiCad project.

## For contributors

This is the bundle: the MCP server (`silkrein.server`, layer L4) and the release version.
It pins the other ten `silkrein-*` packages with `==`. It owns the server entry point, every
tool definition (`tools/`), the tool profiles, provenance, the call log and the release
manifest. A tool module parses arguments, calls a package and shapes the result; the logic
belongs to the package. The map is in
[`packages/README.md`](https://github.com/gchen19/SilkRein/blob/main/packages/README.md), the
version rules in
[`packages/VERSIONING.md`](https://github.com/gchen19/SilkRein/blob/main/packages/VERSIONING.md).

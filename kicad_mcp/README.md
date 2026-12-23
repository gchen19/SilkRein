# kicad-mcp

An MCP server that lets AI agents design, verify, and manufacture real PCBs
through KiCad 10. It exposes KiCad 10's CLI and IPC surfaces — plus a
spec-to-bundle authoring layer — as 100+ Model Context Protocol tools, so an
agent can go from a JSON circuit spec (or a datasheet) to ERC/DRC-clean
schematics, placed and autorouted boards, and a manufacturer-ready fab package.

## Requirements

- Python >= 3.11
- KiCad 10, for `kicad-cli` (ERC/DRC/render/export) and IPC (live-board mutation)

## Install

Install from a checkout. The `kicad-mcp` package on PyPI is a different project.

```bash
git clone https://github.com/gchen19/SilkRoute-public.git
cd SilkRoute-public
pip install -e ./kicad_mcp               # core
pip install -e "./kicad_mcp[ipc]"        # + live-board IPC mutation/query
pip install -e "./kicad_mcp[extract]"    # + datasheet -> footprint/symbol/circuit
pip install -e "./kicad_mcp[lcsc]"       # + LCSC/EasyEDA part catalog
pip install -e "./kicad_mcp[dev]"        # + pytest / render toolchain
```

## Run

```bash
silkrein                    # stdio MCP server (console script)
python -m kicad_mcp.server  # equivalent module form
```

Register `silkrein` (the old command `kicad-mcp` still works) with your MCP client (Claude Desktop / Claude Code / etc.)
as any stdio server. File-emitting and `kicad-cli` tools work without a running
KiCad GUI; IPC tools require KiCad's PCB editor open with the API enabled and
self-skip cleanly otherwise.

## Docs

Full documentation, roadmap, and known limitations live in the SilkRein
repository: https://github.com/gchen19/SilkRoute-public

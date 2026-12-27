# Privacy

_Effective 2026-12-26. For SilkRein: the PyPI packages `silkrein` and `silkrein-*`, the
desktop extension `silkrein-<version>.mcpb`, and the MCP server they run._

SilkRein is software you run on your own computer. It has no accounts and no servers of its
own. **It collects nothing:** no usage data, no crash reports, no designs. The maintainer
receives no information about you or your boards.

## What leaves your computer

**Your AI client** (Claude, for example) sends its provider your messages, what it passes to
a tool and what the tool returns. Tool results can contain part lists, net names, check
results and file paths. The client's and the provider's privacy terms cover that.

SilkRein itself contacts another service only when a tool needs it:

| When | Who is contacted | What is sent |
|---|---|---|
| Searching, pricing or resolving parts with your key | DigiKey, Mouser | your key, the part numbers or search words |
| Looking parts up at LCSC, with the optional `lcsc` package installed | EasyEDA / LCSC | the part number |
| Looking parts up at JLCPCB, or downloading its parts list | JLCPCB, and GitHub Pages for the list | the search words, or nothing but the download request |
| Asking PCBWay for a quote with your key | PCBWay | your key, the board's figures (size, layers, quantity and the like) |
| Looking for a symbol or footprint in CERN's KiCad library | GitLab | the request for the library files |
| Fetching a datasheet or a simulation model | the maker's or distributor's site in the address | the request for that file |
| Getting test material from the project's corpus | the site named in the corpus | the request for that file |
| Reading a datasheet or reviewing a design with a model, only with the optional `extract` package and your Anthropic API key | Anthropic | the datasheet pages or the design data the tool works on |

As with any web request, those services also see your IP address. Their own terms and
privacy policies apply: [DigiKey](https://www.digikey.com/),
[Mouser](https://www.mouser.com/privacypolicy/), [LCSC](https://www.lcsc.com/),
[JLCPCB](https://jlcpcb.com/), [PCBWay](https://www.pcbway.com/),
[Anthropic](https://www.anthropic.com/legal/privacy).

The desktop extension includes neither the `lcsc` nor the `extract` package. Installing or
updating SilkRein downloads packages from [PyPI](https://pypi.org/); Claude Desktop may also
download Python.

Freerouting, KiCad, ngspice, openEMS and other programs you install run on your computer
under their own terms. SilkRein starts Freerouting with its telemetry turned off.

## What stays on your computer

| What | Where |
|---|---|
| Schematics, boards, pictures, reports and other output | the folder given to the tool |
| Records of a design's builds and checks | beside the design, named `<project>.kicad_mcp.*` |
| Supplier keys you store with the `credentials` command | `~/.config/silkrein/credentials/`, readable by your user only |
| The sign-in token DigiKey gives for your key | `~/.kicad_mcp_digikey_token.json` |
| Supplier keys you type into the extension's settings | your AI client's own secure storage |
| Downloaded parts lists, quotes, models and indexes | `~/.cache/` and `~/.local/share/`, in `silkrein`, `silkroute` and `kicad_mcp` folders | <!-- legacy-name -->
| A log of tool calls, only if you set `KICAD_MCP_CALL_LOG` | the file you name; argument names and types, a checksum of their values, and the text of an error, which can name a file or a part |

Delete any of it whenever you like. To have the tools refuse paths outside one folder, set it in the
extension's settings, or as `KICAD_MCP_WORKSPACE_ROOT`.

## Questions and changes

Ask in the [issue tracker](https://github.com/gchen19/SilkRein/issues), which is public, so
leave private details out. Changes to this page are in its
[history](https://github.com/gchen19/SilkRein/commits/main/PRIVACY.md).

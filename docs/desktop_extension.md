# SilkRein in the Claude desktop app

The desktop extension adds SilkRein to Claude's desktop app, for chat and Cowork, with no
terminal and no Python to install.

## Install

1. Install [KiCad 10](https://www.kicad.org/download/).
2. Download `silkrein-<version>.mcpb` from the
   [latest release](https://github.com/gchen19/SilkRein/releases/latest).
3. Open the file, or drag it onto **Extensions** in Claude's settings. Choose **Install**.
4. The settings can stay as they are. The first start downloads its packages (about
   230 MB once unpacked) and can take a few minutes.
5. Ask Claude: "Which version of SilkRein is running, and did it find KiCad?"

To update, install the newer `.mcpb` the same way. An organisation can turn extensions off;
then there is no **Extensions** page.

## Settings

| Setting | What it does |
|---|---|
| KiCad command line program | Only if KiCad is not in its usual place |
| Limit to one folder | The tools then refuse any path outside it |
| Tools: ... | Which sets of tools Claude sees. *Design a board* and *Review a board* are on. Each further set makes every conversation read more, so turn on what you need |
| DigiKey and Mouser keys | Your own free keys, for part search with price and stock ([where to get them](supplier_keys.md)) |

## Working with it

- **Files are on your computer.** Give Claude the full path of a folder, and in Cowork connect
  that folder too, so that Claude can open the pictures and reports the tools write. A path
  without a folder counts from your home folder, or from the folder you limited the tools to.
- **Keep the desktop app open.** The tools run on your computer, also when the Cowork task
  itself runs in the cloud.
- **Long builds.** The app stops waiting for a tool after a few minutes. Drawing a larger
  schematic takes longer than that, and goes on: ask Claude to check the build's status.
- **It has your permissions.** Like any program you start, it can read and change your files.
  Set *Limit to one folder* to have it refuse paths elsewhere. What goes over the network is in
  [`PRIVACY.md`](../PRIVACY.md).

## What it does not include

| For | Install |
|---|---|
| Autorouting | [Freerouting](https://github.com/freerouting/freerouting) and Java 25 |
| Circuit simulation | ngspice |
| Field simulation, antennas | openEMS |
| Reading tables from datasheets | poppler |

A tool whose program is missing says so. The [main README](../README.md#external-tools) has
the details. The LCSC catalog, datasheet extraction with an API key and STEP bodies need the
[pip install](../packages/silkrein/README.md#extras).

## If it does not start

- **No KiCad found:** set its path in the settings. On macOS it is
  `/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli`.
- **Fails on a company network:** the first start needs `pypi.org`,
  `files.pythonhosted.org`, and `github.com` with `release-assets.githubusercontent.com` for
  Python itself.
- Otherwise [report it](https://github.com/gchen19/SilkRein/issues) with the extension's log
  from Claude's settings.

## How it is built

[`mcpb/`](../mcpb) is the whole bundle. It holds no SilkRein code: `pyproject.toml` pins one
PyPI release, and `src/server.py` turns the settings into the server's variables and starts
it. `.github/build_mcpb.py` packs it, and `.github/check_mcpb.py` starts the result the way
the app does. [`releasing.md`](releasing.md) says when.

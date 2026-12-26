# Changelog

What changed in each SilkRein release. The number is the version of the `silkrein`
bundle, which names one exact set of packages; how versions move is in
[`packages/VERSIONING.md`](packages/VERSIONING.md).

## [0.0.2] - 2026-12-26

The first release with code in it. The 0.0.1 packages on PyPI only held the names.

**Alpha.** Tool names, arguments and results can change in any release, and a passing
check is not proof that a board is right: see the known limits below, and review a design
yourself before you order it.

### What is in it

- `silkrein`, an MCP server with 263 tools for KiCad 10: schematics and boards from a
  circuit description, checks, placement and routing, part sourcing and generation,
  power, signal and antenna analysis, and fabrication output.
- The ten packages it is built from, each usable as a library: `silkrein-core`,
  `-parts`, `-analysis`, `-route`, `-schematic`, `-layout`, `-em`, `-firmware`, `-fab`
  and `-authoring`, all at 0.0.2.
- Python 3.11 or newer. KiCad 10 is installed separately.

### Changed

- The source tree said 0.1.0 before anything was published. It now carries the version
  that is on PyPI.
- `server_info` no longer reports the commit of the repository a virtual environment
  happens to sit in as SilkRein's own; an installed copy reports its version and no
  commit ([#892](https://github.com/gchen19/SilkRein/issues/892)).

### Known limits

- Some checks pass on a faulty design. A review that planted 251 faults chosen to find
  holes is tracked, finding by finding, in
  [#843](https://github.com/gchen19/SilkRein/issues/843).
- `KICAD_MCP_TOOL_PROFILE`, which serves a smaller set of tools, needs
  `KICAD_MCP_TOOL_GROUPS` to point at a copy of `evals/tool_groups.json` from the
  repository. Without it the server refuses to start under a named profile.
- The scripts that set up Freerouting, the optional routers and openEMS are in the
  repository, not in the packages. `list_corpus_parts` needs a checkout too.
- `silkrein` takes no command line arguments yet and ignores any it is given
  ([#856](https://github.com/gchen19/SilkRein/issues/856)).

[0.0.2]: https://github.com/gchen19/SilkRein/releases/tag/v0.0.2

# Security policy

## Reporting a vulnerability

Please report security issues **privately**, through GitHub's
[private vulnerability reporting](https://github.com/gchen19/SilkRoute-public/security/advisories/new)
("Report a vulnerability" on the Security tab). Do not open a public issue.

Include what you found, how to reproduce it, and what an attacker could do with
it. You should get an acknowledgement within a week.

## Scope

`kicad_mcp` is an MCP server: it runs tools on the machine it is installed on,
with that user's permissions, on behalf of an AI agent. The areas most worth a
report are:

- **path confinement**: `KICAD_MCP_WORKSPACE_ROOT` should confine every
  path-bearing tool argument (see `kicad_mcp/path_policy.py`). An escape
  through `..`, symlinks, library ids, SPICE includes/control blocks, URLs or
  nested arguments is in scope;
- **command execution**: any way a tool argument reaches a shell, an
  executable path, or an interpreter (ngspice, openEMS, Freerouting, KiCad);
- **untrusted files**: a crafted `.kicad_sch` / `.kicad_pcb` / datasheet / IBIS
  / zip that leads to code execution or a write outside the workspace;
- **credentials**: vendor API keys (Mouser, DigiKey, PCBWay, Anthropic) leaking
  into results, logs or the call log (`KICAD_MCP_CALL_LOG`).

Running the server without `KICAD_MCP_WORKSPACE_ROOT` gives an agent the whole
of the user's file access, by design. That alone is not a vulnerability.

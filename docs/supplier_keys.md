# Supplier API keys

Part search works without any key, through LCSC and JLCPCB, but only as a
part-number lookup. Keyword search, price and stock need your own free keys:

| Supplier | Keys | Where to get them |
|---|---|---|
| DigiKey | `DIGIKEY_CLIENT_ID`, `DIGIKEY_CLIENT_SECRET` | [step by step](../design/phase_10b_digikey_credentials_setup.md) |
| Mouser | `MOUSER_API_KEY` | <https://www.mouser.com/api-hub/> (Search API) |
| PCBWay quotes | `PCBWAY_API_KEY` | partner application, pcbway.com/api_cooperation.html |

Use your own keys. Quotas and the supplier's terms attach to the account that
owns the key, so a key is not something to share with a team or ship in a repo.

## Recommended: store the key once

From `kicad_mcp/`, with its environment active, run this in your own terminal:

```bash
python -m kicad_mcp.credentials set DIGIKEY_CLIENT_ID
python -m kicad_mcp.credentials set DIGIKEY_CLIENT_SECRET
python -m kicad_mcp.credentials set MOUSER_API_KEY
python -m kicad_mcp.credentials status
```

The prompt does not echo, so the key stays out of your shell history. Each key
goes to its own file in `~/.config/silkroute/credentials/` (file mode 600,
directory 700 on Linux and macOS; on Windows your profile's permissions apply).
The MCP client's configuration needs no key at all, so it is safe to share, and
it works for clients started from a desktop icon, which never read your shell's
startup files. Restart the MCP server, then check `list_supply_backends`.

`set` also reads a pipe, for a password manager:

```bash
op read "op://Private/Mouser/api key" | python -m kicad_mcp.credentials set MOUSER_API_KEY
```

## Other sources

The first source that has a value wins:

1. `NAME` in the environment. Use this where a secret store injects variables,
   such as GitHub Actions secrets.
2. `NAME_FILE`, the path of a file holding the key, such as
   `MOUSER_API_KEY_FILE=/run/secrets/mouser_key` for Docker, Kubernetes or
   systemd. If that file cannot be read the supplier is off and the reason says so.
3. The key directory above. `SILKROUTE_CREDENTIALS_DIR` moves it.

A key read from a file is not put into the environment, so the programs the
server starts (KiCad, routers, solvers) do not inherit it.

## What to avoid

- Do not paste a key into a chat with an agent or into a command the agent runs.
  It ends up in the transcript, and "always allow" can save the whole command,
  key included, in `.claude/settings.local.json`.
- Do not write a key into an MCP client's JSON configuration or a shell startup file.
- Do not commit one. `.env` and `.mcp.json` are ignored, and the leak gate
  refuses a supplier key next to its name. Run
  `git config core.hooksPath .githooks` to have it checked before each push.

If a key does leak, revoke it at the supplier first and then clean up.
Deleting the file or rewriting history does not make a published key safe.

## What this does not protect against

A key file is plaintext, readable by any program running as you. That includes
an agent with shell access. Run the agent in a container or under another user
if that matters to you. DigiKey's short-lived access token is also cached, in
`~/.kicad_mcp_digikey_token.json` (mode 600).

`ANTHROPIC_API_KEY` is not handled here. It bills per call, so pass it to the
one process that needs it.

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

The terms also cover what a search returns. Mouser's forbid storing it, so the tools
show it and leave it out of the files they write; do not save it yourself. DigiKey's allow internal purchasing use and forbid passing it to third
parties, so keep files with DigiKey prices, stock or part numbers inside your
organisation. `LIMITATIONS.md` (search for "DigiKey's API agreement") lists those files.

## Recommended: store the key once

With the server's environment active, run this in your own terminal. (An install made
with `pip install -e kicad_mcp` needs the old name, `python -m kicad_mcp.credentials`.)

```bash
python -m silkrein.core.credentials set DIGIKEY_CLIENT_ID
python -m silkrein.core.credentials set DIGIKEY_CLIENT_SECRET
python -m silkrein.core.credentials set MOUSER_API_KEY
python -m silkrein.core.credentials status
```

The prompt does not echo, so the key stays out of your shell history. Each key
goes to its own file in `~/.config/silkrein/credentials/` (file mode 600,
directory 700 on Linux and macOS; on Windows your profile's permissions apply).
The MCP client's configuration needs no key at all, so it is safe to share, and
it works for clients started from a desktop icon, which never read your shell's
startup files. Restart the MCP server, then check `list_supply_backends`.

`set` also reads a pipe, for a password manager:

```bash
op read "op://Private/Mouser/api key" | python -m silkrein.core.credentials set MOUSER_API_KEY
```

## Other sources

The first source that has a value wins:

1. `NAME` in the environment. Use this where a secret store injects variables,
   such as GitHub Actions secrets.
2. `NAME_FILE`, the path of a file holding the key, such as
   `MOUSER_API_KEY_FILE=/run/secrets/mouser_key` for Docker, Kubernetes or
   systemd. If that file cannot be read the supplier is off and the reason says so.
3. `NAME_COMMAND`, a command that prints the key. See the next section.
4. The key directory above. `SILKREIN_CREDENTIALS_DIR` moves it.
   A directory from before the project was renamed, `~/.config/silkroute/credentials/`, <!-- legacy-name -->
   stays in use until you rename it to the new path. Rename it in any rule that hides it too.

A key read from a file or a command is not put into the environment, so the programs the
server starts (KiCad, routers, solvers) do not inherit it.

## Password managers and keyrings

To keep no plaintext key on disk, set `NAME_COMMAND` in the server's environment
(the `env` block of the MCP client's config is fine: it holds the command, not
the key):

| Store | `MOUSER_API_KEY_COMMAND` |
|---|---|
| 1Password | `op read "op://Private/Mouser/api key"` |
| pass | `pass show mouser/api-key` |
| GNOME Keyring / KWallet | `secret-tool lookup service mouser` |
| macOS Keychain | `security find-generic-password -s mouser -w` |

The command runs without a shell, so pipes and `$VARIABLES` do not work; put
those in a script and name the script. Its whole output is the key. It has 60
seconds to answer, which leaves time to approve a prompt. A key is then held in
memory until the server stops; a failure is retried after a minute. The server
gives the command no terminal, so the store must unlock through its own window
or already be unlocked.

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
an agent with shell access. A password manager or keyring protects a stolen disk
or backup, but while it is unlocked a program running as you can usually ask it
for the key too. To keep the keys from the agent, restrict the agent: see the next
section. DigiKey's short-lived access token is also cached, in
`~/.kicad_mcp_digikey_token.json` (mode 600).

`ANTHROPIC_API_KEY` is not handled here. It bills per call, so pass it to the
one process that needs it.

## Hiding the keys from the agent

In Claude Code, the Bash sandbox can hide the key files from the agent's shell
commands. Local MCP servers run outside that sandbox, so this server can still
read them. On Linux it needs `bubblewrap` and `socat`. In `~/.claude/settings.json`:

```json
{
  "permissions": {
    "deny": [
      "Read(~/.config/silkrein/credentials/**)",
      "Read(~/.kicad_mcp_digikey_token.json)"
    ]
  },
  "sandbox": {
    "enabled": true,
    "failIfUnavailable": true,
    "allowUnsandboxedCommands": false,
    "credentials": {
      "files": [
        { "path": "~/.config/silkrein/credentials", "mode": "deny" },
        { "path": "~/.kicad_mcp_digikey_token.json", "mode": "deny" }
      ]
    }
  }
}
```

- The `Read` rules cover Claude Code's own file tools; the `sandbox` block covers
  shell commands and the programs they start.
- `allowUnsandboxedCommands: false` stops a blocked command from being rerun
  outside the sandbox, which auto mode can otherwise approve without asking. Some
  tools, such as `gh` and Docker, may then need their own exceptions. Every
  exception is a way around this.
- Check it: ask the agent to list the key directory with a shell command. It
  should come back empty or be refused.

Two gaps remain. The server's own tools open files outside the sandbox, so set
`KICAD_MCP_WORKSPACE_ROOT` to your project folder. And an agent that can edit the
code the server runs can change what it does at the next start, so run the server
from an install the agent cannot write to.

Putting only the server in a container does not help if the agent can use Docker
or `sudo` on the host: either one gives it the key. If the server already runs in
a container, pass keys as secret files with `NAME_FILE`.

See [Claude Code's sandboxing docs](https://code.claude.com/docs/en/sandboxing.md)
for the current settings.

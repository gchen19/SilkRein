# How SilkRein versions move (SR-3084, SR-3086)

SilkRein is one bundle over separately versioned packages, all in this repo:

| Distribution | Import | Layer | Version |
|---|---|---|---|
| `silkrein-core` | `silkrein.core` | L0 | own |
| `silkrein-parts`, `silkrein-analysis`, `silkrein-route` | `silkrein.parts` … | L1 | own |
| `silkrein-schematic`, `silkrein-layout`, `silkrein-em`, `silkrein-firmware`, `silkrein-fab` | `silkrein.schematic` … | L2 | own |
| `silkrein-authoring` | `silkrein.authoring` | L3 | own |
| `silkrein` (the MCP server) | `silkrein.server` | L4 | **the release version** |
| `kicad-mcp` (legacy, `kicad_mcp/`) | `kicad_mcp` | — | equals the release version |

Which package may import which is the `ALLOWED` table in `.github/layer_ratchet.py`; a
package's `silkrein-*` dependencies must stay inside it.

## The two kinds of version

* **A package version** versions that package's Python API: the names its `api` module
  exports. Everything else in it can change in any release.
* **The release version** (`silkrein`) versions what an MCP client or a user of the
  [`silkrein` command](../docs/command_line.md) sees: the tool surface
  (tool names, arguments, result shapes) and the exact set of packages behind it. A user of
  the MCP server only ever needs this number. `server_info` reports it, with every package's
  version beside it (`release`).

## Bump rules

While a version is 0.x:

| Change | Package | Release |
|---|---|---|
| Breaking change to the package's public API | minor (0.3 → 0.4) | minor |
| Addition or fix in the package | patch | patch, at least |
| Tool removed or renamed, or a required argument changed | — | minor |
| Tool added, or an optional argument added | — | patch |
| `silkrein` command: `serve`, `tools`, `help`, `--json`, `--get` or an exit code removed or given another meaning (#875) | — | minor |

From 1.0 on: breaking → major, addition → minor, fix → patch, for both.

1. **Every package has its own version** and bumps only when it changes. What ships counts:
   `LICENSE`, `NOTICE` and `THIRD_PARTY_NOTICES.md` at the repo root are in every package, so a
   change to one is a patch for each (#1288). `.github/build_release.py` refuses a release
   that leaves a changed package at its old version.
2. **The release bumps whenever any package bumps, by at least as much.** The release bump
   is the highest bump among the packages that changed and the tool surface's own change.
   A package minor in 0.x (a breaking change) makes the release a minor; a package patch
   makes it at least a patch. Compared across the 0.x / 1.x boundary by meaning: breaking,
   addition, fix.
3. **The release pins every package with `==`**, so one release version names exactly one
   set of packages. Packages depend on each other with compatible ranges
   (`silkrein-core ~= 0.3.0`, which admits 0.3.x and not 0.4), so a core patch never
   breaks em, and a core minor does until em is updated.
4. **`kicad-mcp` carries the release version** while it exists. It is a re-export shim over the
   packages, and is being retired from 0.2.0 (#638).
5. **A verdict change** (a DRC result, an impedance figure, a routing outcome) is listed
   under **Behaviour changes** in that package's changelog, even when its API did not
   change.
6. **Versions never go down.** One step was allowed, once: the tree said 0.1.0 before
   anything was published, and the first release is 0.0.2, after the 0.0.1 placeholders on
   PyPI (#892).

Bumps happen in a release PR, not in every feature PR: a release PR raises each changed
package's version, raises the release by the highest bump, updates the `==` pins and
`kicad-mcp`, re-locks (`uv lock`), and lists the tool-surface diff in
[`CHANGELOG.md`](../CHANGELOG.md). The steps, and how a tag becomes a PyPI release, are in
[`docs/releasing.md`](../docs/releasing.md).

## What CI checks

`.github/version_ratchet.py` (run beside the layer ratchet) fails when:

* a package's version went down, or changed while the release did not bump by at least as
  much (measured against the merge base);
* the release's `==` pins don't match the packages' versions, or miss a package;
* a package depends on a `silkrein-*` package its layer may not import, or its `~=` range
  doesn't admit that package's current version;
* `kicad-mcp`'s version differs from the release version.

The tool-surface half of rule 2 is `.github/tool_surface.py` (#903). `tool_surface.json` is
the snapshot: every tool with its arguments, types and defaults. The script fails when:

* the snapshot is not what the server serves (`--update` rewrites it);
* a pull request makes a breaking change, or changes a default, without a reason
  (`--update --reason "why"`). A renamed argument is breaking: the old name is refused;
* the release version has moved from the last `v*` tag by less than the changes since then
  need. `--diff <tag>` lists them, with their reasons, for the changelog.

Three more checks cover what a schema does not say:

* **Results:** `kicad_mcp/tests/test_tool_replay_903.py` calls the tools on two committed
  boards and compares with what was recorded. A field, a type or a call that is gone fails,
  and so does a verdict that moved. A new field passes. After a change that is meant, run
  `.venv/bin/python -m tests.util.tool_replay` from `kicad_mcp/` and read the diff. A moved
  verdict belongs under **Behaviour changes** (rule 5).
* **The `silkrein` command:** the same test types those calls as commands (#1188). An exit code
  or a first word that changed fails, and so does a full result without a field, type or verdict
  recorded for the MCP tool. Figures and prose are not compared, as under **Results**.
  The same run records it, in `goldens/tool_replay/silkrein_command.json`.
* **Installs:** `.github/install_matrix.py` installs the wheels on every supported Python, and
  once with the oldest dependency versions the packages declare. `install-matrix.yml` runs it
  every night, and a publish workflow can call it.

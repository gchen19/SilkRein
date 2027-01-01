# Releasing

A release is a tag. Pushing `vX.Y.Z` runs [`publish.yml`](../.github/workflows/publish.yml),
which

1. builds the packages and the [desktop extension](desktop_extension.md), and checks and
   starts the exact files;
2. uploads the packages to PyPI, once you approve;
3. installs the packages and starts the extension from PyPI;
4. creates the GitHub release, with the extension attached;
5. lists the release in the [MCP Registry](https://registry.modelcontextprotocol.io) as
   `io.github.gchen19/silkrein`.

A version on PyPI is permanent: it can be yanked, but never replaced or used again. The
registry does not replace a version either.

## Each release

1. Open a release PR (find or file an issue first, as for any change):
   - raise each changed package's version and the `silkrein` bundle's, following
     [`packages/VERSIONING.md`](../packages/VERSIONING.md);
   - update the bundle's `==` pins, the `~=` ranges that need it, and
     `kicad_mcp/pyproject.toml`, then run `uv lock`;
   - put the release version in `server.json` (twice), `mcpb/manifest.json` and
     `mcpb/pyproject.toml` (its version and its pin). `build_mcpb.py` refuses a mismatch;
   - give `CHANGELOG.md` a `## [X.Y.Z] - date` section. It becomes the text of the GitHub
     release. List removed or renamed tools, and results that changed.
2. The PR runs the `build and check` job of `publish.yml` as a rehearsal. The same thing
   locally:

   ```bash
   python .github/build_release.py --all --out dist
   python .github/check_standalone_install.py dist/*.whl
   python .github/build_mcpb.py --out extension --validate
   python .github/check_mcpb.py extension/*.mcpb --find-links dist
   ```

   It refuses a package that changed since the last release without a new version: PyPI has
   that version already, so the release would leave the change out. The tag's own run checks
   the same. `LICENSE`, `NOTICE` and `THIRD_PARTY_NOTICES.md` at the repo root ship in every
   package, so a change to one of them needs a new version of each (#1288).

3. Merge, wait for CI on `main`, then tag that commit:

   ```bash
   git fetch origin && git tag -a vX.Y.Z origin/main -m "SilkRein X.Y.Z"
   git push origin vX.Y.Z
   ```

4. Approve the `pypi` environment when the run asks.

If the upload stops half way, re-run the failed jobs. Files PyPI already has are skipped,
and the bundle goes last, so nobody can install a release whose packages are missing.

If only the registry lacks the release, run the workflow
[`MCP Registry`](../.github/workflows/registry.yml) on `main` with the tag:
`gh workflow run registry.yml -f tag=vX.Y.Z`. Re-running the failed job repeats what the
tag's own workflow did.

## One-time setup

- **PyPI:** each of the eleven projects needs a trusted publisher, under *Manage >
  Publishing > GitHub*: owner `gchen19`, repository `SilkRein`, workflow `publish.yml`,
  environment `pypi`. A new package needs the same (a *pending publisher*, if its name is
  not registered yet).
- **GitHub:** an environment named `pypi` that only `v*` tags may deploy to, with a
  required reviewer. Creating `v*` tags is already limited to administrators.
- **MCP Registry:** nothing. The registry gives `io.github.gchen19/*` to this account's
  workflows, and knows the package by the `mcp-name` line in `packages/silkrein/README.md`.

No API token is needed, on PyPI, in the registry or here.

## What is never published

`kicad_mcp/`. The name `kicad-mcp` on PyPI is another project's. `build_release.py` only
builds `packages/*`, and that folder's `Private :: Do Not Upload` classifier makes PyPI
refuse it.

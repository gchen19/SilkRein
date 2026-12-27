# Releasing to PyPI

A release is a tag. Pushing `vX.Y.Z` runs [`publish.yml`](../.github/workflows/publish.yml),
which builds the packages, checks and starts the exact files, uploads them, installs the
result from PyPI and creates the GitHub release.

A version on PyPI is permanent: it can be yanked, but never replaced or used again.

## Each release

1. Open a release PR (find or file an issue first, as for any change):
   - raise each changed package's version and the `silkrein` bundle's, following
     [`packages/VERSIONING.md`](../packages/VERSIONING.md);
   - update the bundle's `==` pins, the `~=` ranges that need it, and
     `kicad_mcp/pyproject.toml`, then run `uv lock`;
   - give `CHANGELOG.md` a `## [X.Y.Z] - date` section. It becomes the text of the GitHub
     release. List removed or renamed tools, and results that changed.
2. The PR runs the `build and check` job of `publish.yml` as a rehearsal. The same thing
   locally:

   ```bash
   python .github/build_release.py --all --out dist
   python .github/check_standalone_install.py dist/*.whl
   ```

   It refuses a package that changed since the last release without a new version: PyPI has
   that version already, so the release would leave the change out. The tag's own run checks
   the same. A changed licence file at the repo root counts, because every package ships it.

3. Merge, wait for CI on `main`, then tag that commit:

   ```bash
   git fetch origin && git tag -a vX.Y.Z origin/main -m "SilkRein X.Y.Z"
   git push origin vX.Y.Z
   ```

4. Approve the `pypi` environment when the run asks.

If the upload stops half way, re-run the failed jobs. Files PyPI already has are skipped,
and the bundle goes last, so nobody can install a release whose packages are missing.

## One-time setup

- **PyPI:** each of the eleven projects needs a trusted publisher, under *Manage >
  Publishing > GitHub*: owner `gchen19`, repository `SilkRein`, workflow `publish.yml`,
  environment `pypi`. A new package needs the same (a *pending publisher*, if its name is
  not registered yet).
- **GitHub:** an environment named `pypi` that only `v*` tags may deploy to, with a
  required reviewer. Creating `v*` tags is already limited to administrators.

No API token is needed, on PyPI or here.

## What is never published

`kicad_mcp/`. The name `kicad-mcp` on PyPI is another project's. `build_release.py` only
builds `packages/*`, and that folder's `Private :: Do Not Upload` classifier makes PyPI
refuse it.

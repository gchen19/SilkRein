# Co-developing KiCadRoutingTools + SilkRoute (submodule, 2026-06-13)

> **2026-12-26 (#908): superseded.** The fork is retired. The submodule is the official
> KRT at a release tag, and our engine changes are patch files in silkrein-route
> (`autorouter/krt_patches/README.md` has the steps). Everything below is history, except
> the CI section, which still describes `.github/actions/setup-krt`.

> **2026-09-06 (SR-1450):** the submodule now tracks fork branch **`silkroute-0.22`** =
> upstream **v0.22.0 unmodified** (+ `FORK.md`). The old `silkroute` line (0.18.2 + 51
> fork commits) is history; see `FORK.md` in the submodule for what it carried and why
> upstream superseded it. Upstream's layout is `py_router/` · `py_tools/` · `py_placer/`
> (SR-522) — `KiCadRoutingToolsBackend.script(name)` resolves either layout, and the
> backend passes `--escalation board` so every KRT run is held to the board's own
> `rules.min_*`, and refills the routed board's zones before anyone grades it. Runtime
> setup is unchanged: `python3 -m venv .venv && .venv/bin/pip install numpy scipy shapely
> && .venv/bin/python build_router.py` (downloads the v0.22.0 prebuilt `grid_router.so`).
> The section below is the historical co-dev flow; it still applies to the fork remote.


KiCadRoutingTools (KRT) is now a **git submodule** of SilkRoute at
`references/KiCadRoutingTools`, so a SilkRoute commit records the exact KRT
commit it was built/tested against. This lets KRT and SilkRoute be experimented
on together with reproducible, coordinated checkpoints — instead of KRT
floating as an unversioned external clone.

- Submodule URL: `https://github.com/gchen19/KiCadRoutingTools-silkroute.git` (private fork)
- Tracked branch: **`silkroute`** (our fork line: locked-copper, SR-70, SR-106/SR-94,
  research docs). Pinned, currently `9cb019b`.
- KRT stays an independent repo — push KRT changes to its fork as usual; the
  submodule is just a pinned pointer SilkRoute records.

## First-time / fresh clone

```bash
git clone --recurse-submodules https://github.com/gchen19/SilkRoute-public.git
# or, in an existing checkout:
git submodule update --init --recursive       # needs auth to the private fork
```

The submodule's **runtime is NOT version-controlled** (per-checkout): the venv
deps and the prebuilt Rust binary live in the submodule's working tree but are
untracked. Set them up once per checkout:

```bash
cd references/KiCadRoutingTools
python3 -m venv .venv && .venv/bin/pip install numpy scipy shapely
.venv/bin/python build_router.py              # downloads grid_router.so (prebuilt)
```

## Pointing the integration at the submodule

SilkRoute's diagnostic/cooperative tools discover KRT via
`KICAD_ROUTING_TOOLS_DIR` (default `~/.local/opt/KiCadRoutingTools`, the legacy
standalone). For co-development, point it at the submodule so the KRT you edit
is the KRT that runs:

```bash
export KICAD_ROUTING_TOOLS_DIR="$PWD/references/KiCadRoutingTools"
# (and KICAD_ROUTING_TOOLS_PYTHON if its venv isn't at .venv)
```

Put it in a direnv `.envrc` or your shell profile. The integration default is
left unchanged (so environments without the submodule still work); this is an
opt-in override.

## The coordinated-checkpoint workflow

When an experiment spans both repos:

1. **Edit + commit KRT** (in the submodule), then push it:
   ```bash
   cd references/KiCadRoutingTools
   git checkout silkroute            # submodules clone detached — get on the branch
   # ...edit, test (.venv/bin/python tests/...)...
   git commit -am "krt: ..." && git push origin silkroute
   ```
2. **Bump the pointer in SilkRoute** to record the coordinated state:
   ```bash
   cd ../..                          # back to the SilkRoute superproject
   git add references/KiCadRoutingTools
   git commit -m "bump KRT -> <short-sha> (<what changed>)"
   ```
   Now `SilkRoute@X` ⇒ `KRT@Y` is recorded and reproducible.

To pull the latest KRT silkroute into the submodule:
```bash
git submodule update --remote references/KiCadRoutingTools   # tracks silkroute
git add references/KiCadRoutingTools && git commit -m "bump KRT to latest silkroute"
```

## CI (added 2026-08-24, SR-1111)

`actions/checkout` does **not** fetch submodules unless told to, and for a long
time no workflow told it to. So every CI lane resolved the *legacy*
`~/.local/opt/KiCadRoutingTools` (v0.15.11) instead of the pinned submodule
(v0.18.2) — and nothing in the job log said so. That is not cosmetic: SR-1074 was
a behaviour delta *between those two versions* (reverted product code: 2 FAILED
on 0.18.2, 11 passed green on 0.15.11), so CI structurally could not see the
class of drift the submodule pin exists to make visible.

The KRT-backed Linux lanes — `nightly.yml`'s default-marker regression and
`nightly-heavy.yml`'s `freerouting-bbox` job — now use the composite action
`.github/actions/setup-krt`, which:

1. `git submodule update --init references/KiCadRoutingTools` (targeted, not
   `--recursive`: OLINUXINO/MLX90640 are not needed by any test lane),
2. provisions the per-checkout runtime (`.venv` with numpy/scipy/shapely, then
   `build_router.py`; `~/.cargo/bin` is put on PATH because on this box the
   prebuilt download has no matching upstream asset and the `cargo build`
   fallback is what actually runs),
3. exports `KICAD_ROUTING_TOOLS_DIR` (+ `KICAD_ROUTING_TOOLS_PYTHON`) — an
   *explicit* pin, because `_find_krt_dir`'s implicit submodule preference is
   conditional on the rust core being built and would otherwise fall silently
   back to the legacy install, and
4. runs `.github/assert_krt_version.py`, which resolves KRT through
   `KiCadRoutingToolsBackend` (the same path the tests use) and **fails the
   job** unless the answer is the pinned submodule, at the submodule's own
   `VERSION`, and `available()`. It prints the gitlink sha and the resolved
   dir/version/interpreter, so "which KRT did that run use?" is answerable from
   the log rather than by inference.

The assertion pins to the submodule's own `VERSION` file, not to a literal
version string, so a deliberate submodule bump does not require a workflow
edit. Run it by hand the same way:

```bash
cd kicad_mcp && KICAD_ROUTING_TOOLS_DIR="$PWD/../references/KiCadRoutingTools" \
  .venv/bin/python ../.github/assert_krt_version.py --repo-root "$PWD/.."
```

Deliberately **not** wired into `pr.yml` / `ci.yml` / `ci-macos.yml`: those
lanes also land on the macOS runner, which has no KRT and must keep skipping —
the same reason `KICAD_MCP_KRT_REQUIRED` is nightly-only.

## Gotchas

- **Detached HEAD**: a freshly-updated submodule is on a detached HEAD at the
  pinned commit. `git checkout silkroute` inside it before committing KRT work,
  or your commit lands on no branch.
- **Don't commit the submodule's build artifacts** to SilkRoute — SilkRoute
  only tracks the gitlink (the commit pointer), never the submodule's working
  files, so `.venv`/`grid_router.so` inside it are invisible to the superproject
  (correct).
- **Two checkouts exist** during the transition: the submodule (canonical for
  co-dev) and the legacy `~/.local/opt/KiCadRoutingTools` (the integration's
  default). Keep `KICAD_ROUTING_TOOLS_DIR` pointed at whichever you're editing;
  long-term, the submodule is canonical and `~/.local/opt` can be retired.
- **Private-fork auth**: cloning/updating the submodule needs SSH (or gh
  credential) access to `gchen19/KiCadRoutingTools` — it's private.

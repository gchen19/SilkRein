# KRT reference checkout — kickoff, 2026-09-13 (status refreshed 2026-09-20)

> **Most of this landed.** §3's provisioning problem is solved (SR-1619 / PR SR-1620,
> built on shape 1 below), SR-1567 closed with PR SR-1610, and the hollow venv §2 names is
> repaired on this box. What remains open is §2's *detector* (PR SR-1618, CI red), the
> §4 drift on the primary checkout, and SR-1609. The measurements and the reasoning are
> kept as the record of why the shipped design looks the way it does.

**Problem in one line:** the repo pins KiCadRoutingTools **0.22.0**
(`references/KiCadRoutingTools` @ `e5e766a3`), but almost nothing on this box can route
with it. Once PR SR-1610 merges, anything that isn't provisioned stops silently routing with
the 0.15.11 copy and **refuses** instead. The next job is making the pin cheap and reliable
to have, and making "provisioned" mean "actually works".

Everything below was measured on 2026-09-13 unless marked otherwise. Commands are
included so you can re-check before acting — this area has moved three times in 48 h.

---

## 0. Read before doing anything

| thing | state | what it means for you |
|---|---|---|
| SR-1567 (umbrella) | OPEN, `priority:high` | the history; items 2 and 4 are done |
| PR SR-1580 | MERGED | a KRT gate outside the measured calibration skips (or fails under `KICAD_MCP_KRT_REQUIRED=1`) instead of asserting |
| PR SR-1602 | MERGED | `krt_pin_status` compares the **gitlink sha** with the submodule HEAD, so a stale submodule now warns `KRT PIN DRIFT` |
| **PR SR-1610** | **MERGED** 2026-09-14 | item 1: **no silent fallback to `~/.local/opt`**. Item 3: the gates re-measured at 0.22 (0 failed / 539 passed / 1 skip = SR-1609). SR-1567 is CLOSED |
| **SR-1619 / PR SR-1620** | **MERGED** 2026-09-19 | §3's answer: `.github/provision_krt.py`, shape 1 with the submodule kept in-tree — **37.5 s cold, 9.9 s on a fresh worktree with a warm cache** |
| **SR-1615 / PR SR-1618** | OPEN, **CI red** (`test`, `smoke`) | §2's detector: `routability._krt_deps_problem` runs KRT's real imports under the resolved interpreter. The PR needs its reds attributed before it lands |
| SR-1609 | OPEN, `needs-decision` | the 0.22 pin has no `stitch_planes.py`, `prune_orphan_stubs.py`, `qfp_dogbone_fanout.py`. **Out of scope here** |
| SR-1609 | OPEN, `needs-decision` | unchanged — three SilkRoute tool surfaces are dead at the 0.22 pin |

**Items 1 and 3 are done; don't redo them.** The live work is §2's detector (PR SR-1618,
red) and §4's hygiene. File your own issue, claim it, branch.

```bash
gh pr view 1610 --json state,statusCheckRollup --jq '.state, [.statusCheckRollup[]|"\(.name):\(.conclusion)"]'
python3 .github/claim.py status
```

---

## 1. What is on this box

```bash
for d in ~/.local/opt/KiCadRoutingTools ~/SilkRoute/references/KiCadRoutingTools \
         ~/SilkRoute-rb/references/KiCadRoutingTools; do
  echo "$d | $(cat $d/VERSION) | $(git -C $d rev-parse --short HEAD) | $(ls $d/rust_router/grid_router*.so $d/grid_router*.so 2>/dev/null|head -1)"
  $d/.venv/bin/python -c 'from scipy.optimize import linear_sum_assignment; from shapely.geometry import Polygon; print("  deps REALLY ok")' 2>&1 | tail -1
done
```

| checkout | VERSION | HEAD | rust core | deps | role today |
|---|---|---|---|---|---|
| `~/.local/opt/KiCadRoutingTools` | **0.15.11** | `9cb019b` | built | ok | the silent fallback before SR-1610; the explicit opt-in after it |
| `~/SilkRoute/references/KiCadRoutingTools` (primary checkout) | **0.18.2** | `83f1f0bc` | built | ok | **drifted**: two pins behind the gitlink, so SR-1602 warns |
| `~/SilkRoute-rb/references/KiCadRoutingTools` | **0.22.0** | `e5e766a3` = pin | built | **repaired 2026-09-20** — its `.venv` is now a symlink to the shared cache | on-pin and routable |
| most other worktrees (`wt*`, `.claude/worktrees/*`) | submodule empty or 0.18.2, unbuilt | — | none | none | SR-1610 measured **7 of 172** checkouts with a built submodule |
| self-hosted runner | 0.22.0 | pin | built by `setup-krt` | ok | fine since SR-1540 (rebuilt 2026-09-12 06:58Z) |

**That cost is now paid by one command** (SR-1619): `python .github/provision_krt.py` —
9.9 s on a fresh worktree against the warm shared cache at `~/.cache/silkroute/krt`
(`core/` + `venv-cpython-312-…`, both present on this box). The paragraph that stood here
— "~165 checkouts have no KRT at all, each needing a manual init + venv + build" — is what
that issue was filed on.

---

## 2. Defect A (SR-1615, PR SR-1618 open — CI red): a hollow venv reads as provisioned

`~/SilkRoute-rb`'s KRT `.venv` has `site-packages/scipy/` and `shapely/` directories full
of compiled modules but **no `__init__.py`**. Python imports each one as a *namespace
package*:

```
$ .venv/bin/python -c 'import scipy; print(scipy.__file__)'
None                                     # import "succeeds"
$ .venv/bin/python -c 'from scipy.optimize import linear_sum_assignment'
ImportError: cannot import name 'linear_sum_assignment' from 'scipy.optimize' (unknown location)
```

KRT's own `py_router/startup_checks.py` does the second import, so **every route exits
immediately** with `ERROR: Missing required Python libraries: scipy, shapely`. Two probes
in this repo still call that checkout fine:

1. `KiCadRoutingToolsBackend.available()` → `_unavailable_reason()` only checks that
   `.venv/bin/python` **exists** (`routability.py`, `_find_krt_python` + the
   `self.python is None` branch). It returned `(True, "")` for this checkout.
2. `.github/actions/setup-krt/action.yml` decides whether to (re)install deps with
   `.venv/bin/python -c 'import numpy, scipy, shapely'`, which **passes** on the husk. On the
   runner that means a hollowed venv is never repaired.

This is the `available_is_not_ok` class from memory (SR-1578/SR-1584): a dead probe scores
perfect. How it surfaced: SR-1529's router bench logged `ok: false` on every KRT row with the
library error, while `available()` said True. A gate that branches on `available()` would
report a real failure, not a skip, and blame the board.

**Fix shape:** probe the imports KRT actually needs, in the same interpreter it will run —
e.g. run `py_router/startup_checks.py`'s `check_python_dependencies()` under
`self.python`, or at minimum `from scipy.optimize import linear_sum_assignment; from
shapely.geometry import Polygon`. Cache the result per `(interpreter, mtime)` so
`available()` stays cheap. Use the same probe in `setup-krt`. The test is a real venv
directory with a namespace-package `scipy/` (just an empty dir, no `__init__.py`) on the
interpreter's path.

**Repair of the husk itself — DONE 2026-09-20.** `~/SilkRoute-rb`'s `.venv` is now a
symlink into the shared cache (SR-1619's provisioner), and the deps import for real. The
detector that would have caught it is still unlanded, which is the point: the box was
fixed, the blind spot was not. Original instructions kept for the next occurrence:
`~/SilkRoute-rb/references/KiCadRoutingTools/.venv/bin/pip install --force-reinstall scipy shapely`.
Cause unknown — the files are dated 2026-09-05 22:59, the `__init__.py`s are gone.
Something may prune `__init__.py` files; `find ~ -name __init__.py -newer …` before
assuming it was a one-off.

---

## 3. The main job: make the pin cheap to have — **SOLVED** (SR-1619 / PR SR-1620)

`.github/provision_krt.py` took **shape 1** below (sha-keyed shared cache) with the
submodule kept in-tree, so discovery, `krt_pin_status`, `setup-krt` and the co-dev
env-var path are all untouched — which is what the constraints below demanded. Measured:
37.5 s cold (venv 11.7 s, core build 23.4 s), **9.9 s** on a fresh worktree with the cache
warm, including a real 6-net route. The constraints and the three candidate shapes are
kept as the record of why it is built that way.

After SR-1610 the resolution order is: `KICAD_ROUTING_TOOLS_DIR` → the tree's in-repo
submodule (even unbuilt, and then **refused**) → `~/.local/opt` only if the tree has no
submodule at all.

Constraints any design has to respect (all read from `origin/main`'s
`autorouter/routability.py`):

* **An env override is a mismatch by path, not by sha.** `krt_pin_status` returns
  `matches: False` with *"KICAD_ROUTING_TOOLS_DIR=… overrides the pinned submodule"*
  whenever the env var is set — **even if that directory is checked out at exactly the
  pinned sha**. So "point every worktree at one shared built checkout via the env var"
  reads as unpinned today. Either the pin check compares shas for an env-named checkout
  too, or the shared build is materialised *inside* each tree.
* **The rust core is ABI- and version-specific** (`grid_router.cpython-312-x86_64-linux-gnu.so`,
  and SR-1540's `check_rust_library()` refuses a core whose `__version__` ≠ `Cargo.toml`).
  The cache key is at least `(pin sha, python ABI)`.
* **`git rev-parse HEAD` inside an empty submodule dir returns the SUPERPROJECT's HEAD.**
  SR-1610 fixed `_krt_pin_shas` for this; anything new that reads submodule state must not
  reintroduce it.
* **Co-dev must keep working**: `KICAD_ROUTING_TOOLS_DIR` pointing at a KRT branch under
  development is a legitimate, warned-but-allowed path
  (`design/krt_submodule_codev_2026-06-13.md`).

Candidate shapes (pick one and measure it; this note does not decide):

1. **A sha-keyed shared cache + provision script.** `~/.cache/silkroute/krt/<pin-sha>-cp312/`
   holds one built checkout and one deps venv. `.github/provision_krt.py` (or a
   `claim.py`-style entry point) makes a worktree's submodule use it: `git submodule update
   --init` (cheap, objects are shared), then symlink or copy the `.so` and point
   `KICAD_ROUTING_TOOLS_PYTHON` at the cached venv. Cost: one build per pin, ~seconds per
   worktree. Needs the §3 bullet-1 decision if it goes through the env var.
2. **One shared deps interpreter** (a known-good venv with numpy/scipy/shapely) that
   `_find_krt_python` falls back to when the checkout has no `.venv`, plus a cached
   `.so` per pin sha. Smaller change; still needs a `.so` per tree.
3. **Retarget `~/.local/opt` to the pin** and teach the pin check to accept an out-of-tree
   checkout whose HEAD equals the gitlink. Simplest for agents, but it moves 0.15.11
   callers and the co-dev path, and the quench tests fail at 0.15.11 (SR-1610 item 3), so
   it's not free.

**Acceptance for whichever you pick:**
- a fresh `git worktree add` + one documented command gives `KiCadRoutingToolsBackend().version
  == "0.22.0"`, `krt_pin_status()["matches"] is True`, and a real route (not just
  `available()`) in under ~30 s;
- `.github/assert_krt_version.py --repo-root .` passes there;
- the runner path (`setup-krt`) is unchanged or uses the same script;
- the `silkroute-machine` skill's KRT paragraph is rewritten to the new command.

---

## 4. Box hygiene (shared state — announce it, don't drive-by)

* **The primary checkout's submodule is at 0.18.2** (`83f1f0bc`), so it warns `KRT PIN DRIFT`.
  Fix: `git -C ~/SilkRoute submodule update references/KiCadRoutingTools` + rebuild.
  ⚠ `~/SilkRoute` is a shared working tree that other sessions run pytest from. Do it
  between their runs, not during a gate train (the `/tmp` flock tells you).
* **`~/.local/opt` 0.15.11:** do not delete it. After SR-1610 it is the explicit
  `KICAD_ROUTING_TOOLS_DIR` opt-in, and a separate repo's runner
  (`~/actions-runner-KiCadRoutingTools`) may use it — check before retiring.
* Stale unbuilt 0.18.2 submodules in `wt1106`, `wt1181` etc. are harmless after SR-1610
  (they get refused with the remedy) — leave them.

---

## 5. Traps this arc already paid for

1. **`git submodule update --init` in a worktree changes which KRT that tree resolves.** An
   initialised-but-unprovisioned submodule makes every KRT test SKIP. SR-1567's first A/B was
   contaminated this way (46 skips read as "the flip gained 41 tests"). A/B only in
   throwaway trees.
2. **A green KRT gate proves nothing until you print what ran:**
   `python -c "from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend as K, krt_pin_status; k=K(); print(k.dir, k.version, k.python, k.available()); print(krt_pin_status())"`
   Watch for the `feedback_tmp_script_imports_the_wrong_worktree` trap — run it from the
   worktree's `kicad_mcp/`.
3. **`import scipy` is not a deps check** (§2).
4. **KRT gates are version-dependent by design** (SR-1143, SR-1450). A version move re-records
   expectations; it's never "just a rebuild". SR-1610's item-3 table is the current
   baseline at 0.22.
5. **Same-net fused copper reads as green**: DRC can't see it, and length readers sum
   centrelines (SR-1610's `route_length_matched_live` finding). Check geometry, not just a
   passing assert.
6. **Lint ratchet ≠ `ruff check`.** Run `.github/lint_ratchet.py --vs-base origin/main`
   before pushing; it is what `lint` fails on.
7. **`pkill -f` / `pgrep -f` match your own shell** when the pattern is on its command
   line (memory: `pkill_matches_your_own_shell`). One of these killed a session shell on
   2026-09-13.
8. **Don't rebuild a shared KRT while another agent routes with it.** Check
   `pgrep -af 'py_router/route.py'` (bracket the first letter to avoid self-match) first.

---

## 6. Suggested order

1. **PR SR-1618** (§2's detector) is open and RED on `test` + `smoke`. Attribute those
   reds on clean `main` before touching the change — three of SR-1660's CI reds were
   pre-existing (SR-1632), and the same trap is live here.
2. **Box hygiene** (§4): the primary checkout is still at 0.18.2 against a 0.22.0 pin, so
   it warns `KRT PIN DRIFT`. One `python .github/provision_krt.py` fixes it now — but it
   is a shared working tree, so announce it and check `pgrep -af 'py_router/route.py'`.
3. **SR-1609** (`needs-decision`): three tool surfaces dead at the pin.

Refs: SR-1615, SR-1567, SR-1580, SR-1602, SR-1610, SR-1609, SR-1540, SR-1315, SR-1143, SR-1450, SR-1578/SR-1584;
`design/krt_submodule_codev_2026-06-13.md`; skill `silkroute-machine`.

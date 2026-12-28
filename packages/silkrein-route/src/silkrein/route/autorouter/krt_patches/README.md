# SilkRein's changes to KiCadRoutingTools

SilkRein uses the official [KiCadRoutingTools](https://github.com/drandyhaas/KiCadRoutingTools) (KRT, MIT licence)
at the version `references/KiCadRoutingTools` pins. The few changes its engine needs are the patch files here, one per
topic, in a folder named for the KRT version they fit. Everything else of ours talks to KRT from outside and lives in
SilkRein.

| patch (0.25.2) | what goes wrong without it |
|---|---|
| `01` route.py is one module | `route.py` loads twice, and the guard against a plane finalize inside a plane finalize reads the wrong copy |
| `02` nested scope | a repair step's one-net summary replaces the count of the whole run |
| `03` stop file in every phase | a run at its time limit goes on and is killed without writing its board; a board that is written reports the count of a repair step |
| `04` soft costs | `route_with_intent` has no way to make a region cost more |
| `05` rescue off means off | `diagnose_routability` calls a boxed-in pin routable: with the net rescue switched off, KRT still routes such a net below the board's clearance before all others |

Each patch brings its own test, which lands in the KRT tree under `tests/`.

Three patches ended with 0.25.2, which has a fix of its own for each: the rule minimum at necks, the ball-grid escape
and the layer sets on copper. Their tests stay, in `kicad_mcp/tests/krt_scripts/`, and run on the KRT in use.

## Use

`.github/provision_krt.py` applies them, and so does CI. For a KRT checkout of your own:

    python -m silkrein.route.autorouter.krt_patches status  <krt tree>
    python -m silkrein.route.autorouter.krt_patches apply   <krt tree>
    python -m silkrein.route.autorouter.krt_patches unapply <krt tree>

`apply` changes nothing unless every patch fits. A file somebody edited on top of a patch is refused, never overwritten.
A pinned KRT version without a folder here does not count as ready: moving the pin means writing its series.

For a commit of SilkRein from before these patches (#908), whose KRT was our fork, use this version's setup script on
that checkout: `.github/provision_krt.py --repo-root <older checkout>`. With a single checkout: `unapply` on the
submodule, point its `origin` back at `https://github.com/gchen19/KiCadRoutingTools-silkroute.git`, then run the older
script.

## Move to a new KRT version

1. In a clean clone of KRT with the old version checked out on a branch, `python -m
   silkrein.route.autorouter.krt_patches commit <clone>` makes one commit per patch.
2. `git rebase --onto <new tag> <old tag>`. Drop a commit when upstream has the fix: its test then passes without it.
   A patch that still applies may sit on top of upstream's own fix, so run each patch's test on the plain new tag too.
   A dropped patch's test moves to `kicad_mcp/tests/krt_scripts/`. Look for work the new version does before or beside
   what a patch touches: 0.25.2 began to plan all nets before the pass that patches 03 and 04 hook into.
3. Run the patches' tests and the KRT tests of the files they touch.
4. `python -m silkrein.route.autorouter.krt_patches export <clone> <new tag> <this folder>/<new version>` writes the new
   series, one file per commit. `<new version>` is what KRT's `VERSION` file says.
5. Move the pin of `references/KiCadRoutingTools` to the new tag, delete the old folder, and measure:
   `design/router_bench/` has the record of each earlier move.

Report a fault of KRT itself upstream, with steps that work on a plain KRT checkout.

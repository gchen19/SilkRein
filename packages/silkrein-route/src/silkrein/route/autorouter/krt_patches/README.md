# SilkRein's changes to KiCadRoutingTools

SilkRein uses the official [KiCadRoutingTools](https://github.com/drandyhaas/KiCadRoutingTools) (KRT, MIT licence)
at the version `references/KiCadRoutingTools` pins. The few changes its engine needs are the patch files here, one per
topic, in a folder named for the KRT version they fit. Everything else of ours talks to KRT from outside and lives in
SilkRein.

| patch (0.26.0) | what goes wrong without it |
|---|---|
| `01` route.py is one module | `route.py` loads twice, and the guard against a plane finalize inside a plane finalize reads the wrong copy |
| `02` nested scope | a repair step's one-net summary replaces the count of the whole run |
| `03` stop file in every phase | a run at its time limit goes on and is killed without writing its board; a board that is written reports the count of a repair step. The joint plan, which can take minutes, does not look at the file either. And a stop that comes while an engine reports its progress is taken for a cancel, which throws the board away |
| `04` via rule in the plan | the joint plan lays vias below the net's own via rule |
| `05` soft costs | `route_with_intent` has no way to make a region cost more, in the joint plan or after it. Only the finer grids of the rescue do not weigh it |
| `06` keep-outs and the small via | a net whose own via is the fab's smallest can get vias in the pads of other nets: shorts on `rp2040_min` with the hole guard on (#1373) |

Each patch brings its own test, which lands in the KRT tree under `tests/`.

KRT has its own fix, since 0.25.2, for three things that were patches before: the rule minimum at necks, the ball-grid escape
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
   A patch that still applies may sit on top of upstream's own fix, so run each patch's test on the plain new tag too,
   and move a dropped patch's test to `kicad_mcp/tests/krt_scripts/`.
3. Run the patches' tests and the KRT tests of the files they touch.
4. `python -m silkrein.route.autorouter.krt_patches export <clone> <new tag> <this folder>/<new version>` writes the new
   series, one file per commit. `<new version>` is what KRT's `VERSION` file says.
5. Move the pin of `references/KiCadRoutingTools` to the new tag, delete the old folder, and measure:
   `design/router_bench/` has the record of each earlier move.

Report a fault of KRT itself upstream, with steps that work on a plain KRT checkout.

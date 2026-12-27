# Fab profiles: manufacturer capability files

What a manufacturer can make is data, one TOML file per manufacturer:

`packages/silkrein-core/src/silkrein/core/authoring/fab_data/`

| file | profiles | figures read |
|---|---|---|
| `jlcpcb.toml` | `jlcpcb_2layer`, `_4layer`, `_6layer`, `_multilayer`, `_hdi_6layer`, `flex_2layer` | 2026-12-24 |
| `oshpark.toml` | `oshpark_2layer`, `_4layer`, `_6layer` | 2026-11-09 |
| `pcbway.toml` | `pcbway_hdi_multilayer` | day not recorded |
| `generic.toml` | `generic_2layer` | no manufacturer, nothing published |
| `template.toml` | none, it is the example to copy | |

TOML, not JSON: a file that a person fills in from a web page needs comments, Python
reads TOML with its standard library, and TOML has dates.

## Two values for one figure

- `published`: what the manufacturer says it can make.
- `design_default`: what a new board is built to, given only where that differs.

| reader | side |
|---|---|
| `validate_against_fab`, spec: track, clearance, via size, drill, ring, hole clearance, board thickness, mounting holes, finish | published |
| `validate_against_fab`, board file: track, arc, via and microvia sizes | published |
| smallest passive package the assembler places | published |
| break tab of a mouse-bite panel, size of a V-cut panel | published |
| how far a spec's own `design_rules.min_*` may go down | published |
| `.kicad_pro` / `.kicad_dru` rules, default net class, stackup | design default |
| gap between the two pads of a passive | design default: KiCad's DRC grades it with that rule |
| distance of a panel's fiducials from its edge | published; without one, the middle of the rail |
| other panel figures, silkscreen, stencil, a board's own fiducials | design default |
| `validate_against_fab`, board file: stroke of silkscreen text | published |
| BGA escape table and its `floors` | design default, but for the via hole clearance |

Some figures have rules of their own in KiCad's custom rule file, because KiCad's board
setup has one number where the fab gives several: a via hole's clearance and a hole in a
footprint's pad (the published value), and the copper ring round a component hole
(`min_pth_annular_ring_mm`) and its distance to a track (`min_pth_hole_to_track_mm`), both
the design default. Where a profile builds vias closer together than pad holes
(`min_via_hole_to_hole_mm` with a `design_default`), `min_hole_to_hole_mm` is such a rule
too. A hole of up to 0.30 mm in a pad counts
as a via there, not as a component hole.

Silkscreen text is drawn with a stroke of `min_silk_stroke_mm` or more where the file
states it; a profile without the figure keeps its boards as they were. This covers
designators, pin labels, a panel's own text and the text inside a library footprint.
KiCad plots no stroke wider than a quarter of the text height, so a height the build
chooses is made tall enough, and a footprint's own text that is too small is hidden, with a
warning that names it. `validate_against_fab` warns about thinner text on a written board.
Lines and shapes on the silkscreen are not held to the figure.

A size between the two values is a warning (`… under DRC rule`): the fab makes it, and
KiCad's DRC refuses it until the spec lowers its own `design_rules.min_*`.

Without a `published` value a check uses the `design_default`, and the other way round.

`looser_than_published` in `list_fab_profiles` names each `min_*` figure whose design
default is under the published one, that is, where a build may make something the fab
does not offer.

## Add a manufacturer

1. Copy `template.toml` into a directory of your own and rename it.
2. Fill it in from the fab's page. `source` is the page, `read` the day you read it,
   `quote` the page's words. Convert mil to mm: the unit of each figure is fixed.
3. Set `SILKREIN_FAB_PROFILES` to the directory before the server starts.
4. Call `list_fab_profiles`: the profile is there, or the file is in `refused_files`
   with the field that is wrong.

A file is taken whole or not at all. One that fails is refused by name, and the others
still load. It cannot replace a built-in manufacturer, profile or stackup.

Required figures: `min_track_width_mm`, `min_clearance_mm`, `min_via_diameter_mm`,
`min_via_drill_mm`, `min_annular_ring_mm`, `copper_weight_oz` and the four `default_*`.
Every other name is listed, with its unit, in `fab_data_fields.py`.

Stackups, per layer count, in one of three ways:

- `offered_stackups`: names of published stackups. The first is the default. They come
  from the built-in catalog or from `stackups_file`, a JSON file beside the TOML in the
  format of `analysis/data/fab_stackups.json`.
- `default_stackups`: the layers written in the file. A build reports it as `generic`.
- neither: the generic FR4 table, and a warning that the fab's laminate is not known.

## Age

`validate_against_fab` returns `fab_data` and `list_fab_profiles` returns `data_ages`:
the oldest and newest reading day, the age, and what has no page or no date. Past
180 days, or with a reading day missing, there is a warning. The stackup record of a
fab package has `catalog_age`.

`python kicad_mcp/scripts/check_fab_pages.py` fetches the pages and reports each quote
that is no longer on them. It changes nothing. After reading a page again, update the
values and its `read` date. Do not change a `design_default` with it: that changes
every board built on the profile.

## Read by the antenna gate

`openems_antenna_gate(stackup=<profile>)` grades a board on the profile's published
stackup, and `corners=True` at the ends of its thickness tolerance, where a miss is
a warning, or a refusal when the spec sets `board.enforce_antenna_corners`. For two layers
JLCPCB prints no table, so the build is derived: `standard_thicknesses_mm` less the
copper, with `board_thickness_tolerance_pct` from 1.0 mm up and
`board_thickness_tolerance_under_1mm_mm` below. A ply in a stackup file may carry
`tolerance_mm` and `epsilon_r_tolerance`; no fab in the catalog publishes the second.

## Not checked

- **Copper weight.** Track and clearance are the figures for 1 oz. The ones for heavier
  copper are recorded under `options` and nothing applies them.
- **Price.** Most figures that cost more are under `options`.
- These JLCPCB figures are recorded and read by no check: slot widths, castellated
  holes, copper to
  board edge, gap between SMD pads, mask bridge, board size, plugged and filled via
  sizes, tolerances of outline, track width and impedance. Of the hole to hole distances, KiCad checks the design default.
- HASL on a 6-layer HDI board: that profile has one list of finishes for 4 and 6 layers.

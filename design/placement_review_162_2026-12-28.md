# Review of component placement, and a placer that takes a brief (2026-12-28)

**Question.** Why does the default placer not allow for routing, PDN and signal integrity in a systematic way, what
would, and how does a user say what they already know: board size, fixed parts, edges, regions?

**Answer.** It never looks. The default placer packs parts by role, tallest first; no term in it is a pin, a net
length, a crossing or a supply loop. A second placer (`floorplan/`) places by those costs and takes the user's
constraints as a `placement` block (`docs/placement_brief.md`). It is used only when a spec has the block.
Measurements: `experiments/floorplan_162/RESULTS.md`.

## What is wrong with the default path

1. **Pins do not count.** The cascade clusters by role and subsystem, then shelf-packs. On `afe4ch` it puts 20 resistors
   in a grid by name, away from the amplifiers they belong to: 273 crossings, where the agent-placed board of the same
   size has 66.
2. **What a spec declares does not reach placement.** `diff_pair_with`, `impedance_ohm`, `max_length_mm` and `voltage_v`
   have no reader there. `current_a` counts only through a recipe. Two layers and four give the same poses.
3. **Bypass capacitors land by group, not by pin.** Median 4.5 mm from pin to capacitor (46 pins) against 2.1 mm on
   open-source boards (153 pins); the two sets are not matched for size or density. #1011 is one cause: a bare
   `"decouples": "U1"` was seated and measured at the part's first pin, whatever that was.
4. **The verdicts disagree.** Two fixed parts with shorted pads came back `ok`. Unknown names in `.constraints.json` were
   dropped without a word. The MCP `place_board` tool does not read `pcb_at_mm`. Only the `placement` path fixes these.

## What was already known, and shaped the design

- **No route-free score ranks good placements** (`design/router_bench/2026-09-27-1723-ranker.md`). So the solver's cost is a way to get
  a sound floorplan, and the choice among floorplans is the router's (`floorplan/loop.py`).
- **Vision is a gate, not a score.** Renders show faults no metric here has, and cannot rank two sound boards.
- **Every bypass capacitor at its pin is the PDN floor.** Peak impedance follows the mounting inductance in parallel.

## How it places

1. **Read intent from the netlist** (`intents.py`): capacitor to supply pin and its return, crystal to its pins, inductor
   and diode to the switch pin, divider to the feedback pin, terminator to its receiver. Each is a link with a limit in mm.
2. **Check the brief** (`brief.py`). What no placement can meet is refused with every reason, before any search.
3. **Anneal one cost, in millimetres of track** (`cost.py`, `solve.py`): net length, crossings, links over their limit,
   room for escape tracks round a chip, noisy parts near quiet ones, the brief, and overlap. The seed and the number of
   moves are fixed, so a spec gives one board on any machine speed. `variant` gives another.
4. **Report every constraint** as met, or broken by how many mm.
5. **Optional loop** (`loop.py`): route a few variants; if none is clean, make the failed nets dearer and go again. The
   judge is a function, so any router fits. No tool or command calls the loop yet. Keeping the best of several routed
   variants helped; the rounds aimed at failed nets beat it once in four tries, which shows nothing.

## Open

- **Seen in renders, in no metric:** parts crowd together while the board stays empty; a capacitor went between a connector
  that is set back and its edge; a regulator went to the far side of the board from its input connector.
- **A part is a solid rectangle.** A footprint that is the board itself is refused, wrongly (nrfmicro, esp_rust).
- **It is no better than the default on every board:** on `rp2040_min` the default placer left 2 nets open and this one 4.
- **Not in the brief:** back side, height, alignment, spacing, soft wishes, and a search for the smallest board.
- **SI is distance only.** Declared pair, length and impedance keys still have no term, in either placer.
- **#13 holds autonomous-layout work.** This was done at the owner's request; making the new placer the default is a
  separate decision, and the results do not carry it yet.

# Stage B, fixed before any of its circuits was opened (#719)

**Question.** Does the owner accept pages made of blocks, and is an agent's division worth paying for over a free rule?

**Projects.** From the 30 DEV projects of `multisheet_backtest_741/manifest.json`, those with a sheet of more than 15 parts
(29; at 15 or fewer both ways draw the same page), in the order of `sha256("719-stage-b:" + id)`, the first eight:
`hdev011, hdev030, hdev028, hdev024, hdev023, hdev010, hdev015, hdev025`. The draw read the ids and part counts of the manifest
only. A project that cannot be fetched or read is replaced by the next in the order (`hdev006, hdev003`) and named. One
that cannot be drawn is **not** replaced: it counts as a fault of the way that failed.

**The two ways.** Same code, effort (14,000 evaluations), KiCad 10.0.9 and human sheets; only the division differs.
- *Agent*: one answer to `PROMPT.md` for each project, large tier, first answer kept. A plan that is not valid gets its errors
  back one time.
- *Rule*: `no_agent_plan.py`. So that names do not give it away, an agent names its unnamed nets that join blocks, and titles
  its blocks. (The titles were added after the circuits were fetched and before anything was drawn: the rule calls a block `U3`.)

*Left out of this run, before anything was drawn:* the plan's side question, an agent that also chooses the sheets. It waits for
the owner's separate word.

**What the owner sees.** Every sheet of more than 15 parts, both ways side by side as `1` and `2`, sides drawn by a sealed
hash, no names of the ways, no numbers. For each project: better `1`, better `2`, or no difference. For each page: usable or not.

**Rules.**
- The agent's division is the default if it is preferred on 7 of 8 projects (3.5 % by luck). Otherwise the free rule is.
- Agent pages usable (the shares apply to the number shown, 12 sheets): 60 % or more, go on; 40 to 59 %, repair and show new ones; less, stop.
- Reported beside it, deciding nothing: netlist, ERC, crossings, time, tokens, and the same projects by `schematizer` 0.3.0.

**What happened before the vote.** The first pass joined pins wrongly on two projects, in both ways. The prototype was repaired and all 16 were
drawn again by one version; the owner sees the second pass. See the README.

**Changed by the owner: a critique instead of the vote.** On seeing the page the owner said that both drawings have clear problems
and asked to write critiques. So the vote is **not held**, and neither rule above is applied: no default between the agent and the free
rule follows from this stage, and no usable share is claimed. The same 12 sheets, numbers and sides are shown again, still without the
names of the ways, and the owner pins notes to spots. The notes are sorted by cause (layout inside a block, division, page) and each cause
is counted for both ways. That count describes these drawings; it is not a test. A new comparison waits until the faults named are repaired,
and needs projects that were not used here.

**The critique (2026-12-25).** The owner wrote notes on all 12 sheets. Sorted by cause and then opened (a note that names
two faults counts as two):

| Cause | Agent's division | Free rule's division |
|---|---|---|
| Division: a part away from the chip it serves, chips in one block that only names should join | 4 | 10 |
| Drawing inside a block: long supply wires, names on wires, a symbol of one chip drawn two ways | 15 | 4 |
| Page: a title that runs into the next block | 0 | 2 |
| Question about the circuit itself | 0 | 2 |

Where the owner called one drawing of a sheet better, it was the rule's on 3 sheets and the agent's on 2, perhaps 3. **So the notes do not
separate the two ways**, and they were not made to. The agent leaves fewer parts in the wrong place; its larger blocks give the
layout more to do. Both causes were repaired without a model: see "After the owner's critique" in the README.

**The second critique (2026-12-25).** On the twelve sheets as redrawn the owner called one good, one legible and acceptable, and ten better or
cleaner than before. Eight points were left on five sheets: a part away from the pin it is for (3), a part that looks the wrong way (3), a wire
unlike its neighbours (1), and a divider that does not say who reads it (1). They are mended as "The second round" in the README says.

**The look at the result (2026-12-26).** The owner called all six redrawn sheets good, one "wonderful", and accepted the seven pages with further
sheets and top pages. That closes the repairs on these circuits. Nothing here says how the rules do on circuits they were not written for.

**Twenty projects not used before (2026-12-26).** Six of them, the next in the order above, were divided by an agent. 16 of 20 were drawn whole and right at the first try,
all 20 after a repair: see the README. The owner looked at 20 of their sheets
(2026-12-26): four good or acceptable as they were, notes on the others. The rules made from the notes are in the README.

**The redrawn sheets (2026-12-27).** The owner's notes on 12 of the 19 redrawn sheets: eight good, one acceptable, and four small spots on the other three
sheets, mended since. The other seven got no note. The question they left was whether the rules make the two liked motifs without an agent. For these two circuits they do now, after rules that
were written while looking at them ("The second look" in the README). An agent's titles still say more.

**The last look (2026-12-27).** Drawn without an agent, the LED sheet and the Wi-Fi sheet are good. The three sheets with the mended spots are good, good and acceptable; two
more that the new rules changed are acceptable, one of them the agent's Wi-Fi sheet, called good a day before. No fault is open on any of them. So every sheet of the unused projects that
the owner gave a verdict on is good or acceptable, 13 of 19; the other six got no note. A changed copy shown beside them was a broken circuit, made so by the test
itself, and is withdrawn (see the README).

**What it cannot show.** One answer for each project, one judge, and circuits that are public.

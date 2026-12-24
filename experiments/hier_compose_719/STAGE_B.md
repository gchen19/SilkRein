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
- *Rule*: `no_agent_plan.py`. So that names do not give it away, an agent names its unnamed nets that join blocks.

On the first four projects an agent also chooses the sheets, from the parts and nets without any sheet. Those pages are
shown apart; they have no opponent and count only for "usable".

**What the owner sees.** Every sheet of more than 15 parts, both ways side by side as `1` and `2`, sides drawn by a sealed
hash, no names of the ways, no numbers. For each project: better `1`, better `2`, or no difference. For each page: usable or not.

**Rules.**
- The agent's division is the default if it is preferred on 7 of 8 projects (3.5 % by luck). Otherwise the free rule is.
- Agent pages usable (20 aimed at; the shares apply to the number shown): 60 % or more, go on; 40 to 59 %, repair and show new ones; less, stop.
- Reported beside it, deciding nothing: netlist, ERC, crossings, time, tokens, and the same projects by `schematizer` 0.3.0.

**What it cannot show.** One answer for each project, one judge, and circuits that are public.

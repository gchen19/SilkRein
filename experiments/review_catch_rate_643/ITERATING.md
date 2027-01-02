# Improving SilkRein with the small set (#643)

For deciding what to change in SilkRein. **Nothing here supports a claim.** It uses the development boards only (b1 b4 b6 b7 p1 p2,
22 faults); the tools refuse the held-out boards. Faults are named by code, their descriptions stay sealed.

| Step | Question | Cost |
|---|---|---|
| 1. `harness/tool_replay.py` | Does a SilkRein check flag the fault when it is called? | free, about 2 to 4 minutes |
| 2. `harness/dev_loop.py`, 4 to 8 chosen faults x 4 repeats | Do agents open the tools and use the answer? | paid |
| 3. `harness/dev_loop.py`, 16 faults x 2 repeats | Did a large change raise the catch rate? | paid |
| 4. A new pre-registration on held-out and new boards | Is SilkRein better? | paid, outside this kit |

## 1. Free replay

    python harness/tool_replay.py --tree CHECKOUT      # the pinned SilkRein and yours, side by side

Baseline of the pinned version: **6 of 22 flagged**, 9 missed although a check exists, 7 with no check, and 144 findings on the six clean
boards (103 of them from the impedance check, which grades nets without a stated target against 50 ohm).
Read `matched` in the result before believing a gain. `place only` means the right part or net with another reason; it does not count.
The calls were written by someone who knew the faults, so 6 of 22 is an upper estimate. Three of the 9 missed calls
(b1v2, b4v1, p1v1) lack an input that a correct check would need, so change the call there too.

## 2 and 3. Paid loop

    dev_loop.py plan NAME ... ; dev_loop.py run NAME --key-file F --max-usd N ; dev_loop.py pack NAME
    dev_loop.py judge NAME --judge sonnet --key-file F --max-usd N ; dev_loop.py compare NAME

First calibrate: run the bare arm alone and pick a model and effort where it catches 30 to 70 %. Its sessions are then reused while
model, prompt, effort, CLI and boards stay the same. Read "called own tools" first: if agents do not call SilkRein, the catch rate says
nothing about it. Do not compare that share between SilkRein and kicad-happy; the two are counted differently.

**One new check cannot be judged on the whole set.** Simulated chance that a gain shows (bare 50 %, one-sided 90 %):

| Faults fixed | of | repeats | shows | shows by chance |
|---|---|---|---|---|
| 1 | 22 | 1 | 11 % | 8 % |
| 4 | 16 | 2 | 39 % | 9 % |
| 2 | 4 | 4 | 52 % | 14 % |
| 4 | 4 | 4 | 97 % | 14 % |

A change of 30 points over the whole set shows 87 to 92 % of the time with 16 x 2. `harness/dev_power.py` prints every table.

## Limits

- No paid development session has been run. The catch rate and cost of cheaper models are unknown.
- 22 known faults are easy to tune to, and a reused baseline shares its noise with every comparison made against it.
- The cap can be passed slightly when a session ends above its own cap. Do not start `run` twice for one name.
- Do not read the helper scripts in the sealed stage 0 folders of b1 and b7: they also hold call setups for two held-out boards.

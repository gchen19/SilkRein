# Five PCB routers written by agents (#919)

**Experimental.** No SilkRein tool uses these programs. They are kept so the results in
[`design/router_bench/2026-12-26-919-krt-025-and-agent-routers.md`](../../design/router_bench/2026-12-26-919-krt-025-and-agent-routers.md)
can be repeated and the ideas reused. Licence: Apache-2.0, like the rest of the repository.

| folder in `routers/` | written for | model |
|---|---|---|
| `rs485` | `rs485_node`, two layers | A |
| `rp2040` | `rp2040_min`, two layers, dense | A |
| `bga100_a` | `bga100_stm32f103`, four layers | A |
| `bga100_b` | `bga100_stm32f103`, four layers | B |
| `bga216` | `bga216_stm32f429_sdram`, six layers | A |

A and B are two different Claude models. They got the same brief for the 100-ball board.

- `routers/<name>/DESIGN.md` and `RESULT.md` are the agents' own notes, unedited. The commands in them
  (`try.sh`, `grade.sh`) belonged to the test set-up and are not here.
- `BRIEF.md` is the task they were given, with folder names removed.
- Every router is called as `route <in.kicad_pcb> <out.kicad_pcb> <seconds>`, uses one core, and stops by the
  clock, so results differ a little from run to run.

## Use

Run from the root of the checkout:

    bash experiments/agent_routers_919/build_all.sh        # only the five routers, needs g++ 13
    bash experiments/agent_routers_919/setup_routers.sh    # also installs KRT 0.25.0 and GridLess 0.2.0
    kicad_mcp/.venv/bin/python experiments/agent_routers_919/reproduce.py rs485_node -e krt
    bash experiments/agent_routers_919/route_made.sh rs485 rs485_node

`route_made.sh` needs the bare board that `reproduce.py` builds, so run that first. Output goes to `runs/`.

## Limits

No paired or length-matched nets, no keepouts, no copper already on the board, no blind or buried vias. Vias are placed
in pads. The RS-485 router crashes on the other three boards. Read a router's `RESULT.md` before trying another board.

# Test procedure (#644), to be performed later

**Status: deferred. Nothing is ordered and no equipment is bought.** This is the plan from an
empty bench to a result. Each step has a gate; do not spend money on the next step before it.
`PROTOCOL.md` stays the frozen rule for the measurement itself. This file adds what comes before
it, how to hold the surroundings still, and how to get the data in without mix-ups.

**What the test can show:** whether the S11 that `openems_antenna_gate` predicts is the S11 a
real board has. **What it cannot show:** that the antenna radiates well. A dummy load has a good
S11 too. Efficiency, gain and pattern need another test.

| step | what | gate to pass |
|---|---|---|
| 1 | Get the equipment | the VNA covers 1.8-3.4 GHz and writes `.s1p` |
| 2 | Rehearse on a bought antenna | `intake.py rehearse` prints READY |
| 3 | Settle the laminate and freeze again | the dated decision is in `PREREGISTRATION.md`, `frozen.json` was written after it, and `analyze.py --check` prints `ok` |
| 4 | Order (`ORDER.md`) | the production file is unchanged |
| 5 | Inspect the boards | three good units of each design |
| 6 | Measure three sessions | `intake.py status` shows three complete sessions whose end check held |
| 7 | Analyse once | `RESULTS.md` is committed, whatever it says |

## 1. Equipment

The list is in `PROTOCOL.md`. Two points decide whether the rest is worth starting:

- **VNA.** It must sweep 1.8-3.4 GHz in steps of 5 MHz or less and export one-port Touchstone.
  Borrowing a lab instrument is best. A NanoVNA-H or -H4 is not good enough at these frequencies.
  A 6 GHz hobby instrument may be; step 2 decides that, not its data sheet.
- **A known 2.4 GHz antenna for step 2:** an evaluation board with a published S11 curve. It has to
  take the same U.FL pigtail and ferrite sleeves as our boards, or the rehearsal tests another
  bench. So buy one with a U.FL connector, or one with SMA plus an SMA to U.FL-receptacle adapter.

## 2. Rehearsal: is the bench good enough?

Nobody can say in advance whether a room is "controlled". So change the surroundings on purpose
and measure how much the antenna notices. Use the bought antenna, not ours.

Set up as below under "Holding the surroundings still". Save these eight sweeps in one folder,
all with the VNA settings of `PROTOCOL.md`:

| file | what |
|---|---|
| `R1.s1p` `R2.s1p` `R3.s1p` | three repeats; calibrate and reconnect before each |
| `END.s1p` | one hour after `R3`, nothing touched; take it before the four below |
| `HOLD.s1p` | hand on the cable, behind the ferrite sleeves |
| `PERSON.s1p` | a person 1 m away instead of 3 m |
| `RADIO.s1p` | Wi-Fi and phones on instead of off |
| `MOVE.s1p` | the whole fixture moved 0.5 m and turned 90 degrees; last, because it disturbs the cable |

    python intake.py rehearse FOLDER

**READY** means that no condition moved the dip by more than 0.5 % or changed |S11| in
2.400-2.4835 GHz by more than 0.05. The limits are chosen, not derived: 0.5 % is a sixth of the
3 % the experiment allows, and 0.05 is about 1.3 to 1.5 dB near the -10 dB bar. Board B is
predicted only 1.0 dB from the bar, so a READY bench can still misjudge B. READY also says nothing
about our calibration board or the correction made from it; the end check of each session does.

Compare the dip with the antenna's data sheet as well. The pigtail is inside this reading and a real
board can differ from its curve, so a small difference is a note; a large one needs an explanation.

| what moved it | likely cause | try |
|---|---|---|
| `R2`, `R3` | calibration, or a loose joint | torque wrench, longer warm-up, new pigtail |
| `HOLD` | the cable is part of the antenna | both sleeves touching, the first 5 mm off the board edge; else a longer pigtail with more sleeves |
| `MOVE`, `PERSON` | reflections from things nearby | more clear space, another room |
| `RADIO` | another transmitter in the band | radios off, a lower IF bandwidth, averaging |
| `END` | drift | longer warm-up, constant temperature |

If the bench only gets READY with something `PROTOCOL.md` does not allow, such as a third sleeve,
change `PROTOCOL.md` in the step 3 freeze.

Change one thing, then rehearse again with all eight sweeps. Keep the failed folders. If the bench
never gets READY, stop here or use a lab with an anechoic chamber. The boards have cost nothing yet.

## 3. The laminate: the information that goes into the simulation

The predictions are only as good as the board data typed in. One question is open and must be
settled **before ordering**, in writing, with a dated note in `PREREGISTRATION.md` and a new freeze:

- The files declare the demo's laminate (er 4.4, 0.8 mm). The fab states er 4.5 and about 0.73 mm
  for its 0.8 mm board. With the fab's numbers the gate refuses board B instead of passing it.
- Look up the fab's numbers again on the day; they may have changed. Save the page as a PDF.
- If they are still er 4.5 and 0.73 mm, both predictions are already solved (`as_ordered` is the
  second one). Decide which is the main one, change that in the scripts and freeze. If they have
  changed, the gate has to be solved again: the values are constants in `run_gate.py` and
  `build_boards.py`. Changed board files also need `make_fab.py`.
- Read er, thickness, copper and mask back from the values the solver used and from the `(stackup`
  block in a **copy** of each `boards/*.kicad_pcb`, against the PDF. Best is a second person.

Make one more change to `PROTOCOL.md` in the same freeze: allow a file known to be of the wrong board
in `measurements/set_aside/` (see step 6). Today it allows only files that cannot be read.

After the boards arrive, measure their thickness and write it down. **It does not change the
prediction**, however tempting: fitting the laminate to the measurement would make the test prove
nothing.

## 4 and 5. Order and inspect

Follow `ORDER.md`, then "Before any RF" in `PROTOCOL.md`. The design is
printed on each board (`A tuned`, `B mid`, `C untuned`); write only the number in the UNIT box, and
say the printed letter with it, for example A-02.

## Holding the surroundings still

A normal room can be enough if nothing changes and nothing is close; the rehearsal decides. Look after,
in order of importance:

1. **The cable.** On a board this small, current on the cable's outside makes the cable part of
   the antenna. Sleeves on, same shape every time, taped down.
2. **Anything within 300 mm:** hands, tools, the VNA, a metal bench, clutter on the table. Build
   the fixture from foam, tape and cardboard; no screws.
3. **The same place every time.** Draw round the board, the sleeves and the cable on the foam, and
   mark the foam's place on the table. Photograph it from above and from the side, and compare
   with the photo at the start of each session. Keep addresses and faces out of the photo.
4. **Radios.** Wi-Fi and Bluetooth use the same band. Turn the router off or work far from it;
   phones in flight mode in another room; no microwave oven running.
5. **People.** One operator, standing on the same mark at least 1 m away while a sweep runs.
6. **Temperature.** Warm the VNA up for 30 minutes. Keep the room within about 2 C during a
   session; no sun or fan on the bench.

The `CHK` files at the end of each session tell the analysis whether the session drifted. That
check sees the VNA and the cable, not the room: only the rehearsal and the three sessions see that.

## 6. Getting the data in without mix-ups

Never rename a file by hand. Set the VNA software to export into one empty folder, the inbox, and run

    python intake.py session 1 --inbox EXPORTS

For each connection it says which board to plug in, has you type the serial **read off the
board**, takes the one new file from the inbox and stores it under the protocol's name.

| mistake | what happens |
|---|---|
| another board is plugged in | caught only if you read the serial off the board; the tool cannot see it |
| no file, or two files, exported | nothing is stored; export again |
| the VNA exported the previous sweep, or stopped halfway through the new one | refused |
| span, points or settings changed in mid-session | a different frequency list is refused; IF bandwidth and power are not in the file, so check them yourself |
| wrong calibration socket | refused if the reflection cannot be that standard; OPEN and SHORT swapped with each other are only noticed at the end of the session |
| a radio or a loose joint puts a spike in the trace | stored, with a warning in the log |
| VNA not warm, radios on, fixture off its marks, pigtail used before | the session does not start |
| only the program stopped, nothing was touched | run the same command within 30 minutes; it goes on at the next step |
| any other interruption | the session is lost: keep its files, start the next number with a new pigtail |
| the VNA or cable drifted | the session says at its end that its check failed, and nothing about the antennas; measure one more session |

It writes `measurements/log/S1.csv` (time, file, the instrument's own file name, SHA-256, serial
typed, notes) and `S1.json` (instrument, room and temperature). The exports in the inbox are only
copied, so keep them as the second record and back both up after each session.

**Rules for whoever measures**

- Do not look up the predictions first, and do not discuss traces between sessions. The tool shows
  no resonance and no pass or fail. The VNA's screen does, so if it can be turned away, do.
- Type `r` and a reason only for a joint that is visibly bad, never for a surprising trace. One
  reconnection is allowed; both files are kept.
- If a stored file turns out to be the wrong board, never rename or delete it. **Before any analysis**
  write it in a note, move that one file to `measurements/set_aside/`, and measure a new session with
  the next number and a new pigtail. If the file stays, the analysis uses it.
- Best is one person who connects and another who reads the serial aloud and types it.

## 7. Analyse

    python intake.py status
    python analyze.py measurements/

Run it once, on the complete set. Someone who did not measure should check the log against the
file list. Commit `measurements/` with its log and `RESULTS.md`, failures included. Read the log
for anything private before committing; this repository is public.

## Known weak points

- `intake.py` was tested on simulated exports only, not on a real VNA. When the boards are there,
  practise a few steps first, in another folder, with a made-up `units.csv` and the spare boards:
  `python intake.py --data practice session 1 --inbox EXPORTS`. Never give that folder to `analyze.py`.
- No tool here can tell board A from board B. The name printed on the board and the number written on
  it are the only link.
- Whoever measures can see which design a board is and what the VNA draws, so the test is not blind.
  Fixed order, one connection and logged rejects limit the harm; they do not remove it.
- The rehearsal antenna is not our antenna. It has another ground plane, so its reaction to the
  cable may be milder. The touch test on A-01 checks our own board.

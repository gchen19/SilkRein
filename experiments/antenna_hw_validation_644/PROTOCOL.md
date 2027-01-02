# Measurement protocol (#644)

Follow it in order. The rules for reading the data are in `PREREGISTRATION.md`; nothing
here is decided after a trace has been seen. Do not open the files in `boards/` in KiCad:
it may rewrite the project file, and the analysis then refuses to run. Open a copy.

## Equipment

- A one-port VNA that sweeps to at least 3.4 GHz (3.6 GHz preferred), warmed up 30 minutes.
- Its SMA open/short/load kit and an SMA torque wrench (the torque of the connector maker).
- Three new U.FL-plug to SMA pigtails, about 100 mm, one per session, and a fourth for the
  DC checks and practice. A U.FL connector is rated for 30 matings; a session uses 14 or 15.
- Two Fair-Rite 2661540002 ferrite sleeves (6.35 mm bore, so they slide over the U.FL plug).
- A U.FL extraction tool, a multimeter, calipers, and a block of low-density foam about
  100 mm high.

## Before any RF

1. Mark serial numbers `01`, `02`, ... in the UNIT box of every antenna board, in the order the
   boards leave the bag. Mark one calibration board `CAL-01`. All sessions use that one.
2. Look at every board under magnification: solder joints, scratches, copper that is not on the
   render.
3. With the fourth pigtail, measure centre to shield. An inverted F is a DC short: more than
   1 ohm is a bad joint. On the LOAD structure expect 49-51 ohm; outside that, use another
   calibration board.
4. Write `measurements/units.csv`, one row per antenna board you received:

       unit,visual_ok,dc_ohm,note
       A-01,yes,0.2,

5. Measure and note, for the record only: thickness of each antenna board (it includes copper
   and mask), and the arm width where it can be seen.

The first three good serials of each design are the primary units. Spares may be measured too;
if one is, keep every file of it.

## Fixture

- Stand the board on the foam, flat, components up, antenna edge overhanging the foam by at
  least 10 mm. Keep metal, hands and the VNA at least 300 mm from it. No metal bench under
  the foam within 100 mm.
- Lead the pigtail straight away from the antenna, over the ground plane and off the board's
  far edge. Slide both ferrite sleeves on the pigtail, touching, the first one 5-10 mm off
  that edge. Tape the cable down so its shape is the same for every board.
- Mark the position of board, sleeves and cable on the foam. Do not move the VNA cable during
  a session.

## VNA settings

1.300-3.600 GHz in 2 MHz steps (1151 points; in segments if the VNA has fewer points per
sweep). The analysis needs 1.8-3.4 GHz and no step above 5 MHz. IF bandwidth 1 kHz or
less, power 0 to -10 dBm, no smoothing, no time gating, no port extension, 50 ohm. Save as
one-port Touchstone (`.s1p`), real/imaginary if there is a choice.

The same settings and frequency points for every file of a session.

## A session

Three sessions, each on its own pigtail, best on different days. Session `n`:

1. Calibrate the VNA open/short/load at the SMA end of its test cable. Fit the pigtail and the
   sleeves; torque the SMA joint and leave it alone until the session ends.
2. Connect the pigtail to `CAL-01`, one structure at a time, and save
   `Sn_CAL-OPEN.s1p` (J1), `Sn_CAL-SHORT.s1p` (J2), `Sn_CAL-LOAD.s1p` (J3) and
   `Sn_CAL-THRU.s1p` (J4, nothing on J5; kept for the record, the verdict does not use it).
3. Connect each unit once, in this order, and save `Sn_<unit>.s1p`, for example `S1_A-02.s1p`:

   | session | order |
   |---|---|
   | S1 | A-02 C-03 A-03 C-01 B-02 A-01 B-01 B-03 C-02 |
   | S2 | C-01 C-02 A-02 B-03 C-03 B-02 A-03 A-01 B-01 |
   | S3 | C-01 A-01 B-01 C-02 C-03 B-02 A-02 A-03 B-03 |

   If a spare replaced a bad unit, it takes that unit's place in the order.
4. Connect `CAL-01` again: `Sn_CHK-OPEN.s1p` and `Sn_CHK-LOAD.s1p`. The script uses these to
   decide whether the session held still.

Wait until the trace is steady before saving. Do not re-measure because of what the trace
looks like. The one exception is a connection that is visibly bad before you save the final
file: the plug is not flat, or the trace jumps while nothing is touched. Then save what you
have as `Sn_<unit>_reject1.s1p`, reconnect once, and save the normal file.

**Touch test**, session 1 only, on A-01 right after its normal file: hold the cable with a
hand between the sleeves and the VNA, and save `S1_A-01_touch.s1p`. If the dip moves by
more than 0.5 %, the sleeves are not doing their job. Report it; change nothing.

If a session fails its check or is interrupted, keep its files and measure a whole new
session with the next number and a new pigtail.

A file the script cannot read may be exported again from the instrument. If that is not possible,
move it to `measurements/set_aside/`; the report lists what is there.

## Analysis

    python analyze.py measurements/

It checks the frozen files, writes `RESULTS.md`, and prints SUPPORTED, NOT SUPPORTED or
INCOMPLETE. Commit `measurements/` and `RESULTS.md` together, whatever the outcome.

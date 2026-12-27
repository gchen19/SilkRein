# One printed antenna for 2.4 and 5 GHz (#924)

`synthesize_dual_band_antenna` draws and tunes it; `openems_antenna_gate(also_bands=…)`
grades both bands from one solve. The brief: a 30 x 50 mm board, 1.0 mm FR4 (εr 4.5,
tan δ 0.02), 8 mm of it for the antenna, ground on the rest of B.Cu. Bars: -10 dB across
2.400-2.4835 GHz, -6 dB across 5.150-5.850 GHz.

## The shape

An inverted-F (short, feed, long arm) and a second strip on the other side of the feed: an
L, its foot joined to ground by two vias, its open end under the long arm. The long arm is
a quarter wave at 2.4 GHz. The side-arm is fed only through the gap to the feed's upright
and resonates at 5.5 GHz.

## What each length does

One length moved at a time from a hand-drawn shape (arm 20.8, tap 4.0, side-arm 5.0 long,
gap 0.7, 1.6 wide; mm), EMerge, "fast" mesh. Worst |S11| in each band, dB, and the
frequency of its dip, GHz.

| changed, mm | 2.4 GHz worst | dip | 5 GHz worst | dip | dip depth |
|---|---|---|---|---|---|
| nothing | -16.1 | 2.546 | -5.4 | 5.515 | -8.9 |
| side-arm length +0.4 | -16.3 | 2.546 | -4.6 | 5.335 | -10.8 |
| side-arm length -0.4 | -16.0 | 2.546 | -3.8 | 5.691 | -7.5 |
| gap +0.4 | -18.4 | 2.497 | -4.4 | 5.374 | -14.2 |
| side-arm height +0.5 | -16.8 | 2.541 | -3.6 | 5.169 | -9.3 |
| side-arm width -0.6 | -15.1 | 2.546 | -4.9 | 5.476 | -7.9 |
| long arm +0.8 | -18.1 | 2.390 | -5.0 | 5.500 | -7.8 |
| tap +0.6 | -11.7 | 2.634 | -5.2 | 5.539 | -9.1 |
| tap -0.6 | -17.1 | 2.380 | -5.4 | 5.505 | -8.7 |

The side-arm's length places the 5 GHz band, its gap and width make it deep, and both of
those slide it as well. That is why the tuner learns one length at a time and then moves
all of them together.

**The foot always has two vias.** With as many as fit, a third appeared at 2.2 mm of width
and the 5 GHz resonance jumped by 110 MHz (5.471 to 5.584 GHz for 0.04 mm of width and
0.03 mm of length; the same on a finer mesh). No fit through the shapes on one side
predicts the other.

## The vias, and the two solvers

The first tuned board met both bars in EMerge and was refused by the gate, by 0.04 dB; one
on 1.6 mm laminate was refused by 2.1 dB. The gate read the 5 GHz resonance 4 % and 7 %
low, and 2.4 GHz where EMerge did. It was not the cell or either solver's copper mesh. On a
22 x 29 mm board of 1.6 mm FR4:

| solver | vias | 5 GHz dip |
|---|---|---|
| EMerge, 31k and 62k tetrahedra | full size | 5.679, 5.706 |
| gate, 0.5 and 0.3 mm cell | one mesh edge each | **5.203, 5.260** |
| EMerge | thinned to 0.05 mm radius on purpose | 5.376 |
| gate, 0.5 mm cell | four more mesh lines through each | 5.627 |
| gate, 0.5 mm cell | barrel drawn 3 % larger, same mesh | 5.656 |

The mesher puts lines on a barrel's faces, and the engine keeps only the edges strictly
inside the round barrel: the one on its axis. That is a wire about 0.04 mm in radius where
the board has 0.175 mm, and the side-arm's whole current returns through two of them. The
gate now draws such a via 10 % larger, which puts its face lines inside (#945). It leaves
alone a barrel that several lines already cross, and one whose pad is under 1.25 x its
radius; a via still one line wide is named in the gate's `warnings` and at the fab check.

**The same boards, before and after** (worst |S11| in dB, dip in GHz, the gate at its
0.3 mm cell):

| board | | 2.4 GHz | dip | 5 GHz | dip |
|---|---|---|---|---|---|
| 30 x 50, 1.0 mm, arm 18.05 | EMerge | -14.4 | 2.527 | -7.5 | 5.540 |
| | gate before | -12.6 | 2.561 | **-5.96** | 5.308 |
| | gate now | -12.0 | 2.574 | -7.8 | 5.619 |

**A single-band inverted-F hardly moves.** The two committed boards (`openems_2442`,
`openems_2759`) at a 0.5 mm cell, worst |S11| in band and dip:

| board | one edge per via | now |
|---|---|---|
| 2.44 GHz | -14.4 dB, 2.483 GHz | -13.9 dB, 2.486 GHz |
| 5.5 GHz | -11.9 dB, 5.606 GHz | -11.8 dB, 5.599 GHz |

At the gate's own 0.3 mm cell the first reads -13.6 dB and 2.486 GHz now.

## The tuned boards

Drawn and tuned by the tool from nothing but the board's size and laminate, then gated:

| board | solves | | 2.4 GHz | dip | 5 GHz | dip |
|---|---|---|---|---|---|---|
| 40 x 70 mm, 1.6 mm, 9 mm deep | 2 | EMerge | -16.9 | 2.424 | -8.1 | 5.501 |
| | | **gate: PASS** | **-18.0** | 2.432 | **-8.1** | 5.512 |
| 30 x 50 mm, 1.0 mm, 8 mm deep | 8 | EMerge | -14.9 | 2.498 | -7.7 | 5.540 |
| | | **gate: PASS** | **-14.9** | 2.520 | **-8.5** | 5.609 |

A solve took 3 to 4.5 min, the gate 48 and 19 min (the machine was shared).

The second board's shape, mm: arm 17.587, height 6.5, tap 1.621, trace 1.0; side-arm 3.709
long, 3.0 high, 3.512 wide, gap 0.695. It is the tuner's start for every board, scaled to
its bands, depth and laminate, so this brief should now take one solve. KiCad's DRC with the
`jlcpcb_2layer` project finds nothing on either board.

**What a shift does**, the gate's worst |S11| in dB with the whole antenna moved in
frequency:

| | -2 % | -1 % | 0 | +1 % | +2 % |
|---|---|---|---|---|---|
| 40 x 70, 2.4 GHz | -13.5 | -15.5 | -17.9 | -16.9 | -14.6 |
| 40 x 70, 5 GHz | -6.1 | -7.0 | -8.1 | -7.8 | -7.3 |
| 30 x 50, 2.4 GHz | -19.2 | -16.7 | -14.8 | -13.3 | -12.1 |
| 30 x 50, 5 GHz | -8.5 | -9.1 | -8.5 | -7.9 | -7.5 |

The boards are bare copper; a solder mask lowers a trace antenna by 1 to 2 % and uses
part of that room. Declare the fab's mask (`substrate={"coverlay": …}`) and let the gate grade it:
the quick solver has no mask. Radiation efficiency, EMerge with perfect copper: 0.88 to 0.91 at
2.4 GHz, 0.84 at 5.5 GHz.

**One solve for both bands against one for 5 GHz alone**, on an earlier board and before
the vias were widened: resonance 5.408 GHz in both, worst |S11| -7.19 dB against -7.74 dB.
The shared sweep holds the laminate's loss right midway between the bands (0.67 x tan δ at
5.5 GHz), and less loss reads shallower.

No board has been built or measured.

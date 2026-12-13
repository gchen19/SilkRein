#!/bin/bash
# SR-2540 / SR-2541 / SR-2544 — re-judge recorded PCB pairs under the panel-stack stimulus.
# usage: judge_pipeline.sh <stage: render|compose|judge SET...|report>      (W=<scratch dir>, default ~/tmp/judge_2541)
# Re-renders the COMMITTED arm boards (runs*/); routes nothing. This is the PCB half of a round
# pipeline as it must look from now on: evaluate.py / pcb_stimulus.py writes _eval/pcb_stack.png, the
# render stage copies THAT (rounds 5-7 copied _eval/pcb.png), compose_pairs.py refuses anything else.
set -u
E=$(cd "$(dirname "$0")/../.." && pwd); H=$E/harness; R=$(cd "$E/../.." && pwd)
W=${W:-$HOME/tmp/judge_2541}; PY=$R/kicad_mcp/.venv/bin/python; export PYTHONPATH=$R/kicad_mcp
KEY=${KEY:-$HOME/.secrets/anthropic_key}; MAXUSD=${MAXUSD:-6}
STD=j1=claude-opus-5-5,j2_mirrored=claude-sonnet-5-5,j3=claude-fable-5-1
MIR=j1_mirrored=claude-opus-5-5,j2=claude-sonnet-5-5,j3_mirrored=claude-fable-5-1
stage=$1; shift
if [ $stage = render ]; then
  E=$E H=$H W=$W $PY - <<'PYEOF'
import json, os, shutil, subprocess, sys
from pathlib import Path
E, H, W = (Path(os.environ[k]) for k in "EHW")
CIRCUITS, CALLERS = ("rp2040_min", "afe4ch", "daq_node"), ("fable", "opus", "sonnet")


def arm_dir(circuit, arm, caller):
    """The committed project of one graded arm (judging/r7/README.md, judging/r6/README.md)."""
    if arm == "A":      # daq_node's A is one Fable build shared by every caller
        if circuit == "daq_node":
            return E / "runs_r3" / circuit / "A"
        return E / "runs" / circuit / "A" if caller == "fable" else E / "runs_r3" / circuit / f"A_{caller}"
    return E / {"E7": "runs_r7", "E6": "runs_r6", "E5": "runs_r5"}[arm] / circuit / f"E_{caller}"


def stack(circuit, arm, caller):
    """Render the arm's board once; the path of its pcb_stack.png."""
    src = arm_dir(circuit, arm, caller)
    ev = W / "arms" / src.relative_to(E)
    if not (ev / "pcb_stack.png").exists():
        ev.mkdir(parents=True, exist_ok=True)
        board = ev / f"{circuit}.kicad_pcb"          # a copy: nothing is written next to a committed arm
        shutil.copy(src / board.name, board)
        if (src / f"{circuit}.kicad_pro").exists():
            shutil.copy(src / f"{circuit}.kicad_pro", ev)
        r = subprocess.run([sys.executable, str(H / "pcb_stimulus.py"), str(board), str(ev)],
                           capture_output=True, text=True)
        print(f"{circuit} {arm}_{caller}: exit {r.returncode} {r.stdout.strip()[:230]}{r.stderr.strip()[-300:]}", flush=True)
        if r.returncode:
            sys.exit(1)
    return ev / "pcb_stack.png"


def put(dst, src):
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(src, dst)


png = W / "png"
shutil.rmtree(png, ignore_errors=True)
for c in CIRCUITS:
    for who in CALLERS:
        for arm in ("A", "E6", "E7"):                                  # (a) round 7: A vs E7, E6 vs E7
            put(png / f"r7_{arm}" / f"{c}__{who}.png", stack(c, arm, who))
    for arm in ("A", "E7"):                                            # (b) cross-caller: one arm, two callers
        for a, b in (("fable", "opus"), ("fable", "sonnet"), ("opus", "sonnet")):
            if not (arm == "A" and c == "daq_node"):                   #     (the shared A build is not a pair)
                put(png / "xc_x" / f"{c}__{arm}~{a}~{b}.png", stack(c, arm, a))
                put(png / "xc_y" / f"{c}__{arm}~{a}~{b}.png", stack(c, arm, b))
# (c) round 6, the board with 8 decaps on B.Cu under U1 (SR-2544): Fable's daq_node E6 vs A and vs E5
for other in ("A", "E5"):
    put(png / "r6_E6_fable" / f"daq_node__{other}_fable.png", stack("daq_node", "E6", "fable"))
    put(png / "r6_ref" / f"daq_node__{other}_fable.png", stack("daq_node", other, "fable"))
print("stacks ->", png)
PYEOF
elif [ $stage = compose ]; then
  rm -rf $W/pairs; mkdir -p $W/pairs; C="$PY $H/compose_pairs.py"
  # (a) the round-7 seeds and arm names: the sealed keys come out identical to judging/r7/pairs/*/key.json
  $C $W/pairs/r7_primary_pcb   --modality pcb --controls 4 --seed 2379 A=$W/png/r7_A   E7=$W/png/r7_E7 || exit 1
  $C $W/pairs/r7_secondary_pcb --modality pcb --controls 4 --seed 2381 E6=$W/png/r7_E6 E7=$W/png/r7_E7 || exit 1
  # (c) two real pairs; --controls-both-arms gives the batch its four identical controls
  $C $W/pairs/r6_daq_fable --modality pcb --controls 4 --controls-both-arms --seed 2544 E6_fable=$W/png/r6_E6_fable ref=$W/png/r6_ref || exit 1
  # (b) the 15 cross-caller pairs as ONE batch with its four controls (six sets of 2-3 pairs would
  #     need 24 controls). Fixture <circuit>__<arm>~<caller x>~<caller y>; arms x / y.
  $C $W/pairs/xcaller_pcb --modality pcb --controls 4 --seed 2551 x=$W/png/xc_x y=$W/png/xc_y || exit 1
elif [ $stage = judge ]; then
  for root in "$@"; do for b in $W/pairs/$root/batch*; do bn=$(basename $b)
    $PY $H/judge_api.py $b --out $W/ballots/$root/std/$bn --judges $STD --effort high --max-usd $MAXUSD --key-file $KEY ${EXTRA:-}; echo "exit=$? $root std"
    $PY $H/judge_api.py $b --out $W/ballots/$root/mir/$bn --judges $MIR --effort high --max-usd $MAXUSD --key-file $KEY ${EXTRA:-}; echo "exit=$? $root mir"
  done; done
elif [ $stage = report ]; then
  J=$E/judging; X=$J/xcaller_1852; N=${N:-$W}      # N=$J/stimulus_2541 reports from the committed ballots
  for root in $(ls $N/ballots); do echo "=== $root"; $PY $H/judge_report.py $N/pairs/$root --runs $N/ballots/$root/std $N/ballots/$root/mir; echo "judge_report exit=$?"; done
  echo; echo "=== old stimulus (composite only) vs new (panel stack)"
  old() { echo "$1:$2/std+$2/mir:$3"; }
  $PY $H/compare_stimulus.py \
    --old $(old $J/r7/pairs/primary_pcb $J/r7/ballots/primary_pcb arm_tag) $(old $J/r7/pairs/secondary_pcb $J/r7/ballots/secondary_pcb arm_tag) \
          $(old $J/r6/pairs/primary_pcb $J/r6/ballots/primary_pcb arm_tag) $(old $J/r6/pairs/secondary_pcb $J/r6/ballots/secondary_pcb arm_tag) \
          $(for arm in E7 A; do for pr in fable_vs_opus fable_vs_sonnet opus_vs_sonnet; do old $X/pairs/pcb_${arm}_$pr $X/ballots/pcb_${arm}_$pr set=$arm; done; done) \
    --new $(for root in $(ls $N/ballots); do f=arm_tag; case $root in r6_*) f=ref_tag;; xcaller_*) f=xy;; esac; old $N/pairs/$root $N/ballots/$root $f; done)
  # Reported only — the recorded round-7 gate stands. Needs the graded arm copies arms_r7.json points at.
  echo; echo "=== harness/analyze_r7.py with the PCB roots swapped for the re-judged ones (schematic roots as recorded)"
  r7() { echo "$J/r7/pairs/$1:$J/r7/ballots/$1/std+$J/r7/ballots/$1/mir"; }; new() { echo "$N/pairs/$1:$N/ballots/$1/std+$N/ballots/$1/mir"; }
  $PY $H/analyze_r7.py $J/r7/arms_r7.json $J/r7/forfeits.json $(r7 primary_sch) $(new r7_primary_pcb) $(r7 secondary_sch) $(new r7_secondary_pcb) \
    || echo "(analyze_r7.py needs the graded arm copies listed in judging/r7/arms_r7.json)"
fi

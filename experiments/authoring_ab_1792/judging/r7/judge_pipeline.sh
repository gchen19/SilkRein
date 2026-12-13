#!/bin/bash
# Round-7 judging per PREREGISTRATION_R7.md. usage: judge_pipeline.sh <stage: render|compose|judge|judge_oldprompt|report>
set -u
S=/home/user/tmp
J=$S/judge_r7; WT=/home/user/SilkRoute; E=$WT/experiments/authoring_ab_1792; H=$E/harness
PY=/home/user/SilkRoute/kicad_mcp/.venv/bin/python; export PYTHONPATH=$WT/kicad_mcp
STD=j1=claude-opus-5-5,j2_mirrored=claude-sonnet-5-5,j3=claude-fable-5-1
MIR=j1_mirrored=claude-opus-5-5,j2=claude-sonnet-5-5,j3_mirrored=claude-fable-5-1
stage=$1
if [ $stage = render ]; then
  # schematic: render_sheets (>=1400 px); pcb: evaluate.py's _eval/pcb.png. Fixture name = <circuit>__<caller>.
  for arm in A E6 E7; do mkdir -p $J/png/sch_$arm $J/png/pcb_$arm; done
  $PY - <<'PYEOF'
import json, shutil, subprocess, os
from pathlib import Path
J=os.environ.get('J') or '/home/user/tmp/judge_r7'
arms=json.load(open(f'{J}/arms_r7.json'))
H='/home/user/SilkRoute/experiments/authoring_ab_1792/harness'
for circuit, d in arms.items():
    for k, path in d.items():
        arm, caller = k.split('_',1)
        fx=f'{circuit}__{caller}'
        sch=Path(path, f'{circuit}.kicad_sch'); pcb=Path(path,'_eval','pcb.png')
        if sch.exists():
            # hierarchical projects: render_sheets copies ONE file; use evaluate's pages instead when sub-sheets exist
            subs=[p for p in Path(path).glob('*.kicad_sch') if p.name!=f'{circuit}.kicad_sch']
            out=Path(J,'png',f'sch_{arm}',f'{fx}.png')
            if subs:
                pages=sorted(Path(path,'_eval').glob('sch_p*.png'))
                from PIL import Image
                ims=[Image.open(p).convert('RGB') for p in pages]
                w=max(i.width for i in ims); im=Image.new('RGB',(w,sum(i.height for i in ims)+20*(len(ims)-1)),'white'); y=0
                for i in ims: im.paste(i,(0,y)); y+=i.height+20
                im.save(out); print(fx, arm, 'hierarchical: evaluate pages', im.size)
            else:
                tmp=Path(J,'png','tmp'); tmp.mkdir(exist_ok=True)
                r=subprocess.run(['/home/user/SilkRoute/kicad_mcp/.venv/bin/python', f'{H}/render_sheets.py', str(tmp), str(sch)], capture_output=True, text=True)
                shutil.move(str(tmp/f'{circuit}.png'), str(out)); print(fx, arm, r.stdout.strip().splitlines()[0] if r.stdout else r.stderr[-200:])
        if pcb.exists():
            shutil.copy(pcb, Path(J,'png',f'pcb_{arm}',f'{fx}.png'))
PYEOF
elif [ $stage = compose ]; then
  rm -rf $J/pairs; mkdir -p $J/pairs
  $PY $H/compose_pairs.py $J/pairs/primary_sch   --modality schematic --controls 4 --seed 2378 A=$J/png/sch_A  E7=$J/png/sch_E7
  $PY $H/compose_pairs.py $J/pairs/primary_pcb   --modality pcb       --controls 4 --seed 2379 A=$J/png/pcb_A  E7=$J/png/pcb_E7
  $PY $H/compose_pairs.py $J/pairs/secondary_sch --modality schematic --controls 4 --seed 2380 E6=$J/png/sch_E6 E7=$J/png/sch_E7
  $PY $H/compose_pairs.py $J/pairs/secondary_pcb --modality pcb       --controls 4 --seed 2381 E6=$J/png/pcb_E6 E7=$J/png/pcb_E7
elif [ $stage = judge ]; then
  for root in primary_sch primary_pcb secondary_sch secondary_pcb; do for b in $J/pairs/$root/batch*; do bn=$(basename $b)
    $PY $H/judge_api.py $b --out $J/ballots/$root/std/$bn --judges $STD --effort high --max-usd 6 --key-file ~/.secrets/anthropic_key
    $PY $H/judge_api.py $b --out $J/ballots/$root/mir/$bn --judges $MIR --effort high --max-usd 6 --key-file ~/.secrets/anthropic_key
  done; done
elif [ $stage = judge_oldprompt ]; then
  # continuity only (not the gate): primary_sch once more under the rounds 1-6 schematic prompt (sha256 dc8ddb5c834e...)
  O=$J/old_instrument; rm -rf $O; mkdir -p $O; cp -r $H $E/prompts $O/
  git -C $WT show 0ef4f617:experiments/authoring_ab_1792/prompts/judge_schematic.md > $O/prompts/judge_schematic.md
  sha256sum $O/prompts/judge_schematic.md | grep -q ^dc8ddb5c834e || { echo "old prompt sha mismatch"; exit 1; }
  for b in $J/pairs/primary_sch/batch*; do bn=$(basename $b)
    $PY $O/harness/judge_api.py $b --out $J/ballots/primary_sch_oldprompt/std/$bn --judges $STD --effort high --max-usd 6 --key-file ~/.secrets/anthropic_key
    $PY $O/harness/judge_api.py $b --out $J/ballots/primary_sch_oldprompt/mir/$bn --judges $MIR --effort high --max-usd 6 --key-file ~/.secrets/anthropic_key
  done
elif [ $stage = report ]; then
  for root in primary_sch primary_pcb secondary_sch secondary_pcb; do echo "=== $root"; $PY $H/judge_report.py $J/pairs/$root --head E7 --runs $J/ballots/$root/std $J/ballots/$root/mir; done
  [ -d $J/ballots/primary_sch_oldprompt ] && { echo "=== primary_sch under the OLD prompt (continuity, not the gate)"; $PY $H/judge_report.py $J/pairs/primary_sch --head E7 --runs $J/ballots/primary_sch_oldprompt/std $J/ballots/primary_sch_oldprompt/mir; }
  $PY $H/analyze_r7.py $J/arms_r7.json $J/forfeits.json $(for root in primary_sch primary_pcb secondary_sch secondary_pcb; do echo -n "$J/pairs/$root:$J/ballots/$root/std+$J/ballots/$root/mir "; done)
fi

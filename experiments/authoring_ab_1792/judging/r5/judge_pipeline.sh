#!/bin/bash
# Round-5 judging per PREREGISTRATION_R5.md amendment 1. usage: judge_pipeline.sh <stage: render|compose|judge|report>
set -u
S=/tmp/scratch
J=$S/r5_judging; WT=/home/user/SilkRoute; E=$WT/experiments/authoring_ab_1792; H=$E/harness
PY=/home/user/SilkRoute/kicad_mcp/.venv/bin/python; export PYTHONPATH=$WT/kicad_mcp
STD=j1=claude-opus-5-5,j2_mirrored=claude-sonnet-5-5,j3=claude-fable-5-1
MIR=j1_mirrored=claude-opus-5-5,j2=claude-sonnet-5-5,j3_mirrored=claude-fable-5-1
stage=$1
if [ $stage = render ]; then
  # schematic: render_sheets (>=1400 px); pcb: evaluate.py's _eval/pcb.png. Fixture name = <circuit>__<caller>.
  for arm in A E4 E5; do mkdir -p $J/png/sch_$arm $J/png/pcb_$arm; done
  $PY - <<'PYEOF'
import json, shutil, subprocess, os
from pathlib import Path
J=os.environ.get('J') or '/tmp/scratch'
arms=json.load(open(f'{J}/arms_r5.json'))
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
  $PY $H/compose_pairs.py $J/pairs/primary_sch   --modality schematic --controls 4 --seed 2005 A=$J/png/sch_A  E5=$J/png/sch_E5
  $PY $H/compose_pairs.py $J/pairs/primary_pcb   --modality pcb       --controls 4 --seed 2006 A=$J/png/pcb_A  E5=$J/png/pcb_E5
  $PY $H/compose_pairs.py $J/pairs/secondary_sch --modality schematic --controls 4 --seed 2007 E4=$J/png/sch_E4 E5=$J/png/sch_E5
  $PY $H/compose_pairs.py $J/pairs/secondary_pcb --modality pcb       --controls 4 --seed 2008 E4=$J/png/pcb_E4 E5=$J/png/pcb_E5
elif [ $stage = judge ]; then
  for root in primary_sch primary_pcb secondary_sch secondary_pcb; do for b in $J/pairs/$root/batch*; do bn=$(basename $b)
    $PY $H/judge_api.py $b --out $J/ballots/$root/std/$bn --judges $STD --effort high --max-usd 6 --key-file ~/.secrets/anthropic_key
    $PY $H/judge_api.py $b --out $J/ballots/$root/mir/$bn --judges $MIR --effort high --max-usd 6 --key-file ~/.secrets/anthropic_key
  done; done
elif [ $stage = report ]; then
  for root in primary_sch primary_pcb secondary_sch secondary_pcb; do echo "=== $root"; $PY $H/judge_report.py $J/pairs/$root --head E5 --runs $J/ballots/$root/std $J/ballots/$root/mir; done
  $PY $H/analyze_r5.py $J/arms_r5.json $J/forfeits.json $(for root in primary_sch primary_pcb secondary_sch secondary_pcb; do echo -n "$J/pairs/$root:$J/ballots/$root/std+$J/ballots/$root/mir "; done)
fi

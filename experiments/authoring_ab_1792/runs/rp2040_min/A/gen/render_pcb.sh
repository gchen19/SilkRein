#!/bin/bash
# usage: render_pcb.sh <pcb> <outprefix> [width]
cd "$(dirname "$0")/.."
pcb=$1; out=$2; W=${3:-1800}
tmp=gen/out/rsvg; rm -rf $tmp; mkdir -p $tmp
ex() { kicad-cli pcb export svg --mode-single --page-size-mode 2 --exclude-drawing-sheet -l $1,Edge.Cuts -o $tmp/$2.svg $pcb >/dev/null 2>&1; rsvg-convert -w $W $tmp/$2.svg -o $tmp/$2.png; }
ex F.Cu fcu; ex B.Cu bcu; ex F.SilkS fsilk; ex F.Mask fmask
python3 - $tmp $out <<'PY'
import sys
from PIL import Image, ImageEnhance
tmp, out = sys.argv[1], sys.argv[2]
L = {k: Image.open('%s/%s.png' % (tmp, k)).convert('RGBA') for k in ('fcu', 'bcu', 'fsilk')}
bg = Image.new('RGBA', L['fcu'].size, (16, 16, 16, 255))
def over(base, im, alpha=1.0):
    if alpha < 1.0:
        a = im.split()[3].point(lambda v: int(v * alpha))
        im = im.copy(); im.putalpha(a)
    return Image.alpha_composite(base, im)
top = over(over(over(bg, L['bcu'], 0.45), L['fcu']), L['fsilk'])
top.convert('RGB').save(out + '.png')
over(over(bg, L['fcu']), L['fsilk']).convert('RGB').save(out + '_F.png')
over(bg, L['bcu']).convert('RGB').save(out + '_B.png')
PY
echo done

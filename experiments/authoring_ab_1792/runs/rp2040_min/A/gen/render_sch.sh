#!/bin/bash
# render schematic to png
cd "$(dirname "$0")/.."
rm -rf gen/out/svg && mkdir -p gen/out/svg
kicad-cli sch export svg -o gen/out/svg rp2040_min.kicad_sch >/dev/null 2>&1
f=$(ls gen/out/svg/*.svg | head -1)
rsvg-convert -b white -w ${1:-4200} "$f" -o sch.png
echo sch.png

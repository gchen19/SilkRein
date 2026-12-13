cd /home/user/SilkRoute/experiments/authoring_ab_1792/runs_r6/rp2040_min/E_sonnet
export PYTHONPATH=/home/user/SilkRoute/kicad_mcp
PY=/home/user/SilkRoute/kicad_mcp/.venv/bin/python
$PY run.py spec_v5.json > build5.log 2>&1
cp rp2040_min.kicad_pcb unrouted_v5.kicad_pcb
$PY /home/user/SilkRoute/experiments/authoring_ab_1792/harness/route_serial.py unrouted_v5.kicad_pcb routed_v5.kicad_pcb best > route5.log 2>&1
date -Iseconds > t_p5_end

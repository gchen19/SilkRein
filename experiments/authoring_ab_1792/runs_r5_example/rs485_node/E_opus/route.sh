#!/bin/bash
# Route through the box-wide serialized wrapper. The JDK path is exported INSIDE the script (never inline on a
# command line). usage: route.sh [in.kicad_pcb] [out.kicad_pcb]
cd "$(dirname "$0")"
export FREEROUTING_JAVA=/home/user/.local/opt/jdk25/bin/java
export PYTHONPATH=/home/user/SilkRoute/kicad_mcp
exec /home/user/SilkRoute/kicad_mcp/.venv/bin/python \
  /home/user/SilkRoute/experiments/authoring_ab_1792/harness/route_serial.py \
  "${1:-rs485_node_unrouted.kicad_pcb}" "${2:-rs485_node.kicad_pcb}" best

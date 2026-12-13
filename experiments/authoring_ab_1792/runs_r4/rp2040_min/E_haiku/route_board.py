#!/usr/bin/env python3
import subprocess
import sys
from pathlib import Path

# Route the board using the serialized Freerouting wrapper
input_pcb = 'rp2040_min.kicad_pcb'
output_pcb = 'rp2040_min_routed.kicad_pcb'

if not Path(input_pcb).exists():
    print(f"✗ Input PCB not found: {input_pcb}")
    sys.exit(1)

print(f"Routing {input_pcb}...")
print(f"  Input:  {input_pcb}")
print(f"  Output: {output_pcb}")

try:
    result = subprocess.run([
        'python',
        '/home/user/SilkRoute/experiments/authoring_ab_1792/harness/route_serial.py',
        input_pcb,
        output_pcb,
        'best'
    ], capture_output=True, text=True, timeout=300)
    
    print(f"\nRoute exit code: {result.returncode}")
    if result.stdout:
        print("STDOUT:")
        print(result.stdout[:1000])
    if result.stderr:
        print("STDERR:")
        print(result.stderr[:500])
    
    if Path(output_pcb).exists():
        size = Path(output_pcb).stat().st_size
        print(f"\n✓ Routed PCB created: {output_pcb} ({size} bytes)")
    else:
        print(f"\n✗ Routed PCB not created")
        sys.exit(1)

except Exception as e:
    print(f"✗ Routing failed: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)


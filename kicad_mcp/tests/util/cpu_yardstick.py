"""#1108 — how fast is this machine, now? A fixed piece of work to hold a build's CPU
seconds against.

An unchanged NE555 build takes 68 CPU s on one machine and 318 on another, so a limit in
seconds is either too tight for the slow one or blind on the fast one. This work slows
down with the build: over 81 builds on six hosted CPU types and one laptop (its fast and
its slow cores, idle and crowded) the build's CPU seconds spread 4.7x, and its CPU
seconds over the yardstick's 1.45x. Writing and parsing s-expression text was the best of
the three kinds of work tried: over the first 56 of those builds integer arithmetic and
segment geometry each spread 1.61x.

It fits a build that is mostly Python. The two small boards of the latency test are not
(kicad-cli is much of their time), and over the yardstick they spread more, not less.

Nothing of the product runs here: a slower product must not lengthen its own yardstick.
Changing the work, or the Python that runs it, changes the unit: measure the limits again.
"""
from __future__ import annotations

import json
import random
import re
import subprocess
import sys
import time

_ROUNDS = 12
_WIRES = 9000


def _work() -> int:
    r, n = random.Random(2), 0
    for _ in range(_ROUNDS):
        text = "\n".join(
            f"(wire (pts (xy {r.random() * 200:.2f} {r.random() * 200:.2f}) (xy {i} {i + 1}))"
            f' (uuid "{i:08x}"))' for i in range(_WIRES))
        n += len([tuple(map(float, m))
                  for m in re.findall(r"\(xy ([\d.]+) ([\d.]+)\)", text)])
        n += len(json.loads(json.dumps(text.split("\n"))))
    return n


def cpu_seconds() -> float:
    """CPU seconds of the yardstick (0.15 to 0.85), in a fresh interpreter: a test process
    with a full heap would spend some of its own on garbage collection."""
    done = subprocess.run([sys.executable, __file__], capture_output=True, text=True, check=True)
    return float(done.stdout)


if __name__ == "__main__":
    began = time.process_time()
    _work()
    print(time.process_time() - began)

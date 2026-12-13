"""emit_corpus.py <out_dir> <shard> <nshards> — pick + {} emits of every routine fixture with a recorded combo."""
import json
import sys
import time
import traceback
from pathlib import Path

from kicad_mcp.authoring.sch_gd.verification.golden import (
    GOLDEN_DIR,
    emit_fixed,
    list_fixtures,
)

OUT = Path(sys.argv[1])
shard, n = int(sys.argv[2]), int(sys.argv[3])
routine = set(list_fixtures())
names = sorted(p.name[: -len(".combo.json")] for p in GOLDEN_DIR.glob("*.combo.json"))
names = [x for x in names if x in routine][shard::n]
for fx in names:
    combo = json.loads((GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    for arm, c in (("pick", combo), ("empty", {})):
        p = OUT / fx / f"{arm}.kicad_sch"
        if p.exists():
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        t = time.time()
        try:
            txt = emit_fixed(fx, c)
            p.write_text(txt)
            print(f"OK {fx} {arm} {time.time()-t:.1f}s", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"ERR {fx} {arm} {type(e).__name__}: {e}", flush=True)
            traceback.print_exc()
print("SHARD_DONE", flush=True)

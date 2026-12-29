"""Download the boards of ``boards*.json`` at their pinned commits, into ``OUT_DIR/<id>/<id>.*``.

    python fetch.py OUT_DIR [ID ...]

Each file is checked against its sha256 and resaved in the installed KiCad's format, which the
board reader needs. The boards belong to their authors, under the licences the list names; none is
kept in this repository.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

RAW = "https://raw.githubusercontent.com"


def get(row: dict, path: str) -> bytes:
    with urllib.request.urlopen(f"{RAW}/{row['repo']}/{row['commit']}/{path}", timeout=60) as r:
        return r.read()


def fetch(row: dict, out: Path) -> None:
    folder = out / row["id"]
    folder.mkdir(parents=True, exist_ok=True)
    data = get(row, row["path"])
    if hashlib.sha256(data).hexdigest() != row["sha256"]:
        sys.exit(f"{row['id']}: the file is not the one that was measured")
    board = folder / f"{row['id']}.kicad_pcb"
    board.write_bytes(data)
    for ext in (".kicad_pro", ".kicad_dru"):
        try:
            board.with_suffix(ext).write_bytes(
                get(row, row["path"].removesuffix(".kicad_pcb") + ext)
            )
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
    subprocess.run(["kicad-cli", "pcb", "upgrade", str(board)], check=True, capture_output=True)


if __name__ == "__main__":
    wanted = sys.argv[2:]
    lists = sorted(Path(__file__).parent.glob("boards*.json"))
    for row in (r for path in lists for r in json.loads(path.read_text())):
        if (wanted and row["id"] not in wanted) or (
            Path(sys.argv[1]) / row["id"] / "done"
        ).exists():
            continue
        try:
            fetch(row, Path(sys.argv[1]))
        except urllib.error.HTTPError as e:
            if e.code != 429:
                raise
            wait = e.headers.get("Retry-After", "a few minutes")
            sys.exit(
                f"{row['id']}: the host asks for a pause ({wait}); run again to go on from here"
            )
        else:
            (Path(sys.argv[1]) / row["id"] / "done").touch()
            print(row["id"], row["repo"], row["licence"])

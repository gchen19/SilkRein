"""Drawn blocks kept between two calls: a block whose circuit did not change is not drawn again.

A folder of JSON files, safe to delete. The key holds what the drawing depends on: the circuit
without its names, the symbols, what the block knows of its surroundings, the effort, and the code
itself."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from ..sch.sheet_reuse import code_fingerprint
from .block import EFFORT

_MOST = 2000  # files; the oldest go first


class Store:
    """``folder=None`` remembers for this object's life only."""

    def __init__(self, folder: Path | None = None):
        self.folder, self.known = folder, {}
        self._code = json.dumps(code_fingerprint(), sort_keys=True, default=str)

    def _path(self, sign: str, effort: str) -> Path:
        key = hashlib.sha256("\n".join((self._code, effort, sign)).encode()).hexdigest()
        return self.folder / f"{key[:40]}.json"

    def get(self, sign: str, effort: str) -> dict | None:
        """``{"row", "refs", "nets"}`` of a drawing with at least this effort, or ``None``."""
        better = [e for e in EFFORT if EFFORT[e] >= EFFORT[effort]]
        for e in sorted(better, key=EFFORT.get, reverse=True):
            if (got := self.known.get((sign, e))) is not None:
                return got
            if self.folder is not None:
                try:
                    got = json.loads(self._path(sign, e).read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                self.known[sign, e] = got
                return got
        return None

    def put(self, sign: str, effort: str, row: dict, refs: dict, nets: dict) -> None:
        self.known[sign, effort] = entry = {"row": row, "refs": refs, "nets": nets}
        # what the clock cut short would be better next time
        if self.folder is None or row["result"] != "drawn" or row["cut_short"]:
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self._path(sign, effort)
        part = path.with_suffix(".part")
        part.write_text(json.dumps(entry), encoding="utf-8")
        part.replace(path)
        files = sorted(self.folder.glob("*.json"), key=lambda p: p.stat().st_mtime)
        for old in files[:-_MOST]:
            old.unlink(missing_ok=True)


def symbols_of(spec: dict) -> str:
    """The symbols of the spec that its parts use, as one hash."""
    libs = spec.get("_lib_symbols") or {}
    used = {p.get("symbol") for p in spec["parts"]}
    # a derived symbol is drawn from its parent
    parents = {m for s in used for m in re.findall(r'\(extends "([^"]+)"', libs.get(s) or "")}
    text = json.dumps(
        {s: libs[s] for s in sorted(libs) if s in used or s.split(":")[-1] in parents}
    )
    return hashlib.sha256(text.encode()).hexdigest()

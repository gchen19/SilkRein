"""The sheet edits a rebuild redraws, named in the build result (#494).

``build_project``'s lock keeps one kind of hand edit to a ``.kicad_sch``: a PART's
position, rotation and mirror (:mod:`.lockfile`). Everything drawn around the
parts — net labels, power glyphs and PWR_FLAGs, wires, junctions, no-connects — is
derived from the part positions and redrawn on every rebuild that emits the sheet.
That is the contract, and it is not changed here: a ``refine_region`` rotation, a
label dragged in eeschema or a wire redrawn by hand is gone after the next emit.

What this module adds is the report of it. Each build records, on the lock beside
each sheet, a short digest of every drawn item the sheet shipped with
(:data:`DRAWN_KEY`). The next build reads the sheet before it is overwritten: an
item whose digest is not recorded was edited (or added) since; a recorded digest
the sheet no longer carries was edited away (or deleted). Once the build is done,
an edited item the new sheet does not carry was dropped, and a deleted one the new
sheet carries again was restored. Both are returned (:func:`dropped_rows`) so the
result can say so, the way ``schematic_overrides`` (#403) names the authored
inputs the engine overrode.

A sheet the build left untouched (``schematic_reuse.how == "kept"``) keeps its edits
and keeps its record, so the edits are still named when a later build drops them.
A sheet with no lock beside it (``preserve_edits=False``), or whose lock carries no
record yet (written before this module), cannot be checked: it is listed as
``unchecked`` rather than reported clean.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from silkroute.core import sexpr

from .lockfile import lock_path_for

__all__ = ["DRAWN_KEY", "Snapshot", "drawn_items", "take"]

#: The lock key holding the sorted digests of the drawn items the sheet shipped with.
DRAWN_KEY = "drawn_items"

_LABELS = ("label", "global_label", "hierarchical_label")
_POINTS = ("junction", "no_connect")


def _num(v) -> float:
    try:
        return round(float(v), 3)
    except (TypeError, ValueError):
        return 0.0


def _at(node: list) -> tuple[float, float, float]:
    at = sexpr.first(node, "at") or []
    vals = [_num(v) for v in at[1:4]]
    vals += [0.0] * (3 - len(vals))
    return vals[0], vals[1], vals[2] % 360.0


def _mirror(node: list) -> str:
    m = sexpr.value_of(node, "mirror")
    return str(m.value() if hasattr(m, "value") else m or "")


def _describe(node: list) -> dict | None:
    """The drawn item ``node`` is, as a small dict, or ``None`` for anything else
    (parts are the lock's; sheets, text and graphics are not derived)."""
    tag = sexpr.tag_of(node)
    if tag in _LABELS:
        text = next((c for c in node[1:] if isinstance(c, str)), "")
        x, y, r = _at(node)
        return {"kind": tag, "name": text, "at": [x, y], "rotation": r}
    if tag == "symbol":
        lib = sexpr.value_of(node, "lib_id")
        lib = str(lib.value() if hasattr(lib, "value") else lib or "")
        if not lib.startswith("power:"):
            return None
        x, y, r = _at(node)
        return {"kind": "power_symbol", "name": lib.split(":", 1)[1], "at": [x, y],
                "rotation": r, "mirror": _mirror(node)}
    if tag == "wire":
        pts = sexpr.first(node, "pts") or []
        ends = sorted((_num(p[1]), _num(p[2])) for p in pts[1:]
                      if isinstance(p, list) and len(p) >= 3)
        return {"kind": "wire", "ends": [list(e) for e in ends]}
    if tag in _POINTS:
        x, y, _r = _at(node)
        return {"kind": tag, "at": [x, y]}
    return None


def _digest(item: dict) -> str:
    blob = json.dumps(item, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(blob.encode()).hexdigest()[:12]


def drawn_items(sch_path: Path | str) -> dict[str, dict] | None:
    """``{digest: item}`` for every drawn item on the sheet, or ``None`` when the
    file is missing or does not parse."""
    try:
        tree = sexpr.load(sch_path)
    except Exception:        # the parser raises its own types on a cut-off file
        return None
    out: dict[str, dict] = {}
    for node in tree[1:] if isinstance(tree, list) else ():
        if isinstance(node, list):
            item = _describe(node)
            if item is not None:
                out[_digest(item)] = item
    return out


def _read_record(lock: Path) -> set[str] | None:
    try:
        v = json.loads(lock.read_text()).get(DRAWN_KEY)
    except (OSError, ValueError, AttributeError):
        return None
    return set(map(str, v)) if isinstance(v, list) else None


def _write_record(lock: Path, digests) -> None:
    try:
        d = json.loads(lock.read_text())
    except (OSError, ValueError):
        return
    if not isinstance(d, dict):
        return
    d[DRAWN_KEY] = sorted(digests)
    lock.write_text(json.dumps(d, indent=2, sort_keys=False) + "\n")


@dataclass
class _Sheet:
    path: Path
    lock: Path
    raw: bytes | None
    record: set[str] | None
    before: dict[str, dict] | None


def _sheet_bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


@dataclass
class Snapshot:
    """The sheets in a build's output directory, read before the build writes them."""
    out_dir: Path
    sheets: dict[str, _Sheet] = field(default_factory=dict)

    def settle(self) -> tuple[list[dict], list[str]]:
        """After the build: the ``(dropped, unchecked)`` report, then the record of
        what each rewritten sheet now ships with. Safe to call after a refusal."""
        dropped: list[dict] = []
        unchecked: list[str] = []
        for path in sorted(self.out_dir.glob("*.kicad_sch")):
            lock = lock_path_for(path)
            if not lock.is_file():
                continue
            prior = self.sheets.get(path.name)
            raw = _sheet_bytes(path)
            rewritten = prior is None or raw != prior.raw
            if rewritten:
                if prior is None or prior.record is None or prior.before is None:
                    if prior is not None and prior.raw is not None:
                        unchecked.append(path.name)
                else:
                    row = _dropped_row(path.name, prior.record, prior.before,
                                       drawn_items(path) or {})
                    if row is not None:
                        dropped.append(row)
            if rewritten or _read_record(lock) is None:
                now = drawn_items(path)
                if now is not None:
                    _write_record(lock, now)
        return dropped, unchecked


def take(out_dir: Path | str) -> Snapshot:
    """Read every sheet in ``out_dir`` that has a lock beside it."""
    snap = Snapshot(out_dir=Path(out_dir))
    if not snap.out_dir.is_dir():
        return snap
    for path in sorted(snap.out_dir.glob("*.kicad_sch")):
        lock = lock_path_for(path)
        if not lock.is_file():
            continue
        record = _read_record(lock)
        snap.sheets[path.name] = _Sheet(
            path=path, lock=lock, raw=_sheet_bytes(path), record=record,
            before=drawn_items(path) if record is not None else None)
    return snap


def _key(item: dict) -> tuple:
    """Where an item sits, whatever its turn: a rotated glyph keeps its key."""
    return (item["kind"], item.get("name", ""), tuple(item.get("at", ())))


def _dropped_row(sheet: str, record: set[str], before: dict[str, dict],
                 after: dict[str, dict]) -> dict | None:
    """The sheet's edits the rebuild did not keep, or ``None`` when it kept them all.

    ``items`` names each dropped label / power glyph / junction / no-connect as the
    edit left it; ``rebuilt`` is the same item as the rebuild drew it again (a
    rotation or mirror put back), absent for an item the edit added or moved.
    ``wires`` counts the dropped wire segments; ``restored`` counts the items the
    edit deleted (or moved away) that the rebuild drew again."""
    edited = {d: it for d, it in before.items() if d not in record}
    lost = [edited[d] for d in sorted(edited) if d not in after]
    back = [after[d] for d in sorted(record) if d not in before and d in after]
    if not lost and not back:
        return None
    by_key: dict[tuple, list[dict]] = {}
    for it in back:
        by_key.setdefault(_key(it), []).append(it)
    items: list[dict] = []
    for it in lost:
        if it["kind"] == "wire":
            continue
        row = dict(it)
        twins = by_key.get(_key(it))
        if twins:
            row["rebuilt"] = twins.pop()
        items.append(row)
    items.sort(key=_key)
    return {"sheet": sheet,
            "items": items,
            "wires": sum(1 for it in lost if it["kind"] == "wire"),
            "restored": sum(len(v) for v in by_key.values())}

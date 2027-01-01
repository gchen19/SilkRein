"""Move the visible Reference / Value texts of a finished sheet to a tidy, free place.

The last step on a sheet: symbols, wires, junctions, labels, rail glyphs, frames, titles and
text sizes keep their bytes; only the ``(at …)`` and ``(justify …)`` of the visible
Reference and Value of real parts may change. The conventions are in
:mod:`.caption_candidates`. A blind model judge shown 20 sheets with only this change
preferred it 19 to 0 with one tie (``experiments/rule_layout/RESULTS.md``).

Everything measured comes from KiCad's own plot, not from a font model. Three plots run side
by side: the sheet as it is, and twice with every caption moved off the sheet, once left- and
once right-justified. They give the overlaps before, the fixed ink and each caption's exact
ink box. The candidates of each part are scored on their own (:mod:`.caption_candidates`),
all parts are chosen together (:mod:`.caption_choose`), and the result is plotted once more:
each caption must have landed where it was put.

The sheet is only written when a comparison of the two trees finds no other difference and
the captions touch no more than before. In every other case (no kicad-cli, a plot that
fails, no time left, any exception) the file keeps its bytes and the report says why.
:func:`place_captions` never raises. The result is a function of the sheet and of KiCad's
plot alone, and does not depend on where the captions stood: a second pass changes nothing.
"""
from __future__ import annotations

import contextlib
import os
import re
import tempfile
import time
from collections.abc import Callable, Collection, Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .caption_candidates import Field, candidates
from .caption_choose import choose
from .caption_ink import Ink, SegIndex, gaps, landed, overlaps, plot
from .caption_sheet import (
    CaptionPassError,
    Part,
    caption_changes,
    parse,
    read_frames,
    read_parts,
    refuse,
    rewrite,
    unquote,
)

#: Seconds one sheet may take when the caller sets no limit: a guard against a hang, far
#: above the slowest sheet measured.
SHEET_LIMIT_S = 180.0

#: Less time than this is not worth starting with.
MIN_SECONDS = 2.0

#: How far a caption may land from where it was put, mm.
_LANDED = 0.13

_clock = time.monotonic
_COORD = re.compile(r"\((?:at|xy|start|mid|end|center) (-?[\d.]+) (-?[\d.]+)")
_SIZE = re.compile(r"\(size (-?[\d.]+) (-?[\d.]+)\)")


class _Clock:
    """The time one sheet may still take."""

    def __init__(self, seconds: float):
        self.end = _clock() + seconds

    def left(self) -> float:
        return self.end - _clock()

    def tick(self) -> None:
        if self.left() <= 0:
            refuse("out of time")


# ---------------------------------------------------------------- measuring
def _off_sheet(text: str) -> tuple[float, float, float]:
    """``(x, y, row height)`` of a place clear of everything on the sheet."""
    nums = [abs(float(v)) for m in _COORD.finditer(text) for v in m.groups()]
    far = 1000.0 * (1 + int(max(nums, default=0.0) // 1000))
    tall = max((float(m[1]) for m in _SIZE.finditer(text)), default=1.27)
    return 2 * far, far + 1000.0, max(10.0, 8 * min(tall, 50.0))


def _columns(parts: list[Part], x: float, y: float, step: float, just: str) -> list[list[tuple]]:
    """Every caption on a row of its own."""
    rows, k = [], 0
    for p in parts:
        rows.append([(x, y + step * (k + i), just) for i in range(len(p.caps))])
        k += len(p.caps)
    return rows


def _split_off(ink: Ink, y: float, step: float) -> dict[int, tuple]:
    """Take the off-sheet captions out of ``ink``; ``{row: ink box}``."""
    on_sheet, rows = [], {}
    for t, b in ink.texts:
        if b[3] < y - step / 2:
            on_sheet.append((t, b))
        else:
            row = round(((b[1] + b[3]) / 2 - y) / step)
            if row in rows:
                refuse("two captions were drawn on one row")
            rows[row] = b
    ink.texts = on_sheet
    return rows


def _set_ink(parts: list[Part], left: dict, right: dict, x: float, y: float,
             step: float) -> list[Part]:
    """Give each caption its ink boxes; the parts that still have one to place."""
    caps = [c for p in parts for c in p.caps]
    for k, c in enumerate(caps):
        if k not in left or k not in right:
            continue                                      # draws nothing: nothing to place
        row = y + step * k
        a, b = ((q[0] - x, q[1] - row, q[2] - x, q[3] - row) for q in (left[k], right[k]))
        s = (a[2] - b[2]) / 2                             # half the text's advance
        c.ink = {"left": a, "right": b, "center": (a[0] - s, a[1], a[2] - s, a[3]),
                 "upright": (a[1], s - a[2], a[3], s - a[0])}
    for p in parts:
        p.caps = [c for c in p.caps if c.ink]
    return [p for p in parts if p.caps]


def _measure(cli: str, text: str, parts: list[Part], frames: list[tuple],
             clock: _Clock) -> tuple[Ink, Ink, list[Part]]:
    """``(the sheet as drawn, the sheet without captions, the parts with ink boxes)``."""
    x, y, step = _off_sheet(text)
    sheets = [text, *(rewrite(text, parts, _columns(parts, x, y, step, j))
                      for j in ("left", "right"))]
    left = max(1.0, min(60.0, clock.left()))
    with ThreadPoolExecutor(max_workers=3) as pool:
        before, bare, other = pool.map(lambda t: plot(cli, t, frames, left), sheets)
    clock.tick()
    rows = _split_off(bare, y, step), _split_off(other, y, step)
    return before, bare, _set_ink(parts, *rows, x, y, step)


# ---------------------------------------------------------------- one sheet
def _check_landed(parts: list[Part], picks, got: list[tuple]) -> None:
    for p, c in zip(parts, picks, strict=True):
        for cap, b in zip(p.caps, c.boxes, strict=True):
            if not any(max(abs(u - v) for u, v in zip(b, g, strict=True)) < _LANDED
                       for _t, g in got):
                msg = f"KiCad drew {p.ref} {cap.text!r} somewhere else than it was put"
                raise CaptionPassError(msg)


def _unplaced(fields: list[Field], picks) -> list[dict]:
    """The parts whose captions lie on something, or all stand nearer to another part."""
    out = []
    for f, c in zip(fields, picks, strict=True):
        touches = c.touch + sum(max(gaps(a, b)) < 0 for d in picks if d is not c
                                for a in c.boxes for b in d.boxes)
        other = f.nearer_part(c.boxes)
        if touches or other:
            out.append({"ref": f.p.ref, "touches": touches,
                        **({"nearer_to": other} if other else {})})
    return out


def retext(text: str, cli: str, clock: _Clock,
           only: Collection[str] | None = None) -> tuple[str, dict]:
    """``(the sheet with its captions placed, report)``. Raises when it cannot be done.
    ``only``: the uuids of the symbols whose captions may move; the others' count as ink."""
    tree = parse(text)
    every, left_alone = read_parts(tree)
    parts = every if only is None else [
        p for p in every if (u := p.node.one("uuid")) is not None and unquote(u[1]) in only]
    if not parts:
        refuse("no part captions on this sheet")
    if '(face "' in text:
        refuse("the sheet uses an outline font, whose text is not measured")
    frames = read_frames(tree)
    before, bare, parts = _measure(cli, text, parts, frames, clock)
    if not parts:
        refuse("no part captions on this sheet")
    index = SegIndex(bare.segs)
    near = parts if only is None else every
    fields = [Field(bare, index, p, near, frames) for p in parts]
    cands = [candidates(p, f, clock.tick) for p, f in zip(parts, fields, strict=True)]
    picks, cost = choose(parts, cands, clock.tick)
    new = rewrite(text, parts, [c.puts for c in picks])
    moved, other = caption_changes(tree, parse(new))
    if other:
        msg = f"something else would change: {other[0]}"
        raise CaptionPassError(msg)
    full = before if new == text else plot(cli, new, frames, max(1.0, min(60.0, clock.left())))
    _check_landed(parts, picks, landed(full, bare))
    was, now = overlaps(before, bare, index), overlaps(full, bare, index)
    report = {"captions": sum(len(p.caps) for p in parts), "moved": moved,
              "overlaps_before": len(was), "overlaps_after": len(now), "cost": round(cost, 1),
              "unplaced": _unplaced(fields, picks)}
    if left_alone:
        report["left_alone"] = left_alone
    if len(now) > len(was):
        msg = f"captions would touch {len(now)} things instead of {len(was)}"
        raise CaptionPassError(msg)
    return new, report


def retext_symbols(text: str, uuids: Collection[str]) -> str:
    """The sheet with the captions of these placed symbols at a free place, every other
    character as it was (#1168). Raises when it cannot be done."""
    from silkrein.core.cli import find_kicad_cli
    return retext(text, find_kicad_cli(), _Clock(SHEET_LIMIT_S), only=uuids)[0]


def _write_atomic(path: Path, data: bytes) -> None:
    """Replace ``path`` in one step, keeping its mode. A link stays one: the file it points
    to is replaced."""
    path = path.resolve()
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, path.stat().st_mode & 0o7777)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _refused(reason: str) -> dict:
    return {"applied": False, "moved": 0, "reason": reason}


def _place_sheet(path: Path, cli: str, seconds: float) -> dict:
    began = _clock()
    if seconds < MIN_SECONDS:
        return {**_refused("no time left"), "seconds": 0.0}
    try:
        raw = path.read_bytes()
        new, report = retext(raw.decode("utf-8"), cli, _Clock(seconds))
        data = new.encode("utf-8")
        if data != raw:
            _write_atomic(path, data)
        out = {"applied": True, **report}
    except CaptionPassError as exc:
        out = _refused(str(exc))
    except Exception as exc:              # the pass is a finish, never a reason to lose the sheet
        out = _refused(f"{type(exc).__name__}: {exc}")
    return {**out, "seconds": round(_clock() - began, 1)}


def total(sheets: dict[str, dict]) -> dict:
    """One report over several sheets."""
    done = [r for r in sheets.values() if r["applied"]]
    out: dict = {"applied": bool(done)}
    for key in ("captions", "moved", "overlaps_before", "overlaps_after"):
        out[key] = sum(r[key] for r in done)
    out["unplaced"] = [{"sheet": n, **u} for n, r in sheets.items() for u in r.get("unplaced", ())]
    out["seconds"] = round(sum(r["seconds"] for r in sheets.values()), 1)
    if not done:
        out["reason"] = "; ".join(sorted({r["reason"] for r in sheets.values()})) or "no sheet"
    return {**out, "sheets": sheets}


def place_captions(sch_paths: Iterable[Path | str], *,
                   time_left: Callable[[], float | None] = lambda: None) -> dict:
    """Place the captions of each sheet in ``sch_paths``, in place (see the module docstring).

    ``time_left`` gives the seconds the caller can still spend (``None``: no limit); a sheet
    there is no time for keeps its bytes. Returns ``{"applied", "captions", "moved",
    "overlaps_before", "overlaps_after", "cost", "unplaced", "seconds"}`` for one sheet, or
    ``{"applied": False, "moved": 0, "reason", "seconds"}``; ``unplaced`` names each part no
    good place was found for, with the number of things its captions touch or nearly touch, and
    ``nearer_to`` when they stand nearer to another part than to their own. For several sheets
    the counts are summed and ``sheets`` holds each sheet's own report by file name."""
    from silkrein.core.cli import find_kicad_cli
    paths = [Path(p) for p in sch_paths]
    try:
        cli = find_kicad_cli()
    except Exception as exc:              # as in _place_sheet
        cli, missing = None, f"kicad-cli was not found: {str(exc).partition(chr(10))[0]}"
    sheets: dict[str, dict] = {}
    for path in paths:
        if cli is None:
            sheets[path.name] = {**_refused(missing), "seconds": 0.0}
            continue
        left = time_left()
        seconds = SHEET_LIMIT_S if left is None else min(left, SHEET_LIMIT_S)
        sheets[path.name] = _place_sheet(path, cli, seconds)
    return next(iter(sheets.values())) if len(sheets) == 1 else total(sheets)

"""Post-route silkscreen legibility ladder — shrink / reposition / omit (SR-67).

The place-time pass (:func:`pcb_writer._resolve_ref_silk_offsets`) nudges
colliding ref designators against a *model* of KiCad's stroke geometry at
emission time. It is deliberately cheap and byte-safe, but it has two blind
spots: (a) its AABB model can under-estimate KiCad's exact stroke polygons (the
adp5052 / tps59124 "graze" residuals), and (b) it never sees geometry added
after emission (recipe stamps, an autoroute rewrite). This module is the
escalation behind it: a **post-pass over the emitted ``.kicad_pcb``** whose
detection signal is ``kicad-cli pcb drc`` itself — the exact gate the board
ships against — so there is no proxy to game and a board KiCad calls clean is
**never touched** (byte-identical no-op fast path, same discipline as
``_resolve_pad_shorts``).

Per colliding silk text, escalate in order, never violating the fab profile's
silk floors (:class:`board_spec.FabProfile` ``min_silk_text_height_mm`` /
``min_silk_stroke_mm`` / ``min_silk_clearance_mm``):

1. **shrink** — step the font size down toward the profile's text-height
   floor (stroke thickness is left untouched: the build already drew it at the
   profile's minimum, #971).
2. **reposition** — the place-time pass's radial-ring candidates, but accepted
   against the FINAL geometry obstacle set: every other silk text, all silk
   graphics, mask openings (pad apertures — silk printed over an opening is
   clipped at fab), and the Edge.Cuts outline. First at full size, then at the
   floor size.
3. **omit** — hide the field (``(hide yes)``). Dense boards commonly ship with
   sparse silk; an omission is legitimate but must be **counted and reported**,
   never silent.

The loop is: DRC → escalate every flagged text one rung (model-checked, so a
rung that obviously cannot clear is skipped without spending a DRC run) →
rewrite → DRC again. Because ``omit`` is the terminal rung and a hidden field
cannot be flagged, the loop terminates with ``silk_overlap == 0`` unless a
violation involves no movable text at all (two footprint silk *graphics* —
reported as ``unresolvable``). Everything is iterated in sorted order — no
hash-order dependence — so the pass is deterministic for a given input board.
"""
from __future__ import annotations

import math
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Union

from silkrein.core.authoring.board_record import write_text
from silkrein.core.authoring.board_spec import FabProfile, get_fab_profile
from silkrein.core.authoring.silk_stroke import min_text_height_mm
from silkrein.layout.authoring.pcb_writer import (
    _REF_CANDIDATE_OFFSETS,
    _REF_CLEAR_MARGIN_MM,
    _REF_TEXT_ADV_MM,
    _aabb_overlap,
    _rotate2,
)

# Shrink step between rungs (mm of text height). Two steps typically exist
# between the emitted 1.0 mm default and the 0.8 mm floor of most profiles; none on
# JLCPCB, whose floor is 1.0 mm (#832), so a text there is moved or omitted.
_SHRINK_STEP_MM = 0.1
# A repositioned text must sit fully inside the Edge.Cuts bbox by this inset.
_EDGE_INSET_MM = 0.2
# Fallback stroke width for silk graphics that don't carry one.
_DEFAULT_GRAPHIC_WIDTH_MM = 0.12

_AT_RE = re.compile(r"\(at (-?[\d.]+) (-?[\d.]+)(?: (-?[\d.]+))?\)")
_SIZE_RE = re.compile(r"\(size (-?[\d.]+) (-?[\d.]+)\)")
_THICK_RE = re.compile(r"\(thickness (-?[\d.]+)\)")
_LAYER_RE = re.compile(r'\(layer "([^"]+)"\)')
_PTS_RE = re.compile(r"\((?:start|end|center|mid|xy) (-?[\d.]+) (-?[\d.]+)\)")
_WIDTH_RE = re.compile(r"\(width (-?[\d.]+)\)")
_REF_ITEM_RE = re.compile(r"^Reference field of (.+)$")

Box = tuple[float, float, float, float]


def _block_span(text: str, start: int) -> int:
    """End index (exclusive) of the balanced s-expr block opening at ``start``.

    Skips over quoted strings (KiCad escapes ``\\"`` inside them) so a paren in
    a value can't derail the scan.
    """
    depth = 0
    i = start
    n = len(text)
    while i < n:
        c = text[i]
        if c == '"':
            i += 1
            while i < n and text[i] != '"':
                if text[i] == "\\":
                    i += 1
                i += 1
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise ValueError("unbalanced s-expression")


def _grow(b: Box, m: float) -> Box:
    return (b[0] - m, b[1] - m, b[2] + m, b[3] + m)


def _inside(inner: Box, outer: Box) -> bool:
    return (inner[0] >= outer[0] and inner[1] >= outer[1]
            and inner[2] <= outer[2] and inner[3] <= outer[3])


@dataclass
class _RefText:
    """One movable silk Reference field, with the file spans needed to edit it."""
    ref: str
    side: str                                # "F" | "B"
    body: tuple[float, float, float]         # footprint world pose (x, y, rot)
    off: tuple[float, float]                 # current footprint-local text offset
    rot_token: str                           # verbatim third (at …) token, kept on edits
    size: float
    thickness: float
    hidden: bool
    at_span: tuple[int, int]
    size_span: Optional[tuple[int, int]]
    hide_insert_at: int                      # insertion point for "(hide yes)"
    hide_indent: str

    def box(self, off: Optional[tuple[float, float]] = None,
            size: Optional[float] = None) -> Box:
        """World AABB at ``off``/``size`` (defaults: current). Same calibrated
        model as the place-time pass: ~1 glyph-advance per char scaled by size,
        w/h swapped when the body rotation turns the text sideways."""
        off = self.off if off is None else off
        size = self.size if size is None else size
        w = max(len(self.ref), 1) * _REF_TEXT_ADV_MM * size + 2 * self.thickness
        h = size + 2 * self.thickness
        bx, by, brot = self.body
        if round(brot) % 180 == 90:
            w, h = h, w
        dx, dy = _rotate2(off[0], off[1], brot)
        cx, cy = bx + dx, by + dy
        return (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)


@dataclass
class _Board:
    text: str
    refs: dict[str, _RefText] = field(default_factory=dict)
    silk_static: dict[str, list[Box]] = field(
        default_factory=lambda: {"F": [], "B": []})
    mask: dict[str, list[Box]] = field(default_factory=lambda: {"F": [], "B": []})
    edge_bbox: Optional[Box] = None


def _graphic_boxes(blk: str, base: tuple[float, float, float],
                   kind: str) -> Optional[Box]:
    """Conservative world AABB of one silk graphic block (footprint-local
    coords under pose ``base``; pass ``base=(0,0,0)`` for board-level items)."""
    pts = [(float(a), float(b)) for a, b in _PTS_RE.findall(blk)]
    if not pts:
        return None
    if kind == "circle" and len(pts) >= 2:
        (cx, cy), (ex, ey) = pts[0], pts[1]
        r = math.hypot(ex - cx, ey - cy)
        pts = [(cx - r, cy - r), (cx + r, cy + r)]
    wm = _WIDTH_RE.search(blk)
    half_w = (float(wm.group(1)) if wm else _DEFAULT_GRAPHIC_WIDTH_MM) / 2
    bx, by, brot = base
    world = [(bx + dx, by + dy) for (px, py) in pts
             for (dx, dy) in (_rotate2(px, py, brot),)]
    xs = [p[0] for p in world]
    ys = [p[1] for p in world]
    return (min(xs) - half_w, min(ys) - half_w, max(xs) + half_w, max(ys) + half_w)


def _parse_footprint(board: _Board, fp_start: int, fp_end: int) -> None:
    text = board.text
    blk = text[fp_start:fp_end]
    atm = _AT_RE.search(blk)
    if not atm:
        return
    pose = (float(atm.group(1)), float(atm.group(2)), float(atm.group(3) or 0.0))
    lm = _LAYER_RE.search(blk)
    side = "B" if lm and lm.group(1).startswith("B.") else "F"

    # The Reference property — the movable silk text.
    pm = re.search(r'\(property "Reference" "((?:[^"\\]|\\.)*)"', blk)
    if pm:
        ps = fp_start + pm.start()
        pe = _block_span(text, ps)
        pblk = text[ps:pe]
        pat = _AT_RE.search(pblk)
        play = _LAYER_RE.search(pblk)
        psize = _SIZE_RE.search(pblk)
        pthick = _THICK_RE.search(pblk)
        if pat and play and play.group(1).endswith(".SilkS"):
            ref = pm.group(1)
            # (hide yes) insertion point: right after the (layer …) group, on
            # its own line at the same indentation (verified to parse + drop
            # the text from KiCad's silk DRC).
            layer_end = ps + play.end()
            line_start = pblk.rfind("\n", 0, play.start()) + 1
            indent = pblk[line_start:play.start()]
            indent = indent[:len(indent) - len(indent.lstrip())] or "\t\t\t"
            board.refs[ref] = _RefText(
                ref=ref,
                side="B" if play.group(1).startswith("B.") else "F",
                body=pose,
                off=(float(pat.group(1)), float(pat.group(2))),
                rot_token=pat.group(3) or "0",
                size=float(psize.group(1)) if psize else 1.0,
                thickness=float(pthick.group(1)) if pthick else 0.15,
                hidden="(hide yes)" in pblk,
                at_span=(ps + pat.start(), ps + pat.end()),
                size_span=((ps + psize.start(), ps + psize.end())
                           if psize else None),
                hide_insert_at=layer_end,
                hide_indent=indent,
            )

    # Immovable footprint silk graphics.
    for gm in re.finditer(r"\(fp_(line|rect|circle|arc|poly)[\s(]", blk):
        gs = fp_start + gm.start()
        ge = _block_span(text, gs)
        g = text[gs:ge]
        glm = re.search(r'\(layer "([FB])\.SilkS"\)', g)
        if not glm:
            continue
        box = _graphic_boxes(g, pose, gm.group(1))
        if box is not None:
            board.silk_static[glm.group(1)].append(box)

    # Pad mask openings (silk printed over one is clipped at fab).
    for pmch in re.finditer(r"\(pad ", blk):
        gs = fp_start + pmch.start()
        ge = _block_span(text, gs)
        g = text[gs:ge]
        pat = _AT_RE.search(g)
        psz = _SIZE_RE.search(g)
        lys = re.search(r"\(layers ([^)]*)\)", g)
        if not (pat and psz and lys):
            continue
        layers = lys.group(1)
        sides = set()
        if '"F.Mask"' in layers or '"*.Mask"' in layers:
            sides.add("F")
        if '"B.Mask"' in layers or '"*.Mask"' in layers:
            sides.add("B")
        if not sides:
            continue
        px, py = float(pat.group(1)), float(pat.group(2))
        prot = float(pat.group(3) or 0.0)   # file angle is absolute (incl. body)
        w, h = float(psz.group(1)), float(psz.group(2))
        if round(prot) % 180 == 90:
            w, h = h, w
        elif round(prot) % 90 != 0:
            w = h = math.hypot(w, h)        # conservative for odd angles
        dx, dy = _rotate2(px, py, pose[2])
        cx, cy = pose[0] + dx, pose[1] + dy
        box = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
        for s in sides:
            board.mask[s].append(box)


def _parse_board(text: str) -> _Board:
    board = _Board(text=text)
    for m in re.finditer(r"\(footprint ", text):
        _parse_footprint(board, m.start(), _block_span(text, m.start()))

    edge_pts: list[tuple[float, float]] = []
    for gm in re.finditer(r"\(gr_(line|rect|circle|arc|poly|text)[\s(]", text):
        gs = gm.start()
        ge = _block_span(text, gs)
        g = text[gs:ge]
        glm = _LAYER_RE.search(g)
        if not glm:
            continue
        layer = glm.group(1)
        if layer == "Edge.Cuts":
            edge_pts.extend((float(a), float(b)) for a, b in _PTS_RE.findall(g))
        elif layer in ("F.SilkS", "B.SilkS"):
            box = _graphic_boxes(g, (0.0, 0.0, 0.0), gm.group(1))
            if box is not None:
                board.silk_static[layer[0]].append(box)
    if edge_pts:
        xs = [p[0] for p in edge_pts]
        ys = [p[1] for p in edge_pts]
        board.edge_bbox = (min(xs), min(ys), max(xs), max(ys))
    return board


# --- the escalation ladder ---------------------------------------------------


def _rungs(profile: FabProfile, base_size: float) -> list[tuple[str, Optional[float]]]:
    """Escalation rungs for a text emitted at ``base_size``: shrink steps down
    to the profile's text-height floor (``min_text_height_mm``: never so small that
    the profile's stated stroke does not fit), then reposition at full size, then
    reposition at the floor size, then omit. A profile whose floor equals the
    emitted size simply has no shrink rungs — the floor is never crossed."""
    floor = min_text_height_mm(profile)
    sizes: list[float] = []
    s = base_size - _SHRINK_STEP_MM
    while s > floor + 1e-9:
        sizes.append(round(s, 2))
        s -= _SHRINK_STEP_MM
    if floor < base_size - 1e-9:
        sizes.append(round(floor, 2))
    rungs: list[tuple[str, Optional[float]]] = [("shrink", v) for v in sizes]
    rungs.append(("move", base_size))
    if floor < base_size - 1e-9:
        rungs.append(("move", round(floor, 2)))
    rungs.append(("omit", None))
    return rungs


def _shrink_clears(board: _Board, t: _RefText, size: float,
                   contexts: list[dict], margin: float) -> bool:
    """Would shrinking ``t`` in place to ``size`` clear its flagged partners
    (with the silk clearance margin)? Shrinking only ever reduces the box, so
    partners are the only geometry that needs re-checking."""
    mine = _grow(t.box(size=size), margin)
    for ctx in contexts:
        for pref in ctx["partners"]:
            p = board.refs.get(pref)
            if p is not None and not p.hidden and p.side == t.side \
                    and _aabb_overlap(mine, p.box()):
                return False
        if ctx["has_graphic"]:
            # We don't know WHICH graphic — require clearing all of them.
            if any(_aabb_overlap(mine, g) for g in board.silk_static[t.side]):
                return False
    return True


def _find_slot(board: _Board, t: _RefText, size: float,
               margin: float) -> Optional[tuple[float, float]]:
    """First radial-ring candidate offset whose box clears the FULL final
    obstacle set: every other visible silk text (margin), all silk graphics
    (margin), every mask opening (no margin — just don't sit on one), and the
    board outline (inset)."""
    others = [o.box() for o in board.refs.values()
              if o.ref != t.ref and not o.hidden and o.side == t.side]
    statics = board.silk_static[t.side]
    masks = board.mask[t.side]
    edge = (_grow(board.edge_bbox, -_EDGE_INSET_MM)
            if board.edge_bbox is not None else None)
    for off in _REF_CANDIDATE_OFFSETS:
        if off == t.off and abs(size - t.size) < 1e-9:
            continue
        box = t.box(off=off, size=size)
        grown = _grow(box, margin)
        if edge is not None and not _inside(box, edge):
            continue
        if any(_aabb_overlap(grown, b) for b in others):
            continue
        if any(_aabb_overlap(grown, b) for b in statics):
            continue
        if any(_aabb_overlap(box, b) for b in masks):
            continue
        return off
    return None


# --- DRC signal ---------------------------------------------------------------


def _silk_violations(pcb_path: Path, cli, tmp: Path, tag: str) -> list[list[dict]]:
    """``silk_overlap`` violations from ``kicad-cli pcb drc``; each item is
    ``{"ref": <ref or None>, "desc": <kicad description>}`` (``ref`` set only
    for Reference fields — the movable texts)."""
    rep = tmp / f"silk_drc_{tag}.json"
    res = cli.drc(pcb_path, report_path=rep, severity="all",
                  schematic_parity=False, rules_from=pcb_path)
    if res.report is None:
        raise RuntimeError(
            f"kicad-cli pcb drc produced no report for {pcb_path}: "
            f"{res.stderr[-500:] if res.stderr else res.returncode}")
    out: list[list[dict]] = []
    for v in res.report.get("violations", []):
        if v.get("type") != "silk_overlap":
            continue
        items = []
        for it in v.get("items", []):
            desc = it.get("description", "")
            m = _REF_ITEM_RE.match(desc)
            items.append({"ref": m.group(1) if m else None, "desc": desc})
        out.append(items)
    # Deterministic processing order.
    out.sort(key=lambda items: [i["desc"] for i in items])
    return out


# --- public API ----------------------------------------------------------------


@dataclass
class SilkLadderReport:
    """Structured result: per-text action taken + before/after overlap counts.

    ``actions`` has one entry per text the DRC ever flagged:
    ``{ref, action, size_mm, offset_mm, hidden, initial_size_mm,
    initial_offset_mm}`` with ``action`` ∈ ``kept`` (a partner's fix cleared
    it) / ``shrunk`` / ``moved`` / ``shrunk+moved`` / ``omitted``.
    ``omitted`` lists every hidden field — omissions are never silent.
    ``unresolvable`` lists violations with no movable text (silk graphics
    only); they are the honest residual, counted in ``after_overlaps``."""
    ok: bool
    changed: bool
    before_overlaps: int
    after_overlaps: int
    iterations: int
    actions: list[dict] = field(default_factory=list)
    omitted: list[str] = field(default_factory=list)
    unresolvable: list[list[str]] = field(default_factory=list)
    fab_profile: str = ""

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "changed": self.changed,
            "before_overlaps": self.before_overlaps,
            "after_overlaps": self.after_overlaps,
            "iterations": self.iterations,
            "actions": self.actions,
            "omitted": self.omitted,
            "omitted_count": len(self.omitted),
            "unresolvable": self.unresolvable,
            "fab_profile": self.fab_profile,
        }


def resolve_silk_overlaps(
    pcb_path: Union[Path, str],
    *,
    fab_profile: Union[FabProfile, str, None] = None,
    max_iters: int = 12,
    kicad_cli=None,
) -> SilkLadderReport:
    """Run the shrink → reposition → omit ladder on ``pcb_path`` in place.

    Detection is ``kicad-cli pcb drc`` itself (the shipping gate): a board it
    reports clean of ``silk_overlap`` is returned untouched — byte-identical.
    Otherwise the file is rewritten with minimal, targeted edits (text ``(at)``
    offsets, ``(size)``, ``(hide yes)``) until the DRC count reaches zero, every
    flagged text is omitted, or only immovable silk graphics remain flagged.

    ``fab_profile`` — a :class:`FabProfile`, a profile key, or ``None`` (the
    generic default). Its silk floors bound the ladder; the shrink rungs never
    go below ``min_silk_text_height_mm`` and the acceptance margin never below
    ``min_silk_clearance_mm``. Stroke thickness is never modified: the build
    already drew it at the profile's minimum.
    """
    pcb_path = Path(pcb_path)
    profile = (fab_profile if isinstance(fab_profile, FabProfile)
               else get_fab_profile(fab_profile))
    if kicad_cli is None:
        from silkrein.core.cli import KiCadCli
        kicad_cli = KiCadCli()
    margin = max(_REF_CLEAR_MARGIN_MM, profile.min_silk_clearance_mm)

    with tempfile.TemporaryDirectory(prefix="silk_ladder_") as td:
        tmp = Path(td)
        viols = _silk_violations(pcb_path, kicad_cli, tmp, "0")
        before = len(viols)
        if before == 0:
            # No-op fast path: the file is NOT rewritten — byte-identical.
            return SilkLadderReport(ok=True, changed=False, before_overlaps=0,
                                    after_overlaps=0, iterations=0,
                                    fab_profile=profile.key)

        rung_idx: dict[str, int] = {}
        initial: dict[str, tuple[tuple[float, float], float]] = {}
        flagged_ever: set[str] = set()
        iterations = 0

        while iterations < max_iters and viols:
            board = _parse_board(pcb_path.read_text())
            # One escalation target per violation: the lexicographically-last
            # movable text with rungs left (mirrors the place-time pass's
            # default-first greedy — the first party keeps its geometry).
            escalate: dict[str, list[dict]] = {}
            for items in viols:
                movable = sorted({
                    i["ref"] for i in items
                    if i["ref"] is not None and i["ref"] in board.refs
                    and not board.refs[i["ref"]].hidden})
                if not movable:
                    continue
                candidates = [r for r in movable
                              if rung_idx.get(r, 0) < len(_rungs(
                                  profile, initial.get(r, ((0, 0), board.refs[r].size))[1]))]
                if not candidates:
                    continue
                target = candidates[-1]
                escalate.setdefault(target, []).append({
                    "partners": [r for r in movable if r != target],
                    "has_graphic": any(i["ref"] is None for i in items),
                })
            if not escalate:
                # Nothing movable left to escalate — honest residual.
                break
            iterations += 1

            edits: list[tuple[int, int, str]] = []
            for ref in sorted(escalate):
                t = board.refs[ref]
                flagged_ever.add(ref)
                initial.setdefault(ref, (t.off, t.size))
                base_size = initial[ref][1]
                rungs = _rungs(profile, base_size)
                idx = rung_idx.get(ref, 0)
                chosen: Optional[tuple[str, Optional[float], tuple[float, float]]] = None
                while idx < len(rungs):
                    kind, val = rungs[idx]
                    idx += 1
                    if kind == "shrink":
                        if val < t.size - 1e-9 and _shrink_clears(
                                board, t, val, escalate[ref], margin):
                            chosen = (kind, val, t.off)
                            break
                    elif kind == "move":
                        slot = _find_slot(board, t, val, margin)
                        if slot is not None:
                            chosen = (kind, val, slot)
                            break
                    else:
                        chosen = ("omit", None, t.off)
                        break
                rung_idx[ref] = idx
                if chosen is None:
                    continue
                kind, val, off = chosen
                if kind == "omit":
                    edits.append((t.hide_insert_at, t.hide_insert_at,
                                  f"\n{t.hide_indent}(hide yes)"))
                    t.hidden = True
                    continue
                if off != t.off:
                    s, e = t.at_span
                    edits.append((s, e, f"(at {off[0]:g} {off[1]:g} {t.rot_token})"))
                    t.off = off
                if val is not None and abs(val - t.size) > 1e-9 and t.size_span:
                    s, e = t.size_span
                    edits.append((s, e, f"(size {val:g} {val:g})"))
                    t.size = val
            if not edits:
                continue    # model rejected every rung this round; next loop escalates further
            text = board.text
            for s, e, rep_str in sorted(edits, key=lambda x: x[0], reverse=True):
                text = text[:s] + rep_str + text[e:]
            write_text(pcb_path, text)
            viols = _silk_violations(pcb_path, kicad_cli, tmp, str(iterations))

        # Final accounting off the file as shipped.
        board = _parse_board(pcb_path.read_text())
        actions: list[dict] = []
        omitted: list[str] = []
        for ref in sorted(flagged_ever):
            t = board.refs[ref]
            init_off, init_size = initial[ref]
            if t.hidden:
                action = "omitted"
                omitted.append(ref)
            else:
                shrunk = t.size < init_size - 1e-9
                moved = t.off != init_off
                action = ("shrunk+moved" if shrunk and moved
                          else "shrunk" if shrunk
                          else "moved" if moved
                          else "kept")
            actions.append({
                "ref": ref,
                "action": action,
                "size_mm": t.size,
                "offset_mm": list(t.off),
                "hidden": t.hidden,
                "initial_size_mm": init_size,
                "initial_offset_mm": list(init_off),
            })
        unresolvable = [[i["desc"] for i in items] for items in viols
                        if not any(i["ref"] in board.refs
                                   and not board.refs[i["ref"]].hidden
                                   for i in items if i["ref"] is not None)]
        return SilkLadderReport(
            ok=True,
            changed=True,
            before_overlaps=before,
            after_overlaps=len(viols),
            iterations=iterations,
            actions=actions,
            omitted=omitted,
            unresolvable=unresolvable,
            fab_profile=profile.key,
        )

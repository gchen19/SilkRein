"""Canonicalizer for sch_gd-emitted ``.kicad_sch`` text (Phase-0 task 0b).

The golden harness compares emitted schematics for *equality of meaning*, not
byte-for-byte. Two legitimate emit invariances must be folded out before
comparison:

  1. **UUIDs.** They are identity-derived (``deterministic_uuid(f"wire/{i}")``
     etc.), so they are *stable* — but their stability is a 0a assertion, not
     something this module proves. Here they are normalized to a placeholder so
     the golden never goes red for a UUID drift that 0a is responsible for.
     (If 0a regresses UUID stability, the UUID-stability test catches it; this
     canonicalizer is defensive only.)

  2. **Wire / label / junction emission ORDER.** Wire order is electrically
     meaningless; the serializer emits in list order, which 0a is making a pure
     function of the spec via a total-order sort. This canonicalizer applies the
     SAME total order independently, so it is robust even if 0a has not landed
     yet (it can canonicalize a still-nondeterministic emit into a stable form).

⚠ The sort key is a TOTAL order over the block's full identity — BOTH endpoints
(sorted) + net for a wire, position + text for a label, position for a junction —
NOT one endpoint. A start-point-only key collides for two same-net segments
sharing a start point (a fanout node, an overlapping rail segment, or the
``same_net_doubled_wire`` decoy's deliberately-colliding segments) and an
unstable sort over colliding keys re-introduces the very nondeterminism the sort
is meant to kill. The full-block text is the final tie-break so genuine
duplicates never fall back to list order.
"""

from __future__ import annotations

import re

# A 36-char canonical UUID. Matches the value inside ``(uuid "....")`` and any
# other UUID-shaped token (none others appear in our emit, but be defensive).
_UUID_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
_UUID_PLACEHOLDER = "<UUID>"

# Top-level block kinds whose emission order is electrically meaningless and is
# therefore canonicalized (sorted). Everything else (symbols, lib_symbols,
# rectangle, text_box, sheet_instances, the header scalars) keeps file order —
# the placer emits those deterministically and their order is not the source of
# the nondeterminism the handoff measured.
_REORDERABLE = ("wire", "label", "junction")

# Coordinate token: ``(xy 144.7800 111.7600)`` or ``(at 129.5400 109.2200 180)``.
_XY_RE = re.compile(r"\(xy\s+(-?\d+\.?\d*)\s+(-?\d+\.?\d*)\)")
_AT_RE = re.compile(r"\(at\s+(-?\d+\.?\d*)\s+(-?\d+\.?\d*)(?:\s+(-?\d+\.?\d*))?\)")
_LABEL_TEXT_RE = re.compile(r'^\t\(label\s+"((?:[^"\\]|\\.)*)"')
# A wire's two-endpoint ``(pts (xy ax ay) (xy bx by))`` line.
_PTS_RE = re.compile(
    r"(\(pts\s+)\(xy\s+(-?\d+\.?\d*)\s+(-?\d+\.?\d*)\)\s+"
    r"\(xy\s+(-?\d+\.?\d*)\s+(-?\d+\.?\d*)\)(\))"
)


def _normalize_wire_pts(line: str) -> str:
    """Rewrite a wire's ``(pts (xy a) (xy b))`` so the two endpoints are in a
    canonical (sorted) order. A wire and its direction-reversed twin then emit
    BYTE-IDENTICAL text — closing the canonicalizer gap where the serializer
    picks the ``(pts ...)`` direction nondeterministically (opamp/orient: the
    same wire was emitted A→B on one run, B→A on the next). Endpoint-set sort
    keys already collide for the pair, but their FILE TEXT differed until this
    normalization, so the golden saw a spurious diff."""
    def _sub(m: re.Match) -> str:
        ax, ay, bx, by = (m.group(2), m.group(3), m.group(4), m.group(5))
        p1 = (round(float(ax), 3), round(float(ay), 3))
        p2 = (round(float(bx), 3), round(float(by), 3))
        lo, hi = sorted((p1, p2))
        # Re-emit with the ORIGINAL string formatting preserved by swapping the
        # captured tokens (keeps .4f precision). Determine swap from the rounded
        # comparison, then write the raw captured pairs in that order.
        raw = [(ax, ay), (bx, by)]
        if (round(float(ax), 3), round(float(ay), 3)) != lo:
            raw = list(reversed(raw))
        return (f"{m.group(1)}(xy {raw[0][0]} {raw[0][1]}) "
                f"(xy {raw[1][0]} {raw[1][1]}){m.group(6)}")
    return _PTS_RE.sub(_sub, line)


def normalize_uuids(text: str) -> str:
    """Replace every UUID token with a fixed placeholder."""
    return _UUID_RE.sub(_UUID_PLACEHOLDER, text)


def _round(v: str, ndigits: int = 3) -> float:
    return round(float(v), ndigits)


def _split_top_level_blocks(lines: list[str]) -> list[tuple[str | None, list[str]]]:
    """Partition the body into a sequence of (kind, block_lines).

    A top-level block opens on a line ``\\t(<kind>`` and closes on the matching
    ``\\t)`` (tracked by tab-depth-1 paren balance). Header scalar lines like
    ``\\t(version 20250114)`` are single-line blocks. Lines outside any
    ``\\t(`` block (the ``(kicad_sch`` open, the final ``)``) get kind=None.
    """
    blocks: list[tuple[str | None, list[str]]] = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        m = re.match(r"^\t\(([a-z_]+)", line)
        if not m:
            blocks.append((None, [line]))
            i += 1
            continue
        kind = m.group(1)
        # Single-line block (opens and closes on the same line).
        if line.rstrip().endswith(")") and line.count("(") == line.count(")"):
            blocks.append((kind, [line]))
            i += 1
            continue
        # Multi-line block: consume until the matching tab-depth-1 close ``\t)``.
        block = [line]
        i += 1
        while i < n:
            block.append(lines[i])
            if lines[i] == "\t)":
                i += 1
                break
            i += 1
        blocks.append((kind, block))
    return blocks


def _wire_key(block: list[str]) -> tuple:
    """Total-order key for a ``(wire ...)`` block: (endpoints sorted, net?, text).

    sch_gd wires carry no net in the emitted ``(wire`` block, so the geometric
    endpoints + the full canonical block text are the identity. Both endpoints
    are rounded and sorted so a wire and its reverse sort together; the full
    text is the final tie-break (genuine duplicates never fall to list order).
    """
    pts: list[tuple[float, float]] = []
    for ln in block:
        for mx in _XY_RE.finditer(ln):
            pts.append((_round(mx.group(1)), _round(mx.group(2))))
    endpoints = tuple(sorted(pts))
    return (endpoints, "\n".join(block))


def _label_key(block: list[str]) -> tuple:
    """Total-order key for a ``(label ...)`` block: (pos, rot, text, full text)."""
    text = ""
    if block:
        mt = _LABEL_TEXT_RE.match(block[0])
        if mt:
            text = mt.group(1)
    pos = (0.0, 0.0)
    rot = 0.0
    for ln in block:
        ma = _AT_RE.search(ln)
        if ma:
            pos = (_round(ma.group(1)), _round(ma.group(2)))
            rot = _round(ma.group(3)) if ma.group(3) is not None else 0.0
            break
    return (pos, rot, text, "\n".join(block))


def _junction_key(block: list[str]) -> tuple:
    """Total-order key for a ``(junction ...)`` block: (pos, full text)."""
    pos = (0.0, 0.0)
    for ln in block:
        ma = _AT_RE.search(ln)
        if ma:
            pos = (_round(ma.group(1)), _round(ma.group(2)))
            break
    return (pos, "\n".join(block))


_KEYFN = {"wire": _wire_key, "label": _label_key, "junction": _junction_key}


def canonicalize(sch_text: str, *, sort_blocks: bool = True,
                 normalize_uuid: bool = True) -> str:
    """Return a canonical form of ``sch_text`` suitable for golden comparison.

    (a) UUIDs → ``<UUID>`` placeholder (defensive; their stability is a 0a
        assertion, asserted separately — see ``uuid_set``).
    (b) ``wire`` / ``label`` / ``junction`` blocks are sorted by a total-order
        key over BOTH endpoints + net/text, in place (each contiguous run of a
        reorderable kind is sorted; non-reorderable blocks keep file order).

    The two flags exist so the harness can A/B (e.g. compare with UUIDs kept).
    """
    # UUID-normalize first so the sort keys (which include full block text) are
    # computed on the placeholder form — a UUID drift then never reorders blocks.
    if normalize_uuid:
        sch_text = normalize_uuids(sch_text)
    if not sort_blocks:
        return sch_text

    # Preserve a trailing newline if present, then operate on lines.
    trailing_nl = sch_text.endswith("\n")
    lines = sch_text.split("\n")
    if trailing_nl and lines and lines[-1] == "":
        lines = lines[:-1]

    blocks = _split_top_level_blocks(lines)

    # Direction-normalize every wire's (pts ...) BEFORE keying/sorting so a wire
    # and its reversed twin emit identical text (closes the orient-direction gap).
    blocks = [
        (kind, [_normalize_wire_pts(ln) for ln in blk] if kind == "wire" else blk)
        for (kind, blk) in blocks
    ]

    # GLOBAL per-kind sort (NOT per-contiguous-run): gather EVERY block of a
    # reorderable kind wherever it sits in the file, sort that whole population
    # by the total-order key, and re-place the sorted blocks into the SLOTS that
    # kind occupied (in document order). This is robust to a reorder that
    # interleaves a wire with a junction/label (which a per-run sort would split
    # into independently-sorted runs → different output for the same block set).
    out_blocks: list[tuple[str | None, list[str]]] = list(blocks)
    for kind in _REORDERABLE:
        slots = [i for i, (k, _) in enumerate(out_blocks) if k == kind]
        if len(slots) < 2:
            continue
        keyfn = _KEYFN[kind]
        population = [out_blocks[i] for i in slots]
        population.sort(key=lambda b: keyfn(b[1]))
        for slot, blk in zip(slots, population):
            out_blocks[slot] = blk

    out_lines: list[str] = []
    for _, blk in out_blocks:
        out_lines.extend(blk)
    result = "\n".join(out_lines)
    if trailing_nl:
        result += "\n"
    return result


def uuid_set(sch_text: str) -> frozenset[str]:
    """The set of UUIDs present in ``sch_text`` — for the 0a UUID-stability
    assertion (assert the SET is invariant across emits, do not strip-and-forget).
    """
    return frozenset(_UUID_RE.findall(sch_text))


if __name__ == "__main__":  # tiny self-check
    sample = (
        "(kicad_sch\n"
        '\t(uuid "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")\n'
        "\t(wire\n\t\t(pts (xy 2.0 0.0) (xy 1.0 0.0))\n"
        '\t\t(uuid "11111111-1111-1111-1111-111111111111")\n\t)\n'
        "\t(wire\n\t\t(pts (xy 0.0 0.0) (xy 1.0 0.0))\n"
        '\t\t(uuid "22222222-2222-2222-2222-222222222222")\n\t)\n'
        ")\n"
    )
    print(canonicalize(sample))
    print("uuids:", sorted(uuid_set(sample)))

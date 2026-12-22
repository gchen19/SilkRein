"""The refine descent's memo of whole ``_score`` answers, keyed on the GEOMETRY (SR-3044).

``FrameScoreMemo`` keys a repeated frame on its built pool, so a repeat still pays
for the build — half of a score. But a repeat is already visible in the descent's
own state: ``candidates_for`` offers the same ``(dx, dy)`` under more than one reason
(the 2.54 mm clearance push is also the 2.54 mm spread, the fine drop a spread step)
and a rejected nudge is reverted, so the same geometry comes back. Measured on
2026-11-29's main, 22 % of adp5052's 3 667 scores and 21 % of ltm4644's 2 176 repeat a
frame of the last few.

**What the key holds** is every input of a score the descent can change: part positions,
wires, labels, power glyphs and no-connects (``_translate_cap`` and pass 2's label slide
write nothing else; the pool build itself moves a relocated power glyph). Everything
else a score reads — catalog, spec, flags, hints — is fixed for the pass. **What a hit
replays** is the answer AND the glyph state the build left behind
(``_joint_relocate_boxed_ics`` runs inside it), so the geometry after a hit is the
geometry after a recompute.

``KICAD_MCP_SCORE_INPUT_SHADOW=N`` recomputes every Nth hit and asserts both equal.
"""
from __future__ import annotations

import os
from collections import OrderedDict

#: Entries kept, least recently used dropped. A repeat comes from the same cap's
#: candidate list (at most 16 nudges) or the running baseline.
_MAX_ENTRIES = 64


def _glyphs(power_symbols) -> tuple:
    return tuple(
        (ps.at, ps.net, ps.rotation, ps.outward, ps.sym_at, tuple(ps.stub), ps.lib,
         ps.flag_at, tuple(ps.flag_stub)) for ps in power_symbols)


def _restore_glyph(ps, state) -> None:
    """Every field :func:`_glyphs` read, so a build pass that learns to move one more
    of them (SR-3076 carries a glyph's own flag) is replayed whole."""
    (ps.at, ps.net, ps.rotation, ps.outward, ps.sym_at, stub, ps.lib, ps.flag_at,
     flag_stub) = state
    ps.stub, ps.flag_stub = list(stub), list(flag_stub)


def score_input_key(geometry, parts) -> tuple:
    """Everything of ``geometry`` / ``parts`` a refine score reads and the pass moves."""
    return (
        tuple((r, p.at_mm, p.rotation_deg, getattr(p, "mirror", None)) for r, p in parts.items()),
        tuple((w.a, w.b, w.net) for w in geometry.wires),
        tuple((lab.at, lab.net, lab.rotation, lab.justify) for lab in geometry.labels),
        _glyphs(geometry.power_symbols),
        tuple(geometry.no_connects),
    )


class ScoreInputMemo:
    """Geometry → ``(answer, glyphs after the build)`` for one descent."""

    def __init__(self) -> None:
        self._entries: OrderedDict = OrderedDict()
        self.hits = 0
        self.misses = 0
        self._shadow_every = int(os.environ.get("KICAD_MCP_SCORE_INPUT_SHADOW", "0") or 0)
        self._shadow_countdown = self._shadow_every

    def answer(self, geometry, parts, compute):
        """``compute()`` for the current geometry, replayed when it was seen."""
        key = score_input_key(geometry, parts)
        try:
            seen = self._entries.get(key)
        except TypeError:              # a caller's point is a list: no key, no memo
            return compute()
        if seen is not None and not self._verify_due():
            self._entries.move_to_end(key)
            self.hits += 1
            result, after = seen
            if after is not None:
                for ps, state in zip(geometry.power_symbols, after, strict=True):
                    _restore_glyph(ps, state)
            return result
        result = compute()
        glyphs = _glyphs(geometry.power_symbols)
        # None: the build moved no glyph, so a replay has nothing to write.
        after = None if glyphs == key[3] else glyphs
        if seen is None:
            self.misses += 1
            self._entries[key] = (result, after)
            if len(self._entries) > _MAX_ENTRIES:
                self._entries.popitem(last=False)
        else:
            self.hits += 1
            assert seen == (result, after), (
                "ScoreInputMemo shadow: replayed score diverged from a recompute")
        return result

    def _verify_due(self) -> bool:
        if not self._shadow_every:
            return False
        self._shadow_countdown -= 1
        if self._shadow_countdown > 0:
            return False
        self._shadow_countdown = self._shadow_every
        return True

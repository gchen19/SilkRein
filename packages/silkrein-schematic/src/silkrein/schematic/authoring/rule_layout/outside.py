"""What a block has to know of the rest of its project (#719).

A sheet drawn alone needs nothing of this. A block of a larger drawing does: some of its nets go
on elsewhere, and what the engine would find out by itself (a net that nothing drives, a name that
nobody needs) is then wrong. The caller puts an :class:`Outside` on the spec under :data:`KEY`;
the spec travels with every reading, model and drawing, so each pass can ask :func:`outside`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from silkrein.schematic.authoring.sch import emit

KEY = "_outside"
STAND_IN = "PORT9"  # refs of the parts that hold the place of a port while a block is laid out


@dataclass(frozen=True)
class Outside:
    """``ports``: ``{net: shape of its hierarchical label}`` for the signals that go on outside the
    block, ``None`` where another block of the same sheet has that label. ``away``: every net that
    has pins outside, ``rails`` those of them that are a supply or a ground. ``alike``: the symbols
    of chips that the project uses more than once, which keep one look."""

    ports: Mapping[str, str | None] = field(default_factory=dict)
    away: frozenset[str] = frozenset()
    rails: frozenset[str] = frozenset()
    alike: frozenset[str] = frozenset()

    @property
    def is_block(self) -> bool:
        """Is this a block of something larger, and no sheet of its own?"""
        return self is not _NOTHING

    def __deepcopy__(self, memo):
        return self


_NOTHING = Outside()


def outside(spec) -> Outside:
    """What the spec says of its surroundings; nothing for a sheet of its own."""
    return spec.get(KEY) or _NOTHING


def ports_to_name(m) -> set[str]:
    """The ports that get their name on a wire of the block: those without a stand-in, which
    carries the name already."""
    return {n for n in outside(m.source).ports if m.c(n) == "S"
            and not any(r.startswith(STAND_IN) for r, _p in m.nodes_of.get(n, ()))}  # fmt: skip


def label_writer(spec):
    """The writer of the net names of a sheet. The first name of a port is its hierarchical label,
    and a supply that only a name can show gets a global one."""
    here = outside(spec)
    if not here.is_block:
        return emit.emit_label
    done = set()

    def write(text, at, uuid, *, justify, rotation_deg):
        side = justify.split()[0]
        if text in here.rails:
            return emit.emit_global_label(text, at, uuid, rotation_deg=rotation_deg, justify=side)
        shape = here.ports.get(text)
        if shape is None or text in done:
            return emit.emit_label(text, at, uuid, justify=justify, rotation_deg=rotation_deg)
        done.add(text)
        return emit.emit_hierarchical_label(
            text, at, uuid, shape=shape, rotation_deg=rotation_deg, justify=side
        )

    return write

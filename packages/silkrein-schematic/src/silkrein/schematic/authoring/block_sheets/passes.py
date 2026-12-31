"""The order in which a block that the rule layout has drawn is finished.

The rule layout draws a circuit of its own well. A block of a larger drawing needs more: its nets go
on elsewhere, its supplies are fed elsewhere, and it shares a page. Every pass here comes from a
note of the repository's owner on drawings of whole projects (#719). A pass changes a drawing only
when no count of :mod:`.verdict` rises by it, and what it did is counted under a few words in
``done``.

First names and symbols move (:data:`_TIDY`), then parts too (:data:`_PLACE`).
"""

from __future__ import annotations

import collections
import copy
from collections.abc import Mapping
from dataclasses import dataclass, field

from .alike_parts import arrays, chained
from .at_pins import at_their_pin
from .capacitors import banked, small_first, told
from .guards import guards_wired
from .names import (
    clear_of_names,
    even_stubs,
    names_clear_of_ports,
    names_not_buses,
    names_not_loops,
    no_loose_names,
    ports_off_wires,
    said_once,
    short_stubs,
    upright_names_clear,
)
from .nearer import brought_near, off_detours, short_tails
from .rows import bars_shown, one_pattern
from .sections import folded
from .supplies import (
    own_symbols,
    rail_symbols,
    straight_pulls,
    symbols_apart,
    symbols_at_their_pin,
    symbols_off_wires,
)
from .texts import captions_apart, divider_notes, ends_off, notes_apart, sources_off_wires
from .turned import mirrored, mirrored_groups
from .verdict import faults_of, worse, wrong_nets
from .wiring import copied, take_over


@dataclass(frozen=True)
class Facts:
    """What the rest of the project says about a block, in words for its comments. ``readers``:
    ``{net: who measures it elsewhere}``, ``feeds``: ``{supply: whom it feeds}``, ``decouples``:
    ``{capacitor: the part it is for}``, ``titles``: ``{unit of a chip: what its section is}``."""

    readers: Mapping[str, str] = field(default_factory=dict)
    feeds: Mapping[str, str] = field(default_factory=dict)
    decouples: Mapping[str, str] = field(default_factory=dict)
    titles: Mapping[str, str] = field(default_factory=dict)


_TIDY = (
    names_not_buses,
    no_loose_names,
    *[short_stubs] * 3,  # a name may find room once its neighbour has moved
    rail_symbols,
    own_symbols,
    symbols_at_their_pin,
    straight_pulls,
    clear_of_names,
    names_clear_of_ports,
)
_PLACE = (
    names_not_loops,
    at_their_pin,
    mirrored,
    guards_wired,
    one_pattern,
    arrays,
    chained,
    mirrored_groups,
    brought_near,
    said_once,
    short_tails,
    off_detours,
    at_their_pin,
    symbols_off_wires,
    upright_names_clear,
    banked,
    small_first,
    bars_shown,
    ports_off_wires,
    even_stubs,
    ends_off,
    symbols_apart,
    sources_off_wires,
    captions_apart,
    notes_apart,
)
# these do not look at the counts themselves
_UNCHECKED = {symbols_off_wires, small_first, said_once, ends_off, captions_apart, notes_apart}


def finished(d, facts: Facts) -> tuple:
    """``(a finished copy of the drawing, {what was done: how often})``."""
    d, done = copied(d), collections.Counter()
    for step in _TIDY:
        _sound(step, d, done)
    for step in (
        *_PLACE,
        lambda d, done: told(d, done, facts.feeds, facts.decouples),
        lambda d, done: folded(d, done, facts.titles),
    ):
        more = {"decouples": facts.decouples} if step is small_first else {}
        _placed(step, d, done, **more)
    divider_notes(d, done, facts.readers)
    return d, done


def _sound(step, d, done) -> None:
    """One step of the tidying, taken back when a net is not what it was: a wire that ends on the
    point of another name joins two nets, and no look at boxes and texts sees that."""
    kept = ("wires", "labels", "powers", "notes", "parts", "text")
    before = {k: copy.copy(getattr(d, k)) for k in kept}
    wrong = wrong_nets(d)
    step(d, done)
    if wrong_nets(d) - wrong:
        for k, v in before.items():
            setattr(d, k, v)
        done[f"given up: {step.__name__}"] += 1


def _placed(step, d, done, **more) -> None:
    """One step that moves parts, on a copy. A step that fails leaves the drawing as it was, and is
    counted: a sheet is worth more than a nicer place for one part."""
    new, did = copied(d), collections.Counter()
    try:
        step(new, did, **more)
    except Exception as e:
        done[f"given up: {type(e).__name__}"] += 1
        return
    if not did:
        return
    if step in _UNCHECKED and worse(faults_of(d), faults_of(new)):
        done[f"given up: {step.__name__}"] += 1
        return
    take_over(d, new)
    done.update(did)

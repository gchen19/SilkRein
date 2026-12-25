"""Outputs that are tied straight to the pin that watches them: the minus input of a follower, the
feedback or sense pin of a regulator. That tie is a feedback tap like any other (O5), so a wire
draws it, wherever else on the sheet the net goes by its name."""

from __future__ import annotations

from collections import defaultdict

_WATCHES = frozenset({"inverting", "feedback"})


def own_taps(nets, role):
    """``{(part, net): (its outputs, its pins that watch them)}``, the pins as pads. ``nets`` are
    those of a spec, ``role(ref, pad)`` says what a pin does."""
    out = {}
    for net in nets:
        does = defaultdict(lambda: defaultdict(list))
        for ref, pad in net["nodes"]:
            does[str(ref)][role(str(ref), str(pad))].append(str(pad))
        for ref, pads in does.items():
            watch = [p for r in sorted(_WATCHES) for p in pads.get(r, ())]
            if watch and "output" in pads:
                out[ref, net["name"]] = (tuple(pads["output"]), tuple(watch))
    return out

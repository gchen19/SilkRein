"""The common line of a circuit whose ground nobody named and no pin gives away.

An op-amp has no ground pin, and its negative supply is the ground of the sheet only where the
circuit has a single supply. Between two supplies there is a third net, the common one, and
calling the negative rail ``GND`` beside it would be false. An adjustable regulator has no ground
pin either; what its capacitors and its connectors return to is the ground.
"""

from __future__ import annotations

from .values import REGULATORS

_MADE = frozenset({"output", "switch", "bootstrap", "supply", "negative_supply", "return", "bias"})
_STORES = ("capacitor", "polarized_capacitor", "battery")


class CommonNet:
    """Finds the common net. ``nodes``: ``{net: [(ref, pad)]}``; ``does``: ``{net: {role: refs}}``
    of the pins of the devices on it. ``driven``: the nets with an output on them."""

    def __init__(self, parts, nodes, does, driven=frozenset()):
        self.parts, self.nodes, self.does, self.driven = parts, nodes, does, driven
        self.on = {}  # part -> its nets
        for net, pins in nodes.items():
            for ref, _pad in pins:
                self.on.setdefault(ref, set()).add(net)

    def _kinds(self, net, *kinds):
        """The parts of these kinds on a net."""
        return {r for r, _p in self.nodes[net] if r in self.parts and self.parts[r].kind in kinds}

    def _held(self, net, rails):
        """The rails that a capacitor or a battery ties to the net."""
        return {n for r in self._kinds(net, *_STORES) for n in self.on[r] & rails if n != net}

    def _free(self, net):
        """Three pins or more are on the net, and no chip makes it."""
        return len(self.nodes[net]) > 2 and net not in self.driven \
            and not _MADE & self.does[net].keys()

    def between(self, low, highs):
        """The net between the negative supply ``low`` and the positive ones, or ``None`` where
        ``low`` is the lower end of a single supply. A capacitor or a battery ties it to both, or
        it comes in on the connector of both and is the return of another one. A divider from one
        to the other makes a reference, no common, and so does a battery across the two."""
        if any(self.on[r] & highs for r in self._kinds(low, "battery")):
            return None
        hit = [n for n in self.nodes if n != low and n not in highs and self._free(n)
               and self._ties(n, low, highs) and not self._divided(n, low, highs)]
        return max(hit, key=lambda n: (len(self.nodes[n]), n), default=None)

    def _ties(self, net, low, highs):
        if self._held(net, {low}) and self._held(net, highs):
            return True
        plugs = self._kinds(net, "connector")
        feeds = any(low in self.on[r] and self.on[r] & highs for r in plugs)
        busier = len(self.nodes[net]) > len(self.nodes[low])  # than the low end, so it is no signal
        return feeds and busier and any(low not in self.on[r] for r in plugs)

    def _divided(self, net, low, highs):
        far = {n for r in self._kinds(net, "resistor") for n in self.on[r]}
        return low in far and bool(far & highs)

    def returned(self):
        """The net that the capacitors at a regulator without a ground pin stand on, with a
        connector or a battery on it, or ``None``."""
        rails = {n for n, does in self.does.items()
                 for role in ("input", "output") for r in does.get(role, ())
                 if self.parts[r].kind in REGULATORS}
        hit = [n for n in self.nodes if n not in rails and self._free(n) and self._held(n, rails)
               and self._kinds(n, "connector", "battery")]
        return max(hit, key=lambda n: (len(self._held(n, rails)), len(self.nodes[n]), n),
                   default=None)

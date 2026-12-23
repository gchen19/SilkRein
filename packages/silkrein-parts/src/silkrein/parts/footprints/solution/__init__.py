"""#595 — whole solutions compared: a regulator with everything it needs around it.

``surface`` is the entry (:func:`~.surface.compare_solutions`). ``inputs`` reads the spec and
the candidates and refuses what is ambiguous. ``needs`` works out what each candidate needs
around it from the operating point, with ``stage`` (the waveforms of each topology) and
``derating`` (what is left of a ceramic capacitor). ``circuit`` reads a saved application
circuit. ``bill`` puts the parts list together, each line with where it is from, and
``choose`` finds the real parts for it among the caller's; ``search`` picks one for each place,
for all places together, and ``settle`` keeps the best list that comes of it. ``totals`` adds
up cost, area, height, count and stock, and says of each total whether it is one or only a
lower bound.
``verdict`` holds them to the limits and orders the candidates, ``report`` writes them down
for the result and for the comparison page of :mod:`..compare`.
"""

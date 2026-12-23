"""#596 — candidate parts through one SPICE test bench, one row of figures each.

``compare`` is the entry (:func:`~.compare.compare_candidates`). ``benches`` checks the
request, ``switchers`` / ``linear`` / ``opamp`` write a part's model from checked numbers,
``vendor`` admits a vendor library, ``decks`` writes every part its own deck,
``waveform`` and ``figures`` turn a waveform into figures, ``rows`` says how far each figure
can be trusted, ``ranking`` orders what may be ordered, ``curves`` shortens a waveform without
losing its extremes and ``overlay`` draws the parts over each other. ``result`` is the short
form of a ``spice_simulate`` result.
"""

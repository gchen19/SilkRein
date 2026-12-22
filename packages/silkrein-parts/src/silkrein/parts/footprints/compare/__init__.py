"""#597 — candidates side by side, and the record of which one was chosen.

``surface`` is the entry (:func:`~.surface.compare_parts`): it takes out what may not be
stored (``display_only``), has triage judge the rest, and writes what ``model`` makes of
it: ``cells`` and ``supply_cells`` hold a value with its condition and source, ``reasons``
says why a part lost and what would change that, ``charts`` lays curves on common axes.
``page`` (with ``plot_svg``, ``scales``, ``page_style.css`` and ``page_script.js``) and
``table_csv`` are the two views of that model. ``selection`` records a choice made from a
saved comparison and checks a design against it. ``words`` and ``files`` are shared.
"""

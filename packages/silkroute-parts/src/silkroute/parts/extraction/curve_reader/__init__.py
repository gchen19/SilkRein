"""#593 — a datasheet page's vector drawing to its characteristic curves.

* :mod:`.page`: poppler's strokes, images and words of one page;
* :mod:`.text`: tick labels, axis titles and lines of text;
* :mod:`.axes`: the frames, and the fit of tick labels to gridlines;
* :mod:`.trace`: the strokes in a frame, joined into curves;
* :mod:`.labels`: which text belongs to which curve;
* :mod:`.surroundings`: captions and conditions;
* :mod:`.reader`: a page's plots, and each one that was refused;
* :mod:`.check_image`: the picture a person checks a plot against.

What is stored and how a value is read off it is in
:mod:`silkroute.parts.extraction.characteristic_curves`.
"""

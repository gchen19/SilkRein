# silkrein: alias of silkrein.parts.extraction.pdf_slicer
"""Moved to ``silkrein.parts.extraction.pdf_slicer`` (SR-3092, epic SR-3084).

This name stays importable until v1.0: importing it hands back the moved
module itself, so both names are the same module object, and a monkeypatch through
either name patches the one module.
"""
import sys

from silkrein.parts.extraction import pdf_slicer as _impl

sys.modules[__name__] = _impl

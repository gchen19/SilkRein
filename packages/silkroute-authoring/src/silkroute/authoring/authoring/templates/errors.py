"""Errors for the design-template library."""
from __future__ import annotations


class TemplateError(ValueError):
    """Raised when a template name is unknown or its parameters are invalid.

    Subclasses ``ValueError`` so existing callers that catch value errors keep
    working; the message is always user-actionable (what was wrong + how to
    fix it, e.g. the achievable range for an out-of-range frequency).
    """

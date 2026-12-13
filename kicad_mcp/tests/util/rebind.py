"""Rebind a name on a split module AND on every sibling that imported it (SR-1686).

After a pure move behind a re-exporting façade (SR-1667), a helper such as
``_inrepo_krt`` lives in ``routability_krt_install`` — and ``routability_backend``,
which calls it from ``available()``, holds its OWN binding taken at import time.
``monkeypatch.setattr(routability, "_inrepo_krt", fake)`` then patches a re-export
nobody calls through, and which of the two live bindings a test must patch depends
on which caller it drives. That is a fact about the seam, not about the test, so
the test should not have to know it: this patches every module under the façade's
name that binds the attribute.
"""
from __future__ import annotations

import sys
from types import ModuleType


def rebind_everywhere(monkeypatch, facade: ModuleType, name: str, value) -> list[str]:
    """``monkeypatch.setattr`` ``name`` on ``facade`` and on every imported module whose
    name is ``facade.__name__ + "_<sibling>"`` that has the attribute. Returns the
    module names patched, so a test can assert the seam it expects is covered."""
    prefix = facade.__name__
    patched: list[str] = []
    for modname in sorted(sys.modules):
        if modname == prefix or modname.startswith(prefix + "_"):
            mod = sys.modules[modname]
            if mod is not None and hasattr(mod, name):
                monkeypatch.setattr(mod, name, value)
                patched.append(modname)
    assert patched, f"{prefix}: nothing binds {name!r}"
    return patched

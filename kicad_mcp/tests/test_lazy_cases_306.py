"""``tests/_lazy_cases.py``: a corpus fixture builds only what a test reads (#306)."""
from __future__ import annotations

import pytest

from tests._lazy_cases import LazyCases


def test_a_case_is_built_on_first_read_and_once():
    built: list[str] = []
    cases = LazyCases(["a", "b", "a"], lambda name: built.append(name) or name.upper())
    assert "a" in cases and "z" not in cases and len(cases) == 2 and list(cases) == ["a", "b"]
    assert built == []
    assert cases["b"] == "B" and cases["b"] == "B"
    assert built == ["b"]
    assert dict(cases.items()) == {"a": "A", "b": "B"}
    assert built == ["b", "a"]


def test_an_unknown_name_is_a_key_error_and_builds_nothing():
    built: list[str] = []
    with pytest.raises(KeyError):
        LazyCases(["a"], built.append)["z"]
    assert built == []


def test_a_failed_build_is_not_kept():
    calls: list[str] = []

    def make(name: str) -> str:
        calls.append(name)
        if len(calls) == 1:
            raise RuntimeError(name)
        return name
    cases = LazyCases(["a"], make)
    with pytest.raises(RuntimeError):
        cases["a"]
    assert cases["a"] == "a" and calls == ["a", "a"]

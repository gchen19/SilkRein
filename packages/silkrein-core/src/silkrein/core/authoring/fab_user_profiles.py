"""Manufacturers added without touching the package.

``$SILKREIN_FAB_PROFILES`` names a directory; every ``*.toml`` in it is a
manufacturer file in the format of the built-in ones (:mod:`.fab_profile_data`).
Its profiles join ``FAB_PROFILES`` when the package is imported, so they are listed,
resolved and checked like any other.

A file is taken whole or not at all. One that fails the format, or that uses a
manufacturer, profile or stackup name already taken, is left out and named in
:data:`LOAD_ERRORS`, which ``list_fab_profiles`` returns and the "not known" error of
a ``fab_profile`` quotes. It never stops the import: the other files still work.
"""
from __future__ import annotations

import os
from pathlib import Path

from .fab_profile_data import FabDataError, FabFile, load_fab_file
from .fab_stackup_catalog import load_catalog, replace_user_stackups

USER_DIR_ENV = "SILKREIN_FAB_PROFILES"

#: ``{"file", "reason"}`` of every user file that was refused.
LOAD_ERRORS: list[dict[str, str]] = []
_LOADED: dict[str, FabFile] = {}


def _taken(new: FabFile, makers: set[str], keys: set[str], stackups: set[str]) -> str | None:
    """What ``new`` would redefine, or ``None``."""
    if new.key in makers:
        return f"manufacturer.key {new.key!r} is already taken"
    for what, mine, there in (("profile", new.profiles, keys),
                              ("stackup", new.stackups, stackups)):
        if twice := sorted(set(mine) & there):
            return f"{what} name(s) {twice} are already taken"
    return None


def _read(folder: Path, built_in: dict[str, FabFile]
          ) -> tuple[dict[str, FabFile], list[dict[str, str]]]:
    """``(files, errors)`` of a directory, checked against the built-in names."""
    if not folder.is_dir():
        return {}, [{"file": str(folder), "reason": f"${USER_DIR_ENV} is not a directory"}]
    good: dict[str, FabFile] = {}
    errors = []
    makers = set(built_in)
    keys = {k for f in built_in.values() for k in f.profiles}
    stackups = set(load_catalog())
    for path in sorted(folder.glob("*.toml")):
        try:
            got = load_fab_file(path)
        except FabDataError as exc:
            errors.append({"file": path.name, "reason": str(exc)})
            continue
        except (TypeError, ValueError, KeyError, AttributeError) as exc:
            # a value of a type no check expected: still this file's fault alone
            errors.append({"file": path.name, "reason": (
                f"fab data file {path.name}: {type(exc).__name__}: {exc}")})
            continue
        reason = _taken(got, makers, keys, stackups)
        if reason is not None:
            errors.append({"file": path.name, "reason": f"fab data file {path.name}: {reason}"})
            continue
        good[path.name] = got
        makers.add(got.key)
        keys |= set(got.profiles)
        stackups |= set(got.stackups)
    return good, errors


def register_user_profiles(folder: Path | str | None = None) -> list[str]:
    """Load ``folder``, or ``$SILKREIN_FAB_PROFILES``, in place of whatever an
    earlier call loaded; returns the profile keys added. With neither, the user
    profiles are taken out."""
    from . import board_spec_fabs as fabs  # it calls this when it is imported
    folder = folder or os.environ.get(USER_DIR_ENV)
    for old in _LOADED.values():
        for key in old.profiles:
            fabs.FAB_PROFILES.pop(key, None)
    replace_user_stackups([n for f in _LOADED.values() for n in f.stackups], {})
    good, errors = _read(Path(folder).expanduser(), fabs._FILES) if folder else ({}, [])
    _LOADED.clear()
    _LOADED.update(good)
    LOAD_ERRORS[:] = errors
    replace_user_stackups([], {n: e for f in good.values() for n, e in f.stackups.items()})
    added = {k: p for f in good.values() for k, p in f.profiles.items()}
    fabs.FAB_PROFILES.update(added)
    return list(added)

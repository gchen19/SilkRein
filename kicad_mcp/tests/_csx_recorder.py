"""The whole openEMS export, run without openEMS: ``CSXCAD`` replaced by a recorder."""
from __future__ import annotations

import sys
import types

from silkrein.em.openems.antenna_estimate import _Prop, _Recorder


class _Material(_Prop):
    def SetMaterialProperty(self, **kw) -> None:
        self._base.update(kw)

    def SetIsotropy(self, _value) -> None:
        pass


class ContinuousStructure(_Recorder):
    """What :func:`silkrein.em.openems.export.export_to_csxcad` asks of one; every
    solid it draws is a dict in ``prims``."""

    def AddMetal(self, name):
        return _Material(self.prims, metal=True, name=name)

    def AddConductingSheet(self, name, **_kw):
        return _Material(self.prims, metal=True, name=name)

    def AddMaterial(self, name, epsilon=1.0, **_kw):
        return _Material(self.prims, metal=False, name=name, eps_r=epsilon)

    def GetGrid(self):
        return types.SimpleNamespace(SetDeltaUnit=lambda _unit: None)


def install(monkeypatch) -> None:
    fake = types.ModuleType("CSXCAD")
    fake.ContinuousStructure = ContinuousStructure
    monkeypatch.setitem(sys.modules, "CSXCAD", fake)

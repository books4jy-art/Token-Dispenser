"""Fixes for save formats the pinned BCSFE version gets wrong. Loaded by every worker run.

Each fix keeps BCSFE writing the save back byte-for-byte as the game wrote it.
"""
from __future__ import annotations

import sys


def _cleared_slots(core) -> None:
    """Game 16.0 stores small numbers (seen: 2) in the map after the cleared slots, which
    BCSFE reads as yes/no and writes back as 1. Keep each value as its raw byte."""
    cls = core.ClearedSlots
    mod = sys.modules[cls.__module__]

    def read(stream):
        cleared_slots = mod.ClearedSlotsCat.read(stream)
        cleared_stage_slots = mod.ClearedStageSlots.read(stream)
        unknown = {}
        for _ in range(stream.read_short()):
            key = stream.read_short()
            unknown[key] = stream.read_ubyte()
        return cls(cleared_slots, cleared_stage_slots, unknown)

    def write(self, stream):
        self.cleared_slots.write(stream)
        self.cleared_stage_slots.write(stream)
        stream.write_short(len(self.unknown))
        for key, value in self.unknown.items():
            stream.write_short(key)
            stream.write_ubyte(int(value))

    cls.read = staticmethod(read)
    cls.write = write


def install(core) -> None:
    _cleared_slots(core)

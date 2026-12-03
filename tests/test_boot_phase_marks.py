"""RESTART-GAP-EXIT-FIRST boot-phase timing (2026-12-03): observability only.

The marks must never break startup and must print one parseable line per phase.
"""
from __future__ import annotations

import re

import src.main as m


def test_boot_mark_prints_one_parseable_line(capsys):
    m._boot_mark("unit phase")
    err = capsys.readouterr().err
    assert re.fullmatch(r"boot-phase: unit phase \+\d+\.\ds since process start\n", err), err


def test_boot_mark_never_raises_when_proc_is_unreadable(monkeypatch, capsys):
    import builtins

    def boom(*a, **k):
        raise OSError("no /proc here")

    monkeypatch.setattr(builtins, "open", boom)
    m._boot_mark("no proc")  # must not raise
    monkeypatch.undo()
    assert capsys.readouterr().err == ""


def test_main_marks_the_boot_phases_in_order():
    import inspect

    src = inspect.getsource(m.main)
    order = ["main() entered", "settings built", "startup validated", "WAL step done",
             "exit-evaluation thread started"]
    pos = [src.index(f'_boot_mark("{label}")') for label in order]
    assert pos == sorted(pos)

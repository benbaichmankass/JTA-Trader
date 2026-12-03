"""RESTART-GAP-EXIT-FIRST (2026-12-03): `import ccxt` must not let its vendored versioneer run git over the bot repo."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from src.utils import ccxt_import as ci


def test_git_dir_is_neutral_during_the_import_and_restored_after(monkeypatch):
    monkeypatch.delenv("GIT_DIR", raising=False)
    seen = {}

    def fake_import():
        seen["during"] = os.environ.get("GIT_DIR")
        return "module"

    assert ci.import_ccxt(fake_import) == "module"
    assert seen["during"] == ci.NO_REPO
    assert "GIT_DIR" not in os.environ


def test_an_existing_git_dir_is_restored_even_when_the_import_raises(monkeypatch):
    monkeypatch.setenv("GIT_DIR", "/somewhere/.git")

    def boom():
        raise ImportError("no ccxt")

    with pytest.raises(ImportError):
        ci.import_ccxt(boom)
    assert os.environ["GIT_DIR"] == "/somewhere/.git"


def test_a_cached_ccxt_short_circuits(monkeypatch):
    sentinel = object()
    monkeypatch.setitem(sys.modules, "ccxt", sentinel)
    assert ci.import_ccxt() is sentinel


def test_the_neutral_git_dir_makes_git_fail_fast_so_versioneer_falls_back():
    r = subprocess.run(["git", "rev-parse", "--git-dir"], env={**os.environ, "GIT_DIR": ci.NO_REPO},
                       capture_output=True, text=True, timeout=20)
    assert r.returncode != 0, "versioneer must see 'not a repository' and fall back to 0+unknown"


def test_bybit_connector_goes_through_the_helper():
    import inspect

    import src.exchange.bybit_connector as bc

    src = inspect.getsource(bc)
    assert "import_ccxt()" in src and "\nimport ccxt\n" not in src

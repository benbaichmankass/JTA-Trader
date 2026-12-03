"""RESTART-GAP-EXIT-FIRST (2026-12-03): `import ccxt` must not let its vendored versioneer run git over the bot repo.

A fake `ccxt` package with the same shape as the real one (static_dependencies/<pkg>/_version.py called from the package __init__) proves
the stub is used, the real versioneer function is never run, the environment is untouched, and the stubs are removed afterwards.
"""
from __future__ import annotations

import os
import sys
import textwrap

import pytest

from src.utils import ccxt_import as ci


def _make_fake_ccxt(root, marker):
    pkg = root / "ccxt" / "static_dependencies" / "toolz"
    pkg.mkdir(parents=True)
    (root / "ccxt" / "__init__.py").write_text("from .static_dependencies import toolz\n__version__ = '9.9.9'\n")
    (root / "ccxt" / "static_dependencies" / "__init__.py").write_text("")
    (pkg / "__init__.py").write_text(textwrap.dedent("""
        from ._version import get_versions
        __version__ = get_versions()['version']
    """))
    (pkg / "_version.py").write_text(textwrap.dedent(f"""
        def get_versions():
            open({str(marker)!r}, 'w').write('git scan ran')   # stands in for the git subprocess
            return {{'version': '1.2.3'}}
    """))


@pytest.fixture()
def fake_ccxt(tmp_path, monkeypatch):
    marker = tmp_path / "git_ran.txt"
    _make_fake_ccxt(tmp_path, marker)
    monkeypatch.syspath_prepend(str(tmp_path))
    for k in [k for k in sys.modules if k == "ccxt" or k.startswith("ccxt.")]:
        monkeypatch.delitem(sys.modules, k)
    yield marker
    for k in [k for k in sys.modules if k == "ccxt" or k.startswith("ccxt.")]:
        sys.modules.pop(k, None)


def test_the_vendored_version_scan_is_skipped_and_nothing_process_wide_changes(fake_ccxt, monkeypatch):
    monkeypatch.delenv("GIT_DIR", raising=False)
    env_before = dict(os.environ)
    mod = ci.import_ccxt()
    assert mod.__version__ == "9.9.9"
    assert not fake_ccxt.exists(), "versioneer's get_versions() must not run during the import"
    assert sys.modules["ccxt.static_dependencies.toolz"].__version__ == "0+unknown"
    assert dict(os.environ) == env_before, "no environment variable may be changed (other threads run git)"


def test_the_stubs_are_removed_afterwards_so_the_real_module_loads_later(fake_ccxt):
    ci.import_ccxt()
    assert "ccxt.static_dependencies.toolz._version" not in sys.modules
    import importlib

    real = importlib.import_module("ccxt.static_dependencies.toolz._version")
    assert not getattr(real, "__ccxt_import_stub__", False)
    assert real.get_versions()["version"] == "1.2.3"


def test_without_the_helper_the_fake_really_would_run_the_scan(fake_ccxt):
    """Positive control (RULE ONE): the probe can find the thing it asserts absent."""
    import ccxt  # noqa: F401

    assert fake_ccxt.exists()


def test_a_failing_import_still_removes_the_stubs(fake_ccxt):
    def boom():
        raise ImportError("no ccxt")

    with pytest.raises(ImportError):
        ci.import_ccxt(boom)
    assert "ccxt.static_dependencies.toolz._version" not in sys.modules


def test_a_cached_ccxt_short_circuits(monkeypatch):
    sentinel = object()
    monkeypatch.setitem(sys.modules, "ccxt", sentinel)
    assert ci.import_ccxt() is sentinel


def test_a_layout_with_no_vendored_versioneer_is_left_alone(tmp_path, monkeypatch):
    (tmp_path / "ccxt").mkdir()
    (tmp_path / "ccxt" / "__init__.py").write_text("__version__ = '1'\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    for k in [k for k in sys.modules if k == "ccxt" or k.startswith("ccxt.")]:
        monkeypatch.delitem(sys.modules, k)
    try:
        assert ci.import_ccxt().__version__ == "1"
    finally:
        sys.modules.pop("ccxt", None)


def test_bybit_connector_goes_through_the_helper():
    import inspect

    import src.exchange.bybit_connector as bc

    src = inspect.getsource(bc)
    assert "import_ccxt()" in src and "\nimport ccxt\n" not in src

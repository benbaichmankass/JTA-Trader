"""Import ccxt without its vendored versioneer running ``git`` against THIS repository.

Gates this adds or changes: none. Latency only: the imported module is identical; a wasted ``git`` subprocess is avoided.

WHY (RESTART-GAP-EXIT-FIRST, 2026-12-03, MEASURED): ``import ccxt`` (4.5.58) executes
``ccxt/static_dependencies/toolz/__init__.py``, whose ``__version__ = get_versions()['version']`` is versioneer: it walks up from the
installed file to find a git checkout and runs ``git rev-parse``, ``git describe --tags --dirty --always --long`` and ``git rev-list
HEAD --count`` there. On the live VM the venv sits INSIDE the trading-bot repository (``<repo>/.venv/lib/python3.11/site-packages``), so
every ``import ccxt`` ran those commands over the whole bot repo: ``python -X importtime`` named ``ccxt.static_dependencies.toolz`` at
56.5 s of self time (journal boot-phase: ``imported bybit_connector +36.7 s`` at both the 08:26Z and 10:44Z restarts), which is ~37 s of
the ~51 s exit-evaluation restart gap. The ``.pyc`` files are valid (not a compile cost). Reproduced locally: the same package imported
inside a git checkout reports ``0+untagged.233.g5c1eff4``; outside it ``0+unknown``. ``ccxt/static_dependencies/ecdsa`` carries the same
versioneer file.

HOW, AND WHY NOT AN ENVIRONMENT VARIABLE: for the duration of the import, every vendored ``static_dependencies/<pkg>/_version.py`` is
replaced in ``sys.modules`` by a stub whose ``get_versions()`` returns ``0+unknown`` (what versioneer itself returns when there is no
repository). Nothing process-wide changes: an environment override (``GIT_DIR`` / ``GIT_CEILING_DIRECTORIES``) would also hit the
trader's and the web API's OWN ``git`` calls made from other threads during the window (``checklist_store``, ``gate_registry``,
``live_review_rows``, ...). The stubs are removed again afterwards. A ccxt layout without those files simply gets no stubs and imports
as before (slow, never wrong). Only ``ccxt.__version__`` is read anywhere in this repo (one error message); the vendored packages'
version strings are not used.
"""
from __future__ import annotations

import glob
import importlib.util
import os
import sys
import types
from typing import Any, Callable, List, Optional

_STUB_VERSION = {"version": "0+unknown", "full-revisionid": None, "dirty": None,
                 "error": "git scan skipped (src.utils.ccxt_import)", "date": None}


def _versioneer_stub_names() -> List[tuple]:
    """(module name, file) for each vendored ``ccxt/static_dependencies/<pkg>/_version.py``, found WITHOUT importing ccxt."""
    try:
        spec = importlib.util.find_spec("ccxt")
    except (ImportError, ValueError):
        return []
    if spec is None or not spec.submodule_search_locations:
        return []
    out = []
    for loc in spec.submodule_search_locations:
        for path in glob.glob(os.path.join(loc, "static_dependencies", "*", "_version.py")):
            pkg = os.path.basename(os.path.dirname(path))
            out.append((f"ccxt.static_dependencies.{pkg}._version", path))
    return out


def _install_stubs() -> List[str]:
    added: List[str] = []
    for name, path in _versioneer_stub_names():
        if name in sys.modules:
            continue
        stub = types.ModuleType(name)
        stub.get_versions = lambda: dict(_STUB_VERSION)  # type: ignore[attr-defined]
        stub.__file__ = path
        stub.__ccxt_import_stub__ = True  # type: ignore[attr-defined]
        sys.modules[name] = stub
        added.append(name)
    return added


def import_ccxt(importer: Optional[Callable[[], Any]] = None) -> Any:
    """``import ccxt`` with the vendored versioneer stubbed for its duration; returns the module (cached after the first call).

    ``importer`` is the test seam; production passes nothing.
    """
    if importer is None and "ccxt" in sys.modules:
        return sys.modules["ccxt"]
    added = _install_stubs()
    try:
        if importer is not None:
            return importer()
        import ccxt  # noqa: PLC0415 - the whole point of this module

        return ccxt
    finally:
        for name in added:
            if getattr(sys.modules.get(name), "__ccxt_import_stub__", False):
                del sys.modules[name]

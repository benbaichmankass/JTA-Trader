"""Import ccxt without its vendored versioneer running ``git`` against THIS repository.

Gates this adds or changes: none. Observability/latency only: the import result is identical, only a wasted subprocess is avoided.

WHY (RESTART-GAP-EXIT-FIRST, 2026-12-03, MEASURED): ``import ccxt`` (4.5.58) executes
``ccxt/static_dependencies/toolz/__init__.py``, whose ``__version__ = get_versions()['version']`` is versioneer: it walks up from the
installed file to find a git checkout and runs ``git rev-parse``, ``git describe --tags --dirty --always --long`` and ``git rev-list
HEAD --count`` there. On the live VM the venv sits INSIDE the trading-bot repository (``<repo>/.venv/lib/python3.11/site-packages``), so
every ``import ccxt`` ran those commands over the whole bot repo: ``python -X importtime`` named ``ccxt.static_dependencies.toolz`` at
56.5 s of self time (journal boot-phase: ``imported bybit_connector +36.7 s`` at both the 08:26Z and 10:44Z restarts), which is ~37 s of
the ~51 s exit-evaluation restart gap. ``.pyc`` files are valid (not a compile cost). Reproduced locally: the same package imported
inside a git checkout reports ``0+untagged.233.g5c1eff4``; outside it ``0+unknown``.

The fix is scoped to the import: ``GIT_DIR`` points at a path that is not a repository for the duration of ``import ccxt``, so versioneer's
first git call fails at once and it falls back to ``0+unknown`` (the toolz version string is never used). The variable is restored in a
``finally``; a process-wide ``GIT_DIR`` / ``GIT_CEILING_DIRECTORIES`` would break the trader's own git calls and is NOT used.
"""
from __future__ import annotations

import os
import sys
from typing import Any, Callable, Optional

#: Not a repository, on purpose: ``git rev-parse --git-dir`` against it fails immediately.
NO_REPO = "/nonexistent-ccxt-versioneer-no-git"


def import_ccxt(importer: Optional[Callable[[], Any]] = None) -> Any:
    """``import ccxt`` with ``GIT_DIR`` neutralised for its duration; returns the module (cached after the first call).

    ``importer`` is the test seam; production passes nothing.
    """
    if importer is None and "ccxt" in sys.modules:
        return sys.modules["ccxt"]
    prev = os.environ.get("GIT_DIR")
    os.environ["GIT_DIR"] = NO_REPO
    try:
        if importer is not None:
            return importer()
        import ccxt  # noqa: PLC0415 - the whole point of this module

        return ccxt
    finally:
        if prev is None:
            os.environ.pop("GIT_DIR", None)
        else:
            os.environ["GIT_DIR"] = prev

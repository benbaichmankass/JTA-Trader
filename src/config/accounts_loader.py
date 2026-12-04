"""Single source of truth for parsing ``config/accounts.yaml``.

Returns ``Dict[account_id, raw_cfg_dict]`` from the YAML's top-level
``accounts:`` block. Every read-only consumer of ``accounts.yaml``
(dashboard routers, runtime status writer, ops scripts, reconciler
helpers) MUST use ``load_accounts_dict()`` instead of calling
``yaml.safe_load`` on the file directly. The CI guard at
``scripts/check_canonical_config_loaders.py`` fails the build if a
new ``yaml.safe_load`` against ``accounts.yaml`` shows up outside
this module.

The production object-builder ``src.units.accounts.load_accounts``
(which wraps each cfg into a ``TradingAccount`` and applies
executor-side validation) is unaffected — it is the second
allowed reader and lives outside this module for historical
reasons (it predates the schema-duplication problem).

Background — why this module exists
-----------------------------------
Before its introduction, eight independent hand-rolled parsers
re-derived the dict-shape view of ``accounts.yaml``. One of them
(``scripts/ops/backfill_orphan_pnl.py``) iterated the wrong shape
(``for entry in data.get("accounts") or []`` — treating the dict
as a list of entries), which silently returned an empty cfg map
on every live run and produced 0 recoveries against the 14-orphan
backlog on 2026-05-16. Centralising the dict reader here eliminates
the bug class at the root rather than patching each parser
individually.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ACCOUNTS_YAML = _REPO_ROOT / "config" / "accounts.yaml"


def _resolve_path(path: Optional[Union[Path, str]]) -> Path:
    """Resolution order: ``ACCOUNTS_YAML_PATH`` env var > arg > default."""
    env = os.environ.get("ACCOUNTS_YAML_PATH")
    if env:
        return Path(env)
    if path is not None:
        return Path(path)
    return DEFAULT_ACCOUNTS_YAML


def load_accounts_dict(
    path: Optional[Union[Path, str]] = None,
    errors: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Dict[str, Any]]:
    """Return ``{account_id: cfg_dict}`` from ``accounts.yaml``.

    Schema: the file's top-level ``accounts:`` key is a dict keyed
    by account_id (``bybit_1:``, ``bybit_2:``, …). Each value is the
    raw cfg dict as written in YAML — no normalisation, no defaults
    applied here. Consumers that need normalisation layer it on top.

    Returns an empty dict on any read/parse failure (logged at
    ``WARNING``) so consumers can fall back gracefully rather than
    crashing the dashboard / runtime-status writer / ops script.

    Pass an ``errors`` list to capture parse failures for surfacing
    to the operator (the dashboard's ``/api/bot/config`` payload uses
    this to render a "config corrupt" banner instead of silently
    showing zero accounts). Each entry is
    ``{"path": str, "error": str}`` matching the shape
    ``bot_config._read_yaml`` produces.
    """
    yaml_path = _resolve_path(path)
    if not yaml_path.exists():
        return {}
    try:
        import yaml  # noqa: F401 -- availability probe; the parse is in yaml_parse_cache
    except ImportError:
        logger.warning("load_accounts_dict: PyYAML not installed")
        if errors is not None:
            errors.append({"path": str(yaml_path), "error": "PyYAML not installed"})
        return {}
    try:
        # TICK-DURATION-115S: parse memoized by the exact text (deep copy per
        # caller); the file is still read every call. src/utils/yaml_parse_cache.py.
        from src.utils.yaml_parse_cache import safe_load_text
        with yaml_path.open(encoding="utf-8") as fh:
            data = safe_load_text(fh.read()) or {}
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "load_accounts_dict: parse failed for %s: %s",
            yaml_path, exc,
        )
        if errors is not None:
            errors.append({
                "path": str(yaml_path),
                "error": f"{type(exc).__name__}: {exc}",
            })
        return {}
    raw = data.get("accounts") if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        return {}
    return {
        str(name): dict(cfg)
        for name, cfg in raw.items()
        if isinstance(cfg, dict)
    }


def account_is_demo(cfg: Any) -> bool:
    """Is this account config a **Bybit demo-trading** account?

    Canonical parse of ``accounts.yaml::demo``. Lives here because the flag is a
    property of the account, and because the repo had grown SIX independent
    parses of it that do not agree: ``bool(cfg.get("demo"))`` (used by
    ``src/units/accounts/__init__.py``, ``execute.py``, ``account_profile.py``)
    reads the YAML *string* ``"false"`` as **True**, while the string-tolerant
    form in ``src/units/accounts/clients.py`` reads it as **False**. Every
    account in the current config uses a real boolean, so the two agree today —
    the divergence is latent, not active, and consolidating the existing call
    sites (several of them Layer-3 order-path files) is filed separately as
    BL-20260807-DEMO-FLAG-SIX-PARSES rather than done here.

    Adopts the string-tolerant reading, which is the one that cannot be
    surprised by a quoted YAML value.
    """
    if isinstance(cfg, dict):
        raw = cfg.get("demo", False)
    else:
        raw = cfg
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in ("true", "1", "yes")


_LIVE_CONFIG_BASE = "https://ict-bot.duckdns.org"


def effective_accounts(accounts_cfg: Dict[str, Dict[str, Any]], fetch=None):
    """``(accounts, source)``: the in-tree accounts with each account's ROSTER (``strategies``) overlaid from the live
    ``GET /api/bot/config``. Read-only tooling runs on a GitHub runner whose checkout holds the in-tree ``accounts.yaml``
    (``nt8_live: strategies: []``), while the trader serves an overlaid config (``claude_desk_macro`` on it). ``source`` is
    ``live_config`` or ``in_tree_fallback`` (the read failed or held no accounts: the input is returned unchanged, never an
    empty answer). ``fetch(path) -> dict`` is injectable for tests. The input is never mutated."""
    try:
        if fetch is None:
            import json
            import urllib.request

            base = os.environ.get("LIVE_REVIEW_PUBLIC_BASE", _LIVE_CONFIG_BASE)

            def fetch(path: str) -> Any:  # noqa: ANN001
                with urllib.request.urlopen(f"{base}/{path}", timeout=30) as r:  # noqa: S310 (fixed https base)
                    return json.loads(r.read().decode())
        live = fetch("api/bot/config")
        rows = live.get("accounts") if isinstance(live, dict) else None
        if isinstance(rows, list):
            rows = {str(r.get("id") or r.get("account_id")): r for r in rows if isinstance(r, dict)}
        if not isinstance(rows, dict) or not rows:
            raise ValueError("no accounts in the live config read")
        out: Dict[str, Dict[str, Any]] = {k: dict(v) for k, v in accounts_cfg.items() if isinstance(v, dict)}
        for k, r in rows.items():
            if not isinstance(r, dict) or not isinstance(r.get("strategies"), list):
                continue
            base_cfg = out.setdefault(k, {k2: r.get(k2) for k2 in ("exchange", "account_class") if r.get(k2)})
            base_cfg["strategies"] = [str(x) for x in r["strategies"]]
        return out, "live_config"
    except Exception:  # noqa: BLE001  # allow-silent: the source is returned as in_tree_fallback and named by the caller
        return accounts_cfg, "in_tree_fallback"

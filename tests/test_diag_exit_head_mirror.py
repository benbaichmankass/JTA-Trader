"""/api/diag/exit_head_mirror: a read of what the live VM holds, never a collapsed empty list."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from src.web.api import main as api_main

_TOKEN = "t" * 64


@pytest.fixture
def client(monkeypatch, tmp_path):
    # resolve through the env (works for whichever copy of the diag module the app holds)
    monkeypatch.setenv("DIAG_READ_TOKEN", _TOKEN)
    monkeypatch.setenv("JWT_SIGNING_KEY", "x" * 64)
    monkeypatch.setenv("ALLOWED_EMAIL", "test@example.com")
    monkeypatch.setenv("WEBAPP_PASSWORD_SHA256", "deadbeef")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(api_main.app, raise_server_exceptions=False)


def _get(c, **p):
    return c.get("/api/diag/exit_head_mirror", params=p, headers={"Authorization": f"Bearer {_TOKEN}"})


def test_absent_dir_is_dir_absent_not_empty(client):
    from src.utils.paths import runtime_logs_dir

    assert not (runtime_logs_dir() / "trainer_mirror" / "exit_head").exists()
    j = _get(client).json()
    assert j["read_state"] == "dir_absent" and j["artifacts"] == []


def test_lists_artifact_and_symbol_membership(client, tmp_path):
    from src.utils.paths import runtime_logs_dir

    d = runtime_logs_dir() / "trainer_mirror" / "exit_head"
    d.mkdir(parents=True)
    (d / "a.json").write_text(json.dumps(
        {"model_id": "m", "tf": "4h", "family": "donchian", "stage": "advisory", "symbols": ["ETHUSDT", "BTCUSDT"]}))
    (d / "b.json").write_text(json.dumps({"model_id": "n", "tf": "1h"}))
    (d / "c.json").write_text("{not json")
    j = _get(client, symbol="ethusdt").json()
    assert j["read_state"] == "complete" and j["n_files"] == 3
    by = {r["file"]: r for r in j["artifacts"]}
    assert by["a.json"]["has_symbol"] is True and by["a.json"]["n_symbols"] == 2
    assert by["b.json"]["has_symbol"] is None  # no symbol list declared: not False
    assert by["c.json"]["read_state"] == "could_not_parse"


def test_requires_token(client):
    assert client.get("/api/diag/exit_head_mirror").status_code in (401, 403)
